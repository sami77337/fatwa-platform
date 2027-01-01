"""Optional exact current book-text selection: literal observations, never rulings."""

import re
from contextlib import contextmanager
from hashlib import sha256

from django.conf import settings

from apps.canonical_search import research_selection
from apps.canonical_search.text import digest, query
from apps.casework import services as cases
from apps.casework_web.access import RequestDirectory
from apps.data_privacy import integration as privacy
from apps.delivery_queue.services import synthetic_queue_atomic
from apps.platform_recovery.integration import mutation_context

from . import services
from .models import LibraryVersion

MAX_TEXT = 16000
HEX = re.compile(r"[0-9a-f]{64}")
KEYS = {"version_id", "version_digest", "blob_sha256", "start", "end"}


def available():
    return getattr(settings, "FATWA_BOOK_RESEARCH_SELECTION_ENABLED", False) is True


def enabled(provider):
    services.enabled()
    if not available():
        raise cases.CaseConflict("book_research_disabled")
    configured = getattr(settings, "FATWA_CASEWORK_IDENTITY_PROVIDER", None)
    if configured is None or not (
        provider is configured
        or isinstance(provider, RequestDirectory)
        and provider._provider is configured
    ):
        raise cases.CaseConflict("book_research_identity_required")


@mutation_context
@contextmanager
def boundary(**base):
    provider = base["provider"]
    enabled(provider)
    with (
        synthetic_queue_atomic(),
        privacy.projection() as privacy_guard,
        services.scan_receipts.projection() as scan_guard,
    ):
        with services.staff_boundary(**base) as (case, actor):
            scope = services._SCOPES.get()[-1]
            scope.heads[str(case.pk)] = services.head_fingerprint(case.pk)
            privacy.staff("CASE", case.pk, provider=provider, actor=actor, action="SEARCH")
            yield case, actor
            enabled(provider)

        def final():
            enabled(provider)
            scan_guard.check()
            privacy_guard.final_pins()
            scope.final_pins()
            enabled(provider)

        final()
        # Outer native session authority can still revoke a previously built
        # report. Do not call a new permission callback after its final pass.
        from apps.staff_sessions.integration import retain_final_guard

        retain_final_guard(
            final, failure=cases.CaseConflict, code="book_research_response_unavailable"
        )


def _source(case, actor, provider, version_id):
    row = (
        LibraryVersion.objects.filter(pk=cases._uuid(version_id), item__case=case)
        .select_related("item", "blob")
        .defer("blob__original")
        .first()
    )
    if (
        row is None
        or row.payload.get("kind") != "BOOK"
        or row.blob_id is None
        or row.blob.media_type != "text/plain"
        or row.item.versions.order_by("-number").values_list("pk", flat=True).first() != row.pk
    ):
        raise cases.CaseConflict("book_research_source_unavailable")
    fields = services._fields(row)
    services._permit(case, actor, provider, "VIEW", **fields)
    services._permit(case, actor, provider, "READ", **fields)
    # SEARCH is a separate exact runtime mandate, not a READ/CITE use or a
    # durable approval enum. Existing adapters must explicitly recognize it.
    services._permit(case, actor, provider, "SEARCH", **fields)
    privacy.staff("LIBRARY_VERSION", row.pk, provider=provider, actor=actor, action="SEARCH")
    services._watch(row, file=True)
    services._approval(row, "READ")
    raw = services._raw(row.blob)
    try:
        text = raw.decode("utf-8")
    except UnicodeError as exc:
        raise cases.CaseConflict("book_research_source_unavailable") from exc
    if not 1 <= len(text) <= MAX_TEXT or sha256(raw).hexdigest() != row.blob_id:
        raise cases.CaseConflict("book_research_source_unavailable")
    pin = {
        "kind": "BOOK_VERSION",
        "version_id": str(row.pk),
        "version_digest": row.digest,
        "blob_sha256": row.blob_id,
        "number": row.number,
    }
    return {
        "pin": pin,
        "text": text,
        "case_ref": case.public_ref,
        "label": row.payload["title"] + " | " + row.payload["edition_label"],
        "segment_url": "",
    }


def _request(selections, phrases):
    if (
        type(selections) is not list
        or not 2 <= len(selections) <= research_selection.MAX_MATERIALS
        or type(phrases) is not list
        or not 1 <= len(phrases) <= research_selection.MAX_PHRASES
    ):
        raise cases.CaseConflict("book_research_selection_invalid")
    exact, seen = [], set()
    for row in selections:
        if (
            type(row) is not dict
            or set(row) != KEYS
            or type(row["version_id"]) is not str
            or any(
                type(row[key]) is not str or HEX.fullmatch(row[key]) is None
                for key in ("version_digest", "blob_sha256")
            )
            or type(row["start"]) is not int
            or type(row["end"]) is not int
            or not 0 <= row["start"] < row["end"] <= MAX_TEXT
            or row["end"] - row["start"] > research_selection.MAX_RANGE
        ):
            raise cases.CaseConflict("book_research_selection_invalid")
        identifier = str(cases._uuid(row["version_id"]))
        if identifier in seen:
            raise cases.CaseConflict("book_research_duplicate_material")
        seen.add(identifier)
        exact.append({**row, "version_id": identifier})
    for phrase in phrases:
        query(phrase, "LITERAL")
    if len(set(phrases)) != len(phrases):
        raise cases.CaseConflict("book_research_duplicate_phrase")
    return exact, tuple(phrases)


@mutation_context
@contextmanager
def source_projection(*, version_id, **base):
    with boundary(**base) as (case, actor):
        yield _source(case, actor, base["provider"], version_id)


@mutation_context
@contextmanager
def compare_projection(*, selections, phrases, **base):
    exact, phrases = _request(selections, phrases)
    with boundary(**base) as (case, actor):
        sources = []
        for row in exact:
            source = _source(case, actor, base["provider"], row["version_id"])
            if (
                row["version_digest"] != source["pin"]["version_digest"]
                or row["blob_sha256"] != source["pin"]["blob_sha256"]
                or row["end"] > len(source["text"])
            ):
                raise cases.CaseConflict("book_research_stale_source")
            sources.append(({**row, "pin_digest": digest(source["pin"])}, source))
        # Wait until every exact source has independently passed the live rights.
        yield research_selection._group(sources, phrases)

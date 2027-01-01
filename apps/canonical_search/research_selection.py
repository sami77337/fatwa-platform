"""Optional, literal-only research selection on current canonical source ranges.

No model, embedding, generated comparison, external request, new attribution,
recommendation, approval or publication is involved.
"""

import re
from contextlib import contextmanager

from django.conf import settings

from apps.casework import services as cases
from apps.platform_recovery.integration import mutation_context, mutation_service

from . import policy, services
from .text import digest, query

MAX_MATERIALS = 8
MAX_RANGE = 2000
MAX_PHRASES = 6
MAX_OCCURRENCES = 16
_KEYS = frozenset({"case_id", "generation_id", "document_id", "pin_digest", "start", "end"})
_HEX = re.compile(r"[0-9a-f]{64}")


def available():
    return getattr(settings, "FATWA_RESEARCH_SELECTION_ENABLED", False) is True


def _enabled(provider):
    from apps.casework_web.access import RequestDirectory

    policy.enabled()
    if not available():
        raise cases.CaseConflict("research_selection_disabled")
    configured = getattr(settings, "FATWA_CASEWORK_IDENTITY_PROVIDER", None)
    if configured is None or not (
        provider is configured
        or (isinstance(provider, RequestDirectory) and provider._provider is configured)
    ):
        raise cases.CaseConflict("research_selection_current_identity_required")


def _request(selections, phrases, scope):
    if (
        type(scope) is not str
        or scope not in {"CASE", "SCOPED"}
        or type(selections) is not list
        or not 2 <= len(selections) <= MAX_MATERIALS
        or type(phrases) is not list
        or not 1 <= len(phrases) <= MAX_PHRASES
    ):
        raise cases.CaseConflict("research_selection_invalid_or_capacity")
    material_ids, exact = set(), []
    for material in selections:
        if (
            type(material) is not dict
            or set(material) != _KEYS
            or any(
                type(material[k]) is not str or len(material[k]) != 36
                for k in ("case_id", "generation_id", "document_id")
            )
            or type(material["pin_digest"]) is not str
            or _HEX.fullmatch(material["pin_digest"]) is None
            or type(material["start"]) is not int
            or type(material["end"]) is not int
            or not 0 <= material["start"] < material["end"] <= cases.MAX_TEXT
            or material["end"] - material["start"] > MAX_RANGE
        ):
            raise cases.CaseConflict("research_selection_invalid_or_capacity")
        identifiers = {
            k: str(cases._uuid(material[k]))
            for k in ("case_id", "generation_id", "document_id")
        }
        if identifiers["document_id"] in material_ids:
            raise cases.CaseConflict("research_selection_duplicate_material")
        material_ids.add(identifiers["document_id"])
        exact.append({**material, **identifiers})
    for phrase in phrases:
        query(phrase, "LITERAL")
    if len(set(phrases)) != len(phrases):
        raise cases.CaseConflict("research_selection_duplicate_phrase")
    return exact, tuple(phrases)


def _observations(text, phrases, *, start):
    """Return exact, non-overlapping literal substrings, not linguistic facts."""
    observations = []
    for index, phrase in enumerate(phrases):
        occurrences, cursor = [], 0
        while len(occurrences) <= MAX_OCCURRENCES:
            location = text.find(phrase, cursor)
            if location < 0:
                break
            cursor = location + len(phrase)
            occurrences.append(
                dict(
                    start=start + location,
                    end=start + cursor,
                    text=text[location:cursor],
                )
            )
        observations.append(dict(
            phrase_index=index,
            state="LITERAL_MATCH" if occurrences else "NO_LITERAL_MATCH_IN_RANGE",
            occurrences=occurrences[:MAX_OCCURRENCES],
            limited=len(occurrences) > MAX_OCCURRENCES,
        ))
    return observations


def _group(opened, phrases):
    """Group identical observed phrase patterns; not factual similarity or conflict."""
    materials, patterns = [], {}
    for index, (locator, source) in enumerate(opened):
        start, end = locator["start"], locator["end"]
        original = source["text"][start:end]
        observations = _observations(original, phrases, start=start)
        pattern = tuple(
            observation["phrase_index"]
            for observation in observations
            if observation["state"] == "LITERAL_MATCH"
        )
        patterns.setdefault(pattern, []).append(index)
        materials.append(dict(
            locator=locator,
            pin=source["pin"],
            case_ref=source["case_ref"],
            label=source["label"],
            segment_url=source["segment_url"],
            text=original,
            observations=observations,
        ))
    return dict(
        status="LITERAL_SELECTION_ONLY",
        generated_answer=False,
        factual_comparison=False,
        phrases=list(phrases),
        materials=materials,
        clusters=[
            dict(phrase_indices=list(pattern), material_indices=indices)
            for pattern, indices in patterns.items()
        ],
    )


@mutation_context
@contextmanager
def projection(*, selections, phrases, scope="CASE", **base):
    """Hold native authority and exact source pins through projection consumption.

    A locator is not authorization. Use current canonical generation and exact
    source pin digest supplied by the existing search/source-open service. Match
    only selected Unicode ranges, never other material or inferred facts. A
    changed, missing, unapproved draft, denied or stale selection rejects the
    entire projection. Nothing is persisted.
    """
    provider = base.get("provider")
    _enabled(provider)
    exact, phrases = _request(selections, phrases, scope)
    with policy.boundary(**base, action="OPEN", scope=scope) as context:
        opened = []
        for material in exact:
            case_id = material["case_id"]
            if case_id not in context.cases:
                raise cases.CaseConflict("research_selection_unavailable")
            case = context.cases[case_id]
            previous = context.documents.get(case_id)
            source = services.open_in_context(
                context,
                case_id=case_id,
                generation_id=material["generation_id"],
                document_id=material["document_id"],
            )
            if previous is not None and previous != context.documents[case_id]:
                raise cases.CaseConflict("search_current_sources_changed")
            if (
                digest(source["pin"]) != material["pin_digest"]
                or material["end"] > len(source["text"])
                or (
                    source["pin"]["kind"] == "ANSWER"
                    and source["pin"].get("approved") is not True
                )
            ):
                raise cases.CaseConflict("research_selection_unavailable")
            context.require(case, "SEARCH")
            context.require_search_source(case, source["pin"])
            opened.append((material, source))
        # The expensive/derived part starts only after every selected source
        # was admitted, not incrementally during rights checks.
        result = _group(opened, phrases)
        _enabled(provider)
        yield result
        _enabled(provider)
    # The canonical boundary finishes all current source/identity/rights,
    # index, and privacy projections after the caller renders the response.
    # Check the optional gate once more after every final callback.
    _enabled(provider)

    # The domain transaction and renderer finish before the outer native staff
    # session authority executes its last callbacks. Retain the exact consumed
    # canonical pins and the optional gate until that final response boundary;
    # do not reopen sources or repeat adapter callbacks outside the lock.
    from apps.staff_sessions.integration import retain_final_guard

    def final():
        _enabled(provider)
        context.final_pins()
        _enabled(provider)

    retain_final_guard(final, failure=cases.CaseConflict, code="research_selection_response_unavailable")


@mutation_service
def group(*, selections, phrases, scope="CASE", **base):
    """Return the standalone bounded grouping after every current-authority check."""
    with projection(selections=selections, phrases=phrases, scope=scope, **base) as result:
        return result

"""Optional protected numbered-source preview; no persisted citation or approval."""
import os

from django.conf import settings
from django.shortcuts import render

from apps.casework import services as cases
from apps.casework.models import Case
from apps.casework_web.guard import private
from apps.casework_web.views import InvalidForm
from apps.staff_sessions.integration import retain_final_guard

from . import numbered_verse_native as native
from .boundary import scope
from .numbered_verse_registry import EditionRegistry, VerseLocator

FLAG = "FATWA_PRECISE_NUMBERED_VERSES_HTTP_ENABLED"
ACTIONS = frozenset({"precise_numbered_open", "precise_numbered_preview"})
BASE = {"action", "case_ref", "state", "csrfmiddlewaretoken"}
LOCATOR = {"edition_ref", "edition_digest", "chapter", "start", "end", "operation"}


def available():
    registry = getattr(settings, native.REGISTRY, None)
    return (
        os.environ.get("FATWA_PRODUCTION") == "0"
        and getattr(settings, "FATWA_PRECISE_CITATIONS_ENABLED", False) is True
        and getattr(settings, native.FLAG, False) is True
        and getattr(settings, FLAG, False) is True
        and type(registry) is EditionRegistry
        and registry.authority is not None
    )


def require_enabled(provider):
    if not available():
        raise cases.CaseConflict("numbered_source_unavailable")
    return native._configured(provider)


def number(value):
    if type(value) is not str or not value.isascii() or not value.isdecimal() or not 1 <= len(value) <= 3:
        raise InvalidForm("numbered_source_unavailable")
    return int(value)


def page(request, case, state, *, result=None, operation=""):
    values = {"case_ref": case.public_ref, "state": state, "operation": operation}
    if result is not None:
        values.update({"locator": result.locator, "pin": result.binding.pin})
        if operation == "READ":
            values["verses"] = [
                {"chapter": verse.chapter, "verse": verse.verse, "text": verse.text_bytes.decode("utf-8")}
                for verse in result.verses
            ]
            values["notice"] = result.notice.decode("utf-8")
    return private(render(request, "precise_citations/numbered_preview.html", values))


def handle(request):
    # Called only by the existing CSRF-protected native staff dispatcher.
    from . import editor

    action = request.POST.get("action")
    is_open = action == "precise_numbered_open"
    if (
        request.method != "POST" or action not in ACTIONS or request.FILES
        or set(request.POST) != (BASE if is_open else BASE | LOCATOR)
        or any(len(values) != 1 for _, values in request.POST.lists())
    ):
        raise InvalidForm("numbered_source_unavailable")
    actor, provider = editor.principal(request)
    registry = require_enabled(provider)
    case = Case.objects.filter(public_ref=request.POST["case_ref"], public_ref__in=actor.case_keys).first()
    if case is None:
        raise cases.CaseConflict("numbered_source_unavailable")
    audience = editor.binding(request, actor, provider, case)
    signed = editor.open_state(request.POST["state"], audience)
    versions = (signed.get("revision"), signed.get("evidence_version"))
    if any(type(value) is not int for value in versions):
        raise InvalidForm("numbered_source_unavailable")
    if is_open:
        if set(signed) != {"audience", "revision", "evidence_version", "request_key", "entries"}:
            raise InvalidForm("numbered_source_unavailable")
    elif set(signed) != {"audience", "revision", "evidence_version", "numbered_preview"} or signed["numbered_preview"] is not True:
        raise InvalidForm("numbered_source_unavailable")
    state = editor.seal_state(
        {"revision": versions[0], "evidence_version": versions[1], "numbered_preview": True}, audience
    )
    base = dict(case_id=case.pk, subject_id=actor.subject_id, provider=provider, synthetic_fixtures_only=True)
    if is_open:
        with scope(**base, restricted_case_ids=[case.pk]) as guard:
            current, _ = guard.permit(case.pk, "READ")
            if (current.revision, current.evidence_version) != versions:
                raise cases.CaseConflict("numbered_source_unavailable")
            response = page(request, case, state)

        # This initial form discloses only the admitted case identifier, not any
        # registry entries, version IDs, source text or authority decisions.
        retain_final_guard(lambda: guard.final_pins(verify_files=False),
                           failure=cases.CaseConflict, code="numbered_source_unavailable")
    else:
        operation = request.POST["operation"]
        if operation not in {"READ", "CITE"}:
            raise InvalidForm("numbered_source_unavailable")
        locator = VerseLocator(
            request.POST["edition_ref"], request.POST["edition_digest"],
            number(request.POST["chapter"]), number(request.POST["start"]),
            number(request.POST["end"]),
        )
        with native.projection(**base, locator=locator, action=operation, case_versions=versions) as result:
            response = page(request, case, state, result=result, operation=operation)

    def final():
        if require_enabled(provider) is not registry:
            raise cases.CaseConflict("numbered_source_unavailable")

    final()
    retain_final_guard(final, failure=cases.CaseConflict, code="numbered_source_unavailable")
    return response

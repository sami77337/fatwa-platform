"""Synthetic native staff review surface; explicit range confirmation, no saving."""
from django.conf import settings
from django.core import signing
from django.core.exceptions import SuspiciousOperation
from django.db import DatabaseError
from django.shortcuts import render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from apps.casework import services as cases
from apps.casework.models import Case
from apps.casework_web.guard import denied, private
from apps.intake_workflow.guards import SyntheticWriteDenied
from apps.mufti_review.identity import IdentityUnavailable
from apps.platform_recovery.integration import mutation_service
from apps.precise_citations.editor import binding

from . import tag_candidates
from .identity import principal

SALT = "ai-tag-confirmation-v1"
TOKEN_FIELDS = {
    "case_id", "case_ref", "audience", "evidence_id", "source_digest",
    "expected_revision", "expected_evidence_version", "start", "end",
    "expected_catalogue_digest",
}
MAX_TOKEN = 4096


def require_http():
    if getattr(settings, "FATWA_AI_TAG_HTTP_ENABLED", False) is not True:
        raise cases.CaseConflict("ai_tag_http_disabled")
    tag_candidates.require_enabled()


def integer(value):
    if type(value) is not str or not value.isascii() or not value.isdecimal() or len(value) > 9:
        raise ValueError("number")
    return int(value)


def _base(case, actor, provider):
    return dict(case_id=case.pk, subject_id=actor.subject_id, provider=provider,
                synthetic_fixtures_only=True)


def _case(actor, ref, identifier=None):
    rows = Case.objects.filter(public_ref=ref, public_ref__in=actor.case_keys)
    if identifier is not None:
        rows = rows.filter(pk=cases._uuid(identifier))
    case = rows.first()
    if case is None:
        raise cases.CaseConflict("ai_tag_case_unavailable")
    return case


@mutation_service
@sensitive_post_parameters("state")
@csrf_protect
def workspace(request):
    try:
        require_http()
    except cases.CaseConflict:
        return denied("ai_tag_http_disabled", 404)
    try:
        action = request.POST.get("action")
        required = {"action", "csrfmiddlewaretoken"}
        if action == "prepare":
            required |= {"case_ref", "revision", "evidence_version", "start", "end"}
        elif action == "suggest":
            required.add("state")
        else:
            raise ValueError("action")
        if (
            request.method != "POST"
            or request.content_type != "application/x-www-form-urlencoded"
            or request.GET or request.FILES
            or set(request.POST) != required
            or any(len(request.POST.getlist(key)) != 1 for key in required)
        ):
            raise ValueError("fields")
        actor, provider = principal(request)
        if action == "prepare":
            ref = request.POST["case_ref"]
            if not 1 <= len(ref) <= 40:
                raise ValueError("case")
            case = _case(actor, ref)
            with tag_candidates.preparation_projection(
                **_base(case, actor, provider),
                expected_revision=integer(request.POST["revision"]),
                expected_evidence_version=integer(request.POST["evidence_version"]),
                start=integer(request.POST["start"]), end=integer(request.POST["end"]),
                retain_http_response=True,
            ) as result:
                source = result["source"]
                token = signing.dumps({
                    "case_id": str(case.pk), "case_ref": ref,
                    "audience": binding(request, actor, provider, case),
                    "evidence_id": source["evidence_id"], "source_digest": source["digest"],
                    "expected_revision": source["revision"],
                    "expected_evidence_version": source["evidence_version"],
                    "start": source["start"], "end": source["end"],
                    "expected_catalogue_digest": result["catalogue_digest"],
                }, salt=SALT)
                if len(token) > MAX_TOKEN:
                    raise ValueError("state")
                response = private(render(request, "ai_gateway/tag_review.html", {
                    "prepared": result, "case_ref": ref, "state": token,
                }))
                require_http()
            require_http()
            return response

        token = request.POST["state"]
        if not 1 <= len(token) <= MAX_TOKEN:
            raise ValueError("state")
        state = signing.loads(token, salt=SALT, max_age=600)
        if type(state) is not dict or set(state) != TOKEN_FIELDS:
            raise ValueError("state")
        case = _case(actor, state["case_ref"], state["case_id"])
        if state["audience"] != binding(request, actor, provider, case):
            raise ValueError("audience")
        arguments = {key: state[key] for key in TOKEN_FIELDS - {"case_id", "case_ref", "audience"}}
        with tag_candidates.suggestion_projection(
            **_base(case, actor, provider), **arguments, retain_http_response=True,
        ) as (result, rows):
            response = private(render(request, "ai_gateway/tag_review.html", {
                "result": result, "rows": rows, "case_ref": case.public_ref,
            }))
            require_http()
        require_http()
        return response
    except cases.CaseConflict:
        return denied("ai_tag_unavailable_or_stale", 409)
    except IdentityUnavailable:
        return denied("staff_identity_required", 403)
    except (signing.BadSignature, ValueError, TypeError, KeyError, SuspiciousOperation):
        return denied("ai_tag_form_invalid", 400)
    except (DatabaseError, SyntheticWriteDenied):
        return denied("ai_tag_store_unavailable", 503)

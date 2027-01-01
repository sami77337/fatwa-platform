"""Native CSRF-protected delivery controls; trusted identity/verifiers are server-only."""

import json
from contextlib import nullcontext

from django.conf import settings
from django.core.exceptions import SuspiciousOperation
from django.db import DatabaseError
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from apps.casework import services as cases
from apps.casework_web.access import RequestDirectory, current_staff
from apps.casework_web.guard import private
from apps.casework_web.views import InvalidForm, _form, _integer, _provider
from apps.delivery_queue import services as queue
from apps.delivery_queue.author_handoff import InvalidSignedResponse
from apps.intake_workflow.guards import SyntheticWriteDenied
from apps.mufti_review.identity import IdentityUnavailable

from . import desk as control
from . import publication_proposal, retries, services

ACTIONS = {
    "composite_open",
    "composite_export",
    "composite_stage",
    "composite_reconcile",
    "composite_receipt",
    "composite_choice",
    "composite_retry_export",
    "composite_retry_stage",
    "composite_publication_proposal",
}


def _page(request, *, code=200, **context):
    # A denial page carries no case data. Do not re-enter the scoped frame's
    # failing identity lookup while rendering the original denial.
    request._mufti_workspace_error = code >= 400
    get_token(request)
    return private(render(request, "composite_delivery/control.html", context, status=code))


@sensitive_post_parameters("response_json")
@csrf_protect
def desk(request):
    try:
        services._enabled()
        if request.method != "POST" or request.POST.get("action") not in ACTIONS:
            raise InvalidForm("invalid_composite_action")
        action = request.POST["action"]
        required = {"action", "case_ref"}
        if action not in {"composite_open", "composite_choice"}:
            required |= {"revision", "evidence_version", "plan_sha256"}
        if action == "composite_choice":
            required |= {"selection_mode", "confirm"}
        elif "selection_mode" in request.POST:
            required.add("selection_mode")
        if action in {
            "composite_stage",
            "composite_receipt",
            "composite_reconcile",
            "composite_retry_stage",
            "composite_publication_proposal",
        }:
            required.add("confirm")
        if action in {"composite_stage", "composite_receipt", "composite_retry_stage"}:
            required.add("response_json")
        if action == "composite_receipt":
            required.add("part_id")
        if action in {"composite_retry_export", "composite_retry_stage"}:
            required |= {"part_id", "parent_intent", "request_id"}
        values = _form(request, required)
        if request.FILES:
            raise InvalidForm("unexpected_upload")
        directory = _provider()
        identity = current_staff(request, directory, case_key=values["case_ref"])
        provider = RequestDirectory(
            directory, identity, authenticated_provider_id=directory.provider_id
        )
        common = dict(
            subject_id=identity.subject_id, provider=provider, synthetic_fixtures_only=True
        )
        selected = next(
            (c for c in cases.list_cases(**common) if c["public_ref"] == values["case_ref"]), None
        )
        if selected is None:
            return _page(request, code=404, error="القضية غير متاحة لهذا المكتب.")
        common["case_id"] = selected["case_id"]
        boundary = (
            publication_proposal.boundary(**common, selection_mode=values.get("selection_mode"))
            if action == "composite_publication_proposal"
            else (
                retries.boundary(**common, selection_mode=values.get("selection_mode"))
                if retries.enabled()
                else (
                    services.choice_boundary(**common, selection_mode=values.get("selection_mode"))
                    if getattr(settings, "FATWA_COMPOSITE_CHOICES_ENABLED", False) is True
                    else nullcontext()
                )
            )
        )
        receipt = (
            control.receipt_boundary(
                **common,
                response_json=values["response_json"],
                selection_mode=values.get("selection_mode"),
            )
            if action == "composite_receipt"
            else nullcontext()
        )
        report_boundary = (
            control.open_report_boundary(**common, selection_mode=values.get("selection_mode"))
            if action == "composite_open"
            else nullcontext()
        )
        with report_boundary as opened_report, receipt, boundary:
            notice = ""
            proposal = None
            if action == "composite_choice" and values["confirm"] != "yes":
                raise InvalidForm("selection_confirmation_required")
            if action not in {"composite_open", "composite_choice"}:
                if "confirm" in required and values["confirm"] != "yes":
                    raise InvalidForm("confirmation_required")
                result = control.apply_desk_action(
                    **common,
                    action=action,
                    revision=_integer(values["revision"]),
                    evidence_version=_integer(values["evidence_version"]),
                    plan_sha256=values["plan_sha256"],
                    response_json=values.get("response_json", ""),
                    part_id=values.get("part_id", ""),
                    parent_intent=values.get("parent_intent", ""),
                    request_id=values.get("request_id", ""),
                    selection_mode=values.get("selection_mode"),
                )
                if action in {"composite_export", "composite_retry_export"}:
                    response = HttpResponse(
                        json.dumps(result, ensure_ascii=False, indent=2),
                        content_type="application/json; charset=utf-8",
                    )
                    response["Content-Disposition"] = (
                        'attachment; filename="synthetic-composite-plan.json"'
                    )
                    return private(response)
                if action == "composite_publication_proposal":
                    proposal = result
                else:
                    notice = result
            return _page(
                request,
                desk=opened_report
                if action == "composite_open"
                else control.read_delivery_desk(
                    **common, selection_mode=values.get("selection_mode")
                ),
                notice=notice,
                publication_proposal=proposal,
            )
    except IdentityUnavailable:
        return _page(request, code=403, error="يلزم دخول المفتي المخوّل ونطاق القضية الحالي.")
    except (InvalidForm, InvalidSignedResponse, SuspiciousOperation):
        return _page(
            request, code=400, error="لم يُقبل النموذج. أعد فتح المكتب وتحقق من الحقول والإيصال."
        )
    except (cases.CaseConflict, queue.QueueConflict, ValueError):
        return _page(
            request,
            code=409,
            error="توقف الإجراء: تغيّر السياق أو لم يثبت تطابق الإيصال. أعد فتح القضية؛ لم يحدث إرسال أو إعادة محاولة.",
        )
    except (DatabaseError, SyntheticWriteDenied):
        return _page(
            request,
            code=503,
            error="تعذر التحقق من السجل التجريبي. لم يثبت تنفيذ الإجراء؛ أعد فتح الحالة للتحقق.",
        )


def dispatch(request):
    """Owned test/demo URL composition; integrator can dispatch ACTIONS directly."""
    if request.method == "POST" and request.POST.get("action") in ACTIONS:
        return desk(request)
    from apps.requester_team_journey.views import staff

    return staff(request)

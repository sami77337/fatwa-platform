"""Default-off, MFA-bound, case-independent archive staging and review.

No new Case, approval, publication, download, source-right, or durable scanner
clearance is created. Current grants, exact package identity and scan pins hold
through final rendering and the outer session middleware.
"""
from abc import ABC, abstractmethod
from copy import deepcopy
from hashlib import sha256
import os
import re

from django.conf import settings
from django.core.exceptions import SuspiciousOperation
from django.db import DatabaseError
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from apps.casework import services as cases
from apps.casework_web.guard import denied, private
from apps.intake_workflow.guards import SyntheticWriteDenied
from apps.mufti_review.identity import IdentityUnavailable
from apps.platform_recovery.integration import MaintenanceUnavailable, require_admission
from apps.staff_mfa import integration as mfa
from apps.staff_sessions import integration as sessions
from apps.upload_security import services as scan_services
from apps.upload_security.contract import MAX_BYTES
from tools.written_fatwa_preview.archive_word import ArchiveError
from tools.written_fatwa_preview.native_preflight import prepare, require_current_deadlines

from . import access, identity

PATH="/casework/operations/written-archive/"


class ArchiveAuthority(ABC):
    @abstractmethod
    def projection_epoch(self):
        """Pure exact revision of the current complete set of grants."""
        raise NotImplementedError

    @abstractmethod
    def authorize(self, *, provider_id, subject_id, role, auth_epoch, action, resource):
        """Return aware UTC grant deadline, or None. OPEN, SCAN and PREVIEW are independent."""
        raise NotImplementedError


def enabled():
    return (
        os.environ.get("FATWA_PRODUCTION")=="0"
        and getattr(settings,"FATWA_WRITTEN_ARCHIVE_PREVIEW_ENABLED",False) is True
        and getattr(settings,"FATWA_OPERATIONAL_WORKSPACE_ENABLED",False) is True
        and sessions.enabled() and mfa.enabled()
    )


def _fail():
    raise cases.CaseConflict("written_archive_unavailable")


def _policy():
    authority=getattr(settings,"FATWA_WRITTEN_ARCHIVE_AUTHORITY",None)
    if not enabled() or not isinstance(authority,ArchiveAuthority):_fail()
    try:epoch=authority.projection_epoch()
    except Exception as exc:raise cases.CaseConflict("written_archive_policy_unavailable") from exc
    if type(epoch) is not str or not 1<=len(epoch)<=131072:_fail()
    return authority,epoch


class Scope:
    def __init__(self,directory,actor,deadline,provider):
        self.selected=_policy()
        self.provider=provider
        self.directory=directory
        self.actor=identity.validate(actor)
        self.pin=identity.pin(actor)
        self.epoch=identity.epoch(provider)
        if not identity.valid_deadline(deadline):_fail()
        self.deadline=min(deadline,actor.valid_until)
        self.calls=[]

    def configuration_pins(self):
        # These checks deliberately make no provider/authority/scan callbacks.
        # A callback may return its previous epoch after revoking the actual
        # configured route, identity or feature gate.
        require_admission()
        if (not enabled()
            or getattr(settings, "FATWA_WRITTEN_ARCHIVE_AUTHORITY", None) is not self.selected[0]
            or getattr(settings, "FATWA_CASEWORK_IDENTITY_PROVIDER", None) is not self.directory
            or self.deadline <= timezone.now()):
            _fail()

    def pins(self):
        require_admission()
        current=_policy()
        if (current[0] is not self.selected[0] or current[1]!=self.selected[1]
            or identity.configured(self.provider) is not self.directory
            or identity.epoch(self.provider)!=self.epoch or self.deadline<=timezone.now()):
            _fail()
        self.configuration_pins()

    def _grant(self,action,resource):
        try:
            until=self.selected[0].authorize(
                provider_id=self.provider.provider_id,subject_id=self.actor.subject_id,
                role=self.actor.role,auth_epoch=self.actor.auth_epoch,
                action=action,resource=deepcopy(resource))
        except Exception as exc:raise cases.CaseConflict("written_archive_grant_unavailable") from exc
        if not identity.valid_deadline(until):_fail()
        self.deadline=min(self.deadline,until)

    def admit(self,action,resource):
        self.pins()
        self._grant(action,resource)
        self.calls.append((action,deepcopy(resource)))
        self.pins()

    def recheck(self):
        self.pins()
        current=self.provider.resolve(self.actor.subject_id)
        if identity.pin(current)!=self.pin or current.valid_until<self.deadline:_fail()
        for action,resource in self.calls:self._grant(action,resource)
        self.pins()


def _scanner_configuration_pins(selected):
    # Scanner.spec is callback-bearing. Ensure the admitted scanner, policy
    # and synthetic allowance are still actually configured afterward.
    if (getattr(settings, "FATWA_UPLOAD_SECURITY_ENABLED", False) is not True
        or getattr(settings, "FATWA_UPLOAD_SCAN_POLICY", None) is not selected[1]
        or getattr(settings, "FATWA_UPLOAD_SCANNER", None) is not selected[3]
        or (getattr(settings, "FATWA_UPLOAD_SECURITY_ALLOW_SYNTHETIC", False) is True) != selected[5]):
        _fail()


def _scanner_selected():
    selected=scan_services.configuration()
    if selected[4] is None:_fail()
    _scanner_configuration_pins(selected)
    return selected


def _existing_blocked_or_unavailable(identifier, selected):
    # Existing ledger state is never replaced or overridden by an ephemeral scan.
    files,_,attempts=scan_services.models()
    if attempts.objects.filter(file_id=identifier,status="BLOCKED").exists():
        return True
    size=files.objects.filter(pk=identifier).values_list("size",flat=True).first()
    if size is None:return False
    try:
        scan_services._current(identifier,size,selected)
    except scan_services.UploadSecurityDenied:
        return True
    return False


def _form(request, *, storage=False):
    if request.method!="POST" or request.content_type!="multipart/form-data":
        raise ArchiveError("wrong_form")
    fields={"csrfmiddlewaretoken","synthetic"}
    if storage: fields|={"action","namespace","confirm","expected_digest"}
    if set(request.POST)!=fields or any(
        len(request.POST.getlist(k))!=1 for k in request.POST
    ) or request.POST["synthetic"]!="yes" or set(request.FILES)!={"bundle"} or len(request.FILES.getlist("bundle"))!=1:
        raise ArchiveError("wrong_form")
    if storage and (request.POST["action"]!="store" or request.POST["confirm"]!="yes"
                    or re.fullmatch(r"[0-9a-f]{64}",request.POST["expected_digest"]) is None):
        raise ArchiveError("wrong_form")
    upload=request.FILES["bundle"]
    if not 0<upload.size<=MAX_BYTES:raise ArchiveError("native_archive_size")
    data=upload.read(MAX_BYTES+1)
    if len(data)!=upload.size:raise ArchiveError("native_archive_size")
    if storage and sha256(data).hexdigest()!=request.POST["expected_digest"]:
        raise ArchiveError("wrong_digest")
    return data


def _storage_enabled():
    from apps.written_archive import services
    try:
        services.policy()
        return True
    except cases.CaseConflict:
        return False


def _review_enabled():
    from apps.written_archive import review
    if not _storage_enabled():
        return False
    try:
        review._policy()
        return True
    except cases.CaseConflict:
        return False


def _image_enabled():
    from apps.written_archive import image_projection
    if not _storage_enabled():
        return False
    try:
        image_projection._policy()
        return True
    except cases.CaseConflict:
        return False


def _image_forms(result):
    """Exact placements from an already authorized, freshly verified batch only."""
    from apps.written_archive import contract
    receipt,preview=result["receipt"],result["preview"]
    assets={asset["id"]:asset for asset in preview["assets"]}
    forms=[]
    for record in preview["records"]:
        digest=contract.digest(contract.canonical(record))
        for section in ("question","answer"):
            for block in record[section]:
                if block["type"]=="image":
                    asset=assets[block["asset_id"]]
                    if len(forms)>=256:
                        return forms,True
                    forms.append(dict(namespace=receipt["namespace"],
                        producer_batch_id=receipt["producer_batch_id"],
                        raw_sha256=receipt["raw_sha256"],receipt_digest=receipt["receipt_digest"],
                        source_row_id=record["id"],record_sha256=digest,
                        section=section,block_id=block["id"],asset_id=asset["id"],
                        asset_sha256=asset["sha256"]))
    return forms,False


def _record_image_forms(result):
    """Only placements and immutable record digest already disclosed to this reader."""
    forms=[]
    for section in ("question","answer"):
        for block in result["record"][section]:
            if block["type"]=="image":
                if len(forms)>=256:
                    return forms,True
                forms.append(dict(namespace=result["namespace"],
                    source_row_id=result["source_row_id"],record_sha256=result["record_sha256"],
                    section=section,block_id=block["id"],asset_id=block["asset_id"]))
    return forms,False


def _plan_forms(result):
    """Only already disclosed exact batch rows, bounded like image placements."""
    from apps.written_archive import contract
    receipt,preview=result["receipt"],result["preview"]
    records=preview["records"]
    return [
        dict(namespace=receipt["namespace"],producer_batch_id=receipt["producer_batch_id"],
             raw_sha256=receipt["raw_sha256"],receipt_digest=receipt["receipt_digest"],
             source_row_id=record["id"],record_sha256=contract.digest(contract.canonical(record)))
        for record in records[:256]
    ],len(records)>256


def _plan_action(request,scope):
    from apps.written_archive import services
    action=request.POST.get("action")
    keys={"namespace","source_row_id","record_sha256"}
    if action=="plan_record":
        keys|={"producer_batch_id","raw_sha256","receipt_digest"}
        project=services.plan_record
    elif action=="plan_selected_record":
        project=services.plan_selected_record
    else:
        raise ArchiveError("wrong_form")
    fields=keys|{"csrfmiddlewaretoken","action","synthetic"}
    if (request.content_type!="application/x-www-form-urlencoded" or request.FILES
        or set(request.POST)!=fields or any(len(request.POST.getlist(k))!=1 for k in request.POST)
        or request.POST["synthetic"]!="yes"):
        raise ArchiveError("wrong_form")
    exact={key:request.POST[key] for key in keys}
    scope.recheck()
    result=project(**exact,provider=scope.provider,subject_id=scope.actor.subject_id,
        synthetic_fixtures_only=True,request_pins=scope.pins)
    plan=result["plan"]
    # The service checks the exact record, current independent PLAN_CANONICAL
    # mandate and scan. Render only the selected row and its related metadata.
    if (plan["status"]!="PLAN_ONLY_REVIEW_REQUIRED" or len(plan["records"])!=1
        or plan["namespace"]!=exact["namespace"]
        or any(plan["records"][0][key]!=exact[key] for key in ("source_row_id","record_sha256"))
        or any(plan[key] is not False for key in ("case_creation_authorized","answer_creation_authorized",
                "scientific_approval","publication_authorized","source_rights_verified"))):
        _fail()
    if action=="plan_record":
        if (result["receipt_digest"]!=exact["receipt_digest"]
            or any(plan[key]!=exact[key] for key in ("producer_batch_id","raw_sha256"))):
            _fail()
        extra={"plan_exact":exact}
    else:
        if (set(result)!={"plan"} or plan["schema"]!="written-fatwa-record-plan-projection.v1"
            or any(key in plan for key in ("producer_batch_id","raw_sha256","manifest_sha256","receipt_digest"))
            or "ordinal" in plan["records"][0]):
            _fail()
        extra={"record_plan_form":exact,"record_plan_only":True}
    entry=plan["records"][0]
    context={**_context(),**extra,"canonical_plan":plan,
             "plan_entry":entry,"records":[entry["source_record"]]}
    response=private(render(request,"operational_workspace/written_archive.html",context))
    scope.recheck()
    sessions.retain_final_guard(scope.pins,failure=cases.CaseConflict,
                                code="written_archive_response_unavailable")
    return response



def _image_response(result):
    png=result["image"]
    if (result["media_type"]!="image/png" or result["projection_kind"]!="PRIVATE_RASTER_DERIVATIVE"
        or type(png) is not bytes or not 8<len(png)<=MAX_BYTES or not png.startswith(bytes.fromhex("89504e470d0a1a0a"))
        or sha256(png).hexdigest()!=result["derivative_sha256"]):
        _fail()
    response=private(HttpResponse(png,content_type="image/png"))
    response["Content-Security-Policy"]="default-src 'none'; sandbox; base-uri 'none'; frame-ancestors 'none'"
    response["Content-Disposition"]='inline; filename="archive-image.png"'
    response["Referrer-Policy"]="no-referrer"
    response["Cross-Origin-Resource-Policy"]="same-origin"
    return response


def _image_action(request,scope):
    from apps.written_archive import image_projection
    action=request.POST.get("action")
    keys={"namespace","source_row_id","record_sha256","section","block_id","asset_id"}
    if action=="view_image":
        keys|={"producer_batch_id","raw_sha256","receipt_digest","asset_sha256"}
        project=image_projection.read_image
    elif action=="view_record_image":
        project=image_projection.read_record_image
    else:
        raise ArchiveError("wrong_form")
    fields=keys|{"csrfmiddlewaretoken","action","synthetic"}
    if (request.content_type!="application/x-www-form-urlencoded" or request.FILES
        or set(request.POST)!=fields or any(len(request.POST.getlist(k))!=1 for k in request.POST)
        or request.POST["synthetic"]!="yes"):
        raise ArchiveError("wrong_form")
    scope.recheck()
    result=project(**{key:request.POST[key] for key in keys},
        provider=scope.provider,subject_id=scope.actor.subject_id,
        synthetic_fixtures_only=True,request_pins=scope.pins)
    response=_image_response(result)
    scope.recheck()
    sessions.retain_final_guard(scope.pins,failure=cases.CaseConflict,
                                code="written_archive_response_unavailable")
    return response


def _partition_enabled():
    return getattr(settings, "FATWA_WRITTEN_ARCHIVE_BULK_ENABLED", False) is True


def _context():
    storage = _storage_enabled()
    return {"storage_enabled": storage, "review_enabled": _review_enabled(),
            "partition_enabled": storage and _partition_enabled()}


def _partition_action(request, scope):
    from apps.written_archive import bulk, contract
    from tools.written_fatwa_preview.native_transport import MAX_TRANSPORT_BYTES, decode_transport

    fields = {"csrfmiddlewaretoken", "action", "synthetic", "namespace", "confirm", "expected_digest"}
    if (not _partition_enabled() or request.content_type != "multipart/form-data"
            or set(request.POST) != fields
            or any(len(request.POST.getlist(key)) != 1 for key in fields)
            or request.POST["synthetic"] != "yes" or request.POST["confirm"] != "yes"
            or re.fullmatch(r"[0-9a-f]{64}", request.POST["expected_digest"]) is None
            or set(request.FILES) != {"partition"} or len(request.FILES.getlist("partition")) != 1):
        raise ArchiveError("wrong_form")
    upload = request.FILES["partition"]
    if not 0 < upload.size <= MAX_TRANSPORT_BYTES:
        raise ArchiveError("archive_partition_transport_size")
    raw = upload.read(MAX_TRANSPORT_BYTES + 1)
    if len(raw) != upload.size or sha256(raw).hexdigest() != request.POST["expected_digest"]:
        raise ArchiveError("wrong_digest")
    # Transport parsing does not interpret or unpack any ZIP. The bulk service
    # receives the exact parts and rechecks ordered hashes/lineage and the
    # independent aggregate and per-part grants before any native write.
    supplied = decode_transport(raw)
    scope.recheck()
    result = bulk.stage_partition(
        namespace=request.POST["namespace"], parts=supplied.parts, lineage=supplied.lineage,
        provider=scope.provider, subject_id=scope.actor.subject_id,
        synthetic_fixtures_only=True, request_pins=scope.pins,
    )
    if (result["status"] != "REVIEW_REQUIRED"
            or result["lineage_sha256"] != contract.digest(contract.canonical(supplied.lineage))
            or result["producer_asserted_parent_sha256"] != supplied.lineage["parent_sha256"]
            or result["ordered_record_ids"] != supplied.lineage["ordered_record_ids"]
            or len(result["parts"]) != len(supplied.parts)
            or any(result[key] is not False for key in (
                "parent_bytes_verified", "source_rights_verified",
                "scientific_approval", "publication_authorized"))):
        _fail()
    for receipt, line in zip(result["parts"], supplied.lineage["parts"], strict=True):
        if (receipt["namespace"] != request.POST["namespace"]
                or receipt["status"] != "REVIEW_REQUIRED"
                or receipt["producer_batch_id"] != line["batch_id"]
                or receipt["raw_sha256"] != line["sha256"]
                or receipt["manifest_sha256"] != line["manifest_sha256"]
                or receipt["raw_size"] != line["size"]
                or receipt["record_count"] != len(line["record_ids"])
                or any(receipt[key] is not False for key in (
                    "source_rights_verified", "scientific_approval", "publication_authorized"))):
            _fail()
    response = private(render(request, "operational_workspace/written_archive.html", {
        **_context(), "partition_receipt": result,
    }))
    scope.recheck()
    sessions.retain_final_guard(scope.pins, failure=cases.CaseConflict,
                                code="written_archive_response_unavailable")
    return response


def _review_action(request,scope):
    from apps.written_archive import review
    action=request.POST.get("action")
    selected=action in {"append_selected_review","read_selected_history"}
    append=action in {"append_review","append_selected_review"}
    keys={"namespace","source_row_id","record_sha256"}
    if not selected:
        keys|={"producer_batch_id","receipt_digest"}
    fields=keys|{"csrfmiddlewaretoken","action","synthetic"}
    if append:
        fields|={"previous_digest","kind","finding","confirm"}
    elif action not in {"read_history","read_selected_history"}:
        raise ArchiveError("wrong_form")
    if (request.content_type!="application/x-www-form-urlencoded" or request.FILES
        or set(request.POST)!=fields or any(len(request.POST.getlist(k))!=1 for k in request.POST)
        or request.POST["synthetic"]!="yes"
        or append and request.POST["confirm"]!="yes"):
        raise ArchiveError("wrong_form")
    exact={key:request.POST[key] for key in keys}
    common=dict(**exact,provider=scope.provider,subject_id=scope.actor.subject_id,
                synthetic_fixtures_only=True,request_pins=scope.pins)
    scope.recheck()
    context={"storage_enabled":True,"review_enabled":True}
    context["selected_review_exact" if selected else "review_exact"]=exact
    if append:
        project=review.append_selected_review if selected else review.append_review
        event=project(previous_digest=request.POST["previous_digest"],
                      kind=request.POST["kind"],finding=request.POST["finding"],**common)
        context["selected_review_event" if selected else "review_event"]=event
        context["review_predecessor"]=event["digest"]
    else:
        project=review.read_selected_history if selected else review.read_history
        history=project(**common)
        context["selected_review_history" if selected else "review_history"]=history
        context["review_predecessor"]=history["current_digest"]
    response=private(render(request,"operational_workspace/written_archive.html",context))
    scope.recheck()
    sessions.retain_final_guard(scope.pins,failure=cases.CaseConflict,
                                code="written_archive_response_unavailable")
    return response


def _storage_action(request,scope):
    from apps.written_archive import services
    services.policy()
    action=request.POST.get("action")
    if action == "store_partition":
        return _partition_action(request, scope)
    if action in {"append_review","read_history","append_selected_review","read_selected_history"}:
        return _review_action(request,scope)
    if action in {"view_image","view_record_image"}:
        return _image_action(request,scope)
    if action in {"plan_record","plan_selected_record"}:
        return _plan_action(request,scope)
    if action=="store":
        raw=_form(request,storage=True)
    else:
        if action not in {"read_batch","read_record"}:
            raise ArchiveError("wrong_form")
        key="producer_batch_id" if action=="read_batch" else "source_row_id"
        if (request.content_type!="application/x-www-form-urlencoded" or request.FILES
            or set(request.POST)!={"csrfmiddlewaretoken","synthetic","action","namespace",key}
            or any(len(request.POST.getlist(k))!=1 for k in request.POST)
            or request.POST["synthetic"]!="yes"):
            raise ArchiveError("wrong_form")
    common=dict(namespace=request.POST["namespace"],provider=scope.provider,
                subject_id=scope.actor.subject_id,synthetic_fixtures_only=True,
                request_pins=scope.pins)
    scope.recheck()
    context={"storage_enabled":True,"review_enabled":_review_enabled()}
    if action=="store":
        context["staged_receipt"]=services.stage(raw=raw,**common)
    elif action=="read_batch":
        result=services.read_batch(producer_batch_id=request.POST[key],**common)
        context.update(staged_receipt=result["receipt"],preview=result["preview"],records=result["preview"]["records"])
        context["plan_forms"],context["plan_forms_truncated"]=_plan_forms(result)
        if _image_enabled():
            context["image_forms"],context["image_forms_truncated"]=_image_forms(result)
    else:
        result=services.read_record(source_row_id=request.POST[key],**common)
        context["stored_record"]=result
        context["records"]=[result["record"]]
        context["record_plan_form"]={key:result[key] for key in ("namespace","source_row_id","record_sha256")}
        if context["review_enabled"]:
            context["selected_review_exact"]=context["record_plan_form"]
        if _image_enabled():
            context["record_image_forms"],context["record_image_forms_truncated"]=_record_image_forms(result)
    response=private(render(request,"operational_workspace/written_archive.html",context))
    scope.recheck()
    sessions.retain_final_guard(scope.pins,failure=cases.CaseConflict,
                                code="written_archive_response_unavailable")
    return response


def can_open(request,directory,actor,deadline):
    """Only advertise the optional workspace to a currently authorized principal."""
    if not enabled():return False
    try:
        scope=Scope(directory,actor,deadline,identity.RequestDirectory(directory,actor))
        scope.admit("OPEN",{})
        scope.recheck()
        sessions.retain_final_guard(scope.pins,failure=cases.CaseConflict,code="written_archive_response_unavailable")
        return True
    except (cases.CaseConflict,IdentityUnavailable,DatabaseError,MaintenanceUnavailable):
        return False


@mfa.native
@sensitive_post_parameters("synthetic","namespace","expected_digest","producer_batch_id","source_row_id","confirm","receipt_digest","record_sha256","previous_digest","kind","finding","raw_sha256","section","block_id","asset_id","asset_sha256")
@csrf_protect
def workspace(request):
    if not enabled():return denied("written_archive_unavailable",404)
    from .views import boundary
    refused=boundary(request,("GET","POST"))
    if refused is not None:return refused
    try:
        cases._guard(True)
        directory=getattr(settings,"FATWA_CASEWORK_IDENTITY_PROVIDER",None)
        actor,deadline=access.current(request,directory)
        scope=Scope(directory,actor,deadline,identity.RequestDirectory(directory,actor))
        scope.admit("OPEN",{})
        if request.method=="GET":
            response=private(render(request,"operational_workspace/written_archive.html",_context()))
            scope.recheck()
            sessions.retain_final_guard(scope.pins,failure=cases.CaseConflict,code="written_archive_response_unavailable")
            return response
        if "action" in request.POST:
            return _storage_action(request,scope)
        raw=_form(request)
        resource={"sha256":sha256(raw).hexdigest(),"size":len(raw)}
        scope.admit("SCAN",resource)
        selected=_scanner_selected()
        def current_scanner():
            scope.recheck()
            if _scanner_selected()!=selected:_fail()
        def blocked(digest):
            return _existing_blocked_or_unavailable(digest,selected)
        preview,receipt=prepare(raw,scanner=selected[3],policy=selected[1],
            allow_synthetic=selected[5],check=current_scanner,blocked=blocked)
        scope.admit("PREVIEW",{**resource,"batch_id":preview["batch_id"]})
        response=private(render(request,"operational_workspace/written_archive.html",{"preview":preview,"records":preview["records"],**_context()}))
        receipt.check()
        def final():
            try:
                scope.pins()
                if _scanner_selected()!=selected:_fail()
                receipt.pins()
                scope.pins()
                # The route/identity epoch check may have changed the exact
                # scanner spec even if the configured object is unchanged.
                if _scanner_selected()!=selected:_fail()
                # Every callback above has finished. Recheck actual route
                # and scanner configuration and receipt deadline without
                # callbacks before the preview can leave middleware.
                scope.configuration_pins()
                _scanner_configuration_pins(selected)
                require_current_deadlines(receipt)
            except ArchiveError as exc:raise cases.CaseConflict("written_archive_scan_changed") from exc
        final()
        sessions.retain_final_guard(final,failure=cases.CaseConflict,code="written_archive_response_unavailable")
        return response
    except (cases.CaseConflict,IdentityUnavailable,ArchiveError,SuspiciousOperation,ValueError,TypeError,KeyError):
        return denied("written_archive_unavailable",409)
    except (DatabaseError,SyntheticWriteDenied,MaintenanceUnavailable):
        return denied("written_archive_store_unavailable",503)

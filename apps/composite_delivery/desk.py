"""Current-case staff control surface over the existing composite engine.

No worker, sender, queue or signing key lives here. Source IDs are opaque recorded
references, never a guessed external API address or a choice of another recipient.
"""

import json
import uuid
from contextlib import contextmanager, nullcontext
from dataclasses import fields
from datetime import datetime
from hmac import compare_digest

from django.conf import settings
from django.utils import timezone

from apps.casework import delivery as legacy
from apps.casework import services as cases
from apps.delivery_planner.trusted_identity import canonical_plan_sha256
from apps.delivery_queue import approval_adapter as adapter
from apps.delivery_queue import services as queue
from apps.delivery_queue.author_handoff import decode_signed_response
from apps.delivery_queue.models import DeliveryAttempt, DeliveryIntent, ProviderSignatureEvidence
from apps.delivery_queue.signed_provider_receipts import (
    Ed25519ProviderEventVerifier,
    SignedProviderEvent,
)
from apps.platform_recovery.integration import mutation_context, mutation_service

from . import publication_proposal, retries, services
from .models import CompositeDelivery, CompositeRetry

KINDS = {
    "TEXT": "نص",
    "FILE": "ملف",
    "AUDIO": "صوت",
    "IMAGE": "صورة",
    "YOUTUBE_LINK": "رابط YouTube خارجي",
}
STATES = {
    "NOT_STAGED": "لم تُجهّز محاولة",
    "STAGED": "مجهز، لم يُرسل",
    "LEASED": "محجوز لمحاولة محلية",
    "SENT_UNCONFIRMED": "قبول المزود فقط؛ التسليم غير مؤكد",
    "DELIVERED": "أبلغ المزود عن التسليم",
    "FAILED_REQUIRES_REVIEW": "فشل يحتاج مراجعة بشرية",
    "UNKNOWN_REQUIRES_RECONCILIATION": "نتيجة غير محسومة",
}
SUMMARY_LABELS = {
    "STAGED": "جميع الأجزاء مجهزة ولم تُرسل",
    "IN_PROGRESS": "محاولات قيد المعالجة؛ التسليم غير مكتمل",
    "PARTIALLY_DELIVERED": "تسليم جزئي؛ بقية الأجزاء لم يثبت تسليمها",
    "PARTIALLY_FAILED": "تسليم جزئي مع فشل يحتاج مراجعة بشرية",
    "FAILED_REQUIRES_REVIEW": "فشل يحتاج مراجعة بشرية",
    "NEEDS_RECONCILIATION": "توجد نتائج غير محسومة تحتاج مطابقة",
    "DELIVERED": "أبلغ المزود عن تسليم جميع الأجزاء؛ تحقق التوقيع موضح أدناه",
}
REASONS = {
    "source_supports_part": "قدرات القناة تغطي هذا الجزء",
    "text_segmentation_required": "النص يتجاوز قدرة القناة؛ يلزم قرار بشري بشأن التقسيم",
    "unsupported_source_media": "القناة لا تقبل نوع هذا الجزء",
    "signed_delivery_receipts_unavailable": "القناة لا توفر إيصالات تسليم موقّعة",
    "unsupported_mime_or_size": "صيغة الملف أو حجمه خارج قدرة القناة",
}
BLOCKED = {
    "current_mufti_approval_required": "يلزم اعتماد بشري حالي للجواب وجميع أجزائه.",
    "composite_manifest_required": "هذا المكتب مخصص للجواب المركب؛ افتح مسار النص المعتمد للقضية.",
    "source_origin_schema_unavailable": "تعذر التحقق من أصل المصدر؛ لا تُستخدم قناة بديلة.",
    "source_origin_unavailable": "أصل القناة أو ربطه غير محسوم؛ يلزم حسم الربط في مكتب الاستقبال.",
    "source_origin_inconsistent": "أصل القناة أو ربطه غير محسوم؛ يلزم حسم الربط في مكتب الاستقبال.",
    "channel_capabilities_unavailable": "قدرات القناة غير متاحة للتحقق؛ التجهيز متوقف.",
    "invalid_synthetic_channel_capabilities": "قدرات القناة غير معتمدة لهذه التجربة؛ التجهيز متوقف.",
}
PROVIDER_BUNDLE_SCHEMA = "fatwa.composite-provider-evidence.v1"


def _origin(case):
    origin = cases._delivery_origin_for_locked_case(case)
    result = {
        **origin,
        "label": {
            "WEBSITE": "الموقع",
            "website": "الموقع",
            "telegram": "Telegram",
            "youtube": "YouTube",
        }.get(origin["channel"], origin["channel"]),
    }
    if case.source.source_event_id.startswith("source:"):
        # The canonical helper above verifies identity, raw hash and case binding.
        from apps.source_case_intake.models import EvidenceBinding

        row = (
            EvidenceBinding.objects.select_related("receipt")
            .get(
                case=case,
                evidence__version=1,
                action="CREATED",
            )
            .receipt
        )
        result.update(
            {
                key: getattr(row, key)
                for key in (
                    "account",
                    "conversation",
                    "thread",
                    "message_id",
                    "sender",
                    "sha256",
                )
            }
        )
    else:
        result.update(message_id=case.source.source_event_id)
    return result


def _read_locked(case, subject_id, provider, selection_mode=None):
    base = {
        "public_ref": case.public_ref,
        "revision": case.revision,
        "evidence_version": case.evidence_version,
        "blocked": "",
        "parts": [],
    }
    try:
        prepared = services._prepare(case, subject_id, provider, selection_mode)
    except cases.CaseConflict as exc:
        if str(exc) not in BLOCKED:
            raise
        return {**base, "blocked": BLOCKED[str(exc)]}
    decision, manifest, capability, evidence, plan = prepared
    origin = _origin(case)
    fingerprint = canonical_plan_sha256(plan)
    binding = CompositeDelivery.objects.select_related("approval").filter(decision=decision).first()
    permission_valid, status, rows = False, None, {}
    permission = "لم يُسجل إذن مستقل موقّع لتجهيز هذه الخطة."
    if binding:
        try:
            services._bound(case, subject_id, provider)
        except cases.CaseConflict:
            return {
                **base,
                "blocked": "تغيّرت الخطة أو قدرات القناة بعد تسجيل الإذن. يلزم إصدار واعتماد جديدان؛ لا إعادة إرسال.",
                "origin": origin,
            }
        rows = {
            row.ordinal: row for row in DeliveryIntent.objects.filter(approval=binding.approval)
        }
        try:
            adapter._verify_current_claim(
                binding.approval,
                getattr(settings, "FATWA_CASE_DELIVERY_APPROVAL_VERIFIER", None),
                services._reader(case, subject_id, provider, prepared),
            )
            permission_valid = True
            permission = "إذن مستقل موقّع متحقق لهذه الخطة الحالية."
        except ValueError:
            permission = (
                "الإذن محفوظ، لكن صلاحيته الحالية غير متحققة أو انتهت؛ لا حجز جديد من هذا المكتب."
            )
        verifier = getattr(settings, "FATWA_COMPOSITE_DELIVERY_PROVIDER_VERIFIER", None)
        if isinstance(verifier, Ed25519ProviderEventVerifier):
            status = services.composite_status(
                case_id=case.pk,
                subject_id=subject_id,
                provider=provider,
                verifier=verifier,
                synthetic_fixtures_only=True,
            )
    status_parts = {p["ordinal"]: p for p in status["parts"]} if status else {}
    parts = []
    for part, step in zip(manifest["parts"], plan.steps, strict=True):
        row = rows.get(part["ordinal"])
        proof = status_parts.get(part["ordinal"], {})
        if proof.get("intent_key"):
            row = DeliveryIntent.objects.get(pk=proof["intent_key"])
        state = row.state if row else "NOT_STAGED"
        attempt = DeliveryAttempt.objects.filter(intent=row).first() if row else None
        expired = bool(state == "LEASED" and attempt and attempt.expires_at <= timezone.now())
        verified = proof.get("delivery_verified", False)
        if step.action != "READY_FOR_ADAPTER":
            action = REASONS.get(step.reason, "يلزم قرار بشري بشأن قدرة القناة.")
        elif expired:
            action = "انتهت مهلة المحاولة. طابق الحجوزات لتسجيلها غير محسومة، دون إعادة إرسال."
        elif state in {"UNKNOWN_REQUIRES_RECONCILIATION", "SENT_UNCONFIRMED", "LEASED"}:
            action = "طابق إيصال المزود الموقّع مع هذه المحاولة؛ لا تُنشئ محاولة أخرى."
        elif state == "FAILED_REQUIRES_REVIEW":
            action = (
                "راجع الفشل الموقّع واطلب إذنًا جديدًا لمحاولة هذا الجزء فقط؛ الحد ثلاث محاولات إضافية."
                if proof.get("may_retry")
                else "راجع سبب الفشل عبر المسار البشري؛ إعادة المحاولة ليست متاحة هنا."
            )
        elif state == "DELIVERED":
            action = (
                "لا إجراء مطلوب لهذا الجزء."
                if verified
                else "يلزم التحقق من دليل التسليم؛ الحالة وحدها ليست إثباتًا."
            )
        else:
            action = "بانتظار إذن مستقل وعامل تجريبي مخوّل؛ هذا المكتب لا يرسل."
        parts.append(
            {
                **part,
                "kind_label": KINDS[part["kind"]],
                "state": state,
                "state_label": STATES[state],
                "delivery_verified": verified,
                "capability_reason": REASONS.get(step.reason, "يلزم قرار بشري"),
                "supported": step.action == "READY_FOR_ADAPTER",
                "next_action": action,
                "expired": expired,
                "attempted": attempt is not None,
                "lease_expires_at": attempt.expires_at if attempt else None,
                "may_import": attempt is not None and state != "FAILED_REQUIRES_REVIEW",
                "envelope_sha256": row.payload_sha256 if row else step.idempotency_key,
                "may_retry": proof.get("may_retry", False),
                "parent_intent": row.pk if row else "",
                "request_id": str(uuid.uuid4()),
                "retry_count": proof.get("retry_count", 0),
                "retry_history": proof.get("retry_history", []),
            }
        )
    services._reader(case, subject_id, provider, prepared)(case.public_ref)
    return {
        **base,
        "origin": origin,
        "parts": parts,
        "selection_mode": manifest.get("selection_mode", "ALL"),
        "selection_label": "النص فقط"
        if manifest.get("selection_mode") == "TEXT_ONLY"
        else "جميع الأجزاء",
        "omitted_parts": [
            {**part, "kind_label": KINDS[part["kind"]]}
            for part in manifest.get("omitted_parts", [])
        ],
        "may_choose_text": getattr(settings, "FATWA_COMPOSITE_CHOICES_ENABLED", False) is True
        and not binding
        and any(p["kind"] == "AUDIO" for p in manifest["parts"]),
        "may_propose_publication": publication_proposal.offered(origin, manifest, plan),
        "plan_sha256": fingerprint,
        "answer_revision": evidence.answer_revision,
        "decision_id": str(decision.pk),
        "manifest_sha256": manifest["sha256"],
        "capability_sha256": capability,
        "plan_status": plan.status,
        "permission": permission,
        "permission_valid": permission_valid,
        "permission_expires_at": binding.approval.expires_at if binding else None,
        "staged": binding is not None,
        "status": status,
        "status_label": SUMMARY_LABELS[status["state"]] if status else "",
        "provider_verifier_available": status is not None if binding else False,
        "requires_human": plan.status != "PLANNED_NOT_SENT"
        or bool(status and status["human_action"]),
        "has_expired": any(p["expired"] for p in parts),
    }


@mutation_service
def read_delivery_desk(
    *, case_id, subject_id, provider, selection_mode=None, synthetic_fixtures_only=False
):
    services._enabled()
    with legacy._staff_case(case_id, subject_id, provider, synthetic_fixtures_only) as (case, _):
        return _read_locked(case, subject_id, provider, selection_mode)


def _report_facts(report):
    """Only browser-form nonce is per-render; all rendered evidence is compared."""
    from copy import deepcopy

    result = deepcopy(report)
    for part in result["parts"]:
        part.pop("request_id", None)
    return result


def _report_queue_pin(report):
    """Exact scoped original/retained plans, not global queue or bearer data."""
    from apps.delivery_queue.models import ApprovalClaim, ProviderReceipt, SignedDeliveryContext

    plans = set((report.get("status") or {}).get("retained_plans", []))
    if report.get("plan_sha256"):
        plans.add(report["plan_sha256"])
    intents = DeliveryIntent.objects.filter(plan_fingerprint__in=plans)
    return (
        list(ApprovalClaim.objects.filter(plan_fingerprint__in=plans).order_by("pk").values()),
        list(
            SignedDeliveryContext.objects.filter(approval__plan_fingerprint__in=plans)
            .order_by("pk")
            .values_list("pk", "envelope_sha256")
        ),
        list(intents.order_by("pk").values()),
        list(DeliveryAttempt.objects.filter(intent__in=intents).order_by("pk").values()),
        list(ProviderReceipt.objects.filter(intent__in=intents).order_by("pk").values()),
        list(
            ProviderSignatureEvidence.objects.filter(receipt__intent__in=intents)
            .order_by("pk")
            .values_list("pk", "envelope_sha256")
        ),
    )


@mutation_context
@contextmanager
def open_report_boundary(
    *, case_id, subject_id, provider, selection_mode=None, synthetic_fixtures_only=False
):
    """Retain the read-only native report across rendering and nested callbacks.

    Re-read the exact current report only after the optional choice/retry
    contexts and template have finished. Reverify positive historical proofs
    after domain callbacks, retaining only pure pins for outer session checks.
    No lease, sender, receipt import, retry or approval is created here.
    """
    from apps.answer_media.editor_boundary import head, identity_snapshot
    from apps.data_privacy.integration import projection
    from apps.delivery_queue.signed_provider_receipts import (
        audit_provider_reported_delivery,
        verify_stored_provider_evidence,
    )

    common = dict(
        case_id=case_id,
        subject_id=subject_id,
        provider=provider,
        selection_mode=selection_mode,
        synthetic_fixtures_only=synthetic_fixtures_only,
    )
    names = (
        "FATWA_CASEWORK_IDENTITY_PROVIDER",
        "FATWA_COMPOSITE_DELIVERY_CAPABILITIES",
        "FATWA_COMPOSITE_DELIVERY_PROVIDER_VERIFIER",
        "FATWA_CASE_DELIVERY_APPROVAL_VERIFIER",
    )
    objects = tuple(getattr(settings, name, None) for name in names)
    config = services._receipt_config_pins()
    verifier = objects[2]
    provider_trust = (
        retries._trust(verifier) if isinstance(verifier, Ed25519ProviderEventVerifier) else None
    )
    approval_trust = retries._approval_trust()
    # Older static synthetic verifiers never required a directory epoch.
    # A live key-status callback already requires this exact pure seam on import.
    directory_pin = (
        identity_snapshot(provider)
        if isinstance(verifier, Ed25519ProviderEventVerifier) and verifier._key_status is not None
        else None
    )
    with queue.synthetic_queue_atomic():
        with projection(atomic=False) as privacy_pin, cases._answer_use_boundary() as answer_pin:
            report = read_delivery_desk(**common)
            baseline = _report_facts(report)
            case_pin = head(case_id)
            queue_pin = _report_queue_pin(report)
            yield report
            fresh = read_delivery_desk(**common)
            if _report_facts(fresh) != baseline:
                raise cases.CaseConflict("composite_report_changed_during_render")
        # Domain/source callbacks are complete. Preserve historical receipt
        # issued/expiry semantics: evidence is verified at recorded_at, not now.
        answer_pin.verify_bytes()
        for part in baseline["parts"]:
            if part["delivery_verified"]:
                proofs = ProviderSignatureEvidence.objects.filter(
                    receipt__intent_id=part["parent_intent"], receipt__reported="DELIVERED"
                ).order_by("pk")[:4]
                if not any(
                    verify_stored_provider_evidence(receipt_reference=proof.pk, verifier=verifier)
                    for proof in proofs
                ):
                    raise cases.CaseConflict("composite_report_changed_during_render")
            if part["may_retry"]:
                # Existing retry eligibility binds its signed failure. Recheck
                # the same native proof, without reserving or staging a retry.
                retries._failure(DeliveryIntent.objects.get(pk=part["parent_intent"]), verifier)
        original_plan = (baseline.get("status") or {}).get("original_plan", {})
        if (
            original_plan.get("delivery_verified")
            and not audit_provider_reported_delivery(
                plan_fingerprint=original_plan["plan_sha256"], verifier=verifier
            ).cryptographically_verified_complete
        ):
            raise cases.CaseConflict("composite_report_changed_during_render")

        def final():
            if (
                any(
                    getattr(settings, name, None) is not value
                    for name, value in zip(names, objects)
                )
                or services._receipt_config_pins() != config
                or (provider_trust is not None and retries._trust(verifier) != provider_trust)
                or retries._approval_trust() != approval_trust
                or (directory_pin is not None and identity_snapshot(provider) != directory_pin)
                or head(case_id) != case_pin
                or _report_queue_pin(baseline) != queue_pin
                or any(
                    part["state"] == "LEASED"
                    and (part["lease_expires_at"] <= timezone.now()) != part["expired"]
                    for part in baseline["parts"]
                )
            ):
                raise cases.CaseConflict("composite_report_changed_during_render")
            answer_pin.final_pins()
            privacy_pin.final_pins()

        final()
        from apps.staff_sessions.integration import retain_final_guard

        retain_final_guard(
            final, failure=cases.CaseConflict, code="composite_report_response_unavailable"
        )


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("non_json_numeric_constant")


def decode_provider_bundle(raw):
    """Bounded offline worker handoff; secrets never returned to HTML or audit notes."""
    try:
        if type(raw) is not str or not 1 <= len(raw.encode()) <= 16000:
            raise ValueError()
        data = json.loads(
            raw,
            object_pairs_hook=_unique,
            parse_constant=_reject_constant,
        )
        if type(data) is not dict or set(data) != {"schema", "part_id", "lease", "event"}:
            raise ValueError()
        if data["schema"] != PROVIDER_BUNDLE_SCHEMA or type(data["part_id"]) is not str:
            raise ValueError()
        lease = data["lease"]
        if type(lease) is not dict or set(lease) != {f.name for f in fields(queue.WorkerLease)}:
            raise ValueError()
        lease = dict(lease)
        lease["expires_at"] = datetime.fromisoformat(lease["expires_at"].replace("Z", "+00:00"))
        if not queue._utc(lease["expires_at"]):
            raise ValueError()
        if (
            not queue._hex(lease["intent_key"])
            or not queue._ref(lease["owner"])
            or type(lease["token"]) is not str
            or not 32 <= len(lease["token"]) <= 128
        ):
            raise ValueError()
        event = SignedProviderEvent(**data["event"])
        if any(
            (
                type(getattr(event, field.name)) is not int
                or not 1 <= getattr(event, field.name) <= 16
            )
            if field.name == "ordinal"
            else (
                type(getattr(event, field.name)) is not str or len(getattr(event, field.name)) > 512
            )
            for field in fields(SignedProviderEvent)
        ):
            raise ValueError()
        return data["part_id"], queue.WorkerLease(**lease), event
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, UnicodeError) as exc:
        raise cases.CaseConflict("invalid_provider_bundle") from exc


@mutation_context
@contextmanager
def receipt_boundary(
    *,
    case_id,
    subject_id,
    provider,
    response_json,
    selection_mode=None,
    synthetic_fixtures_only=False,
):
    """Retain signed receipt evidence until the native desk commit, after render.

    Existing receipt service checks already protect its savepoint. The desk and
    optional choice/retry contexts can run additional callbacks after that
    service returns. Nothing may commit until the same configured verifier
    revalidates the signed event through the outermost owned transaction.
    """
    config = services._receipt_config_pins()
    _, _, event = decode_provider_bundle(response_json)
    verifier = getattr(settings, "FATWA_COMPOSITE_DELIVERY_PROVIDER_VERIFIER", None)
    retry_trust = (
        (retries._trust(verifier), retries._approval_trust()) if retries.enabled() else None
    )

    def final_check():
        if services._receipt_config_pins() != config:
            raise cases.CaseConflict("composite_context_changed")
        if retry_trust is not None:
            retries._enabled()
            if (retries._trust(verifier), retries._approval_trust()) != retry_trust:
                raise cases.CaseConflict("composite_retry_trust_changed")

    with legacy._provider_event_commit_boundary(
        event, verifier, provider, synthetic_fixtures_only, final_check=final_check
    ):
        with legacy._staff_case(case_id, subject_id, provider, synthetic_fixtures_only) as (
            case,
            _,
        ):
            prepared = services._prepare(case, subject_id, provider, selection_mode)
            yield
            services._reader(case, subject_id, provider, prepared)(case.public_ref)


@mutation_service
def apply_desk_action(
    *,
    case_id,
    subject_id,
    provider,
    action,
    revision,
    evidence_version,
    plan_sha256,
    response_json="",
    part_id="",
    parent_intent="",
    request_id="",
    selection_mode=None,
    synthetic_fixtures_only=False,
):
    """Optimistic case/plan check and action occur under the same case/queue locks."""
    services._enabled()
    if action in {
        "composite_stage",
        "composite_reconcile",
        "composite_retry_export",
        "composite_retry_stage",
    } and not isinstance(
        getattr(settings, "FATWA_COMPOSITE_DELIVERY_PROVIDER_VERIFIER", None),
        Ed25519ProviderEventVerifier,
    ):
        raise cases.CaseConflict("composite_provider_verifier_unavailable")
    receipt = (
        receipt_boundary(
            case_id=case_id,
            subject_id=subject_id,
            provider=provider,
            response_json=response_json,
            selection_mode=selection_mode,
            synthetic_fixtures_only=synthetic_fixtures_only,
        )
        if action == "composite_receipt"
        else nullcontext()
    )
    with (
        receipt,
        legacy._staff_case(case_id, subject_id, provider, synthetic_fixtures_only) as (case, _),
    ):
        cases._versions(case, revision, evidence_version)
        prepared = services._prepare(case, subject_id, provider, selection_mode)
        if not queue._hex(plan_sha256) or not compare_digest(
            plan_sha256,
            canonical_plan_sha256(prepared[4]),
        ):
            raise cases.CaseConflict("composite_plan_changed")
        common = dict(
            case_id=case_id, subject_id=subject_id, provider=provider, synthetic_fixtures_only=True
        )
        if action == "composite_publication_proposal":
            return publication_proposal.prepare(case, prepared)
        if action in {"composite_retry_export", "composite_retry_stage"}:
            request = retries.prepare_retry(
                **common, parent_intent=parent_intent, request_id=request_id
            )
            if request["retry"]["part"]["id"] != part_id:
                raise cases.CaseConflict("composite_retry_part_mismatch")
            if action == "composite_retry_export":
                return request
            digest, receipt = decode_signed_response(response_json)
            if not compare_digest(digest, request["plan_sha256"]):
                raise cases.CaseConflict("composite_retry_plan_changed")
            retries.stage_retry(
                **common,
                parent_intent=parent_intent,
                request_id=request_id,
                receipt=receipt,
                verify_receipt=getattr(settings, "FATWA_CASE_DELIVERY_APPROVAL_VERIFIER", None),
            )
            return "سُجل إذن جديد لمحاولة الجزء الفاشل وحده؛ بقي سجل الفشل السابق محفوظًا. لم يحدث إرسال."
        if action == "composite_stage":
            digest, receipt = decode_signed_response(response_json)
            if not compare_digest(digest, plan_sha256):
                raise cases.CaseConflict("composite_plan_changed")
            services.stage_composite_delivery(
                **common,
                receipt=receipt,
                verify_receipt=getattr(settings, "FATWA_CASE_DELIVERY_APPROVAL_VERIFIER", None),
                selection_mode=selection_mode,
            )
            return "سُجلت خطة الأجزاء المختارة بإذن مستقل. لم يحدث إرسال."
        if action == "composite_receipt":
            bundle_part, lease, event = decode_provider_bundle(response_json)
            part = next((p for p in prepared[1]["parts"] if p["id"] == part_id), None)
            logical_ordinal = event.ordinal
            retry = CompositeRetry.objects.filter(
                approval__plan_fingerprint=event.plan_fingerprint
            ).first()
            if retry is not None:
                if retry.delivery_id != prepared[0].pk or event.ordinal != 1:
                    raise cases.CaseConflict("composite_retry_part_mismatch")
                logical_ordinal = retry.logical_ordinal
            if part is None or bundle_part != part_id or logical_ordinal != part["ordinal"]:
                raise cases.CaseConflict("composite_part_mismatch")
            services.record_composite_event(
                **common,
                lease=lease,
                event=event,
                verifier=getattr(settings, "FATWA_COMPOSITE_DELIVERY_PROVIDER_VERIFIER", None),
            )
            return "حُفظ الإيصال الموقّع للجزء المحدد؛ لم تُنشأ محاولة جديدة."
        if action == "composite_reconcile":
            result = services.reconcile_composite_timeouts(**common)
            return f"سُجلت {result['unresolved_parts']} محاولة منتهية كغير محسومة؛ لا إعادة إرسال."
        if action == "composite_export":
            return services.prepare_composite_delivery(**common, selection_mode=selection_mode)
        raise cases.CaseConflict("unknown_composite_action")

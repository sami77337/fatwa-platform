"""One human source-binding admission, not a general stale-source projection.

A case correlation consumes an exact earlier unbound receipt. Its existing
classification must never become a grant on the newly bound source.
"""

from hashlib import sha256

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.casework.models import CaseSource
from apps.data_privacy import services as privacy
from apps.data_privacy.catalog import digest, locate
from apps.record_suppression import store as suppression
from apps.record_suppression.catalog import SuppressionDenied

from .models import EvidenceBinding, SourceReceipt


def _raw_pin(row):
    raw = bytes(row.raw)
    if sha256(raw).hexdigest() != row.sha256:
        raise privacy.PrivacyDenied("privacy_source_changed")
    return (
        raw,
        row.sha256,
        row.original_text,
        row.message_key,
        row.requester_key,
        row.source,
        row.account,
        row.event_key,
        row.event_id,
        row.message_id,
        row.conversation,
        row.thread,
        row.sender,
        row.display_name,
        row.parent_id,
        digest(row.attachments),
        row.problem,
        row.received_at,
    )


def _binding_pin(row):
    binding = EvidenceBinding.objects.filter(receipt=row).select_related("case", "evidence").first()
    if binding is None:
        return None
    if (
        binding.message_key != row.message_key
        or binding.evidence.case_id != binding.case_id
        or binding.evidence.text != row.original_text
        or binding.evidence.text_sha256 != sha256(row.original_text.encode()).hexdigest()
    ):
        raise privacy.PrivacyDenied("privacy_source_binding_changed")
    return (
        str(binding.case_id),
        binding.case.public_ref,
        str(binding.evidence_id),
        binding.evidence.version,
        binding.action,
        binding.subject_id,
        binding.provider_id,
        binding.auth_epoch,
        binding.review_note,
    )


class SourceBindingAdmission:
    """Retain an exact authorized old read for one intended correlation only."""

    def __init__(self, row, *, actor, provider):
        if not connection.in_atomic_block:
            raise privacy.PrivacyDenied("privacy_source_binding_transaction_required")
        self.identifier = str(row.pk)
        self.actor, self.provider_id = actor, provider.provider_id
        self.raw_pin = _raw_pin(row)
        self.old = locate("SOURCE_RECEIPT", self.identifier)
        # Match the graph lock order used by classification and downstream
        # FOLLOWUP dependencies before taking the receipt privacy lock.
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(546131,1)")
        privacy._lock(self.old)
        if self.old.case_id is not None or locate("SOURCE_RECEIPT", self.identifier) != self.old:
            raise privacy.PrivacyDenied("privacy_source_binding_changed")
        self.expected = self.old
        self.expected_binding = None
        self.flag = (type(getattr(settings, "FATWA_DATA_PRIVACY_ENABLED", None)), privacy.enabled())
        self.suppression_config = suppression.configuration()
        self.suppression_snapshot = suppression.snapshot()
        self.selected = self.principal = self.classification = self.deadline = None
        if privacy.enabled():
            self.selected = privacy.policy()
            self.principal = privacy.staff_principal(provider, actor)
            self.classification = privacy.current(self.old)
            self.deadline = privacy._permission(
                self.selected, self.principal, self.old, self.classification.level, "READ"
            )
        elif privacy.recorded("SOURCE_RECEIPT", self.identifier):
            raise privacy.PrivacyDenied("privacy_recorded_policy_required")
        self.final_pins()

    def _suppression_pins(self):
        if suppression.configuration() != self.suppression_config:
            raise SuppressionDenied("suppression_configuration_changed")
        saved = self.suppression_snapshot
        if saved is None:
            if suppression.configured() is not None:
                raise SuppressionDenied("suppression_configuration_changed")
            return
        saved.final_pins()
        receipt = saved.heads.get(("SOURCE_RECEIPT", self.identifier))
        if receipt is not None:
            if receipt["state"] == "SOFT_DELETED":
                raise SuppressionDenied("suppression_material_unavailable")
            # Existing suppression decisions pin the old source version; this
            # operation may not migrate that historical journal to a new pin.
            raise SuppressionDenied("suppression_source_binding_requires_review")
        if self.expected.case_id:
            bound = saved.heads.get(("CASE", self.expected.case_id))
            if bound is not None and (
                bound["state"] == "SOFT_DELETED"
                or bound["source_digest"] != locate("CASE", self.expected.case_id).source_digest
            ):
                raise SuppressionDenied("suppression_material_unavailable")

    def callbacks(self):
        if self.selected is not None:
            # Only the prebinding read is reauthorized. It never authorizes
            # projecting the new case, source or requester capability.
            deadline = privacy._permission(
                self.selected, self.principal, self.old, self.classification.level, "READ"
            )
            identity = privacy._identity_callbacks(self.principal)
            self.deadline = min(self.deadline, deadline, identity)

    def final_pins(self):
        if (
            type(getattr(settings, "FATWA_DATA_PRIVACY_ENABLED", None)),
            privacy.enabled(),
        ) != self.flag:
            raise privacy.PrivacyDenied("privacy_configuration_changed")
        self._suppression_pins()
        row = SourceReceipt.objects.get(pk=self.identifier)
        if (
            _raw_pin(row) != self.raw_pin
            or locate("SOURCE_RECEIPT", self.identifier) != self.expected
            or _binding_pin(row) != self.expected_binding
        ):
            raise privacy.PrivacyDenied("privacy_source_binding_changed")
        if self.selected is not None:
            privacy.assert_policy(self.selected)
            privacy._identity_pins(self.principal)
            history = privacy.history(self.old)
            if not history or history[-1].digest != self.classification.digest:
                raise privacy.PrivacyDenied("privacy_classification_changed")
            if timezone.now() >= self.deadline:
                raise privacy.PrivacyDenied("privacy_permission_expired")
        elif privacy.recorded("SOURCE_RECEIPT", self.identifier):
            raise privacy.PrivacyDenied("privacy_classification_changed")

    def complete(self, result, *, action=None, target_case_id=None, review_note=None):
        row = SourceReceipt.objects.get(pk=self.identifier)
        binding = _binding_pin(row)
        if result["status"] in {"CREATED", "FOLLOWUP"}:
            expected_action = "CREATED" if action == "NEW_CASE" else action or "CREATED"
            if (
                binding is None
                or binding[0] != str(result["case_id"])
                or binding[1] != result["public_ref"]
                or binding[3] != result["evidence_version"]
                or binding[4] != expected_action
                or (target_case_id is not None and binding[0] != str(target_case_id))
            ):
                raise privacy.PrivacyDenied("privacy_source_binding_changed")
            if action is not None and binding[5:] != (
                self.actor.subject_id,
                self.provider_id,
                self.actor.auth_epoch,
                review_note,
            ):
                raise privacy.PrivacyDenied("privacy_source_binding_changed")
            if binding[4] == "CREATED":
                original = CaseSource.objects.filter(case_id=binding[0]).first()
                if (
                    original is None
                    or original.source_event_id != "source:" + self.identifier
                    or original.original_question != row.original_text
                    or original.question_sha256 != sha256(row.original_text.encode()).hexdigest()
                    or original.case.requester_id != row.requester_key
                    or original.case.idempotency_key != "source:" + row.message_key
                    or binding[3] != 1
                ):
                    raise privacy.PrivacyDenied("privacy_source_binding_changed")
            self.expected = locate("SOURCE_RECEIPT", self.identifier)
            if (
                self.expected.case_id != binding[0]
                or self.expected.case_ref != binding[1]
                or self.expected.source_digest
                != digest(["SOURCE_RECEIPT", self.identifier, row.sha256, binding[0]])
            ):
                raise privacy.PrivacyDenied("privacy_source_binding_changed")
            self.expected_binding = binding
        elif binding is not None or action is not None:
            raise privacy.PrivacyDenied("privacy_source_binding_changed")
        self.callbacks()
        self.final_pins()
        for guard in privacy.SCOPES.get():
            guard.uses.append(self)
        if self.selected is not None and binding is not None:
            # Existing UI displays a one-time opaque acknowledgement. No case
            # scope, new source read, classification or requester token follows.
            return {
                "receipt_id": self.identifier,
                "status": result["status"],
                "public_ref": binding[1],
                "token": None,
            }
        return result

"""Reusable synthetic fixtures for durable rerank audit and recovery."""

from django.test import override_settings

from .models import CandidateBatch, RerankAuditEntry
from .rerank import rerank
from .rerank_audit import DatabaseRerankAudit, RerankAuditReadAuthority
from .test_rerank import RankAdapter, RankAuthority


class ReadFixtureAuthority(RerankAuditReadAuthority):
    def __init__(self, case_ref, attempt_id, admission_digest, final_digest):
        self.pins = (case_ref, attempt_id, admission_digest, final_digest)
        self.revoked, self.epoch = False, 0

    def projection_epoch(self):
        return repr((self.pins, self.revoked, self.epoch))

    def permits(self, **values):
        return (
            not self.revoked
            and values["provider_id"] == "synthetic-publication-directory"
            and values["subject_id"] == "editor"
            and values["auth_epoch"] == "epoch-1"
            and tuple(values[key] for key in (
                "case_ref", "attempt_id", "admission_digest", "final_digest"
            )) == self.pins
        )


def seed_rerank_audit(fixture, run_id):
    batch = CandidateBatch.objects.get(run_id=run_id)
    with override_settings(
        FATWA_AI_CITATION_RERANK_ENABLED=True,
        FATWA_AI_RERANK_AUTHORITY=RankAuthority(fixture.receipt, batch),
        FATWA_AI_RERANK_PROVIDER=RankAdapter(),
        FATWA_AI_RERANK_AUDIT=DatabaseRerankAudit(),
        FATWA_AI_RERANK_AUDIT_DURABLE_ENABLED=True,
    ):
        result = rerank(
            **fixture.common,
            run_id=run_id,
            expected_batch_digest=batch.digest,
            query="عبارة محددة",
        )
    attempt_id = result["audit_attempt_id"]
    rows = {
        row.stage: row for row in RerankAuditEntry.objects.filter(attempt_id=attempt_id)
    }
    return dict(
        attempt_id=attempt_id,
        admission_digest=rows["ADMISSION"].digest,
        final_digest=rows["FINAL"].digest,
        rank_digest=rows["FINAL"].rank_digest,
    )

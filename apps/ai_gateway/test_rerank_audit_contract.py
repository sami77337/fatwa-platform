"""Dependency-free audit validation tests; no data, DB or provider calls."""

import unittest
from dataclasses import replace
from uuid import uuid4

from .contract import ProviderSpec
from .rerank_audit_contract import audit_fields
from .rerank_contract import PROMPT_VERSION, SCHEMA_VERSION, TASK, TASK_VERSION, AuditEvent


class RerankAuditContractTests(unittest.TestCase):
    def setUp(self):
        self.event = AuditEvent(
            str(uuid4()), TASK, TASK_VERSION, PROMPT_VERSION, SCHEMA_VERSION,
            ProviderSpec("private-config-key", "fixture-model", "v1", "a1", "SYNTHETIC"),
            "a" * 64, "ADMITTED", "", run_id=str(uuid4()), batch_digest="b" * 64,
        )

    def test_metadata_only_profile_and_exact_batch_pins(self):
        values = audit_fields(self.event)
        self.assertEqual(values["stage"], "ADMISSION")
        self.assertEqual(values["run_id"], self.event.run_id)
        self.assertEqual(values["batch_digest"], "b" * 64)
        self.assertEqual(values["context_digest"], "a" * 64)
        self.assertEqual(values["model_id"], "fixture-model")
        self.assertEqual(len(values["profile_digest"]), 64)
        self.assertNotIn("private-config-key", repr(values))
        self.assertNotIn("provider_key", values)
        self.assertNotEqual(
            values["profile_digest"],
            audit_fields(replace(self.event, provider=replace(self.event.provider, key="other")))[
                "profile_digest"
            ],
        )

    def test_final_status_and_result_digest_relationship(self):
        for status in ("ABSTAINED", "PROVIDER_FAILED", "OUTPUT_REJECTED", "REVOKED", "ABORTED"):
            with self.subTest(status=status):
                self.assertEqual(audit_fields(replace(self.event, status=status))["stage"], "FINAL")
                with self.assertRaises(ValueError):
                    audit_fields(replace(self.event, status=status, rank_digest="c" * 64))
        final = replace(self.event, status="SUCCEEDED", rank_digest="c" * 64)
        self.assertEqual(audit_fields(final)["rank_digest"], "c" * 64)
        for event in (replace(final, rank_digest=""), replace(self.event, rank_digest="c" * 64)):
            with self.assertRaises(ValueError):
                audit_fields(event)

    def test_rejects_unpinned_or_non_synthetic_metadata(self):
        for change in (
            {"run_id": ""}, {"attempt_id": "bad"}, {"batch_digest": "bad"},
            {"context_digest": "bad"}, {"task": "WRITE_ANSWER"},
            {"task_version": "changed"}, {"prompt_version": "changed"},
            {"schema_version": "changed"}, {"status": "PUBLISHED"},
            {"provider": replace(self.event.provider, mode="CONFIGURED")},
            {"provider": replace(self.event.provider, model_id="unsafe\n")},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                audit_fields(replace(self.event, **change))

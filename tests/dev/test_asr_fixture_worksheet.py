"""Development-only worksheet contract using fabricated fixture literals."""

import unittest
from hashlib import sha256

from tools.dev.asr_fixture_worksheet import (
    FIXTURE_BYTES,
    FIXTURE_MODEL_BYTES,
    WorksheetError,
    review_worksheet,
)


def receipt(text="  نص اصطناعي\r\nسطر ثانٍ  "):
    return {
        "schema": "asr-synthetic-receipt.v1",
        "fixture_kind": "FABRICATED_NON_AUDIO",
        "fixture_sha256": sha256(FIXTURE_BYTES).hexdigest(),
        "model_sha256": sha256(FIXTURE_MODEL_BYTES).hexdigest(),
        "observed_text": text,
        "observed_text_sha256": sha256(text.encode()).hexdigest(),
        "diagnostics": [{"start_ms": 10, "end_ms": 40, "observed_text": text}],
    }


class WorksheetTests(unittest.TestCase):
    def test_literal_draft_and_diagnostics_are_distinct(self):
        given = receipt()
        result = review_worksheet(FIXTURE_BYTES, given, synthetic_fixture_only=True)
        self.assertEqual(result["status"], "DRAFT_FOR_MANUAL_REVIEW")
        self.assertEqual(result["observed_text"], given["observed_text"])
        self.assertEqual(
            result["suggested_manual_fields"], {"text": given["observed_text"], "segments": []}
        )
        self.assertEqual(result["unverified_time_diagnostics"], given["diagnostics"])
        self.assertIsNot(result["unverified_time_diagnostics"], given["diagnostics"])
        self.assertFalse(result["approved"])
        self.assertFalse(result["persisted"])
        self.assertTrue(result["warnings"])
        self.assertEqual(
            result, review_worksheet(FIXTURE_BYTES, given, synthetic_fixture_only=True)
        )

    def test_default_off_and_fixed_non_audio_fixture(self):
        with self.assertRaises(WorksheetError):
            review_worksheet(FIXTURE_BYTES, receipt())
        with self.assertRaises(WorksheetError):
            review_worksheet(b"arbitrary real input", receipt(), synthetic_fixture_only=True)
        with self.assertRaises(WorksheetError):
            review_worksheet(FIXTURE_BYTES, receipt(), synthetic_fixture_only=1)

    def test_mismatched_receipt_fields_hashes_and_text_are_rejected(self):
        variants = [
            dict(receipt(), case_id="fixture"),
            dict(receipt(), fixture_sha256="a" * 64),
            dict(receipt(), model_sha256="b" * 64),
            dict(receipt(), observed_text="changed"),
            dict(receipt(), schema="real-provider"),
            receipt(" "),
            receipt("a" * 10001),
        ]
        for variant in variants:
            with self.subTest(keys=list(variant)), self.assertRaises(WorksheetError):
                review_worksheet(FIXTURE_BYTES, variant, synthetic_fixture_only=True)

    def test_optional_diagnostics_never_create_application_segments(self):
        given = receipt()
        del given["diagnostics"]
        self.assertEqual(
            review_worksheet(FIXTURE_BYTES, given, synthetic_fixture_only=True)[
                "suggested_manual_fields"
            ]["segments"],
            [],
        )
        for bad in (
            {"start_ms": 50, "end_ms": 40, "observed_text": "x"},
            {"start_ms": False, "end_ms": 40, "observed_text": "x"},
            {"start_ms": 0, "end_ms": 1001, "observed_text": "x"},
            {"start_ms": 0, "end_ms": 40, "observed_text": "x", "actor_id": "fake"},
        ):
            with self.subTest(bad=bad), self.assertRaises(WorksheetError):
                review_worksheet(
                    FIXTURE_BYTES, dict(receipt(), diagnostics=[bad]), synthetic_fixture_only=True
                )

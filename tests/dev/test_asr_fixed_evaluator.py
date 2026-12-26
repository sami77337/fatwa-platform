"""Pure developer tests; no real audio, models, or executable are required."""

import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from tools.dev.asr_fixed_evaluator import (
    EvaluationError,
    run,
    score,
    verify_file,
)


class MetricsTests(unittest.TestCase):
    def test_word_boundary_is_not_character_correctness(self):
        self.assertEqual(
            score("اب ج", "ا بج"),
            {
                "word_edits": 2,
                "reference_words": 2,
                "char_edits": 0,
                "reference_chars": 3,
                "WER": 1.0,
                "CER": 0.0,
            },
        )

    def test_combining_marks_punctuation_and_whitespace(self):
        self.assertEqual(score("نَص،\r\nآخَر!", "نص آخر")["CER"], 0.0)
        self.assertEqual(score("آخَر", "اخر")["char_edits"], 1)

    def test_empty_hypothesis_and_empty_reference(self):
        self.assertEqual(score("نص", "")["WER"], 1.0)
        with self.assertRaises(EvaluationError):
            score("  ، ", "نص")
        with self.assertRaises(EvaluationError):
            score("نص", None)

    def test_file_size_and_digest_are_checked(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "fixture.dat"
            p.write_bytes(b"fabricated nonaudio")
            digest = sha256(p.read_bytes()).hexdigest()
            self.assertEqual(verify_file(p, digest, 19), p.resolve())
            with self.assertRaises(EvaluationError):
                verify_file(p, digest, 20)
            with self.assertRaises(EvaluationError):
                verify_file(p, "0" * 64, 19)
            with self.assertRaises(EvaluationError):
                verify_file(Path(d), digest, 19)

    def test_no_implicit_opt_in(self):
        for value in (False, 1, None):
            with self.subTest(value=value), self.assertRaises(EvaluationError):
                run(SimpleNamespace(acknowledge_fixed_public_fixtures_only=value))
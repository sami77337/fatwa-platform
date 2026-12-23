"""Render the existing research-desk source question and answer time intervals."""

from pathlib import Path
from unittest import TestCase

from django.template import Context, Engine


class ResearchDeskTranscriptPresentationTests(TestCase):
    def render_transcript(self, answer):
        templates = Path(__file__).resolve().parent / "templates"
        base_templates = Path(__file__).resolve().parents[2] / "templates"
        template = Engine(dirs=[templates, base_templates]).get_template(
            "research_workspace/desk.html"
        )
        return template.render(Context({
            "result": {"public_ref": "synthetic", "evidence_version": 1},
            "opened_kind": "TRANSCRIPT",
            "opened": {
                "source_id": "synthetic-source",
                "question": {"start_ms": 0, "end_ms": 407, "text": "Original question"},
                "answer": answer,
                "source_sha256": "a" * 64,
            },
            "csrf_token": "synthetic-token",
        }, use_l10n=False, use_tz=False))

    def test_distinct_question_and_answer_ranges_are_preserved(self):
        html = self.render_transcript({"start_ms": 520, "end_ms": 1143, "text": "Original answer"})
        self.assertIn("0\u2013407", html)
        self.assertIn("520\u20131143", html)
        self.assertIn("Original question", html)
        self.assertIn("Original answer", html)

    def test_question_only_has_no_answer_range(self):
        html = self.render_transcript(None)
        self.assertIn("0\u2013407", html)
        self.assertNotIn("520\u20131143", html)
        self.assertEqual(html.count("\u0645\u0644\u0644\u064a \u062b\u0627\u0646\u064a\u0629"), 1)
        self.assertNotIn("Original answer", html)

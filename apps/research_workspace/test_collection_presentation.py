"""Render the collection comparison card with explicit synthetic transcript segments."""
from pathlib import Path
from unittest import TestCase

from django.template import Context, Engine


class CollectionTranscriptPresentationTests(TestCase):
    def render_transcript(self, answer):
        templates = Path(__file__).resolve().parent / "templates"
        engine = Engine(dirs=[templates])
        template = engine.get_template("research_workspace/collection_material.html")
        item = {
            "id": "synthetic-item",
            "title": "Synthetic transcript",
            "kind": "TRANSCRIPT",
            "resource": {"identifier": "synthetic-source", "sha256": "a" * 64},
            "opened": {
                "source_id": "synthetic-source",
                "question": {"start_ms": 17, "end_ms": 1017, "text": "Question"},
                "answer": answer,
            },
        }
        return template.render(Context({"item": item}, use_l10n=False, use_tz=False))

    def test_answer_text_has_its_own_original_time_range(self):
        html = self.render_transcript({"start_ms": 1017, "end_ms": 2019, "text": "Answer"})
        self.assertIn("17\u20131017", html)
        self.assertIn("1017\u20132019", html)
        self.assertIn("Question", html)
        self.assertIn("Answer", html)

    def test_question_only_does_not_display_an_answer_range(self):
        html = self.render_transcript(None)
        self.assertIn("17\u20131017", html)
        self.assertNotIn("1017\u20132019", html)
        self.assertNotIn("Answer", html)

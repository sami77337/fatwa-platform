"""Render the collection comparison card with explicit synthetic transcript segments."""
import re
from html import unescape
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


class CollectionNotePresentationTests(TestCase):
    def render_saved_note(self, note):
        app_templates = Path(__file__).resolve().parent / "templates"
        base_templates = Path(__file__).resolve().parents[2] / "templates"
        template = Engine(dirs=[app_templates, base_templates]).get_template(
            "research_workspace/collections.html"
        )
        result = {
            "id": "collection", "public_ref": "synthetic-case",
            "title": "My collection", "collection_revision": 1, "state": "test-collection",
            "items": [{
                "id": "synthetic-item", "ordinal": 1, "available": True,
                "title": "Synthetic item", "note": note, "state": "test-item",
            }],
        }
        html = template.render(Context(
            {"result": result, "csrf_token": "synthetic-token"},
            use_l10n=False, use_tz=False,
        ))
        found = re.search(r'<textarea id="note-synthetic-item"[^>]*>(.*?)</textarea>',
                          html, re.DOTALL)
        self.assertIsNotNone(found)
        return found.group(1)

    def test_saved_note_keeps_its_leading_newlines_in_native_control(self):
        # HTML ignores a single LF immediately after a textarea start tag.
        # Django's own Textarea renders a sentinel LF so a real leading LF
        # in the saved value survives browser parsing.
        note = "\n\nFirst < line & text\nLast line"
        raw = self.render_saved_note(note)
        self.assertIn("&lt;", raw)
        self.assertIn("&amp;", raw)
        self.assertEqual(unescape(raw).removeprefix("\n"), note)

    def test_plain_and_empty_notes_do_not_gain_a_line_in_the_control(self):
        for note in ("Ordinary note", ""):
            with self.subTest(note=note):
                # The single sentinel is discarded by the browser.
                self.assertEqual(unescape(self.render_saved_note(note)).removeprefix("\n"), note)


class SavedCollectionStatePresentationTests(TestCase):
    def render_collection(self, **changes):
        app_templates = Path(__file__).resolve().parent / "templates"
        base_templates = Path(__file__).resolve().parents[2] / "templates"
        template = Engine(dirs=[app_templates, base_templates]).get_template(
            "research_workspace/collections.html"
        )
        result = {
            "id": "collection", "public_ref": "synthetic-case",
            "title": "My collection", "collection_revision": 1,
            "state": "test-collection", "items": [], "searches": [],
        }
        result.update(changes)
        return template.render(Context(
            {"result": result, "csrf_token": "synthetic-token"},
            use_l10n=False, use_tz=False,
        ))

    def test_saved_search_shows_its_filter_values_before_running(self):
        searches = [
            {"id": "reference", "title": "Same query", "state": "ref", "filters": {
                "query": "same", "kind": "REFERENCE", "edition_id": 937,
                "printed_part": "PART & 4", "printed_page": 381,
                "ranking": "evaluated_titles",
            }},
            {"id": "transcript", "title": "Same query", "state": "trans", "filters": {
                "query": "same", "kind": "TRANSCRIPT", "edition_id": None,
                "printed_part": "", "printed_page": None,
            }},
        ]
        html = self.render_collection(searches=searches)
        reference = re.search(r'<article data-saved-search="reference">(.*?)</article>',
                              html, re.DOTALL).group(1)
        transcript = re.search(r'<article data-saved-search="transcript">(.*?)</article>',
                               html, re.DOTALL).group(1)
        for value in ("فهارس الكتب", "937", "PART &amp; 4", "381", "تجربة بحث العناوين"):
            self.assertIn(value, reference)
        self.assertIn("الدروس والتفريغات المرتبطة", transcript)
        for value in ("937", "381", "تجربة بحث العناوين"):
            self.assertNotIn(value, transcript)

    def test_archived_private_note_retains_an_explicit_note_label(self):
        html = self.render_collection(archived=True, items=[{
            "id": "note", "ordinal": 1, "available": True, "title": "Item",
            "note": "Synthetic private note", "state": "item",
        }])
        article = re.search(r'<article data-saved-item="note">(.*?)</article>',
                            html, re.DOTALL).group(1)
        self.assertIn("ملاحظتي الخاصة لا نص المصدر", article)
        self.assertIn("Synthetic private note", article)
        self.assertNotIn("<textarea", article)

class ResearchSourceTextFidelityTests(TestCase):
    """HTML pre elements must not discard actual leading line breaks."""

    def setUp(self):
        app_templates = Path(__file__).resolve().parent / "templates"
        base_templates = Path(__file__).resolve().parents[2] / "templates"
        self.engine = Engine(dirs=[app_templates, base_templates])
        self.result = {"public_ref": "synthetic-case", "evidence_version": 1}
        self.base = {"result": self.result, "csrf_token": "synthetic-token"}

    def pre_texts(self, template_name, context):
        html = self.engine.get_template(template_name).render(Context(
            {**self.base, **context}, use_l10n=False, use_tz=False,
        ))
        # The HTML parser discards one LF immediately after a pre start tag.
        return [unescape(raw).removeprefix("\n") for raw in
                re.findall(r"<pre(?:\s[^>]*)?>(.*?)</pre>", html, re.DOTALL)]

    def transcript(self, question, answer):
        return {
            "source_id": "synthetic-source", "source_sha256": "a" * 64,
            "question": {"text": question, "start_ms": 10, "end_ms": 20},
            "answer": {"text": answer, "start_ms": 30, "end_ms": 40},
        }

    def comparison(self, kind, opened):
        return self.pre_texts("research_workspace/collection_material.html", {
            "item": {"id": "synthetic-item", "title": "Synthetic item",
                     "kind": kind, "opened": opened,
                     "resource": {"identifier": "synthetic-source", "sha256": "a" * 64}},
        })

    def test_open_transcript_preserves_both_exact_text_values(self):
        for question, answer in (("\n\nQuestion < &\nEnd", "\nAnswer\tEnd"),
                                 ("Question", "Answer")):
            with self.subTest(question=question):
                opened = self.transcript(question, answer)
                self.assertEqual(self.pre_texts("research_workspace/desk.html", {
                    "opened_kind": "TRANSCRIPT", "opened": opened,
                }), [question, answer])

    def test_comparison_transcript_preserves_both_exact_text_values(self):
        for question, answer in (("\nQuestion", "\n\nAnswer < &\tEnd"),
                                 ("Question", "Answer")):
            with self.subTest(question=question):
                self.assertEqual(self.comparison(
                    "TRANSCRIPT", self.transcript(question, answer)), [question, answer])

    def test_open_knowledge_preserves_exact_linked_material(self):
        for text in ("\n\nMaterial < &\nEnd", "Material"):
            with self.subTest(text=text):
                opened = {"title": "Synthetic relationship", "material": {
                    "source_id": "synthetic-source", "start_ms": 10, "end_ms": 20,
                    "text": text,
                }}
                self.assertEqual(self.pre_texts("research_workspace/desk.html", {
                    "opened_kind": "KNOWLEDGE", "opened": opened,
                }), [text])

    def test_comparison_knowledge_preserves_exact_linked_material(self):
        for text in ("\nMaterial < &\nEnd", "Material"):
            with self.subTest(text=text):
                self.assertEqual(self.comparison("KNOWLEDGE", {"material": {
                    "source_id": "synthetic-source", "start_ms": 10, "end_ms": 20,
                    "text": text,
                }}), [text])

    def test_comparison_approved_fatwa_preserves_exact_answer_text(self):
        for text in ("\n\nApproved answer < &\nEnd", "Approved answer"):
            with self.subTest(text=text):
                self.assertEqual(self.comparison("APPROVED_FATWA", {
                    "answer_revision": 3, "case_ref": "synthetic-case", "text": text,
                }), [text])

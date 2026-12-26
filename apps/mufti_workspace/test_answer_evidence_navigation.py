"""Same-page answer navigation only, based on synthetic canonical evidence versions."""

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from .journey import evidence_history


class AnswerEvidenceNavigationTests(SimpleTestCase):
    def test_current_and_historical_answers_link_to_their_exact_evidence_rows(self):
        first = {"id": "one", "revision": 7, "evidence_version": 1, "text": "First answer"}
        second = {"id": "two", "revision": 8, "evidence_version": 2, "text": "Second answer"}
        snapshot = {
            "public_ref": "SYNTHETIC",
            "original_question": "Original facts",
            "followups": [{"version": 2, "text": "More facts"}],
            "answers": [first, second],
            "latest_answer": second,
            "evidence_version": 2,
            "can_review": True,
        }
        page = render_to_string(
            "mufti_workspace/overview.html",
            {
                "mufti_workspace": {
                    "case": snapshot,
                    "evidence_history": evidence_history(snapshot, [], []),
                },
                "attempted_text": None,
                "csrf_token": "synthetic",
            },
        )
        for version, count in ((1, 1), (2, 2)):
            self.assertEqual(page.count(f'href="#mufti-evidence-{version}"'), count)
            self.assertEqual(page.count(f'id="mufti-evidence-{version}"'), 1)

    def test_empty_answer_history_does_not_show_evidence_basis_link(self):
        snapshot = {
            "public_ref": "SYNTHETIC",
            "original_question": "Original facts",
            "followups": [],
            "answers": [],
            "latest_answer": None,
            "evidence_version": 1,
            "can_review": False,
        }
        page = render_to_string(
            "mufti_workspace/overview.html",
            {
                "mufti_workspace": {
                    "case": snapshot,
                    "evidence_history": evidence_history(snapshot, [], []),
                },
                "attempted_text": None,
                "csrf_token": "synthetic",
            },
        )
        self.assertNotIn('href="#mufti-evidence-1"', page)
        self.assertIn('id="mufti-evidence-1"', page)

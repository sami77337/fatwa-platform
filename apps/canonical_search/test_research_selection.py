"""Native source selection, literal observations and immutable origin ranges."""

from copy import deepcopy
from uuid import uuid4
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from apps.casework import services as cases
from apps.casework.models import AnswerRevision, Case, CaseEvent, CaseSource
from apps.data_privacy.test_material_hooks import ExactGrants
from apps.source_rights import services as rights
from apps.source_rights.tests import Authority as RightsAuthority

from . import research_selection as selection, services
from .test_support import FEATURES, SearchFixture
from .text import digest


CONFIG = {**FEATURES, "FATWA_RESEARCH_SELECTION_ENABLED": True}


def passage(result, original, *, start=0, end=None):
    return {
        "case_id": result["case_id"],
        "generation_id": result["generation_id"],
        "document_id": result["document_id"],
        "pin_digest": digest(result["pin"]),
        "start": start,
        "end": len(original) if end is None else end,
    }




class ResearchSelectionContractTests(SimpleTestCase):
    def setUp(self):
        self.selections = [
            dict(case_id=str(uuid4()), generation_id=str(uuid4()),
                 document_id=str(uuid4()), pin_digest="1" * 64, start=0, end=10)
            for _ in range(2)
        ]

    def test_input_bounds_duplicate_phrases_and_ranges(self):
        invalid = [
            ([], ["زكاة"], "CASE"),
            (self.selections * 5, ["زكاة"], "CASE"),
            (self.selections, [], "CASE"),
            (self.selections, ["زكاة"] * 7, "CASE"),
            (self.selections, ["زكاة", "زكاة"], "CASE"),
            (self.selections, [None], "CASE"),
            (self.selections, ["."], "CASE"),
            (self.selections, ["a" * 121], "CASE"),
            (self.selections, ["زكاة"], "PUBLIC"),
        ]
        for field, value in (
            ("start", True), ("start", -1), ("end", 0), ("end", 2001),
            ("end", "10"), ("pin_digest", "ABC"), ("document_id", "x" * 36),
        ):
            malformed = deepcopy(self.selections)
            malformed[0][field] = value
            invalid.append((malformed, ["زكاة"], "CASE"))
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(cases.CaseConflict):
                selection._request(*args)

    def test_literal_repetition_is_bounded_and_offsets_are_exact(self):
        text = "  زَكاةٌ " + "زكاة " * 20
        observations = selection._observations(text, ("زكاة",), start=13)
        self.assertEqual(len(observations[0]["occurrences"]), selection.MAX_OCCURRENCES)
        self.assertIs(observations[0]["limited"], True)
        for occurrence in observations[0]["occurrences"]:
            self.assertEqual(
                text[occurrence["start"] - 13:occurrence["end"] - 13],
                occurrence["text"],
            )

@override_settings(**CONFIG)
class ResearchSelectionTests(SearchFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.other_text = "اصطناعي لا زكاة لعدم الشرط؛ لا يفيد هذا الاختبار حكمًا"
        self.other = self.new_case(self.other_text)
        self.grant(self.other["public_ref"])
        self.build()
        self.build(case_id=self.other["case_id"])
        selected = self.search("اصطناعي", scope="SCOPED", kind="QUESTION")["results"]
        self.assertEqual(len(selected), 2)
        rows = {row["case_id"]: row for row in selected}
        self.first = rows[self.receipt["case_id"]]
        self.second = rows[self.other["case_id"]]
        self.materials = [
            passage(self.first, self.question),
            passage(self.second, self.other_text),
        ]

    def group(self, **updates):
        return selection.group(
            **{
                **self.common,
                "scope": "SCOPED",
                "selections": self.materials,
                "phrases": ["المُعاملاتِ المالية", "زكاة"],
                **updates,
            }
        )

    def test_actual_cross_case_grouping_exact_spans_and_no_combined_ruling(self):
        before = CaseEvent.objects.count()
        start = self.question.index("المُعاملاتِ")
        self.materials[0]["start"] = start
        result = self.group()
        self.assertEqual(result, self.group())
        self.assertEqual(result["status"], "LITERAL_SELECTION_ONLY")
        self.assertFalse(result["generated_answer"])
        self.assertFalse(result["factual_comparison"])
        self.assertEqual(len(result["materials"]), 2)
        originals = [self.question, self.other_text]
        for item, original, requested in zip(
            result["materials"], originals, self.materials, strict=True
        ):
            self.assertEqual(item["locator"], requested)
            self.assertEqual(digest(item["pin"]), requested["pin_digest"])
            self.assertEqual(
                item["text"], original[requested["start"]:requested["end"]]
            )
            for observation in item["observations"]:
                for occurrence in observation["occurrences"]:
                    self.assertEqual(
                        original[occurrence["start"]:occurrence["end"]],
                        occurrence["text"],
                    )
        one, two = result["materials"]
        self.assertEqual(one["observations"][0]["state"], "LITERAL_MATCH")
        self.assertEqual(one["observations"][0]["occurrences"][0]["start"], start)
        self.assertEqual(one["observations"][1]["state"], "NO_LITERAL_MATCH_IN_RANGE")
        self.assertEqual(two["observations"][1]["state"], "LITERAL_MATCH")
        self.assertEqual(two["observations"][0]["state"], "NO_LITERAL_MATCH_IN_RANGE")
        self.assertEqual(
            result["clusters"], [
                {"phrase_indices": [0], "material_indices": [0]},
                {"phrase_indices": [1], "material_indices": [1]},
            ]
        )
        self.assertEqual(CaseEvent.objects.count(), before)
        self.assertEqual(
            CaseSource.objects.get(case_id=self.receipt["case_id"]).original_question,
            self.question,
        )

    def test_same_literal_pattern_groups_materials_even_if_one_negates_phrase(self):
        # Exact substring evidence is not factual agreement. The source text
        # is preserved even where semantically meaningful negation is present.
        result = self.group(phrases=["اصطناعي"])
        self.assertEqual(
            result["clusters"],
            [{"phrase_indices": [0], "material_indices": [0, 1]}],
        )
        self.assertIn("لا زكاة", result["materials"][1]["text"])
        self.assertFalse(result["factual_comparison"])

    def test_no_match_is_only_in_exact_range_not_global_absence_or_negation(self):
        self.materials[1]["end"] = len("اصطناعي لا")
        result = self.group(phrases=["زكاة"])
        self.assertEqual(result["clusters"], [
            {"phrase_indices": [], "material_indices": [0, 1]}
        ])
        for item in result["materials"]:
            self.assertEqual(item["observations"][0], {
                "phrase_index": 0,
                "state": "NO_LITERAL_MATCH_IN_RANGE",
                "occurrences": [],
                "limited": False,
            })

    def test_forged_pin_duplicate_range_stale_generation_or_wrong_case_never_group(self):
        for field, value in (
            ("pin_digest", "1" * 64),
            ("start", True),
            ("end", len(self.question) + 1),
            ("case_id", self.other["case_id"]),
        ):
            invalid = deepcopy(self.materials)
            invalid[0][field] = value
            with self.subTest(field=field), self.assertRaises(cases.CaseConflict):
                self.group(selections=invalid)
        with self.assertRaises(cases.CaseConflict):
            self.group(selections=[self.materials[0], self.materials[0]])
        with self.assertRaises(cases.CaseConflict):
            self.group(scope="CASE")
        self.answer("تغيرت وقائع الفهرس")
        with self.assertRaises(cases.CaseConflict):
            self.group()

    def test_disabled_malformed_flag_and_late_disable_are_fail_closed(self):
        for gate in (False, 1, "true"):
            with (
                override_settings(FATWA_RESEARCH_SELECTION_ENABLED=gate),
                patch.object(selection.policy, "boundary", side_effect=AssertionError("disabled query")),
                self.assertRaises(cases.CaseConflict),
            ):
                self.group()
        original = selection._group

        def disable(*args, **kwargs):
            result = original(*args, **kwargs)
            settings.FATWA_RESEARCH_SELECTION_ENABLED = False
            return result

        with patch.object(selection, "_group", side_effect=disable):
            with self.assertRaises(cases.CaseConflict):
                self.group()

    def test_post_match_rights_change_discards_whole_batch(self):
        for action in ("OPEN", "SEARCH"):
            original = selection._group

            def revoke(*args, **kwargs):
                result = original(*args, **kwargs)
                self.authority.denied.add(action)
                return result

            with patch.object(selection, "_group", side_effect=revoke):
                with self.assertRaises(cases.CaseConflict):
                    self.group()
            self.authority.denied.clear()

    def test_draft_answer_never_used_as_prior_material(self):
        draft = "اصطناعي مسودة غير معتمدة"
        self.answer(draft)
        self.build()
        answer = self.search("اصطناعي", kind="ANSWER")["results"][0]
        selected = [passage(answer, draft), self.materials[1]]
        with patch.object(selection, "_group", side_effect=AssertionError("draft grouped")):
            with self.assertRaises(cases.CaseConflict):
                self.group(selections=selected)


@override_settings(**CONFIG)
class ResearchSelectionPrivacyTests(ExactGrants, SearchFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.saved = "اصطناعي جواب معتمد الزكاة"
        self.answer(self.saved)
        answer = AnswerRevision.objects.get(case_id=self.receipt["case_id"])
        case = Case.objects.get(pk=self.receipt["case_id"])
        cases.record_decision(
            **self.common,
            answer_id=answer.pk,
            expected_revision=case.revision,
            expected_evidence_version=case.evidence_version,
            action="APPROVE",
            note="Explicit synthetic human approval",
        )
        self.build()
        self.privacy_on()
        self.admit("CASE", self.receipt["case_id"], "READ", "SEARCH")
        self.read_key, self.search_key = self.admit("ANSWER", answer.pk, "READ", "SEARCH")
        rows = {row["kind"]: row for row in self.search("اصطناعي")["results"]}
        self.materials = [
            passage(rows["QUESTION"], self.question),
            passage(rows["ANSWER"], self.saved),
        ]

    def group(self):
        return selection.group(
            **self.common,
            selections=self.materials,
            phrases=["الزكاة"],
        )

    def test_exact_approved_answer_read_and_search_remain_independent(self):
        self.assertIn(self.saved, self.group()["materials"][1]["text"])
        self.assertIs(self.group()["materials"][1]["pin"]["approved"], True)
        for key in (self.read_key, self.search_key):
            original = self.privacy.grants.pop(key)
            with patch.object(selection, "_group", side_effect=AssertionError("denied text grouped")):
                with self.assertRaises(cases.CaseConflict):
                    self.group()
            self.privacy.grants[key] = original
        self.assertIn(self.saved, self.group()["materials"][1]["text"])

    def test_late_exact_source_rights_change_rejects_already_built_projection(self):
        original = selection._group

        def revoke(*args, **kwargs):
            result = original(*args, **kwargs)
            del self.privacy.grants[self.search_key]
            return result

        with patch.object(selection, "_group", side_effect=revoke):
            with self.assertRaises(cases.CaseConflict):
                self.group()


@override_settings(**{
    **CONFIG,
    "FATWA_SOURCE_RIGHTS_ENABLED": True,
    "FATWA_SOURCE_RIGHTS_ENFORCED": True,
})
class ResearchSelectionSourceRightsTests(SearchFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(
            FATWA_SOURCE_RIGHTS_AUTHORITY=RightsAuthority(self.receipt["public_ref"])
        ))
        link, _ = self.transcript()
        source = rights.register(
            **self.common, kind="PRIVATE_TRANSCRIPT", target_id=link["link_id"]
        )
        self.proposal = rights.propose(
            **self.common,
            source_id=source["id"],
            expected_number=0,
            uses=["READ"],
            basis="Independently reviewed synthetic source",
            note="No publication or other usage",
            ttl_minutes=10,
        )
        rights.review(
            **{**self.common, "subject_id": "publisher"},
            revision_id=self.proposal["id"],
            action="APPROVE",
            confirmed=True,
            note="Explicit synthetic source review",
        )
        self.build()
        original = self.search("اصطناعي", kind="QUESTION")["results"][0]
        transcript = self.search("لاختبار حفظ النص", kind="TRANSCRIPT")["results"][0]
        self.original = services.open_source(
            **self.common,
            generation_id=transcript["generation_id"],
            document_id=transcript["document_id"],
        )["text"]
        self.materials = [
            passage(original, self.question),
            passage(transcript, self.original),
        ]

    def group(self):
        return selection.group(
            **self.common,
            selections=self.materials,
            phrases=["لاختبار حفظ النص"],
        )

    def test_revoked_source_right_denies_whole_selection_and_derived_counts(self):
        result = self.group()
        self.assertEqual(result["materials"][1]["text"], self.original)
        self.assertEqual(result["materials"][1]["observations"][0]["state"], "LITERAL_MATCH")
        self.assertEqual(result["materials"][1]["pin"]["kind"], "TRANSCRIPT")
        rights.review(
            **{**self.common, "subject_id": "publisher"},
            revision_id=self.proposal["id"],
            action="REVOKE",
            confirmed=True,
            note="Explicit synthetic source rights withdrawn",
        )
        with patch.object(selection, "_group", side_effect=AssertionError("revoked source grouped")):
            with self.assertRaises(cases.CaseConflict):
                self.group()

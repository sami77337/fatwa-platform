"""Synthetic exact-source feasibility plan; no Django database or external access."""
import copy
import unittest
from hashlib import sha256

from apps.written_archive import contract
from .archive_word import ArchiveError
from .bundle import read_bundle
from .canonical_plan import build_plan, validate_plan, MAX_CASE_TEXT
from .test_bundle import fixture, package


class CanonicalPlanTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.files = fixture()

    def request(self, ids=("000001",)):
        raw = package(self.manifest, self.files)
        p = read_bundle(raw)
        selected = [{"source_row_id": r["id"], "record_sha256": contract.digest(contract.canonical(r))}
                    for ident in ids for r in p["records"] if r["id"] == ident]
        return dict(raw=raw, namespace="synthetic-plan", producer_batch_id=p["batch_id"],
                    expected_raw_sha256=sha256(raw).hexdigest(), selection=selected,
                    synthetic_fixtures_only=True)

    def scalar(self):
        first = self.manifest["fatwas"][0]
        first["question"] = [{"id": "q1", "type": "text", "text": "  سؤالٌ\r\nبلا تغيير  "}]
        first["answer"] = [first["answer"][0]]
        self.manifest["assets"] = [self.manifest["assets"][1]]
        self.files.pop("assets/A.png")
        return first

    def test_scalar_candidate_exact_and_authority_never_inferred(self):
        first = self.scalar()
        request = self.request()
        plan = build_plan(**request)
        row = plan["records"][0]
        self.assertEqual(row["scalar_candidate"], {
            "original_question": first["question"][0]["text"],
            "historical_answer_text": first["answer"][0]["text"],
        })
        self.assertEqual(row["state"], "TEXT_FIT_ONLY")
        self.assertIsNone(row["requester_identity"])
        self.assertIsNone(row["staff_answer_author"])
        self.assertEqual(row["historic_authorship"], "UNVERIFIED_NO_ATTRIBUTION_ASSIGNED")
        for flag in ("case_creation_authorized", "answer_creation_authorized",
                     "scientific_approval", "publication_authorized", "source_rights_verified"):
            self.assertIs(plan[flag], False)
        self.assertTrue(all(v in {"NOT_AVAILABLE", "NOT_ESTABLISHED"} for v in plan["gates"].values()))
        self.assertEqual(validate_plan(plan, **request), plan)
        self.assertEqual(row["sources"][0]["sha256"], sha256(self.files["sources/W.txt"]).hexdigest())
        self.assertEqual(row["assets"], [])
        self.assertEqual(len(plan["records"]), 1)

    def test_image_and_multiple_blocks_held_preserving_asset_placement(self):
        request = self.request(("000002", "000001"))
        plan = build_plan(**request)
        self.assertEqual([r["source_row_id"] for r in plan["records"]], ["000002","000001"])
        row = plan["records"][1]
        self.assertIsNone(row["scalar_candidate"])
        self.assertEqual(row["source_record"]["question"], self.manifest["fatwas"][0]["question"])
        self.assertEqual(row["source_record"]["answer"], self.manifest["fatwas"][0]["answer"])
        self.assertEqual([a["id"] for a in row["assets"]], ["A","B"])
        self.assertEqual({s["id"] for s in row["sources"]}, {"W","Y","R"})
        self.assertEqual(row["structural_holds"], ["QUESTION_NOT_LOSSLESS_SCALAR","ANSWER_NOT_LOSSLESS_SCALAR"])
        self.assertIn("MISSING_EDITED_SOURCE", plan["records"][0]["structural_holds"])

    def test_too_long_and_multiple_text_blocks_not_silently_joined(self):
        first = self.scalar()
        first["question"][0]["text"] = "أ" * (MAX_CASE_TEXT + 1)
        row = build_plan(**self.request())["records"][0]
        self.assertIsNone(row["scalar_candidate"])
        first["question"][0]["text"] = "سؤال"
        first["question"].append({"id":"q2","type":"text","text":"نص آخر"})
        row = build_plan(**self.request())["records"][0]
        self.assertIsNone(row["scalar_candidate"])
        self.assertIn("QUESTION_NOT_LOSSLESS_SCALAR", row["structural_holds"])
        self.assertEqual(row["source_record"]["question"], first["question"])

    def test_wrong_raw_batch_selection_and_privileged_fields_rejected(self):
        request = self.request()
        for change in ({"expected_raw_sha256":"a"*64},{"producer_batch_id":"other"},
                       {"synthetic_fixtures_only":False},{"selection":[]},
                       {"selection": request["selection"]*2},
                       {"selection":[{"source_row_id":"000002","record_sha256": request["selection"][0]["record_sha256"]}]},
                       {"selection":[{**request["selection"][0],"approved": True}]}):
            with self.subTest(change=change), self.assertRaises(ArchiveError):
                build_plan(**{**request, **change})

    def test_changed_plan_or_source_not_accepted_even_with_rehashed_plan(self):
        self.scalar()
        request = self.request()
        plan = build_plan(**request)
        for field, value in (("publication_authorized", True), ("case_creation_authorized", True),
                             ("scientific_approval", True)):
            changed = copy.deepcopy(plan)
            changed[field] = value
            changed.pop("plan_sha256")
            changed["plan_sha256"] = contract.digest(contract.canonical(changed))
            with self.assertRaises(ArchiveError):
                validate_plan(changed, **request)
        changed = copy.deepcopy(plan)
        changed["records"][0]["scalar_candidate"]["historical_answer_text"] += " تغيير"
        with self.assertRaises(ArchiveError):
            validate_plan(changed, **request)
        self.manifest["fatwas"][0]["title"] += " تعديل"
        with self.assertRaises(ArchiveError):
            validate_plan(plan, **self.request())

    def test_native_expanded_bound(self):
        self.files["sources/W.txt"] = b"x" * 192001
        with self.assertRaises(ArchiveError):
            build_plan(**self.request())

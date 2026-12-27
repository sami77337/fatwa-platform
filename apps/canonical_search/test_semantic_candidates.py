"""Native PostgreSQL synthetic scope/currentness integration (no model or network)."""
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.casework import services as cases
from apps.casework.models import Case

from . import semantic_candidates, services
from .models import SearchDocument, SearchGeneration
from .semantic_contract import LocalRanker, RankerPin, RankResponse
from .test_support import FEATURES, SearchFixture
from .text import digest


class FixtureRanker(LocalRanker):
    def __init__(self):
        self.pin = RankerPin(
            "fixture-v1", "a" * 64, "b" * 64, "c" * 64,
            timezone.now() + timedelta(hours=1),
        )
        self.requests = []
        self.transform = None

    def projection_pin(self):
        return self.pin

    def rank(self, request):
        self.requests.append(request)
        ids = tuple(row.document_id for row in reversed(request.candidates))[:request.limit]
        result = RankResponse(request.pin, request.sha256, ids)
        return self.transform(result) if self.transform else result


@override_settings(**FEATURES)
class SemanticCandidateTests(SearchFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.ranker = FixtureRanker()
        configured = override_settings(
            FATWA_SEMANTIC_CANDIDATES_ENABLED=True,
            FATWA_SEMANTIC_CANDIDATES_RANKER=self.ranker,
            FATWA_SEMANTIC_CANDIDATES_PIN=self.ranker.pin,
        )
        configured.enable()
        self.addCleanup(configured.disable)

    def candidate_search(self, **changes):
        return semantic_candidates.candidates(
            **dict(self.common, value="استفسار اصطناعي", **changes)
        )

    def test_disabled_and_mismatched_model_pin_never_call_ranker(self):
        self.build()
        with override_settings(FATWA_SEMANTIC_CANDIDATES_ENABLED=False):
            with self.assertRaisesRegex(cases.CaseConflict, "semantic_candidates_disabled"):
                self.candidate_search()
        with override_settings(FATWA_SEMANTIC_CANDIDATES_PIN=replace(
            self.ranker.pin, index_sha256="e" * 64
        )):
            with self.assertRaises(cases.CaseConflict):
                self.candidate_search()
        self.assertEqual(self.ranker.requests, [])
        self.assertEqual(self.search("الزكاة")["total"], 1)

    def test_scoped_candidates_exclude_other_case_and_return_only_opaque_pins(self):
        self.answer("جواب اصطناعي")
        self.build()
        permitted = self.new_case("قضية مسموحة اصطناعية")
        forbidden = self.new_case("قضية أخرى غير مأذونة")
        self.grant(permitted["public_ref"], forbidden["public_ref"])
        for receipt in (permitted, forbidden):
            self.build(case_id=receipt["case_id"])
        # Existing index rows for the now-outside case must never reach the model.
        self.authority.refs.remove(forbidden["public_ref"])
        for subject, actor in self.directory.identities.items():
            self.directory.identities[subject] = replace(
                actor, case_keys=actor.case_keys - {forbidden["public_ref"]}
            )
        response = self.candidate_search(scope="SCOPED", kind="QUESTION")
        request = self.ranker.requests[0]
        expected = set(SearchDocument.objects.filter(
            generation__case_id__in=(self.receipt["case_id"], permitted["case_id"]),
            kind="QUESTION",
        ).values_list("pk", flat=True))
        self.assertEqual({row.document_id for row in request.candidates}, {str(pk) for pk in expected})
        self.assertNotIn(self.question, repr(request))
        self.assertNotIn(forbidden["public_ref"], repr(request))
        self.assertEqual(response["status"], "UNJUDGED_CANDIDATES")
        self.assertFalse(response["relevance_verified"])
        self.assertFalse(response["promotion_performed"])
        self.assertEqual([row["document_id"] for row in response["candidates"]],
                         [row.document_id for row in reversed(request.candidates)])
        for item in response["candidates"]:
            row = SearchDocument.objects.get(pk=item["document_id"])
            self.assertEqual(item["source_pin_sha256"], digest(row.pin))
            original = services.open_source(
                **{**self.common, "case_id": item["case_id"]},
                generation_id=item["generation_id"], document_id=item["document_id"],
            )
            self.assertEqual(original["text"], row.original_text)

    def test_existing_transcript_rights_are_rechecked_before_ranker_input(self):
        self.transcript()
        self.build()
        self.assertTrue(SearchDocument.objects.filter(kind="TRANSCRIPT").exists())
        self.rights.denied.add(("TRANSCRIPT", "READ_TEXT"))
        result = self.candidate_search()
        identifiers = {row.document_id for row in self.ranker.requests[0].candidates}
        self.assertTrue(identifiers)
        self.assertFalse(SearchDocument.objects.filter(pk__in=identifiers, kind="TRANSCRIPT").exists())
        self.assertTrue(result["candidates"])

    def test_ranker_scope_injection_duplicate_and_exception_fail_closed(self):
        self.build()
        for bad in (
            lambda reply: replace(reply, document_ids=(str(uuid4()),)),
            lambda reply: replace(reply, document_ids=reply.document_ids * 2),
            lambda reply: replace(reply, request_sha256="e"*64),
        ):
            self.ranker.transform = bad
            with self.assertRaisesRegex(cases.CaseConflict, "semantic_ranker_response_invalid"):
                self.candidate_search()
        def unavailable(reply):
            raise RuntimeError("secret provider message")
        self.ranker.transform = unavailable
        with self.assertRaisesRegex(cases.CaseConflict, "semantic_ranker_unavailable"):
            self.candidate_search()

    def test_stale_generation_does_not_reach_ranker_and_fts_unmodified(self):
        self.build()
        case = Case.objects.get(pk=self.common["case_id"])
        cases.add_followup(
            token=self.receipt["token"], text="متابعة اصطناعية",
            expected_revision=case.revision, synthetic_fixtures_only=True,
        )
        with self.assertRaisesRegex(cases.CaseConflict, "semantic_index_not_current"):
            self.candidate_search()
        self.assertEqual(self.ranker.requests, [])
        self.assertEqual(self.search()["results"], [])
        self.assertEqual(SearchGeneration.objects.count(), 1)

    def test_ranker_callback_revocation_rejects_entire_response(self):
        self.build()
        def revoke(reply):
            self.authority.denied.add("SEARCH")
            return reply
        self.ranker.transform = revoke
        with self.assertRaises(cases.CaseConflict):
            self.candidate_search()

    def test_late_native_callback_model_change_rejects_entire_response(self):
        self.build()
        def change_after_rank(values):
            if self.ranker.requests:
                self.ranker.pin = replace(self.ranker.pin, model_sha256="d"*64)
        self.authority.hook = change_after_rank
        with self.assertRaisesRegex(cases.CaseConflict, "semantic_ranker_pin_changed"):
            self.candidate_search()

    def test_empty_filtered_set_does_not_call_ranker_or_claim_no_answer(self):
        self.build()
        result = self.candidate_search(kind="ANSWER")
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["status"], "UNJUDGED_CANDIDATES")
        self.assertEqual(self.ranker.requests, [])

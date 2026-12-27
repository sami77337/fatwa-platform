"""Native transaction fixtures; no real provider, network or source corpus."""
import json
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from apps.casework.models import AnswerRevision, CaseDecision
from apps.casework.services import CaseConflict
from apps.precise_citations import sources
from apps.precise_citations.boundary import digest
from apps.precise_citations.models import CitationSet

from .authority import GatewayAuthority
from .contract import ProviderSpec
from .models import CandidateBatch, GatewayRun
from .rerank import rerank
from .rerank_contract import RerankAudit, RerankProvider, candidate_id
from .test_support import FEATURES, GatewayFixture


class RankAuthority(GatewayAuthority):
    def __init__(self, pins, batch):
        self.pins, self.denied, self.epoch = pins, set(), 0
        run = batch.run
        q = sha256("عبارة محددة".encode()).hexdigest()
        self.grants = {
            ("USE", "CASE", str(pins["case_id"]), ""),
            ("PROCESS_CONTEXT", "DRAFT_FRAGMENT", q, q),
            ("PROCESS_CONTEXT", "CANDIDATE_BATCH", str(batch.pk), batch.digest),
            ("PROCESS_CONTEXT", run.source["kind"], run.source["id"], run.source["digest"]),
        }
        for i, entry in enumerate(batch.entries):
            pin = {**run.source, "locator": sources.locator("TEXT", entry["start"], entry["end"])}
            self.grants.add(("PROCESS_CONTEXT", "CANDIDATE", candidate_id(batch.digest, i), digest(pin)))

    def projection_epoch(self):
        return repr((self.epoch, sorted(self.denied), sorted(self.grants)))

    def permits(self, **values):
        return (values["task"] == "CITATION_RERANK"
                and values["provider_id"] == "synthetic-publication-directory"
                and values["subject_id"] == "editor"
                and values["auth_epoch"] == "epoch-1"
                and values["case_ref"] == self.pins["public_ref"]
                and values["destination_provider"] == "rank-fixture"
                and values["model_id"] == "rank-model"
                and values["model_version"] == "rank-v1"
                and (values["action"], values["resource_kind"]) not in self.denied
                and tuple(values[k] for k in ("action", "resource_kind", "resource_id",
                                               "resource_digest")) in self.grants)


class RankAdapter(RerankProvider):
    spec = ProviderSpec("rank-fixture", "rank-model", "rank-v1", "fixture-v1", "SYNTHETIC")

    def __init__(self):
        self.calls, self.raw, self.hook = [], None, None

    def generate(self, request):
        self.calls.append(request)
        if self.hook:
            self.hook()
        if self.raw is not None:
            return self.raw
        return json.dumps({"ranking": [c.candidate_id for c in reversed(request.candidates)]}).encode()


class Audit(RerankAudit):
    def __init__(self):
        self.events, self.allow = [], True

    def record(self, event):
        self.events.append(event)
        return self.allow


@override_settings(**FEATURES)
class RerankServiceTests(GatewayFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.ai_provider.raw = json.dumps({"candidates": [
            {"source_id": self.material["version_id"], "start": 0, "end": 9},
            {"source_id": self.material["version_id"], "start": 10, "end": 24},
        ]}).encode()
        self.run = self.request()
        self.batch = CandidateBatch.objects.get(run_id=self.run["id"])
        self.rank_authority = RankAuthority(self.receipt, self.batch)
        self.rank_provider, self.audit = RankAdapter(), Audit()
        settings = override_settings(FATWA_AI_CITATION_RERANK_ENABLED=True,
                                     FATWA_AI_RERANK_AUTHORITY=self.rank_authority,
                                     FATWA_AI_RERANK_PROVIDER=self.rank_provider,
                                     FATWA_AI_RERANK_AUDIT=self.audit)
        settings.enable()
        self.addCleanup(settings.disable)

    def rank(self, **changes):
        return rerank(**{**self.common, "run_id": self.run["id"],
                         "expected_batch_digest": self.batch.digest, "query": "عبارة محددة",
                         **changes})

    def test_permutation_is_ephemeral_and_pins_original_batch(self):
        before = list(CandidateBatch.objects.values())
        with patch("socket.socket.connect", side_effect=AssertionError("network forbidden")):
            result = self.rank()
        self.assertEqual(result["ranking"], (candidate_id(self.batch.digest, 1),
                                             candidate_id(self.batch.digest, 0)))
        request = self.rank_provider.calls[0]
        self.assertEqual(request.candidates[0].text, self.source_text[:9])
        self.assertNotIn("case_id", repr(request))
        self.assertEqual([e.status for e in self.audit.events], ["ADMITTED", "SUCCEEDED"])
        self.assertNotIn(self.source_text[:9], repr(self.audit.events))
        self.assertEqual(list(CandidateBatch.objects.values()), before)
        self.assertEqual((GatewayRun.objects.count(), AnswerRevision.objects.count(),
                          CaseDecision.objects.count(), CitationSet.objects.count()), (1, 0, 0, 0))

    def test_default_off_bad_exact_input_or_no_audit_stops_before_provider(self):
        for key, value in (
                ("FATWA_AI_CITATION_RERANK_ENABLED", False),
                ("FATWA_AI_RERANK_AUTHORITY", None), ("FATWA_AI_RERANK_AUDIT", None),
                ("FATWA_AI_DISABLED_PROVIDERS", {"rank-fixture"})):
            with self.subTest(key=key), override_settings(**{key: value}), self.assertRaises(CaseConflict):
                self.rank()
        for change in ({"expected_batch_digest": "0"*64}, {"query": "another query"},
                       {"synthetic_fixtures_only": False}, {"subject_id": "other"}):
            with self.subTest(change=change), self.assertRaises(CaseConflict):
                self.rank(**change)
        self.audit.allow = False
        with self.assertRaises(CaseConflict):
            self.rank()
        self.assertEqual(self.rank_provider.calls, [])

    def test_current_processing_rights_required_for_every_resource(self):
        for kind in ("DRAFT_FRAGMENT", "LIBRARY", "CANDIDATE_BATCH", "CANDIDATE"):
            self.rank_authority.denied = {("PROCESS_CONTEXT", kind)}
            with self.subTest(kind=kind), self.assertRaises(CaseConflict):
                self.rank()
        self.assertEqual(self.rank_provider.calls, [])

    def test_post_provider_identity_or_rank_authority_revocation_fails_closed(self):
        self.rank_provider.hook = lambda: self.rank_authority.denied.add(("USE", "CASE"))
        with self.assertRaises(CaseConflict):
            self.rank()
        self.assertEqual([e.status for e in self.audit.events], ["ADMITTED", "REVOKED"])
        self.rank_authority.denied.clear()
        self.rank_provider.hook = lambda: self.directory.identities.update(
            editor=replace(self.directory.identities["editor"], active=False))
        with self.assertRaises(CaseConflict):
            self.rank()
        self.assertEqual(self.audit.events[-1].status, "REVOKED")

    def test_invalid_or_abstaining_output_never_produces_rank(self):
        for raw, status in ((b'{"ranking":["invented"]}', "OUTPUT_REJECTED"),
                            (b'{"ranking":[]}', "ABSTAINED")):
            self.rank_provider.raw = raw
            result = self.rank()
            self.assertEqual((result["status"], result["ranking"]), (status, ()))

"""Real database boundaries with a synthetic adapter and an injected reviewed list."""

import json
from dataclasses import replace
from unittest.mock import patch

from django.conf import settings
from django.db import connection
from django.test import TransactionTestCase, override_settings

from apps.ai_gateway.privacy_test_support import ClassifiedSources
from apps.case_organization.models import OrganizationRevision
from apps.casework.models import AnswerRevision, Case, CaseDecision, CaseEvidence
from apps.casework.services import CaseConflict
from apps.precise_citations.models import CitationSet
from apps.precise_citations.test_support import FEATURES, FixtureAuthority
from apps.research_library.test_support import LibraryFixture

from .authority import GatewayAuthority
from .contract import ProviderSpec
from .models import GatewayRun
from .tag_candidates import suggest
from .tag_contract import TagProvider, catalogue_digest, digest
from .test_tag_contract import catalogue


class Authority(GatewayAuthority):
    def __init__(self, test):
        self.test, self.denied, self.generation = test, set(), 0
        self.grants = {
            ("USE", "CASE", str(test.receipt["case_id"]), ""),
            ("PROCESS_CONTEXT", "TAG_CATALOGUE", test.catalogue.catalogue_id, test.catalogue_seal),
            ("PROCESS_CONTEXT", "CASE_EVIDENCE", str(test.evidence.pk), test.evidence.text_sha256),
            ("PROCESS_CONTEXT", "CASE_EVIDENCE_RANGE", test.range_seal, test.range_seal),
        }
        self.hook = None

    def projection_epoch(self):
        return repr((sorted(self.grants), sorted(self.denied), self.generation))

    def permits(self, **values):
        if self.hook is not None:
            self.hook(values)
        return (
            values["task"] == "TAG_CANDIDATES"
            and values["provider_id"] == self.test.directory.provider_id
            and values["subject_id"] == "editor"
            and values["auth_epoch"] == "epoch-1"
            and values["case_ref"] == self.test.receipt["public_ref"]
            and values["destination_provider"] == "tag-fixture"
            and values["model_id"] == "tag-model"
            and values["model_version"] == "v1"
            and values["resource_kind"] not in self.denied
            and tuple(
                values[k] for k in ("action", "resource_kind", "resource_id", "resource_digest")
            )
            in self.grants
        )


class Adapter(TagProvider):
    spec = ProviderSpec("tag-fixture", "tag-model", "v1", "adapter-v1", "SYNTHETIC")

    def __init__(self):
        self.calls, self.raw, self.hook = [], None, None

    def generate(self, request):
        self.calls.append(request)
        if connection.in_atomic_block:
            raise AssertionError("adapter inside database transaction")
        if self.hook:
            self.hook()
        return (
            self.raw
            if self.raw is not None
            else json.dumps(
                {
                    "candidates": [
                        {"tag_id": "alpha", "start": request.start, "end": request.start + 2}
                    ]
                }
            ).encode()
        )


class TagFixture(LibraryFixture):
    def setUp(self):
        super().setUp()
        citation = override_settings(
            FATWA_PRECISE_CITATIONS_AUTHORITY=FixtureAuthority(self.receipt["public_ref"])
        )
        citation.enable()
        self.addCleanup(citation.disable)
        self.evidence = CaseEvidence.objects.get(case_id=self.receipt["case_id"], version=1)
        self.catalogue = catalogue()
        self.catalogue_seal = catalogue_digest(self.catalogue)
        self.range_seal = digest((str(self.evidence.pk), 1, self.evidence.text_sha256, 1, 8))
        self.tag_authority, self.tag_provider = Authority(self), Adapter()
        setting = override_settings(
            FATWA_AI_TAG_CANDIDATES_ENABLED=True,
            FATWA_AI_TAG_AUTHORITY=self.tag_authority,
            FATWA_AI_TAG_PROVIDER=self.tag_provider,
            FATWA_AI_TAG_REVIEWED_CATALOGUE=self.catalogue,
        )
        setting.enable()
        self.addCleanup(setting.disable)

    def run_tags(self, **changes):
        return suggest(
            **{
                **self.common,
                "expected_revision": 1,
                "expected_evidence_version": 1,
                "evidence_id": self.evidence.pk,
                "source_digest": self.evidence.text_sha256,
                "start": 1,
                "end": 8,
                "expected_catalogue_digest": self.catalogue_seal,
                **changes,
            }
        )

    def snapshot(self):
        return tuple(
            list(model.objects.order_by("pk").values())
            for model in (
                Case,
                CaseEvidence,
                OrganizationRevision,
                AnswerRevision,
                CaseDecision,
                CitationSet,
                GatewayRun,
            )
        )


@override_settings(**FEATURES, FATWA_AI_GATEWAY_ENABLED=True)
class TagCandidateTests(TagFixture, TransactionTestCase):
    def test_exact_unreviewed_tags_never_change_human_records(self):
        before = self.snapshot()
        with patch("socket.socket.connect", side_effect=AssertionError("network forbidden")):
            result = self.run_tags()
        self.assertEqual(result["status"], "CANDIDATES")
        self.assertEqual(result["review_state"], "UNREVIEWED")
        self.assertEqual(result["candidates"], ({"tag_id": "alpha", "start": 1, "end": 3},))
        self.assertEqual(self.tag_provider.calls[0].text, self.evidence.text[1:8])
        self.assertNotIn(str(self.receipt["case_id"]), repr(self.tag_provider.calls[0]))
        self.assertEqual(before, self.snapshot())

    def test_disabled_or_stale_inputs_and_each_missing_grant(self):
        for key, val in (
            ("FATWA_AI_TAG_CANDIDATES_ENABLED", False),
            ("FATWA_AI_TAG_AUTHORITY", None),
            ("FATWA_AI_TAG_REVIEWED_CATALOGUE", None),
            ("FATWA_AI_DISABLED_PROVIDERS", {"tag-fixture"}),
        ):
            with override_settings(**{key: val}), self.assertRaises(CaseConflict):
                self.run_tags()
        for change in (
            {"source_digest": "0" * 64},
            {"start": 0},
            {"expected_revision": 2},
            {"expected_catalogue_digest": "0" * 64},
            {"synthetic_fixtures_only": False},
        ):
            with self.subTest(change=change), self.assertRaises(CaseConflict):
                self.run_tags(**change)
        for kind in ("CASE", "CASE_EVIDENCE", "TAG_CATALOGUE", "CASE_EVIDENCE_RANGE"):
            self.tag_authority.denied = {kind}
            with self.subTest(kind=kind), self.assertRaises(CaseConflict):
                self.run_tags()
        self.assertFalse(self.tag_provider.calls)

    def test_mid_provider_revocation_or_adapter_swap_never_returns_candidate(self):
        self.tag_provider.hook = lambda: self.tag_authority.denied.add("TAG_CATALOGUE")
        with self.assertRaises(CaseConflict):
            self.run_tags()
        self.tag_authority.denied.clear()
        self.tag_provider.hook = lambda: setattr(
            self.tag_provider, "spec", replace(self.tag_provider.spec, model_version="v2")
        )
        with self.assertRaises(CaseConflict):
            self.run_tags()

    def test_last_epoch_callback_cannot_disable_feature_and_return_old_epoch(self):
        original = self.tag_authority.projection_epoch
        with patch.object(self.tag_authority, "projection_epoch", wraps=original) as count:
            self.assertEqual(self.run_tags()["status"], "CANDIDATES")
        total = count.call_count
        calls = 0

        def flip():
            nonlocal calls
            calls += 1
            old = original()
            if calls == total:
                settings.FATWA_AI_TAG_CANDIDATES_ENABLED = False
            return old

        with (
            override_settings(FATWA_AI_TAG_CANDIDATES_ENABLED=True),
            patch.object(self.tag_authority, "projection_epoch", side_effect=flip),
            self.assertRaises(CaseConflict),
        ):
            self.run_tags()
        self.assertEqual(calls, total)

    def test_raw_output_neither_new_tag_nor_scientific_or_action_output(self):
        for raw, status in (
            (b'{"candidates":[]}', "ABSTAINED"),
            (b'{"candidates":[{"tag_id":"new","start":1,"end":3}]}', "OUTPUT_REJECTED"),
            (b'{"candidates":[],"ruling":"new"}', "OUTPUT_REJECTED"),
        ):
            self.tag_provider.raw = raw
            result = self.run_tags()
            self.assertEqual((result["status"], result["candidates"]), (status, ()))

    def test_classification_denies_ai_even_with_read(self):
        privacy = ClassifiedSources(self, self.directory, "editor")
        privacy.classify("CASE", self.receipt["case_id"], actions=("READ",))
        with self.assertRaises(CaseConflict):
            self.run_tags()
        self.assertFalse(self.tag_provider.calls)
        privacy.allow("CASE", self.receipt["case_id"], "AI")
        self.assertEqual(self.run_tags()["status"], "CANDIDATES")

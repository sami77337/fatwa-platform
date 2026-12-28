"""Real native service boundary tests, with neutral local source bytes only."""

import uuid
from dataclasses import replace
from unittest.mock import patch

from django.conf import settings
from django.test import TransactionTestCase, override_settings

from apps.casework import services as cases
from apps.casework.models import Case
from apps.research_library.test_support import LibraryFixture

from . import hadith_native as native
from .boundary import digest as native_digest
from .hadith_reference import HadithBinding, HadithInput, HadithLocator, HadithRegistry
from .models import CitationAnchor, CitationReview, CitationSet
from .numbered_verse_registry import AccessContext, SourceUseAuthority
from .test_hadith_reference import BODY, NOTICE, ROWS, digest
from .test_support import FEATURES, FixtureAuthority


class ExactSourceAuthority(SourceUseAuthority):
    def __init__(self):
        self.grants = set()
        self.seen = []

    def projection_epoch(self):
        return repr(sorted(self.grants, key=repr))

    def permits(self, *, context, action, binding, locator):
        self.seen.append((context, action, binding.digest, locator))
        return (context, action, binding.digest, locator) in self.grants


@override_settings(**FEATURES)
class HadithNativeTests(LibraryFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        pin = HadithBinding("neutral-work", "neutral-edition", "v1",
                            digest(BODY), digest(NOTICE), ROWS)
        self.source = HadithInput(pin, BODY, NOTICE)
        self.locator = HadithLocator(pin.work_ref, pin.edition_ref, pin.version_ref,
                                     pin.digest, "ch-A", "9a")
        self.source_authority = ExactSourceAuthority()
        self.registry = HadithRegistry((self.source,), authority=self.source_authority)
        self.citation_authority = FixtureAuthority(self.receipt["public_ref"])
        actor = self.directory.identities["editor"]
        self.context = AccessContext(self.directory.provider_id, actor.subject_id,
                                     actor.role, actor.auth_epoch, self.receipt["public_ref"])
        flags = override_settings(
            FATWA_PRECISE_HADITH_ENABLED=True,
            FATWA_PRECISE_HADITH_REGISTRY=self.registry,
            FATWA_PRECISE_CITATIONS_AUTHORITY=self.citation_authority,
        )
        flags.enable()
        self.addCleanup(flags.disable)

    def allow(self, operation):
        self.source_authority.grants.add(
            (self.context, operation, self.source.binding.digest, self.locator))

    def assert_no_persisted_citation(self):
        self.assertFalse(CitationSet.objects.exists())
        self.assertFalse(CitationAnchor.objects.exists())
        self.assertFalse(CitationReview.objects.exists())

    def test_exact_literal_pin_and_no_persistence(self):
        before = Case.objects.get(pk=self.receipt["case_id"]).revision
        self.allow("READ")
        calls = []
        self.citation_authority.hook = lambda values: calls.append(values)
        result = native.read_hadith(**self.common, locator=self.locator)
        self.assertEqual(result.text_bytes, b"neutral A  ")
        self.assertEqual(result.notice, NOTICE)
        self.assertEqual(result.locator, self.locator)
        self.assertGreaterEqual(len(calls), 2)
        expected_resource = native_digest({
            "schema": "hadith-native.dev.v1",
            "locator": {
                "work_ref": self.locator.work_ref,
                "edition_ref": self.locator.edition_ref,
                "version_ref": self.locator.version_ref,
                "binding_digest": self.locator.binding_digest,
                "chapter": self.locator.chapter,
                "hadith": self.locator.hadith,
            },
        })
        for call in calls:
            self.assertEqual(call["kind"], "HADITH")
            self.assertEqual(call["action"], "READ_SOURCE")
            self.assertEqual(call["resource_id"], expected_resource)
            self.assertEqual(call["resource_digest"], self.locator.binding_digest)
            self.assertEqual(call["case_ref"], self.receipt["public_ref"])
            self.assertEqual(call["subject_id"], self.context.subject_id)
        self.assertEqual(Case.objects.get(pk=self.receipt["case_id"]).revision, before)
        self.assert_no_persisted_citation()

    def test_distinct_read_and_cite_at_both_authorities(self):
        self.allow("READ")
        with self.assertRaises(cases.CaseConflict):
            native.cite_hadith_candidate(**self.common, locator=self.locator)
        self.citation_authority.denied.add("READ_SOURCE")
        with self.assertRaises(cases.CaseConflict):
            native.read_hadith(**self.common, locator=self.locator)
        self.citation_authority.denied.clear()
        self.source_authority.grants.clear()
        self.allow("CITE")
        result = native.cite_hadith_candidate(**self.common, locator=self.locator)
        self.assertEqual(result.locator, self.locator)
        self.assertFalse(hasattr(result, "text_bytes"))
        self.assertFalse(hasattr(result, "notice"))
        with self.assertRaises(cases.CaseConflict):
            native.read_hadith(**self.common, locator=self.locator)
        self.citation_authority.denied.add("CITE_SOURCE")
        with self.assertRaises(cases.CaseConflict):
            native.cite_hadith_candidate(**self.common, locator=self.locator)
        self.assert_no_persisted_citation()

    def test_disabled_or_untrusted_configuration(self):
        self.allow("READ")
        for settings in (
            {"FATWA_PRECISE_HADITH_ENABLED": False},
            {"FATWA_PRECISE_HADITH_ENABLED": 1},
            {"FATWA_PRECISE_CITATIONS_ENABLED": False},
            {"FATWA_PRECISE_HADITH_REGISTRY": None},
            {"FATWA_PRECISE_HADITH_REGISTRY": HadithRegistry((self.source,))},
            {"FATWA_PRECISE_CITATIONS_AUTHORITY": None},
            {"FATWA_CASEWORK_IDENTITY_PROVIDER": None},
        ):
            with self.subTest(settings=settings), override_settings(**settings), self.assertRaises(cases.CaseConflict):
                native.read_hadith(**self.common, locator=self.locator)
        with patch.dict("os.environ", {"FATWA_PRODUCTION": "1"}), self.assertRaises(cases.CaseConflict):
            native.read_hadith(**self.common, locator=self.locator)
        with self.assertRaises(cases.CaseConflict):
            native.read_hadith(**{**self.common, "synthetic_fixtures_only": False}, locator=self.locator)

    def test_wrong_identity_scope_or_exact_locator_never_resolves(self):
        self.allow("READ")
        for common, locator in (
            ({**self.common, "subject_id": "other"}, self.locator),
            (self.common, replace(self.locator, binding_digest="0" * 64)),
            (self.common, replace(self.locator, work_ref="wrong")),
            (self.common, replace(self.locator, edition_ref="wrong")),
            (self.common, replace(self.locator, version_ref="v2")),
            (self.common, replace(self.locator, chapter="ch-B")),
            (self.common, replace(self.locator, hadith="other")),
            (self.common, {"chapter": "ch-A", "hadith": "9a"}),
        ):
            with self.subTest(common=common, locator=locator), self.assertRaises(cases.CaseConflict):
                native.read_hadith(**common, locator=locator)
        # Even a valid directory identity must currently include the owner case.
        actor = self.directory.identities["editor"]
        self.directory.identities["editor"] = replace(actor, case_keys=frozenset({"other-case"}))
        with self.assertRaises(cases.CaseConflict):
            native.read_hadith(**self.common, locator=self.locator)

    def test_late_citation_callback_revokes_independent_source_grant(self):
        for action, method, native_action in (
            ("READ", native.read_hadith, "READ_SOURCE"),
            ("CITE", native.cite_hadith_candidate, "CITE_SOURCE"),
        ):
            self.allow(action)
            hits = []
            def revoke(values):
                if values["kind"] == "HADITH" and values["action"] == native_action:
                    hits.append(values)
                    if len(hits) >= 2:
                        self.source_authority.grants.clear()
            self.citation_authority.hook = revoke
            with self.subTest(action=action), self.assertRaises(cases.CaseConflict):
                method(**self.common, locator=self.locator)
            self.assertGreaterEqual(len(hits), 2)
        self.assert_no_persisted_citation()

    def test_final_source_epoch_cannot_disable_or_replace_registry(self):
        for action, method, setting, replacement in (
            ("READ", native.read_hadith, native.FLAG, False),
            ("CITE", native.cite_hadith_candidate, native.REGISTRY,
             HadithRegistry((self.source,), authority=self.source_authority)),
        ):
            self.source_authority.grants.clear()
            self.allow(action)
            citation_calls, changes = [], []
            self.citation_authority.hook = citation_calls.append
            original = self.source_authority.projection_epoch

            def mutate_after_return_value_is_captured():
                epoch = original()
                if len(citation_calls) >= 2:
                    changes.append(setting)
                    setattr(settings, setting, replacement)
                return epoch

            with self.subTest(action=action), override_settings(
                **{native.FLAG: True, native.REGISTRY: self.registry}
            ), patch.object(
                self.source_authority, "projection_epoch",
                side_effect=mutate_after_return_value_is_captured,
            ):
                with self.assertRaises(cases.CaseConflict):
                    method(**self.common, locator=self.locator)
            self.assertTrue(changes, "The actual last source epoch callback must execute")
        self.assert_no_persisted_citation()

    def test_source_grant_does_not_cross_to_another_authorized_case(self):
        self.allow("READ")
        key = uuid.uuid4().hex
        second = cases.intake_case(
            original_question="neutral second case",
            source_event_id=key,
            requester_id="private-" + key,
            idempotency_key=key,
            synthetic_fixtures_only=True,
        )
        actor = self.directory.identities["editor"]
        self.directory.identities["editor"] = replace(
            actor, case_keys=actor.case_keys | {second["public_ref"]})
        self.citation_authority.refs.add(second["public_ref"])
        with self.assertRaises(cases.CaseConflict):
            native.read_hadith(**{**self.common, "case_id": second["case_id"]},
                               locator=self.locator)
        self.assert_no_persisted_citation()

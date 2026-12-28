"""Native case/authority boundary for neutral numbered-source fixtures."""
from dataclasses import replace
from unittest.mock import patch

from django.conf import settings

from django.test import TransactionTestCase, override_settings

from apps.casework import services as cases
from apps.casework.models import Case
from apps.research_library.test_support import LibraryFixture

from . import numbered_verse_native as native
from .models import CitationAnchor, CitationReview, CitationSet
from .numbered_verse_registry import AccessContext, EditionRegistry, VerseLocator
from .test_numbered_verse_registry import Authority, NOTICE, edition
from .test_support import FEATURES, FixtureAuthority


@override_settings(**FEATURES)
class NumberedVerseNativeTests(LibraryFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.source = edition("neutral-native", "v1")
        self.authority_verse = Authority()
        self.registry = EditionRegistry((self.source,), authority=self.authority_verse)
        self.citation_authority = FixtureAuthority(self.receipt["public_ref"])
        self.locator = VerseLocator(self.source.binding.edition_ref,
                                   self.source.binding.digest, 1, 1, 2)
        actor = self.directory.identities["editor"]
        self.context = AccessContext(self.directory.provider_id, actor.subject_id,
                                     actor.role, actor.auth_epoch, self.receipt["public_ref"])
        flags = override_settings(
            FATWA_PRECISE_NUMBERED_VERSES_ENABLED=True,
            FATWA_PRECISE_NUMBERED_VERSES_REGISTRY=self.registry,
            FATWA_PRECISE_CITATIONS_AUTHORITY=self.citation_authority,
        )
        flags.enable()
        self.addCleanup(flags.disable)

    def test_exact_case_identity_and_read_no_persistent_changes(self):
        before = Case.objects.get(pk=self.receipt["case_id"]).revision
        self.authority_verse.allow(self.context, "READ", self.locator)
        result = native.read_numbered_verse(**self.common, locator=self.locator)
        self.assertEqual(result.notice, NOTICE)
        self.assertEqual([x.text_bytes for x in result.verses],
                         [b"neutral A  ", "neutral \u0301B".encode()])
        self.assertEqual(result.locator, self.locator)
        self.assertEqual(Case.objects.get(pk=self.receipt["case_id"]).revision, before)
        self.assertFalse(CitationSet.objects.exists())
        self.assertFalse(CitationAnchor.objects.exists())
        self.assertFalse(CitationReview.objects.exists())

    def test_independent_read_and_cite_permissions(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        with self.assertRaises(cases.CaseConflict):
            native.cite_numbered_verse_candidate(**self.common, locator=self.locator)
        self.authority_verse.grants.clear()
        self.authority_verse.allow(self.context, "CITE", self.locator)
        result = native.cite_numbered_verse_candidate(**self.common, locator=self.locator)
        self.assertEqual(result.locator, self.locator)
        self.assertFalse(hasattr(result, "verses"))
        with self.assertRaises(cases.CaseConflict):
            native.read_numbered_verse(**self.common, locator=self.locator)
        self.citation_authority.denied.add("CITE_SOURCE")
        with self.assertRaises(cases.CaseConflict):
            native.cite_numbered_verse_candidate(**self.common, locator=self.locator)

    def test_default_off_and_wrong_authorities_fail_closed(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        for flags in (
            {"FATWA_PRECISE_NUMBERED_VERSES_ENABLED": False},
            {"FATWA_PRECISE_NUMBERED_VERSES_ENABLED": 1},
            {"FATWA_PRECISE_NUMBERED_VERSES_REGISTRY": None},
            {"FATWA_PRECISE_CITATIONS_AUTHORITY": None},
        ):
            with self.subTest(flags=flags), override_settings(**flags), self.assertRaises(cases.CaseConflict):
                native.read_numbered_verse(**self.common, locator=self.locator)
        with self.assertRaises(cases.CaseConflict):
            native.read_numbered_verse(**{**self.common, "synthetic_fixtures_only": False}, locator=self.locator)

    def test_case_actor_and_exact_locator_pins_do_not_cross(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        for common, locator in (
            ({**self.common, "subject_id": "other"}, self.locator),
            (self.common, replace(self.locator, edition_digest="0" * 64)),
            (self.common, replace(self.locator, start=2)),
            (self.common, self.locator.__dict__ if hasattr(self.locator, "__dict__") else {"chapter": 1}),
        ):
            with self.subTest(common=common, locator=locator), self.assertRaises(cases.CaseConflict):
                native.read_numbered_verse(**common, locator=locator)

    def test_revocation_by_later_citation_callback_discards_projection(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        count = 0
        def revoke_on_later_callback(values):
            nonlocal count
            if values["kind"] == "NUMBERED_VERSE" and values["action"] == "READ_SOURCE":
                count += 1
                if count >= 2:
                    self.authority_verse.grants.clear()
                    self.authority_verse.epoch += 1
        self.citation_authority.hook = revoke_on_later_callback
        with self.assertRaises(cases.CaseConflict):
            native.read_numbered_verse(**self.common, locator=self.locator)
        self.assertGreaterEqual(count, 2)
        self.assertFalse(CitationSet.objects.exists())

    def test_final_source_epoch_cannot_disable_or_replace_registry(self):
        for action, method, setting, replacement in (
            ("READ", native.read_numbered_verse, native.FLAG, False),
            ("CITE", native.cite_numbered_verse_candidate, native.REGISTRY,
             EditionRegistry((self.source,), authority=self.authority_verse)),
        ):
            self.authority_verse.grants.clear()
            self.authority_verse.allow(self.context, action, self.locator)
            citation_calls, changes = [], []
            self.citation_authority.hook = citation_calls.append
            original = self.authority_verse.projection_epoch

            def mutate_after_return_value_is_captured():
                epoch = original()
                # Only after the registry projection and the later independent
                # citation checks, not during the earlier registry reads.
                if len(citation_calls) >= 2:
                    changes.append(setting)
                    setattr(settings, setting, replacement)
                return epoch

            with self.subTest(action=action), override_settings(
                **{native.FLAG: True, native.REGISTRY: self.registry}
            ), patch.object(
                self.authority_verse, "projection_epoch",
                side_effect=mutate_after_return_value_is_captured,
            ):
                with self.assertRaises(cases.CaseConflict):
                    method(**self.common, locator=self.locator)
            self.assertTrue(changes, "The actual last source epoch callback must execute")
        self.assertFalse(CitationSet.objects.exists())
        self.assertFalse(CitationAnchor.objects.exists())
        self.assertFalse(CitationReview.objects.exists())

    def test_later_citation_epoch_cannot_remove_numbered_registry(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        citation_calls, source_final, changes = [], [], []
        self.citation_authority.hook = citation_calls.append
        source_epoch = self.authority_verse.projection_epoch
        citation_epoch = self.citation_authority.projection_epoch

        def mark_source_final():
            if len(citation_calls) >= 2:
                source_final.append(True)
            return source_epoch()

        def remove_registry():
            epoch = citation_epoch()
            if source_final:
                changes.append(True)
                setattr(settings, native.REGISTRY, None)
            return epoch

        with override_settings(**{native.REGISTRY: self.registry}), patch.object(
            self.authority_verse, "projection_epoch", side_effect=mark_source_final,
        ), patch.object(self.citation_authority, "projection_epoch", side_effect=remove_registry):
            with self.assertRaises(cases.CaseConflict):
                native.read_numbered_verse(**self.common, locator=self.locator)
        self.assertTrue(changes, "The citation epoch callback after source final pin must execute")
        self.assertFalse(CitationSet.objects.exists())

    def test_one_policy_object_cannot_supply_both_independent_authorities(self):
        class CombinedAuthority(FixtureAuthority, Authority):
            def projection_epoch(self):
                return "combined-policy-v1"

            def permits(self, **kwargs):
                return True

        combined = CombinedAuthority(self.receipt["public_ref"])
        registry = EditionRegistry((self.source,), authority=combined)
        with override_settings(
            FATWA_PRECISE_CITATIONS_AUTHORITY=combined,
            FATWA_PRECISE_NUMBERED_VERSES_REGISTRY=registry,
        ):
            for read in (native.read_numbered_verse, native.cite_numbered_verse_candidate):
                with self.assertRaises(cases.CaseConflict):
                    read(**self.common, locator=self.locator)

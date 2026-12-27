"""Entirely fabricated registry and locator fixtures; no scripture or real edition."""
import unittest
from dataclasses import fields, replace
from hashlib import sha256

from .numbered_verse_source import SourcePin
from .numbered_verse_registry import (
    AccessContext, CitationCandidate, EditionBinding, EditionInput, EditionRegistry,
    ReadProjection, RegistryDenied, SourceUseAuthority, VerseLocator,
)

NOTICE = b"\n\n# fabricated notice\n# fabricated end\n"
META = b'<quran type="metadata" version="test"><suras><sura index="1" ayas="2" start="0"/><sura index="2" ayas="1" start="2"/></suras></quran>'
BODY_A = "1|1|neutral A  \n1|2|neutral \u0301B\n2|1|neutral C\n".encode("utf-8")
BODY_B = BODY_A.replace(b"neutral A", b"neutral Z")
ALICE = AccessContext("test-provider", "alice", "reviewer", "epoch-1", "test-case")
BOB = replace(ALICE, subject_id="bob")


def edition(ref, version, body=BODY_A, metadata=META, counts=(2, 1)):
    text = body + NOTICE
    pin = SourcePin("fabricated-source", version, "test-variant", "test",
                    sha256(text).hexdigest(), sha256(metadata).hexdigest(),
                    sha256(NOTICE).hexdigest(), counts)
    return EditionInput(EditionBinding(ref, pin), text, metadata)


class Authority(SourceUseAuthority):
    def __init__(self):
        self.grants = set()
        self.epoch = 1
        self.calls = []
        self.hook = None

    def projection_epoch(self):
        return repr((self.epoch, sorted(map(repr, self.grants))))

    def allow(self, ctx, action, locator):
        self.grants.add((ctx, action, locator.edition_ref, locator.edition_digest,
                         locator.chapter, locator.start, locator.end))

    def permits(self, *, context, action, binding, locator):
        self.calls.append((context, action, binding, locator))
        answer = (context, action, binding.edition_ref, binding.digest,
                  locator.chapter, locator.start, locator.end) in self.grants
        if self.hook:
            return self.hook(answer)
        return answer


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.a = edition("fabricated-A", "v1")
        self.b = edition("fabricated-B", "v2", BODY_B)
        self.auth = Authority()
        self.registry = EditionRegistry((self.a, self.b), authority=self.auth)
        self.first = VerseLocator(self.a.binding.edition_ref, self.a.binding.digest, 1, 1, 2)
        self.last = replace(self.first, chapter=2, start=1, end=1)
        self.other = replace(self.first, edition_ref=self.b.binding.edition_ref,
                             edition_digest=self.b.binding.digest)

    def test_read_returns_exact_unicode_bytes_coordinates_and_notice(self):
        for location in (self.first, self.last, self.other):
            self.auth.allow(ALICE, "READ", location)
        a = self.registry.read(self.first, context=ALICE)
        self.assertIs(type(a), ReadProjection)
        self.assertEqual(a.binding, self.a.binding)
        self.assertEqual(a.locator, self.first)
        self.assertEqual(a.notice, NOTICE)
        self.assertEqual([(v.chapter, v.verse, v.text_bytes) for v in a.verses],
                         [(1, 1, b"neutral A  "), (1, 2, "neutral \u0301B".encode())])
        self.assertEqual(self.registry.read(self.last, context=ALICE).verses[0].text_bytes,
                         b"neutral C")
        self.assertEqual(self.registry.read(self.other, context=ALICE).verses[0].text_bytes,
                         b"neutral Z  ")

    def test_cite_and_read_are_independent_and_export_is_not_implemented(self):
        self.auth.allow(ALICE, "READ", self.first)
        with self.assertRaises(RegistryDenied):
            self.registry.cite_candidate(self.first, context=ALICE)
        self.auth.grants.clear()
        self.auth.allow(ALICE, "CITE", self.first)
        candidate = self.registry.cite_candidate(self.first, context=ALICE)
        self.assertIs(type(candidate), CitationCandidate)
        self.assertEqual(candidate.binding, self.a.binding)
        self.assertEqual(candidate.locator, self.first)
        self.assertEqual({f.name for f in fields(candidate)}, {"binding", "locator"})
        self.assertNotIn("neutral", repr(candidate))
        with self.assertRaises(RegistryDenied):
            self.registry.read(self.first, context=ALICE)
        self.assertFalse(hasattr(self.registry, "export"))

    def test_denied_unknown_edition_and_mismatched_pin_share_generic_error(self):
        mismatched = replace(self.first, edition_digest=self.b.binding.digest)
        unknown = replace(self.first, edition_ref="unknown")
        for location in (self.first, mismatched, unknown):
            with self.subTest(location=location), self.assertRaisesRegex(RegistryDenied,
                                                                         "^numbered_source_unavailable$"):
                self.registry.read(location, context=ALICE)

    def test_grant_does_not_cross_actor_edition_version_coordinate_or_workflow(self):
        self.auth.allow(ALICE, "READ", self.first)
        self.registry.read(self.first, context=ALICE)
        for ctx, location in ((BOB, self.first),
                              (replace(ALICE, auth_epoch="epoch-2"), self.first),
                              (replace(ALICE, workflow_ref="other-case"), self.first),
                              (ALICE, self.other),
                              (ALICE, self.last)):
            with self.subTest(ctx=ctx, location=location), self.assertRaises(RegistryDenied):
                self.registry.read(location, context=ctx)

    def test_revoked_grant_and_nonliteral_authority_results_fail_closed(self):
        self.auth.allow(ALICE, "READ", self.first)
        def revoke(answer):
            self.auth.grants.clear()
            self.auth.epoch += 1
            return answer
        self.auth.hook = revoke
        with self.assertRaises(RegistryDenied):
            self.registry.read(self.first, context=ALICE)
        self.auth.hook = lambda answer: 1
        self.auth.allow(ALICE, "READ", self.first)
        with self.assertRaises(RegistryDenied):
            self.registry.read(self.first, context=ALICE)

    def test_unavailable_authority_fails_closed_for_both_actions(self):
        reg = EditionRegistry((self.a,), authority=None)
        for call in (reg.read, reg.cite_candidate):
            with self.assertRaises(RegistryDenied):
                call(self.first, context=ALICE)
        self.auth.allow(ALICE, "READ", self.first)
        self.auth.hook = lambda answer: (_ for _ in ()).throw(RuntimeError("private diagnostic"))
        with self.assertRaisesRegex(RegistryDenied, "^numbered_source_unavailable$"):
            self.registry.read(self.first, context=ALICE)

    def test_registry_rejects_aliases_same_edition_conflict_and_invalid_originals(self):
        bad_text = replace(self.a, raw_text=self.a.raw_text + b"# extra")
        same_ref = replace(self.b, binding=replace(self.b.binding, edition_ref=self.a.binding.edition_ref))
        alias = replace(self.a, binding=replace(self.a.binding, edition_ref="alias"))
        conflict = edition("conflict", "v1", BODY_B)
        for inputs in ((bad_text,), (self.a, same_ref), (self.a, alias),
                       (self.a, conflict), (self.a, self.a)):
            with self.subTest(inputs=len(inputs)), self.assertRaises(ValueError):
                EditionRegistry(inputs, authority=self.auth)

    def test_exact_pin_replacement_is_not_silent_even_with_same_ref_and_grant(self):
        replacement = edition(self.a.binding.edition_ref, "v2", BODY_B)
        newer = EditionRegistry((replacement,), authority=self.auth)
        self.auth.allow(ALICE, "READ", self.first)
        with self.assertRaises(RegistryDenied):
            newer.read(self.first, context=ALICE)
        updated = replace(self.first, edition_digest=replacement.binding.digest)
        self.auth.allow(ALICE, "READ", updated)
        self.assertEqual(newer.read(updated, context=ALICE).verses[0].text_bytes, b"neutral Z  ")

    def test_bad_numeric_type_bounds_and_cross_chapter_are_denied(self):
        for changes in ({"chapter": True}, {"chapter": 0}, {"start": 0},
                        {"end": "2"}, {"end": 51}, {"start": 2, "end": 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(self.first, **changes)
        for location in (replace(self.first, chapter=3),
                         replace(self.first, chapter=2, start=1, end=2)):
            self.auth.allow(ALICE, "READ", location)
            self.auth.allow(ALICE, "CITE", location)
            for call in (self.registry.read, self.registry.cite_candidate):
                with self.assertRaises(RegistryDenied):
                    call(location, context=ALICE)

    def test_exact_50_boundary_and_first_last_coordinates(self):
        body = b"".join(f"1|{n}|neutral placeholder {n}\n".encode()
                       for n in range(1, 52))
        meta = b'<quran type="metadata" version="test"><suras><sura index="1" ayas="51" start="0"/></suras></quran>'
        entry = edition("wide", "wide-v1", body, meta, (51,))
        registry = EditionRegistry((entry,), authority=self.auth)
        location = VerseLocator("wide", entry.binding.digest, 1, 2, 51)
        self.auth.allow(ALICE, "READ", location)
        result = registry.read(location, context=ALICE)
        self.assertEqual(len(result.verses), 50)
        self.assertEqual((result.verses[0].verse, result.verses[-1].verse), (2, 51))
        with self.assertRaises(ValueError):
            replace(location, start=1)

    def test_entry_and_binding_are_immutable_and_no_source_list_is_exposed(self):
        from dataclasses import FrozenInstanceError
        with self.assertRaises(FrozenInstanceError):
            self.a.binding.edition_ref = "another"
        with self.assertRaises(FrozenInstanceError):
            self.registry.authority = None
        self.assertFalse(hasattr(self.registry, "choices"))
        self.assertNotIn("neutral", repr(self.a))
        self.assertNotIn("neutral", repr(self.registry))

    def test_binding_digest_commits_to_every_pin_component_and_reference(self):
        p = self.a.binding.pin
        variants = ({"source_id": "second"}, {"version": "other-version"},
                    {"variant": "another"}, {"metadata_version": "v-other"},
                    {"text_sha256": "0" * 64}, {"metadata_sha256": "1" * 64},
                    {"notice_sha256": "2" * 64}, {"chapter_counts": (1, 2)})
        for changes in variants:
            candidate = replace(self.a.binding, pin=replace(p, **changes))
            with self.subTest(changes=changes):
                self.assertNotEqual(candidate.digest, self.a.binding.digest)
        self.assertNotEqual(replace(self.a.binding, edition_ref="new-ref").digest,
                            self.a.binding.digest)

    def test_late_revocation_and_malformed_epoch_never_release_projection(self):
        for operation, action in ((self.registry.read, "READ"),
                                  (self.registry.cite_candidate, "CITE")):
            self.auth.grants.clear()
            self.auth.calls.clear()
            self.auth.allow(ALICE, action, self.first)
            def late(answer):
                if len(self.auth.calls) == 2:
                    self.auth.epoch += 1
                    self.auth.grants.clear()
                return answer
            self.auth.hook = late
            with self.assertRaises(RegistryDenied):
                operation(self.first, context=ALICE)
        self.auth.hook = None
        self.auth.allow(ALICE, "READ", self.first)
        self.auth.projection_epoch = lambda: 7
        with self.assertRaises(RegistryDenied):
            self.registry.read(self.first, context=ALICE)

    def test_wire_dict_and_fabricated_context_are_not_accepted(self):
        from dataclasses import asdict
        self.auth.allow(ALICE, "READ", self.first)
        with self.assertRaises(RegistryDenied):
            self.registry.read(asdict(self.first), context=ALICE)
        with self.assertRaises(RegistryDenied):
            self.registry.read(self.first, context=asdict(ALICE))
        with self.assertRaises(ValueError):
            replace(ALICE, subject_id="")

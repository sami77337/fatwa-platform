"""Offline exact-byte/public redistribution contract, no real data."""
import hashlib
import json
import unittest
from dataclasses import replace

from apps.public_dataset_release import verifier as v


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


FILES = {"items/0001.json": b'{"synthetic":true}', "items/0002.txt": b"synthetic fixture"}
ITEMS = [
    {"ordinal": 1, "item_id": "synthetic-item-1", "source_id": "synthetic-source-1",
     "source_version": 3, "source_sha256": "1" * 64, "file_paths": ["items/0001.json"]},
    {"ordinal": 2, "item_id": "synthetic-item-2", "source_id": "synthetic-source-2",
     "source_version": 8, "source_sha256": "2" * 64, "file_paths": ["items/0002.txt"]},
]
MANIFEST = {
    "schema": "fatwa.public-dataset-release.v1", "synthetic": True,
    "dataset_id": "synthetic-dataset-1", "version": 1, "release_date": "2026-12-27",
    "previous_manifest_sha256": None,
    "description": "Synthetic scope", "fields": ["synthetic-field-1"],
    "license_id": "synthetic-license-1", "license_terms_sha256": "3" * 64,
    "items": ITEMS,
    "files": [{"path": path, "size": len(raw), "sha256": sha(raw)}
              for path, raw in FILES.items()],
}


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads(wire(MANIFEST))
        self.raw = wire(self.manifest)
        self.files = FILES.copy()
        self.release = self.grant()
        self.rights = self.item_grants()

    def grant(self):
        return v.ReleaseGrant(
            manifest_sha256=sha(self.raw), dataset_id=self.manifest["dataset_id"],
            version=self.manifest["version"], author_id="synthetic-author-1",
            reviewer_id="synthetic-reviewer-1", revision=2, approved=True,
            reviewer_current=True, expires_at=1000)

    def item_grants(self):
        grants = {}
        for item in self.manifest["items"]:
            identities = tuple(v.FilePin(f["path"], f["size"], f["sha256"])
                               for f in self.manifest["files"]
                               if f["path"] in item["file_paths"])
            grants[item["item_id"]] = v.ItemGrant(
                manifest_sha256=sha(self.raw), item_id=item["item_id"],
                source_id=item["source_id"], source_version=item["source_version"],
                source_sha256=item["source_sha256"], license_id=self.manifest["license_id"],
                license_terms_sha256=self.manifest["license_terms_sha256"],
                revision=4, public_version_current=True,
                redistribute_metadata=True, redistribute_files=identities, expires_at=1000)
        return grants

    def refresh(self):
        self.raw = wire(self.manifest)
        self.release = self.grant()
        self.rights = self.item_grants()

    def verify(self, *, enabled=True, synthetic=True, release=None, item=None, previous=None,
               epoch=lambda: 1, clock=lambda: 100):
        return v.verify(self.raw, self.files, release_current=release or (lambda: self.release),
                        item_current=item or self.rights.get, previous=previous,
                        projection_epoch=epoch,
                        now=clock, enabled=enabled, synthetic=synthetic)

    def test_disabled_and_explicit_synthetic_flags(self):
        for enabled, synthetic in [(False, True), (True, False), (1, True), (True, 1)]:
            with (self.subTest(enabled=enabled, synthetic=synthetic),
                  self.assertRaises(v.ReleaseError)):
                self.verify(enabled=enabled, synthetic=synthetic)
        self.manifest["synthetic"] = False
        self.refresh()
        with self.assertRaises(v.ReleaseError):
            self.verify()

    def test_exact_valid_manifest_returns_only_verification_not_publication(self):
        result = self.verify()
        self.assertEqual(result.manifest_sha256, sha(self.raw))
        self.assertEqual(result.dataset_id, "synthetic-dataset-1")
        self.assertEqual(result.version, 1)
        self.assertEqual(result.release_date, "2026-12-27")
        self.assertEqual(result.item_count, 2)
        self.assertEqual(result.file_count, 2)
        self.assertEqual(result.total_bytes, sum(map(len, FILES.values())))
        self.assertFalse(result.published)

    def test_missing_extra_wrong_file_bytes_detected(self):
        for files in ({**FILES, "items/0003.txt": b"x"},
                      {"items/0001.json": FILES["items/0001.json"]},
                      {**FILES, "items/0001.json": b"x" * len(FILES["items/0001.json"])}):
            self.files = files
            with self.assertRaises(v.ReleaseError):
                self.verify()

    def test_manifest_order_and_file_scope_are_exact(self):
        variants = [
            lambda m: m["items"].reverse(),
            lambda m: m["files"].reverse(),
            lambda m: m["items"][1].update(item_id=m["items"][0]["item_id"]),
            lambda m: m["items"][1].update(file_paths=["items/0001.json"]),
            lambda m: m["files"][0].update(path="../private"),
            lambda m: m["files"][0].update(size=True),
            lambda m: m["files"][0].update(sha256="0" * 64),
            lambda m: m["items"][0].update(private_case_id="synthetic-private"),
        ]
        for mutation in variants:
            self.manifest = json.loads(wire(MANIFEST))
            mutation(self.manifest)
            self.refresh()
            with self.subTest(manifest=self.manifest), self.assertRaises(v.ReleaseError):
                self.verify()

    def test_one_source_version_cannot_claim_conflicting_digests(self):
        first, second = self.manifest["items"]
        second.update(source_id=first["source_id"], source_version=first["source_version"])
        self.assertNotEqual(first["source_sha256"], second["source_sha256"])
        # Matching per-item grant snapshots cannot make contradictory source
        # provenance internally consistent, even on synthetic manifests.
        self.refresh()
        with self.assertRaisesRegex(v.ReleaseError, "source_version_digest_conflict"):
            self.verify()

    def test_same_source_version_may_supply_disjoint_files_under_exact_pin(self):
        first, second = self.manifest["items"]
        second.update(source_id=first["source_id"], source_version=first["source_version"],
                      source_sha256=first["source_sha256"])
        self.refresh()
        result = self.verify()
        self.assertEqual(result.item_count, 2)
        self.assertEqual(result.file_count, 2)
        self.assertFalse(result.published)

    def test_distinct_versions_of_one_source_keep_separate_grant_pins(self):
        first, second = self.manifest["items"]
        second.update(source_id=first["source_id"])
        self.assertNotEqual(first["source_version"], second["source_version"])
        self.refresh()
        result = self.verify()
        self.assertEqual(result.item_count, 2)
        self.assertFalse(result.published)

    def test_manifest_bytes_strict_canonical_duplicate_and_unknown_fields(self):
        for raw in (self.raw + b"\n",
                    self.raw.replace(b'"schema":', b'"schema":"other","schema":', 1)):
            self.raw = raw
            with self.assertRaises(v.ReleaseError):
                self.verify()
        self.manifest["private_text"] = "synthetic note"
        self.refresh()
        with self.assertRaises(v.ReleaseError):
            self.verify()

    def test_release_approval_must_be_independent_current_and_exact(self):
        for grant in [
            None, replace(self.release, approved=False),
            replace(self.release, reviewer_current=False),
            replace(self.release, reviewer_id=self.release.author_id),
            replace(self.release, expires_at=100),
            replace(self.release, manifest_sha256="0" * 64),
            replace(self.release, version=2),
            replace(self.release, approved=1),
        ]:
            with self.subTest(grant=grant), self.assertRaises(v.ReleaseError):
                self.verify(release=lambda: grant)

    def test_explicit_redistribution_separate_from_public_or_export(self):
        original = self.rights["synthetic-item-1"]
        for grant in [
            None, replace(original, redistribute_metadata=False),
            replace(original, redistribute_files=()),
            replace(original, source_version=4),
            replace(original, source_sha256="0" * 64),
            replace(original, public_version_current=False),
            replace(original, license_terms_sha256="0" * 64),
            replace(original, expires_at=100),
            replace(original, redistribute_metadata=1),
        ]:
            self.rights["synthetic-item-1"] = grant
            with self.subTest(grant=grant), self.assertRaises(v.ReleaseError):
                self.verify()

    def test_stale_fixed_clock_cannot_issue_a_receipt_after_review_expiry(self):
        ticks = [100]
        self.release = replace(self.release, expires_at=101)

        def current():
            ticks[0] = 101
            return self.release

        # The old one-shot now=100 API remains stale when finite grants expire
        # during a callback without a durable policy-revision change.
        with self.assertRaises(v.ReleaseError):
            v.verify(self.raw, self.files, release_current=current,
                     item_current=self.rights.get, projection_epoch=lambda: 1,
                     now=ticks[0], enabled=True, synthetic=True)
        self.assertEqual(ticks[0], 100)

    def test_fresh_final_clock_rejects_release_expiring_during_callbacks(self):
        ticks = [100]
        self.release = replace(self.release, expires_at=101)

        def current():
            ticks[0] = 101
            return self.release

        with self.assertRaisesRegex(v.ReleaseError, "release_review_required"):
            self.verify(release=current, clock=lambda: ticks[0])

    def test_fresh_final_clock_rejects_item_expiring_during_final_epoch_read(self):
        ticks = [100]
        self.rights["synthetic-item-1"] = replace(
            self.rights["synthetic-item-1"], expires_at=101)
        epoch_reads = iter((100, 101))

        def epoch():
            ticks[0] = next(epoch_reads)
            return 1

        with self.assertRaisesRegex(v.ReleaseError, "redistribution_review_required"):
            self.verify(epoch=epoch, clock=lambda: ticks[0])

    def test_fresh_clock_before_expiry_accepts_and_regression_fails_closed(self):
        ticks = iter((100, 999))
        self.assertFalse(self.verify(clock=lambda: next(ticks)).published)
        ticks = iter((100, 99))
        with self.assertRaisesRegex(v.ReleaseError, "verification_clock_regressed"):
            self.verify(clock=lambda: next(ticks))
        for invalid in (True, -1, 2**53, None):
            ticks = iter((100, invalid))
            with self.subTest(invalid=invalid), self.assertRaisesRegex(
                    v.ReleaseError, "invalid_verification_clock"):
                self.verify(clock=lambda: next(ticks))

    def test_late_release_revocation_rejects_whole_batch(self):
        reads = iter((self.release, None))
        with self.assertRaises(v.ReleaseError):
            self.verify(release=lambda: next(reads))

    def test_late_item_revocation_rejects_whole_batch(self):
        calls = {}
        def current(item):
            calls[item] = calls.get(item, 0) + 1
            return self.rights[item] if calls[item] == 1 else None
        with self.assertRaises(v.ReleaseError):
            self.verify(item=current)

    def test_version_chain_requires_exact_previous_and_no_rollback(self):
        prior = self.verify()
        self.manifest["version"] = 2
        self.manifest["previous_manifest_sha256"] = prior.manifest_sha256
        self.manifest["release_date"] = "2026-12-28"
        self.refresh()
        second = self.verify(previous=prior)
        self.assertEqual(second.version, 2)
        with self.assertRaises(v.ReleaseError):
            self.verify()
        with self.assertRaises(v.ReleaseError):
            self.verify(previous=second)
        self.manifest["release_date"] = "2026-12-26"
        self.refresh()
        with self.assertRaises(v.ReleaseError):
            self.verify(previous=prior)

    def test_new_version_never_inherits_prior_approval_or_rights(self):
        prior = self.verify()
        self.manifest["version"] = 2
        self.manifest["previous_manifest_sha256"] = prior.manifest_sha256
        self.raw = wire(self.manifest)
        with self.assertRaises(v.ReleaseError):
            self.verify(previous=prior)
        self.release = self.grant()
        with self.assertRaises(v.ReleaseError):
            self.verify(previous=prior)

    def test_cross_callback_revocation_changes_authority_epoch(self):
        epoch = [1]
        calls = {}
        def current(item):
            calls[item] = calls.get(item, 0) + 1
            if item == "synthetic-item-2" and calls[item] == 2:
                epoch[0] += 1
            return self.rights[item]
        with self.assertRaises(v.ReleaseError):
            self.verify(item=current, epoch=lambda: epoch[0])

    def test_callback_mutating_file_container_invalidates_projection(self):
        def current(item):
            self.files["items/0001.json"] = b"changed fixture"
            return self.rights[item]
        with self.assertRaises(v.ReleaseError):
            self.verify(item=current)

    def test_equal_looking_non_string_grant_value_is_rejected(self):
        class Equal:
            def __eq__(self, _other):
                return True
        self.rights["synthetic-item-1"] = replace(
            self.rights["synthetic-item-1"], source_sha256=Equal())
        with self.assertRaises(v.ReleaseError):
            self.verify()

    def next_version(self):
        prior = self.verify()
        prior_raw, prior_files = self.raw, self.files.copy()
        self.manifest["version"] = 2
        self.manifest["previous_manifest_sha256"] = prior.manifest_sha256
        self.manifest["release_date"] = "2026-12-28"
        self.refresh()
        return prior, prior_raw, prior_files

    def inspect(self, *, prior=None, prior_raw=None, prior_files=None, head=None,
                release=None, item=None, epoch=lambda: 1, clock=lambda: 100,
                enabled=True, synthetic=True):
        return v.inspect_transition(
            self.raw, self.files, previous_current=head or (lambda: prior),
            previous_raw=prior_raw, previous_files=prior_files,
            release_current=release or (lambda: self.release),
            item_current=item or self.rights.get, projection_epoch=epoch,
            now=clock, enabled=enabled, synthetic=synthetic,
        )

    def test_transition_initial_is_read_only_and_explicitly_default_off(self):
        with self.assertRaisesRegex(v.ReleaseError, "dataset_verifier_disabled"):
            self.inspect(enabled=False, head=lambda: self.fail("head called despite disabled gate"))
        with self.assertRaises(v.ReleaseError):
            self.inspect(synthetic=1)
        result = self.inspect()
        self.assertEqual(result.verification, self.verify())
        self.assertEqual((result.sources_added, result.sources_removed, result.sources_retained), (2, 0, 0))
        self.assertEqual((result.files_added, result.files_removed, result.files_changed,
                          result.files_unchanged), (2, 0, 0, 0))
        self.assertIsNone(result.previous_manifest_sha256)
        self.assertFalse(result.published)
        self.assertFalse(result.previous_release_authenticated)

    def test_transition_correction_delta_does_not_disclose_old_source_ids_or_bytes(self):
        prior, prior_raw, prior_files = self.next_version()
        item = self.manifest["items"][1]
        item["source_version"] += 1
        item["source_sha256"] = "9" * 64
        self.files["items/0002.txt"] = b"synthetic corrected file"
        self.manifest["files"][1].update(
            size=len(self.files["items/0002.txt"]), sha256=sha(self.files["items/0002.txt"]),
        )
        self.manifest["fields"].append("synthetic-field-2")
        self.manifest["license_terms_sha256"] = "4" * 64
        self.refresh()
        result = self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files)
        self.assertEqual(result.verification, self.verify(previous=prior))
        self.assertEqual(result.previous_manifest_sha256, prior.manifest_sha256)
        self.assertEqual((result.sources_added,result.sources_removed,result.sources_retained), (1,1,1))
        self.assertEqual((result.files_added,result.files_removed,result.files_changed,result.files_unchanged), (0,0,1,1))
        self.assertEqual((result.items_added,result.items_removed,result.items_changed,result.items_unchanged), (0,0,1,1))
        self.assertEqual((result.fields_added,result.fields_removed), (1,0))
        self.assertIs(result.license_changed, True)
        self.assertFalse(result.published)
        self.assertFalse(result.previous_release_authenticated)
        for source in MANIFEST["items"]:
            self.assertNotIn(source["source_id"], repr(result))
            self.assertNotIn(source["source_sha256"], repr(result))
        self.assertNotIn("synthetic corrected file", repr(result))

    def test_transition_same_immutable_source_version_conflicting_digest_rejected(self):
        prior, prior_raw, prior_files = self.next_version()
        self.manifest["items"][0]["source_sha256"] = "9" * 64
        self.refresh()
        # The existing verifier was never supplied historical manifest content.
        self.assertEqual(self.verify(previous=prior).version, 2)
        with self.assertRaisesRegex(v.ReleaseError, "source_version_digest_conflict"):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files)

    def test_transition_exact_predecessor_manifest_receipt_and_bytes_required(self):
        prior, prior_raw, prior_files = self.next_version()
        for changed in (
            {"prior_raw": prior_raw + b"\n"}, {"prior_files": None},
            {"prior_files": {**prior_files, "items/0001.json": b"changed"}},
            {"prior": replace(prior, total_bytes=prior.total_bytes + 1)},
            {"prior": replace(prior, item_count=True)},
        ):
            with self.subTest(changed=changed), self.assertRaises(v.ReleaseError):
                self.inspect(**{**dict(prior=prior, prior_raw=prior_raw, prior_files=prior_files), **changed})
        with self.assertRaises(v.ReleaseError):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files, head=lambda: None)

    def test_transition_late_current_head_and_rights_revocation_denies_all_deltas(self):
        prior, prior_raw, prior_files = self.next_version()
        reads = iter((prior, None))
        with self.assertRaises(v.ReleaseError):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files, head=lambda: next(reads))
        calls = {}
        def revoke(identifier):
            calls[identifier] = calls.get(identifier, 0) + 1
            return self.rights[identifier] if calls[identifier] == 1 else None
        with self.assertRaises(v.ReleaseError):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files, item=revoke)

    def test_transition_final_snapshot_checks_old_mapping_after_all_callbacks(self):
        prior, prior_raw, prior_files = self.next_version()
        reads = []
        def head():
            reads.append(True)
            if len(reads) == 2:
                prior_files["items/0001.json"] = b"changed while final head checked"
            return prior
        with self.assertRaisesRegex(v.ReleaseError, "predecessor_file_snapshot_changed"):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files, head=head)

    def test_transition_cross_final_head_callback_revokes_earlier_source_pin(self):
        prior, prior_raw, prior_files = self.next_version()
        epoch, reads = [1], []
        def head():
            reads.append(True)
            if len(reads) == 2:
                first = self.rights["synthetic-item-1"]
                self.rights["synthetic-item-1"] = replace(first, public_version_current=False)
                epoch[0] += 1
            return prior
        with self.assertRaisesRegex(v.ReleaseError, "authority_changed"):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files,
                         head=head, epoch=lambda: epoch[0])
        self.assertEqual(len(reads), 2)

    def test_transition_final_head_callback_cannot_extend_finite_expiry(self):
        prior, prior_raw, prior_files = self.next_version()
        ticks, reads = [100], []
        first = self.rights["synthetic-item-1"]
        self.rights["synthetic-item-1"] = replace(first, expires_at=101)
        def head():
            reads.append(True)
            if len(reads) == 2:
                ticks[0] = 101
            return prior
        with self.assertRaisesRegex(v.ReleaseError, "redistribution_review_required"):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files,
                         head=head, clock=lambda: ticks[0])

    def test_transition_withdrawn_source_is_not_included_without_a_new_grant(self):
        prior, prior_raw, prior_files = self.next_version()
        second = self.rights["synthetic-item-2"]
        self.rights["synthetic-item-2"] = replace(second, public_version_current=False)
        with self.assertRaisesRegex(v.ReleaseError, "redistribution_review_required"):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files)
        # Removing the item and its exact file creates a different version-two
        # candidate. The fixture supplies a NEW exact review and grants; no old
        # approval, rights or source bytes are copied from the predecessor.
        self.manifest["items"].pop()
        self.manifest["files"].pop()
        self.files.pop("items/0002.txt")
        self.refresh()
        result = self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files)
        self.assertEqual((result.sources_removed,result.items_removed,result.files_removed), (1,1,1))
        self.assertEqual(result.verification.total_bytes, len(self.files["items/0001.json"]))
        self.assertNotIn(second.source_id, repr(result))
        self.assertNotIn(second.source_sha256, repr(result))
        self.assertFalse(result.published)

    def test_transition_final_epoch_callback_cannot_change_predecessor_payload(self):
        prior, prior_raw, prior_files = self.next_version()
        reads = []
        def epoch():
            reads.append(True)
            if len(reads) == 3:
                prior_files["items/0001.json"] = b"changed after final head"
            return 1
        with self.assertRaisesRegex(v.ReleaseError, "predecessor_file_snapshot_changed"):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files, epoch=epoch)
        self.assertEqual(len(reads), 3)

    def test_transition_mutated_prior_receipt_does_not_retarget_retained_snapshot(self):
        prior, prior_raw, prior_files = self.next_version()
        reads = []
        def head():
            reads.append(True)
            if len(reads) == 2:
                object.__setattr__(prior, "total_bytes", prior.total_bytes + 1)
            return prior
        with self.assertRaisesRegex(v.ReleaseError, "predecessor_changed"):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files, head=head)
        self.assertEqual(len(reads), 2)

    def test_transition_malformed_clock_cannot_mutate_final_byte_mapping(self):
        prior, prior_raw, prior_files = self.next_version()
        samples = []
        def clock():
            samples.append(True)
            if len(samples) == 2:
                prior_files["items/0001.json"] = b"mutated by clock"
            return 100
        with self.assertRaisesRegex(v.ReleaseError, "predecessor_file_snapshot_changed"):
            self.inspect(prior=prior, prior_raw=prior_raw, prior_files=prior_files, clock=clock)
        self.assertEqual(len(samples), 2)

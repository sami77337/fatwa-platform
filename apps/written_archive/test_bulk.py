"""Owned PostgreSQL bulk archive transaction and current-grant regressions."""
from copy import deepcopy
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from apps.casework import services as cases
from tools.written_fatwa_preview.partitioner import partition_bundle
from tools.written_fatwa_preview.test_bundle import package
from . import bulk, services
from .models import ArchiveBatch, ArchiveRecord
from .test_support import A, configured, example
from .tests import DOMAIN_MODELS


class BulkArchiveTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.common, self.authority, self.scanner = self.enterContext(configured())
        self.enterContext(override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True))
        self.authority.actions.add("STORE_PARTITION")
        m, f, _ = example()
        f["sources/W.txt"] = b"x"*160000
        m["fatwas"][0]["answer"][0]["text"] += "a"*17000
        m["fatwas"][1]["answer"][0]["text"] += "b"*17000
        self.bundle = partition_bundle(package(m, f))
        self.assertEqual(len(self.bundle.parts), 2)

    def stage(self, **changes):
        return bulk.stage_partition(**{
            **self.common, "namespace": A, "parts": self.bundle.parts,
            "lineage": self.bundle.lineage, **changes,
        })

    def test_all_parts_exact_and_replay_no_other_writes(self):
        counts = [model.objects.count() for model in DOMAIN_MODELS]
        result = self.stage()
        self.assertFalse(result["parent_bytes_verified"])
        self.assertFalse(result["scientific_approval"])
        self.assertFalse(result["publication_authorized"])
        self.assertFalse(result["source_rights_verified"])
        self.assertEqual(result["ordered_record_ids"], ["000001", "000002"])
        self.assertEqual(ArchiveBatch.objects.count(), 2)
        self.assertEqual(ArchiveRecord.objects.count(), 2)
        for part, receipt in zip(self.bundle.parts, result["parts"], strict=True):
            self.assertEqual(bytes(ArchiveBatch.objects.get(pk=receipt["id"]).raw), part)
        replay = self.stage()
        self.assertEqual(result, replay)
        self.assertEqual([model.objects.count() for model in DOMAIN_MODELS], counts)

    def test_missing_reordered_or_unapproved_set_no_scan_or_writes(self):
        for changes in ({"parts": self.bundle.parts[:1]}, {"parts": tuple(reversed(self.bundle.parts))}):
            with self.assertRaises(cases.CaseConflict):
                self.stage(**changes)
        self.authority.actions.remove("STORE_PARTITION")
        with self.assertRaises(cases.CaseConflict): self.stage()
        self.assertEqual(self.scanner.calls, [])
        self.assertFalse(ArchiveBatch.objects.exists())

    def test_late_part_insert_failure_rolls_back_all_parts(self):
        original = ArchiveBatch.save
        calls = 0
        def fail_second(batch, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.authority.denied.add("STORE_PARTITION")
            return original(batch, *args, **kwargs)
        with patch.object(ArchiveBatch, "save", fail_second):
            with self.assertRaises(cases.CaseConflict): self.stage()
        self.assertEqual(calls, 2)
        self.assertFalse(ArchiveBatch.objects.exists())
        self.assertFalse(ArchiveRecord.objects.exists())

    def test_mixed_preexisting_rejected_and_no_additional_write(self):
        services.stage(**self.common, namespace=A, raw=self.bundle.parts[0])
        with self.assertRaises(cases.CaseConflict): self.stage()
        self.assertEqual(ArchiveBatch.objects.count(), 1)
        self.assertEqual(ArchiveRecord.objects.count(), 1)

    def test_forged_record_lineage_denied(self):
        bad = deepcopy(self.bundle.lineage)
        bad["parts"][0]["record_ids"][0] = "forged"
        bad["ordered_record_ids"][0] = "forged"
        with self.assertRaises(cases.CaseConflict): self.stage(lineage=bad)
        self.assertFalse(ArchiveBatch.objects.exists())

    def test_late_scan_denial_no_store_and_no_further_scan(self):
        from hashlib import sha256
        second = sha256(self.bundle.parts[1]).hexdigest()
        def block():
            if self.scanner.calls[-1].sha256 == second:
                self.scanner.changes = {"complete": False}
        self.scanner.hook = block
        with self.assertRaises(cases.CaseConflict):
            self.stage()
        self.assertEqual(self.scanner.calls[-1].sha256, second)
        self.assertFalse(ArchiveBatch.objects.exists())
        self.assertFalse(ArchiveRecord.objects.exists())

    def test_first_scan_expiring_during_final_second_grant_rolls_back_all(self):
        """A later part's grant callbacks cannot invalidate an earlier scan."""
        from hashlib import sha256
        from tools.written_fatwa_preview import native_preflight

        first, second = (sha256(raw).hexdigest() for raw in self.bundle.parts)
        clock = 0.0
        active = None
        advanced = False
        original_scan = services._scan
        original_check = services._check_receipt
        original_authorize = self.authority.authorize

        def scan(raw, scope):
            nonlocal clock
            result = original_scan(raw, scope)
            if sha256(raw).hexdigest() == first:
                # First receipt expires at t=20, second at t=21.
                clock = 1.0
            return result

        def check(receipt):
            nonlocal active
            active = receipt.files[0][0]
            try:
                return original_check(receipt)
            finally:
                active = None

        def authorize(**kwargs):
            nonlocal clock, advanced
            if active == second and ArchiveBatch.objects.count() == 2:
                # Simulate time passing in the last part's authority callback,
                # after the earlier receipt passed its own final check.
                clock = 20.5
                advanced = True
            return original_authorize(**kwargs)

        with (patch.object(native_preflight, "monotonic", side_effect=lambda: clock),
              patch.object(services, "_scan", side_effect=scan),
              patch.object(services, "_check_receipt", side_effect=check),
              patch.object(self.authority, "authorize", side_effect=authorize)):
            with self.assertRaises(cases.CaseConflict):
                self.stage()
        self.assertTrue(advanced)
        self.assertFalse(ArchiveBatch.objects.exists())
        self.assertFalse(ArchiveRecord.objects.exists())

    def test_first_scan_expiring_during_last_second_scanner_pin_rolls_back_all(self):
        """A later receipt's scanner spec callback cannot outlive the first receipt."""
        from hashlib import sha256
        from unittest.mock import PropertyMock
        from tools.written_fatwa_preview import native_preflight

        first, second = (sha256(raw).hexdigest() for raw in self.bundle.parts)
        clock = 0.0
        in_check = False
        delay_due = False
        final_second_passes = 0
        advanced = False
        original_scan = services._scan
        original_check = services._check_receipt
        original_pins = native_preflight.Receipt.pins

        def scan(raw, scope):
            nonlocal clock
            result = original_scan(raw, scope)
            if sha256(raw).hexdigest() == first:
                clock = 1.0  # first deadline=20, second deadline=21
            return result

        def check(receipt):
            nonlocal in_check
            in_check = True
            try:
                return original_check(receipt)
            finally:
                in_check = False

        def pins(receipt):
            nonlocal delay_due, final_second_passes
            if (not in_check and receipt.files[0][0] == second
                    and ArchiveBatch.objects.count() == 2):
                final_second_passes += 1
                if final_second_passes == 2:
                    # Last whole-set pin pass, after the first receipt just
                    # passed; the subsequent scanner callback advances time.
                    delay_due = True
            try:
                return original_pins(receipt)
            finally:
                delay_due = False

        def spec():
            nonlocal clock, advanced
            if delay_due:
                clock = 20.5
                advanced = True
            return self.scanner.current

        with (patch.object(native_preflight, "monotonic", side_effect=lambda: clock),
              patch.object(services, "_scan", side_effect=scan),
              patch.object(services, "_check_receipt", side_effect=check),
              patch.object(native_preflight.Receipt, "pins", pins),
              patch.object(type(self.scanner), "spec", new_callable=PropertyMock,
                           side_effect=spec)):
            with self.assertRaises(cases.CaseConflict):
                self.stage()
        self.assertTrue(advanced)
        self.assertFalse(ArchiveBatch.objects.exists())
        self.assertFalse(ArchiveRecord.objects.exists())

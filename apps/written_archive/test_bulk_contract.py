"""Pure validation of exact producer-asserted lineage, not parent authentication."""
from copy import deepcopy
import unittest
from tools.written_fatwa_preview.bundle import read_bundle
from tools.written_fatwa_preview.partitioner import partition_bundle
from tools.written_fatwa_preview.test_bundle import fixture, package
from tools.written_fatwa_preview.archive_word import ArchiveError
from .bulk_contract import validate_envelope, validate_previews


class BulkContractTests(unittest.TestCase):
    def setUp(self):
        m, f = fixture()
        f["sources/W.txt"] = b"x"*160000
        m["fatwas"][0]["answer"][0]["text"] += "a"*17000
        m["fatwas"][1]["answer"][0]["text"] += "b"*17000
        self.result = partition_bundle(package(m, f))
        self.previews = [read_bundle(part) for part in self.result.parts]

    def test_exact_envelope_and_preview(self):
        snapshot = validate_envelope(self.result.parts, self.result.lineage)
        validate_previews(snapshot, self.previews)

    def test_missing_reordered_duplicate_or_malformed(self):
        for parts in (self.result.parts[:1], tuple(reversed(self.result.parts)),
                      (self.result.parts[0], self.result.parts[0])):
            with self.assertRaises(ArchiveError):
                validate_envelope(parts, self.result.lineage)
        for change in ({"part_count": True}, {"scanner_clearance": True}, {"parent_sha256": "bad"}):
            with self.assertRaises(ArchiveError):
                validate_envelope(self.result.parts, {**self.result.lineage, **change})

    def test_mismatched_record_or_source_manifest(self):
        for change in ("record", "source"):
            bad = deepcopy(self.result.lineage)
            if change == "record":
                bad["parts"][0]["record_ids"][0] = "forged"
                bad["ordered_record_ids"][0] = "forged"
            else:
                bad["parts"][0]["sources"][0]["sha256"] = "a"*64
            with self.assertRaises(ArchiveError):
                validate_previews(validate_envelope(self.result.parts, bad), self.previews)

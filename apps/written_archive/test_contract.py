"""Pure archive indexing and canonical seals; no persistence or rights inferred."""
import unittest
from hashlib import sha256
from tools.written_fatwa_preview.archive_word import ArchiveError
from tools.written_fatwa_preview.bundle import read_bundle
from tools.written_fatwa_preview.test_bundle import fixture,package
from .contract import namespace, derive_index, canonical, digest


class ContractTests(unittest.TestCase):
    def setUp(self):
        m,f=fixture()
        self.raw=package(m,f)
        self.preview=read_bundle(self.raw)
    def test_exact_ordered_row_identity_and_payload(self):
        entries=derive_index(self.raw,self.preview)
        self.assertEqual([x["source_row_id"] for x in entries],["000001","000002"])
        self.assertEqual([x["ordinal"] for x in entries],[1,2])
        for row, record in zip(entries,self.preview["records"]):
            self.assertEqual(row["record_payload"],canonical(record))
            self.assertEqual(row["record_sha256"],digest(canonical(record)))
    def test_foreign_or_public_preview_rejected(self):
        for key,value in (("package_sha256","a"*64),("scientific_approval",True),
                          ("publication_authorized",True),("source_rights_verified",True),
                          ("status","APPROVED")):
            with self.subTest(key=key), self.assertRaises(ArchiveError):
                derive_index(self.raw,{**self.preview,key:value})
    def test_duplicate_ids_and_noncanonical_namespace_rejected(self):
        duplicate={**self.preview,"records":[self.preview["records"][0]]*2}
        with self.assertRaises(ArchiveError):derive_index(self.raw,duplicate)
        for bad in ("", "A", "../a","a/b","a ", "é"):
            with self.subTest(bad=bad), self.assertRaises(ArchiveError):namespace(bad)
        self.assertEqual(namespace("zad-001"),"zad-001")
    def test_canonical_digest_lossless_unicode(self):
        value={"text":"ألف\r\n\t  \u2028"}
        serialized=canonical(value)
        self.assertEqual(digest(serialized),sha256(serialized.encode("utf-8")).hexdigest())
        import json
        self.assertEqual(json.loads(serialized),value)

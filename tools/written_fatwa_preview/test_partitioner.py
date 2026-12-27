"""Pure offline deterministic partition and native preflight synthetic evidence."""
import copy
import hashlib
import io
import random
import unittest
import zipfile

from PIL import Image

from apps.upload_security.contract import MAX_BYTES, MAX_FILES, ScanPolicy
from .archive_word import ArchiveError
from .bundle import MAX_ZIP, read_bundle
from .native_preflight import NATIVE_MAX_PIXELS, prepare
from .partitioner import PartitionError, partition_bundle
from .test_bundle import fixture, package
from .test_native_preflight import Scanner


def png(size, color="red"):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


class PartitionTests(unittest.TestCase):
    def validate(self, raw, result):
        parent = read_bundle(raw)
        receipt = result.lineage
        self.assertEqual(receipt["parent_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(receipt["parent_manifest_sha256"], parent["manifest_sha256"])
        self.assertEqual(receipt["ordered_record_ids"], [r["id"] for r in parent["records"]])
        all_records = []
        all_sources, all_assets = {}, {}
        for part, line in zip(result.parts, receipt["parts"], strict=True):
            scanner = Scanner()
            preview, scan = prepare(part, scanner=scanner, policy=ScanPolicy("test", 10, 60, 30),
                                    allow_synthetic=True, check=lambda: None, blocked=lambda _: False)
            scan.check()
            self.assertLessEqual(len(part), MAX_BYTES)
            with zipfile.ZipFile(io.BytesIO(part)) as z:
                members = z.infolist()
                self.assertLessEqual(len(members), MAX_FILES-1)
                self.assertLessEqual(sum(m.file_size for m in members), MAX_BYTES)
                self.assertEqual(scanner.calls[1:], [hashlib.sha256(z.read(m)).hexdigest() for m in members])
                with zipfile.ZipFile(io.BytesIO(raw)) as original:
                    for m in members:
                        if m.filename != "manifest.json":
                            self.assertEqual(z.read(m), original.read(m.filename))
            self.assertEqual(line["sha256"], hashlib.sha256(part).hexdigest())
            self.assertEqual(line["batch_id"], preview["batch_id"])
            self.assertEqual(line["manifest_sha256"], preview["manifest_sha256"])
            self.assertEqual(line["record_ids"], [r["id"] for r in preview["records"]])
            self.assertEqual(line["sources"], [{"id": s["id"], "sha256": s["sha256"]} for s in preview["sources"]])
            self.assertEqual(line["assets"], [{"id": a["id"], "sha256": a["sha256"]} for a in preview["assets"]])
            self.assertLessEqual(sum(a["width"]*a["height"] for a in preview["assets"]), NATIVE_MAX_PIXELS)
            all_records.extend(preview["records"])
            all_sources.update({s["id"]:s for s in preview["sources"]})
            all_assets.update({a["id"]:a for a in preview["assets"]})
        self.assertEqual(all_records, parent["records"])
        self.assertEqual(all_sources, {s["id"]:s for s in parent["sources"]})
        self.assertEqual(all_assets, {a["id"]:a for a in parent["assets"]})
        self.assertEqual(len({p["batch_id"] for p in receipt["parts"]}), len(result.parts))
        for claim in ("scientific_approval","publication_authorized","source_rights_verified","scanner_clearance"):
            self.assertFalse(receipt.get(claim, False))

    def test_small_parent_deterministic_repack_with_exact_records_and_bytes(self):
        manifest, files = fixture()
        raw = package(manifest, files)
        result = partition_bundle(raw)
        self.assertEqual(result, partition_bundle(raw))
        self.assertEqual(len(result.parts), 1)
        self.validate(raw, result)
        self.assertNotEqual(result.lineage["parts"][0]["batch_id"], manifest["batch_id"])

    def test_expanded_size_split_preserves_shared_assets_and_all_sources(self):
        manifest, files = fixture()
        files["sources/W.txt"] = b"w"*160000
        manifest["fatwas"][0]["answer"][0]["text"] += "x"*17000
        manifest["fatwas"][1]["answer"][0]["text"] += "y"*17000
        raw = package(manifest, files)
        result = partition_bundle(raw)
        self.assertEqual(len(result.parts), 2)
        self.validate(raw, result)
        self.assertEqual([p["record_ids"] for p in result.lineage["parts"]], [["000001"], ["000002"]])

    def test_member_count_split_and_unused_source_preserved(self):
        manifest, files = fixture()
        for index in range(1, 23):
            source_id = f"S{index}"
            manifest["sources"].append({"id":source_id,"kind":"EDITED_FATWAS",
                                        "path":f"sources/{source_id}.txt","original_name":"fixture.txt"})
            files[f"sources/{source_id}.txt"] = source_id.encode()
            if index == 22:  # A declared, unreferenced source must not be dropped.
                continue
            r = copy.deepcopy(manifest["fatwas"][1])
            r["id"] = f"extra{index}"
            r["source"] = {"source_id":source_id,"locator":"fixture"}
            manifest["fatwas"].append(r)
        raw = package(manifest, files)
        result = partition_bundle(raw)
        self.assertGreater(len(result.parts), 1)
        self.validate(raw, result)
        self.assertIn("S22", {s["id"] for p in result.lineage["parts"] for s in p["sources"]})

    def test_aggregate_pixels_split_with_no_reencoding(self):
        manifest, files = fixture()
        manifest["fatwas"][0]["answer"] = [manifest["fatwas"][0]["answer"][0]]
        # First record uses A, second B. Each is individually <4M pixels.
        files["assets/A.png"] = png((1600,1600), "red")
        files["assets/B.png"] = png((1600,1600), "blue")
        raw = package(manifest, files)
        result = partition_bundle(raw)
        self.assertEqual(len(result.parts), 2)
        self.validate(raw, result)

    def test_single_record_oversized_asset_and_source_block_all(self):
        manifest, files = fixture()
        # First record can fit; only second uses C, so a late failure must
        # still return no partial result.
        manifest["assets"].append({"id":"C","path":"assets/C.png","original_name":"C.png","source":None})
        manifest["fatwas"][1]["question"][0]["asset_id"] = "C"
        files["assets/C.png"] = png((2001,2000))  # >4M, valid parent raster
        raw = package(manifest, files)
        with self.assertRaises(PartitionError) as caught:
            partition_bundle(raw)
        self.assertEqual(caught.exception.record_id, "000002")
        self.assertIn("C", caught.exception.member_ids)
        manifest, files = fixture()
        files["sources/W.txt"] = b"x"*(MAX_BYTES+1)
        with self.assertRaises(PartitionError) as caught:
            partition_bundle(package(manifest, files))
        self.assertIn("W", caught.exception.member_ids)
        self.assertEqual(caught.exception.record_id, "000001")

    def test_oversized_zip_envelope_and_invalid_parent_fail_closed(self):
        manifest, files = fixture()
        bad = copy.deepcopy(manifest)
        bad["fatwas"][0]["answer"][0]["text"] = "changed"
        with self.assertRaises(ArchiveError):
            partition_bundle(package(bad, files))
        with self.assertRaises(ArchiveError):
            partition_bundle(b"bad")
        with self.assertRaises(ArchiveError):
            partition_bundle(b"x"*(MAX_ZIP+1))

    def test_parent_digest_changes_part_ids_even_with_same_manifest_id(self):
        manifest, files = fixture()
        a = partition_bundle(package(manifest, files))
        files["sources/R.txt"] += b" different original"
        b = partition_bundle(package(manifest, files))
        self.assertNotEqual(a.lineage["parent_sha256"], b.lineage["parent_sha256"])
        self.assertNotEqual(a.lineage["parts"][0]["batch_id"], b.lineage["parts"][0]["batch_id"])


    def test_large_compressed_parent_split_and_native_envelope_verified(self):
        manifest, files = fixture()
        manifest["sources"].append({"id":"S","kind":"EDITED_FATWAS",
                                    "path":"sources/S.bin","original_name":"fixture.bin"})
        manifest["fatwas"][1]["source"] = {"source_id":"S","locator":"fixture"}
        manifest["assets"][1]["source"] = None
        random_bytes = random.Random(19)
        files["sources/W.txt"] = random_bytes.randbytes(100000)
        files["sources/S.bin"] = random_bytes.randbytes(100000)
        raw = package(manifest, files)
        self.assertGreater(len(raw), MAX_BYTES)
        result = partition_bundle(raw)
        self.assertEqual(len(result.parts), 2)
        self.validate(raw, result)

    def test_existing_store_capacity_and_unreferenced_source_block_atomically(self):
        manifest, files = fixture()
        template = copy.deepcopy(manifest["fatwas"][1])
        manifest["assets"][1]["source"] = None
        files["sources/W.txt"] = b"x"*100000
        for index in range(1, 33):
            sid = f"S{index}"
            manifest["sources"].append({"id":sid,"kind":"EDITED_FATWAS",
                                        "path":f"sources/{sid}.txt","original_name":"fixture.txt"})
            files[f"sources/{sid}.txt"] = b"y"*100000
            record = copy.deepcopy(template)
            record["id"] = sid
            record["source"] = {"source_id":sid,"locator":"fixture"}
            manifest["fatwas"].append(record)
        with self.assertRaises(PartitionError) as caught:
            partition_bundle(package(manifest, files))
        self.assertEqual(caught.exception.reason, "native_part_count")
        self.assertEqual(caught.exception.record_id, "S32")
        manifest, files = fixture()
        manifest["sources"].append({"id":"U","kind":"EDITED_FATWAS",
                                    "path":"sources/U.txt","original_name":"unused.txt"})
        files["sources/U.txt"] = b"z"*(MAX_BYTES+1)
        with self.assertRaises(PartitionError) as caught:
            partition_bundle(package(manifest, files))
        self.assertEqual(caught.exception.reason, "unreferenced_source_does_not_fit")
        self.assertEqual(caught.exception.member_ids, ("U",))

    def test_unreferenced_source_repartitions_valid_whole_record_input(self):
        manifest, files = fixture()
        manifest["fatwas"][0]["answer"][0]["text"] += "x"*50000
        manifest["fatwas"][1]["answer"][0]["text"] += "y"*50000
        manifest["sources"].append({"id":"U","kind":"EDITED_FATWAS",
                                    "path":"sources/U.txt","original_name":"unused.txt"})
        files["sources/U.txt"] = b"z"*100000
        raw = package(manifest, files)
        result = partition_bundle(raw)
        self.assertEqual(len(result.parts), 2)
        self.validate(raw, result)
        self.assertEqual(result, partition_bundle(raw))

    def test_repartition_preserves_previous_extra_source_and_renumbers_tail(self):
        manifest, files = fixture()
        manifest["fatwas"][0]["answer"][0]["text"] += "x"*50000
        manifest["fatwas"][1]["answer"][0]["text"] += "y"*50000
        record = copy.deepcopy(manifest["fatwas"][1])
        record["id"] = "000003"
        record["answer"][0]["text"] = "final"
        record["source"] = {"source_id":"L","locator":"fixture"}
        manifest["fatwas"].append(record)
        for source, content in (("L", b"l"*100000), ("E", b"e"*5000), ("U", b"u"*100000)):
            manifest["sources"].append({"id":source,"kind":"EDITED_FATWAS",
                                        "path":f"sources/{source}.txt","original_name":"fixture.txt"})
            files[f"sources/{source}.txt"] = content
        raw = package(manifest, files)
        result = partition_bundle(raw)
        self.assertEqual(len(result.parts), 3)
        self.validate(raw, result)
        self.assertEqual([p["record_ids"] for p in result.lineage["parts"]],
                         [["000001"], ["000002"], ["000003"]])
        for source in ("E", "U"):
            self.assertEqual(sum(item["id"] == source for p in result.lineage["parts"]
                                 for item in p["sources"]), 1)
        self.assertEqual([p["part_number"] for p in result.lineage["parts"]], [1,2,3])
        self.assertTrue(all(p["batch_id"].endswith(f"-{p['part_number']:04d}")
                            for p in result.lineage["parts"]))
        self.assertEqual(result, partition_bundle(raw))

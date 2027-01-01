"""Independently verify a transferred exact parent, ordered parts and lineage."""
import copy
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from apps.written_archive.bulk_contract import validate_envelope, validate_previews
from . import partitioner
from .archive_word import ArchiveError
from .bundle import read_bundle
from .test_bundle import fixture, package, raster


class TransferTests(unittest.TestCase):
    def setUp(self):
        m, f = fixture()
        self.raw = package(m, f)
        self.generated = partitioner.partition_bundle(self.raw)
        self.pin = hashlib.sha256(self.raw).hexdigest()

    def verify(self, parts=None, lineage=None, pin=None, parent=None):
        return partitioner.verify_partition_transfer(
            parent=self.raw if parent is None else parent,
            expected_parent_sha256=self.pin if pin is None else pin,
            parts=self.generated.parts if parts is None else parts,
            lineage=self.generated.lineage if lineage is None else lineage,
        )

    def forged(self, mutate):
        with zipfile.ZipFile(io.BytesIO(self.generated.parts[0])) as z:
            m = json.loads(z.read("manifest.json"))
            f = {n: z.read(n) for n in z.namelist() if n != "manifest.json"}
        mutate(m, f)
        raw = package(m, f)
        p = read_bundle(raw)
        lineage = copy.deepcopy(self.generated.lineage)
        line = lineage["parts"][0]
        line.update(
            sha256=p["package_sha256"],
            manifest_sha256=p["manifest_sha256"],
            size=len(raw),
            record_ids=[r["id"] for r in p["records"]],
            sources=[{"id": s["id"], "sha256": s["sha256"]} for s in p["sources"]],
            assets=[{"id": a["id"], "sha256": a["sha256"]} for a in p["assets"]],
        )
        lineage["ordered_record_ids"] = line["record_ids"]
        # A self-consistent transferred lineage alone does not bind the parent.
        validate_previews(validate_envelope((raw,), lineage), [p])
        return (raw,), lineage

    def test_verified_original_parts_report_counts_and_no_approval(self):
        result = self.verify()
        self.assertEqual(result["status"], "TRANSFER_MATCH_REVIEW_REQUIRED")
        self.assertIs(result["parent_bytes_verified"], True)
        self.assertEqual(result["parent_sha256"], self.pin)
        self.assertEqual(result["part_count"], 1)
        self.assertEqual(result["record_count"], 2)
        self.assertEqual(result["source_count"], 3)
        self.assertEqual(result["asset_count"], 2)
        for key in ("scanner_clearance", "scientific_approval", "source_rights_verified",
                    "publication_authorized"):
            self.assertIs(result[key], False)
        self.assertNotIn("نصٌ مُثبَت", repr(result))
        self.assertNotIn("https://", repr(result))

    def test_consistent_forged_title_rejected_against_exact_parent(self):
        parts, lineage = self.forged(lambda m, f: m["fatwas"][0].update(title="changed"))
        with self.assertRaises(ArchiveError):
            self.verify(parts, lineage)

    def test_consistent_forged_source_and_image_rejected(self):
        for path, raw in (("sources/W.txt", b"changed original"), ("assets/A.png", raster("green"))):
            with self.subTest(path=path):
                parts, lineage = self.forged(lambda m, f: f.update({path: raw}))
                with self.assertRaises(ArchiveError):
                    self.verify(parts, lineage)

    def test_omitted_unused_source_and_reordered_records_rejected(self):
        m, f = fixture()
        f["sources/E.txt"] = b"retained unused source"
        m["sources"].append(
            {"id": "E", "kind": "SCIENTIFIC_REFERENCES", "path": "sources/E.txt",
             "original_name": "extra.txt"}
        )
        self.raw = package(m, f)
        self.pin = hashlib.sha256(self.raw).hexdigest()
        self.generated = partitioner.partition_bundle(self.raw)

        def omit(m, f):
            m["sources"] = [s for s in m["sources"] if s["id"] != "E"]
            del f["sources/E.txt"]
        for mutate in (omit, lambda m, f: m["fatwas"].reverse()):
            parts, lineage = self.forged(mutate)
            with self.assertRaises(ArchiveError):
                self.verify(parts, lineage)

    def test_external_pin_and_lineage_cannot_be_replaced(self):
        with self.assertRaises(ArchiveError):
            self.verify(pin="0" * 64)
        forged = copy.deepcopy(self.generated.lineage)
        forged["parent_manifest_sha256"] = "0" * 64
        with self.assertRaises(ArchiveError):
            self.verify(lineage=forged)
        forged = copy.deepcopy(self.generated.lineage)
        forged["scientific_approval"] = True
        with self.assertRaises(ArchiveError):
            self.verify(lineage=forged)

    def test_malformed_parts_rejected_without_partial_receipt(self):
        for parts in ((), [self.generated.parts[0]], (b"junk",)):
            with self.subTest(parts_type=type(parts)):
                with self.assertRaises(ArchiveError):
                    self.verify(parts=parts)

    def test_multiple_parts_preserve_exact_order_and_reject_reordered_transfer(self):
        m, f = fixture()
        f["sources/W.txt"] = b"w" * 160000
        m["fatwas"][0]["answer"][0]["text"] += "x" * 17000
        m["fatwas"][1]["answer"][0]["text"] += "y" * 17000
        self.raw = package(m, f)
        self.pin = hashlib.sha256(self.raw).hexdigest()
        self.generated = partitioner.partition_bundle(self.raw)
        self.assertEqual(self.verify()["part_count"], 2)
        with self.assertRaises(ArchiveError):
            self.verify(parts=self.generated.parts[::-1])
        with self.assertRaises(ArchiveError):
            self.verify(parts=self.generated.parts[:1])

    def test_cli_receipt_only_and_rejects_wrong_pin_without_partial_output(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            parent = root / "private-parent.zip"
            part = root / "private-part.zip"
            lineage = root / "private-lineage.json"
            parent.write_bytes(self.raw)
            part.write_bytes(self.generated.parts[0])
            lineage.write_text(json.dumps(self.generated.lineage), encoding="utf-8")
            command = [
                sys.executable, "-m", "tools.written_fatwa_preview.transfer",
                "--parent", str(parent), "--lineage", str(lineage),
                "--parent-sha256",
            ]
            result = subprocess.run(
                command + [self.pin, str(part)], capture_output=True, text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), self.verify())
            self.assertNotIn(str(root), result.stdout)
            rejected = subprocess.run(
                command + ["0" * 64, str(part)], capture_output=True, text=True,
                check=False,
            )
            self.assertEqual(rejected.returncode, 2)
            self.assertEqual(json.loads(rejected.stdout),
                             {"status": "REJECTED", "reason": "transfer_verification_failed"})
            self.assertNotIn(str(root), rejected.stdout + rejected.stderr)

    def test_cli_native_transport_after_exact_parent_verification_exclusive_output(self):
        from .native_transport import decode_transport

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            parent = root / "parent.zip"
            part = root / "part.zip"
            lineage = root / "lineage.json"
            carrier = root / "set.fatwa-parts"
            parent.write_bytes(self.raw)
            part.write_bytes(self.generated.parts[0])
            lineage.write_text(json.dumps(self.generated.lineage), encoding="utf-8")
            command = [
                sys.executable, "-m", "tools.written_fatwa_preview.transfer",
                "--parent", str(parent), "--lineage", str(lineage),
                "--native-transport", str(carrier), "--parent-sha256",
            ]
            bad = subprocess.run(command + ["0" * 64, str(part)], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse(carrier.exists())
            successful = subprocess.run(command + [self.pin, str(part)], capture_output=True, text=True)
            self.assertEqual(successful.returncode, 0, successful.stderr)
            raw = carrier.read_bytes()
            self.assertEqual(decode_transport(raw), self.generated)
            report = json.loads(successful.stdout)
            self.assertEqual(report["native_transport_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(report["native_transport_bytes"], len(raw))
            self.assertNotIn(str(root), successful.stdout)
            repeat = subprocess.run(command + [self.pin, str(part)], capture_output=True, text=True)
            self.assertEqual(repeat.returncode, 2)
            self.assertEqual(carrier.read_bytes(), raw)


class PreparePartitionTests(unittest.TestCase):
    def command(self, root, raw, *, pin=None, name="prepared"):
        parent = root / "parent.zip"
        parent.write_bytes(raw)
        destination = root / name
        result = subprocess.run([
            sys.executable, "-m", "tools.written_fatwa_preview.prepare_partition",
            "--parent", str(parent), "--parent-sha256", pin or hashlib.sha256(raw).hexdigest(),
            "--output-dir", str(destination),
        ], capture_output=True, text=True)
        return result, destination

    def test_prepare_exact_parent_produces_verified_native_carrier_without_overwrite(self):
        from .native_transport import decode_transport
        manifest, files = fixture()
        raw = package(manifest, files)
        expected = partitioner.partition_bundle(raw)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result, destination = self.command(root, raw)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report, json.loads((destination / "receipt.json").read_bytes()))
            self.assertEqual(report["native_transport_status"], "READY_REQUIRES_NATIVE_SCAN_AND_REVIEW")
            self.assertEqual(report["part_count"], len(expected.parts))
            self.assertEqual(json.loads((destination / "lineage.json").read_bytes()), expected.lineage)
            actual = tuple((destination / f"part-{i:04d}.zip").read_bytes()
                           for i in range(1, len(expected.parts) + 1))
            self.assertEqual(actual, expected.parts)
            carrier = (destination / "set.fatwa-parts").read_bytes()
            self.assertEqual(decode_transport(carrier), expected)
            self.assertEqual(report["native_transport_sha256"], hashlib.sha256(carrier).hexdigest())
            self.assertEqual(report["native_transport_bytes"], len(carrier))
            self.assertEqual((root / "parent.zip").read_bytes(), raw)
            self.assertNotIn(str(root), result.stdout)
            for claim in ("scanner_clearance", "scientific_approval", "source_rights_verified", "publication_authorized"):
                self.assertFalse(report[claim])
            before = {p.name: p.read_bytes() for p in destination.iterdir()}
            repeated, _ = self.command(root, raw)
            self.assertEqual(repeated.returncode, 2)
            self.assertEqual(before, {p.name: p.read_bytes() for p in destination.iterdir()})

    def test_mismatched_parent_and_unsplittable_image_or_source_write_nothing(self):
        manifest, files = fixture()
        raw = package(manifest, files)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bad, destination = self.command(root, raw, pin="0" * 64)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse(destination.exists())
            files["sources/W.txt"] = b"w" * 200000
            rejected, destination = self.command(root, package(manifest, files))
            self.assertEqual(rejected.returncode, 2)
            self.assertFalse(destination.exists())
            from .test_partitioner import png
            manifest, files = fixture()
            files["assets/B.png"] = png((2001, 2000))
            rejected, destination = self.command(root, package(manifest, files))
            self.assertEqual(rejected.returncode, 2)
            self.assertFalse(destination.exists())

    def test_write_failure_never_leaves_completion_receipt_or_partial_set(self):
        from unittest.mock import patch
        from . import prepare_partition
        manifest, files = fixture()
        raw = package(manifest, files)
        prepared = prepare_partition.prepare(parent=raw, expected_parent_sha256=hashlib.sha256(raw).hexdigest())
        original_link = prepare_partition.os.link
        calls = []

        def fail_receipt(source, path):
            source, path = Path(source), Path(path)
            self.assertFalse(path.exists())
            calls.append(path.name)
            if path.name == "receipt.json":
                self.assertEqual(json.loads(source.read_bytes()), prepared.report)
                raise OSError("synthetic receipt publication failure")
            return original_link(source, path)

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "prepared"
            with patch.object(prepare_partition.os, "link", side_effect=fail_receipt):
                with self.assertRaises(OSError):
                    prepare_partition.write_prepared(destination, prepared)
            self.assertEqual(calls[-1], "receipt.json")
            self.assertIn("set.fatwa-parts", calls)
            self.assertFalse(destination.exists())

    def test_short_write_never_publishes_a_partial_final_file(self):
        from unittest.mock import patch
        from . import prepare_partition
        manifest, files = fixture()
        raw = package(manifest, files)
        prepared = prepare_partition.prepare(parent=raw, expected_parent_sha256=hashlib.sha256(raw).hexdigest())
        original_fdopen = prepare_partition.os.fdopen

        class ShortWrite:
            def __init__(self, fd, mode):
                self.stream = original_fdopen(fd, mode)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.stream.close()

            def write(self, raw):
                return self.stream.write(raw[:-1])

        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "prepared"
            with patch.object(prepare_partition.os, "fdopen", side_effect=ShortWrite), \
                    patch.object(prepare_partition.os, "link") as link:
                with self.assertRaisesRegex(OSError, "short partition write"):
                    prepare_partition.write_prepared(destination, prepared)
            link.assert_not_called()
            self.assertFalse(destination.exists())

    def test_oversize_carrier_preserves_complete_offline_set_but_never_emits_native_transport(self):
        import random
        manifest, files = fixture()
        manifest["sources"].append({"id": "S", "kind": "EDITED_FATWAS",
                                    "path": "sources/S.bin", "original_name": "fixture.bin"})
        manifest["fatwas"][1]["source"] = {"source_id": "S", "locator": "fixture"}
        manifest["assets"][1]["source"] = None
        random_bytes = random.Random(21)
        files["sources/W.txt"] = random_bytes.randbytes(140000)
        files["sources/S.bin"] = random_bytes.randbytes(140000)
        raw = package(manifest, files)
        with tempfile.TemporaryDirectory() as temporary:
            result, destination = self.command(Path(temporary), raw)
            self.assertEqual(result.returncode, 3, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["native_transport_status"], "BLOCKED_TRANSPORT_LIMIT")
            self.assertFalse((destination / "set.fatwa-parts").exists())
            expected = partitioner.partition_bundle(raw)
            self.assertGreaterEqual(len(expected.parts), 2)
            self.assertEqual(report["part_count"], len(expected.parts))
            actual = tuple((destination / f"part-{i:04d}.zip").read_bytes()
                           for i in range(1, len(expected.parts) + 1))
            self.assertEqual(actual, expected.parts)
            verified = partitioner.verify_partition_transfer(parent=raw,
                expected_parent_sha256=hashlib.sha256(raw).hexdigest(), parts=actual,
                lineage=json.loads((destination / "lineage.json").read_bytes()))
            self.assertTrue(verified["parent_bytes_verified"])
            self.assertEqual(report, json.loads((destination / "receipt.json").read_bytes()))


class ScientificCompanionTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.files = fixture()
        self.manifest["fatwas"][0]["answer"][0]["text"] += "\nEXACT_\U0001f642_\u0301_VALUE REPEATED REPEATED"
        self.parent = package(self.manifest, self.files)
        self.parent_pin = hashlib.sha256(self.parent).hexdigest()

    def ref(self, ident="C001", quote="EXACT_\U0001f642_\u0301_VALUE", **changes):
        return {"id": ident, "quote": quote, "source_name": "Neutral source",
                "source_locator": "volume 1, page 2", "url": "https://example.org/source",
                "source_excerpt": "Neutral excerpt, not the question or answer",
                "verification_status": "verified", **changes}

    def companion(self, refs=None, fatwa_id="000001"):
        return {"schema": "written-fatwa-scientific-companion.v1", "fatwas": [
            {"fatwa_id": fatwa_id, "references": refs if refs is not None else [self.ref()]}
        ]}

    def merge(self, companion=None, **changes):
        from .scientific_companion import merge
        raw = json.dumps(companion if companion is not None else self.companion(),
                         ensure_ascii=False, indent=2).encode()
        return merge(**{"parent": self.parent, "expected_parent_sha256": self.parent_pin,
                        "companion": raw, "expected_companion_sha256": hashlib.sha256(raw).hexdigest(),
                        **changes})

    def test_literal_unicode_anchor_general_and_unresolved_preserve_all_originals(self):
        from .prepare_partition import prepare
        from .native_transport import decode_transport
        supplied = self.companion([self.ref(), self.ref("C002", None, source_locator=None),
                                    self.ref("C003", "REPEATED"), self.ref("C004", "NOT PRESENT")])
        raw = json.dumps(supplied, ensure_ascii=False, indent=2).encode()
        result = self.merge(supplied)
        preview = read_bundle(result.raw)
        original = read_bundle(self.parent)
        self.assertEqual(preview["assets"], original["assets"])
        self.assertEqual(preview["sources"][:-1], original["sources"])
        companion_source = preview["sources"][-1]
        self.assertEqual(companion_source["kind"], "SCIENTIFIC_REFERENCES")
        self.assertEqual(companion_source["sha256"], hashlib.sha256(raw).hexdigest())
        for before, after in zip(original["records"], preview["records"], strict=True):
            for key in ("id", "title", "category", "source", "question", "answer", "recording"):
                self.assertEqual(before[key], after[key])
        with zipfile.ZipFile(io.BytesIO(result.raw)) as archive:
            self.assertEqual(archive.read(companion_source["path"]), raw)
            for name, value in self.files.items(): self.assertEqual(archive.read(name), value)
        self.assertEqual(preview["records"][0]["citations"][0], original["records"][0]["citations"][0])
        literal, general = preview["records"][0]["citations"][1:]
        text = preview["records"][0]["answer"][0]["text"]
        self.assertEqual(literal["block_id"], "a1")
        self.assertEqual(text[literal["start"]:literal["end"]], supplied["fatwas"][0]["references"][0]["quote"])
        self.assertEqual(literal["source"], {"source_id": companion_source["id"], "locator": "/fatwas/0/references/0"})
        self.assertEqual(general["source"]["locator"], "/fatwas/0/references/1")
        self.assertTrue(all(general[k] is None for k in ("block_id", "start", "end", "quote")))
        self.assertEqual({literal["status"], general["status"]}, {"SUPPLIED_UNVERIFIED"})
        self.assertEqual([(row["reference_id"], row["reason"]) for row in result.review],
                         [("C003", "AMBIGUOUS_LITERAL_QUOTE"), ("C004", "LITERAL_QUOTE_NOT_FOUND")])
        self.assertEqual(result.receipt["merged_anchored_count"], 1)
        self.assertEqual(result.receipt["merged_general_count"], 1)
        self.assertEqual(result.receipt["unresolved_count"], 2)
        for claim in ("scientific_approval", "source_rights_verified", "publication_authorized"):
            self.assertFalse(result.receipt[claim])
        from .partitioner import verify_partition_transfer
        admitted = prepare(parent=result.raw, expected_parent_sha256=result.receipt["merged_sha256"])
        self.assertIsNotNone(admitted.carrier)
        decoded = decode_transport(admitted.carrier)
        transfer = verify_partition_transfer(parent=result.raw, expected_parent_sha256=result.receipt["merged_sha256"],
                                              parts=decoded.parts, lineage=decoded.lineage)
        self.assertTrue(transfer["parent_bytes_verified"])
        with zipfile.ZipFile(io.BytesIO(decoded.parts[0])) as archive:
            self.assertEqual(archive.read(companion_source["path"]), raw)

    def test_duplicate_unknown_wrong_types_and_pins_reject_whole_merge(self):
        cases = [self.companion(fatwa_id="1"), self.companion(fatwa_id=1),
                 self.companion([self.ref(), self.ref()]), self.companion([self.ref("R1")]),
                 self.companion([self.ref(url="http://example.org")]),
                 self.companion([self.ref(source_id="W")]),
                 self.companion([self.ref(quote="")])]
        duplicate = self.companion(); duplicate["fatwas"].append(duplicate["fatwas"][0]); cases.append(duplicate)
        for index, candidate in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(ArchiveError): self.merge(candidate)
        for changes in ({"expected_parent_sha256":"0"*64}, {"expected_companion_sha256":"0"*64}):
            with self.assertRaises(ArchiveError): self.merge(**changes)
        raw = b'{"schema":"written-fatwa-scientific-companion.v1","schema":"bad","fatwas":[]}'
        from .scientific_companion import merge
        with self.assertRaises(ArchiveError): merge(parent=self.parent, expected_parent_sha256=self.parent_pin, companion=raw, expected_companion_sha256=hashlib.sha256(raw).hexdigest())

    def test_cli_output_exclusive_and_metadata_only_receipt(self):
        raw = json.dumps(self.companion([self.ref(), self.ref("C003", "NOT PRESENT")]), ensure_ascii=False).encode()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); parent = root / "parent.zip"; companion = root / "references.json"; out = root / "merged"
            parent.write_bytes(self.parent); companion.write_bytes(raw)
            command = [sys.executable, "-m", "tools.written_fatwa_preview.scientific_companion",
                       "--parent", str(parent), "--parent-sha256", self.parent_pin,
                       "--companion", str(companion), "--output-dir", str(out), "--companion-sha256"]
            rejected = subprocess.run(command+["0"*64],capture_output=True,text=True)
            self.assertEqual(rejected.returncode, 2); self.assertFalse(out.exists())
            pin = hashlib.sha256(raw).hexdigest()
            success = subprocess.run(command+[pin],capture_output=True,text=True)
            self.assertEqual(success.returncode, 0, success.stderr)
            receipt = json.loads(success.stdout)
            self.assertEqual(receipt, json.loads((out/"receipt.json").read_bytes()))
            self.assertEqual(receipt["merged_sha256"], hashlib.sha256((out/"merged.zip").read_bytes()).hexdigest())
            self.assertNotIn("Neutral excerpt", success.stdout); self.assertNotIn("NOT PRESENT", success.stdout)
            self.assertNotIn(str(root), success.stdout)
            self.assertEqual(json.loads((out/"review.json").read_bytes())[0]["reference_id"], "C003")
            self.assertEqual(receipt["review_sha256"], hashlib.sha256((out/"review.json").read_bytes()).hexdigest())
            before = {p.name:p.read_bytes() for p in out.iterdir()}
            repeated = subprocess.run(command+[pin],capture_output=True,text=True)
            self.assertEqual(repeated.returncode, 2)
            self.assertEqual(before,{p.name:p.read_bytes() for p in out.iterdir()})


class YouTubeIndexCompanionTests(unittest.TestCase):
    def setUp(self):
        from .scientific_companion import merge
        manifest, self.files = fixture()
        manifest["fatwas"][0]["recording"]["source"] = {"source_id": "W", "locator": "original Word paragraph 1"}
        raw = package(manifest, self.files)
        companion = json.dumps({"schema": "written-fatwa-scientific-companion.v1", "fatwas": [
            {"fatwa_id": "000001", "references": [{"id": "C-original", "quote": None,
                "source_name": "Neutral companion", "source_locator": "p. 1", "url": None,
                "source_excerpt": None, "verification_status": "unverified"}]}]}).encode()
        self.parent = merge(parent=raw, expected_parent_sha256=hashlib.sha256(raw).hexdigest(),
                            companion=companion, expected_companion_sha256=hashlib.sha256(companion).hexdigest()).raw
        self.pin = hashlib.sha256(self.parent).hexdigest()

    def row(self, fatwa_id="000001", **changes):
        return {"fatwa_id": fatwa_id, "video_id": "abcdefghijk", "start_seconds": 12,
                "end_seconds": 27, "url": "https://youtu.be/abcdefghijk?t=12", **changes}

    def index(self, rows=None):
        return {"schema": "written-fatwa-youtube-index.v1", "recordings": rows if rows is not None else [self.row()]}

    def merge(self, rows=None, **changes):
        from .youtube_index import merge
        raw = json.dumps(self.index(rows), ensure_ascii=False, indent=2).encode()
        return merge(**{"parent": self.parent, "expected_parent_sha256": self.pin,
                        "index": raw, "expected_index_sha256": hashlib.sha256(raw).hexdigest(), **changes})

    def test_exact_identity_and_start_links_index_preserves_original_url_end_and_scientific_sources(self):
        from .prepare_partition import prepare
        from .native_transport import decode_transport
        from .partitioner import verify_partition_transfer
        supplied = [self.row(), self.row("000002"), self.row("1")]
        raw = json.dumps(self.index(supplied), ensure_ascii=False, indent=2).encode()
        result = self.merge(supplied)
        before, after = read_bundle(self.parent), read_bundle(result.raw)
        self.assertEqual(after["sources"][:-1], before["sources"])
        self.assertEqual(after["assets"], before["assets"])
        index_source = after["sources"][-1]
        self.assertEqual(index_source["kind"], "YOUTUBE_INDEX")
        self.assertEqual(index_source["sha256"], hashlib.sha256(raw).hexdigest())
        for old, new in zip(before["records"], after["records"], strict=True):
            for key in ("id", "title", "category", "source", "question", "answer", "citations"):
                self.assertEqual(old[key], new[key])
        old = before["records"][0]["recording"]; current = after["records"][0]["recording"]
        self.assertEqual(current["url"], old["url"])
        self.assertEqual(current["video_id"], old["video_id"])
        self.assertEqual(current["start_seconds"], 12)
        self.assertEqual(current["source"], {"source_id": index_source["id"], "locator": "/recordings/0"})
        self.assertNotIn("end_seconds", current)
        self.assertEqual(current["status"], "SUPPLIED_UNVERIFIED")
        self.assertEqual(result.matches[0]["previous_recording_source"], old["source"])
        self.assertEqual(result.matches[0]["end_seconds"], 27)
        self.assertIsNone(after["records"][1]["recording"])
        self.assertEqual([(r["fatwa_id"],r["reason"]) for r in result.review],
                         [("000002","MISSING_ORIGINAL_RECORDING"),("1","UNKNOWN_FATWA_ID")])
        self.assertEqual(result.receipt["matched_count"],1)
        self.assertEqual(result.receipt["unresolved_count"],2)
        self.assertFalse(result.receipt["native_end_time_bound"])
        self.assertFalse(result.receipt["source_rights_verified"])
        self.assertFalse(result.receipt["scientific_approval"])
        with zipfile.ZipFile(io.BytesIO(result.raw)) as archive, zipfile.ZipFile(io.BytesIO(self.parent)) as original:
            self.assertEqual(archive.read(index_source["path"]), raw)
            for name in original.namelist():
                if name != "manifest.json": self.assertEqual(archive.read(name), original.read(name))
        prepared = prepare(parent=result.raw, expected_parent_sha256=result.receipt["merged_sha256"])
        self.assertIsNotNone(prepared.carrier)
        decoded = decode_transport(prepared.carrier)
        self.assertTrue(verify_partition_transfer(parent=result.raw, expected_parent_sha256=result.receipt["merged_sha256"],
                        parts=decoded.parts, lineage=decoded.lineage)["parent_bytes_verified"])

    def test_review_only_for_conflicts_and_missing_rows_and_preserve_original_recording(self):
        cases = [(self.row(start_seconds=13),"INDEX_URL_ID_OR_START_MISMATCH"),
                 (self.row(url="https://youtu.be/abcdefghijk?t=12&end=99"),"AMBIGUOUS_INDEX_URL_TIME"),
                 (self.row(url="https://youtu.be/abcdefghijk?t=12&time_continue=99"),"AMBIGUOUS_INDEX_URL_TIME"),
                 (self.row(start_seconds=13,url="https://youtu.be/abcdefghijk?t=13"),"ORIGINAL_VIDEO_OR_START_MISMATCH"),
                 (self.row(video_id="abcdefghijK",url="https://youtu.be/abcdefghijK?t=12"),"ORIGINAL_VIDEO_OR_START_MISMATCH"),
                 (self.row(end_seconds=None),"MISSING_END_TIME"), (self.row(end_seconds=12),"INVALID_TIME_RANGE")]
        before = read_bundle(self.parent)
        for row, reason in cases:
            with self.subTest(reason=reason,row=row):
                result = self.merge([row])
                self.assertEqual(result.receipt["matched_count"],0)
                self.assertEqual([(r["fatwa_id"],r["reason"]) for r in result.review],
                                 [("000001",reason),("000002","MISSING_INDEX_ROW")])
                self.assertEqual(read_bundle(result.raw)["records"], before["records"])
        result = self.merge([self.row()])
        # Existing exact independent-index pin is never replaced by another index.
        raw = json.dumps(self.index([self.row(end_seconds=28)])).encode()
        from .youtube_index import merge
        second = merge(parent=result.raw,expected_parent_sha256=result.receipt["merged_sha256"],index=raw,
                       expected_index_sha256=hashlib.sha256(raw).hexdigest())
        self.assertEqual(second.review[0]["reason"], "EXISTING_INDEX_PINNED")
        self.assertEqual(read_bundle(second.raw)["records"],read_bundle(result.raw)["records"])

    def test_duplicate_bad_ids_types_and_wrong_hash_reject(self):
        for rows in ([self.row(),self.row()], [self.row(fatwa_id=1)],
                     [self.row(start_seconds=True)], [self.row(url="http://example.org")],
                     [self.row(extra="unexpected")]):
            with self.subTest(rows=rows), self.assertRaises(ArchiveError): self.merge(rows)
        for options in ({"expected_parent_sha256":"0"*64},{"expected_index_sha256":"0"*64}):
            with self.assertRaises(ArchiveError): self.merge(**options)

    def test_cli_exclusive_and_metadata_only(self):
        raw = json.dumps(self.index([self.row(),self.row("000002")])).encode()
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); parent=root/"parent.zip"; index=root/"index.json"; output=root/"merged"
            parent.write_bytes(self.parent); index.write_bytes(raw)
            command=[sys.executable,"-m","tools.written_fatwa_preview.youtube_index","--parent",str(parent),
                     "--parent-sha256",self.pin,"--index",str(index),"--output-dir",str(output),"--index-sha256"]
            bad=subprocess.run(command+["0"*64],capture_output=True,text=True)
            self.assertEqual(bad.returncode,2); self.assertFalse(output.exists())
            good=subprocess.run(command+[hashlib.sha256(raw).hexdigest()],capture_output=True,text=True)
            self.assertEqual(good.returncode,0,good.stderr)
            receipt=json.loads(good.stdout)
            self.assertEqual(receipt,json.loads((output/"receipt.json").read_bytes()))
            self.assertEqual(receipt["merged_sha256"],hashlib.sha256((output/"merged.zip").read_bytes()).hexdigest())
            self.assertEqual(receipt["matches_sha256"],hashlib.sha256((output/"matches.json").read_bytes()).hexdigest())
            self.assertEqual(receipt["review_sha256"],hashlib.sha256((output/"review.json").read_bytes()).hexdigest())
            self.assertNotIn("abcdefghijk",good.stdout); self.assertNotIn(str(root),good.stdout)
            before={p.name:p.read_bytes() for p in output.iterdir()}
            repeated=subprocess.run(command+[hashlib.sha256(raw).hexdigest()],capture_output=True,text=True)
            self.assertEqual(repeated.returncode,2)
            self.assertEqual(before,{p.name:p.read_bytes() for p in output.iterdir()})


class ThreeSourcePreparationTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.files = fixture()
        self.manifest["fatwas"][0]["recording"]["source"] = {"source_id":"W","locator":"Word paragraph 1"}
        self.manifest["fatwas"][0]["answer"][0]["text"] += "\nTHREE_SOURCE_EXACT"
        self.parent = package(self.manifest,self.files)
        reference = {"id":"C-three","quote":"THREE_SOURCE_EXACT","source_name":"Neutral source",
                     "source_locator":"p. 1","url":None,"source_excerpt":"Private synthetic excerpt",
                     "verification_status":"verified"}
        self.scientific = json.dumps({"schema":"written-fatwa-scientific-companion.v1","fatwas":[
            {"fatwa_id":"000001","references":[reference,{**reference,"id":"C-missing","quote":"MISSING_LITERAL"}]}]}).encode()
        self.index = json.dumps({"schema":"written-fatwa-youtube-index.v1","recordings":[
            {"fatwa_id":"000001","video_id":"abcdefghijk","start_seconds":12,"end_seconds":27,
             "url":"https://youtu.be/abcdefghijk?t=12"}]}).encode()

    def arguments(self, **changes):
        return {"parent":self.parent,"expected_parent_sha256":hashlib.sha256(self.parent).hexdigest(),
                "scientific":self.scientific,"expected_scientific_sha256":hashlib.sha256(self.scientific).hexdigest(),
                "index":self.index,"expected_index_sha256":hashlib.sha256(self.index).hexdigest(), **changes}

    def test_complete_three_source_composition_exact_intermediate_final_and_carrier(self):
        from .prepare_three_source import prepare
        from .native_transport import decode_transport
        result=prepare(**self.arguments())
        self.assertIsNotNone(result.prepared.carrier)
        self.assertEqual(result.scientific.receipt["parent_sha256"],hashlib.sha256(self.parent).hexdigest())
        self.assertEqual(result.youtube.receipt["parent_sha256"],hashlib.sha256(result.scientific.raw).hexdigest())
        self.assertEqual(result.prepared.report["parent_sha256"],hashlib.sha256(result.youtube.raw).hexdigest())
        self.assertEqual(result.receipt["scientific_anchored_count"],1)
        self.assertEqual(result.receipt["scientific_unresolved_count"],1)
        self.assertEqual(result.receipt["youtube_matched_count"],1)
        self.assertEqual(result.receipt["youtube_unresolved_count"],1)
        self.assertFalse(result.receipt["source_rights_verified"])
        self.assertFalse(result.receipt["scanner_clearance"])
        self.assertFalse(result.receipt["scientific_approval"])
        self.assertFalse(result.receipt["publication_authorized"])
        self.assertFalse(result.receipt["native_end_time_bound"])
        before, after = read_bundle(self.parent),read_bundle(result.youtube.raw)
        self.assertEqual(after["sources"][:-2],before["sources"])
        self.assertEqual(after["assets"],before["assets"])
        for old,new in zip(before["records"],after["records"],strict=True):
            for key in ("id","title","category","source","question","answer"):
                self.assertEqual(old[key],new[key])
            self.assertEqual(new["citations"][:len(old["citations"])],old["citations"])
        self.assertEqual(after["records"][0]["citations"][-1]["status"],"SUPPLIED_UNVERIFIED")
        self.assertEqual(after["records"][0]["recording"]["url"],before["records"][0]["recording"]["url"])
        self.assertEqual(after["records"][0]["recording"]["start_seconds"],12)
        self.assertNotIn("end_seconds",after["records"][0]["recording"])
        self.assertEqual(result.scientific.review[0]["reason"],"LITERAL_QUOTE_NOT_FOUND")
        self.assertEqual(result.youtube.review[0]["reason"],"MISSING_INDEX_ROW")
        decoded=decode_transport(result.prepared.carrier)
        verified=partitioner.verify_partition_transfer(parent=result.youtube.raw,
                    expected_parent_sha256=result.receipt["merged_sha256"],parts=decoded.parts,lineage=decoded.lineage)
        self.assertTrue(verified["parent_bytes_verified"])
        with zipfile.ZipFile(io.BytesIO(result.youtube.raw)) as z:
            for name, raw in self.files.items(): self.assertEqual(z.read(name),raw)
            self.assertEqual(z.read(after["sources"][-2]["path"]),self.scientific)
            self.assertEqual(z.read(after["sources"][-1]["path"]),self.index)

    def test_all_pins_checked_before_processing_and_bad_index_rejects(self):
        from unittest.mock import patch
        from . import prepare_three_source as bridge
        with patch.object(bridge.scientific_companion,"merge") as scientific:
            with self.assertRaises(ArchiveError): bridge.prepare(**self.arguments(expected_index_sha256="0"*64))
            scientific.assert_not_called()
        for key in ("expected_parent_sha256","expected_scientific_sha256"):
            with self.assertRaises(ArchiveError): bridge.prepare(**self.arguments(**{key:"0"*64}))
        malformed=b'{"schema":"written-fatwa-youtube-index.v1","recordings":[]}'
        with self.assertRaises(ArchiveError): bridge.prepare(**self.arguments(index=malformed,
            expected_index_sha256=hashlib.sha256(malformed).hexdigest()))

    def test_cli_receipt_hashes_exclusive_and_invalid_pin_no_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); parent=root/"parent.zip"; scientific=root/"scientific.json"; index=root/"index.json"; output=root/"prepared"
            parent.write_bytes(self.parent); scientific.write_bytes(self.scientific); index.write_bytes(self.index)
            args=self.arguments()
            command=[sys.executable,"-m","tools.written_fatwa_preview.prepare_three_source","--parent",str(parent),
                     "--parent-sha256",args["expected_parent_sha256"],"--scientific",str(scientific),
                     "--scientific-sha256",args["expected_scientific_sha256"],"--index",str(index),
                     "--output-dir",str(output),"--index-sha256"]
            bad=subprocess.run(command+["0"*64],capture_output=True,text=True)
            self.assertEqual(bad.returncode,2);self.assertFalse(output.exists())
            good=subprocess.run(command+[args["expected_index_sha256"]],capture_output=True,text=True)
            self.assertEqual(good.returncode,0,good.stderr)
            receipt=json.loads(good.stdout)
            self.assertEqual(receipt,json.loads((output/"receipt.json").read_bytes()))
            for name,pin in receipt["artifacts"].items():self.assertEqual(hashlib.sha256((output/name).read_bytes()).hexdigest(),pin)
            self.assertNotIn("Private synthetic excerpt",good.stdout);self.assertNotIn("abcdefghijk",good.stdout)
            self.assertNotIn(str(root),good.stdout)
            self.assertEqual((root/"parent.zip").read_bytes(),self.parent)
            before={p.name:p.read_bytes() for p in output.iterdir()}
            repeat=subprocess.run(command+[args["expected_index_sha256"]],capture_output=True,text=True)
            self.assertEqual(repeat.returncode,2);self.assertEqual(before,{p.name:p.read_bytes() for p in output.iterdir()})

    def test_final_receipt_failure_cleans_entire_private_output(self):
        from unittest.mock import patch
        from . import prepare_three_source as bridge
        from . import prepare_partition as partition_output
        prepared=bridge.prepare(**self.arguments())
        original_link=partition_output.os.link; calls=[]
        def failure(source,path):
            path=Path(path);calls.append(path.name)
            if path.name=="receipt.json":raise OSError("synthetic completion failure")
            return original_link(source,path)
        with tempfile.TemporaryDirectory() as temporary:
            output=Path(temporary)/"prepared"
            with patch.object(partition_output.os,"link",side_effect=failure), self.assertRaises(OSError):
                bridge.write_prepared(output,prepared)
            self.assertEqual(calls[-1],"receipt.json")
            self.assertIn("set.fatwa-parts",calls)
            self.assertFalse(output.exists())

    def test_over_limit_preparation_remains_complete_offline_without_carrier(self):
        import random
        from .prepare_three_source import prepare
        source=self.manifest["fatwas"][1]
        self.manifest["sources"].append({"id":"S","kind":"EDITED_FATWAS","path":"sources/S.bin","original_name":"fixture.bin"})
        source["source"]={"source_id":"S","locator":"fixture"}
        self.manifest["assets"][1]["source"]=None
        random_bytes=random.Random(25)
        self.files["sources/W.txt"]=random_bytes.randbytes(140000)
        self.files["sources/S.bin"]=random_bytes.randbytes(140000)
        parent=package(self.manifest,self.files)
        result=prepare(**self.arguments(parent=parent,expected_parent_sha256=hashlib.sha256(parent).hexdigest()))
        self.assertIsNone(result.prepared.carrier)
        self.assertEqual(result.receipt["native_transport_status"],"BLOCKED_TRANSPORT_LIMIT")
        self.assertGreater(len(result.prepared.partition.parts),1)
        self.assertNotIn("set.fatwa-parts",result.receipt["artifacts"])
        self.assertTrue(partitioner.verify_partition_transfer(parent=result.youtube.raw,
            expected_parent_sha256=result.receipt["merged_sha256"],parts=result.prepared.partition.parts,
            lineage=result.prepared.partition.lineage)["parent_bytes_verified"])
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); parent_path=root/"parent.zip"; science_path=root/"scientific.json"; index_path=root/"index.json"
            parent_path.write_bytes(parent); science_path.write_bytes(self.scientific); index_path.write_bytes(self.index)
            destination=root/"over-cap"
            def command(path,pin,out):
                return [sys.executable,"-m","tools.written_fatwa_preview.prepare_three_source","--parent",str(path),
                        "--parent-sha256",pin,"--scientific",str(science_path),"--scientific-sha256",hashlib.sha256(self.scientific).hexdigest(),
                        "--index",str(index_path),"--index-sha256",hashlib.sha256(self.index).hexdigest(),"--output-dir",str(out)]
            over=subprocess.run(command(parent_path,hashlib.sha256(parent).hexdigest(),destination),capture_output=True,text=True)
            self.assertEqual(over.returncode,3,over.stderr)
            self.assertFalse((destination/"set.fatwa-parts").exists())
            self.assertEqual(json.loads(over.stdout),json.loads((destination/"receipt.json").read_bytes()))
            self.files["sources/W.txt"]=b"w"*200000
            bad_parent=package(self.manifest,self.files); bad_path=root/"unsplittable.zip"; bad_path.write_bytes(bad_parent)
            invalid=root/"invalid"
            rejected=subprocess.run(command(bad_path,hashlib.sha256(bad_parent).hexdigest(),invalid),capture_output=True,text=True)
            self.assertEqual(rejected.returncode,2)
            self.assertFalse(invalid.exists())


class ThreeSourceDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.composite = ThreeSourcePreparationTests()
        self.composite.setUp()

    def test_cli_failure_metadata_distinguishes_inputs_contract_bounds_and_existing_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent, scientific, index = (root/"private-parent.zip",root/"private-science.json",root/"private-index.json")
            output=root/"private-output"
            def run(p, s, i, *, changed=None):
                parent.write_bytes(p); scientific.write_bytes(s); index.write_bytes(i)
                pins=[hashlib.sha256(raw).hexdigest() for raw in (p,s,i)]
                if changed is not None: pins[changed]="0"*64
                cmd=[sys.executable,"-m","tools.written_fatwa_preview.prepare_three_source",
                     "--parent",str(parent),"--parent-sha256",pins[0],"--scientific",str(scientific),
                     "--scientific-sha256",pins[1],"--index",str(index),"--index-sha256",pins[2],"--output-dir",str(output)]
                return subprocess.run(cmd,capture_output=True,text=True)
            original=(self.composite.parent,self.composite.scientific,self.composite.index)
            def check(result, phase, reason, *, existing=False):
                self.assertEqual(result.returncode,2,result.stderr)
                self.assertEqual(json.loads(result.stdout),{"status":"REJECTED","reason":"three_source_preparation_failed",
                                                           "failure_phase":phase,"failure_code":reason})
                self.assertNotIn("private-",result.stdout+result.stderr)
                self.assertNotIn("PRIVATE_MISSING_ID",result.stdout+result.stderr)
                self.assertNotIn("PRIVATE_PAYLOAD",result.stdout+result.stderr)
                self.assertEqual(output.exists(),existing)
            for idx,phase in enumerate(("parent_pin","scientific_pin","index_pin")):
                with self.subTest(phase=phase):check(run(*original,changed=idx),phase,"input_pin_or_size_mismatch")
            check(run(b"PRIVATE_PAYLOAD",original[1],original[2]),"parent_validation","invalid_normalized_parent")
            unknown=json.loads(original[1]); unknown["fatwas"][0]["fatwa_id"]="PRIVATE_MISSING_ID"
            check(run(original[0],json.dumps(unknown).encode(),original[2]),"scientific_merge","unknown_or_duplicate_companion_fatwa")
            check(run(original[0],original[1],b'{"PRIVATE_PAYLOAD":'),"youtube_merge","malformed_json")
            manifest,files=fixture();files["sources/W.txt"]=b"x"*200000
            manifest["fatwas"][0]["recording"]["source"]={"source_id":"W","locator":"Word paragraph 1"}
            check(run(package(manifest,files),original[1],original[2]),"partition","native_member_bytes")
            output.mkdir(); (output/"sentinel").write_bytes(b"unchanged")
            check(run(*original),"output","output_exists_or_conflict",existing=True)
            self.assertEqual((output/"sentinel").read_bytes(),b"unchanged")

    def test_unreadable_input_and_output_failure_never_echo_private_exception(self):
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from . import prepare_three_source as bridge
        from . import prepare_partition as output_writer
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);parent=root/"parent.zip";scientific=root/"scientific.json";index=root/"private-MISSING.json";destination=root/"prepared"
            parent.write_bytes(self.composite.parent);scientific.write_bytes(self.composite.scientific)
            args=["--parent",str(parent),"--parent-sha256",hashlib.sha256(self.composite.parent).hexdigest(),
                  "--scientific",str(scientific),"--scientific-sha256",hashlib.sha256(self.composite.scientific).hexdigest(),
                  "--index",str(index),"--index-sha256",hashlib.sha256(self.composite.index).hexdigest(),"--output-dir",str(destination)]
            out=io.StringIO()
            with redirect_stdout(out):self.assertEqual(bridge.main(args),2)
            self.assertEqual(json.loads(out.getvalue())["failure_phase"],"read_index")
            self.assertEqual(json.loads(out.getvalue())["failure_code"],"input_unreadable")
            self.assertNotIn("private-MISSING",out.getvalue());self.assertFalse(destination.exists())
            index.write_bytes(self.composite.index)
            original_link=output_writer.os.link
            def fail_receipt(src,dest):
                if Path(dest).name=="receipt.json":raise OSError("PRIVATE_EXCEPTION /tmp/secrets")
                return original_link(src,dest)
            out=io.StringIO()
            with patch.object(output_writer.os,"link",side_effect=fail_receipt),redirect_stdout(out):
                self.assertEqual(bridge.main(args),2)
            self.assertEqual(json.loads(out.getvalue())["failure_phase"],"output")
            self.assertEqual(json.loads(out.getvalue())["failure_code"],"output_io_failed")
            self.assertNotIn("PRIVATE_EXCEPTION",out.getvalue());self.assertNotIn("/tmp/secrets",out.getvalue())
            self.assertFalse(destination.exists())
            out=io.StringIO()
            with patch.object(bridge.youtube_index,"merge",side_effect=RuntimeError("PRIVATE_UNEXPECTED_DATA")),redirect_stdout(out):
                self.assertEqual(bridge.main(args),2)
            self.assertEqual(json.loads(out.getvalue())["failure_phase"],"unexpected")
            self.assertEqual(json.loads(out.getvalue())["failure_code"],"unexpected_preparation_error")
            self.assertNotIn("PRIVATE_UNEXPECTED_DATA",out.getvalue())
            self.assertFalse(destination.exists())

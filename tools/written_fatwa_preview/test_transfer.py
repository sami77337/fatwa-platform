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

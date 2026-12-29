import hashlib
import io
import unittest
import zipfile
from dataclasses import replace
from unittest.mock import patch
from apps.upload_security.contract import FileScanner, ScanPolicy, ScannerSpec, ScanVerdict
from .archive_word import ArchiveError
from .test_bundle import fixture,package
from .native_preflight import prepare

class Scanner(FileScanner):
    def __init__(self):
        self.spec_value=ScannerSpec("neutral","v1","sig1","a"*64,"b"*64,"SYNTHETIC")
        self.calls=[];self.fail_at=None;self.transform=lambda v:v
    @property
    def spec(self):return self.spec_value
    def scan(self,req):
        self.calls.append(req.sha256)
        verdict=ScanVerdict("BLOCKED" if len(self.calls)==self.fail_at else "CLEAN",req.sha256,req.size,self.spec,True,1,2)
        return self.transform(verdict)

class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.m,self.files=fixture();self.raw=package(self.m,self.files)
        self.scanner=Scanner();self.policy=ScanPolicy("test",5,60,30)
    def run_preview(self,**changes):
        return prepare(self.raw,scanner=self.scanner,policy=self.policy,allow_synthetic=True,check=lambda:None,blocked=lambda _:False,**changes)
    def test_envelope_and_members_scanned_before_parser(self):
        from . import native_preflight as p
        real=p.read_bundle
        def verified(raw,**kwargs):
            self.assertEqual(self.scanner.calls[0],hashlib.sha256(raw).hexdigest())
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                self.assertEqual(self.scanner.calls[1:],[hashlib.sha256(z.read(i)).hexdigest() for i in z.infolist()])
            return real(raw,**kwargs)
        with patch.object(p,"read_bundle",side_effect=verified):
            result,receipt=self.run_preview()
        self.assertEqual(len(result["records"]),2)
        self.assertEqual(len(receipt.files),7)
        receipt.check()
    def test_blocked_envelope_never_reaches_members(self):
        self.scanner.fail_at=1
        with patch("tools.written_fatwa_preview.native_preflight._members",side_effect=AssertionError("parsed")),self.assertRaises(ArchiveError):
            self.run_preview()
    def test_blocked_member_never_reaches_json_or_image_parser(self):
        self.scanner.fail_at=3
        with patch("tools.written_fatwa_preview.native_preflight.read_bundle",side_effect=AssertionError("parsed")),self.assertRaises(ArchiveError):
            self.run_preview()
    def test_bad_scan_receipt_rejected(self):
        for change in ({"sha256":"0"*64},{"size":0},{"complete":False},{"scanned_files":2},{"loaded_signatures":0},{"complete":1}):
            self.scanner.transform=lambda v:replace(v,**change)
            with self.assertRaises(ArchiveError):self.run_preview()
    def test_scan_spec_revoked_before_render_denied(self):
        _,receipt=self.run_preview()
        self.scanner.spec_value=replace(self.scanner.spec_value,signature_digest="c"*64)
        with self.assertRaises(ArchiveError):receipt.check()
    def test_synthetic_scanner_explicit_only(self):
        with self.assertRaises(ArchiveError):
            prepare(self.raw,scanner=self.scanner,policy=self.policy,allow_synthetic=False,check=lambda:None,blocked=lambda _:False)
        self.assertEqual(self.scanner.calls,[])
    def test_zip_member_bound_before_expansion(self):
        self.files["sources/L.txt"]=b"x"*192001
        self.raw=package(self.m,self.files)
        with self.assertRaises(ArchiveError):self.run_preview()
        self.assertEqual(len(self.scanner.calls),1)
    def test_total_expanded_bound(self):
        for i in range(5): self.files[f"sources/L{i}.txt"]=b"x"*180000
        self.raw=package(self.m,self.files)
        with self.assertRaises(ArchiveError):self.run_preview()
        self.assertEqual(len(self.scanner.calls),1)
    def test_member_count_bound(self):
        for i in range(22): self.files[f"sources/L{i}.txt"]=b"x"
        self.raw=package(self.m,self.files)
        with self.assertRaises(ArchiveError):self.run_preview()
        self.assertEqual(len(self.scanner.calls),1)
    def test_revoked_access_during_scan_never_returns_preview(self):
        def guard():
            if self.scanner.calls:raise ArchiveError("revoked")
        with self.assertRaises(ArchiveError):
            prepare(self.raw,scanner=self.scanner,policy=self.policy,allow_synthetic=True,check=guard,blocked=lambda _:False)
        self.assertEqual(len(self.scanner.calls),1)
    def test_sticky_blocked_hash_denied_without_scan(self):
        with self.assertRaises(ArchiveError):
            prepare(self.raw,scanner=self.scanner,policy=self.policy,allow_synthetic=True,check=lambda:None,
                    blocked=lambda h:h==hashlib.sha256(self.raw).hexdigest())
        self.assertEqual(self.scanner.calls,[])
    def test_native_expanded_total_under_existing_single_byte_bound(self):
        self.files["sources/L.txt"]=b"x"*191900
        self.raw=package(self.m,self.files)
        with self.assertRaises(ArchiveError):self.run_preview()
        self.assertEqual(len(self.scanner.calls),1)
    def test_sparse_raster_aggregate_pixels_bounded(self):
        from PIL import Image
        out=io.BytesIO();Image.new("1",(1600,1600)).save(out,format="PNG")
        self.files["assets/A.png"]=out.getvalue();self.files["assets/B.png"]=out.getvalue()
        self.raw=package(self.m,self.files)
        with self.assertRaises(ArchiveError):self.run_preview()
    def test_final_spec_callback_cannot_outlive_receipt_deadline(self):
        from unittest.mock import PropertyMock
        from . import native_preflight as preflight

        _, receipt = self.run_preview()
        receipt = replace(receipt, deadline=1.0)
        clock = 0.0
        calls = 0

        def spec():
            nonlocal calls, clock
            calls += 1
            if calls == 2:
                clock = 1.0
            return self.scanner.spec_value

        with (patch.object(preflight, "monotonic", side_effect=lambda: clock),
              patch.object(Scanner, "spec", new_callable=PropertyMock, side_effect=spec)):
            with self.assertRaises(ArchiveError):
                receipt.pins()
        self.assertEqual(calls, 2)

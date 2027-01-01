import copy
import io
import json
import unittest
import zipfile
from PIL import Image
from .archive_word import ArchiveError
from .bundle import read_bundle

def raster(color="red", fmt="PNG"):
    out=io.BytesIO()
    Image.new("RGB",(3,2),color).save(out,format=fmt)
    return out.getvalue()

def fixture():
    source=lambda id, loc: {"source_id":id,"locator":loc}
    m={"schema":"written-fatwa-bundle.v1","batch_id":"neutral-01",
       "sources":[
         {"id":"W","kind":"EDITED_FATWAS","path":"sources/W.txt","original_name":"questions.txt"},
         {"id":"Y","kind":"YOUTUBE_INDEX","path":"sources/Y.txt","original_name":"index.txt"},
         {"id":"R","kind":"SCIENTIFIC_REFERENCES","path":"sources/R.txt","original_name":"references.txt"}],
       "assets":[
         {"id":"A","path":"assets/A.png","original_name":"same.png","source":source("W","image 1")},
         {"id":"B","path":"assets/B.png","original_name":"same.png","source":source("W","image 2")}],
       "fatwas":[
         {"id":"000001","title":"عنوان تجريبي","category":"تصنيف تجريبي",
          "source":source("W","record 1"),
          "question":[{"id":"q1","type":"text","text":"سؤالٌ\nبلا تغيير"},
                      {"id":"q2","type":"image","asset_id":"A","alt":"صورة أولى"},
                      {"id":"q3","type":"text","text":"تكملة"}],
          "answer":[{"id":"a1","type":"text","text":"نصٌ مُثبَت\u2028وسطر ثانٍ"},
                    {"id":"a2","type":"image","asset_id":"B","alt":"صورة ثانية"},
                    {"id":"a3","type":"image","asset_id":"A","alt":"إعادة الصورة"}],
          "recording":{"url":"https://www.youtube.com/watch?v=abcdefghijk&t=12s","source":source("Y","row 1")},
          "citations":[{"id":"R1","block_id":"a1","start":0,"end":3,"quote":"نصٌ","source_name":"مرجع تجريبي","source_locator":"ص 1","url":"https://example.org/page/1","source":source("R","row 1")}]},
          {"id":"000002","title":"عنوان ثان","category":None,"source":None,
           "question":[{"id":"q1","type":"image","asset_id":"B","alt":"سؤال مصور"}],
           "answer":[{"id":"a1","type":"text","text":"جواب تجريبي"}],
           "recording":None,"citations":[]}]}
    files={"sources/W.txt":b"original edited document","sources/Y.txt":b"index","sources/R.txt":b"references","assets/A.png":raster(),"assets/B.png":raster("blue")}
    return m,files

def package(m,files,*,raw=None,extra=()):
    b=io.BytesIO()
    with zipfile.ZipFile(b,"w",compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json",raw if raw is not None else json.dumps(m,ensure_ascii=False))
        for name,data in list(files.items())+list(extra):z.writestr(name,data)
    return b.getvalue()

class BundleTests(unittest.TestCase):
    def setUp(self):self.m,self.f=fixture()
    def parse(self):return read_bundle(package(self.m,self.f))
    def reject(self):
        with self.assertRaises(ArchiveError):self.parse()
    def test_exact_mixed_order_repeated_image_bytes_and_same_filename(self):
        p=self.parse()
        a=p["records"][0]
        self.assertEqual(a["question"],self.m["fatwas"][0]["question"])
        self.assertEqual(a["answer"],self.m["fatwas"][0]["answer"])
        self.assertEqual(p["records"][1]["question"][0]["asset_id"],"B")
        self.assertEqual([x["original_name"] for x in p["assets"]],["same.png","same.png"])
        self.assertNotEqual(p["assets"][0]["sha256"],p["assets"][1]["sha256"])
        self.assertEqual(p["assets"][0]["width"],3)
        self.assertEqual(p["assets"][1]["height"],2)
    def test_receipts_and_review_only(self):
        import hashlib
        data=package(self.m,self.f);p=read_bundle(data)
        self.assertEqual(p["package_sha256"],hashlib.sha256(data).hexdigest())
        self.assertEqual(p["sources"][0]["sha256"],hashlib.sha256(self.f["sources/W.txt"]).hexdigest())
        self.assertEqual(p["records"][0]["recording"]["start_seconds"],12)
        self.assertEqual(p["records"][0]["citations"][0]["quote"],"نصٌ")
        self.assertEqual(p["status"],"REVIEW_REQUIRED")
        self.assertFalse(p["publication_authorized"]);self.assertFalse(p["scientific_approval"]);self.assertFalse(p["source_rights_verified"])
        self.assertIn("MISSING_RECORDING",p["records"][1]["issues"])
        self.assertIn("MISSING_SCIENTIFIC_REFERENCES",p["records"][1]["issues"])
        self.assertIn("MISSING_EDITED_SOURCE",p["records"][1]["issues"])
    def test_duplicate_fatwa_id(self):
        self.m["fatwas"][1]["id"]="000001";self.reject()
    def test_cross_record_citation_anchor_not_resolved(self):
        self.m["fatwas"][0]["citations"][0]["block_id"]="a99";self.reject()
    def test_citation_exact_unicode_anchor(self):
        self.m["fatwas"][0]["citations"][0]["quote"]="نص";self.reject()
    def test_image_not_text_citation(self):
        self.m["fatwas"][0]["citations"][0]["block_id"]="a2";self.reject()
    def test_unknown_image(self):
        self.m["fatwas"][0]["question"][1]["asset_id"]="C";self.reject()
    def test_duplicate_block_in_record(self):
        self.m["fatwas"][0]["answer"][0]["id"]="q1";self.reject()
    def test_no_publication_or_actor_claim_in_input(self):
        self.m["fatwas"][0]["approved"]=True;self.reject()
    def test_wrong_source_role(self):
        self.m["fatwas"][0]["recording"]["source"]["source_id"]="R";self.reject()
    def test_missing_original_file_fails(self):
        del self.f["sources/Y.txt"];self.reject()
    def test_unknown_path_fails(self):
        self.f["other.txt"]=b"x";self.reject()
    def test_zip_traversal(self):
        self.f["../outside.png"]=raster();self.reject()
    def test_duplicate_zip_entry(self):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with self.assertRaises(ArchiveError):read_bundle(package(self.m,self.f,extra=[("assets/A.png",raster())]))
    def test_duplicate_json_key(self):
        raw=json.dumps(self.m)[:-1]+',"batch_id":"duplicate"}'
        with self.assertRaises(ArchiveError):read_bundle(package(self.m,self.f,raw=raw))
    def test_unsafe_svg_disguised(self):
        self.f["assets/A.png"]=b"<svg onload='alert(1)'/>";self.reject()
    def test_jpeg_mislabeled_png_denied(self):
        self.f["assets/A.png"]=raster(fmt="JPEG");self.reject()
    def test_real_jpeg_allowed(self):
        self.f["assets/A.jpg"]=raster(fmt="JPEG");del self.f["assets/A.png"]
        self.m["assets"][0]["path"]="assets/A.jpg"
        self.assertEqual(self.parse()["assets"][0]["media_type"],"image/jpeg")
    def test_truncated_image_rejected(self):
        self.f["assets/A.png"]=self.f["assets/A.png"][:40];self.reject()
    def test_unreferenced_asset_fails(self):
        self.m["assets"].append({"id":"C","path":"assets/C.png","original_name":"unused.png","source":None})
        self.f["assets/C.png"]=raster();self.reject()
    def test_mismatched_url_recording_fails(self):
        self.m["fatwas"][0]["recording"]["url"]="https://evil.example/watch?v=abcdefghijk&t=12s";self.reject()
    def test_source_link_credential_denied(self):
        self.m["fatwas"][0]["citations"][0]["url"]="https://user:secret@example.org";self.reject()
    def test_boolean_citation_offset_denied(self):
        self.m["fatwas"][0]["citations"][0]["start"]=False;self.reject()
    def test_missing_source_allowed_without_false_provenance(self):
        self.m["fatwas"][0]["citations"][0]["source"]=None
        self.assertIn("MISSING_CITATION_SOURCE",self.parse()["records"][0]["issues"])
    def test_plain_json_shape_invalid(self):
        with self.assertRaises(ArchiveError):read_bundle(package([],{}))
    def test_non_zip_rejected(self):
        with self.assertRaises(ArchiveError): read_bundle(b"not a zip")
    def test_image_only_answer_with_null_alt_allowed(self):
        self.m["fatwas"][1]["answer"]=[{"id":"a1","type":"image","asset_id":"A","alt":None}]
        self.assertIn("MISSING_IMAGE_ALT",self.parse()["records"][1]["issues"])
    def test_surrogate_text_denied(self):
        self.m["fatwas"][0]["question"][0]["text"]="\ud800"
        with self.assertRaises(ArchiveError):read_bundle(package(self.m,self.f,raw=json.dumps(self.m)))
    def test_duplicate_asset_path(self):
        self.m["assets"][1]["path"]="assets/A.png";self.reject()
    def test_record_id_leading_zeros_kept(self):
        self.assertEqual([r["id"] for r in self.parse()["records"]],["000001","000002"])
    def test_reference_without_proven_anchor_and_link_remains_reviewable(self):
        c=self.m["fatwas"][0]["citations"][0]
        c.update(block_id=None,start=None,end=None,quote=None,url=None,source_locator=None)
        p=self.parse()["records"][0]
        self.assertIn("UNANCHORED_CITATION",p["issues"])
        self.assertIn("MISSING_CITATION_URL",p["issues"])
        self.assertIn("MISSING_CITATION_LOCATOR",p["issues"])
    def test_supplied_citation_link_is_https_only_and_no_credentials(self):
        citation = self.m["fatwas"][0]["citations"][0]
        for url in ("javascript:alert(1)", "data:text/html,x", "//example.org/path",
                    "http://example.org", "https://user@example.org/path",
                    "https://example.org:444/path", "https://example.org\\evil.org",
                    "https://example.org/has space", "https://example.org/has\tcontrol"):
            with self.subTest(url=url):
                citation["url"] = url
                self.reject()
        citation["url"] = 'https://example.org/path?probe="x"&page=1'
        self.assertEqual(self.parse()["records"][0]["citations"][0]["url"], citation["url"])

    def test_incomplete_anchor_fails(self):
        self.m["fatwas"][0]["citations"][0]["block_id"]=None;self.reject()
    def test_short_youtube_timestamp(self):
        self.m["fatwas"][0]["recording"]["url"]="https://youtu.be/abcdefghijk?t=12"
        self.assertEqual(self.parse()["records"][0]["recording"]["start_seconds"],12)
    def test_ambiguous_youtube_timestamp_rejected(self):
        self.m["fatwas"][0]["recording"]["url"]="https://youtu.be/abcdefghijk?t=12&start=20";self.reject()
    def test_zip_symlink_rejected(self):
        data=io.BytesIO()
        with zipfile.ZipFile(data,"w") as z:
            z.writestr("manifest.json",json.dumps(self.m))
            for name,raw in self.f.items():
                info=zipfile.ZipInfo(name)
                if name=="assets/A.png":
                    info.create_system=3;info.external_attr=0o120777<<16
                z.writestr(info,raw)
        with self.assertRaises(ArchiveError):read_bundle(data.getvalue())
    def test_images_with_substituted_different_bytes_have_distinct_package_hash(self):
        p=self.parse();self.f["assets/A.png"]=raster("green");q=self.parse()
        self.assertNotEqual(p["package_sha256"],q["package_sha256"])
        self.assertNotEqual(p["assets"][0]["sha256"],q["assets"][0]["sha256"])
    def test_word_supplied_recording_or_reference_locator_allowed(self):
        self.m["fatwas"][0]["recording"]["source"]={"source_id":"W","locator":"paragraph 1"}
        self.m["fatwas"][0]["citations"][0]["source"]={"source_id":"W","locator":"paragraph 3"}
        p=self.parse()["records"][0]
        self.assertEqual(p["recording"]["source"]["source_id"],"W")
        self.assertEqual(p["citations"][0]["source"]["source_id"],"W")
    def test_oversize_raster_rejected(self):
        out=io.BytesIO();Image.new("1",(8192,3000)).save(out,format="PNG")
        self.f["assets/A.png"]=out.getvalue();self.reject()
    def test_command_line_summary_and_denial_no_raw_content(self):
        import subprocess,sys,tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/"bundle.zip";file.write_bytes(package(self.m,self.f))
            args=[sys.executable,"-m","tools.written_fatwa_preview.bundle",str(file)]
            ok=subprocess.run(args,capture_output=True,text=True)
            self.assertEqual(ok.returncode,0,ok.stderr)
            payload=json.loads(ok.stdout)
            self.assertEqual(payload["record_count"],2)
            self.assertEqual(payload["image_count"],2)
            self.assertFalse(payload["publication_authorized"])
            self.assertNotIn("سؤالٌ",ok.stdout)
            file.write_bytes(b"not ZIP")
            bad=subprocess.run(args,capture_output=True,text=True)
            self.assertNotEqual(bad.returncode,0)
            self.assertEqual(json.loads(bad.stdout)["status"],"REJECTED")

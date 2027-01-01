"""Native protected preview, immutable staging and independent review evidence, synthetic only."""
from datetime import timedelta
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from unittest.mock import patch, PropertyMock
from urllib.parse import urlencode

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image, PngImagePlugin

from apps.casework.models import Case, AnswerRevision, CaseDecision
from apps.written_archive.authority import ArchiveStoreAuthority, ArchiveReviewAuthority
from apps.written_archive.models import ArchiveBatch, ArchiveRecord, ArchiveReviewEvent
from apps.written_archive import services as store_services, image_projection, contract as archive_contract
from apps.staff_mfa.native_test_support import NativeFixture, NATIVE
from apps.staff_sessions import middleware as session_middleware
from apps.upload_security.models import QuarantinedFile, ScanAttempt, UploadAdmission
from apps.upload_security.test_support import configure_scanner
from tests.casework.test_http import hidden
from tools.written_fatwa_preview.test_bundle import fixture, package
from tools.written_fatwa_preview.prepare_partition import prepare
from tools.written_fatwa_preview.native_preflight import Receipt
from . import written_archive as archive

PATH="/casework/operations/written-archive/"


class Authority(archive.ArchiveAuthority):
    def __init__(self):
        self.allowed=True
        self.allow_reviewer=False
        self.until=timezone.now()+timedelta(minutes=10)
        self.calls=[]
    def projection_epoch(self):
        return repr((self.allowed,self.allow_reviewer,self.until.isoformat()))
    def authorize(self, **values):
        self.calls.append(values)
        if (self.allowed and ((values["subject_id"],values["role"])==("admin","ORGANIZER_ADMIN")
                or self.allow_reviewer and (values["subject_id"],values["role"])==("other","MUFTI"))
            and values["auth_epoch"]=="epoch-1"
            and values["action"] in {"OPEN","SCAN","PREVIEW"}):
            return self.until
        return None


class StoreAuthority(ArchiveStoreAuthority):
    def __init__(self):
        self.denied = set()
        self.allow_reviewer = False
        self.until = timezone.now()+timedelta(minutes=10)
        self.calls = []

    def projection_epoch(self):
        return repr((sorted(self.denied), self.allow_reviewer, self.until.isoformat()))

    def authorize(self, **values):
        self.calls.append(values)
        if (values["provider_id"] == "synthetic-mfa-directory"
            and ((values["subject_id"],values["role"]) == ("admin","ORGANIZER_ADMIN")
                 or self.allow_reviewer and (values["subject_id"],values["role"]) == ("other","MUFTI")
                 and values["action"] in {"READ_INDEX","SCAN_READ","READ_RECORD"})
            and values["auth_epoch"] == "epoch-1"
            and values["resource"].get("namespace") == "synthetic-a"
            and values["action"] in {"STORE_PARTITION", "SCAN_STAGE", "STORE", "READ_INDEX", "SCAN_READ",
                                     "READ_ARCHIVE", "READ_RECORD", "PLAN_CANONICAL"} - self.denied):
            return self.until
        return None


class ReviewAuthority(ArchiveReviewAuthority):
    def __init__(self):
        self.denied = set()
        self.until = timezone.now()+timedelta(minutes=10)
        self.allow_uploader = False
        self.calls = []

    def projection_epoch(self):
        return repr((sorted(self.denied), self.until.isoformat(), self.allow_uploader))

    def authorize(self, **values):
        self.calls.append(values)
        if (values["provider_id"] == "synthetic-mfa-directory"
            and ((values["subject_id"],values["role"]) == ("other","MUFTI")
                or self.allow_uploader and (values["subject_id"],values["role"]) == ("admin","ORGANIZER_ADMIN"))
            and values["auth_epoch"] == "epoch-1"
            and values["resource"].get("namespace") == "synthetic-a"
            and values["action"] in {"APPEND_REVIEW","READ_REVIEW_HISTORY"} - self.denied):
            return self.until
        return None


class NativeImageAuthority(image_projection.ImageReadAuthority):
    def __init__(self):
        self.denied=False
        self.until=timezone.now()+timedelta(minutes=10)
        self.calls=[]

    def projection_epoch(self):
        return repr((self.denied,self.until.isoformat()))

    def authorize(self, **values):
        self.calls.append(values)
        if (not self.denied and values["provider_id"]=="synthetic-mfa-directory"
            and values["subject_id"]=="admin" and values["role"]=="ORGANIZER_ADMIN"
            and values["auth_epoch"]=="epoch-1" and values["action"]=="IMAGE_READ"
            and values["resource"].get("namespace")=="synthetic-a"):
            return self.until
        return None


@override_settings(**NATIVE)
class NativeWrittenArchiveTests(NativeFixture,TransactionTestCase):
    def setUp(self):
        super().setUp()
        configure_scanner(self)
        # Allow the full seven small scans plus real MFA and DB policy rechecks.
        self.enterContext(override_settings(FATWA_UPLOAD_SCAN_POLICY=replace(self.policy,timeout_seconds=20.0)))
        self.archive_authority=Authority()
        self.enterContext(override_settings(
            FATWA_WRITTEN_ARCHIVE_PREVIEW_ENABLED=True,
            FATWA_WRITTEN_ARCHIVE_AUTHORITY=self.archive_authority,
        ))
        self.m,self.files=fixture()
        self.m["fatwas"][0]["question"][0]["text"]="<script>PRIVATE_TEST_ONLY</script>"
        self.raw=package(self.m,self.files)
    def counts(self):
        return tuple(m.objects.count() for m in (Case,AnswerRevision,CaseDecision,QuarantinedFile,ScanAttempt,UploadAdmission))
    def login(self,subject="admin"):
        client,_,_,_=self.enroll_login(subject,surface="OPERATIONS")
        page=client.get(PATH)
        self.assertEqual(page.status_code,200,page.content)
        return client,page
    def request_preview(self,client,page,raw=None):
        return client.post(PATH,{
            "csrfmiddlewaretoken":hidden(page,"csrfmiddlewaretoken"),
            "synthetic":"yes",
            "bundle":SimpleUploadedFile("sample.zip",self.raw if raw is None else raw,content_type="application/zip")
        })
    def test_native_mfa_preview_escaped_order_exact_no_writes(self):
        client,page=self.login();before=self.counts()
        response=self.request_preview(client,page)
        self.assertEqual(response.status_code,200,response.content)
        self.assertContains(response,"000001")
        self.assertContains(response,"&lt;script&gt;PRIVATE_TEST_ONLY&lt;/script&gt;")
        self.assertNotContains(response,"<script>PRIVATE_TEST_ONLY</script>")
        self.assertContains(response,'data-asset-id="A"',count=2)
        self.assertContains(response,sha256(self.raw).hexdigest())
        self.assertNotContains(response,'<img')
        self.assertNotContains(response,'href="https://')
        self.assertIn("no-store",response["Cache-Control"])
        self.assertIn("default-src 'none'",response["Content-Security-Policy"])
        self.assertEqual(self.counts(),before)
        self.assertEqual(len(self.scanner.calls),7)
    def test_no_session_no_csrf_and_default_off(self):
        anonymous=Client(enforce_csrf_checks=True,REMOTE_ADDR="127.0.0.1",HTTP_HOST="127.0.0.1")
        self.assertGreaterEqual(anonymous.get(PATH).status_code,400)
        client,page=self.login()
        self.assertEqual(client.post(PATH,{"synthetic":"yes"}).status_code,403)
        with override_settings(FATWA_WRITTEN_ARCHIVE_PREVIEW_ENABLED=False):
            self.assertEqual(client.get(PATH).status_code,404)
    def test_revocation_during_render_discards_preview(self):
        client,page=self.login();before=self.counts()
        real=archive.render
        def revoke(*args,**kwargs):
            response=real(*args,**kwargs);self.archive_authority.allowed=False;return response
        with patch.object(archive,"render",side_effect=revoke):
            response=self.request_preview(client,page)
        self.assertGreaterEqual(response.status_code,400)
        self.assertNotIn(b"PRIVATE_TEST_ONLY",response.content)
        self.assertEqual(self.counts(),before)
    def test_final_scanner_callback_revocation_discards_preview(self):
        client, page = self.login()
        before = self.counts()
        real = Receipt.pins
        middleware = session_middleware._check
        in_final = False
        in_receipt = False
        revoked = False

        def final_check(*args, **kwargs):
            nonlocal in_final
            in_final = True
            return middleware(*args, **kwargs)

        def receipt_pins(receipt):
            nonlocal in_receipt
            in_receipt = True
            try:
                return real(receipt)
            finally:
                in_receipt = False

        def spec():
            nonlocal revoked
            if in_final and in_receipt:
                revoked = True
                # Even a callback returning the admitted spec cannot leave a
                # scanner that is no longer configured at the HTTP boundary.
                settings.FATWA_UPLOAD_SCANNER = None
            return self.scanner.current

        with override_settings(FATWA_UPLOAD_SCANNER=self.scanner), \
                patch.object(session_middleware, "_check", final_check), \
                patch.object(Receipt, "pins", receipt_pins), \
                patch.object(type(self.scanner), "spec", new_callable=PropertyMock, side_effect=spec):
            response = self.request_preview(client, page)
        self.assertTrue(revoked)
        self.assertIn(response.status_code, {403, 404, 409})
        self.assertNotIn(b"PRIVATE_TEST_ONLY", response.content)
        self.assertEqual(self.counts(), before)

    def test_final_preview_authority_callback_revocation_discards_preview(self):
        client, page = self.login()
        before = self.counts()
        real = Receipt.pins
        epoch = self.archive_authority.projection_epoch
        middleware = session_middleware._check
        in_final = False
        receipt_checked = False
        revoked = False

        def final_check(*args, **kwargs):
            nonlocal in_final
            in_final = True
            return middleware(*args, **kwargs)

        def receipt_pins(receipt):
            nonlocal receipt_checked
            real(receipt)
            if in_final:
                receipt_checked = True

        def projection_epoch():
            nonlocal revoked
            value = epoch()
            if receipt_checked:
                revoked = True
                settings.FATWA_WRITTEN_ARCHIVE_AUTHORITY = None
            return value

        with override_settings(FATWA_WRITTEN_ARCHIVE_AUTHORITY=self.archive_authority), \
                patch.object(session_middleware, "_check", final_check), \
                patch.object(Receipt, "pins", receipt_pins), \
                patch.object(self.archive_authority, "projection_epoch", projection_epoch):
            response = self.request_preview(client, page)
        self.assertTrue(revoked)
        self.assertIn(response.status_code, {403, 404, 409})
        self.assertNotIn(b"PRIVATE_TEST_ONLY", response.content)
        self.assertEqual(self.counts(), before)

    def test_final_authority_callback_changes_same_scanner_spec_discards_preview(self):
        client, page = self.login()
        before = self.counts()
        real = Receipt.pins
        epoch = self.archive_authority.projection_epoch
        middleware = session_middleware._check
        in_final = False
        receipt_checked = False
        changed = False

        def final_check(*args, **kwargs):
            nonlocal in_final
            in_final = True
            return middleware(*args, **kwargs)

        def receipt_pins(receipt):
            nonlocal receipt_checked
            real(receipt)
            if in_final:
                receipt_checked = True

        def projection_epoch():
            nonlocal changed
            value = epoch()
            if receipt_checked:
                changed = True
                self.scanner.current = replace(self.scanner.current, signature_version="SYNTHETIC-next")
            return value

        with patch.object(session_middleware, "_check", final_check), \
                patch.object(Receipt, "pins", receipt_pins), \
                patch.object(self.archive_authority, "projection_epoch", projection_epoch):
            response = self.request_preview(client, page)
        self.assertTrue(changed)
        self.assertIn(response.status_code, {403, 404, 409})
        self.assertNotIn(b"PRIVATE_TEST_ONLY", response.content)
        self.assertEqual(self.counts(), before)

    def test_blocked_scan_and_malformed_zip_no_preview(self):
        client,page=self.login();before=self.counts()
        self.scanner.changes={"status":"BLOCKED"}
        response=self.request_preview(client,page)
        self.assertGreaterEqual(response.status_code,400)
        self.assertNotIn(b"PRIVATE_TEST_ONLY",response.content)
        self.assertEqual(self.counts(),before)
        self.scanner.changes={}
        self.assertGreaterEqual(self.request_preview(client,page,b"not zip").status_code,400)
    def test_missing_mfa_and_unconfigured_authority_closed(self):
        client,page=self.login()
        with override_settings(FATWA_STAFF_MFA_ENABLED=False):
            self.assertGreaterEqual(client.get(PATH).status_code,400)
        with override_settings(FATWA_WRITTEN_ARCHIVE_AUTHORITY=None):
            self.assertGreaterEqual(client.get(PATH).status_code,400)

    def enable_store(self):
        self.store_authority=StoreAuthority()
        self.enterContext(override_settings(
            FATWA_WRITTEN_ARCHIVE_STORE_ENABLED=True,
            FATWA_WRITTEN_ARCHIVE_STORE_AUTHORITY=self.store_authority,
        ))

    def store_post(self, client, page, **changes):
        values={
            "csrfmiddlewaretoken":hidden(page,"csrfmiddlewaretoken"),
            "action":"store", "synthetic":"yes", "confirm":"yes",
            "namespace":"synthetic-a", "expected_digest":sha256(self.raw).hexdigest(),
            "bundle":SimpleUploadedFile("sample.zip",self.raw,content_type="application/zip"),
        }
        return client.post(PATH,{**values,**changes})

    def partition_carrier(self):
        files = {**self.files, "sources/W.txt": b"w" * 160000}
        self.m["fatwas"][0]["answer"][0]["text"] += "x" * 17000
        self.m["fatwas"][1]["answer"][0]["text"] += "y" * 17000
        parent = package(self.m, files)
        prepared = prepare(parent=parent, expected_parent_sha256=sha256(parent).hexdigest())
        self.assertEqual(len(prepared.partition.parts), 2)
        self.assertTrue(prepared.report["parent_bytes_verified"])
        self.assertFalse(prepared.report["scanner_clearance"])
        self.assertIsNotNone(prepared.carrier)
        return prepared.partition, prepared.carrier

    def partition_post(self, client, page, raw, **changes):
        fields = {
            "csrfmiddlewaretoken": hidden(page, "csrfmiddlewaretoken"),
            "action": "store_partition", "synthetic": "yes", "confirm": "yes",
            "namespace": "synthetic-a", "expected_digest": sha256(raw).hexdigest(),
            "partition": SimpleUploadedFile("set.fatwa-parts", raw,
                                            content_type="application/octet-stream"),
            **changes,
        }
        return client.post(PATH, fields)

    @override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True)
    def test_native_mfa_partition_atomic_store_exact_replay_and_parent_unverified(self):
        self.enable_store()
        split, raw = self.partition_carrier()
        client, page = self.login()
        self.assertContains(page, 'value="store_partition"')
        before = self.counts()
        response = self.partition_post(client, page, raw)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertContains(response, 'data-partition-status="REVIEW_REQUIRED"')
        self.assertContains(response, 'data-parent-verified="false"')
        self.assertContains(response, "بصمة الأصل كما وردت من المنتج")
        self.assertNotContains(response, "PRIVATE_TEST_ONLY")
        self.assertEqual(ArchiveBatch.objects.count(), 2)
        self.assertEqual(ArchiveRecord.objects.count(), 2)
        for part, line in zip(split.parts, split.lineage["parts"], strict=True):
            stored = ArchiveBatch.objects.get(producer_batch_id=line["batch_id"])
            self.assertEqual(bytes(stored.raw), part)
            self.assertContains(response, stored.digest)
            self.assertTrue(any(call.sha256 == sha256(part).hexdigest()
                                for call in self.scanner.calls))
        self.assertEqual(self.counts(), before)
        replay = self.partition_post(client, page, raw)
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(ArchiveBatch.objects.count(), 2)
        self.assertEqual(ArchiveRecord.objects.count(), 2)
        self.assertEqual(self.counts(), before)

    @override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True)
    def test_native_mfa_scientific_companion_exact_bytes_review_only(self):
        import json
        import zipfile
        from tools.written_fatwa_preview.scientific_companion import merge
        from tools.written_fatwa_preview.bundle import read_bundle

        self.enable_store()
        parent = package(self.m, self.files)
        source_record = self.m["fatwas"][0]
        raw_companion = json.dumps({"schema": "written-fatwa-scientific-companion.v1", "fatwas": [
            {"fatwa_id": source_record["id"], "references": [
                {"id": "C-1", "quote": source_record["answer"][0]["text"],
                 "source_name": "Neutral source", "source_locator": "page 1",
                 "url": "https://example.org/reference", "source_excerpt": "Neutral supplied excerpt",
                 "verification_status": "verified"},
                {"id": "C-2", "quote": "UNMATCHABLE_REFERENCE_TEST", "source_name": "Neutral source",
                 "source_locator": None, "url": None, "source_excerpt": None,
                 "verification_status": "unverified"}]}]}, ensure_ascii=False).encode()
        merged = merge(parent=parent, expected_parent_sha256=sha256(parent).hexdigest(), companion=raw_companion,
                       expected_companion_sha256=sha256(raw_companion).hexdigest())
        self.assertEqual(merged.receipt["merged_anchored_count"], 1)
        self.assertEqual(merged.receipt["unresolved_count"], 1)
        prepared = prepare(parent=merged.raw, expected_parent_sha256=merged.receipt["merged_sha256"])
        self.assertIsNotNone(prepared.carrier)
        client, page = self.login()
        before = self.counts()
        response = self.partition_post(client, page, prepared.carrier)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertContains(response, 'data-partition-status="REVIEW_REQUIRED"')
        self.assertContains(response, 'data-parent-verified="false"')
        self.assertNotContains(response, "Neutral supplied excerpt")
        self.assertEqual(ArchiveRecord.objects.count(), len(self.m["fatwas"]))
        self.assertEqual(self.counts(), before)
        stored_parts = [bytes(ArchiveBatch.objects.get(producer_batch_id=line["batch_id"]).raw)
                        for line in prepared.partition.lineage["parts"]]
        self.assertEqual(tuple(stored_parts), prepared.partition.parts)
        all_records = []
        for raw in stored_parts:
            preview = read_bundle(raw)
            exact_source = next(s for s in preview["sources"] if s["sha256"] == sha256(raw_companion).hexdigest())
            with zipfile.ZipFile(BytesIO(raw)) as z:
                self.assertEqual(z.read(exact_source["path"]), raw_companion)
            all_records.extend(preview["records"])
        actual = next(r for r in all_records if r["id"] == source_record["id"])
        self.assertEqual(actual["citations"][-1]["id"], "C-1")
        self.assertEqual(actual["citations"][-1]["status"], "SUPPLIED_UNVERIFIED")
        self.assertNotIn("C-2", [c["id"] for c in actual["citations"]])

    @override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True)
    def test_native_mfa_youtube_index_exact_companion_review_only(self):
        import json
        import zipfile
        from tools.written_fatwa_preview.youtube_index import merge
        from tools.written_fatwa_preview.bundle import read_bundle

        self.enable_store()
        self.m["fatwas"][0]["recording"]["source"] = {"source_id": "W", "locator": "original Word paragraph"}
        parent = package(self.m, self.files)
        original_recording = read_bundle(parent)["records"][0]["recording"]
        supplied = json.dumps({"schema": "written-fatwa-youtube-index.v1", "recordings": [
            {"fatwa_id": self.m["fatwas"][0]["id"], "video_id": original_recording["video_id"],
             "start_seconds": original_recording["start_seconds"],
             "end_seconds": original_recording["start_seconds"] + 20,
             "url": original_recording["url"]}]}, ensure_ascii=False).encode()
        merged = merge(parent=parent, expected_parent_sha256=sha256(parent).hexdigest(), index=supplied,
                       expected_index_sha256=sha256(supplied).hexdigest())
        self.assertEqual(merged.receipt["matched_count"], 1)
        self.assertFalse(merged.receipt["native_end_time_bound"])
        prepared = prepare(parent=merged.raw, expected_parent_sha256=merged.receipt["merged_sha256"])
        self.assertIsNotNone(prepared.carrier)
        client, page = self.login()
        before = self.counts()
        response = self.partition_post(client, page, prepared.carrier)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertContains(response, 'data-partition-status="REVIEW_REQUIRED"')
        self.assertContains(response, 'data-parent-verified="false"')
        self.assertNotContains(response, original_recording["url"])
        self.assertEqual(ArchiveRecord.objects.count(), len(self.m["fatwas"]))
        self.assertEqual(self.counts(), before)
        stored = [bytes(ArchiveBatch.objects.get(producer_batch_id=line["batch_id"]).raw)
                  for line in prepared.partition.lineage["parts"]]
        self.assertEqual(tuple(stored), prepared.partition.parts)
        found = None
        for raw in stored:
            preview = read_bundle(raw)
            for row in preview["records"]:
                if row["id"] == self.m["fatwas"][0]["id"]:
                    actual_source = next(source for source in preview["sources"]
                                         if source["id"] == row["recording"]["source"]["source_id"])
                    with zipfile.ZipFile(BytesIO(raw)) as z:
                        self.assertEqual(z.read(actual_source["path"]), supplied)
                    self.assertEqual(actual_source["kind"], "YOUTUBE_INDEX")
                    found = row["recording"]
        self.assertIsNotNone(found)
        self.assertEqual(found["url"], original_recording["url"])
        self.assertEqual(found["start_seconds"], original_recording["start_seconds"])
        self.assertEqual(found["source"]["locator"], "/recordings/0")
        self.assertEqual(found["status"], "SUPPLIED_UNVERIFIED")
        self.assertNotIn("end_seconds", found)

    @override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True)
    def test_native_mfa_three_source_combined_companions_review_only(self):
        import json
        import zipfile
        from tools.written_fatwa_preview.prepare_three_source import prepare as prepare_all
        from tools.written_fatwa_preview.bundle import read_bundle

        self.enable_store()
        record = self.m["fatwas"][0]
        record["recording"]["source"] = {"source_id":"W","locator":"original Word paragraph"}
        record["citations"][0]["url"] = None  # Missing supplied URL must not become a link.
        citation_url = 'https://example.org/selected-reference?probe="x"&page=1'
        parent = package(self.m, self.files)
        original_recording = read_bundle(parent)["records"][0]["recording"]
        scientific = json.dumps({"schema":"written-fatwa-scientific-companion.v1","fatwas":[
            {"fatwa_id":record["id"],"references":[{"id":"C-full","quote":record["answer"][0]["text"],
             "source_name":"Neutral source","source_locator":"p. 1","url":citation_url,
             "source_excerpt":"Neutral full reference","verification_status":"verified"}]}]},ensure_ascii=False).encode()
        index = json.dumps({"schema":"written-fatwa-youtube-index.v1","recordings":[
            {"fatwa_id":record["id"],"video_id":original_recording["video_id"],
             "start_seconds":original_recording["start_seconds"],
             "end_seconds":original_recording["start_seconds"]+20,"url":original_recording["url"]}]}).encode()
        result = prepare_all(parent=parent,expected_parent_sha256=sha256(parent).hexdigest(),
                             scientific=scientific,expected_scientific_sha256=sha256(scientific).hexdigest(),
                             index=index,expected_index_sha256=sha256(index).hexdigest())
        self.assertEqual(result.receipt["scientific_anchored_count"],1)
        self.assertEqual(result.receipt["youtube_matched_count"],1)
        self.assertIsNotNone(result.prepared.carrier)
        client,page=self.login()
        before=self.counts()
        response=self.partition_post(client,page,result.prepared.carrier)
        self.assertEqual(response.status_code,200,response.content)
        self.assertContains(response,'data-partition-status="REVIEW_REQUIRED"')
        self.assertContains(response,'data-parent-verified="false"')
        self.assertNotContains(response,"Neutral full reference")
        self.assertNotContains(response,original_recording["url"])
        self.assertEqual(self.counts(),before)
        self.assertEqual(ArchiveRecord.objects.count(),len(self.m["fatwas"]))
        stored=[bytes(ArchiveBatch.objects.get(producer_batch_id=line["batch_id"]).raw)
                for line in result.prepared.partition.lineage["parts"]]
        self.assertEqual(tuple(stored),result.prepared.partition.parts)
        found=None
        for raw in stored:
            preview=read_bundle(raw)
            for row in preview["records"]:
                if row["id"]==record["id"]:
                    for expected in (scientific,index):
                        exact_source=next(source for source in preview["sources"] if source["sha256"]==sha256(expected).hexdigest())
                        with zipfile.ZipFile(BytesIO(raw)) as z:self.assertEqual(z.read(exact_source["path"]),expected)
                    found=row
        self.assertIsNotNone(found)
        self.assertEqual(found["citations"][-1]["status"],"SUPPLIED_UNVERIFIED")
        self.assertEqual(found["recording"]["status"],"SUPPLIED_UNVERIFIED")
        self.assertNotIn("end_seconds",found["recording"])
        # The selected record reviewer can see only the supplied metadata
        # already contained in the record projection, not source member bytes.
        self.store_authority.denied.update({"READ_ARCHIVE", "PLAN_CANONICAL"})
        selected = self.exact_read(client, page, "read_record", source_row_id=record["id"])
        self.assertEqual(selected.status_code, 200)
        self.assertContains(selected, 'data-recording-status="SUPPLIED_UNVERIFIED"')
        self.assertContains(selected, 'data-citation-status="SUPPLIED_UNVERIFIED"')
        self.assertContains(selected, 'data-recording-end-bound="false"')
        self.assertContains(selected, found["recording"]["source"]["locator"])
        self.assertContains(selected, found["citations"][-1]["source"]["locator"])
        self.assertContains(selected, found["recording"]["source"]["source_id"])
        self.assertContains(selected, found["citations"][-1]["source"]["source_id"])
        self.assertContains(selected, "Neutral source")
        self.assertContains(selected, "p. 1")
        from django.utils.html import escape
        self.assertContains(selected, escape(citation_url))
        self.assertContains(selected, escape(original_recording["url"]))
        # Parse actual attributes as a browser would, not merely URL text.
        from html.parser import HTMLParser
        class Anchors(HTMLParser):
            def __init__(self):
                super().__init__()
                self.external = []
            def handle_starttag(self, tag, attrs):
                if tag == "a" and not dict(attrs).get("href", "").startswith(("/", "#")):
                    self.external.append(dict(attrs))
        links = Anchors(); links.feed(selected.content.decode("utf-8"))
        self.assertEqual([link["href"] for link in links.external],
                         [original_recording["url"], citation_url])
        for link in links.external:
            self.assertEqual(set(link), {"href", "rel", "referrerpolicy"})
            self.assertEqual(set(link["rel"].split()), {"noreferrer", "noopener", "nofollow"})
            self.assertEqual(link["referrerpolicy"], "no-referrer")
            self.assertContains(selected, 'href="'+escape(link["href"])+'"')
        self.assertNotContains(selected, 'href="None"')
        self.assertNotContains(selected, "Neutral full reference")
        self.assertNotContains(selected, 'data-fatwa-id="000002"')
        self.assertNotContains(selected, "data-recording-end-seconds")
        batch = ArchiveRecord.objects.get(source_row_id=record["id"]).batch
        self.assertNotContains(selected, batch.digest)
        self.assertNotContains(selected, batch.raw_sha256)
        self.assertIn("no-store", selected["Cache-Control"])
        self.store_authority.denied.add("READ_RECORD")
        denied = self.exact_read(client, page, "read_record", source_row_id=record["id"])
        self.assertGreaterEqual(denied.status_code,400)
        for value in (original_recording["url"], citation_url,
                      "Neutral source", found["recording"]["source"]["locator"],
                      found["citations"][-1]["source"]["locator"], batch.digest):
            self.assertNotIn(value.encode(), denied.content)
            self.assertNotIn(escape(value).encode(), denied.content)
        self.store_authority.denied.remove("READ_RECORD")
        real_render = archive.render
        def revoke_after_render(*args, **kwargs):
            response = real_render(*args, **kwargs)
            self.store_authority.denied.add("READ_RECORD")
            return response
        with patch.object(archive, "render", side_effect=revoke_after_render):
            late = self.exact_read(client, page, "read_record", source_row_id=record["id"])
        self.assertGreaterEqual(late.status_code, 400)
        for value in (original_recording["url"], citation_url,
                      "Neutral source", found["recording"]["source"]["locator"],
                      found["citations"][-1]["source"]["locator"], batch.digest):
            self.assertNotIn(value.encode(), late.content)
            self.assertNotIn(escape(value).encode(), late.content)
        self.assertEqual(self.counts(), before)

    @override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True)
    def test_native_partition_exact_single_carrier_denials_without_scans_or_writes(self):
        self.enable_store()
        split, raw = self.partition_carrier()
        client, page = self.login()
        before = self.counts()
        header = archive_contract.canonical(split.lineage).encode("ascii")
        reversed_parts = (b"FATWA-PARTITION-1\n" + len(header).to_bytes(4, "big")
                          + header + b"".join(reversed(split.parts)))
        for data, changes in (
            (raw, {"expected_digest": "0" * 64}),
            (raw + b"x", {}),
            (raw[:-1], {}),
            (reversed_parts, {}),
            (raw + b"x" * (250001 - len(raw)), {}),
            (raw + b"x" * 262144, {}),
            (raw, {"confirm": "no"}),
            (raw, {"namespace": "synthetic-wrong"}),
        ):
            failure = self.partition_post(client, page, data, **changes)
            self.assertGreaterEqual(failure.status_code, 400)
        for action in ("STORE_PARTITION", "SCAN_STAGE"):
            self.store_authority.denied = {action}
            self.assertGreaterEqual(self.partition_post(client, page, raw).status_code, 400)
        self.assertEqual(len(self.scanner.calls), 0)
        self.assertFalse(ArchiveBatch.objects.exists())
        self.assertFalse(ArchiveRecord.objects.exists())
        self.assertEqual(self.counts(), before)
        self.store_authority.denied.clear()
        with override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=False):
            self.assertNotContains(client.get(PATH), 'value="store_partition"')
            self.assertGreaterEqual(self.partition_post(client, page, raw).status_code, 400)
        self.assertEqual(len(self.scanner.calls), 0)

    @override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True)
    def test_native_partition_second_scan_denial_no_partial_commit(self):
        self.enable_store()
        split, raw = self.partition_carrier()
        client, page = self.login()
        before = self.counts()
        second = sha256(split.parts[1]).hexdigest()

        def block():
            if self.scanner.calls[-1].sha256 == second:
                self.scanner.changes = {"complete": False}

        self.scanner.hook = block
        response = self.partition_post(client, page, raw)
        self.assertGreaterEqual(response.status_code, 400)
        self.assertTrue(any(call.sha256 == second for call in self.scanner.calls))
        self.assertFalse(ArchiveBatch.objects.exists())
        self.assertFalse(ArchiveRecord.objects.exists())
        self.assertEqual(self.counts(), before)

    @override_settings(FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True)
    def test_native_partition_late_store_grant_revocation_withholds_entire_receipt(self):
        self.enable_store()
        _, raw = self.partition_carrier()
        client, page = self.login()
        before = self.counts()
        real = archive.render

        def revoke(*args, **kwargs):
            response = real(*args, **kwargs)
            if args[2].get("partition_receipt") is not None:
                self.store_authority.denied.add("STORE_PARTITION")
            return response

        with patch.object(archive, "render", side_effect=revoke):
            response = self.partition_post(client, page, raw)
        self.assertGreaterEqual(response.status_code, 400)
        self.assertNotIn(b"data-partition-status", response.content)
        # The service commit is append-only; a final-render authority change
        # withholds the whole receipt but does not erase committed part bytes.
        self.assertEqual(ArchiveBatch.objects.count(), 2)
        self.assertEqual(ArchiveRecord.objects.count(), 2)
        self.assertEqual(self.counts(), before)

    def exact_read(self, client, page, action="read_batch", **changes):
        key="producer_batch_id" if action=="read_batch" else "source_row_id"
        return client.post(PATH,urlencode({
            "csrfmiddlewaretoken":hidden(page,"csrfmiddlewaretoken"),
            "action":action, "synthetic":"yes", "namespace":"synthetic-a",
            key:self.m["batch_id"] if action=="read_batch" else "000002",
            **changes,
        }),content_type="application/x-www-form-urlencoded")

    def test_staff_store_and_exact_reads_no_case_or_upload_writes(self):
        self.enable_store()
        client,page=self.login(); before=self.counts()
        self.assertContains(page,'value="store"')
        stored=self.store_post(client,page)
        self.assertEqual(stored.status_code,200,stored.content)
        batch=ArchiveBatch.objects.get()
        self.assertEqual(bytes(batch.raw),self.raw)
        self.assertEqual(ArchiveRecord.objects.count(),2)
        self.assertContains(stored,batch.digest)
        self.assertNotContains(stored,"PRIVATE_TEST_ONLY")
        result=self.exact_read(client,page)
        self.assertEqual(result.status_code,200,result.content)
        self.assertContains(result,"&lt;script&gt;PRIVATE_TEST_ONLY&lt;/script&gt;")
        self.assertContains(result,'data-fatwa-id="000002"')
        self.assertNotContains(result,"<img")
        self.assertNotContains(result,'href="https://')
        self.assertIn("no-store",result["Cache-Control"])
        record=self.exact_read(client,page,"read_record")
        self.assertEqual(record.status_code,200,record.content)
        self.assertContains(record,'data-fatwa-id="000002"')
        self.assertNotContains(record,"PRIVATE_TEST_ONLY")
        self.assertNotContains(record,'data-fatwa-id="000001"')
        self.assertNotContains(record,batch.digest)
        self.assertEqual(self.counts(),before)

    def plan_fields(self, page, row_id="000001", **changes):
        batch=ArchiveBatch.objects.get()
        record=ArchiveRecord.objects.get(source_row_id=row_id)
        return {
            "csrfmiddlewaretoken":hidden(page,"csrfmiddlewaretoken"),
            "action":"plan_record","synthetic":"yes",
            "namespace":batch.namespace,"producer_batch_id":batch.producer_batch_id,
            "raw_sha256":batch.raw_sha256,"receipt_digest":batch.digest,
            "source_row_id":record.source_row_id,"record_sha256":record.record_sha256,
            **changes,
        }

    def plan_post(self, client, page, row_id="000001", **changes):
        return client.post(PATH,urlencode(self.plan_fields(page,row_id,**changes)),
                           content_type="application/x-www-form-urlencoded")

    def test_native_exact_plan_record_read_only_hold_and_batch_forms(self):
        self.enable_store()
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        batch=ArchiveBatch.objects.get()
        row=ArchiveRecord.objects.get(source_row_id="000001")
        before=self.counts()+(ArchiveBatch.objects.count(),ArchiveRecord.objects.count(),
                              ArchiveReviewEvent.objects.count())
        batch_page=self.exact_read(client,page)
        self.assertContains(batch_page,'value="plan_record"')
        self.assertContains(batch_page,row.record_sha256)
        self.assertContains(batch_page,batch.digest)
        record=self.exact_read(client,page,"read_record")
        self.assertNotContains(record,batch.digest)  # READ_RECORD alone retains its prior scope.
        response=self.plan_post(client,batch_page)
        self.assertContains(response,"PLAN_ONLY_REVIEW_REQUIRED")
        self.assertContains(response,"HELD_FOR_MAPPING")
        self.assertContains(response,"QUESTION_NOT_LOSSLESS_SCALAR")
        self.assertContains(response,"ANSWER_NOT_LOSSLESS_SCALAR")
        self.assertContains(response,"&lt;script&gt;PRIVATE_TEST_ONLY&lt;/script&gt;")
        self.assertNotContains(response,"<script>PRIVATE_TEST_ONLY</script>")
        self.assertNotContains(response,'data-fatwa-id="000002"')
        self.assertNotContains(response,"عنوان ثان")
        self.assertNotContains(response,"<img")
        self.assertContains(response,"UNVERIFIED_NO_ATTRIBUTION_ASSIGNED")
        self.assertTrue(any(call["action"]=="PLAN_CANONICAL" and
                            call["resource"]["record_sha256"]==row.record_sha256 and
                            len(call["resource"]["plan_sha256"])==64
                            for call in self.store_authority.calls))
        self.assertIn("no-store",response["Cache-Control"])
        self.assertEqual(self.counts()+(ArchiveBatch.objects.count(),ArchiveRecord.objects.count(),
                                         ArchiveReviewEvent.objects.count()),before)

    def selected_plan_post(self, client, page, **changes):
        row=ArchiveRecord.objects.get(source_row_id="000001")
        fields={"csrfmiddlewaretoken":hidden(page,"csrfmiddlewaretoken"),
                "action":"plan_selected_record","synthetic":"yes",
                "namespace":row.namespace,"source_row_id":row.source_row_id,
                "record_sha256":row.record_sha256,**changes}
        return client.post(PATH,urlencode(fields),content_type="application/x-www-form-urlencoded")

    def test_native_record_only_plan_without_batch_disclosure(self):
        self.enable_store()
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        batch=ArchiveBatch.objects.get()
        row=ArchiveRecord.objects.get(source_row_id="000001")
        self.store_authority.denied.add("READ_ARCHIVE")
        before=self.counts()+(ArchiveBatch.objects.count(),ArchiveRecord.objects.count(),
                              ArchiveReviewEvent.objects.count())
        single=self.exact_read(client,page,"read_record",source_row_id=row.source_row_id)
        self.assertContains(single,'value="plan_selected_record"')
        self.assertContains(single,row.record_sha256)
        self.assertGreaterEqual(self.exact_read(client,page).status_code,400)
        self.store_authority.calls.clear()
        result=self.selected_plan_post(client,single)
        self.assertContains(result,"PLAN_ONLY_REVIEW_REQUIRED")
        self.assertContains(result,"HELD_FOR_MAPPING")
        self.assertContains(result,"&lt;script&gt;PRIVATE_TEST_ONLY&lt;/script&gt;")
        self.assertNotContains(result,"<script>PRIVATE_TEST_ONLY</script>")
        self.assertContains(result,"UNVERIFIED_NO_ATTRIBUTION_ASSIGNED")
        for response in (single,result):
            for value in (batch.producer_batch_id,batch.raw_sha256,batch.digest,
                          batch.manifest_sha256,'data-fatwa-id="000002"',"عنوان ثان"):
                self.assertNotContains(response,value)
        self.assertIn("no-store",result["Cache-Control"])
        self.assertNotIn("READ_ARCHIVE",{call["action"] for call in self.store_authority.calls})
        grants=[call["resource"] for call in self.store_authority.calls if call["action"]=="PLAN_CANONICAL"]
        self.assertTrue(grants)
        for grant in grants:
            self.assertEqual(grant["receipt_digest"],batch.digest)
            self.assertEqual(grant["raw_sha256"],batch.raw_sha256)
            self.assertEqual(grant["record_sha256"],row.record_sha256)
            self.assertContains(result,grant["plan_sha256"])
        self.assertEqual(self.counts()+(ArchiveBatch.objects.count(),ArchiveRecord.objects.count(),
                              ArchiveReviewEvent.objects.count()),before)

    def test_native_record_only_plan_exact_pins_grants_and_late_revocation(self):
        self.enable_store()
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        before=self.counts()
        self.store_authority.denied.add("READ_ARCHIVE")
        for changes in ({"record_sha256":"f"*64},{"source_row_id":"000002"},
                        {"namespace":"wrong"},{"receipt_digest":"f"*64},
                        {"csrfmiddlewaretoken":"bad"},{"synthetic":"no"}):
            with self.subTest(changes=changes):
                response=self.selected_plan_post(client,page,**changes)
                self.assertGreaterEqual(response.status_code,400)
                self.assertNotIn(b"PRIVATE_TEST_ONLY",response.content)
        for grant in ("READ_INDEX","SCAN_READ","READ_RECORD","PLAN_CANONICAL"):
            self.store_authority.denied={"READ_ARCHIVE",grant}
            response=self.selected_plan_post(client,page)
            self.assertGreaterEqual(response.status_code,400)
            self.assertNotIn(b"PRIVATE_TEST_ONLY",response.content)
        self.store_authority.denied={"READ_ARCHIVE"}
        self.assertEqual(self.selected_plan_post(client,page).status_code,200)
        self.late_use_revocation(
            lambda:self.selected_plan_post(client,page),
            lambda:self.store_authority.denied.add("PLAN_CANONICAL"),
            b"PRIVATE_TEST_ONLY","text/html",
        )
        self.assertEqual(self.counts(),before)

    def test_native_plan_rejects_wrong_pins_fields_and_independent_grants(self):
        self.enable_store()
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        before=self.counts()
        for changes in ({"record_sha256":"f"*64},{"raw_sha256":"f"*64},
                        {"receipt_digest":"f"*64},{"producer_batch_id":"wrong"},
                        {"source_row_id":"000002"},{"namespace":"wrong"},{"subject_id":"admin"},
                        {"synthetic":"no"},{"csrfmiddlewaretoken":"bad"}):
            with self.subTest(changes=changes):
                response=self.plan_post(client,page,**changes)
                self.assertGreaterEqual(response.status_code,400)
                self.assertNotIn(b"PRIVATE_TEST_ONLY",response.content)
        fields=list(self.plan_fields(page).items())+[("record_sha256","f"*64)]
        self.assertGreaterEqual(client.post(PATH,urlencode(fields),
                        content_type="application/x-www-form-urlencoded").status_code,400)
        for grant in ("READ_INDEX","SCAN_READ","READ_RECORD","PLAN_CANONICAL"):
            self.store_authority.denied={grant}
            response=self.plan_post(client,page)
            self.assertGreaterEqual(response.status_code,400)
            self.assertNotIn(b"PRIVATE_TEST_ONLY",response.content)
        self.store_authority.denied.clear()
        self.assertEqual(self.plan_post(client,page).status_code,200)
        self.assertEqual(self.counts(),before)

    def test_native_scalar_fit_is_not_import_or_scientific_approval(self):
        # Keep a supplied source and exact text; remove only the unused first
        # image from the synthetic fixture (the second record still uses B).
        record=self.m["fatwas"][0]
        record["question"]=record["question"][:1]
        record["answer"]=record["answer"][:1]
        self.m["assets"]=[asset for asset in self.m["assets"] if asset["id"]!="A"]
        del self.files["assets/A.png"]
        self.raw=package(self.m,self.files)
        self.enable_store()
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        before=self.counts()
        response=self.plan_post(client,page)
        self.assertContains(response,"TEXT_FIT_ONLY")
        self.assertNotContains(response,"HELD_FOR_MAPPING")
        self.assertContains(response,"PLAN_ONLY_REVIEW_REQUIRED")
        self.assertContains(response,"UNVERIFIED_NO_ATTRIBUTION_ASSIGNED")
        self.assertContains(response,"NOT_AVAILABLE")
        self.assertNotContains(response,'data-fatwa-id="000002"')
        self.assertEqual(self.counts(),before)

    def test_native_plan_discarded_if_final_session_use_revokes_plan_grant(self):
        self.enable_store()
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        before=self.counts()
        self.late_use_revocation(
            lambda:self.plan_post(client,page),
            lambda:self.store_authority.denied.add("PLAN_CANONICAL"),
            b"PRIVATE_TEST_ONLY","text/html",
        )
        self.assertEqual(self.counts(),before)

    def test_store_requires_confirm_exact_digest_csrf_and_independent_grants(self):
        self.enable_store()
        client,page=self.login()
        for changes in ({"expected_digest":"f"*64},{"confirm":"no"},{"namespace":"wrong"},
                        {"csrfmiddlewaretoken":"bad"},{"subject_id":"admin"}):
            self.assertGreaterEqual(self.store_post(client,page,**changes).status_code,400)
        self.store_authority.denied.add("SCAN_STAGE")
        self.assertGreaterEqual(self.store_post(client,page).status_code,400)
        self.assertEqual(self.scanner.calls,[])
        self.store_authority.denied={"STORE"}
        self.assertGreaterEqual(self.store_post(client,page).status_code,400)
        self.assertEqual(ArchiveBatch.objects.count(),0)
        self.assertEqual(ArchiveRecord.objects.count(),0)
        self.store_authority.denied.clear()
        with override_settings(FATWA_WRITTEN_ARCHIVE_STORE_ENABLED=False):
            self.assertGreaterEqual(self.store_post(client,page).status_code,400)
        self.assertEqual(ArchiveBatch.objects.count(),0)

    def test_read_scopes_separate_and_revocation_after_render_denies_projection(self):
        self.enable_store()
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        self.store_authority.denied={"READ_ARCHIVE"}
        refused=self.exact_read(client,page)
        self.assertGreaterEqual(refused.status_code,400)
        self.assertNotContains(refused,"PRIVATE_TEST_ONLY",status_code=refused.status_code)
        self.assertEqual(self.exact_read(client,page,"read_record").status_code,200)
        self.store_authority.denied={"READ_RECORD"}
        self.assertGreaterEqual(self.exact_read(client,page,"read_record").status_code,400)
        self.store_authority.denied={"SCAN_READ"}
        self.assertGreaterEqual(self.exact_read(client,page).status_code,400)
        self.store_authority.denied.clear()
        real=archive.render
        def revoke(*args,**kwargs):
            response=real(*args,**kwargs)
            self.store_authority.denied.add("READ_ARCHIVE")
            return response
        with patch.object(archive,"render",side_effect=revoke):
            response=self.exact_read(client,page)
        self.assertGreaterEqual(response.status_code,400)
        self.assertNotIn(b"PRIVATE_TEST_ONLY",response.content)

    def test_store_revoked_before_commit_rolls_back_all_rows(self):
        self.enable_store()
        client,page=self.login()
        real=store_services._verify
        def revoke(*args,**kwargs):
            real(*args,**kwargs)
            self.store_authority.denied.add("STORE")
        with patch.object(store_services,"_verify",side_effect=revoke):
            response=self.store_post(client,page)
        self.assertGreaterEqual(response.status_code,400)
        self.assertEqual(ArchiveBatch.objects.count(),0)
        self.assertEqual(ArchiveRecord.objects.count(),0)

    def enable_review(self):
        self.enable_store()
        self.archive_authority.allow_reviewer=True
        self.store_authority.allow_reviewer=True
        self.review_authority=ReviewAuthority()
        self.enterContext(override_settings(
            FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED=True,
            FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY=self.review_authority,
        ))
        admin,admin_page=self.login()
        staged=self.store_post(admin,admin_page)
        self.assertEqual(staged.status_code,200,staged.content)
        batch=ArchiveBatch.objects.get()
        row=ArchiveRecord.objects.get(batch=batch,source_row_id="000001")
        self.review_exact=dict(namespace="synthetic-a",producer_batch_id=batch.producer_batch_id,
                               source_row_id=row.source_row_id,receipt_digest=batch.digest,
                               record_sha256=row.record_sha256)
        reviewer,reviewer_page=self.login("other")
        return admin,admin_page,reviewer,reviewer_page

    def review_post(self, client, page, action="append_review", **changes):
        fields={"csrfmiddlewaretoken":hidden(page,"csrfmiddlewaretoken"),"action":action,
                "synthetic":"yes",**self.review_exact}
        if action=="append_review":
            fields.update(previous_digest="",kind="TECHNICAL",finding="ISSUE_NOTED",confirm="yes")
        return client.post(PATH,urlencode({**fields,**changes}),
                           content_type="application/x-www-form-urlencoded")

    def test_native_review_history_and_append_exact_independent_mfa_actor(self):
        _,_,reviewer,page=self.enable_review()
        before=self.counts()
        self.assertContains(page,'value="append_review"')
        initial=self.review_post(reviewer,page,"read_history")
        self.assertEqual(initial.status_code,200,initial.content)
        self.assertContains(initial,"REVIEW_REQUIRED")
        self.assertEqual(ArchiveReviewEvent.objects.count(),0)
        first=self.review_post(reviewer,initial)
        self.assertEqual(first.status_code,200,first.content)
        one=ArchiveReviewEvent.objects.get()
        self.assertEqual(one.subject_id,"other")
        self.assertEqual(one.role,"MUFTI")
        self.assertEqual(one.sequence,1)
        self.assertContains(first,one.digest)
        second=self.review_post(reviewer,page,previous_digest=one.digest,kind="EDITORIAL",finding="NO_ISSUE_NOTED")
        self.assertEqual(second.status_code,200,second.content)
        two=ArchiveReviewEvent.objects.get(sequence=2)
        history=self.review_post(reviewer,page,"read_history")
        self.assertEqual(history.status_code,200,history.content)
        self.assertContains(history,one.digest)
        self.assertContains(history,two.digest)
        self.assertContains(history,"NO_ISSUE_NOTED")
        self.assertNotContains(history,"PRIVATE_TEST_ONLY")
        self.assertNotContains(history,'data-fatwa-id="000002"')
        self.assertNotContains(history,"<img")
        self.assertIn("no-store",history["Cache-Control"])
        self.assertEqual(self.counts(),before)

    def test_native_review_rejects_wrong_pins_self_review_and_independent_grants(self):
        admin,admin_page,reviewer,page=self.enable_review()
        for changes in ({"receipt_digest":"a"*64},{"record_sha256":"b"*64},{"previous_digest":"c"*64},
                        {"kind":"SCHOLARLY"},{"finding":"APPROVED"},{"confirm":"no"},
                        {"subject_id":"admin"},{"csrfmiddlewaretoken":"bad"}):
            self.assertGreaterEqual(self.review_post(reviewer,page,**changes).status_code,400)
        self.review_authority.allow_uploader=True
        self.assertGreaterEqual(self.review_post(admin,admin_page).status_code,400)
        self.review_authority.denied={"APPEND_REVIEW"}
        self.assertGreaterEqual(self.review_post(reviewer,page).status_code,400)
        self.assertEqual(self.review_post(reviewer,page,"read_history").status_code,200)
        self.review_authority.denied.clear()
        self.store_authority.denied={"READ_RECORD"}
        self.assertGreaterEqual(self.review_post(reviewer,page).status_code,400)
        self.store_authority.denied.clear()
        with override_settings(FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED=False):
            self.assertGreaterEqual(self.review_post(reviewer,page).status_code,400)
        self.assertEqual(ArchiveReviewEvent.objects.count(),0)
        self.review_authority.denied={"READ_REVIEW_HISTORY"}
        self.assertGreaterEqual(self.review_post(reviewer,page,"read_history").status_code,400)
        self.assertEqual(self.review_post(reviewer,page).status_code,200)
        self.assertGreaterEqual(self.review_post(reviewer,page).status_code,400)
        self.assertEqual(ArchiveReviewEvent.objects.count(),1)

    def test_native_review_revocation_before_commit_and_after_render(self):
        _,_,reviewer,page=self.enable_review()
        original=ArchiveReviewEvent.save
        def revoke_before_commit(event,*args,**kwargs):
            original(event,*args,**kwargs)
            self.review_authority.denied.add("APPEND_REVIEW")
        with patch.object(ArchiveReviewEvent,"save",revoke_before_commit):
            response=self.review_post(reviewer,page)
        self.assertGreaterEqual(response.status_code,400)
        self.assertEqual(ArchiveReviewEvent.objects.count(),0)
        self.review_authority.denied.clear()
        self.assertEqual(self.review_post(reviewer,page).status_code,200)
        event=ArchiveReviewEvent.objects.get()
        real=archive.render
        def revoke_after_render(*args,**kwargs):
            response=real(*args,**kwargs)
            self.review_authority.denied.add("READ_REVIEW_HISTORY")
            return response
        with patch.object(archive,"render",side_effect=revoke_after_render):
            response=self.review_post(reviewer,page,"read_history")
        self.assertGreaterEqual(response.status_code,400)
        self.assertNotIn(event.digest.encode(),response.content)
        self.assertEqual(ArchiveReviewEvent.objects.count(),1)

    def selected_review_post(self, client, page, action="read_selected_history", **changes):
        fields={"csrfmiddlewaretoken":hidden(page,"csrfmiddlewaretoken"),"action":action,
                "synthetic":"yes",**{key:self.review_exact[key]
                    for key in ("namespace","source_row_id","record_sha256")}}
        if action=="append_selected_review":
            fields.update(previous_digest="",kind="TECHNICAL",finding="ISSUE_NOTED",confirm="yes")
        return client.post(PATH,urlencode({**fields,**changes}),
                           content_type="application/x-www-form-urlencoded")

    def test_native_record_only_review_history_and_append_no_parent_disclosure(self):
        _,_,reviewer,page=self.enable_review()
        batch=ArchiveBatch.objects.get()
        row=ArchiveRecord.objects.get(source_row_id="000001")
        self.store_authority.denied.add("READ_ARCHIVE")
        before=self.counts()
        single=self.exact_read(reviewer,page,"read_record",source_row_id=row.source_row_id)
        self.assertContains(single,'value="read_selected_history"')
        self.assertNotContains(single,batch.digest)
        self.assertGreaterEqual(self.exact_read(reviewer,page).status_code,400)
        self.store_authority.calls.clear()
        self.assertContains(self.selected_review_post(reviewer,single),"REVIEW_REQUIRED")
        first=self.selected_review_post(reviewer,single,"append_selected_review")
        event=ArchiveReviewEvent.objects.get()
        self.assertContains(first,event.digest)
        self.assertContains(first,'value="append_selected_review"')
        self.assertEqual(event.subject_id,"other")
        self.assertEqual(event.record_id,row.pk)
        self.assertGreaterEqual(self.selected_review_post(reviewer,single,"append_selected_review").status_code,400)
        second=self.selected_review_post(reviewer,first,"append_selected_review",
                    previous_digest=event.digest,kind="EDITORIAL",finding="NO_ISSUE_NOTED")
        self.assertContains(second,"NO_ISSUE_NOTED")
        history=self.selected_review_post(reviewer,second)
        self.assertContains(history,event.digest)
        self.assertContains(history,ArchiveReviewEvent.objects.get(sequence=2).digest)
        for response in (first,second,history):
            for value in (batch.producer_batch_id,batch.raw_sha256,batch.manifest_sha256,batch.digest,
                          str(batch.pk),str(row.pk),'data-fatwa-id="000002"',"PRIVATE_TEST_ONLY",
                          "synthetic-mfa-directory","epoch-1","<bdi>other</bdi>"):
                self.assertNotContains(response,value)
            self.assertIn("no-store",response["Cache-Control"])
        self.assertNotIn("READ_ARCHIVE",{call["action"] for call in self.store_authority.calls})
        grants=[call["resource"] for call in self.review_authority.calls
                    if call["action"] in {"APPEND_REVIEW","READ_REVIEW_HISTORY"}]
        self.assertTrue(grants)
        for grant in grants:
            self.assertEqual(grant["receipt_digest"],batch.digest)
            self.assertEqual(grant["record_sha256"],row.record_sha256)
            self.assertEqual(grant["record_id"],str(row.pk))
        self.assertEqual(self.counts(),before)

    def test_native_record_only_review_independent_grants_stale_and_final_checks(self):
        admin,admin_page,reviewer,page=self.enable_review()
        before=self.counts()
        for changes in ({"record_sha256":"f"*64},{"source_row_id":"000002"},
                        {"namespace":"wrong"},{"receipt_digest":"f"*64},
                        {"csrfmiddlewaretoken":"bad"},{"synthetic":"no"},
                        {"kind":"SCHOLARLY"},{"finding":"APPROVED"},{"confirm":"no"}):
            with self.subTest(changes=changes):
                response=self.selected_review_post(reviewer,page,"append_selected_review",**changes)
                self.assertGreaterEqual(response.status_code,400)
                self.assertNotIn(b"ISSUE_NOTED",response.content)
        self.review_authority.allow_uploader=True
        self.assertGreaterEqual(self.selected_review_post(admin,admin_page,"append_selected_review").status_code,400)
        for grant in ("READ_INDEX","SCAN_READ","READ_RECORD"):
            self.store_authority.denied={grant}
            self.assertGreaterEqual(self.selected_review_post(reviewer,page).status_code,400)
            self.assertGreaterEqual(self.selected_review_post(reviewer,page,"append_selected_review").status_code,400)
        self.store_authority.denied={"READ_ARCHIVE"}
        self.review_authority.denied={"APPEND_REVIEW"}
        self.assertEqual(self.selected_review_post(reviewer,page).status_code,200)
        self.assertGreaterEqual(self.selected_review_post(reviewer,page,"append_selected_review").status_code,400)
        self.assertEqual(ArchiveReviewEvent.objects.count(),0)
        self.review_authority.denied.clear()
        original=ArchiveReviewEvent.save
        def revoke(event,*args,**kwargs):
            original(event,*args,**kwargs)
            self.review_authority.denied.add("APPEND_REVIEW")
        with patch.object(ArchiveReviewEvent,"save",revoke):
            self.assertGreaterEqual(self.selected_review_post(reviewer,page,"append_selected_review").status_code,400)
        self.assertEqual(ArchiveReviewEvent.objects.count(),0)
        self.review_authority.denied.clear()
        self.assertEqual(self.selected_review_post(reviewer,page,"append_selected_review").status_code,200)
        event=ArchiveReviewEvent.objects.get()
        self.review_authority.denied={"READ_REVIEW_HISTORY"}
        self.assertGreaterEqual(self.selected_review_post(reviewer,page).status_code,400)
        self.review_authority.denied.clear()
        real=archive.render
        def render_revoke(*args,**kwargs):
            result=real(*args,**kwargs)
            self.review_authority.denied.add("READ_REVIEW_HISTORY")
            return result
        with patch.object(archive,"render",side_effect=render_revoke):
            response=self.selected_review_post(reviewer,page)
        self.assertGreaterEqual(response.status_code,400)
        self.assertNotIn(event.digest.encode(),response.content)
        self.review_authority.denied.clear()
        self.late_use_revocation(
            lambda:self.selected_review_post(reviewer,page),
            lambda:self.review_authority.denied.add("READ_REVIEW_HISTORY"),
            event.digest.encode(),"text/html",expected_subject="other",
        )
        self.assertEqual(self.counts(),before)
        self.assertEqual(ArchiveReviewEvent.objects.count(),1)

    def enable_images(self):
        self.enable_store()
        self.image_authority=NativeImageAuthority()
        self.enterContext(override_settings(
            FATWA_WRITTEN_ARCHIVE_IMAGE_ENABLED=True,
            FATWA_WRITTEN_ARCHIVE_IMAGE_AUTHORITY=self.image_authority,
        ))
        buffer=BytesIO()
        metadata=PngImagePlugin.PngInfo()
        metadata.add_text("fixture-secret","PRIVATE_IMAGE_METADATA")
        Image.new("RGB",(5,3),"red").save(buffer,format="PNG",pnginfo=metadata)
        self.files["assets/A.png"]=buffer.getvalue()
        self.raw=package(self.m,self.files)
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        batch=ArchiveBatch.objects.get()
        row=ArchiveRecord.objects.get(batch=batch,source_row_id="000001")
        self.image_exact=dict(namespace="synthetic-a",producer_batch_id=batch.producer_batch_id,
            raw_sha256=batch.raw_sha256,receipt_digest=batch.digest,source_row_id=row.source_row_id,
            record_sha256=row.record_sha256,section="question",block_id="q2",asset_id="A",
            asset_sha256=sha256(self.files["assets/A.png"]).hexdigest())
        return client,page

    def image_post(self, client, page, **changes):
        values={"csrfmiddlewaretoken":hidden(page,"csrfmiddlewaretoken"),
                "action":"view_image","synthetic":"yes",**self.image_exact}
        return client.post(PATH,urlencode({**values,**changes}),
                           content_type="application/x-www-form-urlencoded")

    def record_image_post(self, client, page, **changes):
        keys = {"namespace", "source_row_id", "record_sha256", "section", "block_id", "asset_id"}
        values = {"csrfmiddlewaretoken": hidden(page,"csrfmiddlewaretoken"),
                  "action":"view_record_image", "synthetic":"yes",
                  **{k: self.image_exact[k] for k in keys}}
        return client.post(PATH, urlencode({**values, **changes}),
                           content_type="application/x-www-form-urlencoded")

    def test_record_image_access_without_batch_disclosure(self):
        client,page=self.enable_images()
        self.store_authority.denied.add("READ_ARCHIVE")
        before=self.counts()
        single=self.exact_read(client,page,"read_record",source_row_id="000001")
        self.assertEqual(single.status_code,200,single.content)
        self.assertContains(single,'value="view_record_image"')
        self.assertContains(single,self.image_exact["record_sha256"])
        for key in ("producer_batch_id","receipt_digest","raw_sha256","asset_sha256"):
            self.assertNotContains(single,self.image_exact[key])
        self.assertNotContains(single,'data-fatwa-id="000002"')
        self.assertGreaterEqual(self.exact_read(client,page).status_code,400)
        self.store_authority.calls.clear()
        response=self.record_image_post(client,single)
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(response["Content-Type"],"image/png")
        self.assertIn("no-store",response["Cache-Control"])
        self.assertNotEqual(response.content,self.files["assets/A.png"])
        self.assertNotIn(b"PRIVATE_IMAGE_METADATA",response.content)
        self.assertNotIn("READ_ARCHIVE",{call["action"] for call in self.store_authority.calls})
        self.assertEqual(self.image_authority.calls[-1]["resource"]["asset_sha256"],self.image_exact["asset_sha256"])
        with Image.open(BytesIO(response.content)) as im:
            self.assertEqual(im.info,{})
            self.assertEqual(im.size,(5,3))
        self.assertEqual(self.counts(),before)
        self.assertEqual(ArchiveBatch.objects.count(),1)
        self.assertEqual(ArchiveRecord.objects.count(),2)
        self.assertEqual(ArchiveReviewEvent.objects.count(),0)

    def test_record_image_denies_wrong_pins_and_independent_grants(self):
        client,page=self.enable_images()
        for changes in ({"record_sha256":"0"*64}, {"asset_id":"unknown"},
                        {"source_row_id":"000002"}, {"section":"answer"},
                        {"block_id":"q1"}, {"receipt_digest":"0"*64}):
            response=self.record_image_post(client,page,**changes)
            self.assertGreaterEqual(response.status_code,400)
            self.assertNotEqual(response["Content-Type"],"image/png")
        self.store_authority.denied.add("READ_RECORD")
        self.assertGreaterEqual(self.record_image_post(client,page).status_code,400)
        self.store_authority.denied.clear()
        self.image_authority.denied=True
        self.assertGreaterEqual(self.record_image_post(client,page).status_code,400)
        self.image_authority.denied=False
        self.assertGreaterEqual(self.record_image_post(client,page,csrfmiddlewaretoken="bad").status_code,400)
        self.assertEqual(self.record_image_post(client,page).status_code,200)

    def test_native_exact_image_post_derivative_no_original_or_domain_write(self):
        client,page=self.enable_images()
        before=self.counts()
        batch=self.exact_read(client,page)
        self.assertEqual(batch.status_code,200,batch.content)
        self.assertContains(batch,'value="view_image"')
        self.assertContains(batch,self.image_exact["asset_sha256"])
        self.assertNotContains(batch,"data:image")
        self.assertNotContains(batch,"PRIVATE_IMAGE_METADATA")
        preview=self.request_preview(client,page)
        self.assertNotContains(preview,'value="view_image"')
        response=self.image_post(client,batch)
        self.assertEqual(response.status_code,200,response.content)
        self.assertEqual(response["Content-Type"],"image/png")
        self.assertIn("no-store",response["Cache-Control"])
        self.assertIn("default-src 'none'",response["Content-Security-Policy"])
        self.assertEqual(response["X-Content-Type-Options"],"nosniff")
        self.assertIn(response["Referrer-Policy"],{"no-referrer","same-origin"})
        self.assertEqual(response["Cross-Origin-Resource-Policy"],"same-origin")
        self.assertNotEqual(response.content,self.files["assets/A.png"])
        self.assertNotIn(b"PRIVATE_IMAGE_METADATA",response.content)
        with Image.open(BytesIO(response.content)) as im:
            self.assertEqual(im.format,"PNG")
            self.assertEqual(im.size,(5,3))
            self.assertEqual(im.info,{})
        self.assertEqual(self.counts(),before)
        self.assertEqual(ArchiveBatch.objects.count(),1)
        self.assertEqual(ArchiveRecord.objects.count(),2)
        self.assertEqual(ArchiveReviewEvent.objects.count(),0)

    def test_native_image_wrong_placement_identity_and_independent_grants_denied(self):
        client,page=self.enable_images()
        for changes in ({"block_id":"q1"},{"section":"answer"},{"asset_id":"B"},
                        {"record_sha256":"a"*64},{"raw_sha256":"b"*64},
                        {"asset_sha256":"c"*64},{"subject_id":"admin"}):
            response=self.image_post(client,page,**changes)
            self.assertGreaterEqual(response.status_code,400)
            self.assertNotEqual(response["Content-Type"],"image/png")
        self.image_authority.denied=True
        self.assertGreaterEqual(self.image_post(client,page).status_code,400)
        self.image_authority.denied=False
        self.store_authority.denied={"READ_RECORD"}
        self.assertGreaterEqual(self.image_post(client,page).status_code,400)
        self.store_authority.denied.clear()
        with override_settings(FATWA_WRITTEN_ARCHIVE_IMAGE_ENABLED=False):
            self.assertGreaterEqual(self.image_post(client,page).status_code,400)
        self.scanner.changes={"complete":False}
        self.assertGreaterEqual(self.image_post(client,page).status_code,400)

    def test_native_image_csrf_and_revocation_after_response_creation(self):
        client,page=self.enable_images()
        self.assertEqual(self.image_post(client,page,csrfmiddlewaretoken="bad").status_code,403)
        anonymous=Client(enforce_csrf_checks=True,REMOTE_ADDR="127.0.0.1",HTTP_HOST="127.0.0.1")
        self.assertGreaterEqual(self.image_post(anonymous,page).status_code,400)
        actual=archive._image_response
        def revoke_after_response(*args,**kwargs):
            response=actual(*args,**kwargs)
            self.image_authority.denied=True
            return response
        with patch.object(archive,"_image_response",side_effect=revoke_after_response):
            response=self.image_post(client,page)
        self.assertGreaterEqual(response.status_code,400)
        self.assertNotEqual(response["Content-Type"],"image/png")
        self.assertNotIn(b"\x89PNG",response.content)

    def late_use_revocation(self, post, revoke, expected_marker, expected_type, *, expected_subject="admin"):
        """Exercise actual middleware: revoke a domain grant inside its final USE callback."""
        original=session_middleware._check
        observed=[]
        def final_boundary(lease, response):
            self.assertEqual(response.status_code,200,response.content)
            self.assertTrue(response["Content-Type"].startswith(expected_type))
            self.assertIn(expected_marker,response.content)
            self.assertTrue(any(code=="written_archive_response_unavailable"
                                for _,_,code in lease.final_guards))
            old_hook=self.session_authority.hook
            def late_use(values):
                if values["action"]=="USE" and values["resource"]["surface"]=="OPERATIONS":
                    observed.append(values["subject_id"])
                    revoke()
            self.session_authority.hook=late_use
            try:
                return original(lease,response)
            finally:
                self.session_authority.hook=old_hook
        with patch.object(session_middleware,"_check",side_effect=final_boundary):
            denied=post()
        self.assertIn(expected_subject,observed)
        self.assertEqual(denied.status_code,404,denied.content)
        self.assertJSONEqual(denied.content,{"error":"written_archive_response_unavailable"})
        self.assertNotIn(expected_marker,denied.content)
        self.assertIn("no-store",denied["Cache-Control"])

    def test_native_batch_discarded_if_final_session_use_callback_revokes_read_archive(self):
        self.enable_store()
        client,page=self.login()
        self.assertEqual(self.store_post(client,page).status_code,200)
        before=self.counts()
        self.late_use_revocation(
            lambda:self.exact_read(client,page),
            lambda:self.store_authority.denied.add("READ_ARCHIVE"),
            b"PRIVATE_TEST_ONLY","text/html",
        )
        self.assertEqual(self.counts(),before)

    def test_native_record_image_discarded_if_final_session_use_callback_revokes_image_read(self):
        client,page=self.enable_images()
        self.store_authority.denied.add("READ_ARCHIVE")
        before=self.counts()
        self.late_use_revocation(
            lambda:self.record_image_post(client,page),
            lambda:setattr(self.image_authority,"denied",True),
            bytes.fromhex("89504e470d0a1a0a"),"image/png",
        )
        self.assertEqual(self.counts(),before)

    def test_native_image_discarded_if_final_session_use_callback_revokes_image_read(self):
        client,page=self.enable_images()
        before=self.counts()
        self.late_use_revocation(
            lambda:self.image_post(client,page),
            lambda:setattr(self.image_authority,"denied",True),
            bytes.fromhex("89504e470d0a1a0a"),"image/png",
        )
        self.assertEqual(self.counts(),before)

"""Native protected preview evidence, synthetic files only; no durable archive writes."""
from datetime import timedelta
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from apps.casework.models import Case, AnswerRevision, CaseDecision
from apps.staff_mfa.native_test_support import NativeFixture, NATIVE
from apps.upload_security.models import QuarantinedFile, ScanAttempt, UploadAdmission
from apps.upload_security.test_support import configure_scanner
from tests.casework.test_http import hidden
from tools.written_fatwa_preview.test_bundle import fixture, package
from . import written_archive as archive

PATH="/casework/operations/written-archive/"


class Authority(archive.ArchiveAuthority):
    def __init__(self):
        self.allowed=True
        self.until=timezone.now()+timedelta(minutes=10)
        self.calls=[]
    def projection_epoch(self):
        return repr((self.allowed,self.until.isoformat()))
    def authorize(self, **values):
        self.calls.append(values)
        if (self.allowed and values["subject_id"]=="admin"
            and values["role"]=="ORGANIZER_ADMIN" and values["auth_epoch"]=="epoch-1"
            and values["action"] in {"OPEN","SCAN","PREVIEW"}):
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
    def login(self):
        client,_,_,_=self.enroll_login("admin",surface="OPERATIONS")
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

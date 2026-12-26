"""V11 one-step requester replies, safe retry and canonical Mufti handoff."""

import re
import tempfile
from datetime import datetime, timezone
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.template.loader import render_to_string
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from apps.case_attachments import services as attachments
from apps.case_attachments.models import CaseAttachment
from apps.casework import services as cases
from apps.casework.models import Case, CaseEvidence
from apps.casework_web import requester_workspace
from apps.private_media.filesystem import FileSystemStorage
from apps.team_workspace.presentation import read_workspace_case
from tests.casework.test_http import hidden, post

from . import notices, services
from .test_support import PORTAL_SETTINGS, PortalFixture

URL = "/casework/status/"
FILE = dict(raw=b"synthetic clarification file", filename="reply.txt", media_type="text/plain")


@override_settings(**PORTAL_SETTINGS)
class ReplyServiceTests(PortalFixture, TransactionTestCase):
    def clarify(self):
        cases.request_clarification(
            **self.staff(),
            text="وضح المسألة بملف",
            expected_revision=1,
            expected_evidence_version=1,
        )

    def submit(self, **changes):
        args = dict(
            token=self.a["token"],
            text="  رد حرفي\nمع سطر ثان  ",
            expected_revision=2,
            attachment=FILE,
            synthetic_fixtures_only=True,
        )
        return services.submit_reply(**{**args, **changes})

    def test_one_step_reply_file_under_external_lock_reaches_existing_mufti_workspace(self):
        self.clarify()
        with tempfile.TemporaryDirectory(prefix="v11-reply-") as root:
            storage = FileSystemStorage(root, synthetic_fixtures_only=True)
            with override_settings(FATWA_PRIVATE_MEDIA_STORAGE=storage):
                saved = self.submit()
                self.assertEqual((saved["revision"], saved["evidence_version"]), (4, 3))
                self.assertEqual(saved["status"], "UNDER_REVIEW")
                row = CaseAttachment.objects.get()
                self.assertEqual(row.storage_backend, "private-filesystem-v1")
                self.assertIsNone(row.original)
                self.assertEqual(
                    attachments.staff_read(**self.staff(), attachment_id=str(row.pk))["raw"],
                    FILE["raw"],
                )
                staff = read_workspace_case(**self.staff())
                self.assertEqual(staff["case_id"], self.a["case_id"])
                self.assertEqual(staff["followups"][0]["text"], "  رد حرفي\nمع سطر ثان  ")
                result = services.snapshot(token=self.a["token"], synthetic_fixtures_only=True)
                journey = services.journey(result)
                self.assertEqual(
                    [r["kind"] for r in journey["timeline"]],
                    ["question", "clarification", "followup", "attachment"],
                )
                self.assertEqual(journey["timeline"][-1]["attachment_id"], str(row.pk))
        self.assertEqual(Case.objects.count(), 1)
        self.assertEqual(CaseEvidence.objects.count(), 3)

    def test_storage_failure_rolls_back_reply_evidence_and_pending_clarification(self):
        self.clarify()
        with tempfile.TemporaryDirectory(prefix="v11-failed-reply-") as root:
            storage = FileSystemStorage(root, synthetic_fixtures_only=True)
            with (
                override_settings(FATWA_PRIVATE_MEDIA_STORAGE=storage),
                patch.object(storage, "put", side_effect=OSError("disk failed")) as failed_put,
            ):
                with self.assertRaises(cases.CaseConflict):
                    self.submit()
                failed_put.assert_called_once()
        status = cases.requester_status(self.a["token"], synthetic_fixtures_only=True)
        self.assertEqual(status["status"], "NEEDS_CLARIFICATION")
        self.assertEqual((status["revision"], status["evidence_version"]), (2, 1))
        self.assertEqual(CaseEvidence.objects.count(), 1)
        self.assertEqual(CaseAttachment.objects.count(), 0)

    def test_stale_repeat_invalid_file_and_disabled_media_do_not_save_partial_text(self):
        self.clarify()
        with self.assertRaises(cases.CaseConflict):
            self.submit(attachment={**FILE, "raw": b"\x00"})
        with override_settings(FATWA_CASE_ATTACHMENTS_ENABLED=False):
            with self.assertRaises(cases.CaseConflict):
                self.submit()
        self.assertEqual(CaseEvidence.objects.count(), 1)
        self.submit()
        for _ in range(2):
            with self.assertRaises(cases.CaseConflict):
                self.submit()
        self.assertEqual(CaseEvidence.objects.count(), 3)
        self.assertEqual(CaseAttachment.objects.count(), 1)

    def test_reply_file_closes_released_answer_and_only_current_case_changes(self):
        self.approve()
        self.release()
        other = self.intake("other")
        current = cases.read_case(**self.staff())
        self.submit(expected_revision=current["revision"])
        result = services.snapshot(token=self.a["token"], synthetic_fixtures_only=True)
        self.assertIsNone(result["answer"])
        self.assertIsNone(Case.objects.get(pk=self.a["case_id"]).approved_answer_id)
        self.assertEqual(
            cases.requester_status(other["token"], synthetic_fixtures_only=True)["revision"], 1
        )


@override_settings(**PORTAL_SETTINGS)
class ReplyFormTests(PortalFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.client = self.client_for()

    def reply(
        self, page=None, *, with_file=True, consent=True, text="نص الرد الاصطناعي", **changes
    ):
        page = page or self.client.get(URL)
        fields = dict(
            action="reply",
            text=text,
            revision=hidden(page, "revision"),
            form_proof=hidden(page, "form_proof"),
            csrfmiddlewaretoken=hidden(page, "csrfmiddlewaretoken"),
        )
        if with_file:
            fields.update(
                synthetic_only="yes",
                reply_attachment=SimpleUploadedFile(
                    FILE["filename"], FILE["raw"], content_type=FILE["media_type"]
                ),
            )
        if not consent:
            fields.pop("synthetic_only", None)
        fields.update(changes)
        return self.client.post(URL, fields)

    def test_combined_reply_native_form_notice_once_refresh_does_not_resubmit(self):
        cases.request_clarification(
            **self.staff(), text="استيضاح", expected_revision=1, expected_evidence_version=1
        )
        page = self.client.get(URL)
        self.assertContains(page, "مطلوب توضيح منك")
        self.assertContains(page, 'name="reply_attachment"')
        response = self.reply(page)
        self.assertEqual(response.status_code, 303, response.content)
        cookie = response.cookies[notices.COOKIE]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertNotIn("نص الرد الاصطناعي", cookie.value)
        page = self.client.get(URL)
        self.assertContains(page, "حُفظ ردك ومرفقه معًا")
        self.assertContains(page, 'data-history-kind="attachment"')
        again = self.client.get(URL)
        self.assertNotContains(again, "حُفظ ردك ومرفقه معًا")
        self.assertEqual(CaseEvidence.objects.count(), 3)
        self.assertEqual(CaseAttachment.objects.count(), 1)
        self.assertEqual(self.reply(page, with_file=False).status_code, 303)
        self.assertContains(self.client.get(URL), "حُفظ ردك ضمن القضية")

    def test_saved_reply_rows_show_their_exact_same_case_evidence_versions(self):
        public_ref = services.snapshot(token=self.a["token"], synthetic_fixtures_only=True)[
            "public_ref"
        ]
        for text in ("Version two <literal>", "Version three & literal"):
            response = self.reply(with_file=False, text=text)
            self.assertEqual(response.status_code, 303, response.content)
        page = self.client.get(URL)
        result = services.snapshot(token=self.a["token"], synthetic_fixtures_only=True)
        self.assertEqual(result["public_ref"], public_ref)
        self.assertEqual(result["evidence_version"], 3)
        self.assertEqual(Case.objects.count(), 1)
        self.assertEqual(CaseEvidence.objects.count(), 3)
        self.assertEqual([entry["evidence_version"] for entry in result["history"]], [1, 2, 3])
        self.assertContains(page, public_ref)
        rows = re.findall(
            r'<article data-history-kind="(question|followup)">(.*?)</article>',
            page.content.decode(),
            re.S,
        )
        self.assertEqual([kind for kind, _ in rows], ["question", "followup", "followup"])
        self.assertEqual(result["history"][0]["text"], "  سؤال اصطناعي حرفي\na")
        for version, (_, row) in enumerate(rows, 1):
            self.assertIn(f"إصدار الوقائع {version}</p>", row)
        self.assertIn("Version two &lt;literal&gt;", rows[1][1])
        self.assertIn("Version three &amp; literal", rows[2][1])

    def test_native_empty_optional_file_is_text_reply_but_dual_file_fields_rejected(self):
        response = self.reply(with_file=False, reply_attachment="")
        self.assertEqual(response.status_code, 303, response.content)
        self.assertEqual(CaseAttachment.objects.count(), 0)
        self.assertEqual(CaseEvidence.objects.count(), 2)
        self.assertContains(self.client.get(URL), "حُفظ ردك ضمن القضية")
        rejected = self.reply(with_file=False, reply_attachment="forged-file-text")
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(CaseEvidence.objects.count(), 2)

    def test_stale_error_retains_text_and_new_pins_file_must_be_selected_again(self):
        page = self.client.get(URL)
        cases.add_followup(
            token=self.a["token"],
            text="وقائع أحدث",
            expected_revision=1,
            synthetic_fixtures_only=True,
        )
        failed = self.reply(page, text="مسودة يجب حفظها للنسخ")
        self.assertContains(failed, "مسودة يجب حفظها للنسخ", status_code=409)
        self.assertContains(failed, "اختر الملف مجددًا", status_code=409)
        self.assertEqual(hidden(failed, "revision"), "2")
        self.assertEqual(CaseAttachment.objects.count(), 0)
        self.assertEqual(CaseEvidence.objects.count(), 2)

    def test_missing_file_consent_oversize_extra_fields_csrf_do_not_write(self):
        page = self.client.get(URL)
        missing = self.reply(page, consent=False)
        self.assertContains(missing, "نص الرد الاصطناعي", status_code=400)
        self.assertEqual(self.reply(page, form_proof="ع" * 64).status_code, 409)
        oversized = self.reply(
            page,
            reply_attachment=SimpleUploadedFile(
                "large.txt", b"x" * 192001, content_type="text/plain"
            ),
        )
        self.assertContains(oversized, "نص الرد الاصطناعي", status_code=413)
        self.assertEqual(self.reply(page, case_id=self.a["case_id"]).status_code, 400)
        self.assertEqual(self.reply(page, csrfmiddlewaretoken="bad").status_code, 403)
        self.assertEqual(CaseEvidence.objects.count(), 1)

    def test_cross_case_form_and_notice_replay_do_not_transfer_text_or_receipt(self):
        old = self.client.get(URL)
        self.assertEqual(self.reply(old).status_code, 303)
        notice = self.client.cookies[notices.COOKIE].value
        other = self.intake("other")
        page = self.client.get(URL)
        post(self.client, URL, dict(action="unlock", token=other["token"]), page)
        self.client.cookies[notices.COOKIE] = notice
        page = self.client.get(URL)
        self.assertNotContains(page, "حُفظ ردك ومرفقه معًا")
        failed = self.reply(old, text="PRIVATE_OLD_CASE_TEXT")
        self.assertNotContains(failed, "PRIVATE_OLD_CASE_TEXT", status_code=409)
        self.assertEqual(Case.objects.get(pk=other["case_id"]).revision, 1)
        self.client.cookies[notices.COOKIE] = notice + "corrupted"
        self.assertEqual(self.client.get(URL).status_code, 200)

    def test_transient_snapshot_failure_keeps_session_and_never_shows_cached_private_data(self):
        cookie = self.client.cookies[requester_workspace.COOKIE].value
        for failure in (
            cases.CaseConflict("private_original_integrity_failed"),
            DatabaseError("unavailable"),
        ):
            with patch.object(services, "snapshot", side_effect=failure):
                response = self.client.get(URL)
            self.assertContains(response, "إعادة تحميل قضيتي", status_code=503)
            self.assertNotContains(response, 'id="portal-token"', status_code=503)
            self.assertNotContains(response, "سؤال اصطناعي حرفي", status_code=503)
            self.assertIn("no-store", response["Cache-Control"])
            self.assertEqual(self.client.cookies[requester_workspace.COOKIE].value, cookie)
        self.assertContains(self.client.get(URL), "سؤال اصطناعي حرفي")
        cases.revoke_access(**self.staff(), requester_id="requester-a")
        response = self.client.get(URL)
        self.assertContains(response, 'id="portal-token"')
        self.assertNotContains(response, "سؤال اصطناعي حرفي")


class FollowupVersionPresentationTests(SimpleTestCase):
    def test_only_saved_question_and_reply_rows_show_exact_evidence_versions(self):
        stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
        result = {
            "public_ref": "FT-TEST",
            "revision": 6,
            "evidence_version": 4,
            "clarification": None,
            "answer": None,
            "history": [
                dict(kind=kind, label=kind, text=text, created_at=stamp, evidence_version=version)
                for kind, text, version in (
                    ("question", "Original & question", 1),
                    ("clarification", "Team message", 1),
                    ("followup", "First <reply>", 2),
                    ("followup", "Later reply", 4),
                )
            ],
            "attachments": [],
            "attachments_enabled": False,
        }
        journey = services.journey(result)
        page = render_to_string(
            "requester_portal/portal.html",
            {"result": result, **journey, "csrf_token": "synthetic-render-only"},
        )
        rows = re.findall(r'<article data-history-kind="([^"]+)">(.*?)</article>', page, re.S)
        self.assertEqual(
            [kind for kind, _ in rows], ["question", "clarification", "followup", "followup"]
        )
        for index, version in ((0, 1), (2, 2), (3, 4)):
            with self.subTest(version=version):
                self.assertIn(f"إصدار الوقائع {version}</p>", rows[index][1])
        self.assertNotIn("إصدار الوقائع", rows[1][1])
        self.assertIn("Original &amp; question", rows[0][1])
        self.assertIn("First &lt;reply&gt;", rows[2][1])
        self.assertEqual([r["evidence_version"] for r in journey["timeline"]], [1, 1, 2, 4])


class ClarificationGuidancePresentationTests(SimpleTestCase):
    def test_clarification_guidance_matches_rendered_attachment_control(self):
        for attachments_enabled in (False, True):
            with self.subTest(attachments_enabled=attachments_enabled):
                result = {
                    "public_ref": "FT-TEST",
                    "revision": 2,
                    "evidence_version": 1,
                    "clarification": "Synthetic clarification",
                    "answer": None,
                    "history": [],
                    "attachments": [],
                    "attachments_enabled": attachments_enabled,
                }
                journey = services.journey(result)
                page = render_to_string(
                    "requester_portal/portal.html",
                    {"result": result, **journey, "csrf_token": "synthetic-render-only"},
                )
                self.assertIn('href="#followup"', page)
                self.assertIn('id="portal-followup"', page)
                self.assertEqual('id="reply-attachment"' in page, attachments_enabled)
                self.assertEqual(
                    "\u0625\u0631\u0641\u0627\u0642 \u0645\u0644\u0641" in journey["next_step"]["text"],
                    attachments_enabled,
                )
                self.assertIn(journey["next_step"]["text"], page)


class ReportChoicePresentationTests(SimpleTestCase):
    def render_form(self, targets, **draft):
        result = {
            "public_ref": "FT-TEST",
            "revision": 2,
            "evidence_version": 1,
            "clarification": None,
            "answer": None,
            "history": [],
            "attachments": [],
            "attachments_enabled": False,
        }
        return render_to_string(
            "requester_portal/portal.html",
            {
                "result": result,
                **services.journey(result),
                "csrf_token": "synthetic-render-only",
                "reporting": {
                    "targets": targets,
                    "reports": [],
                    "reasons": {"BROKEN_LINK": "Link", "BROKEN_MEDIA": "Media"},
                },
                **draft,
            },
        )

    def test_report_requires_explicit_target_and_reason_on_fresh_or_retry_form(self):
        targets = [
            {"key": "answer-v2", "label": "Synthetic answer"},
            {"key": "part-v2", "label": "Part <2> & evidence"},
        ]
        for draft in (
            {},
            {"report_description": "<untouched> details", "report_evidence": "where & how"},
        ):
            with self.subTest(retry=bool(draft)):
                page = self.render_form(targets, **draft)
                self.assertIn(
                    '<select id="report-target" name="selected_target" required>'
                    '<option value="" selected disabled>',
                    page,
                )
                self.assertIn(
                    '<select id="report-reason" name="reason" required>'
                    '<option value="" selected disabled>',
                    page,
                )
                self.assertIn(
                    '<option value="part-v2">Part &lt;2&gt; &amp; evidence</option>', page
                )
                self.assertNotIn('<option value="answer-v2" selected', page)
                self.assertNotIn('<option value="BROKEN_LINK" selected', page)
                if draft:
                    self.assertIn("&lt;untouched&gt; details</textarea>", page)
                    self.assertIn("where &amp; how</textarea>", page)

    def test_no_current_targets_never_offer_report_choices(self):
        page = self.render_form([], report_description="retained draft")
        self.assertNotIn('id="report-target"', page)
        self.assertNotIn('id="report-reason"', page)
        self.assertNotIn('name="action" value="content_report"', page)


@override_settings(ROOT_URLCONF="config.campaign_urls", FATWA_PRIVATE_MEDIA_LINKS_ENABLED=False)
class PortalVideoPresentationTests(SimpleTestCase):
    """Render the actual portal page around an already-authorized synthetic projection."""

    def render_portal(self, *, attachments_enabled=True, clarification=False, video=None):
        from django.test import RequestFactory

        from . import views

        result = {
            "public_ref": "FT-TEST",
            "revision": 2,
            "evidence_version": 1,
            "clarification": "Synthetic clarification" if clarification else None,
            "answer": None,
            "history": [],
            "attachments": [video] if video else [],
            "attachments_enabled": attachments_enabled,
        }
        response = views._render_page(
            RequestFactory().get(URL),
            token="synthetic-presentation-only",
            result=result,
            text="",
            message="Presentation fixture",
            status=200,
            unavailable=False,
            report_description="",
            report_evidence="",
        )
        self.assertEqual(response["Cache-Control"], "private, no-store, max-age=0")
        return response.content.decode()

    def test_video_picker_tracks_exact_existing_opt_in_on_upload_and_reply(self):
        for flag in (False, 1, True):
            for clarification in (False, True):
                with self.subTest(flag=flag, clarification=clarification), override_settings(
                    FATWA_CASE_ATTACHMENTS_VIDEO_ENABLED=flag
                ):
                    page = self.render_portal(clarification=clarification)
                    self.assertEqual(
                        page.count("الفيديو بصيغة WebM أو MP4 حتى 60 ثانية وبدقة لا تتجاوز 1280×720"),
                        (1 if clarification else 2) if flag is True else 0,
                    )
                    self.assertIn("الحد 192000 بايت، وللنص 65536 بايت", page)
                    for identifier in ("portal-attachment", "reply-attachment"):
                        match = re.search(rf'<input id="{identifier}"[^>]*accept="([^"]+)"', page)
                        if clarification and identifier == "portal-attachment":
                            self.assertIsNone(match)
                            continue
                        self.assertIsNotNone(match)
                        base = ".txt,.pdf,.jpg,.jpeg,.png,.webp,.mp3,.m4a,.wav"
                        self.assertEqual(match.group(1), base + (",.webm,.mp4" if flag is True else ""))
        with override_settings(FATWA_CASE_ATTACHMENTS_VIDEO_ENABLED=True):
            page = self.render_portal(attachments_enabled=False)
            self.assertNotIn('id="portal-attachment"', page)
            self.assertNotIn('id="reply-attachment"', page)
            self.assertNotIn("الفيديو بصيغة WebM أو MP4", page)

    def test_authorized_video_uses_native_private_player_instead_of_generic_iframe(self):
        identity = "12345678-1234-1234-1234-123456789abc"
        video = dict(
            id=identity,
            kind="video",
            filename="fixture-clip.webm",
            size=100,
            evidence_version=1,
            created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        )
        url = "/casework/status/attachments/" + identity + "/"
        # The upload flag is not the existing read grant for already-projected media.
        for flag in (False, True):
            with self.subTest(flag=flag), override_settings(FATWA_CASE_ATTACHMENTS_VIDEO_ENABLED=flag):
                page = self.render_portal(video=video)
                self.assertIn(
                    f'<video controls preload="metadata" width="280" src="{url}" '
                    'aria-label="معاينة مرفق الفيديو: fixture-clip.webm">',
                    page,
                )
                self.assertNotIn(f'<iframe loading="lazy" title="مرفق السؤال fixture-clip.webm" src="{url}"', page)
                self.assertIn(f'<a href="{url}" download>', page)

"""Native same-case lesson-to-reviewed-recording research tests."""

import uuid
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

from apps.canonical_search import test_recordings as recording_tests
from apps.canonical_search.models import SearchDocument, SearchGeneration
from apps.public_answer_media.models import RecordingTranscript, TranscriptAction
from apps.public_answer_media.test_support import TEXT
from apps.scholarly_links import services, views
from apps.scholarly_links.authority import ScholarlyAuthority


class LessonAuthority(ScholarlyAuthority):
    def __init__(self, ref):
        self.ref = ref
        self.denied = set()

    def projection_epoch(self):
        return repr((self.ref, sorted(self.denied)))

    def permits(self, **kw):
        return (
            kw["case_ref"] == kw["target_case_ref"] == self.ref
            and kw["subject_id"] == "editor"
            and kw["auth_epoch"] == "epoch-1"
            and kw["action"] in {"MANAGE_LESSONS", "READ_LESSON", "READ_MEDIA", "SEARCH_LESSON"}
            and kw["action"] not in self.denied
        )


@override_settings(
    **recording_tests.FEATURES,
    FATWA_SCHOLARLY_LINKS_ENABLED=True,
    FATWA_LESSON_RESEARCH_ENABLED=True,
)
class LessonResearchHTTPTests(recording_tests.RecordingFixture, TransactionTestCase):
    login = recording_tests.RecordingSearchHTTPTests.login
    submit = recording_tests.RecordingSearchHTTPTests.submit

    def setUp(self):
        super().setUp()
        self.lesson_authority = LessonAuthority(self.receipt["public_ref"])
        settings = override_settings(FATWA_SCHOLARLY_LINKS_AUTHORITY=self.lesson_authority)
        settings.enable()
        self.addCleanup(settings.disable)
        category = services.create_category(**self.pins, command_id=uuid.uuid4(), label="Category")
        series = services.save_series(
            **self.pins, command_id=uuid.uuid4(), title="Series", teachers=[{"name": "Teacher"}]
        )
        self.lesson_parameters = dict(
            series_id=series.series_id,
            title="Synthetic lesson",
            category_id=category.pk,
            provenance="PRIVATE-LESSON-PROVENANCE",
            source_part_id=self.part.pk,
        )
        self.lesson = services.save_lesson(
            **self.pins,
            **self.lesson_parameters,
            command_id=uuid.uuid4(),
            expected_series_version=series.number,
        )

    def open_research(self, page, **changes):
        return self.submit(
            "lesson_research",
            page,
            **{
                "lesson_version_id": str(self.lesson.pk),
                "lesson_sha256": self.lesson.sha256,
                **changes,
            },
        )

    def test_lesson_source_is_exact_current_reviewed_recording(self):
        row = self.reviewed()
        self.build()
        page = self.login()
        lesson = self.submit("lesson_view", page, lesson_version_id=str(self.lesson.pk))
        self.assertContains(lesson, 'value="lesson_research"')
        before = (
            SearchGeneration.objects.count(),
            SearchDocument.objects.count(),
            RecordingTranscript.objects.count(),
            TranscriptAction.objects.count(),
        )
        result = self.open_research(lesson)
        self.assertContains(result, TEXT[:21])
        self.assertContains(
            result, f"/casework/staff/recording-transcripts/{row['id']}/segments/0/"
        )
        self.assertNotContains(result, TEXT[21:].strip())
        self.assertNotContains(result, "PRIVATE-LESSON-PROVENANCE")
        self.assertIn("no-store", result["Cache-Control"])
        self.assertEqual(
            before,
            (
                SearchGeneration.objects.count(),
                SearchDocument.objects.count(),
                RecordingTranscript.objects.count(),
                TranscriptAction.objects.count(),
            ),
        )

    def test_independent_grants_and_current_head(self):
        self.reviewed()
        self.build()
        page = self.login()
        for authority, action in (
            (self.lesson_authority, "READ_LESSON"),
            (self.lesson_authority, "READ_MEDIA"),
            (self.lesson_authority, "SEARCH_LESSON"),
            (self.search_authority, "OPEN"),
            (self.search_authority, "SEARCH"),
            (self.authority, "READ_TRANSCRIPT"),
        ):
            authority.denied.add(action)
            self.assertNotContains(self.open_research(page), TEXT[:21], status_code=409)
            authority.denied.remove(action)
        with override_settings(FATWA_LESSON_RESEARCH_ENABLED=False):
            self.assertNotContains(self.open_research(page), TEXT[:21], status_code=409)
        self.assertNotContains(
            self.open_research(page, lesson_sha256="0" * 64), TEXT[:21], status_code=409
        )
        self.save(
            expected_version=1,
            text="Unreviewed newer transcript",
            segments=[{"char_start": 0, "char_end": 10, "start_ms": 1000, "end_ms": 2500}],
        )
        self.build()
        self.assertNotContains(self.open_research(page), TEXT[:21], status_code=409)

    def test_late_review_withdrawal_discards_response(self):
        row = self.reviewed()
        self.build()
        page = self.login()
        original = views.render
        before = TranscriptAction.objects.count()

        def withdraw(*args, **kwargs):
            rendered = original(*args, **kwargs)
            self.review(row, action="WITHDRAW", request_key=uuid.uuid4())
            return rendered

        with patch.object(views, "render", side_effect=withdraw):
            result = self.open_research(page)
        self.assertNotContains(result, TEXT[:21], status_code=409)
        self.assertEqual(TranscriptAction.objects.count(), before)

    def test_exact_privacy_search_independent_of_read(self):
        from apps.data_privacy.test_material_hooks import ExactGrants

        row = self.reviewed()
        self.build()
        helper = ExactGrants()
        helper.directory = self.directory
        helper.addCleanup = self.addCleanup
        helper.privacy_on()
        helper.admit("CASE", self.receipt["case_id"], "READ", "SEARCH")
        helper.admit("ANSWER", self.answer_id, "READ", "SEARCH")
        for part in self.part.manifest.parts.all():
            helper.admit("ANSWER_PART", part.pk, "READ", "SEARCH")
        keys = {
            kind: helper.admit(kind, identifier, "READ", "SEARCH")[1]
            for kind, identifier in (
                ("LESSON_VERSION", self.lesson.pk),
                ("SERIES_VERSION", self.lesson.series_version_id),
                ("RECORDING_TRANSCRIPT", row["id"]),
            )
        }
        page = self.login()
        self.assertContains(self.open_research(page), TEXT[:21])
        for kind, key in keys.items():
            with self.subTest(kind=kind):
                grant = helper.privacy.grants.pop(key)
                try:
                    lesson = self.submit("lesson_view", page, lesson_version_id=str(self.lesson.pk))
                    self.assertEqual(lesson.status_code, 200)
                    self.assertNotContains(self.open_research(page), TEXT[:21], status_code=409)
                finally:
                    helper.privacy.grants[key] = grant

    def test_staff_session_final_revocation_is_rejected(self):
        from apps.staff_sessions import middleware as sessions
        from apps.staff_sessions.authority import ReauthenticationRule, SessionAuthority

        class CurrentAuthority(SessionAuthority):
            hook = None

            def projection_epoch(self):
                return "synthetic-lesson-research-session-v1"

            def permits(self, **kw):
                if self.hook:
                    self.hook(kw)
                return (
                    kw["subject_id"] == "editor"
                    and kw["action"] in {"ISSUE", "USE"}
                    and kw["resource"]["subject_id"] == "editor"
                    and kw["resource"]["surface"] == "CASEWORK"
                )

            def reauthentication(self, **kw):
                return ReauthenticationRule(True, 90)

        session = CurrentAuthority()
        self.reviewed()
        self.build()
        with override_settings(
            FATWA_STAFF_SESSIONS_ENABLED=True,
            FATWA_STAFF_SESSION_RUNTIME_EPOCH="synthetic-lesson-research-session-v1",
            FATWA_STAFF_SESSION_AUTHORITY=session,
            MIDDLEWARE=[
                "apps.staff_sessions.middleware.SessionContext",
                "apps.data_privacy.integration.PrivacyResponses",
                *recording_tests.FEATURES["MIDDLEWARE"],
            ],
        ):
            page = self.login()
            self.assertContains(self.open_research(page), TEXT[:21])
            armed = final_stage = fired = False
            original_render = views.render
            original_final = sessions._check

            def render(*args, **kwargs):
                nonlocal armed
                response = original_render(*args, **kwargs)
                armed = True
                return response

            def final_check(*args, **kwargs):
                nonlocal final_stage
                final_stage = True
                return original_final(*args, **kwargs)

            def revoke(kw):
                nonlocal fired
                if armed and final_stage and not fired and kw["action"] == "USE":
                    fired = True
                    self.lesson_authority.denied.add("SEARCH_LESSON")

            session.hook = revoke
            with (
                patch.object(views, "render", side_effect=render),
                patch.object(sessions, "_check", side_effect=final_check),
            ):
                response = self.open_research(page)
            self.assertTrue(fired)
            self.assertIn(response.status_code, (403, 404))
            self.assertNotIn(TEXT[:21].encode(), response.content)

    def test_missing_index_and_old_lesson_and_other_source_do_not_reopen(self):
        row = self.reviewed()
        page = self.login()
        self.assertNotContains(self.open_research(page), TEXT[:21], status_code=409)
        self.build()
        from apps.scholarly_links.models import SeriesVersion

        series = SeriesVersion.objects.filter(series_id=self.lesson_parameters["series_id"]).latest(
            "number"
        )
        newer = services.save_lesson(
            **self.pins,
            **{**self.lesson_parameters, "source_part_id": None},
            command_id=uuid.uuid4(),
            expected_series_version=series.number,
            lesson_id=self.lesson.lesson_id,
            expected_lesson_version=1,
        )
        self.assertNotContains(self.open_research(page), TEXT[:21], status_code=409)
        self.assertNotContains(
            self.open_research(
                page,
                lesson_version_id=str(newer.pk),
                lesson_sha256=newer.sha256,
            ),
            TEXT[:21],
            status_code=409,
        )
        self.assertTrue(RecordingTranscript.objects.filter(pk=row["id"]).exists())

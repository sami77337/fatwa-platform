"""Exact bounded recording dependencies in read-only native retention impact."""

from unittest.mock import patch

from django.db import DatabaseError, transaction
from django.test import Client, TransactionTestCase, override_settings

from apps.operational_workspace.transcript_test_support import (
    TRANSCRIPT_FEATURES,
    TranscriptFixture,
)
from apps.public_answer_media.models import RecordingTranscript
from apps.record_suppression import catalog, test_http, views
from apps.record_suppression.models import SuppressionEvent
from apps.record_suppression.test_support import FEATURES, SuppressionFixture


@override_settings(**{**TRANSCRIPT_FEATURES, **FEATURES})
class RecordingDependencyImpactTests(TranscriptFixture, SuppressionFixture, TransactionTestCase):
    login = test_http.HTTPFixture.login
    item = test_http.HTTPFixture.item
    impact = test_http.SuppressionHTTPTests.impact

    def setUp(self):
        super().setUp()
        self.receipt = self.target
        self.client = Client(
            enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1"
        )
        # All three are native revisions linked to the same exact authored audio.
        # Only two are inside the finite audit mandate; the third must not count.
        for number in range(1, 4):
            self.save_transcript(text=f"Private synthetic transcript text number {number}")
        self.rows = list(RecordingTranscript.objects.filter(part=self.part).order_by("number"))
        self.enable_suppression(
            [
                ("CASE", self.receipt["case_id"]),
                ("ANSWER_PART", str(self.part.pk)),
                ("RECORDING_TRANSCRIPT", str(self.rows[0].pk)),
                ("RECORDING_TRANSCRIPT", str(self.rows[1].pk)),
            ]
        )

    def revoke_exact(self, kind, identifier):
        self.suppression_authority.grants = {
            entry
            for entry in self.suppression_authority.grants
            if entry[:4] != ("admin", "READ_AUDIT", kind, str(identifier))
        }

    def assert_unchanged(self, before):
        self.assertEqual(self.state(), before)
        self.assertEqual(SuppressionEvent.objects.count(), 0)
        self.assertEqual(self.journal.snapshot(), [])

    def test_positive_only_independently_audited_recording_edges(self):
        before = self.state()
        page = self.item(self.login())
        report = self.impact(page)
        self.assertContains(report, 'data-recording-parts="1" data-recording-transcripts="2"')
        self.assertContains(report, 'data-impact-complete="false"')
        for item in [
            self.part.pk,
            self.part.sha256,
            self.receipt["case_id"],
            *[r.pk for r in self.rows],
            *[r.digest for r in self.rows],
            *[r.text for r in self.rows],
        ]:
            self.assertNotContains(report, str(item))
        self.assert_unchanged(before)
        original_grants = set(self.suppression_authority.grants)
        self.revoke_exact("RECORDING_TRANSCRIPT", self.rows[1].pk)
        report = self.impact(page)
        self.assertContains(report, 'data-recording-parts="1" data-recording-transcripts="1"')
        self.revoke_exact("RECORDING_TRANSCRIPT", self.rows[0].pk)
        self.assertNotContains(self.impact(page), "data-recording-parts")
        self.suppression_authority.grants = original_grants
        self.revoke_exact("ANSWER_PART", self.part.pk)
        report = self.impact(page)
        self.assertNotContains(report, "data-recording-parts")
        self.assertContains(report, 'data-kind="RECORDING_TRANSCRIPT" data-visible-count="2"')
        self.assert_unchanged(before)

    def test_late_exact_child_revocation_discards_whole_report(self):
        before = self.state()
        page = self.item(self.login())
        original = views.render

        def render(*args, **kwargs):
            response = original(*args, **kwargs)
            if args[1] == "record_suppression/impact.html":
                self.revoke_exact("RECORDING_TRANSCRIPT", self.rows[1].pk)
            return response

        with patch.object(views, "render", side_effect=render):
            response = self.impact(page)
        self.assertNotContains(response, "data-recording-parts", status_code=409)
        self.assertNotContains(response, "data-visible-count", status_code=409)
        self.assert_unchanged(before)

    def test_stale_dependency_pin_discards_whole_report_and_sql_blocks_edge_update(self):
        before = self.state()
        page = self.item(self.login())
        original_render = views.render
        original_binding = catalog.recording_dependency
        changed = False

        def binding(*args, **kwargs):
            pin = original_binding(*args, **kwargs)
            # Fault injection: after native HTML is built, a changed exact
            # metadata pin must not be accepted or return the prior aggregate.
            if changed and pin is not None:
                return (*pin, "stale-pin")
            return pin

        def render(*args, **kwargs):
            nonlocal changed
            response = original_render(*args, **kwargs)
            changed = True
            return response

        with (
            patch.object(catalog, "recording_dependency", side_effect=binding),
            patch.object(views, "render", side_effect=render),
        ):
            response = self.impact(page)
        self.assertNotContains(response, "data-recording-parts", status_code=409)
        self.assertNotContains(response, "data-visible-count", status_code=409)
        # The same native DB also disallows even a no-op mutation of the FK.
        with self.assertRaises(DatabaseError), transaction.atomic():
            RecordingTranscript.objects.filter(pk=self.rows[0].pk).update(part_id=self.part.pk)
        self.assert_unchanged(before)

    def test_other_authorized_case_is_not_added_even_with_identical_recording_bytes(self):
        from apps.answer_media import services as media
        from apps.answer_media.models import AnswerPart
        from apps.casework import services as cases
        from apps.operational_workspace.transcript_test_support import grant_transcripts
        from apps.public_answer_media.test_support import audio

        other = self.receipts["hidden"]
        base = dict(
            case_id=other["case_id"],
            provider=self.directory,
            subject_id="mufti",
            synthetic_fixtures_only=True,
        )
        result = media.save_multipart_answer(
            **base,
            text="Other case answer",
            files=[{"raw": audio(), "filename": "other.wav", "media_type": "audio/wav"}],
            expected_revision=1,
            expected_evidence_version=1,
        )
        answer_id = result["answers"][-1]["id"]
        cases.record_decision(
            **base,
            answer_id=answer_id,
            action="APPROVE",
            expected_revision=2,
            expected_evidence_version=1,
        )
        other_part = AnswerPart.objects.get(manifest__answer_id=answer_id, kind="AUDIO")
        self.assertEqual(other_part.sha256, self.part.sha256)
        # Hidden fixture is scoped but starts without operational case access.
        self.authority.grants.add(
            ("operator", "ORGANIZER", other["public_ref"], "READ_CASE", "case", other["case_id"])
        )
        grant_transcripts(self.authority, self.domain, self.rights, other, other_part)
        self.save_transcript(
            case_ref=other["public_ref"],
            part_id=str(other_part.pk),
            part_sha256=other_part.sha256,
            text="Other case confidential text",
            expected_version=0,
        )
        other_transcript = RecordingTranscript.objects.get(part=other_part)
        for kind, identifier in (
            ("CASE", other["case_id"]),
            ("ANSWER_PART", str(other_part.pk)),
            ("RECORDING_TRANSCRIPT", str(other_transcript.pk)),
        ):
            self.suppression_authority.choices += ((kind, identifier),)
            target = catalog.target(kind, identifier)
            self.suppression_authority.grants.add(
                ("admin", "READ_AUDIT", kind, identifier, target.source_digest)
            )
        before = self.state()
        report = self.impact(self.item(self.login()))
        self.assertContains(report, 'data-recording-parts="1" data-recording-transcripts="2"')
        for item in (other["case_id"], other_part.pk, other_transcript.pk, other_transcript.text):
            self.assertNotContains(report, str(item))
        self.assert_unchanged(before)

    def test_late_actual_parent_storage_conversion_discards_dependency_report(self):
        import tempfile

        from apps.case_attachments.storage_bindings import binding_locks, migrate_original
        from apps.casework.models import CaseMediaStorageTransition
        from apps.private_media.filesystem import FileSystemStorage
        from apps.private_media.storage import InlineDatabaseStorage

        root = tempfile.TemporaryDirectory(prefix="fatwa-recording-impact-")
        self.addCleanup(root.cleanup)
        storage = FileSystemStorage(root.name, synthetic_fixtures_only=True)
        base = dict(
            owner_kind="ANSWER_PART",
            owner_id=self.part.pk,
            case_id=self.receipt["case_id"],
            subject_id="mufti",
            provider=self.directory,
            confirmed=True,
            expected_sha256=self.part.sha256,
            synthetic_fixtures_only=True,
        )
        with override_settings(
            FATWA_MEDIA_STORAGE_MIGRATION_ENABLED=True,
            FATWA_PRIVATE_MEDIA_STORAGE=storage,
        ):
            with binding_locks(storage, [self.part.sha256]):
                migrated = migrate_original(**base, target_storage=storage)
            self.assertEqual(migrated["storage_backend"], "private-filesystem-v1")
            prior_transitions = CaseMediaStorageTransition.objects.count()
            before = self.state()
            page = self.item(self.login())
            original = views.render
            converted = []

            def render(*args, **kwargs):
                response = original(*args, **kwargs)
                if args[1] == "record_suppression/impact.html":
                    moved = migrate_original(**base, target_storage=InlineDatabaseStorage())
                    converted.append(moved["storage_backend"])
                return response

            with (
                binding_locks(storage, [self.part.sha256]),
                patch.object(views, "render", side_effect=render),
            ):
                response = self.impact(page)
            self.assertEqual(converted, ["inline-database-v1"])
            self.assertNotContains(response, "data-recording-parts", status_code=409)
            self.assertNotContains(response, "data-visible-count", status_code=409)
            self.assertEqual(CaseMediaStorageTransition.objects.count(), prior_transitions)
            self.part.refresh_from_db()
            self.assertEqual(self.part.storage_backend, "private-filesystem-v1")
            self.assert_unchanged(before)

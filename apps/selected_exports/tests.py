"""Actual PostgreSQL, source readers, ZIP bytes, native forms and denial boundaries."""

import csv
import io
import json
import time
import uuid
import zipfile
from xml.etree import ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone as datetime_timezone
from hashlib import sha256
from unittest.mock import patch
from urllib.parse import urlencode

from django.conf import settings
from django.db import IntegrityError, connections, transaction
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.case_attachments import services as attachments
from apps.casework import services as cases
from apps.casework.models import AnswerRevision, Case, CaseEvent, CaseSource
from apps.knowledge_links.tests import Authority as KnowledgeAuthority
from apps.research_workspace import services as research
from apps.research_workspace.rights import Resource
from apps.research_workspace.tests import SETTINGS as RESEARCH_SETTINGS
from apps.research_workspace.tests import ResearchFixture
from tests.casework.test_http import hidden
from tests.editorial_demo.test_comparison_accessibility import RenderedPage

from . import policy, services, serialization
from .authority import ExportAuthority
from .models import ExportArtifact, ExportEvent, ExportJob

FEATURES = {
    **RESEARCH_SETTINGS,
    "ROOT_URLCONF": "config.campaign_urls",
    "FATWA_SELECTED_EXPORTS_ENABLED": True,
    "DATA_UPLOAD_MAX_NUMBER_FIELDS": 32,
}


def post(client, path, fields, page=None):
    token = (
        hidden(page, "csrfmiddlewaretoken") if page else client.cookies["fatwa_casework_csrf"].value
    )
    return client.post(
        path,
        urlencode({"csrfmiddlewaretoken": token, **fields}, doseq=True),
        content_type="application/x-www-form-urlencoded",
    )



def decode_xlsx(raw):
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(raw)) as workbook:
        expected = {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
                    "xl/_rels/workbook.xml.rels", "xl/worksheets/sheet1.xml"}
        assert set(workbook.namelist()) == expected
        assert workbook.testzip() is None
        for part in expected:
            ET.fromstring(workbook.read(part))
        sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
        assert not sheet.findall(".//s:f", ns)
        rows = []
        for row in sheet.findall("s:sheetData/s:row", ns):
            cells = row.findall("s:c", ns)
            assert all(cell.get("t") == "inlineStr" for cell in cells)
            rows.append([cell.find("s:is/s:t", ns).text for cell in cells])
    assert tuple(rows[0]) == serialization.COLUMNS
    return [dict(zip(rows[0], [json.loads(value) for value in row])) for row in rows[1:]]

def decode_parquet(raw):
    import pyarrow as pa
    import pyarrow.parquet as pq

    assert raw[:4] == raw[-4:] == b"PAR1"
    table = pq.read_table(pa.BufferReader(raw))
    assert table.column_names == list(serialization.COLUMNS)
    assert table.schema.field("ordinal").type == pa.int64()
    assert all(field.type == pa.string() for field in list(table.schema)[1:])
    assert all(not field.nullable for field in table.schema)
    assert table.schema.metadata[b"selected-export-contract"] == b"selected-export-parquet.v1"
    assert table.schema.metadata[b"json-columns"] == b"metadata,content,relationships,files"
    return [{**row, **{key: json.loads(row[key]) for key in ("metadata", "content", "relationships", "files")}}
            for row in table.to_pylist()]


class FixtureExportAuthority(ExportAuthority):
    def __init__(self, ref):
        self.ref = ref
        self.denied = set()

    def projection_epoch(self):
        return repr((self.ref, sorted(self.denied)))

    def permits(self, **kw):
        resource = kw["resource"]
        kind = resource.kind if resource else ""
        return (
            kw["case_ref"] == self.ref
            and kw["provider_id"] == "synthetic-publication-directory"
            and kw["subject_id"] == "editor"
            and kw["auth_epoch"] == "epoch-1"
            and kw["action"]
            in {
                "VIEW",
                "PREPARE",
                "GENERATE",
                "DOWNLOAD",
                "MANAGE",
                "EXPORT_RECORD",
                "EXPORT_SENSITIVE",
                "EXPORT_MEDIA",
            }
            and (kw["action"], kind) not in self.denied
        )


class VersionedKnowledge(KnowledgeAuthority):
    def projection_epoch(self):
        return repr((self.ref, self.allow_open))


class ExportFixture(ResearchFixture):
    def setUp(self):
        super().setUp()
        self.export_authority = FixtureExportAuthority(self.receipt["public_ref"])
        self.authority = VersionedKnowledge(self.receipt["public_ref"])
        configured = override_settings(
            FATWA_SELECTED_EXPORTS_AUTHORITY=self.export_authority,
            FATWA_KNOWLEDGE_LINKS_AUTHORITY=self.authority,
        )
        configured.enable()
        self.addCleanup(configured.disable)

    def chosen(self):
        return [self.source(2), self.source(3)]

    def transcript_resource(self):
        return Resource(**self.search(kind="TRANSCRIPT")["results"][0]["resource"])

    def prepare_export(self, **changes):
        case = Case.objects.get(pk=self.receipt["case_id"])
        selected = changes.pop("selected", None)
        arguments = dict(
            selected=self.chosen() if selected is None else selected,
            format="JSON",
            include_files=False,
            request_key=uuid.uuid4(),
            expected_revision=case.revision,
            expected_evidence_version=case.evidence_version,
        )
        return services.prepare(**self.common, **{**arguments, **changes})

    def build(self, job):
        queued = services.command(
            **self.common,
            job_id=job["id"],
            action="QUEUE",
            request_key=uuid.uuid4(),
            expected_revision=job["revision"],
        )
        self.assertEqual(queued["state"], "QUEUED")
        return services.run_job(**self.common, job_id=job["id"], request_key=uuid.uuid4())

    def download_export(self, job):
        return services.download(**self.common, job_id=job["id"], request_key=uuid.uuid4())

    def unpack(self, raw):
        with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
            files = {name: bundle.read(name) for name in bundle.namelist()}
        manifest = json.loads(files["manifest.json"])
        for member in manifest["files"]:
            self.assertEqual(len(files[member["path"]]), member["bytes"])
            self.assertEqual(sha256(files[member["path"]]).hexdigest(), member["sha256"])
        self.assertEqual(set(files), {"manifest.json", *[row["path"] for row in manifest["files"]]})
        return files, manifest

    def login(self):
        client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        page = client.get("/casework/staff/login/")
        response = post(
            client,
            "/casework/staff/login/",
            {"credential": "synthetic-editor-credential-32-characters"},
            page,
        )
        self.assertEqual(response.status_code, 303)
        return client


@override_settings(**FEATURES)
class ExportTests(ExportFixture, TransactionTestCase):
    def test_real_selected_resources_all_formats_archive_checksums_and_no_source_mutation(self):
        before = (
            list(CaseEvent.objects.values()),
            list(AnswerRevision.objects.values()),
            list(CaseSource.objects.values()),
        )
        for format in ("JSON", "CSV", "JSONL", "XLSX", "PARQUET"):
            with self.subTest(format=format):
                job = self.prepare_export(format=format)
                preview = services.preview(**self.common, job_id=job["id"])
                self.assertEqual(len(preview["preview"]), 2)
                self.assertGreater(preview["estimated_bytes"], 0)
                ready = self.build(job)
                self.assertEqual((ready["state"], ready["completed"]), ("READY", 2))
                downloaded = self.download_export(job)
                files, manifest = self.unpack(downloaded["raw"])
                self.assertEqual((manifest["requested"], manifest["included"]), (2, 2))
                self.assertEqual(len(files), 2)
                if format == "JSON":
                    records = json.loads(files["records.json"])["records"]
                elif format == "JSONL":
                    records = [json.loads(line) for line in files["records.jsonl"].splitlines()]
                elif format == "XLSX":
                    records = decode_xlsx(files["records.xlsx"])
                elif format == "PARQUET":
                    records = decode_parquet(files["records.parquet"])
                else:
                    records = [
                        {k: json.loads(v) for k, v in row.items()}
                        for row in csv.DictReader(
                            io.StringIO(files["records.csv"].decode(), newline="")
                        )
                    ]
                self.assertEqual(
                    [r["identifier"] for r in records], [r.identifier for r in self.chosen()]
                )
                self.assertEqual(
                    records[0]["metadata"]["heading_title"], self.heading.title_original
                )
                self.assertIsNone(records[0]["content"])
                self.assertEqual(downloaded["raw"], self.download_export(job)["raw"])
                self.assertNotIn(self.receipt["token"].encode(), downloaded["raw"])
                for sentinel in (
                    b"PRIVATE QUESTION",
                    b"PRIVATE ANSWER",
                    b"PRIVATE NOTE",
                    b"synthetic-editor-credential",
                    b"storage_key",
                    b"auth_epoch",
                ):
                    self.assertNotIn(sentinel, downloaded["raw"])
        self.assertEqual(
            before,
            (
                list(CaseEvent.objects.values()),
                list(AnswerRevision.objects.values()),
                list(CaseSource.objects.values()),
            ),
        )

    def test_new_jsonl_scope_enforces_cumulative_file_bound_without_changing_old_replay(self):
        job = self.prepare_export(format="JSONL")
        self.assertEqual(self.build(job)["state"], "READY")
        old = self.download_export(job)["raw"]
        members, _ = self.unpack(old)
        raw = members["records.jsonl"]
        lines = raw.splitlines(keepends=True)
        self.assertEqual(len(lines), 2)
        limit = len(raw) - 1
        self.assertLessEqual(max(map(len, lines)), limit)
        request_key = ExportJob.objects.get(pk=job["id"]).request_key
        with patch.object(serialization, "MAX_FILE_BYTES", limit):
            # Existing data and request-key replay remain byte-compatible.
            self.assertEqual(self.prepare_export(format="JSONL", request_key=request_key)["id"], job["id"])
            self.assertEqual(self.download_export(job)["raw"], old)
            before = (ExportJob.objects.count(), ExportEvent.objects.count(), ExportArtifact.objects.count())
            with self.assertRaisesRegex(cases.CaseConflict, "export_serialization_bound"):
                self.prepare_export(format="JSONL")
            self.assertEqual(
                (ExportJob.objects.count(), ExportEvent.objects.count(), ExportArtifact.objects.count()),
                before,
            )

    def test_transcript_exact_text_metadata_and_distinct_sensitive_grant(self):
        selected = self.transcript_resource()
        self.export_authority.denied.add(("EXPORT_SENSITIVE", "TRANSCRIPT"))
        with self.assertRaises(cases.CaseConflict):
            self.prepare_export(selected=[selected])
        self.assertEqual(ExportJob.objects.count(), 0)
        self.export_authority.denied.clear()
        job = self.prepare_export(selected=[selected])
        self.build(job)
        files, _ = self.unpack(self.download_export(job)["raw"])
        record = json.loads(files["records.json"])["records"][0]
        self.assertEqual(record["content"]["question"]["text"], self.transcript_text)
        self.assertEqual(record["content"]["question"]["start_ms"], 0)
        self.assertEqual(record["metadata"]["source_id"], self.transcript_source_id)
        self.assertNotIn("review_note", str(record))

    def test_actual_media_opt_in_and_no_original_filename_or_hidden_files(self):
        self.with_media()
        selected = Resource(**self.search(kind="MEDIA")["results"][0]["resource"])
        self.export_authority.denied.add(("EXPORT_MEDIA", selected.kind))
        with self.assertRaises(cases.CaseConflict):
            self.prepare_export(selected=[selected], include_files=True)
        metadata_job = self.prepare_export(selected=[selected], include_files=False)
        self.build(metadata_job)
        files, manifest = self.unpack(self.download_export(metadata_job)["raw"])
        self.assertEqual(set(files), {"records.json", "manifest.json"})
        self.assertFalse(manifest["files_requested"])
        self.export_authority.denied.clear()
        job = self.prepare_export(selected=[selected], include_files=True)
        self.assertEqual(self.build(job)["state"], "READY")
        files, _ = self.unpack(self.download_export(job)["raw"])
        original = research.open_resource(**self.common, resource=selected)
        self.assertEqual(files["media/0001.wav"], original["raw"])
        self.assertNotIn(original["filename"], str(json.loads(files["manifest.json"])))

    def test_missing_requested_file_is_partial_retry_restores_exact_scope_and_old_result_denied(
        self,
    ):
        self.with_media()
        selected = Resource(**self.search(kind="MEDIA")["results"][0]["resource"])
        job = self.prepare_export(selected=[self.source(2), selected], include_files=True)
        original = research.open_resource

        def missing(**kw):
            if kw["resource"] == selected:
                raise cases.CaseConflict("private_storage_unavailable")
            return original(**kw)

        with patch.object(research, "open_resource", side_effect=missing):
            partial = self.build(job)
            self.assertEqual((partial["state"], partial["completed"]), ("PARTIAL", 1))
            files, manifest = self.unpack(self.download_export(job)["raw"])
            self.assertEqual(
                manifest["outcomes"],
                [{"ordinal": 1, "status": "INCLUDED"}, {"ordinal": 2, "status": "UNAVAILABLE"}],
            )
            self.assertEqual(set(files), {"records.json", "manifest.json"})
        # A different current outcome requires a new attempt, not silent changes
        # to the already prepared result bytes.
        with self.assertRaises(cases.CaseConflict):
            self.download_export(job)
        current = services.status(**self.common, job_id=job["id"])
        ready = self.build(current)
        self.assertEqual((ready["state"], ready["attempt"], ready["completed"]), ("READY", 2, 2))
        files, _ = self.unpack(self.download_export(job)["raw"])
        self.assertIn("media/0002.wav", files)
        self.assertEqual(ExportArtifact.objects.filter(job_id=job["id"]).count(), 2)

    def test_download_rechecks_file_and_all_current_permissions_not_just_stored_bytes(self):
        self.with_media()
        selected = Resource(**self.search(kind="MEDIA")["results"][0]["resource"])
        job = self.prepare_export(selected=[selected], include_files=True)
        self.build(job)
        self.rights.denied.add((selected.kind, "READ_MEDIA"))
        with self.assertRaises(cases.CaseConflict):
            self.download_export(job)
        self.rights.denied.clear()
        with patch.object(
            research, "open_resource", side_effect=cases.CaseConflict("private_storage_unavailable")
        ):
            with self.assertRaises(cases.CaseConflict):
                self.download_export(job)
        self.export_authority.denied.add(("DOWNLOAD", ""))
        with self.assertRaises(cases.CaseConflict):
            self.download_export(job)
        self.assertFalse(ExportEvent.objects.filter(action="DOWNLOAD").exists())

    def test_read_rights_do_not_grant_export_default_off_unversioned_and_changed_resource(self):
        self.assertTrue(research.open_resource(**self.common, resource=self.source(2)))
        for override in (
            {"FATWA_SELECTED_EXPORTS_ENABLED": False},
            {"FATWA_SELECTED_EXPORTS_AUTHORITY": None},
        ):
            with override_settings(**override), self.assertRaises(cases.CaseConflict):
                self.prepare_export()
        self.export_authority.denied.add(("EXPORT_RECORD", "REFERENCE"))
        with self.assertRaises(cases.CaseConflict):
            self.prepare_export()
        self.export_authority.denied.clear()
        with (
            patch.object(self.export_authority, "projection_epoch", return_value=None),
            self.assertRaises(cases.CaseConflict),
        ):
            self.prepare_export()
        with self.assertRaises(cases.CaseConflict):
            self.prepare_export(selected=[replace(self.source(2), sha256="0" * 64)])
        self.assertEqual(ExportJob.objects.count(), 0)

    def test_prepare_idempotency_duplicate_resources_stale_case_and_concurrent_claim(self):
        key = uuid.uuid4()
        job = self.prepare_export(request_key=key)
        self.assertEqual(job["id"], self.prepare_export(request_key=key)["id"])
        with self.assertRaises(cases.CaseConflict):
            self.prepare_export(request_key=key, format="CSV")
        with self.assertRaises(cases.CaseConflict):
            self.prepare_export(selected=[self.source(2), self.source(2)])
        with self.assertRaises(cases.CaseConflict):
            self.prepare_export(expected_revision=1)
        services.command(
            **self.common,
            job_id=job["id"],
            action="QUEUE",
            request_key=uuid.uuid4(),
            expected_revision=job["revision"],
        )
        claim_key = uuid.uuid4()

        def run(_):
            connections.close_all()
            try:
                return services.run_job(**self.common, job_id=job["id"], request_key=claim_key)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, range(2)))
        self.assertEqual({r["state"] for r in results} - {"RUNNING", "READY"}, set())
        self.assertEqual(ExportEvent.objects.filter(action="START").count(), 1)
        self.assertEqual(ExportArtifact.objects.count(), 1)

    def test_cancel_expiry_and_stale_commands_block_retrieval_without_erasing_audit(self):
        job = self.prepare_export()
        ready = self.build(job)
        before = ExportArtifact.objects.count()
        cancelled = services.command(
            **self.common,
            job_id=job["id"],
            action="CANCEL",
            request_key=uuid.uuid4(),
            expected_revision=ready["revision"],
        )
        self.assertEqual(cancelled["state"], "CANCELLED")
        with self.assertRaises(cases.CaseConflict):
            self.download_export(job)
        self.assertEqual(ExportArtifact.objects.count(), before)
        with override_settings(FATWA_SELECTED_EXPORTS_TTL_SECONDS=1):
            expiring = self.prepare_export()
        time.sleep(1.1)
        expired = services.status(**self.common, job_id=expiring["id"])
        self.assertEqual(expired["state"], "EXPIRED")
        with self.assertRaises(cases.CaseConflict):
            services.command(
                **self.common,
                job_id=expiring["id"],
                action="QUEUE",
                request_key=uuid.uuid4(),
                expected_revision=expired["revision"],
            )
        self.assertEqual(
            ExportEvent.objects.filter(job_id=expiring["id"], action="EXPIRE").count(), 1
        )

    def test_exact_owner_scope_cross_case_and_epoch_revocation(self):
        job = self.prepare_export()
        other = cases.intake_case(
            original_question="other private",
            source_event_id="export-other",
            requester_id="other",
            idempotency_key="export-other",
            synthetic_fixtures_only=True,
        )
        with self.assertRaises(cases.CaseConflict):
            services.status(**{**self.common, "case_id": other["case_id"]}, job_id=job["id"])
        with self.assertRaises(cases.CaseConflict):
            services.status(**{**self.common, "subject_id": "publisher"}, job_id=job["id"])
        self.directory.identities["editor"] = replace(
            self.directory.identities["editor"], auth_epoch="revoked"
        )
        with self.assertRaises(cases.CaseConflict):
            services.status(**self.common, job_id=job["id"])

    def test_late_mixed_kind_export_revocation_rolls_back_whole_prepare(self):
        selected = [self.source(2), self.transcript_resource()]
        original = self.export_authority.permits

        def revoke(**kw):
            if kw["resource"] and kw["resource"].kind == "TRANSCRIPT":
                self.export_authority.denied.add(("EXPORT_RECORD", "REFERENCE"))
            return original(**kw)

        with (
            patch.object(self.export_authority, "permits", side_effect=revoke),
            self.assertRaises(cases.CaseConflict),
        ):
            self.prepare_export(selected=selected)
        self.assertEqual((ExportJob.objects.count(), ExportEvent.objects.count()), (0, 0))

    def test_last_scope_callback_revokes_transcript_read_after_last_source_check(self):
        job = self.prepare_export(selected=[self.transcript_resource()])
        original = self.export_authority.permits
        seen = 0

        def revoke(**kw):
            nonlocal seen
            if kw["action"] == "GENERATE" and kw["resource"] is None:
                seen += 1
                # Claim has nested boundaries (four calls); build exits after
                # its final source checks. Revoke at the last inner scope exit.
                if seen == 7:
                    self.rights.denied.add(("TRANSCRIPT", "READ_TEXT"))
            return original(**kw)

        with patch.object(self.export_authority, "permits", side_effect=revoke):
            result = self.build(job)
        self.assertGreaterEqual(seen, 7)
        self.assertEqual(result["state"], "FAILED")
        self.assertEqual(ExportArtifact.objects.count(), 0)

    def test_final_export_epoch_callback_replacement_rolls_back_prepare(self):
        original = self.export_authority.projection_epoch
        calls = 0
        replacement = FixtureExportAuthority(self.receipt["public_ref"])
        replacement.denied.add(("PREPARE", ""))

        def epoch():
            nonlocal calls
            calls += 1
            result = original()
            if calls == 2:
                settings.FATWA_SELECTED_EXPORTS_AUTHORITY = replacement
            return result

        with override_settings(FATWA_SELECTED_EXPORTS_AUTHORITY=self.export_authority):
            with patch.object(self.export_authority, "projection_epoch", side_effect=epoch):
                with self.assertRaises(cases.CaseConflict):
                    self.prepare_export()
        self.assertEqual(calls, 2)
        self.assertFalse(ExportJob.objects.exists())
        self.assertFalse(ExportEvent.objects.exists())
        self.assertFalse(ExportArtifact.objects.exists())

    def test_final_export_epoch_disabling_cannot_return_download_replay(self):
        job = self.prepare_export(format="XLSX")
        self.build(job)
        key = uuid.uuid4()
        first = services.download(**self.common, job_id=job["id"], request_key=key)
        self.assertTrue(first["raw"])
        events = ExportEvent.objects.count()
        original = self.export_authority.projection_epoch
        calls = 0

        def epoch():
            nonlocal calls
            calls += 1
            result = original()
            if calls == 4:  # outer scope exits last, after the inner source boundary
                settings.FATWA_SELECTED_EXPORTS_ENABLED = False
            return result

        with override_settings(FATWA_SELECTED_EXPORTS_ENABLED=True):
            with patch.object(self.export_authority, "projection_epoch", side_effect=epoch):
                with self.assertRaises(cases.CaseConflict):
                    services.download(**self.common, job_id=job["id"], request_key=key)
        self.assertEqual(calls, 4)
        self.assertEqual(ExportEvent.objects.count(), events)
        self.assertEqual(
            services.download(**self.common, job_id=job["id"], request_key=key)["raw"],
            first["raw"],
        )

    def test_outer_final_export_epoch_cannot_replace_nested_source_policy(self):
        job = self.prepare_export()
        self.build(job)
        original = self.export_authority.projection_epoch
        calls = 0

        def epoch():
            nonlocal calls
            calls += 1
            result = original()
            if calls == 4:
                settings.FATWA_RESEARCH_WORKSPACE_RIGHTS = None
            return result

        with override_settings(FATWA_RESEARCH_WORKSPACE_RIGHTS=self.rights):
            with patch.object(self.export_authority, "projection_epoch", side_effect=epoch):
                with self.assertRaises(cases.CaseConflict):
                    self.download_export(job)
        self.assertEqual(calls, 4)
        self.assertFalse(ExportEvent.objects.filter(action="DOWNLOAD").exists())
        self.assertTrue(self.download_export(job)["raw"])

    def test_source_change_after_serialization_rolls_back_artifact_and_records_failure(self):
        job = self.prepare_export()
        original = services.archive

        def changed(**kw):
            result = original(**kw)
            self.rights.denied.add(("REFERENCE", "READ_METADATA"))
            return result

        with patch.object(services, "archive", side_effect=changed):
            result = self.build(job)
        self.assertEqual(result["state"], "FAILED")
        self.assertEqual(ExportArtifact.objects.count(), 0)
        self.assertEqual(ExportEvent.objects.filter(action="FAIL").count(), 1)

    def test_immutable_scope_history_artifact_and_database_lifecycle_guards(self):
        job = self.prepare_export()
        source = ExportJob.objects.get(pk=job["id"])
        malformed = [{"resource": source.selection[0]["resource"], "record_sha256": None}]
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExportJob.objects.create(
                case=source.case,
                provider_id=source.provider_id,
                subject_id=source.subject_id,
                request_key=uuid.uuid4(),
                case_revision=source.case_revision,
                evidence_version=source.evidence_version,
                selection=malformed,
                selection_sha256="0" * 64,
                format="JSON",
                include_files=False,
                expires_at=source.expires_at,
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExportJob.objects.filter(pk=job["id"]).update(format="CSV")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExportEvent.objects.filter(job_id=job["id"]).update(state="READY")
        with policy.boundary(**self.common) as (_, actor):
            with self.assertRaises(IntegrityError), transaction.atomic():
                services._record(
                    ExportJob.objects.get(pk=job["id"]),
                    actor,
                    self.directory,
                    action="READY",
                    state="READY",
                    request_key=uuid.uuid4(),
                )
        self.build(job)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExportArtifact.objects.filter(job_id=job["id"]).update(raw=b"changed")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExportEvent.objects.filter(job_id=job["id"]).delete()

    def test_secret_markers_in_source_text_are_rejected_not_silently_exported(self):
        # A real authorized file, not a forged export result.
        case = Case.objects.get(pk=self.receipt["case_id"])
        attached = attachments.upload(
            token=self.receipt["token"],
            raw=b"password=synthetic-private-value",
            filename="private.txt",
            media_type="text/plain",
            expected_revision=case.revision,
            synthetic_fixtures_only=True,
        )
        selected = Resource("ATTACHMENT", attached["id"], attached["sha256"])
        with self.assertRaisesMessage(cases.CaseConflict, "export_sensitive_marker"):
            self.prepare_export(selected=[selected], include_files=True)
        self.assertEqual(ExportArtifact.objects.count(), 0)

    def test_native_http_selection_preview_queue_build_download_csrf_and_signed_scope(self):
        self._native_http_export("JSONL")

    def test_native_http_xlsx_with_exact_permission_and_replay(self):
        self._native_http_export("XLSX")

    def test_native_http_parquet_with_exact_permission_and_replay(self):
        self._native_http_export("PARQUET")

    def _native_http_export(self, format):
        client = self.login()
        entry = client.get("/casework/staff/")
        self.assertEqual(entry.status_code, 200)
        desk = post(
            client,
            "/casework/staff/",
            {"action": "exports_open", "case_ref": self.receipt["public_ref"]},
        )
        self.assertEqual(desk.status_code, 200)
        desk = post(
            client,
            "/casework/staff/",
            {
                "action": "exports_search",
                "case_ref": self.receipt["public_ref"],
                "kind": "REFERENCE",
                "query": "فرع",
                "edition_id": str(self.catalog_id),
            },
        )
        self.assertEqual(desk.status_code, 200)
        fields = {
            "action": "exports_prepare",
            "case_ref": self.receipt["public_ref"],
            "state": hidden(desk, "state"),
            "selection": "0",
            "format": format,
            "include_files": "no",
        }
        self.assertEqual(client.post("/casework/staff/", fields).status_code, 403)
        bad = post(client, "/casework/staff/", {**fields, "state": fields["state"] + "tamper"})
        self.assertEqual(bad.status_code, 400)
        preview = post(client, "/casework/staff/", fields)
        self.assertEqual(preview.status_code, 200, preview.content[:200])
        job = ExportJob.objects.get()
        initial_scope = job.selection_sha256
        initial_selection = job.selection
        initial_events = ExportEvent.objects.count()
        (initial_section,) = RenderedPage(preview.content.decode()).root.find(
            "section", id="selected-export-job"
        )
        initial_codes = [node.text for node in initial_section.find("code")]
        self.assertGreater(len(initial_codes), 1)
        reopened_status = post(
            client,
            "/casework/staff/",
            {
                "action": "exports_job",
                "case_ref": self.receipt["public_ref"],
                "job_id": str(job.pk),
            },
        )
        self.assertEqual(reopened_status.status_code, 200)
        (status_section,) = RenderedPage(reopened_status.content.decode()).root.find(
            "section", id="selected-export-job"
        )
        scope_forms = []
        for form in status_section.find("form"):
            form_fields = {
                node.attrs["name"]: node.attrs["value"] for node in form.find("input")
            }
            if form_fields["action"] == "exports_preview":
                scope_forms.append(form_fields)
        self.assertEqual(len(scope_forms), 1)
        (scope_fields,) = scope_forms
        reopened_preview = post(client, "/casework/staff/", scope_fields)
        self.assertEqual(reopened_preview.status_code, 200)
        (reopened_section,) = RenderedPage(reopened_preview.content.decode()).root.find(
            "section", id="selected-export-job"
        )
        self.assertEqual([node.text for node in reopened_section.find("code")], initial_codes)
        self.assertIn(
            "exports_queue",
            [node.attrs["value"] for node in reopened_section.find("input", name="action")],
        )
        job.refresh_from_db()
        self.assertEqual(job.selection_sha256, initial_scope)
        self.assertEqual(job.selection, initial_selection)
        self.assertEqual(ExportEvent.objects.count(), initial_events)
        queued = post(
            client,
            "/casework/staff/",
            {
                "action": "exports_queue",
                "case_ref": self.receipt["public_ref"],
                "job_id": str(job.pk),
                "revision": "1",
                "request_key": str(uuid.uuid4()),
            },
        )
        self.assertEqual(queued.status_code, 200)
        built = post(
            client,
            "/casework/staff/",
            {
                "action": "exports_build",
                "case_ref": self.receipt["public_ref"],
                "job_id": str(job.pk),
                "request_key": str(uuid.uuid4()),
            },
        )
        self.assertEqual(built.status_code, 200)
        downloaded = post(
            client,
            "/casework/staff/",
            {
                "action": "exports_download",
                "case_ref": self.receipt["public_ref"],
                "job_id": str(job.pk),
                "request_key": str(uuid.uuid4()),
            },
        )
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded["Content-Type"], "application/zip")
        self.assertEqual(downloaded["X-Export-SHA256"], sha256(downloaded.content).hexdigest())
        self.assertIn("no-store", downloaded["Cache-Control"])
        self.assertEqual(downloaded["X-Export-Result"], "complete")
        files, _ = self.unpack(downloaded.content)
        self.assertIn("records." + format.lower(), files)
        if format in ("XLSX", "PARQUET"):
            decoded = (decode_xlsx(files["records.xlsx"]) if format == "XLSX"
                       else decode_parquet(files["records.parquet"]))
            self.assertEqual(len(decoded), 1)
            self.assertEqual(decoded[0]["metadata"]["heading_title"], self.heading.title_original)
            self.assertEqual(self.download_export({"id": str(job.pk)})["raw"], downloaded.content)
            self.export_authority.denied.add(("EXPORT_RECORD", "REFERENCE"))
            with self.assertRaises(cases.CaseConflict):
                self.download_export({"id": str(job.pk)})
        self.assertEqual(ExportEvent.objects.filter(action="DOWNLOAD").count(), 2 if format in ("XLSX", "PARQUET") else 1)

    def test_native_render_late_revocation_never_returns_earlier_source(self):
        client = self.login()
        from . import views

        original = views.render

        def revoke(*args, **kw):
            result = original(*args, **kw)
            self.export_authority.denied.add(("EXPORT_RECORD", "REFERENCE"))
            return result

        with patch.object(views, "render", side_effect=revoke):
            response = post(
                client,
                "/casework/staff/",
                {
                    "action": "exports_search",
                    "case_ref": self.receipt["public_ref"],
                    "kind": "REFERENCE",
                    "query": "فرع",
                    "edition_id": str(self.catalog_id),
                },
            )
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(self.heading.title_original.encode(), response.content)


    def test_outer_staff_session_cannot_return_revoked_selected_export_inventory(self):
        from apps.staff_sessions import middleware as session_middleware
        from apps.staff_sessions.authority import ReauthenticationRule, SessionAuthority

        from . import views

        class CurrentSession(SessionAuthority):
            hook = None

            def projection_epoch(self):
                return "synthetic-selected-export-session-v1"

            def permits(self, **values):
                if self.hook:
                    self.hook(values)
                return (
                    values["subject_id"] == "editor"
                    and values["action"] in {"ISSUE", "USE"}
                    and values["resource"]["subject_id"] == "editor"
                    and values["resource"]["surface"] == "CASEWORK"
                )

            def reauthentication(self, **values):
                return ReauthenticationRule(True, 90)

        # This legacy fixture directory has no production identity epoch.
        self.directory.projection_epoch = lambda: repr((self.directory.provider_id, sorted(self.directory.identities.items())))
        session = CurrentSession()
        middleware = [
            "apps.staff_sessions.middleware.SessionContext",
            "apps.data_privacy.integration.PrivacyResponses",
            *FEATURES["MIDDLEWARE"],
        ]
        original_render, original_final = views.render, session_middleware._check
        fields = dict(action="exports_search", case_ref=self.receipt["public_ref"],
                      kind="REFERENCE", query=self.heading.title_original, edition_id=str(self.catalog_id))
        before = list(ExportEvent.objects.values())
        with override_settings(
            FATWA_STAFF_SESSIONS_ENABLED=True,
            FATWA_STAFF_SESSION_RUNTIME_EPOCH="synthetic-selected-export-session-v1",
            FATWA_STAFF_SESSION_AUTHORITY=session,
            MIDDLEWARE=middleware,
        ):
            client = self.login()
            # Same exact query and current authority must work before revocation.
            self.assertContains(post(client, "/casework/staff/", fields), self.heading.title_original)
            for operation in ("EXPORT", "READ_METADATA", "FEATURE", "AUTHORITY"):
                armed = final_stage = fired = False

                def compose(*args, **kwargs):
                    nonlocal armed
                    result = original_render(*args, **kwargs)
                    armed = True
                    return result

                def final(*args, **kwargs):
                    nonlocal final_stage
                    final_stage = True
                    return original_final(*args, **kwargs)

                def revoke(values):
                    nonlocal fired
                    if armed and final_stage and not fired and values["action"] == "USE":
                        fired = True
                        if operation == "EXPORT":
                            self.export_authority.denied.add(("EXPORT_RECORD", "REFERENCE"))
                        elif operation == "READ_METADATA":
                            self.rights.denied.add(("REFERENCE", "READ_METADATA"))
                        elif operation == "FEATURE":
                            settings.FATWA_SELECTED_EXPORTS_ENABLED = False
                        else:
                            replacement = FixtureExportAuthority(self.receipt["public_ref"])
                            self.assertEqual(replacement.projection_epoch(), self.export_authority.projection_epoch())
                            settings.FATWA_SELECTED_EXPORTS_AUTHORITY = replacement

                with self.subTest(operation=operation):
                    session.hook = revoke
                    try:
                        with (
                            patch.object(views, "render", side_effect=compose),
                            patch.object(session_middleware, "_check", side_effect=final),
                        ):
                            response = post(client, "/casework/staff/", fields)
                        self.assertTrue(fired, "Actual final USE callback must execute after rendering")
                        self.assertEqual(response.status_code, 404)
                        self.assertNotContains(response, self.heading.title_original, status_code=404)
                        self.assertIn("no-store", response["Cache-Control"])
                    finally:
                        session.hook = None
                        self.export_authority.denied.clear()
                        self.rights.denied.clear()
                        settings.FATWA_SELECTED_EXPORTS_ENABLED = True
                        settings.FATWA_SELECTED_EXPORTS_AUTHORITY = self.export_authority
            self.assertContains(post(client, "/casework/staff/", fields), self.heading.title_original)
        self.assertEqual(list(ExportEvent.objects.values()), before)
        self.assertFalse(ExportJob.objects.exists())
        self.assertFalse(ExportArtifact.objects.exists())


    def test_outer_staff_session_cannot_release_revoked_export_preview_or_download(self):
        from apps.staff_sessions import middleware as session_middleware
        from apps.staff_sessions.authority import ReauthenticationRule, SessionAuthority

        class CurrentSession(SessionAuthority):
            hook = None

            def projection_epoch(self):
                return "synthetic-selected-export-result-session-v1"

            def permits(self, **values):
                if self.hook:
                    self.hook(values)
                return (
                    values["subject_id"] == "editor"
                    and values["action"] in {"ISSUE", "USE"}
                    and values["resource"]["subject_id"] == "editor"
                    and values["resource"]["surface"] == "CASEWORK"
                )

            def reauthentication(self, **values):
                return ReauthenticationRule(True, 90)

        self.directory.projection_epoch = lambda: repr((self.directory.provider_id, sorted(self.directory.identities.items())))
        session = CurrentSession()
        middleware = [
            "apps.staff_sessions.middleware.SessionContext",
            "apps.data_privacy.integration.PrivacyResponses",
            *FEATURES["MIDDLEWARE"],
        ]
        selected = self.transcript_resource()
        with override_settings(FATWA_SELECTED_EXPORTS_TTL_SECONDS=120):
            job = self.prepare_export(selected=[selected])
        ready = self.build(job)
        artifact = ExportArtifact.objects.get(job_id=job["id"], attempt=ready["attempt"])
        expected = bytes(artifact.raw)
        preview_fields = dict(action="exports_preview", case_ref=self.receipt["public_ref"], job_id=job["id"])
        original_final = session_middleware._check
        original_now = timezone.now
        with override_settings(
            FATWA_STAFF_SESSIONS_ENABLED=True,
            FATWA_STAFF_SESSION_RUNTIME_EPOCH="synthetic-selected-export-result-session-v1",
            FATWA_STAFF_SESSION_AUTHORITY=session,
            MIDDLEWARE=middleware,
        ):
            client = self.login()
            self.assertContains(post(client, "/casework/staff/", preview_fields), selected.sha256)
            for action in ("PREVIEW", "DOWNLOAD"):
                for operation in ("EXPORT", "READ_TEXT", "EXPIRY"):
                    final_stage = fired = False
                    key = str(uuid.uuid4())
                    fields = (preview_fields if action == "PREVIEW" else
                              {**preview_fields, "action": "exports_download", "request_key": key})
                    events_before = ExportEvent.objects.filter(job_id=job["id"]).count()

                    def final(lease, response):
                        nonlocal final_stage
                        # Establish the real completed response before the last
                        # outer session callback; not a mocked domain response.
                        self.assertEqual(response.status_code, 200)
                        if action == "PREVIEW":
                            self.assertIn(selected.sha256.encode(), response.content)
                        else:
                            self.assertEqual(response.content, expected)
                        final_stage = True
                        return original_final(lease, response)

                    def revoke(values):
                        nonlocal fired
                        if final_stage and not fired and values["action"] == "USE":
                            fired = True
                            if operation == "EXPORT":
                                self.export_authority.denied.add(("EXPORT_SENSITIVE", "TRANSCRIPT"))
                            elif operation == "READ_TEXT":
                                self.rights.denied.add(("TRANSCRIPT", "READ_TEXT"))

                    def now():
                        # Simulate the clock crossing the exact persisted job
                        # deadline only after the final USE callback executes.
                        if fired and operation == "EXPIRY":
                            return job_row.expires_at + timedelta(microseconds=1)
                        return original_now()

                    job_row = ExportJob.objects.get(pk=job["id"])
                    with self.subTest(action=action, operation=operation):
                        session.hook = revoke
                        try:
                            with (
                                patch.object(session_middleware, "_check", side_effect=final),
                                patch.object(timezone, "now", side_effect=now),
                            ):
                                response = post(client, "/casework/staff/", fields)
                            self.assertTrue(fired, "Actual final USE callback must execute")
                            self.assertEqual(response.status_code, 404)
                            self.assertNotContains(response, selected.sha256, status_code=404)
                            self.assertFalse(response.has_header("Content-Disposition"))
                            self.assertFalse(response.has_header("X-Export-SHA256"))
                            self.assertIn("no-store", response["Cache-Control"])
                        finally:
                            session.hook = None
                            self.export_authority.denied.clear()
                            self.rights.denied.clear()
                        # Download preparation is already committed before the
                        # outer middleware. Keep its audit event and exact replay
                        # instead of pretending delivery or rolling back history.
                        events_after = ExportEvent.objects.filter(job_id=job["id"]).count()
                        self.assertEqual(events_after, events_before + (action == "DOWNLOAD"))
                        restored = post(client, "/casework/staff/", fields)
                        self.assertEqual(restored.status_code, 200)
                        if action == "DOWNLOAD":
                            self.assertEqual(restored.content, expected)
                            self.assertEqual(restored["X-Export-SHA256"], artifact.sha256)
                            self.assertEqual(ExportEvent.objects.filter(job_id=job["id"]).count(), events_after)
                        else:
                            self.assertContains(restored, selected.sha256)
            # A real cancellation after response preparation must also win:
            # the case and policies are unchanged, but the exact job head is not.
            fields = {**preview_fields, "action": "exports_download",
                      "request_key": str(uuid.uuid4())}
            cancelled = False
            final_stage = False
            events_before = ExportEvent.objects.filter(job_id=job["id"]).count()

            def final_cancel(lease, response):
                nonlocal final_stage
                self.assertEqual(response.content, expected)
                final_stage = True
                return original_final(lease, response)

            def cancel(values):
                nonlocal cancelled
                if final_stage and not cancelled and values["action"] == "USE":
                    cancelled = True
                    current = services.status(**self.common, job_id=job["id"])
                    services.command(
                        **self.common, job_id=job["id"], action="CANCEL",
                        request_key=uuid.uuid4(), expected_revision=current["revision"],
                    )

            session.hook = cancel
            try:
                with patch.object(session_middleware, "_check", side_effect=final_cancel):
                    response = post(client, "/casework/staff/", fields)
            finally:
                session.hook = None
            self.assertTrue(cancelled)
            self.assertEqual(response.status_code, 404)
            self.assertFalse(response.has_header("X-Export-SHA256"))
            self.assertEqual(ExportEvent.objects.filter(job_id=job["id"]).count(), events_before + 2)
            self.assertEqual(services.status(**self.common, job_id=job["id"])["state"], "CANCELLED")
            self.assertEqual(post(client, "/casework/staff/", fields).status_code, 409)
        self.assertEqual(bytes(ExportArtifact.objects.get(pk=artifact.pk).raw), expected)


class ExportControlContextTests(SimpleTestCase):
    def test_selected_and_history_controls_keep_distinct_context_and_original_forms(self):
        first = {
            "id": "synthetic-job-1",
            "state_label": "synthetic state",
            "state": "PARTIAL",
            "attempt": 1,
            "revision": 4,
            "request_key": "synthetic-request-1",
            "can_queue": True,
            "can_build": False,
            "can_download": True,
            "can_cancel": True,
        }
        selected = {**first, "request_key": "synthetic-selected-request"}
        other = {
            **first,
            "id": "synthetic-job-2",
            "request_key": "synthetic-request-2",
            "attempt": 1,
            "state": "QUEUED",
            "revision": 7,
            "can_queue": False,
            "can_build": True,
            "can_download": False,
        }
        html = render_to_string(
            "selected_exports/desk.html",
            {
                "case_ref": "synthetic-case",
                "selected_job": selected,
                "jobs": [first, other],
                "csrf_token": "synthetic-csrf",
            },
        )
        page = RenderedPage(html).root
        groups = page.find("div", **{"class": "job-actions"})
        self.assertEqual(len(groups), 3)
        (selected_section,) = page.find("section", id="selected-export-job")
        self.assertIn(selected["id"], selected_section.text)
        action_fields = {
            "exports_job": (),
            "exports_queue": ("revision", "request_key"),
            "exports_build": ("request_key",),
            "exports_download": ("request_key",),
            "exports_cancel": ("revision", "request_key"),
        }
        action_names = set()
        group_labels = set()
        for group, job, context in zip(
            groups,
            (selected, first, other),
            ("المهمة المحددة", "المهام المحفوظة", "المهام المحفوظة"),
        ):
            self.assertEqual(group.attrs.get("role"), "group")
            self.assertIn(context, group.attrs["aria-label"])
            self.assertIn(job["id"], group.attrs["aria-label"])
            group_labels.add(group.attrs["aria-label"])
            seen = set()
            for form in group.find("form"):
                self.assertEqual(form.attrs, {"method": "post", "action": "/casework/staff/"})
                fields = {node.attrs["name"]: node.attrs["value"] for node in form.find("input")}
                action = fields["action"]
                seen.add(action)
                expected = {
                    "action": action,
                    "case_ref": "synthetic-case",
                    "job_id": job["id"],
                    "csrfmiddlewaretoken": "synthetic-csrf",
                    **{field: str(job[field]) for field in action_fields[action]},
                }
                self.assertEqual(fields, expected)
                (button,) = form.find("button", type="submit")
                name = button.attrs["aria-label"]
                self.assertTrue(name.startswith(button.text.strip()))
                self.assertIn(context, name)
                self.assertIn(job["id"], name)
                action_names.add(name)
            self.assertEqual(
                seen,
                {"exports_job", "exports_cancel"}
                | {
                    action
                    for action, flag in (
                        ("exports_queue", "can_queue"),
                        ("exports_build", "can_build"),
                        ("exports_download", "can_download"),
                    )
                    if job[flag]
                },
            )
        self.assertEqual(len(group_labels), 3)
        self.assertEqual(len(action_names), 11)
        ids = [node.attrs["id"] for node in page.find() if "id" in node.attrs]
        self.assertEqual(len(ids), len(set(ids)))

    def test_prepared_jobs_can_reopen_the_existing_preview_without_changing_scope(self):
        prepared = {
            "id": "prepared-job",
            "state": "PREPARED",
            "can_queue": True,
            "revision": 1,
            "request_key": "synthetic-key",
        }
        states = ("FAILED", "PARTIAL", "QUEUED", "RUNNING", "READY", "CANCELLED", "EXPIRED")
        other_jobs = [{**prepared, "id": state.lower(), "state": state} for state in states]
        blocked = {**prepared, "id": "not-confirmable", "can_queue": False}
        html = render_to_string(
            "selected_exports/desk.html",
            {
                "case_ref": "synthetic-case",
                "selected_job": prepared,
                "jobs": [prepared, *other_jobs, blocked],
                "csrf_token": "synthetic-csrf",
            },
        )
        groups = RenderedPage(html).root.find("div", **{"class": "job-actions"})
        self.assertEqual(len(groups), 10)
        labels = set()
        for position, group in enumerate(groups):
            previews = []
            for form in group.find("form"):
                fields = {
                    node.attrs["name"]: node.attrs["value"] for node in form.find("input")
                }
                if fields["action"] == "exports_preview":
                    previews.append((form, fields))
            if position not in (0, 1):
                self.assertEqual(previews, [])
                continue
            self.assertEqual(len(previews), 1)
            ((form, fields),) = previews
            self.assertEqual(form.attrs, {"method": "post", "action": "/casework/staff/"})
            self.assertEqual(
                fields,
                {
                    "action": "exports_preview",
                    "case_ref": "synthetic-case",
                    "job_id": "prepared-job",
                    "csrfmiddlewaretoken": "synthetic-csrf",
                },
            )
            (button,) = form.find("button", type="submit")
            label = button.attrs["aria-label"]
            self.assertTrue(label.startswith(button.text.strip()))
            self.assertIn(prepared["id"], label)
            labels.add(label)
        self.assertEqual(len(labels), 2)

    def test_selected_job_displays_its_own_format_and_requested_files_mode(self):
        for format_name in ("JSON", "CSV", "JSONL", "XLSX", "PARQUET"):
            for requested_files in (True, False):
                with self.subTest(format_name=format_name, requested_files=requested_files):
                    job = {
                        "id": "synthetic-selected-job",
                        "format": format_name,
                        "include_files": requested_files,
                    }
                    html = render_to_string(
                        "selected_exports/desk.html",
                        {"case_ref": "synthetic-case", "selected_job": job},
                    )
                    (section,) = RenderedPage(html).root.find("section", id="selected-export-job")
                    format_nodes = section.find("p", id="export-selected-format")
                    self.assertEqual(len(format_nodes), 1)
                    format_node = format_nodes[0]
                    (format_value,) = format_node.find("bdi")
                    self.assertEqual(format_value.text, format_name)
                    files_nodes = section.find("p", id="export-selected-files")
                    self.assertEqual(len(files_nodes), 1)
                    files_node = files_nodes[0]
                    expected = (
                        "طُلب تضمين الملفات المرتبطة؛ لا يعني ذلك أنها أدرجت فعلًا."
                        if requested_files
                        else "لم يُطلب تضمين الملفات المرتبطة."
                    )
                    self.assertEqual(expected, files_node.text)


    def test_saved_jobs_distinguish_requested_files_and_expiry_before_reopening(self):
        jobs = [
            {
                "id": "synthetic-with-files", "state_label": "prepared",
                "format": "CSV", "include_files": True, "attempt": 0,
                "completed": 0, "requested": 3,
                "expires_at": datetime(2030, 1, 2, 8, 15, tzinfo=datetime_timezone.utc),
            },
            {
                "id": "synthetic-data-only", "state_label": "partial",
                "format": "CSV", "include_files": False, "attempt": 1,
                "completed": 2, "requested": 3,
                "expires_at": datetime(2030, 1, 3, 10, 45, tzinfo=datetime_timezone.utc),
            },
        ]
        with timezone.override("UTC"):
            html = render_to_string(
                "selected_exports/desk.html",
                {"case_ref": "synthetic-case", "jobs": jobs},
            )
        articles = RenderedPage(html).root.find("article")
        self.assertEqual(len(articles), 2)
        for article, job, expected_mode in zip(
            articles, jobs,
            ("طُلب تضمين الملفات المرتبطة؛ لا يعني ذلك أنها أدرجت فعلًا.",
             "لم يُطلب تضمين الملفات المرتبطة."),
        ):
            with self.subTest(job=job["id"]):
                (identifier,) = article.find("code")
                self.assertEqual(identifier.text, job["id"])
                modes = article.find("p", **{"class": "export-history-files"})
                self.assertEqual(len(modes), 1)
                (mode,) = modes
                self.assertEqual(mode.text, expected_mode)
                deadlines = article.find("time")
                self.assertEqual(len(deadlines), 1)
                (deadline,) = deadlines
                self.assertEqual(deadline.attrs["datetime"], job["expires_at"].isoformat())
                self.assertEqual(deadline.attrs["dir"], "ltr")
                self.assertEqual(deadline.text, job["expires_at"].strftime("%Y-%m-%d %H:%M UTC"))
                self.assertIn(
                    f"مواد مكتملة فعليًا: {job['completed']} / {job['requested']}",
                    article.text,
                )

    def test_native_reset_keeps_tentative_selection_defaults_and_original_form_context(self):
        html = render_to_string(
            "selected_exports/desk.html",
            {
                "case_ref": "synthetic-case", "state": "opaque-synthetic-state",
                "csrf_token": "synthetic-csrf", "query": "original search",
                "rows": [{"title": "Same title", "kind": "REFERENCE"},
                         {"title": "Same title", "kind": "REFERENCE"}],
            },
        )
        page = RenderedPage(html).root
        (form,) = page.find("form", id="export-selection-form")
        self.assertEqual(form.attrs, {"method": "post", "action": "/casework/staff/", "id": "export-selection-form"})
        self.assertEqual(len(form.find("button", type="reset")), 1)
        (reset,) = form.find("button", type="reset")
        self.assertEqual(reset.text.strip(), "إعادة ضبط اختيار المواد والصيغة والملفات")
        self.assertEqual(reset.attrs, {"type": "reset"})
        self.assertEqual(len(form.find("button", type="submit")), 1)
        hidden_fields = {node.attrs["name"]: node.attrs["value"] for node in form.find("input", type="hidden")}
        self.assertEqual(hidden_fields, {"csrfmiddlewaretoken": "synthetic-csrf", "action": "exports_prepare",
                                        "case_ref": "synthetic-case", "state": "opaque-synthetic-state"})
        selections = form.find("input", type="checkbox")
        self.assertEqual([node.attrs for node in selections], [
            {"type": "checkbox", "name": "selection", "value": "0"},
            {"type": "checkbox", "name": "selection", "value": "1"},
        ])
        (formats,) = form.find("select", id="export-format")
        (files,) = form.find("select", id="export-files")
        self.assertEqual([node.attrs["value"] for node in formats.find("option")], ["JSON", "CSV", "JSONL", "XLSX", "PARQUET"])
        self.assertEqual([node.attrs["value"] for node in files.find("option")], ["no", "yes"])
        self.assertTrue(all("selected" not in node.attrs for node in formats.find("option") + files.find("option")))
        self.assertEqual(len(page.find("button", type="reset")), 1)
        (query,) = page.find("input", id="export-query")
        self.assertEqual(query.attrs["value"], "original search")
        self.assertNotIn(query, form.find("input"))

    def test_no_tentative_rows_has_no_reset_control(self):
        html = render_to_string("selected_exports/desk.html", {"case_ref": "synthetic-case", "rows": []})
        page = RenderedPage(html).root
        self.assertEqual(page.find("form", id="export-selection-form"), [])
        self.assertEqual(page.find("button", type="reset"), [])

class ExportFormatRoundtripTests(SimpleTestCase):
    def test_all_formats_preserve_exact_nested_neutral_records(self):
        from .serialization import data_file

        rows = [
            dict(
                ordinal=i,
                kind="REFERENCE",
                identifier=f"synthetic-{i}",
                version_sha256="a" * 64,
                metadata={
                    "title": "\u0639\u064e\u0631\u064e\u0628\u0650\u064a\u064c",
                    "lines": "\r\n\r\n  text\rnext\nlast\u2028tail",
                    "empty": "",
                },
                content={"values": [None, True, False, 0, -42, [], {}, ["x", ""]]},
                relationships=[{"link": "synthetic"}],
                files=[],
            )
            for i in range(2)
        ]

        def strict_json(value):
            return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

        for format_name in ("JSON", "JSONL", "CSV", "XLSX", "PARQUET"):
            with self.subTest(format=format_name):
                name, raw = data_file(format_name, rows)
                self.assertEqual((name, raw), data_file(format_name, rows))
                if format_name == "JSON":
                    payload = json.loads(raw)
                    self.assertEqual(payload["schema"], "selected-export-records.v1")
                    decoded = payload["records"]
                elif format_name == "JSONL":
                    lines = raw.split(b"\n")
                    self.assertEqual(lines[-1], b"")
                    self.assertEqual(len(lines), len(rows) + 1)
                    decoded = [json.loads(line) for line in lines[:-1]]
                elif format_name == "XLSX":
                    self.assertEqual(name, "records.xlsx")
                    decoded = decode_xlsx(raw)
                elif format_name == "PARQUET":
                    self.assertEqual(name, "records.parquet")
                    decoded = decode_parquet(raw)
                else:
                    previous_limit = csv.field_size_limit(2 * 1024 * 1024)
                    try:
                        decoded = [
                            {key: json.loads(value) for key, value in record.items()}
                            for record in csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))
                        ]
                    finally:
                        csv.field_size_limit(previous_limit)
                self.assertEqual(strict_json(decoded), strict_json(rows))
                for record in decoded:
                    values = record["content"]["values"]
                    self.assertIs(type(values[1]), bool)
                    self.assertIs(type(values[2]), bool)
                    self.assertIs(type(values[3]), int)
                    self.assertIs(type(values[4]), int)

    def test_new_jsonl_data_scope_bound_counts_actual_arabic_utf8_without_truncation(self):
        rows = [dict(ordinal=i, kind="TRANSCRIPT", identifier=f"synthetic-{i}",
                     version_sha256="a" * 64, metadata={},
                     content={"question": None, "answer": {"text": "ع" * 65536,
                                                            "start_ms": 0, "end_ms": 1}},
                     relationships=[], files=[]) for i in range(17)]
        near = rows[:15]
        serialization.validate_new_data_scope("JSONL", near)
        old = serialization.data_file("JSONL", rows)[1]
        self.assertGreater(len(old), serialization.MAX_FILE_BYTES)
        self.assertEqual([json.loads(line) for line in old.split(b"\n")[:-1]], rows)
        with self.assertRaisesRegex(cases.CaseConflict, "export_serialization_bound"):
            serialization.validate_new_data_scope("JSONL", rows)
        self.assertEqual(serialization.data_file("JSONL", rows)[1], old)

    def test_xlsx_inline_cells_fail_closed_at_excel_utf16_and_escape_boundaries(self):
        def record(value):
            return dict(ordinal=1, kind="REFERENCE", identifier="synthetic",
                        version_sha256="a" * 64, metadata=value, content=None,
                        relationships=[], files=[])
        # Canonical JSON quotes count in the Excel 32767 UTF-16-unit limit.
        for value in ("a" * 32765, "😀" * 16382 + "a",
                      "=SUM(1,2) & <tag>َ\r\n", "\u0000\u0001"):
            row = record(value)
            self.assertEqual(decode_xlsx(serialization.data_file("XLSX", [row])[1]), [row])
        for value in ("a" * 32766, "😀" * 16383, "￾", "􏿿",
                      "ambiguous _x0041_ text", {"key_x005F_": "value"}):
            with self.subTest(value=repr(value)[:100]), self.assertRaises(cases.CaseConflict):
                serialization.data_file("XLSX", [record(value)])
        for value in ("password=SECRET_TEST", "x" * 32700 + "://user:secret@host",
                      "scheme://user:literal@host"):
            with self.assertRaises(cases.CaseConflict):
                serialization.data_file("XLSX", [record(value)])
        with self.assertRaises(cases.CaseConflict):
            serialization.data_file("XLSX", [record("short")] * 21)

    def test_xlsx_total_xml_bound_prevents_oversized_archive(self):
        rows = [dict(ordinal=n, kind="REFERENCE", identifier="synthetic",
                     version_sha256="a" * 64, metadata="&" * 32765,
                     content="&" * 32765, relationships=[], files=[])
                for n in range(20)]
        with self.assertRaises(cases.CaseConflict):
            serialization.data_file("XLSX", rows)

    def test_parquet_empty_artifact_retains_schema_and_is_deterministic(self):
        name, raw = serialization.data_file("PARQUET", [])
        self.assertEqual(name, "records.parquet")
        self.assertEqual(decode_parquet(raw), [])
        self.assertEqual(serialization.data_file("PARQUET", []), (name, raw))

    def test_parquet_fails_closed_on_scalar_type_coercion_and_secret_marker(self):
        record = dict(ordinal=1, kind="REFERENCE", identifier="synthetic",
                      version_sha256="a" * 64, metadata={}, content=None,
                      relationships=[], files=[])
        serialization.data_file("PARQUET", [record])
        for change in ({"ordinal": True}, {"kind": 12}, {"identifier": None},
                       {"metadata": {"secret": "password=SYNTHETIC_TOKEN"}}):
            with self.subTest(change=change), self.assertRaises(cases.CaseConflict):
                serialization.data_file("PARQUET", [{**record, **change}])

    def test_parquet_rejects_oversized_arabic_payload_without_truncation(self):
        rows = [dict(ordinal=i, kind="TRANSCRIPT", identifier=f"synthetic-{i}",
                     version_sha256="a" * 64, metadata={},
                     content={"answer": {"text": "ع" * 65536}}, relationships=[], files=[])
                for i in range(17)]
        self.assertEqual(decode_parquet(serialization.data_file("PARQUET", rows[:15])[1]), rows[:15])
        with self.assertRaisesRegex(cases.CaseConflict, "export_serialization_bound"):
            serialization.validate_new_data_scope("PARQUET", rows)
        with self.assertRaises(cases.CaseConflict):
            serialization.data_file("PARQUET", rows[:1] * 21)

    def test_parquet_runtime_version_mismatch_is_fail_closed(self):
        import pyarrow as pa

        with patch.object(pa, "__version__", "different-writer"):
            with self.assertRaisesRegex(cases.CaseConflict, "export_parquet_runtime"):
                serialization.data_file("PARQUET", [])

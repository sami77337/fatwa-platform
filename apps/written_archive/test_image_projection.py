"""Native synthetic-only private archive image placement and current access."""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image, PngImagePlugin

from apps.casework import services as cases
from apps.written_archive import image_projection, services
from apps.written_archive.models import ArchiveBatch, ArchiveRecord, ArchiveReviewEvent
from apps.written_archive.test_support import A, B, configured, example
from apps.written_archive.tests import DOMAIN_MODELS
from tools.written_fatwa_preview.test_bundle import package


class ImageAuthority(image_projection.ImageReadAuthority):
    def __init__(self):
        self.deadline = timezone.now() + timedelta(minutes=20)
        self.denied = False
        self.calls = []
        self.hook = None

    def projection_epoch(self):
        return repr((self.denied, self.deadline.isoformat()))

    def authorize(self, **value):
        self.calls.append(value)
        if self.hook:
            self.hook(value)
        if (not self.denied and value["action"] == "IMAGE_READ"
                and value["role"] == "ORGANIZER"
                and value["subject_id"] == "operator"
                and value["auth_epoch"] == "epoch-1"):
            return self.deadline
        return None


class ArchiveImageProjectionTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.common, self.store, self.scanner = self.enterContext(configured())
        self.authority = ImageAuthority()
        self.enterContext(override_settings(FATWA_WRITTEN_ARCHIVE_IMAGE_ENABLED=True,
                                           FATWA_WRITTEN_ARCHIVE_IMAGE_AUTHORITY=self.authority))
        manifest, files, _ = example()
        buffer = BytesIO()
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("fixture_private", "fixture_hidden_metadata")
        Image.new("RGB", (5, 3), "red").save(buffer, format="PNG", pnginfo=metadata)
        files["assets/A.png"] = buffer.getvalue()
        self.files = files
        raw = package(manifest, files)
        self.batch = services.stage(**self.common, namespace=A, raw=raw)
        self.row = ArchiveRecord.objects.get(batch_id=self.batch["id"], source_row_id="000001")
        self.exact = {
            **self.common, "subject_id": "operator", "namespace": A,
            "producer_batch_id": self.batch["producer_batch_id"], "raw_sha256": self.batch["raw_sha256"],
            "receipt_digest": self.batch["receipt_digest"], "source_row_id": self.row.source_row_id,
            "record_sha256": self.row.record_sha256, "section": "question", "block_id": "q2",
            "asset_id": "A", "asset_sha256": sha256(files["assets/A.png"]).hexdigest(),
        }

    def project(self, **changes):
        return image_projection.read_image(**{**self.exact, **changes})

    def test_exact_question_answer_placement_private_derivative_only(self):
        models = (*DOMAIN_MODELS, ArchiveBatch, ArchiveRecord, ArchiveReviewEvent)
        before = [model.objects.count() for model in models]
        scans = len(self.scanner.calls)
        result = self.project()
        self.assertEqual(result["media_type"], "image/png")
        self.assertEqual(result["projection_kind"], "PRIVATE_RASTER_DERIVATIVE")
        self.assertEqual(result["asset_sha256"], self.exact["asset_sha256"])
        self.assertEqual(result["derivative_sha256"], sha256(result["image"]).hexdigest())
        self.assertNotEqual(result["image"], self.files["assets/A.png"])
        self.assertNotIn(b"fixture_hidden_metadata", result["image"])
        self.assertNotIn("path", result)
        self.assertNotIn("url", result)
        self.assertNotIn("raw", result)
        self.assertEqual(result["section"], "question")
        self.assertEqual(result["block_id"], "q2")
        self.assertEqual(result["block_ordinal"], 2)
        self.assertTrue(result["image"].startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        for claim in ("source_rights_verified", "scientific_approval", "publication_authorized"):
            self.assertIs(result[claim], False)
        other = self.project(section="answer", block_id="a3")
        self.assertEqual(other["block_ordinal"], 3)
        self.assertEqual(other["image"], result["image"])
        self.assertEqual([model.objects.count() for model in models], before)
        self.assertGreater(len(self.scanner.calls), scans)
        grant = self.authority.calls[0]["resource"]
        self.assertEqual(grant["batch_id"], self.batch["id"])
        self.assertEqual(grant["record_id"], str(self.row.pk))
        self.assertEqual(grant["raw_sha256"], self.exact["raw_sha256"])
        self.assertEqual(grant["block_id"], "q2")

    def test_wrong_batch_namespace_digests_record_placement_and_asset_denied(self):
        for changes in (
            {"namespace": B}, {"producer_batch_id": "other"}, {"raw_sha256": "a"*64},
            {"receipt_digest": "b"*64}, {"record_sha256": "c"*64}, {"source_row_id": "000002"},
            {"section": "answer"}, {"block_id": "q1"}, {"block_id": "a3"},
            {"asset_id": "B"}, {"asset_sha256": "d"*64}, {"section": "title"},
        ):
            with self.subTest(changes=changes), self.assertRaises(cases.CaseConflict):
                self.project(**changes)

    def test_current_independent_authority_store_grants_identity_and_scan(self):
        with override_settings(FATWA_WRITTEN_ARCHIVE_IMAGE_ENABLED=False):
            with self.assertRaises(cases.CaseConflict): self.project()
        with override_settings(FATWA_WRITTEN_ARCHIVE_IMAGE_AUTHORITY=None):
            with self.assertRaises(cases.CaseConflict): self.project()
        with self.assertRaises(cases.CaseConflict): self.project(subject_id="admin")
        self.authority.denied = True
        with self.assertRaises(cases.CaseConflict): self.project()
        self.authority.denied = False
        self.store.denied.add("READ_RECORD")
        with self.assertRaises(cases.CaseConflict): self.project()
        self.store.denied.clear()
        original = self.common["provider"].identities["operator"]
        self.common["provider"].identities["operator"] = replace(original, active=False)
        with self.assertRaises(cases.CaseConflict): self.project()
        self.common["provider"].identities["operator"] = original
        self.scanner.changes = {"complete": False}
        with self.assertRaises(cases.CaseConflict): self.project()
        self.scanner.changes = {}
        self.assertEqual(self.project()["status"], "REVIEW_REQUIRED")

    def test_authority_or_scan_revoked_after_derivation_before_disclosure(self):
        actual = image_projection.project_raster
        def revoke(*args, **kwargs):
            image = actual(*args, **kwargs)
            self.authority.denied = True
            return image
        with patch.object(image_projection, "project_raster", side_effect=revoke):
            with self.assertRaises(cases.CaseConflict): self.project()
        self.authority.denied = False
        original = image_projection.services._existing_blocked_or_unavailable
        revoked = False
        def blocked(digest, selected):
            return revoked or original(digest, selected)
        def revoke_scan(*args, **kwargs):
            nonlocal revoked
            image = actual(*args, **kwargs)
            revoked = True
            return image
        with patch.object(image_projection.services, "_existing_blocked_or_unavailable", side_effect=blocked), \
             patch.object(image_projection, "project_raster", side_effect=revoke_scan):
            with self.assertRaises(cases.CaseConflict): self.project()


    def test_retained_native_final_guard_rejects_revoked_image_grant(self):
        # Isolate the existing final guard registration without claiming an
        # HTTP route/session fixture. Its closure must include image policy pins.
        registered = []
        actual = services._retain_response
        def capture(scope, receipt):
            # Intentionally simulate the captured session-enabled mode only
            # for this closure unit test; the real MFA HTTP tests exercise
            # actual RequestDirectory binding and response middleware.
            scope.session_required = True
            with patch.object(services.sessions, "enabled", return_value=True), \
                 patch.object(services.sessions, "retain_final_guard",
                              side_effect=lambda guard, **kw: registered.append(guard)):
                actual(scope, receipt)

        with patch.object(services, "_retain_response", side_effect=capture):
            self.project()
        self.assertEqual(len(registered), 1)
        with patch.object(services.sessions, "enabled", return_value=True):
            registered[0]()
            self.authority.denied = True
            with self.assertRaises(cases.CaseConflict):
                registered[0]()

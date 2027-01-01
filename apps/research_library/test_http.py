"""Integrated forms, actual byte routes and complete rendered-response boundaries."""

import uuid
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlencode

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.template.loader import render_to_string
from django.test import (
    Client,
    RequestFactory,
    SimpleTestCase,
    TransactionTestCase,
    override_settings,
)
from django.test.client import encode_multipart
from django.urls import reverse
from django.utils import timezone

from apps.delivery_queue.services import synthetic_queue_atomic
from apps.library_preview import services as preview
from apps.library_preview.policy import PreviewPolicy
from tests.casework.test_http import hidden, post

from . import editor, public, services, views
from .models import LibraryDecision, LibraryItem, LibraryVersion
from .test_support import FEATURES, LibraryFixture, payload, video


@override_settings(**FEATURES)
class LibraryHTTPTests(LibraryFixture, TransactionTestCase):
    def login(self, subject="editor"):
        client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        login = client.get("/casework/staff/login/")
        credential = {
            "editor": "synthetic-editor-credential-32-characters",
            "other": "synthetic-reviewer-credential-32-characters",
            "publisher": "synthetic-publisher-credential-32-characters",
        }[subject]
        self.assertEqual(
            post(client, "/casework/staff/login/", {"credential": credential}, login).status_code,
            303,
        )
        return client, client.get("/casework/staff/")

    def action(self, client, page, action, **fields):
        values = {
            "csrfmiddlewaretoken": hidden(page, "csrfmiddlewaretoken"),
            "action": action,
            "case_ref": self.receipt["public_ref"],
            **fields,
        }
        return client.post(
            "/casework/staff/",
            urlencode(values, doseq=True),
            content_type="application/x-www-form-urlencoded",
        )

    def test_public_catalog_reaches_enabled_requester_and_released_library(self):
        from apps.casework.models import Case

        released = self.release(
            self.write(payload=payload(title="عنوان عام مصرح به")), uses=["PUBLIC_METADATA"]
        )
        self.write(payload=payload(title="عنوان خاص غير مصرح به"))
        client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        count = Case.objects.count()
        catalog = client.get(reverse("library_preview:index"))
        self.assertContains(catalog, f'href="{reverse("casework_intake")}"')
        self.assertContains(catalog, "إرسال سؤال تجريبي")
        self.assertContains(catalog, f'href="{reverse("research_library:index")}"')
        self.assertContains(catalog, "المصادر والنسخ المتاحة")
        self.assertNotContains(catalog, "/casework/staff/")
        self.assertEqual(client.cookies, {})
        intake = client.get(reverse("casework_intake"))
        self.assertContains(intake, 'name="question"')
        self.assertContains(intake, "لا تستخدم بيانات حقيقية")
        library = client.get(reverse("research_library:index"))
        self.assertContains(library, "عنوان عام مصرح به")
        self.assertNotContains(library, "عنوان خاص غير مصرح به")
        self.assertNotContains(library, self.receipt["public_ref"])
        self.assertContains(library, reverse("research_library:detail", args=[released["public_id"], 1]))
        self.assertEqual(Case.objects.count(), count)

    def test_catalog_destination_links_close_with_independent_feature_flags(self):
        client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        intake, library = reverse("casework_intake"), reverse("research_library:index")
        for flags, unavailable, available, status in (
            ({"FATWA_CASEWORK_WEB_ENABLED": False}, intake, library, 503),
            ({"FATWA_RESEARCH_LIBRARY_ENABLED": False}, library, intake, 404),
            ({"FATWA_RESEARCH_LIBRARY_PUBLIC_ENABLED": False}, library, intake, 404),
            ({"FATWA_RESEARCH_LIBRARY_AUTHORITY": None}, library, intake, 404),
        ):
            with self.subTest(flags=flags), override_settings(**flags):
                catalog = client.get(reverse("library_preview:index"))
                self.assertNotContains(catalog, f'href="{unavailable}"')
                self.assertContains(catalog, f'href="{available}"')
                self.assertEqual(client.get(unavailable).status_code, status)

    def test_missing_destination_routes_are_not_invented(self):
        from apps.library_preview import navigation

        with override_settings(ROOT_URLCONF="apps.library_preview.routes"):
            self.assertEqual(navigation.requester_intake_url(), "")
            self.assertEqual(navigation.research_materials_url(), "")

    def test_actual_native_create_independent_review_release_reader_and_download(self):
        client, home = self.login()
        opened = self.action(client, home, "rl_open")
        self.assertContains(opened, "إضافة مادة ومصدرها")
        values = {k: v for k, v in payload().items() if k != "synthetic"}
        raw = "نص ملف اصطناعي\r\nدون تعديل".encode()
        saved = client.post(
            "/casework/staff/",
            {
                "csrfmiddlewaretoken": hidden(opened, "csrfmiddlewaretoken"),
                "action": "rl_save",
                "case_ref": self.receipt["public_ref"],
                "namespace": "native-library",
                "external_id": "native-book",
                "revision": "1",
                "evidence_version": "1",
                "expected_version": "0",
                "request_key": str(uuid.uuid4()),
                **values,
                "source_file": SimpleUploadedFile("native.txt", raw, content_type="text/plain"),
            },
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        version = LibraryVersion.objects.get()
        self.assertContains(saved, "الملف محفوظ، ولم تُتح قراءة")
        self.assertEqual(client.get(f"/casework/staff/library/{version.pk}/file/").status_code, 404)
        for subject, command, count, minutes, uses in (
            ("other", "REVIEW", 0, 0, []),
            ("publisher", "APPROVE", 1, 30, sorted(services.USES)),
            ("publisher", "RELEASE", 2, 15, []),
        ):
            reviewer, page = self.login(subject)
            detail = self.action(reviewer, page, "rl_item", version_id=str(version.pk))
            self.assertEqual(detail.status_code, 200, detail.content)
            result = self.action(
                reviewer,
                detail,
                "rl_decide",
                version_id=str(version.pk),
                command=command,
                expected_actions=str(count),
                revision="1",
                evidence_version="1",
                request_key=str(uuid.uuid4()),
                note="مراجعة بشرية مستقلة للنسخة والحقوق",
                minutes=str(minutes),
                uses=uses,
                confirmed="yes",
            )
            self.assertEqual(result.status_code, 200, result.content)
        download = client.get(f"/casework/staff/library/{version.pk}/download/")
        self.assertEqual(download.content, raw)
        self.assertIn("attachment", download["Content-Disposition"])
        public_client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        url = f"/library-preview/materials/{version.item.public_id}/1/"
        response = public_client.get(url)
        self.assertContains(response, payload()["title"])
        self.assertNotContains(response, self.receipt["public_ref"])
        self.assertNotContains(response, payload()["rights_basis"])
        self.assertEqual(public_client.get(url + "file/?download=1").content, raw)
        self.assertEqual(public_client.head(url + "file/").content, b"")

    def test_public_metadata_without_file_rights_shows_no_play_or_download_controls(self):
        row = self.release(
            self.write(
                payload=payload("VIDEO"),
                file_bytes=video(),
                filename="test.webm",
                media_type="video/webm",
            ),
            uses=["PUBLIC_METADATA"],
        )
        client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        url = f"/library-preview/materials/{row['public_id']}/1/"
        page = client.get(url)
        self.assertContains(page, "لا يوجد ملف مصرح بفتحه")
        self.assertNotContains(page, "<video")
        self.assertNotContains(page, "تنزيل الملف")
        self.assertEqual(client.get(url + "file/").status_code, 404)
        self.assertEqual(client.get(url + "file/?download=1").status_code, 404)

    def test_browser_empty_file_control_creates_new_version_without_replacing_original(self):
        raw = b"synthetic original with preserved line endings\r\n"
        original = self.release(
            self.write(
                file_bytes=raw, filename="original.txt", media_type="text/plain"
            )
        )
        client, page = self.login()
        editing = self.action(client, page, "rl_edit", version_id=original["version_id"])
        self.assertContains(editing, 'id="library-save"')
        values = {
            "csrfmiddlewaretoken": hidden(editing, "csrfmiddlewaretoken"),
            "action": "rl_save",
            "case_ref": self.receipt["public_ref"],
            "namespace": original["namespace"],
            "external_id": original["external_id"],
            "revision": "1",
            "evidence_version": "1",
            "expected_version": "1",
            "request_key": str(uuid.uuid4()),
            **{key: value for key, value in payload().items() if key != "synthetic"},
            "title": "نسخة ثانية مستقلة بلا استبدال ملف الأصل",
            "edition_label": "نسخة ثانية",
        }
        boundary = "NativeEmptyFileControl"
        ending = f"--{boundary}--\r\n".encode()
        # Chromium includes this part for an untouched optional file input.
        # Django places it in POST as an empty string, not in FILES.
        empty_file = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="source_file"; '
            'filename=""\r\nContent-Type: application/octet-stream\r\n\r\n\r\n'
        ).encode()
        body = encode_multipart(boundary, values)
        self.assertTrue(body.endswith(ending))
        body = body[: -len(ending)] + empty_file + ending
        response = client.post(
            "/casework/staff/", body, content_type=f"multipart/form-data; boundary={boundary}"
        )
        self.assertEqual(response.status_code, 200, response.content)
        first = LibraryVersion.objects.get(pk=original["version_id"])
        second = LibraryVersion.objects.get(item=first.item, number=2)
        self.assertEqual(second.previous_id, first.pk)
        self.assertEqual(second.blob_id, first.blob_id)
        self.assertEqual(second.filename, first.filename)
        self.assertEqual(first.payload, payload())
        self.assertEqual(second.payload["title"], values["title"])
        self.assertFalse(second.decisions.exists())
        self.assertEqual(
            client.get(f"/casework/staff/library/{second.pk}/file/").status_code, 404
        )
        self.assertEqual(
            client.get(f"/casework/staff/library/{first.pk}/file/").content, raw
        )
        public_url = f"/library-preview/materials/{first.item.public_id}/1/"
        self.assertEqual(client.get(public_url + "file/").content, raw)
        self.assertEqual(client.get(public_url.replace("/1/", "/2/")).status_code, 404)
        replay = client.post(
            "/casework/staff/", body, content_type=f"multipart/form-data; boundary={boundary}"
        )
        self.assertEqual(replay.status_code, 200, replay.content)
        self.assertEqual(LibraryVersion.objects.filter(item=first.item).count(), 2)
        first.item.case.refresh_from_db()
        self.assertEqual(first.item.case.revision, 1)
        self.assertEqual(first.item.case.evidence_version, 1)

    def test_no_file_form_rejects_nonempty_duplicate_and_file_text_ambiguity(self):
        client, page = self.login()
        values = {
            "csrfmiddlewaretoken": hidden(page, "csrfmiddlewaretoken"),
            "action": "rl_save",
            "case_ref": self.receipt["public_ref"],
            "namespace": "native-empty-file-validation",
            "external_id": "test-source",
            "revision": "1",
            "evidence_version": "1",
            "expected_version": "0",
            "request_key": str(uuid.uuid4()),
            **{key: value for key, value in payload().items() if key != "synthetic"},
        }
        for source in (
            "not-a-file",
            ["", ""],
            ["", SimpleUploadedFile("test.txt", b"synthetic", content_type="text/plain")],
        ):
            with self.subTest(source=type(source).__name__):
                response = client.post("/casework/staff/", {**values, "source_file": source})
                self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(LibraryItem.objects.exists())
        self.assertFalse(LibraryVersion.objects.exists())

    def test_read_permission_is_independent_from_download_permission(self):
        row = self.release(
            self.write(
                file_bytes=b"readable synthetic", filename="readable.txt", media_type="text/plain"
            ),
            uses=["READ", "PUBLIC_METADATA", "PUBLIC_CONTENT"],
        )
        client, _ = self.login()
        self.assertEqual(
            client.get(f"/casework/staff/library/{row['version_id']}/file/").status_code, 200
        )
        self.assertEqual(
            client.get(f"/casework/staff/library/{row['version_id']}/download/").status_code,
            404,
        )
        url = f"/library-preview/materials/{row['public_id']}/1/file/"
        self.assertEqual(client.get(url).status_code, 200)
        self.assertEqual(client.get(url + "?download=1").status_code, 404)

    def test_native_staff_audio_name_tracks_exact_readable_version(self):
        from apps.answer_media.tests import audio_fixture

        audio = audio_fixture()
        title = 'تسجيل "مراجع" & مستقل'
        row = self.write(
            payload=payload("AUDIO", title=title),
            file_bytes=audio["raw"],
            filename="library-audio.wav",
            media_type=audio["media_type"],
        )
        client, page = self.login()
        selected = self.action(client, page, "rl_item", version_id=row["version_id"])
        self.assertNotContains(selected, "<audio ")
        self.approve(row, uses=["READ"])
        selected = self.action(client, page, "rl_item", version_id=row["version_id"])
        self.assertContains(selected, 'aria-label="تسجيل &quot;مراجع&quot; &amp; مستقل"')
        audio_response = client.get(f"/casework/staff/library/{row['version_id']}/file/")
        self.assertEqual(audio_response.status_code, 200)
        self.assertEqual(audio_response.content, audio["raw"])
        self.assertEqual(
            client.get(f"/casework/staff/library/{row['version_id']}/download/").status_code,
            404,
        )

    def test_native_staff_video_name_tracks_exact_readable_version(self):
        raw = video()
        title = 'تسجيل مرئي "مراجع" & مستقل'
        row = self.write(
            payload=payload("VIDEO", title=title),
            file_bytes=raw,
            filename="library-video.webm",
            media_type="video/webm",
        )
        client, page = self.login()
        selected = self.action(client, page, "rl_item", version_id=row["version_id"])
        self.assertNotContains(selected, "<video ")
        self.approve(row, uses=["READ"])
        selected = self.action(client, page, "rl_item", version_id=row["version_id"])
        self.assertContains(selected, 'aria-label="تسجيل مرئي &quot;مراجع&quot; &amp; مستقل"')
        response = client.get(f"/casework/staff/library/{row['version_id']}/file/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, raw)
        self.assertEqual(
            client.get(f"/casework/staff/library/{row['version_id']}/download/").status_code,
            404,
        )

    def test_csrf_unknown_fields_disable_and_remote_boundaries(self):
        client, page = self.login()
        self.assertEqual(
            client.post(
                "/casework/staff/", {"action": "rl_open", "case_ref": self.receipt["public_ref"]}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.action(client, page, "rl_open", provider_id="self-granted").status_code, 400
        )
        with override_settings(FATWA_RESEARCH_LIBRARY_ENABLED=False):
            self.assertEqual(self.action(client, page, "rl_open").status_code, 409)
        self.assertEqual(
            Client(REMOTE_ADDR="192.0.2.1", HTTP_HOST="127.0.0.1")
            .get("/library-preview/materials/")
            .status_code,
            403,
        )
        self.assertEqual(client.post("/library-preview/materials/").status_code, 405)

    def test_late_native_render_withdrawal_rolls_back_and_returns_no_source(self):
        row = self.approve(
            self.write(file_bytes=b"private-file", filename="private.txt", media_type="text/plain")
        )
        client, page = self.login()
        original_render = editor.render

        def revoked(*args, **kwargs):
            self.decide(row, "WITHDRAW")
            return original_render(*args, **kwargs)

        with patch.object(editor, "render", revoked):
            response = self.action(client, page, "rl_item", version_id=row["version_id"])
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(payload()["title"].encode(), response.content)
        self.assertFalse(LibraryDecision.objects.filter(action="WITHDRAW").exists())

    def test_late_public_render_permission_revocation_discards_all_html(self):
        row = self.release(
            self.write(file_bytes=b"public-file", filename="public.txt", media_type="text/plain")
        )
        original_render = views.render

        def revoked(*args, **kwargs):
            self.authority.denied.add("RELEASE")
            return original_render(*args, **kwargs)

        with patch.object(views, "render", revoked):
            response = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1").get(
                f"/library-preview/materials/{row['public_id']}/1/"
            )
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(payload()["title"].encode(), response.content)

    def test_current_material_pins_absence_against_late_callback_insert(self):
        count = 0

        def insert_after_lookup(values):
            nonlocal count
            if values["action"] == "VIEW" and values["external_id"] == "absent":
                count += 1
                if count == 2:
                    self.write(external_id="absent")

        self.authority.hook = insert_after_lookup
        with self.assertRaisesRegex(Exception, "library_head_changed"):
            services.current_material(
                **self.common, namespace="synthetic-library", external_id="absent"
            )
        self.assertFalse(LibraryItem.objects.exists())

    def test_reader_composes_only_under_the_verified_owned_queue_transaction(self):
        row = self.release(self.write(), uses=["PUBLIC_METADATA"])
        with synthetic_queue_atomic():
            with public.public_projection() as snapshot:
                self.assertEqual(snapshot.read(row["version_id"])["title"], payload()["title"])
        with transaction.atomic():
            with self.assertRaises(preview.PreviewUnavailable):
                with public.public_projection():
                    self.fail("arbitrary transaction must not bypass ownership preflight")


class LibraryCatalogEmptyPagePresentationTests(SimpleTestCase):
    def test_empty_page_with_matches_has_first_page_link_not_no_match_message(self):
        context = {
            "rows": [], "query": "Material", "kind": "BOOK", "page": 8,
            "previous": 7, "page_empty_with_matches": True,
        }
        no_match = "\u0644\u0627 \u062a\u0648\u062c\u062f \u0645\u0648\u0627\u062f \u0645\u062a\u0627\u062d\u0629 \u0636\u0645\u0646 \u0647\u0630\u0627 \u0627\u0644\u0628\u062d\u062b \u0627\u0644\u0622\u0646."
        html = render_to_string("research_library/public_index.html", context)
        self.assertIn('id="library-page-empty"', html)
        self.assertIn('href="?q=Material&amp;kind=BOOK&amp;page=1"', html)
        self.assertNotIn(no_match, html)
        context["page_empty_with_matches"] = False
        html = render_to_string("research_library/public_index.html", context)
        self.assertIn(no_match, html)
        self.assertNotIn('id="library-page-empty"', html)
        self.assertNotIn('href="?q=Material&amp;kind=BOOK&amp;page=1"', html)


class LibraryCatalogQueryTests(SimpleTestCase):
    """Pure search on fabricated material cards, with no source mutation."""

    def test_arabic_search_is_equivalent_without_mutation(self):
        title = "\u0623\u064e\u0628\u0652\u0648\u064e\u0627\u0628 \u0627\u0644\u0640\u0645\u064e\u0643\u0652\u062a\u064e\u0628\u064e\u0629"
        row = {"title": title, "work_title": "Synthetic Corpus", "creator": "Example Person"}
        original = row.copy()
        for query in ("\u0627\u0628\u0648\u0627\u0628 \u0627\u0644\u0645\u0643\u062a\u0628\u0629", "synthetic CORPUS", "example person", ""):
            with self.subTest(query=query):
                self.assertTrue(views._catalog_query_matches(query, row))
        for query in ("\u064e\u0640", "   ", "unrelated"):
            with self.subTest(query=query):
                self.assertFalse(views._catalog_query_matches(query, row))
        self.assertEqual(row, original)


@override_settings(
    FATWA_LIBRARY_PREVIEW_ENABLED=True,
    FATWA_EXPERIMENTAL_PUBLICATION_ENABLED=True,
    FATWA_CASE_CITATIONS_ENABLED=True,
    FATWA_KNOWLEDGE_LINKS_ENABLED=True,
    FATWA_RESEARCH_LIBRARY_ENABLED=True,
    FATWA_RESEARCH_LIBRARY_PUBLIC_ENABLED=True,
)
class LibraryCatalogPaginationTests(SimpleTestCase):
    """Exercise rendered navigation using fabricated projected material cards."""

    def catalog_page(self, total, page, query="Material", titles=None, kind=""):
        rows = [
            {
                "id": str(i),
                "number": 1,
                "kind": "BOOK",
                "title": titles[i] if titles else f"Material {i:03}",
                "work_title": "Synthetic corpus",
                "creator": "Synthetic creator",
                "url": f"/library-preview/materials/{uuid.uuid4()}/1/",
                "file": None,
            }
            for i in range(total)
        ]

        class Projection:
            def search_records(inner):
                return iter(rows)

        policy = PreviewPolicy((), (), timezone.now() + timedelta(minutes=30), True)
        client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        with override_settings(FATWA_LIBRARY_PREVIEW_POLICY=policy):
            with patch.object(public, "public_projection", return_value=nullcontext(Projection())):
                return client.get(reverse("research_library:index"), {"q": query, "page": page, "kind": kind})

    def test_arabic_search_equivalence_preserves_display_and_filters(self):
        original = "\u0623\u064e\u0628\u0652\u0648\u064e\u0627\u0628 \u0627\u0644\u0640\u0645\u064e\u0643\u0652\u062a\u064e\u0628\u064e\u0629"
        unrelated = "Unrelated neutral item"
        titles = [original, unrelated]
        response = self.catalog_page(2, 1, "\u0627\u0628\u0648\u0627\u0628 \u0627\u0644\u0645\u0643\u062a\u0628\u0629", titles, "BOOK")
        self.assertContains(response, original)
        self.assertNotContains(response, unrelated)
        self.assertContains(response, 'value="BOOK" selected')
        response = self.catalog_page(2, 1, "unrelated NEUTRAL", titles)
        self.assertContains(response, unrelated)
        self.assertNotContains(response, original)
        response = self.catalog_page(2, 1, "\u064e\u0640", titles)
        self.assertNotContains(response, original)
        self.assertNotContains(response, unrelated)
        response = self.catalog_page(2, 1, "", titles)
        self.assertContains(response, original)
        self.assertContains(response, unrelated)

    def test_stale_page_with_matches_offers_first_page_with_preserved_filters(self):
        response = self.catalog_page(1, 8, "Material", kind="BOOK")
        self.assertNotContains(response, "Material 000")
        self.assertContains(response, 'id="library-page-empty"')
        self.assertContains(response, 'href="?q=Material&amp;kind=BOOK&amp;page=1"')
        self.assertNotContains(response, 'id="library-page-limit"')
        response = self.catalog_page(1, 1, "Material", kind="BOOK")
        self.assertContains(response, "Material 000")
        self.assertNotContains(response, 'id="library-page-empty"')
        response = self.catalog_page(1, 8, "Unmatched", kind="BOOK")
        self.assertNotContains(response, 'id="library-page-empty"')

    def test_final_allowed_page_has_no_dead_next_link_and_explains_limit(self):
        response = self.catalog_page(65, 8)
        self.assertContains(response, "Material 056")
        self.assertContains(response, "Material 063")
        self.assertNotContains(response, "Material 064")
        self.assertContains(response, 'href="?q=Material&amp;kind=&amp;page=7"')
        self.assertNotContains(response, "page=9")
        self.assertContains(response, 'id="library-page-limit"')

    def test_earlier_page_retains_next_link_and_exact_end_has_no_limit_notice(self):
        response = self.catalog_page(65, 7)
        self.assertContains(response, 'href="?q=Material&amp;kind=&amp;page=8"')
        self.assertNotContains(response, 'id="library-page-limit"')
        response = self.catalog_page(64, 8)
        self.assertNotContains(response, "page=9")
        self.assertNotContains(response, 'id="library-page-limit"')


@override_settings(
    FATWA_LIBRARY_PREVIEW_ENABLED=True,
    FATWA_EXPERIMENTAL_PUBLICATION_ENABLED=True,
    FATWA_CASE_CITATIONS_ENABLED=True,
    FATWA_KNOWLEDGE_LINKS_ENABLED=True,
    FATWA_RESEARCH_LIBRARY_ENABLED=True,
    FATWA_RESEARCH_LIBRARY_PUBLIC_ENABLED=True,
)
class LibraryMediaPresentationTests(SimpleTestCase):
    """Exercise names of native controls with fabricated projected material."""

    def material_page(self, kind, file_available=True):
        public_id = uuid.uuid4()
        url = f"/library-preview/materials/{public_id}/1/"
        row = {
            "title": 'Neutral <recording> & "topic"',
            "kind": kind,
            "url": url,
            "number": 1,
            "file": {"type": "synthetic"} if file_available else None,
            "uses": [],
        }

        class Projection:
            def locate(inner, material_id, number):
                self.assertEqual(material_id, public_id)
                self.assertEqual(number, 1)
                return row

        policy = PreviewPolicy((), (), timezone.now() + timedelta(minutes=30), True)
        client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        with override_settings(FATWA_LIBRARY_PREVIEW_POLICY=policy):
            with patch.object(public, "public_projection", return_value=nullcontext(Projection())):
                return client.get(url), url

    def test_visible_native_audio_and_video_controls_have_escaped_names(self):
        for kind, tag in (("AUDIO", "audio"), ("VIDEO", "video")):
            with self.subTest(kind=kind):
                response, url = self.material_page(kind)
                self.assertContains(response, f'<{tag} class="library-player"')
                self.assertContains(response, 'aria-label="Neutral &lt;recording&gt; &amp; &quot;topic&quot;"')
                self.assertContains(response, f'src="{url}file/"')
                self.assertContains(response, 'controls preload="metadata"')

    def test_metadata_only_material_has_no_media_player(self):
        for kind, tag in (("AUDIO", "audio"), ("VIDEO", "video")):
            with self.subTest(kind=kind):
                response, _ = self.material_page(kind, file_available=False)
                self.assertNotContains(response, f"<{tag} ")

    def test_recorded_source_preserves_line_breaks_and_escaping(self):
        from types import ModuleType

        from django.urls import include, path

        isolated = ModuleType("library_recorded_text_urls")
        isolated.urlpatterns = [
            path("library-preview/", include("apps.library_preview.routes")),
            path("library-preview/materials/", include("apps.research_library.routes")),
        ]
        recorded = "Neutral <source> & text\n\nSecond line\nThird line"
        material = {
            "title": "Synthetic material", "number": 1, "recorded_text": recorded,
            "url": "/library-preview/materials/synthetic/1/", "file": None,
        }
        with override_settings(ROOT_URLCONF=isolated):
            html = render_to_string("research_library/public_detail.html", {"material": material})
            self.assertIn("Neutral &lt;source&gt; &amp; text<br><br>Second line<br>Third line", html)
            self.assertNotIn("<source>", html)
            self.assertEqual(material["recorded_text"], recorded)
            empty = render_to_string(
                "research_library/public_detail.html",
                {"material": {**material, "recorded_text": ""}},
            )
            self.assertNotIn('<div class="original">', empty)


class LibraryStaffAudioPresentationTests(SimpleTestCase):
    def desk_page(self, *, kind="AUDIO", file_available=True, allowed_uses=("READ",)):
        version_id = "00000000-0000-0000-0000-000000000001"
        title = 'تسجيل "مراجع" & مستقل'
        if kind == "VIDEO":
            title = 'تسجيل مرئي "مراجع" & مستقل'
            filename = "synthetic.webm"
        else:
            filename = "synthetic.wav"
        selected = {
            "version_id": version_id,
            "number": 2,
            "payload": payload(kind, title=title),
            "file": {"filename": filename, "size": 96044} if file_available else None,
            "allowed_uses": allowed_uses,
            "options": [],
            "versions": [],
            "history": [],
        }
        result = {
            "case_ref": "SYNTHETIC-CASE",
            "revision": 1,
            "evidence_version": 1,
            "page": 1,
            "rows": [],
            "total": 0,
        }
        request = RequestFactory().post("/casework/staff/")
        html = render_to_string(
            "research_library/desk.html", {"selected": selected, "result": result}, request=request
        )
        return html, f"/casework/staff/library/{version_id}/file/"

    def test_staff_audio_has_escaped_projected_title_and_exact_source(self):
        html, url = self.desk_page()
        self.assertIn(
            f'<audio class="library-player" controls preload="metadata" src="{url}" '
            'aria-label="تسجيل &quot;مراجع&quot; &amp; مستقل">',
            html,
        )
        self.assertNotIn("autoplay", html)

    def test_staff_video_has_escaped_projected_title_and_exact_source(self):
        html, url = self.desk_page(kind="VIDEO")
        self.assertIn(
            f'<video class="library-player" controls preload="metadata" width="280" src="{url}" '
            'aria-label="تسجيل مرئي &quot;مراجع&quot; &amp; مستقل">',
            html,
        )
        self.assertNotIn("autoplay", html)

    def test_no_player_without_file_or_read_use(self):
        for kind, tag in (("AUDIO", "audio"), ("VIDEO", "video")):
            for args in ({"file_available": False}, {"allowed_uses": ("DOWNLOAD",)}):
                with self.subTest(kind=kind, args=args):
                    html, _ = self.desk_page(kind=kind, **args)
                    self.assertNotIn(f"<{tag} ", html)


@override_settings(**{**FEATURES, "FATWA_BOOK_RESEARCH_SELECTION_ENABLED": True})
class BookTextResearchHTTPTests(LibraryFixture, TransactionTestCase):
    login = LibraryHTTPTests.login
    action = LibraryHTTPTests.action

    def setUp(self):
        super().setUp()
        from .test_support import FixtureAuthority

        class ExplicitSearchAuthority(FixtureAuthority):
            def __init__(self, *refs):
                super().__init__(*refs)
                self.searches = set()

            def projection_epoch(self):
                return repr((super().projection_epoch(), sorted(self.searches)))

            def permits(self, **values):
                if values["action"] != "SEARCH":
                    return super().permits(**values)
                if self.hook:
                    self.hook(values)
                return (
                    values["provider_id"] == self.provider_id
                    and values["subject_id"] == "editor"
                    and values["auth_epoch"] == "epoch-1"
                    and values["case_ref"] in self.refs
                    and values["version_digest"] in self.searches
                )

        self.authority = ExplicitSearchAuthority(self.receipt["public_ref"])
        configured = override_settings(FATWA_RESEARCH_LIBRARY_AUTHORITY=self.authority)
        configured.enable()
        self.addCleanup(configured.disable)
        self.phrase = "\u0637\u064e\u0647\u064e\u0627\u0631\u064e\u0629"
        self.originals = [
            f"prefix\r\n{self.phrase} and {self.phrase}\nprivate-tail-one",
            f"second\r\n{self.phrase}\nprivate-tail-two",
        ]
        self.books = [
            self.approve(
                self.write(
                    payload=payload(recorded_text="different recorded text"),
                    filename=f"synthetic-{i}.txt",
                    file_bytes=text.encode("utf-8"),
                    media_type="text/plain",
                ),
                uses=["READ"],
            )
            for i, text in enumerate(self.originals)
        ]
        self.authority.searches = {row["digest"] for row in self.books}
        self.client, self.home = self.login()

    def open_book(self, book, *, client=None, page=None):
        client = client or self.client
        page = page or self.home
        return self.action(client, page, "rl_book_range", version_id=book["version_id"])

    def ticket(self, book):
        page = self.open_book(book)
        self.assertEqual(page.status_code, 200, page.content)
        return hidden(page, "book_research_locator")

    def report(self, tickets, *, client=None, page=None, starts=None, ends=None):
        client = client or self.client
        page = page or self.home
        starts = starts or [self.originals[i].index(self.phrase) for i in range(2)]
        ends = ends or [
            self.originals[0].rindex(self.phrase) + len(self.phrase),
            self.originals[1].index(self.phrase) + len(self.phrase),
        ]
        fields = {"phrase_lines": self.phrase}
        for i in range(1, 9):
            fields.update(
                {
                    f"locator_{i}": tickets[i - 1] if i <= len(tickets) else "",
                    f"start_{i}": str(starts[i - 1]) if i <= len(starts) else "",
                    f"end_{i}": str(ends[i - 1]) if i <= len(ends) else "",
                }
            )
        return self.action(client, page, "rl_book_compare", **fields)

    def test_native_book_research_exact_unicode_ranges_and_no_mutation(self):
        from apps.casework.models import CaseEvent

        selected = self.action(
            self.client, self.home, "rl_item", version_id=self.books[0]["version_id"]
        )
        self.assertContains(selected, 'value="rl_book_range"')
        before = (
            CaseEvent.objects.count(),
            LibraryVersion.objects.count(),
            LibraryDecision.objects.count(),
        )
        tickets = [self.ticket(book) for book in self.books]
        page = self.report(tickets)
        self.assertContains(page, "LITERAL_SELECTION_ONLY")
        self.assertContains(page, "LITERAL_MATCH", count=2)
        start = self.originals[0].index(self.phrase)
        self.assertContains(page, f'data-selection-start="{start}"')
        self.assertContains(page, self.phrase)
        self.assertNotContains(page, "private-tail-one")
        self.assertNotContains(page, "private-tail-two")
        self.assertNotContains(page, "different recorded text")
        self.assertNotContains(page, "CITE_SOURCE")
        self.assertIn("no-store", page["Cache-Control"])
        self.assertEqual(
            (
                CaseEvent.objects.count(),
                LibraryVersion.objects.count(),
                LibraryDecision.objects.count(),
            ),
            before,
        )

    def test_native_book_research_independent_rights_forgery_and_stale_version_denied(self):
        first, second = self.books
        tickets = [self.ticket(book) for book in self.books]
        self.authority.searches.remove(first["digest"])
        denied = self.open_book(first)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, self.phrase, status_code=409)
        self.assertEqual(self.report(tickets).status_code, 409)
        self.authority.searches.add(first["digest"])

        self.authority.denied.add(("READ", first["digest"]))
        self.assertEqual(self.open_book(first).status_code, 409)
        self.assertEqual(self.report(tickets).status_code, 409)
        self.authority.denied.clear()

        self.assertEqual(self.report([tickets[0], tickets[0]]).status_code, 409)
        self.assertEqual(self.report([tickets[0] + "x", tickets[1]]).status_code, 400)
        self.assertEqual(self.report(tickets, starts=[1, 1], ends=[0, 0]).status_code, 409)
        other_client, other_page = self.login()
        self.assertEqual(
            self.report(tickets, client=other_client, page=other_page).status_code, 400
        )
        with override_settings(FATWA_BOOK_RESEARCH_SELECTION_ENABLED=False):
            self.assertEqual(self.report(tickets).status_code, 409)

        newer = self.write(
            namespace=first["namespace"],
            external_id=first["external_id"],
            expected_version=1,
            payload=payload(title="newer synthetic edition"),
        )
        self.assertEqual(newer["number"], 2)
        self.assertEqual(self.report(tickets).status_code, 409)
        self.assertEqual(self.open_book(first).status_code, 409)
        self.assertEqual(self.open_book(second).status_code, 200)

    def test_native_book_research_late_search_revocation_discards_whole_result(self):
        from . import book_selection_views

        tickets = [self.ticket(book) for book in self.books]
        original = book_selection_views.render

        def late(*args, **kwargs):
            response = original(*args, **kwargs)
            self.authority.searches.remove(self.books[0]["digest"])
            return response

        with patch.object(book_selection_views, "render", side_effect=late):
            denied = self.report(tickets)
        self.assertEqual(denied.status_code, 409)
        self.assertNotIn(b"LITERAL_SELECTION_ONLY", denied.content)
        self.assertNotIn(self.phrase.encode(), denied.content)

    def test_native_book_research_requires_case_and_exact_version_privacy_search(self):
        from apps.data_privacy.test_material_hooks import ExactGrants

        class PrivacyHelper(ExactGrants):
            pass

        helper = PrivacyHelper()
        helper.directory = self.directory
        helper.addCleanup = self.addCleanup
        helper.privacy_on()
        _, case_search = helper.admit("CASE", self.receipt["case_id"], "READ", "SEARCH")
        _, book_search = helper.admit(
            "LIBRARY_VERSION", self.books[0]["version_id"], "READ", "SEARCH"
        )
        helper.admit("LIBRARY_VERSION", self.books[1]["version_id"], "READ", "SEARCH")
        tickets = [self.ticket(book) for book in self.books]
        self.assertContains(self.report(tickets), "LITERAL_SELECTION_ONLY")
        search_grant = helper.privacy.grants.pop(book_search)
        self.assertEqual(
            services.file_content(**self.common, version_id=self.books[0]["version_id"])["raw"],
            self.originals[0].encode(),
        )
        self.assertEqual(self.open_book(self.books[0]).status_code, 409)
        self.assertEqual(self.report(tickets).status_code, 409)
        helper.privacy.grants[book_search] = search_grant
        helper.privacy.grants.pop(case_search)
        self.assertEqual(self.report(tickets).status_code, 409)

    def test_native_book_research_withdrawn_descriptive_and_non_book_denied(self):
        tickets = [self.ticket(book) for book in self.books]
        self.decide(self.books[0], "WITHDRAW")
        self.assertEqual(self.report(tickets).status_code, 409)
        self.assertEqual(self.open_book(self.books[0]).status_code, 409)
        descriptive = self.write(payload=payload(title="synthetic description only"))
        document = self.approve(
            self.write(
                payload=payload(kind="DOCUMENT"),
                filename="synthetic-document.txt",
                file_bytes=b"synthetic document",
                media_type="text/plain",
            ),
            uses=["READ"],
        )
        self.authority.searches |= {descriptive["digest"], document["digest"]}
        self.assertEqual(self.open_book(descriptive).status_code, 409)
        self.assertEqual(self.open_book(document).status_code, 409)

    def test_native_book_research_outer_staff_session_late_revocation_and_configuration_swap(self):
        from copy import deepcopy

        from django.conf import settings

        from apps.staff_sessions import middleware as session_middleware
        from apps.staff_sessions.authority import ReauthenticationRule, SessionAuthority

        from . import book_selection_views

        class CurrentAuthority(SessionAuthority):
            hook = None

            def projection_epoch(self):
                return "synthetic-book-selection-session-v1"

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

        session = CurrentAuthority()
        original_render = book_selection_views.render
        original_final = session_middleware._check
        with override_settings(
            FATWA_STAFF_SESSIONS_ENABLED=True,
            FATWA_STAFF_SESSION_RUNTIME_EPOCH="synthetic-book-selection-session-v1",
            FATWA_STAFF_SESSION_AUTHORITY=session,
            MIDDLEWARE=[
                "apps.staff_sessions.middleware.SessionContext",
                "apps.data_privacy.integration.PrivacyResponses",
                *FEATURES["MIDDLEWARE"],
            ],
        ):
            self.client, self.home = self.login()
            tickets = [self.ticket(book) for book in self.books]
            self.assertContains(self.report(tickets), "LITERAL_SELECTION_ONLY")
            for operation in ("SEARCH", "FEATURE", "AUTHORITY", "IDENTITY"):
                armed = final_stage = fired = False

                def compose(*args, **kwargs):
                    nonlocal armed
                    response = original_render(*args, **kwargs)
                    armed = True
                    return response

                def final_check(*args, **kwargs):
                    nonlocal final_stage
                    final_stage = True
                    return original_final(*args, **kwargs)

                def revoke(values):
                    nonlocal fired
                    if armed and final_stage and not fired and values["action"] == "USE":
                        fired = True
                        if operation == "FEATURE":
                            settings.FATWA_BOOK_RESEARCH_SELECTION_ENABLED = False
                        elif operation == "AUTHORITY":
                            replacement = deepcopy(self.authority)
                            self.assertEqual(
                                replacement.projection_epoch(), self.authority.projection_epoch()
                            )
                            settings.FATWA_RESEARCH_LIBRARY_AUTHORITY = replacement
                        elif operation == "IDENTITY":
                            settings.FATWA_CASEWORK_IDENTITY_PROVIDER = deepcopy(self.directory)
                        else:
                            self.authority.searches.remove(self.books[0]["digest"])

                with self.subTest(operation=operation):
                    session.hook = revoke
                    try:
                        with (
                            patch.object(book_selection_views, "render", side_effect=compose),
                            patch.object(session_middleware, "_check", side_effect=final_check),
                        ):
                            response = self.report(tickets)
                        self.assertTrue(fired)
                        self.assertIn(response.status_code, (403, 404))
                        self.assertNotIn(b"LITERAL_SELECTION_ONLY", response.content)
                        self.assertNotIn(self.phrase.encode(), response.content)
                    finally:
                        session.hook = None
                        settings.FATWA_BOOK_RESEARCH_SELECTION_ENABLED = True
                        settings.FATWA_RESEARCH_LIBRARY_AUTHORITY = self.authority
                        settings.FATWA_CASEWORK_IDENTITY_PROVIDER = self.directory
                        self.authority.searches.add(self.books[0]["digest"])

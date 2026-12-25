"""Real native forms, anonymous navigation, bytes and whole-response revocation."""

import uuid
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.library_preview.policy import PreviewPolicy
from apps.public_answer_media.test_support import audio
from apps.public_knowledge.models import PublicRevision
from tests.casework.test_http import post

from . import services, views
from .models import TeachingVersion
from .test_support import FEATURES, MATERIAL, TeachingFixture


@override_settings(**FEATURES)
class TeachingHTTPTests(TeachingFixture, TransactionTestCase):
    def recorded_metadata(self):
        _, metadata, other = self.metadata()
        row = self.release_teaching(
            self.save_teaching(
                "LESSON",
                title="تسجيل الدرس المرتبط بالنسخة الدقيقة",
                lesson=services.selection(metadata),
            )
        )
        return metadata, other, row

    def test_curated_home_metadata_and_exact_recording_form_one_current_public_path(self):
        from apps.public_collections import services as collections
        from apps.public_collections.test_support import CollectionFixture, FixtureAuthority

        metadata, other, row = self.recorded_metadata()
        authority = FixtureAuthority(self.receipt["public_ref"], self.second["public_ref"])
        with override_settings(
            FATWA_PUBLIC_COLLECTIONS_ENABLED=True,
            FATWA_PUBLIC_COLLECTIONS_AUTHORITY=authority,
        ):
            home = collections.save(
                **self.common,
                **self.pins(),
                kind="HOME",
                title="دروس منتقاة للصفحة العامة",
                introduction="ترتيب بشري للنسخة المصرح بها",
                members=[f"LESSON|{metadata.pk}|{metadata.sha256}"],
                featured=True,
                expected_version=0,
                request_key=str(uuid.uuid4()),
            )
            for command in ("REVIEW", "APPROVE", "RELEASE"):
                home = CollectionFixture.collection_action(self, home, command, **self.pins())
            page = self.client.get("/library-preview/collections/")
            metadata_url = reverse("public_knowledge:lesson", args=[metadata.series_id])
            self.assertContains(page, f'href="{metadata_url}"')
            self.assertContains(page, 'href="/library-preview/teaching/"')
            page = self.client.get(metadata_url)
            recording_url = reverse("teaching_lesson", args=[row["public_id"]])
            self.assertContains(page, f'href="{recording_url}"')
            self.assertNotContains(page, str(self.part.pk))
            self.assertNotContains(page, self.receipt["public_ref"])
            self.assertEqual(self.client.get(recording_url).status_code, 200)
            original = self.client.get(
                reverse("teaching_audio", args=[row["public_id"], 1]), HTTP_RANGE="bytes=0-43"
            )
            self.assertEqual(original.status_code, 206)
            self.assertEqual(original.content, audio()[:44])
            unrelated = self.client.get(reverse("public_knowledge:lesson", args=[other.series_id]))
            self.assertNotContains(unrelated, recording_url)

    def test_metadata_permission_does_not_reveal_denied_recording_link_or_count(self):
        metadata, _, row = self.recorded_metadata()
        self.teaching_authority.denied.add("PUBLIC_LESSON_CONTENT")
        page = self.client.get(reverse("public_knowledge:lesson", args=[metadata.series_id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "lesson-recordings")
        self.assertNotContains(page, row["title"])
        self.assertNotContains(page, row["public_id"])

    def test_unconfigured_optional_teaching_keeps_public_metadata_without_recording_grants(self):
        metadata, _, row = self.recorded_metadata()
        for settings in (
            {"FATWA_PUBLIC_TEACHING_ENABLED": False},
            {"FATWA_PUBLIC_TEACHING_PUBLIC_ENABLED": False},
            {"FATWA_PUBLIC_TEACHING_AUTHORITY": None},
        ):
            with self.subTest(settings=settings), override_settings(**settings):
                page = self.client.get(
                    reverse("public_knowledge:lesson", args=[metadata.series_id])
                )
                self.assertEqual(page.status_code, 200)
                self.assertNotContains(page, "lesson-recordings")
                self.assertNotContains(page, row["public_id"])

    def test_metadata_render_cannot_keep_recording_link_after_late_revocation(self):
        from apps.public_knowledge import views as knowledge_views

        metadata, _, row = self.recorded_metadata()
        original = knowledge_views.render

        def revoke(*args, **kwargs):
            result = original(*args, **kwargs)
            self.teaching_authority.denied.add("PUBLIC_LESSON_CONTENT")
            return result

        with patch.object(knowledge_views, "render", side_effect=revoke):
            page = self.client.get(reverse("public_knowledge:lesson", args=[metadata.series_id]))
        self.assertEqual(page.status_code, 404)
        self.assertNotContains(page, row["public_id"], status_code=404)

    def test_withdrawn_recording_leaves_independently_released_metadata_available(self):
        metadata, _, row = self.recorded_metadata()
        self.teaching_decision(row, "WITHDRAW")
        page = self.client.get(reverse("public_knowledge:lesson", args=[metadata.series_id]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, row["public_id"])
        self.assertEqual(
            self.client.get(reverse("teaching_lesson", args=[row["public_id"]])).status_code, 404
        )

    def desk(self, subject="editor"):
        client, page = self.staff_client(subject)
        page = post(
            client,
            "/casework/staff/",
            {"action": "open", "case_ref": self.receipt["public_ref"]},
            page,
        )
        self.assertContains(page, 'value="pt_open"')
        page = post(
            client,
            "/casework/staff/",
            {"action": "pt_open", "case_ref": self.receipt["public_ref"]},
            page,
        )
        self.assertEqual(page.status_code, 200, page.content)
        return client, page

    def save_form(self, profile, material):
        return {
            "action": "pt_save",
            "case_ref": self.receipt["public_ref"],
            "revision": str(self.pins()["expected_revision"]),
            "evidence_version": str(self.pins()["expected_evidence_version"]),
            "request_key": str(uuid.uuid4()),
            "note": "نسبة بشرية للنسخ المحددة",
            "confirmed": "yes",
            "kind": "SCHOLAR_MATERIAL",
            "title": "مادة منسوبة من المكتب",
            "summary": "وصف عام",
            "item_id": "",
            "expected_version": "0",
            "profile": services.selection(profile),
            "material": services.selection(material),
            "attribution": "اختيار بشري صريح لا تطابق أسماء",
        }

    def test_native_csrf_save_independent_review_release_and_exact_material_link(self):
        profile = self.release_record(self.save_record("SCHOLAR"))
        profile = PublicRevision.objects.get(pk=profile["id"])
        material = self.material()
        client, page = self.desk()
        fields = self.save_form(profile, material)
        self.assertContains(page, services.selection(profile))
        self.assertContains(page, services.selection(material))
        self.assertEqual(client.post("/casework/staff/", fields).status_code, 403)
        response = post(client, "/casework/staff/", {**fields, "unexpected": "x"}, page)
        self.assertEqual(response.status_code, 400)
        response = post(client, "/casework/staff/", fields, page)
        self.assertEqual(response.status_code, 200, response.content)
        row = TeachingVersion.objects.get()
        for index, (command, subject) in enumerate(
            (("REVIEW", "other"), ("APPROVE", "publisher"), ("RELEASE", "publisher"))
        ):
            client, page = self.desk(subject)
            self.assertContains(page, f'data-command="{command}"')
            response = post(
                client,
                "/casework/staff/",
                {
                    "action": "pt_decide",
                    "case_ref": self.receipt["public_ref"],
                    "revision": str(self.pins()["expected_revision"]),
                    "evidence_version": str(self.pins()["expected_evidence_version"]),
                    "version_id": str(row.pk),
                    "command": command,
                    "expected_actions": str(index),
                    "minutes": "15" if command == "RELEASE" else "0",
                    "request_key": str(uuid.uuid4()),
                    "note": "راجعت الأصل والنسبة والإتاحة المحددة",
                    "confirmed": "yes",
                },
                page,
            )
            self.assertEqual(response.status_code, 200, response.content)
        public = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        page = public.get(f"/library-preview/teaching/scholars/{profile.series_id}/")
        self.assertEqual(page.status_code, 200, page.content)
        self.assertContains(page, "الفتاوى المنسوبة")
        self.assertContains(page, "الدروس المنسوبة")
        self.assertContains(page, "اختيار بشري صريح لا تطابق أسماء")
        knowledge_url = reverse("public_knowledge:scholar", args=[profile.series_id])
        teaching_url = reverse("teaching_scholar", args=[profile.series_id])
        metadata = public.get(knowledge_url)
        self.assertContains(metadata, f'href="{teaching_url}#scholar-general-materials"')
        with override_settings(FATWA_PUBLIC_TEACHING_ENABLED=False):
            metadata = public.get(knowledge_url)
            self.assertEqual(metadata.status_code, 200)
            self.assertNotContains(metadata, "#scholar-general-materials")
        with services.public_projection() as current:
            descriptor = current.scholar(profile.series_id)["materials"][0]["material"]
        linked = public.get(descriptor["url"])
        self.assertEqual(linked.status_code, 200, linked.content)
        self.assertContains(linked, f'href="{descriptor["url"]}file/"')
        content = public.get(descriptor["url"] + "file/")
        self.assertEqual(content.status_code, 200)
        self.assertEqual(content.content, MATERIAL)

    def test_anonymous_series_lesson_range_and_revocation_hide_original_and_private_fields(self):
        rows = self.complete()
        first = rows["lessons"][0]
        catalog = self.client.get("/library-preview/teaching/")
        self.assertEqual(catalog.status_code, 200, catalog.content)
        path = f"/library-preview/teaching/series/{rows['series']['public_id']}/"
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200, page.content)
        self.assertContains(page, "سلسلة عامة ذات ترتيب موثق")
        lesson = self.client.get(path + f"lessons/{first['public_id']}/")
        self.assertEqual(lesson.status_code, 200, lesson.content)
        self.assertContains(lesson, 'rel="next"')
        self.assertContains(lesson, '<audio class="library-player" controls')
        self.assertNotContains(lesson, "autoplay")
        for forbidden in (
            "PRIVATE",
            self.receipt["public_ref"],
            self.second["public_ref"],
            "auth_epoch",
            "provider_id",
        ):
            self.assertNotContains(lesson, forbidden)
        audio_url = f"/library-preview/teaching/lessons/{first['public_id']}/1/media/"
        content = self.client.get(audio_url, HTTP_RANGE="bytes=0-43")
        self.assertEqual(content.status_code, 206, content.content)
        self.assertEqual(content.content, audio()[:44])
        self.assertEqual(self.client.get(audio_url).content, audio())
        self.teaching_authority.denied.add("PUBLIC_LESSON_CONTENT")
        for path in (path, audio_url):
            response = self.client.get(path, HTTP_RANGE="bytes=0-43")
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("Content-Range", response)

    def test_late_render_revocation_rolls_back_native_write_and_discards_public_content(self):
        profile = self.release_record(self.save_record("SCHOLAR"))
        profile = PublicRevision.objects.get(pk=profile["id"])
        material = self.material()
        client, page = self.desk()
        original = views.render

        def revoke(request, template, context):
            result = original(request, template, context)
            self.teaching_authority.denied.add("READ_SOURCE")
            return result

        with patch.object(views, "render", side_effect=revoke):
            denied = post(client, "/casework/staff/", self.save_form(profile, material), page)
        self.assertEqual(denied.status_code, 409, denied.content)
        self.assertFalse(TeachingVersion.objects.exists())
        self.teaching_authority.denied.clear()
        row = self.release_teaching(
            self.save_teaching(
                "SCHOLAR_MATERIAL",
                profile=services.selection(profile),
                material=services.selection(material),
                attribution="نسبة بشرية موثقة",
            )
        )
        with patch.object(views, "render", side_effect=revoke):
            refused = self.client.get(f"/library-preview/teaching/scholars/{profile.series_id}/")
        self.assertEqual(refused.status_code, 404, refused.content)
        self.assertNotContains(refused, row["title"], status_code=404)

    def test_source_choice_requires_exact_metadata_permission_and_current_case_scope(self):
        _, first, _ = self.metadata()
        self.teaching_authority.denied.add(("READ_SOURCE", "LESSON_METADATA"))
        client, page = self.desk()
        self.assertNotContains(page, services.selection(first))
        self.teaching_authority.denied.clear()
        self.directory.identities["editor"] = replace(
            self.directory.identities["editor"], case_keys=frozenset({self.receipt["public_ref"]})
        )
        page = post(
            client,
            "/casework/staff/",
            {"action": "pt_open", "case_ref": self.receipt["public_ref"]},
            page,
        )
        self.assertEqual(page.status_code, 200, page.content)
        self.assertNotContains(page, services.selection(first))
        self.assertNotContains(page, "PRIVATE series title")


@override_settings(
    FATWA_LIBRARY_PREVIEW_ENABLED=True,
    FATWA_EXPERIMENTAL_PUBLICATION_ENABLED=True,
    FATWA_CASE_CITATIONS_ENABLED=True,
    FATWA_KNOWLEDGE_LINKS_ENABLED=True,
    FATWA_PUBLIC_TEACHING_ENABLED=True,
    FATWA_PUBLIC_TEACHING_PUBLIC_ENABLED=True,
)
class TeachingCatalogSearchTests(SimpleTestCase):
    """Exercise the public GET shell with a fabricated already-projected catalog."""

    def setUp(self):
        super().setUp()
        policy = override_settings(
            FATWA_LIBRARY_PREVIEW_POLICY=PreviewPolicy(
                (), (), timezone.now() + timedelta(minutes=30), True
            )
        )
        policy.enable()
        self.addCleanup(policy.disable)
        self.client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        self.url = reverse("teaching_catalog")
        self.lesson_url = reverse("teaching_lesson", args=[uuid.uuid4()])
        self.series_url = reverse("teaching_series", args=[uuid.uuid4()])
        scholar_id = str(uuid.uuid4())
        self.scholar_url = reverse("teaching_scholar", args=[scholar_id])
        self.dto = {
            "lessons": [
                {"title": "أَحكامُ الصَّلاة", "summary": "شروط الصلاة", "url": self.lesson_url},
                {"title": "درس الصيام", "summary": "آداب الصوم", "url": reverse("teaching_lesson", args=[uuid.uuid4()])},
            ],
            "series": [
                {"title": "سلسلة العبادات", "topic": "أحكام الصلاة", "summary": "مباحث فقهية", "url": self.series_url},
                {"title": "سلسلة المعاملات", "topic": "البيع", "summary": "فقه المعاملات", "url": reverse("teaching_series", args=[uuid.uuid4()])},
            ],
            "scholars": [{"id": scholar_id, "name": "أحمد المدرس"}],
        }

    def catalog_page(self, query=None):
        class CatalogProjection:
            def catalog(inner):
                return self.dto

        # Only the existing storage-backed DTO is substituted; exercise real HTTP,
        # URL resolution, preview boundary, input handling and template rendering.
        with patch.object(services, "public_projection", return_value=nullcontext(CatalogProjection())):
            return self.client.get(self.url, {} if query is None else {"q": query})

    def test_default_and_blank_show_original_catalog_and_links(self):
        for query in (None, ""):
            with self.subTest(query=query):
                page = self.catalog_page(query)
                self.assertContains(page, 'name="q"')
                for title in ("أَحكامُ الصَّلاة", "درس الصيام", "سلسلة العبادات", "سلسلة المعاملات", "أحمد المدرس"):
                    self.assertContains(page, title)
                self.assertContains(page, f'href="{self.lesson_url}"')
                self.assertContains(page, f'href="{self.series_url}"')
                self.assertContains(page, f'href="{self.scholar_url}"')

    def test_arabic_query_matches_title_and_series_topic_without_rewriting_links(self):
        page = self.catalog_page("احكام الصلاة")
        self.assertContains(page, 'value="احكام الصلاة"')
        self.assertContains(page, "أَحكامُ الصَّلاة")
        self.assertContains(page, "سلسلة العبادات")
        self.assertContains(page, f'href="{self.lesson_url}"')
        self.assertContains(page, f'href="{self.series_url}"')
        self.assertNotContains(page, "درس الصيام")
        self.assertNotContains(page, "سلسلة المعاملات")
        self.assertNotContains(page, "أحمد المدرس")
        self.assertContains(page, f'href="{self.url}"')

    def test_summary_and_scholar_name_are_searchable(self):
        summary = self.catalog_page("آداب الصوم")
        self.assertContains(summary, "درس الصيام")
        self.assertNotContains(summary, "أَحكامُ الصَّلاة")
        scholar = self.catalog_page("احمد المدرس")
        self.assertContains(scholar, "أحمد المدرس")
        self.assertContains(scholar, f'href="{self.scholar_url}"')
        self.assertNotContains(scholar, "درس الصيام")

    def test_series_teacher_label_matches_normalized_query_without_expanding_lesson_attribution(self):
        from django.template.loader import render_to_string

        teacher = "\u0623\u064e\u062d\u0652\u0645\u064e\u062f \u0627\u0644\u0645\u062f\u0631\u0633"
        query = "\u0627\u062d\u0645\u062f \u0627\u0644\u0645\u062f\u0631\u0633"
        self.dto["series"][0]["teacher_labels"] = [teacher]
        self.dto["series"][1]["teacher_labels"] = ["Unrelated teacher"]
        self.dto["lessons"][0]["lesson"] = {"scholars": [{"name": teacher}]}
        result = views._catalog_search(self.dto, query)
        self.assertTrue(result["search_active"])
        self.assertTrue(result["has_matches"])
        self.assertEqual(result["query"], query)
        self.assertEqual(result["series"], [self.dto["series"][0]])
        self.assertEqual(result["series"][0]["teacher_labels"], [teacher])
        self.assertEqual(result["lessons"], [])
        self.assertEqual(result["scholars"], self.dto["scholars"])
        html = render_to_string("public_teaching/catalog.html", result)
        self.assertIn(f'href="{self.series_url}"', html)
        self.assertNotIn(self.dto["series"][1]["url"], html)
        self.assertNotIn(self.lesson_url, html)
        self.dto["scholars"] = []
        only_series = views._catalog_search(self.dto, query)
        self.assertTrue(only_series["has_matches"])
        self.assertEqual(only_series["series"], [self.dto["series"][0]])
        self.assertEqual(only_series["scholars"], [])
        self.assertEqual(views._catalog_search(self.dto, "")["series"], self.dto["series"])
        self.assertEqual(views._catalog_search(self.dto, "\u064e")["series"], self.dto["series"])

    def test_no_match_shows_query_empty_state_and_clear_link(self):
        page = self.catalog_page("موضوع غير موجود")
        self.assertContains(page, "لا توجد مواد مطابقة لهذا البحث")
        self.assertContains(page, f'href="{self.url}"')
        self.assertNotContains(page, "أَحكامُ الصَّلاة")
        self.assertNotContains(page, "سلسلة المعاملات")
        self.assertNotContains(page, "أحمد المدرس")

    def test_catalog_query_does_not_change_other_query_contracts(self):
        for query in ("?page=2", "?q=one&q=two", "?q=" + "a" * 81):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(self.url + query).status_code, 400)
        self.assertEqual(self.client.get(self.lesson_url + "?q=one").status_code, 400)

    def test_normalized_empty_queries_are_unfiltered(self):
        for query in ("\u064e", "\u0640", " \u064e "):
            with self.subTest(query=query):
                page = self.catalog_page(query)
                self.assertContains(page, f'value="{query}"')
                self.assertContains(page, "أَحكامُ الصَّلاة")
                self.assertContains(page, "درس الصيام")
                self.assertContains(page, "سلسلة العبادات")
                self.assertContains(page, "سلسلة المعاملات")
                self.assertContains(page, "أحمد المدرس")
                self.assertNotContains(page, "لا توجد مواد مطابقة لهذا البحث")

    def test_lesson_recording_has_accessible_name_from_escaped_title(self):
        title = '\u062f\u0631\u0633 "\u0627\u0644\u0641\u0642\u0647" & \u0634\u0631\u062d'
        audio_url = self.lesson_url + 'audio/1/'

        class LessonProjection:
            def lesson(inner, public_id, series_id=None):
                return {
                    'title': title,
                    'summary': 'Synthetic summary',
                    'number': 1,
                    'lesson': {'lesson_version': 1, 'publication_id': str(uuid.uuid4())},
                    'audio_url': audio_url,
                }

        with patch.object(services, 'public_projection', return_value=nullcontext(LessonProjection())):
            page = self.client.get(self.lesson_url)
        from django.utils.html import escape

        self.assertContains(page, f'aria-label="{escape(title)}"')
        self.assertContains(page, '<audio class="library-player" controls preload="metadata"')
        self.assertContains(page, f'src="{audio_url}"')

    def test_scholar_links_each_current_recording_beside_its_metadata(self):
        from types import SimpleNamespace

        from django.template.loader import render_to_string

        from .navigation import scholar_lessons_with_recordings

        first_url, second_url, recording_url, unrelated_url = (
            f"/synthetic/{uuid.uuid4()}/" for _ in range(4)
        )
        first = {"id": "first", "url": first_url, "title": "Metadata with audio"}
        second = {"id": "second", "url": second_url, "title": "Metadata only"}
        snapshot = SimpleNamespace(lessons={
            "metadata-one": first, "metadata-two": second, "metadata-unrelated": {"id": "other"},
        })
        current = SimpleNamespace(
            rows={"recording": (
                SimpleNamespace(item=SimpleNamespace(kind="LESSON"), lesson_metadata_id="metadata-one"),
                {"url": recording_url, "title": "Synthetic recording", "number": 1},
            ), "unrelated": (
                SimpleNamespace(item=SimpleNamespace(kind="LESSON"), lesson_metadata_id="metadata-unrelated"),
                {"url": unrelated_url, "title": "Unrelated recording", "number": 1},
            )}
        )
        enriched = scholar_lessons_with_recordings(snapshot, current, [first, second])
        self.assertEqual(enriched[1]["recordings"], [])
        self.assertNotIn("recordings", first)
        self.assertEqual(
            scholar_lessons_with_recordings(snapshot, None, [first, second])[0]["recordings"], []
        )
        html = render_to_string("public_knowledge/scholar.html", {
            "scholar": {"name": "Synthetic scholar", "lessons": enriched},
        })
        for url in (first_url, second_url, recording_url):
            self.assertIn(f'href="{url}"', html)
        self.assertIn("Synthetic recording", html)
        self.assertNotIn(unrelated_url, html)


class TeachingSectionNavigationTests(SimpleTestCase):
    def test_catalog_and_scholar_named_sections_have_keyboard_jump_targets(self):
        from django.template.loader import render_to_string
        from django.urls import include, path
        from types import ModuleType

        isolated = ModuleType("teaching_section_navigation_urls")
        isolated.urlpatterns = [
            path("library-preview/", include("apps.library_preview.routes")),
            path("", include("apps.public_teaching.urls")),
        ]
        self.enterContext(override_settings(ROOT_URLCONF=isolated))

        cases = (
            ("public_teaching/catalog.html", {}, "الانتقال بين أقسام الدليل",
             ("teaching-series", "teaching-lessons", "teaching-scholars")),
            ("public_teaching/catalog.html", {"search_active": True, "query": "synthetic"}, "الانتقال بين أقسام الدليل",
             ("teaching-series", "teaching-lessons", "teaching-scholars")),
            ("public_teaching/scholar.html", {"scholar": {"name": "Synthetic scholar"}}, "الانتقال بين مواد العالم",
             ("scholar-publications", "scholar-lessons", "scholar-general-materials")),
        )
        for template, context, name, sections in cases:
            with self.subTest(template=template):
                html = render_to_string(template, context)
                self.assertIn(f'<nav aria-label="{name}">', html)
                for section in sections:
                    self.assertIn(f'href="#{section}"', html)
                    self.assertIn(f'id="{section}" aria-labelledby="{section}-heading" tabindex="-1"', html)
                    self.assertIn(f'<h2 id="{section}-heading">', html)

"""Synthetic canonical fixtures; anonymous preview never gets staff authority."""

import os
import uuid
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta
from time import perf_counter
from unittest.mock import patch

from django.db import connection
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.casework import services as cases
from apps.experimental_publication import services as publication
from apps.experimental_publication.models import PublicationEdition
from apps.knowledge_links import services as knowledge
from apps.knowledge_links.models import KnowledgeAction, KnowledgeRevision
from apps.knowledge_links.tests import FEATURES, Fixture

from . import services
from .policy import PreviewPolicy, PublicationGrant, ReferenceGrant

ENABLED = {**FEATURES, "FATWA_LIBRARY_PREVIEW_ENABLED": True}


class PreviewFixture(Fixture):
    def setUp(self):
        super().setUp()
        self.reference_link = self.propose()
        self.transcript_link = self.propose("TRANSCRIPT")
        self.approve(self.reference_link)
        self.approve(self.transcript_link)
        edition = PublicationEdition.objects.get(pk=self.edition["id"])
        source = edition.citations[0]
        self.grant = PublicationGrant(str(edition.pk), edition.content_sha256)
        self.source_grant = ReferenceGrant(
            source["source"]["edition_id"],
            source["source"]["source_row_id"],
            source["source_sha256"],
        )
        self.preview_policy = PreviewPolicy(
            (self.grant,), (self.source_grant,), timezone.now() + timedelta(minutes=30), True
        )
        self.preview_settings = override_settings(FATWA_LIBRARY_PREVIEW_POLICY=self.preview_policy)
        self.preview_settings.enable()
        self.addCleanup(self.preview_settings.disable)
        self.client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        self.detail_url = f"/library-preview/editions/{edition.pk}/"
        self.source_url = self.detail_url + "references/1/"

    def candidate(self, **kwargs):
        values = dict(
            self.common,
            expected_revision=4,
            expected_evidence_version=2,
            title="PRIVATE CANDIDATE",
            category="PRIVATE CATEGORY",
            body="PRIVATE DRAFT",
        )
        return publication.create_edition(**{**values, **kwargs})

    def pin(self, *editions, sources=None):
        grants = []
        for edition in editions:
            row = PublicationEdition.objects.get(pk=edition["id"])
            grants.append(PublicationGrant(str(row.pk), row.content_sha256))
        return replace(
            self.preview_policy,
            publications=tuple(grants),
            references=(self.source_grant,) if sources is None else sources,
        )

    def withdraw(self, edition=None):
        publication.act(
            **{**self.common, "subject_id": "publisher"},
            edition_id=(edition or self.edition)["id"],
            action="WITHDRAW",
        )


@override_settings(**ENABLED)
class PreviewTests(PreviewFixture, TransactionTestCase):
    def test_anonymous_read_only_journey_has_no_private_projection_or_transcript_resolver(self):
        with patch.object(
            knowledge, "_transcripts_locked", side_effect=AssertionError("private read")
        ):
            catalog = services.browse()
            detail = services.read(self.edition["id"])
            source = services.read_reference(self.edition["id"], 1)
            self.assertEqual(catalog["total"], 1)
            self.assertEqual(source["source"]["printed_page"], 2)
            self.assertEqual(len(detail["relations"]["references"]), 1)
            self.assertTrue(detail["relations"]["private_related"])
        data = str((catalog, detail, source))
        for private in (
            "PRIVATE",
            self.receipt["public_ref"],
            self.receipt["case_id"],
            self.transcript_text,
            self.transcript_source_id,
            self.transcript["link_id"],
            "subject_id",
            "auth_epoch",
            "snapshot_sha256",
            "case_id",
            "bundle_sha256",
        ):
            self.assertNotIn(private, data)
        self.assertEqual(set(source["source"]), set(services.SOURCE_FIELDS))

    def test_public_catalog_refuses_policy_replacement_during_render(self):
        from django.conf import settings

        from . import views

        original_render = views.render
        replacement = replace(self.preview_policy, publications=())

        def render_then_revoke(*args, **kwargs):
            response = original_render(*args, **kwargs)
            settings.FATWA_LIBRARY_PREVIEW_POLICY = replacement
            return response

        try:
            with patch.object(views, "render", side_effect=render_then_revoke):
                response = self.client.get(reverse("library_preview:index"), {"q": "عنوان"})
            self.assertEqual(response.status_code, 404)
            self.assertNotIn(self.detail_url, response.content.decode())
            self.assertIn("no-store", response["Cache-Control"])
        finally:
            settings.FATWA_LIBRARY_PREVIEW_POLICY = self.preview_policy
        self.assertEqual(self.client.get(reverse("library_preview:index")).status_code, 200)

    def test_public_catalog_refuses_withdrawal_during_render_and_rolls_back(self):
        from . import views

        original_render = views.render

        def render_then_withdraw(*args, **kwargs):
            response = original_render(*args, **kwargs)
            self.withdraw()
            return response

        with patch.object(views, "render", side_effect=render_then_withdraw):
            denied = self.client.get(reverse("library_preview:index"))
        self.assertEqual(denied.status_code, 404)
        self.assertNotIn(self.detail_url, denied.content.decode())
        self.assertFalse(
            PublicationEdition.objects.get(pk=self.edition["id"])
            .actions.filter(action="WITHDRAW").exists()
        )
        self.assertEqual(self.client.get(reverse("library_preview:index")).status_code, 200)

    def test_public_detail_and_source_refuse_policy_replacement_during_render(self):
        from django.conf import settings

        from . import views

        original_render = views.render
        replacement = replace(self.preview_policy, references=())
        for url in (self.detail_url, self.source_url):
            with self.subTest(url=url):
                def render_then_revoke(*args, **kwargs):
                    response = original_render(*args, **kwargs)
                    settings.FATWA_LIBRARY_PREVIEW_POLICY = replacement
                    return response

                try:
                    with patch.object(views, "render", side_effect=render_then_revoke):
                        response = self.client.get(url)
                    self.assertEqual(response.status_code, 404)
                    self.assertEqual(response.content.decode(), "المعاينة غير متاحة")
                    self.assertIn("no-store", response["Cache-Control"])
                finally:
                    settings.FATWA_LIBRARY_PREVIEW_POLICY = self.preview_policy
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_exact_ft_open_with_permitted_citation_and_relationship_metadata(self):
        from apps.research_library.test_support import bind_identity_snapshot

        from .fatwa_references import FatwaReferenceGrant, PublicFatwaReferences

        bind_identity_snapshot(self.directory)
        grant = FatwaReferenceGrant(
            self.receipt["public_ref"], self.grant.publication_id, self.grant.content_sha256,
            self.directory.provider_id, "publisher", "epoch-1",
        )
        policy = PublicFatwaReferences(
            (grant,), timezone.now() + timedelta(minutes=15), True
        )
        with override_settings(
            FATWA_REFERENCE_LOOKUP_ENABLED=True,
            FATWA_PUBLIC_FATWA_REFERENCES=policy,
            FATWA_CASEWORK_IDENTITY_PROVIDER=self.directory,
        ):
            for url in (
                self.detail_url,
                reverse("library_preview:by_reference") + "?ref=" + self.receipt["public_ref"],
            ):
                with self.subTest(url=url):
                    response = self.client.get(url)
                    self.assertEqual(response.status_code, 200, response.content)
                    self.assertContains(response, self.receipt["public_ref"])
                    self.assertContains(response, self.source_url)
                    self.assertEqual(len(response.context["edition"]["references"]), 1)
                    self.assertEqual(len(response.context["edition"]["relations"]["references"]), 1)
                    for source in (
                        response.context["edition"]["references"][0],
                        response.context["edition"]["relations"]["references"][0],
                    ):
                        self.assertIn(self.source_url, source["url"])
                    self.assertNotContains(response, self.receipt["case_id"])
                    self.assertNotContains(response, "PRIVATE")
            detail = self.client.get(self.source_url)
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.context["source"]["printed_page"], 2)

    def test_public_reference_response_matches_existing_exact_fields_without_optional_media(self):
        from apps.public_answer_media import public as media_public

        expected = services.read_reference(self.edition["id"], 1)
        with patch.object(media_public, "_candidate", side_effect=AssertionError("optional media")):
            with services.reference_response_projection(self.edition["id"], 1) as result:
                self.assertEqual(result, expected)
            page = self.client.get(self.source_url)
            self.assertEqual(page.status_code, 200)
            for key in expected:
                self.assertEqual(page.context[key], expected[key])
            self.assertEqual(self.client.get(self.detail_url).status_code, 200)

    def test_detail_never_collects_history_using_replacement_policy(self):
        from django.conf import settings

        original = services._projection

        def replace_policy(*args):
            result = original(*args)
            settings.FATWA_LIBRARY_PREVIEW_POLICY = replace(self.preview_policy)
            return result

        try:
            with (
                patch.object(services, "_projection", side_effect=replace_policy),
                patch.object(services, "_history", side_effect=AssertionError("mixed policy history")),
            ):
                self.assertEqual(self.client.get(self.detail_url).status_code, 404)
        finally:
            settings.FATWA_LIBRARY_PREVIEW_POLICY = self.preview_policy

    def test_public_detail_refuses_withdrawal_during_render_and_rolls_back(self):
        from . import views

        original_render = views.render

        def render_then_withdraw(*args, **kwargs):
            response = original_render(*args, **kwargs)
            self.withdraw()
            return response

        with patch.object(views, "render", side_effect=render_then_withdraw):
            denied = self.client.get(self.detail_url)
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(denied.content.decode(), "المعاينة غير متاحة")
        self.assertFalse(
            PublicationEdition.objects.get(pk=self.edition["id"])
            .actions.filter(action="WITHDRAW").exists()
        )
        self.assertEqual(self.client.get(self.detail_url).status_code, 200)

    def test_default_gate_and_expiring_explicit_synthetic_policy(self):
        for settings in (
            {"FATWA_LIBRARY_PREVIEW_ENABLED": False},
            {"FATWA_LIBRARY_PREVIEW_POLICY": None},
            {
                "FATWA_LIBRARY_PREVIEW_POLICY": replace(
                    self.preview_policy, synthetic_fixtures_only=False
                )
            },
            {
                "FATWA_LIBRARY_PREVIEW_POLICY": replace(
                    self.preview_policy, valid_until=timezone.now() - timedelta(seconds=1)
                )
            },
            {
                "FATWA_LIBRARY_PREVIEW_POLICY": replace(
                    self.preview_policy, valid_until=timezone.now() + timedelta(days=1)
                )
            },
            {"FATWA_EXPERIMENTAL_PUBLICATION_ENABLED": False},
        ):
            with override_settings(**settings), self.assertRaises(services.PreviewUnavailable):
                services.browse()
        with (
            patch.dict(os.environ, {"FATWA_PRODUCTION": "1"}),
            self.assertRaises(services.PreviewUnavailable),
        ):
            services.read(self.edition["id"])

    def test_unapproved_candidates_wrong_fingerprint_and_nonlisted_ids_are_invisible(self):
        candidate = self.candidate()
        with override_settings(FATWA_LIBRARY_PREVIEW_POLICY=self.pin(self.edition, candidate)):
            found = services.browse()
            self.assertEqual(found["total"], 1)
            self.assertNotIn("PRIVATE", str(found))
            self.assertEqual(services.browse(query="PRIVATE")["total"], 0)
            for identity in (candidate["id"], str(uuid.uuid4())):
                with self.assertRaises(services.PreviewUnavailable):
                    services.read(identity)
        with override_settings(
            FATWA_LIBRARY_PREVIEW_POLICY=replace(
                self.preview_policy, publications=(replace(self.grant, content_sha256="0" * 64),)
            )
        ):
            self.assertEqual(services.browse()["total"], 0)

    def test_reference_rights_required_for_search_display_and_direct_open(self):
        with override_settings(
            FATWA_LIBRARY_PREVIEW_POLICY=replace(self.preview_policy, references=())
        ):
            result = services.read(self.edition["id"])
            self.assertEqual(result["references"], [])
            self.assertEqual(result["relations"]["references"], [])
            self.assertEqual(services.browse(query="فرع")["total"], 0)
            self.assertEqual(services.browse(material="reference")["total"], 0)
            with self.assertRaises(services.PreviewUnavailable):
                services.read_reference(self.edition["id"], 1)
        self.assertEqual(services.browse(query="فرع", material="reference")["total"], 1)

    def test_arabic_search_and_categories_only_come_from_visible_editorial_values(self):
        self.candidate()
        self.assertEqual(services.browse(query="عُنْوان", category="تصنيف تجريبي")["total"], 1)
        self.assertEqual(services.browse(category="غير موجود")["total"], 0)
        for query in ("PRIVATE", self.transcript_text, self.transcript_source_id):
            self.assertEqual(services.browse(query=query)["total"], 0)
        self.assertEqual(services.browse()["categories"], ["تصنيف تجريبي"])

    def test_catalog_displays_projected_match_reasons_without_body_or_link_changes(self):
        query = "عنوان"
        item = services.browse(query=query)["items"][0]
        self.assertEqual(item["match_reasons"], ["title"])
        self.assertNotIn("body", item)
        page = self.client.get("/library-preview/", {"q": query})
        self.assertContains(page, "تطابق في العنوان")
        self.assertContains(page, self.detail_url)
        self.assertNotContains(page, "نص محرر مسموح")
        page = self.client.get("/library-preview/")
        self.assertNotContains(page, 'class="match-reason"')

    def test_published_category_opens_exact_filter_without_changing_return_link(self):
        from urllib.parse import urlencode

        from django.utils.html import escape

        category = "تصنيف تجريبي"
        candidate = self.candidate()
        original = {"q": "عنوان", "category": category, "material": "reference", "page": 9}
        target = reverse("library_preview:index") + "?" + urlencode({"category": category})
        return_url = reverse("library_preview:index") + "?" + urlencode(original)
        with override_settings(FATWA_LIBRARY_PREVIEW_POLICY=self.pin(self.edition, candidate)):
            page = self.client.get(self.detail_url, original)
            self.assertContains(
                page,
                f'<a id="published-editorial-category-link" href="{escape(target)}">{category}</a>',
                html=True,
            )
            self.assertEqual(page.context["return_url"], return_url)
            self.assertNotContains(page, "PRIVATE CATEGORY")
            listing = self.client.get(target)
            self.assertEqual(listing.context["filters"], {
                "query": "", "category": category, "material": "", "page": 1
            })
            self.assertEqual([row["id"] for row in listing.context["items"]], [self.edition["id"]])
            self.assertNotContains(listing, "PRIVATE CATEGORY")
            self.withdraw()
            self.assertEqual(self.client.get(self.detail_url, original).status_code, 404)
            withdrawn = self.client.get(target)
            self.assertEqual(withdrawn.context["categories"], [])
            self.assertEqual(withdrawn.context["total"], 0)

    def test_native_published_fixture_recovers_stale_filtered_catalog_page(self):
        from urllib.parse import urlencode

        from django.utils.html import escape

        filters = {"q": "عُنْوان", "category": "تَصنيف تجريبي", "material": "reference", "page": 9}
        listing = self.client.get("/library-preview/", filters)
        first_query = "?" + urlencode({**filters, "page": 1})
        self.assertContains(listing, "عدد النتائج: 1")
        self.assertEqual(listing.context["items"], [])
        self.assertNotContains(listing, "لا توجد مواد متاحة مطابقة.")
        self.assertContains(
            listing, f'<a href="{escape(first_query)}">العودة إلى الصفحة الأولى</a>', html=True
        )
        recovered = self.client.get("/library-preview/" + first_query)
        self.assertContains(recovered, "عدد النتائج: 1")
        self.assertContains(recovered, self.detail_url)
        self.assertEqual(recovered.context["items"][0]["id"], self.edition["id"])
        self.assertNotContains(recovered, "العودة إلى الصفحة الأولى")
        self.withdraw()
        unavailable = self.client.get("/library-preview/", filters)
        self.assertContains(unavailable, "عدد النتائج: 0")
        self.assertContains(unavailable, "لا توجد مواد متاحة مطابقة.")
        self.assertNotContains(unavailable, "العودة إلى الصفحة الأولى")

    def test_withdrawal_and_new_facts_close_listing_details_and_source(self):
        self.withdraw()
        self.assertEqual(services.browse()["categories"], [])
        self.assertEqual(services.browse()["total"], 0)
        for read in (
            lambda: services.read(self.edition["id"]),
            lambda: services.read_reference(self.edition["id"], 1),
        ):
            with self.assertRaises(services.PreviewUnavailable):
                read()

    def test_new_evidence_invalidates_public_preview_without_exposing_reason(self):
        cases.add_followup(
            token=self.receipt["token"],
            text="PRIVATE NEW FACT",
            expected_revision=4,
            synthetic_fixtures_only=True,
        )
        self.assertEqual(services.browse()["items"], [])
        with self.assertRaises(services.PreviewUnavailable):
            services.read(self.edition["id"])

    def test_corrections_preserve_metadata_history_but_never_old_content_or_candidates(self):
        candidate = self.candidate(
            title="تصحيح آمن", category="تصنيف جديد", body="نص النسخة المصححة"
        )
        publication.act(**self.common, edition_id=candidate["id"], action="REVIEW", reviewed=True)
        # Pending correction does not replace an approved publication.
        self.assertEqual(services.browse()["total"], 1)
        publication.act(
            **{**self.common, "subject_id": "publisher"},
            edition_id=candidate["id"],
            action="APPROVE",
        )
        # A new approved edition outside the grant hides the old one; no fallback.
        self.assertEqual(services.browse()["total"], 0)
        self.withdraw()
        with override_settings(FATWA_LIBRARY_PREVIEW_POLICY=self.pin(self.edition, candidate)):
            current = services.read(candidate["id"])
            self.assertEqual(current["body"], "نص النسخة المصححة")
            self.assertEqual([r["state"] for r in current["history"]], ["CURRENT", "WITHDRAWN"])
            self.assertEqual(set(current["history"][1]), {"number", "state", "published_at"})
            self.assertEqual(current["relations"]["references"], [])
            with self.assertRaises(services.PreviewUnavailable):
                services.read(self.edition["id"])
            self.withdraw(candidate)
            self.assertEqual(services.browse()["total"], 0)

    def test_relationship_correction_proposal_and_withdrawal_hide_previous_relation(self):
        replacement = self.propose(replaces_id=self.reference_link["id"])
        self.assertEqual(services.read(self.edition["id"])["relations"]["references"], [])
        self.approve(replacement)
        self.assertEqual(
            services.read(self.edition["id"])["relations"]["references"][0]["number"], 2
        )
        knowledge.act(
            **{**self.access, "subject_id": "publisher"},
            revision_id=replacement["id"],
            action="WITHDRAW",
            confirmed=True,
        )
        self.assertEqual(services.read(self.edition["id"])["relations"]["references"], [])
        self.assertEqual(KnowledgeRevision.objects.count(), 3)
        self.assertEqual(KnowledgeAction.objects.count(), 4)

    def test_upstream_changed_sources_and_mid_read_policy_revocation_fail_closed(self):
        with patch.object(publication, "_citation_snapshot", return_value=[]):
            self.assertEqual(services.browse()["total"], 0)
        original = services._projection

        def revoke(*args):
            output = original(*args)
            revoked = override_settings(FATWA_LIBRARY_PREVIEW_POLICY=None)
            revoked.enable()
            self.addCleanup(revoked.disable)
            return output

        with patch.object(services, "_projection", side_effect=revoke):
            with self.assertRaises(services.PreviewUnavailable):
                services.read(self.edition["id"])

    def test_owned_database_required_and_input_bounds(self):
        from apps.intake_workflow.guards import SyntheticWriteDenied

        with patch.object(
            services, "require_owned_database", side_effect=SyntheticWriteDenied("denied")
        ):
            with self.assertRaises(SyntheticWriteDenied):
                services.browse()
        for kwargs in (
            {"query": "x" * 81},
            {"query": "\x00"},
            {"page": 0},
            {"material": "transcript"},
            {"page": True},
        ):
            with self.assertRaises(services.InvalidFilter):
                services.browse(**kwargs)
        for position in (0, 13, True):
            with self.assertRaises(services.PreviewUnavailable):
                services.read_reference(self.edition["id"], position)

    def test_http_anonymous_navigation_headers_and_no_private_or_staff_routes(self):
        for url in ("/library-preview/", self.detail_url, self.source_url):
            page = self.client.get(
                url, {"q": "فرع", "category": "تصنيف تجريبي", "material": "reference", "page": 1}
            )
            self.assertEqual(page.status_code, 200, page.content)
            self.assertIn("no-store", page["Cache-Control"])
            self.assertIn("noindex", page["X-Robots-Tag"])
            self.assertEqual(page["Referrer-Policy"], "no-referrer")
            self.assertEqual(len(page.cookies), 0)
            for secret in (
                "PRIVATE",
                self.receipt["public_ref"],
                self.transcript_source_id,
                "casework/staff",
                "csrfmiddlewaretoken",
                self.transcript["link_id"],
            ):
                self.assertNotContains(page, secret)
        self.assertContains(self.client.get(self.source_url, {"q": "فرع"}), "q=%D9%81%D8%B1%D8%B9")
        self.assertEqual(self.client.get(self.detail_url + "transcript/").status_code, 404)
        self.assertEqual(self.client.get(self.detail_url + "references/2/").status_code, 404)
        self.assertEqual(self.client.head(self.detail_url).content, b"")

    def test_http_host_network_method_filter_and_authority_forgery_denied(self):
        for extra in (
            {"REMOTE_ADDR": "192.0.2.1"},
            {"HTTP_HOST": "attacker.test"},
            {"HTTP_X_FORWARDED_FOR": "127.0.0.1"},
            {"HTTP_FORWARDED": "host=127.0.0.1"},
        ):
            self.assertIn(self.client.get("/library-preview/", **extra).status_code, {400, 403})
        for method in ("post", "put", "delete", "patch"):
            self.assertEqual(getattr(self.client, method)(self.detail_url, {}).status_code, 405)
        for query in (
            "?q=a&q=b",
            "?next=https://attacker.test",
            "?subject_id=publisher",
            "?page=-1",
            "?material=transcript",
        ):
            self.assertEqual(self.client.get("/library-preview/" + query).status_code, 400)
        with override_settings(FATWA_LIBRARY_PREVIEW_ENABLED=False):
            self.assertEqual(self.client.get(self.detail_url).status_code, 404)
            self.assertEqual(self.client.get("/library-preview/preview.css").status_code, 404)

    def test_xss_query_is_escaped_and_previous_private_guards_preserved(self):
        response = self.client.get("/library-preview/", {"q": "<script>alert(1)</script>"})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "<script>alert(1)</script>")
        self.assertContains(response, "&lt;script&gt;")
        self.assertEqual(self.client.get("/casework/staff/").status_code, 503)
        # Disabling the original casework web gate never enables a private route.
        with override_settings(FATWA_CASEWORK_WEB_ENABLED=True):
            self.assertEqual(
                self.client.get("/casework/staff/", REMOTE_ADDR="192.0.2.1").status_code, 403
            )

    def test_bounded_pagination_and_measured_read_cost(self):
        # One canonical fixture, actual SQL count/timing. No writes are performed.
        before = (
            PublicationEdition.objects.count(),
            KnowledgeRevision.objects.count(),
            KnowledgeAction.objects.count(),
        )
        with CaptureQueriesContext(connection) as queries:
            started = perf_counter()
            result = services.browse()
            elapsed = perf_counter() - started
        self.assertEqual(result["total"], 1)
        self.assertEqual(services.browse(page=2)["items"], [])
        self.assertEqual(
            before,
            (
                PublicationEdition.objects.count(),
                KnowledgeRevision.objects.count(),
                KnowledgeAction.objects.count(),
            ),
        )
        print(
            f"LIBRARY_PREVIEW_READ publications=1 relations=2 queries={len(queries)} seconds={elapsed:.4f}"
        )
        self.assertLess(len(queries), 100)


@override_settings(
    FATWA_LIBRARY_PREVIEW_ENABLED=True,
    FATWA_EXPERIMENTAL_PUBLICATION_ENABLED=True,
    FATWA_CASE_CITATIONS_ENABLED=True,
    FATWA_KNOWLEDGE_LINKS_ENABLED=True,
)
class AnswerMatchNavigationTests(SimpleTestCase):
    """Real public HTTP templates with fabricated already-readable source DTOs."""

    def setUp(self):
        super().setUp()
        policy = override_settings(
            FATWA_LIBRARY_PREVIEW_POLICY=PreviewPolicy(
                (), (), timezone.now() + timedelta(minutes=30), True
            )
        )
        policy.enable()
        self.addCleanup(policy.disable)
        # This template-only suite supplies fabricated, already-admitted DTOs.
        # The real privacy/source admission can access DB ledgers even when
        # privacy is disabled; its native HTTP tests run separately on PG.
        from . import views

        admission = patch.object(views.privacy, "public", return_value=None)
        admission.start()
        self.addCleanup(admission.stop)
        self.client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        self.publication_id = str(uuid.uuid4())
        self.detail_url = reverse("library_preview:detail", args=[self.publication_id])
        self.list_url = reverse("library_preview:index")
        self.body = "أحكام منفردة ثم الصلاة. بداية <عبارة>\nأَحكامُ\r\nالصَّلاة ثم نهاية"

    def edition(self, body=None):
        return {
            "id": self.publication_id,
            "title": "جواب اصطناعي",
            "category": "عبادات",
            "number": 1,
            "body": self.body if body is None else body,
            "references": [],
            "relations": {"references": [], "private_related": False},
            "history": [],
        }

    def detail_page(self, query, body=None):
        with patch.object(
            services, "read_response_projection", return_value=nullcontext(self.edition(body))
        ):
            return self.client.get(self.detail_url, {"q": query})

    def test_search_result_detail_jump_and_return_keep_exact_normalized_phrase(self):
        item = self.edition()
        item.pop("body")
        item["match_reasons"] = ["body"]
        with patch.object(services, "browse_response_projection", return_value=nullcontext({
            "items": [item], "categories": ["عبادات"], "total": 1,
            "has_previous": False, "has_next": False,
        })):
            result = self.client.get(self.list_url, {"q": "احكام الصلاة", "category": "عبادات"})
        self.assertContains(result, "تطابق في النص")
        self.assertNotContains(result, "بداية")
        with patch.object(
            services, "read_response_projection", return_value=nullcontext(self.edition())
        ):
            page = self.client.get(result.context["items"][0]["url"])
        self.assertContains(page, 'href="#answer-match"')
        self.assertContains(page, '<mark id="answer-match" tabindex="-1">أَحكامُ<br>الصَّلاة</mark>')
        self.assertContains(page, 'أحكام منفردة ثم الصلاة. بداية &lt;عبارة&gt;<br>')
        self.assertContains(page, " ثم نهاية")
        self.assertContains(page, "العودة إلى نتائج البحث والتصفية")
        self.assertEqual(page.context["return_url"], result.context["items"][0]["url"].replace(self.detail_url, self.list_url, 1))

    def test_blank_or_unmatched_query_keeps_plain_complete_original_body(self):
        for query in ("", "غير موجود", "\u064e"):
            with self.subTest(query=query):
                page = self.detail_page(query)
                self.assertNotContains(page, 'id="answer-match"')
                self.assertNotContains(page, 'href="#answer-match"')
                self.assertContains(page, 'أحكام منفردة ثم الصلاة. بداية &lt;عبارة&gt;<br>أَحكامُ<br>الصَّلاة ثم نهاية')

    def test_overlong_answer_keeps_original_body_without_guessed_target(self):
        from apps.editorial_search.highlights import MAX_TEXT_LENGTH

        body = "ك" * (MAX_TEXT_LENGTH + 1) + " نهاية"
        page = self.detail_page("نهاية", body)
        self.assertNotContains(page, 'id="answer-match"')
        self.assertNotContains(page, 'href="#answer-match"')
        self.assertContains(page, body)

    def test_normalized_category_selection_preserves_actual_filter_and_navigation(self):
        from urllib.parse import parse_qs, urlsplit

        category = "عِبادات"
        params = {"q": "أحكام", "category": category, "material": "reference", "page": 2}
        item = self.edition()
        item.pop("body")
        with patch.object(
            services,
            "browse_response_projection",
            return_value=nullcontext({
                "items": [item],
                "categories": ["عبادات", "معاملات"],
                "total": 25,
                "has_previous": True,
                "has_next": True,
            }),
        ) as browse:
            page = self.client.get(self.list_url, params)
        browse.assert_called_once_with(
            query="أحكام", category=category, material="reference", page=2
        )
        self.assertContains(page, '<option value="عبادات" selected>عبادات</option>', html=True)
        self.assertNotContains(page, "التصنيف المختار غير متاح حاليًا")
        self.assertContains(page, f'<a href="{self.list_url}">مسح البحث والتصفية</a>', html=True)
        for link, target_page in (
            (page.context["items"][0]["url"], 2),
            (page.context["previous_url"], 1),
            (page.context["next_url"], 3),
        ):
            self.assertEqual(
                parse_qs(urlsplit(link).query),
                {
                    "q": ["أحكام"],
                    "category": [category],
                    "material": ["reference"],
                    "page": [str(target_page)],
                },
            )

    def test_unavailable_category_keeps_generic_selected_option_and_clear(self):
        category = "تصنيف <قديم>"
        with patch.object(
            services,
            "browse_response_projection",
            return_value=nullcontext({
                "items": [],
                "categories": ["عبادات"],
                "total": 0,
                "has_previous": False,
                "has_next": False,
            }),
        ) as browse:
            page = self.client.get(self.list_url, {"category": category})
        browse.assert_called_once_with(query="", category=category, material="", page=1)
        self.assertContains(
            page,
            '<option value="تصنيف &lt;قديم&gt;" selected>التصنيف المختار غير متاح حاليًا</option>',
            html=True,
        )
        self.assertContains(page, f'<a href="{self.list_url}">مسح البحث والتصفية</a>', html=True)
        self.assertContains(page, "عدد النتائج: 0")
        self.assertNotContains(page, '<option value="عبادات" selected>عبادات</option>', html=True)

    def test_normalized_empty_category_displays_all_without_unavailable_option(self):
        with patch.object(
            services,
            "browse_response_projection",
            return_value=nullcontext({
                "items": [],
                "categories": ["عبادات"],
                "total": 0,
                "has_previous": False,
                "has_next": False,
            }),
        ) as browse:
            page = self.client.get(self.list_url, {"category": "َ"})
        browse.assert_called_once_with(query="", category="َ", material="", page=1)
        self.assertNotContains(page, "التصنيف المختار غير متاح حاليًا")
        self.assertNotContains(page, '<option value="عبادات" selected>عبادات</option>', html=True)
        self.assertContains(page, f'<a href="{self.list_url}">مسح البحث والتصفية</a>', html=True)

    def test_equal_normalized_category_variants_keep_stable_choices_and_exact_preference(self):
        variants = ["عبادات", "عِبادات"]
        for projected in (variants, list(reversed(variants))):
            for category, expected in (("عَبَادات", variants[0]), (variants[1], variants[1])):
                with self.subTest(projected=projected, category=category):
                    with patch.object(
                        services,
                        "browse_response_projection",
                        return_value=nullcontext({
                            "items": [],
                            "categories": projected,
                            "total": 0,
                            "has_previous": False,
                            "has_next": False,
                        }),
                    ) as browse:
                        page = self.client.get(self.list_url, {"category": category})
                    browse.assert_called_once_with(query="", category=category, material="", page=1)
                    self.assertEqual(page.context["categories"], variants)
                    self.assertEqual(page.context["selected_category"], expected)
                    self.assertContains(
                        page, f'<option value="{expected}" selected>{expected}</option>', html=True
                    )
                    other = next(value for value in variants if value != expected)
                    self.assertNotContains(
                        page, f'<option value="{other}" selected>{other}</option>', html=True
                    )

    def test_stale_page_with_matching_fatwas_has_exact_first_page_recovery(self):
        from urllib.parse import urlencode

        from django.utils.html import escape

        filters = {"q": "أحكام & الصلاة", "category": "عِبادات", "material": "reference", "page": 9}
        with patch.object(services, "browse_response_projection", return_value=nullcontext({
            "items": [], "categories": ["عبادات"], "total": 1,
            "has_previous": True, "has_next": False,
        })) as browse:
            response = self.client.get(self.list_url, filters)
        browse.assert_called_once_with(
            query=filters["q"], category=filters["category"], material="reference", page=9
        )
        first_query = "?" + urlencode({**filters, "page": 1})
        self.assertContains(response, "عدد النتائج: 1")
        self.assertNotContains(response, "لا توجد مواد متاحة مطابقة.")
        self.assertContains(
            response, f'<a href="{escape(first_query)}">العودة إلى الصفحة الأولى</a>', html=True
        )
        item = self.edition()
        item.pop("body")
        with patch.object(services, "browse_response_projection", return_value=nullcontext({
            "items": [item], "categories": ["عبادات"], "total": 1,
            "has_previous": False, "has_next": False,
        })) as browse:
            recovered = self.client.get(self.list_url + first_query)
        browse.assert_called_once_with(
            query=filters["q"], category=filters["category"], material="reference", page=1
        )
        self.assertContains(recovered, item["title"])
        self.assertNotContains(recovered, "العودة إلى الصفحة الأولى")

    def test_true_zero_matches_does_not_offer_stale_page_recovery(self):
        with patch.object(services, "browse_response_projection", return_value=nullcontext({
            "items": [], "categories": [], "total": 0,
            "has_previous": True, "has_next": False,
        })):
            response = self.client.get(self.list_url, {"q": "غير موجود", "page": 9})
        self.assertContains(response, "عدد النتائج: 0")
        self.assertContains(response, "لا توجد مواد متاحة مطابقة.")
        self.assertNotContains(response, "العودة إلى الصفحة الأولى")

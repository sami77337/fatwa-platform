"""Native catalog response must retain source-specific pins through outer callbacks."""
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from apps.casework import services as cases
from apps.experimental_publication import services as publications
from apps.experimental_publication.models import PublicationEdition
from apps.experimental_publication.tests import Authority
from apps.library_preview.policy import PreviewPolicy, PublicationGrant
from apps.precise_citations.test_support import FEATURES as CITATION_FEATURES, CitationFixture

from . import services, views
from .tests import FEATURES as KNOWLEDGE_FEATURES, FixtureAuthority


@override_settings(**{**KNOWLEDGE_FEATURES, **CITATION_FEATURES})
class LateCatalogTests(CitationFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        row = self.review_citations(self.save_citations())
        cases.record_decision(
            **self.common, answer_id=row["answer_id"], action="APPROVE",
            expected_revision=2, expected_evidence_version=1,
        )
        publication = publications.create_edition(
            **self.common, expected_revision=3, expected_evidence_version=1,
            title="Synthetic catalog marker",
            category="Synthetic catalog category", body="Reviewed synthetic body",
        )
        self.publication = PublicationEdition.objects.get(pk=publication["id"])
        config = override_settings(
            FATWA_EXPERIMENTAL_PUBLICATION_AUTHORITY=Authority(self.receipt["public_ref"]),
            FATWA_PUBLIC_KNOWLEDGE_AUTHORITY=FixtureAuthority(self.receipt["public_ref"]),
        )
        config.enable()
        self.addCleanup(config.disable)
        publications.act(**self.common, edition_id=publication["id"], action="REVIEW", reviewed=True)
        publications.act(**{**self.common, "subject_id": "publisher"}, edition_id=publication["id"], action="APPROVE")
        self.preview_policy = PreviewPolicy(
            (PublicationGrant(publication["id"], self.publication.content_sha256),),
            (), timezone.now() + timedelta(minutes=20), True,
        )
        configured = override_settings(FATWA_LIBRARY_PREVIEW_POLICY=self.preview_policy)
        configured.enable()
        self.addCleanup(configured.disable)
        self.client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")

    def assert_late_callback_denied(self, revoke):
        url = "/library-preview/knowledge/"
        self.assertContains(self.client.get(url), self.publication.title)
        state = {"rendered": False, "checked": False, "changed": False}
        original_render = views.render
        original_epoch = services._same_epoch

        def rendered(*args, **kwargs):
            response = original_render(*args, **kwargs)
            state["rendered"] = True
            return response

        def checked(*args, **kwargs):
            result = original_epoch(*args, **kwargs)
            if state["rendered"]:
                state["checked"] = True
            return result

        def replace_after_check(values):
            if state["checked"] and not state["changed"]:
                state["changed"] = True
                revoke()

        self.citation_authority.hook = replace_after_check
        try:
            with (
                patch.object(views, "render", side_effect=rendered),
                patch.object(services, "_same_epoch", side_effect=checked),
            ):
                denied = self.client.get(url)
            self.assertTrue(state["changed"], "The retained outer citation callback must execute")
            self.assertEqual(denied.status_code, 404)
            self.assertNotIn(self.publication.title, denied.content.decode())
            self.assertIn("no-store", denied["Cache-Control"])
        finally:
            self.citation_authority.hook = None
            settings.FATWA_LIBRARY_PREVIEW_POLICY = self.preview_policy
        self.assertContains(self.client.get(url), self.publication.title)

    def test_catalog_replacement_by_final_precise_source_callback_denies_response(self):
        def replace_policy():
            settings.FATWA_LIBRARY_PREVIEW_POLICY = replace(
                self.preview_policy, publications=()
            )

        self.assert_late_callback_denied(replace_policy)

    def test_catalog_withdrawal_by_final_precise_source_callback_rolls_back(self):
        def withdraw():
            publications.act(
                **{**self.common, "subject_id": "publisher"},
                edition_id=str(self.publication.pk), action="WITHDRAW",
            )

        self.assert_late_callback_denied(withdraw)
        self.assertFalse(self.publication.actions.filter(action="WITHDRAW").exists())

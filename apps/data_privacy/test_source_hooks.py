"""Existing source originals, public fatwas and citation metadata retain privacy."""

import json
import os
from unittest import skipUnless
from unittest.mock import patch

from django.test import Client, TransactionTestCase, override_settings

from apps.case_citations import services as citations
from apps.casework import services as cases
from apps.experimental_publication import services as publications
from apps.experimental_publication.models import PublicationEdition
from apps.library_preview import services as preview
from apps.library_preview.tests import ENABLED as PREVIEW_FEATURES
from apps.library_preview.tests import PreviewFixture
from apps.record_suppression.test_support import SuppressionFixture
from apps.source_case_intake import desk_services, simulators
from apps.source_case_intake import http_tests as intake_http
from apps.source_case_intake import services as intake
from apps.source_rights import services as rights
from apps.source_rights.tests import Authority as RightsAuthority
from tests.casework.test_http import Directory, post

from . import services
from .catalog import locate
from .test_material_hooks import ExactGrants
from .test_support import Authority, PrivacyFixture


@override_settings(**PREVIEW_FEATURES)
class PublicSourcePrivacyTests(ExactGrants, PreviewFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.edition_row = PublicationEdition.objects.get(pk=self.edition["id"])
        with override_settings(
            FATWA_SOURCE_RIGHTS_ENABLED=True,
            FATWA_SOURCE_RIGHTS_AUTHORITY=RightsAuthority(self.receipt["public_ref"]),
        ):
            self.source_id = rights.register(
                **self.common, kind="TOC_METADATA", target_id=self.heading.pk
            )["id"]
        self.privacy_on()

    def public_copy(self):
        self.admit("PUBLICATION", self.edition["id"], "READ", "SEARCH", actor=None, level="PUBLIC")
        self.admit("ANSWER", self.edition_row.answer_id, "PUBLISH", actor="publisher")
        return self.admit("SOURCE_VERSION", self.source_id, "PUBLISH", actor="publisher")

    def test_public_copy_and_current_original_publish_are_independent_before_metadata(self):
        self.label("PUBLICATION", self.edition["id"], level="PUBLIC")
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)
        self.public_copy()
        result = preview.read(self.edition["id"])
        self.assertEqual(result["title"], self.edition_row.title)
        self.assertEqual(result["relations"]["references"], [])
        self.assertFalse(result["relations"]["private_related"])
        self.admit("KNOWLEDGE_REVISION", self.reference_link["id"], "PUBLISH", actor="publisher")
        result = preview.read(self.edition["id"])
        self.assertEqual(len(result["relations"]["references"]), 1)
        self.assertNotIn(self.transcript_text, repr(result))
        self.assertEqual(preview.browse()["total"], 1)
        self.assertEqual(self.client.get(self.detail_url).status_code, 200)
        with self.assertRaises(services.PrivacyDenied):
            services.require(
                "SOURCE_VERSION", self.source_id, principal=services.public_principal()
            )

    def test_source_read_cannot_replace_publish_and_revoked_source_removes_counts(self):
        self.admit("PUBLICATION", self.edition["id"], "READ", "SEARCH", actor=None, level="PUBLIC")
        self.admit("ANSWER", self.edition_row.answer_id, "PUBLISH", actor="publisher")
        self.admit("SOURCE_VERSION", self.source_id, "READ", actor="publisher")
        self.assertEqual(preview.browse()["total"], 0)
        self.assertEqual(self.client.get(self.detail_url).status_code, 404)
        key = self.admit("SOURCE_VERSION", self.source_id, "PUBLISH", actor="publisher")[0]
        self.assertEqual(preview.browse()["total"], 1)
        del self.privacy.grants[key]
        self.assertEqual(preview.browse()["total"], 0)
        self.assertEqual(self.client.get(self.source_url).status_code, 404)

    def test_last_public_projection_callback_revocation_is_uniform_http_404(self):
        key = self.public_copy()[0]
        original = preview._projection

        def compose_then_revoke(*args, **kwargs):
            result = original(*args, **kwargs)
            del self.privacy.grants[key]
            return result

        with patch.object(preview, "_projection", side_effect=compose_then_revoke):
            response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(self.edition_row.body.encode(), response.content)
        self.admit("SOURCE_VERSION", self.source_id, "PUBLISH", actor="publisher")
        self.assertEqual(self.client.get(self.detail_url).status_code, 200)

    def test_public_detail_read_does_not_inherit_highlight_search_permission(self):
        from apps.library_preview import views

        self.admit("PUBLICATION", self.edition["id"], "READ", actor=None, level="PUBLIC")
        self.admit("ANSWER", self.edition_row.answer_id, "PUBLISH", actor="publisher")
        self.admit("SOURCE_VERSION", self.source_id, "PUBLISH", actor="publisher")
        query = self.edition_row.body.split()[0]
        # The direct read remains permitted, but no search-derived placement
        # or match marker may be produced without the separate SEARCH grant.
        page = self.client.get(self.detail_url, {"q": query})
        self.assertNotContains(page, 'id="answer-match"')
        self.assertContains(page, self.edition_row.body)
        with patch.object(views, "first_literal_phrase", side_effect=AssertionError("search without grant")):
            self.assertContains(self.client.get(self.detail_url, {"q": query}), self.edition_row.body)
        key = self.admit("PUBLICATION", self.edition["id"], "SEARCH", actor=None, level="PUBLIC")[0]
        self.assertContains(self.client.get(self.detail_url, {"q": query}), 'id="answer-match"')
        del self.privacy.grants[key]
        self.assertNotContains(self.client.get(self.detail_url, {"q": query}), 'id="answer-match"')

    def test_public_detail_highlight_revoked_during_html_render_is_withheld(self):
        from apps.library_preview import views

        self.public_copy()
        query = self.edition_row.body.split()[0]
        key = self.admit("PUBLICATION", self.edition["id"], "SEARCH", actor=None, level="PUBLIC")[0]
        original = views.render

        def render_then_revoke(*args, **kwargs):
            response = original(*args, **kwargs)
            del self.privacy.grants[key]
            return response

        with patch.object(views, "render", side_effect=render_then_revoke):
            denied = self.client.get(self.detail_url, {"q": query})
        self.assertEqual(denied.status_code, 404)
        self.assertNotIn(self.edition_row.body.encode(), denied.content)
        self.assertNotContains(self.client.get(self.detail_url, {"q": query}), 'id="answer-match"')

    def test_private_reference_search_and_open_have_separate_current_source_grants(self):
        self.admit("CASE", self.receipt["case_id"], "READ", "SEARCH")
        target = self.label("SOURCE_VERSION", self.source_id)
        self.assertEqual(citations.search_sources(**self.common)["editions"], [])
        with self.assertRaises(cases.CaseConflict):
            citations.read_source(**self.common, edition_id=self.catalog_id, source_row_id=2)
        self.permit(target, "CONFIDENTIAL", "READ")
        self.assertEqual(
            citations.read_source(**self.common, edition_id=self.catalog_id, source_row_id=2)[
                "source"
            ]["source_row_id"],
            2,
        )
        self.assertEqual(citations.search_sources(**self.common)["editions"], [])
        self.permit(target, "CONFIDENTIAL", "SEARCH")
        self.assertEqual(len(citations.search_sources(**self.common)["editions"]), 1)

    def test_publication_approval_requires_edition_and_source_publish_without_reclassifying(self):
        # The existing independently approved edition can be inspected privately
        # only after its own label; a CASE label does not reveal its body.
        self.admit("CASE", self.receipt["case_id"], "READ", "SEARCH")
        self.assertEqual(publications.desk(**self.common)["editions"], [])
        self.admit("PUBLICATION", self.edition["id"], "READ")
        desk = publications.desk(**self.common)
        self.assertEqual(len(desk["editions"]), 1)
        self.assertIsNone(desk["approved"])
        self.assertEqual(preview.browse()["total"], 0)


@override_settings(**intake_http.DESK_SETTINGS)
class SourceIntakePrivacyTests(PrivacyFixture, SuppressionFixture, TransactionTestCase):
    # Reuse the exact native source fixture without inheriting its unrelated tests.
    def setUp(self):
        intake_http.SourceDeskHTTPTests.setUp(self)
        self.directory.projection_epoch = lambda: repr(self.directory.current)
        self.authority = Authority()
        self.target = locate("CASE", self.root["case_id"])
        configured = override_settings(
            FATWA_DATA_PRIVACY_ENABLED=True, FATWA_DATA_PRIVACY_AUTHORITY=self.authority
        )
        configured.enable()
        self.addCleanup(configured.disable)
        self.common = dict(
            subject_id=self.directory.current.subject_id,
            provider=self.directory,
            synthetic_fixtures_only=True,
        )

    def admit(self, kind, identifier, *actions):
        target = locate(kind, identifier)
        if not services.history(target):
            self.classify(target)
        return [self.allow(target, "CONFIDENTIAL", action) for action in actions]

    def transition_state(self, receipt_id):
        from apps.casework.models import Case, CaseEvent, CaseEvidence, CaseSource
        from apps.delivery_queue.models import RequesterTrackingToken
        from apps.source_case_intake.models import EvidenceBinding, ReviewTicket, SourceReceipt

        from .models import ClassificationRevision

        row = SourceReceipt.objects.get(pk=receipt_id)
        models = (Case, CaseEvidence, CaseEvent, CaseSource, RequesterTrackingToken,
                  EvidenceBinding, ReviewTicket, ClassificationRevision)
        target = locate("SOURCE_RECEIPT", receipt_id)
        return {
            "counts": [model.objects.count() for model in models],
            "raw": bytes(row.raw),
            "sha256": row.sha256,
            "target": target,
            "history": [entry.digest for entry in services.history(target)],
        }

    def test_direct_split_classify_only_cannot_create_case_or_binding(self):
        receipt_id = self.held["receipt_id"]
        target = locate("SOURCE_RECEIPT", receipt_id)
        self.classify(target)
        self.assertIsNone(target.case_id)
        before = self.transition_state(receipt_id)
        with self.assertRaises(services.PrivacyDenied):
            intake.resolve_review(
                **self.common, receipt_id=receipt_id, action="NEW_CASE",
                note="قرار فصل اصطناعي",
            )
        self.assertEqual(self.transition_state(receipt_id), before)

    def test_direct_pending_resume_classify_only_cannot_create_case_or_binding(self):
        pending = intake.capture(
            raw=simulators.telegram(8, sender=333),
            context=simulators.context("telegram"),
            synthetic_fixtures_only=True,
        )
        target = locate("SOURCE_RECEIPT", pending.pk)
        self.classify(target)
        self.assertEqual(intake._result(pending)["status"], "PENDING")
        before = self.transition_state(pending.pk)
        with self.assertRaises(services.PrivacyDenied):
            desk_services.resume(**self.common, receipt_id=pending.pk)
        self.assertEqual(self.transition_state(pending.pk), before)
        self.assertEqual(intake._result(pending)["status"], "PENDING")

    def test_direct_split_prebind_read_revocation_rolls_back_owned_mutation(self):
        receipt_id = self.held["receipt_id"]
        old_target = locate("SOURCE_RECEIPT", receipt_id)
        self.classify(old_target)
        read = self.allow(old_target, "CONFIDENTIAL", "READ")
        before = self.transition_state(receipt_id)
        original = intake._new_case
        created = []

        def revoke_during_write(*args, **kwargs):
            result = original(*args, **kwargs)
            created.append(result["case_id"])
            self.authority.grants.pop(read)
            return result

        with patch.object(intake, "_new_case", side_effect=revoke_during_write):
            with self.assertRaises(services.PrivacyDenied):
                intake.resolve_review(
                    **self.common, receipt_id=receipt_id, action="NEW_CASE",
                    note="قرار فصل اصطناعي",
                )
        self.assertEqual(len(created), 1)
        self.assertEqual(self.transition_state(receipt_id), before)

    def test_direct_split_valid_prebind_read_never_reclassifies_bound_source(self):
        receipt_id = self.held["receipt_id"]
        old_target = locate("SOURCE_RECEIPT", receipt_id)
        self.classify(old_target)
        self.allow(old_target, "CONFIDENTIAL", "READ")
        old_history = [entry.digest for entry in services.history(old_target)]
        result = intake.resolve_review(
            **self.common, receipt_id=receipt_id, action="NEW_CASE",
            note="قرار فصل اصطناعي",
        )
        self.assertEqual(result["status"], "CREATED")
        new_target = locate("SOURCE_RECEIPT", receipt_id)
        self.assertIsNotNone(new_target.case_id)
        self.assertNotEqual(old_target.source_digest, new_target.source_digest)
        self.assertEqual([entry.digest for entry in services.history(new_target)], old_history)
        self.assertNotIn(new_target.case_ref, self.directory.current.case_keys)
        with self.assertRaisesMessage(
            services.PrivacyDenied, "privacy_classification_source_changed"
        ):
            services.current(new_target)
        with self.assertRaises(services.PrivacyDenied):
            services.require("SOURCE_RECEIPT", receipt_id, principal=self.principal())


    def test_native_privacy_response_binding_returns_only_opaque_ack(self):
        from copy import copy

        from django.conf import settings

        from apps.source_case_intake.models import EvidenceBinding

        receipt_id = self.held["receipt_id"]
        self.admit("SOURCE_RECEIPT", receipt_id, "READ", "SEARCH")
        old = locate("SOURCE_RECEIPT", receipt_id)
        before_history = [entry.digest for entry in services.history(old)]
        middleware = ["apps.data_privacy.integration.PrivacyResponses", *settings.MIDDLEWARE]
        with override_settings(MIDDLEWARE=middleware):
            # A fresh handler loads the actual response middleware rather than
            # reusing the fixture client's already initialized legacy handler.
            client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1",
                            HTTP_HOST="127.0.0.1")
            client.cookies = copy(self.client.cookies)
            self.client = client
            self.page = client.get(intake_http.PATH)
            page = intake_http.SourceDeskHTTPTests.open(self, self.held)
            self.assertEqual(page.status_code, 200)
            fields = intake_http.SourceDeskHTTPTests.decision(
                self, page, decision="NEW_CASE", case_id="", token=""
            )
            result = post(client, intake_http.PATH, fields, page)
        self.assertEqual(result.status_code, 200, result.content)
        binding = EvidenceBinding.objects.get(receipt_id=receipt_id)
        self.assertContains(result, binding.case.public_ref)
        self.assertNotContains(result, "rt_")
        self.assertNotContains(result, str(binding.case_id))
        self.assertNotContains(result, self.held["sha256"])
        self.assertNotIn(binding.case.public_ref, self.directory.current.case_keys)
        new = locate("SOURCE_RECEIPT", receipt_id)
        self.assertEqual([entry.digest for entry in services.history(new)], before_history)
        with self.assertRaisesMessage(
            services.PrivacyDenied, "privacy_classification_source_changed"
        ):
            services.current(new)

    def test_native_stale_split_form_lost_read_creates_no_binding(self):
        receipt_id = self.held["receipt_id"]
        read, _ = self.admit("SOURCE_RECEIPT", receipt_id, "READ", "SEARCH")
        page = intake_http.SourceDeskHTTPTests.open(self, self.held)
        self.assertEqual(page.status_code, 200)
        fields = intake_http.SourceDeskHTTPTests.decision(
            self, page, decision="NEW_CASE", case_id="", token=""
        )
        before = self.transition_state(receipt_id)
        self.authority.grants.pop(read)
        response = post(self.client, intake_http.PATH, fields, page)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.transition_state(receipt_id), before)


    def test_direct_followup_consumes_independent_old_source_and_target_reads(self):
        from apps.source_case_intake.models import EvidenceBinding

        receipt_id = self.held["receipt_id"]
        case = cases.Case.objects.get(pk=self.root["case_id"])
        source_pin = locate("SOURCE_RECEIPT", self.root["receipt_id"])
        case_pin = locate("CASE", case.pk)
        self.admit("SOURCE_RECEIPT", self.root["receipt_id"], "READ")
        self.admit("SOURCE_RECEIPT", receipt_id, "READ")
        self.classify(case_pin)
        # A valid requester token cannot substitute for the staff target READ.
        requester = services.requester_principal(case, cases._digest(self.root["token"]))
        for pin in (case_pin, source_pin):
            self.allow(pin, "CONFIDENTIAL", "READ", principal=requester)
        before = self.transition_state(receipt_id)
        params = dict(
            **self.common, receipt_id=receipt_id, action="FOLLOWUP",
            note="قرار ربط اصطناعي", case_id=str(case.pk), token=self.root["token"],
            expected_revision=case.revision, expected_evidence_version=case.evidence_version,
        )
        with self.assertRaises(services.PrivacyDenied):
            intake.resolve_review(**params)
        self.assertEqual(self.transition_state(receipt_id), before)
        self.allow(case_pin, "CONFIDENTIAL", "READ")
        result = intake.resolve_review(**params)
        self.assertEqual(result["status"], "FOLLOWUP")
        self.assertEqual(result["public_ref"], self.root["public_ref"])
        self.assertIsNone(result["token"])
        binding = EvidenceBinding.objects.get(receipt_id=receipt_id)
        self.assertEqual(binding.case_id, case.pk)
        self.assertEqual(binding.evidence.version, 2)
        case.refresh_from_db()
        self.assertEqual(case.evidence_version, 2)
        new = locate("SOURCE_RECEIPT", receipt_id)
        self.assertEqual([entry.digest for entry in services.history(new)], before["history"])
        with self.assertRaisesMessage(
            services.PrivacyDenied, "privacy_classification_source_changed"
        ):
            services.current(new)

    def test_native_privacy_response_pending_resume_bind_returns_opaque_ack(self):
        from copy import copy

        from django.conf import settings

        from apps.source_case_intake.models import EvidenceBinding
        from tests.casework.test_http import hidden

        pending = intake.capture(
            raw=simulators.telegram(8, sender=333),
            context=simulators.context("telegram"),
            synthetic_fixtures_only=True,
        )
        self.admit("SOURCE_RECEIPT", pending.pk, "READ", "SEARCH")
        old = locate("SOURCE_RECEIPT", pending.pk)
        history = [entry.digest for entry in services.history(old)]
        middleware = ["apps.data_privacy.integration.PrivacyResponses", *settings.MIDDLEWARE]
        with override_settings(MIDDLEWARE=middleware):
            client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1",
                            HTTP_HOST="127.0.0.1")
            client.cookies = copy(self.client.cookies)
            page = post(client, intake_http.PATH, {
                "action": "source_open", "receipt_id": str(pending.pk),
            }, self.page)
            self.assertEqual(page.status_code, 200)
            result = post(client, intake_http.PATH, {
                "action": "source_resume", "receipt_id": str(pending.pk),
                "proof": hidden(page, "proof"), "confirm": "yes",
            }, page)
        self.assertEqual(result.status_code, 200, result.content)
        binding = EvidenceBinding.objects.get(receipt=pending)
        self.assertContains(result, "استؤنفت معالجة الحدث المحفوظ")
        self.assertNotContains(result, str(binding.case_id))
        self.assertNotContains(result, binding.case.public_ref)
        self.assertNotContains(result, pending.sha256)
        self.assertNotContains(result, "rt_")
        new = locate("SOURCE_RECEIPT", pending.pk)
        self.assertNotIn(new.case_ref, self.directory.current.case_keys)
        self.assertEqual([entry.digest for entry in services.history(new)], history)
        with self.assertRaisesMessage(
            services.PrivacyDenied, "privacy_classification_source_changed"
        ):
            services.current(new)

    def test_native_render_late_revocation_rolls_back_source_binding(self):
        from copy import copy

        from django.conf import settings

        from apps.source_case_intake import views

        receipt_id = self.held["receipt_id"]
        read, _ = self.admit("SOURCE_RECEIPT", receipt_id, "READ", "SEARCH")
        before = self.transition_state(receipt_id)
        original = views._page
        revoked = []

        def revoke_on_ack(*args, **kwargs):
            rendered = original(*args, **kwargs)
            if kwargs.get("resolved"):
                revoked.append(True)
                self.authority.grants.pop(read)
            return rendered

        middleware = ["apps.data_privacy.integration.PrivacyResponses", *settings.MIDDLEWARE]
        with override_settings(MIDDLEWARE=middleware):
            client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1",
                            HTTP_HOST="127.0.0.1")
            client.cookies = copy(self.client.cookies)
            self.client = client
            self.page = client.get(intake_http.PATH)
            page = intake_http.SourceDeskHTTPTests.open(self, self.held)
            fields = intake_http.SourceDeskHTTPTests.decision(
                self, page, decision="NEW_CASE", case_id="", token=""
            )
            with patch.object(views, "_page", side_effect=revoke_on_ack):
                result = post(client, intake_http.PATH, fields, page)
        self.assertTrue(revoked)
        self.assertEqual(result.status_code, 404)
        self.assertNotContains(result, b"rt_", status_code=404)
        self.assertEqual(self.transition_state(receipt_id), before)

    def test_direct_split_suppression_snapshot_change_rolls_back_owned_mutation(self):
        from apps.record_suppression import store as suppression
        from apps.record_suppression.catalog import SuppressionDenied

        receipt_id = self.held["receipt_id"]
        self.admit("SOURCE_RECEIPT", receipt_id, "READ")
        before = self.transition_state(receipt_id)
        original = intake._new_case
        changed = []

        class JournalPin:
            # Unit-injected snapshot failure at the actual native mutation
            # boundary; this does not simulate or certify a POSIX journal.
            heads = {}

            def final_pins(self):
                if changed:
                    raise SuppressionDenied("suppression_decision_changed")

        def change_during_write(*args, **kwargs):
            result = original(*args, **kwargs)
            changed.append(True)
            return result

        with patch.object(suppression, "snapshot", return_value=JournalPin()):
            with patch.object(intake, "_new_case", side_effect=change_during_write):
                with self.assertRaisesMessage(
                    SuppressionDenied, "suppression_decision_changed"
                ):
                    intake.resolve_review(
                        **self.common, receipt_id=receipt_id, action="NEW_CASE",
                        note="قرار فصل اصطناعي",
                    )
        self.assertTrue(changed)
        self.assertEqual(self.transition_state(receipt_id), before)


    @skipUnless(os.name == "posix", "real suppression journal requires POSIX flock/fsync")
    def test_configured_suppression_journal_prior_history_blocks_binding(self):
        from apps.record_suppression import store as suppression
        from apps.record_suppression.catalog import SuppressionDenied
        from apps.source_case_intake.models import EvidenceBinding

        held = self.held["receipt_id"]
        pending = intake.capture(
            raw=simulators.telegram(8, sender=333),
            context=simulators.context("telegram"),
            synthetic_fixtures_only=True,
        )
        self.admit("SOURCE_RECEIPT", held, "READ")
        self.admit("SOURCE_RECEIPT", pending.pk, "READ")
        self.enable_suppression(
            [("SOURCE_RECEIPT", held)], subjects=(self.directory.current.subject_id,)
        )
        self.assertEqual(suppression.snapshot().events, [])
        kwargs = dict(kind="SOURCE_RECEIPT", identifier=held,
                      subject=self.directory.current.subject_id)
        self.change(**kwargs)
        self.assertEqual(suppression.snapshot().heads[("SOURCE_RECEIPT", held)]["state"],
                         "SOFT_DELETED")
        before = self.transition_state(held)
        with self.assertRaises(SuppressionDenied):
            intake.resolve_review(**self.common, receipt_id=held, action="NEW_CASE",
                                  note="synthetic decision")
        self.assertEqual(self.transition_state(held), before)
        self.change("RESTORE", **kwargs)
        saved = suppression.snapshot()
        self.assertEqual(saved.heads[("SOURCE_RECEIPT", held)]["state"], "RESTORED")
        self.assertEqual(len(saved.events), 2)
        with self.assertRaisesMessage(SuppressionDenied, "suppression_source_binding_requires_review"):
            intake.resolve_review(**self.common, receipt_id=held, action="NEW_CASE",
                                  note="synthetic decision")
        self.assertEqual(self.transition_state(held), before)
        # An unrelated, unsuppressed source remains eligible under this real
        # nonempty journal, without moving any decision or inheriting a grant.
        self.assertEqual(desk_services.resume(**self.common, receipt_id=pending.pk)["status"], "CREATED")
        self.assertTrue(EvidenceBinding.objects.filter(receipt=pending).exists())
        self.assertEqual(suppression.snapshot().watermark, saved.watermark)
        self.assertEqual(suppression.snapshot().events, saved.events)

    @skipUnless(os.name == "posix", "real suppression journal requires POSIX flock/fsync")
    def test_configured_suppression_journal_changed_during_binding_rolls_back(self):
        from apps.record_suppression import store as suppression
        from apps.record_suppression.catalog import SuppressionDenied

        held = self.held["receipt_id"]
        pending = intake.capture(
            raw=simulators.telegram(8, sender=333),
            context=simulators.context("telegram"),
            synthetic_fixtures_only=True,
        )
        pending_id = str(pending.pk)
        self.admit("SOURCE_RECEIPT", held, "READ")
        self.enable_suppression(
            [("SOURCE_RECEIPT", pending_id)], subjects=(self.directory.current.subject_id,)
        )
        before = self.transition_state(held)
        original = intake._new_case
        changed = []

        def suppress_other_source(*args, **kwargs):
            result = original(*args, **kwargs)
            decision = self.change(kind="SOURCE_RECEIPT", identifier=pending_id,
                                   subject=self.directory.current.subject_id)
            changed.append(decision["state"])
            return result

        with patch.object(intake, "_new_case", side_effect=suppress_other_source):
            with self.assertRaisesMessage(SuppressionDenied, "suppression_decision_changed"):
                intake.resolve_review(**self.common, receipt_id=held, action="NEW_CASE",
                                      note="synthetic decision")
        self.assertEqual(changed, ["SOFT_DELETED"])
        self.assertEqual(self.transition_state(held), before)
        # The journal is intentionally external, so its appended decision
        # survives the SQL rollback. A fresh request fails closed instead of
        # adopting an old prefix; explicit reconciliation is required.
        with self.assertRaisesMessage(SuppressionDenied, "suppression_reconciliation_required"):
            suppression.snapshot()
        floor = suppression.snapshot(allow_pending=True)
        self.assertEqual(len(floor.events), 1)
        self.assertEqual(floor.saved, [])
        self.assertEqual(floor.heads[("SOURCE_RECEIPT", pending_id)]["state"], "SOFT_DELETED")

    def test_native_staff_session_use_revoked_during_binding_ack_render(self):
        from django.conf import settings

        from apps.source_case_intake import views
        from apps.staff_sessions.authority import ReauthenticationRule, SessionAuthority
        from apps.staff_sessions.models import Session

        directory = self.directory

        class CurrentAuthority(SessionAuthority):
            denied = False

            def projection_epoch(self):
                return repr(("synthetic-source-session-v1", self.denied))

            def permits(self, **values):
                resource = values["resource"]
                return (
                    values["subject_id"] == directory.current.subject_id
                    and values["provider_id"] == directory.provider_id
                    and values["action"] in {"ISSUE", "USE"}
                    and not self.denied
                    and resource["subject_id"] == directory.current.subject_id
                    and resource["surface"] == "CASEWORK"
                )

            def reauthentication(self, **values):
                return ReauthenticationRule(True, 90)

        session = CurrentAuthority()
        receipt_id = self.held["receipt_id"]
        self.admit("SOURCE_RECEIPT", receipt_id, "READ", "SEARCH")
        before = self.transition_state(receipt_id)
        original = views._page
        revoked = []

        def revoke_after_render(*args, **kwargs):
            rendered = original(*args, **kwargs)
            if kwargs.get("resolved"):
                revoked.append(True)
                session.denied = True
            return rendered

        middleware = [
            "apps.staff_sessions.middleware.SessionContext",
            "apps.data_privacy.integration.PrivacyResponses",
            *settings.MIDDLEWARE,
        ]
        with override_settings(
            MIDDLEWARE=middleware,
            FATWA_STAFF_SESSIONS_ENABLED=True,
            FATWA_STAFF_SESSION_RUNTIME_EPOCH="synthetic-source-binding-session-v1",
            FATWA_STAFF_SESSION_AUTHORITY=session,
        ):
            client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1",
                            HTTP_HOST="127.0.0.1")
            login_page = client.get(intake_http.PATH + "login/")
            response = post(client, intake_http.PATH + "login/",
                            {"credential": directory.credential}, login_page)
            self.assertEqual(response.status_code, 303, response.content)
            self.assertEqual(Session.objects.count(), 1)
            self.client = client
            self.page = client.get(intake_http.PATH)
            self.assertEqual(self.page.status_code, 200, self.page.content)
            page = intake_http.SourceDeskHTTPTests.open(self, self.held)
            self.assertEqual(page.status_code, 200, page.content)
            fields = intake_http.SourceDeskHTTPTests.decision(
                self, page, decision="NEW_CASE", case_id="", token=""
            )
            with patch.object(views, "_page", side_effect=revoke_after_render):
                response = post(client, intake_http.PATH, fields, page)
        self.assertTrue(revoked)
        self.assertIn(response.status_code, (403, 404))
        self.assertNotContains(response, "rt_", status_code=response.status_code)
        self.assertNotContains(response, self.held["sha256"], status_code=response.status_code)
        self.assertEqual(self.transition_state(receipt_id), before)

    def test_native_source_attachment_staff_read_revocation_rolls_back_mutation(self):
        from apps.case_attachments.models import CaseAttachment
        from apps.source_case_intake.models import AttachmentBinding

        case = cases.Case.objects.get(pk=self.root["case_id"])
        case_pin = locate("CASE", case.pk)
        source_pin = locate("SOURCE_RECEIPT", self.root["receipt_id"])
        self.admit("CASE", case.pk, "READ", "SEARCH")
        staff_read, _ = self.admit("SOURCE_RECEIPT", self.root["receipt_id"], "READ", "SEARCH")
        requester = services.requester_principal(case, cases._digest(self.root["token"]))
        for pin in (case_pin, source_pin):
            self.allow(pin, "CONFIDENTIAL", "READ", principal=requester)
        page = intake_http.SourceDeskHTTPTests.open(self, self.root)
        self.assertEqual(page.status_code, 200)
        initial = (case.revision, case.evidence_version)
        validate = intake.attachments._validate
        revoked = False

        def revoke(*args, **kwargs):
            nonlocal revoked
            checked = validate(*args, **kwargs)
            # Revoke only the staff source READ after native form admission;
            # case scope, requester capability and its exact grants stay valid.
            if not revoked:
                revoked = True
                self.authority.grants.pop(staff_read)
            return checked

        with patch.object(intake.attachments, "_validate", side_effect=revoke):
            response = intake_http.SourceDeskHTTPTests.upload(self, page)
        self.assertTrue(revoked)
        self.assertEqual(response.status_code, 409)
        self.assertFalse(CaseAttachment.objects.filter(case_id=case.pk).exists())
        self.assertFalse(AttachmentBinding.objects.filter(receipt_id=self.root["receipt_id"]).exists())
        case.refresh_from_db()
        self.assertEqual((case.revision, case.evidence_version), initial)
        self.assertEqual(cases.requester_status(self.root["token"], synthetic_fixtures_only=True)["revision"], initial[0])

    def test_bound_and_unbound_receipts_are_filtered_before_inbox_metadata_and_raw(self):
        self.assertEqual(desk_services.inbox(**self.common)["receipts"], [])
        self.admit("CASE", self.root["case_id"], "READ", "SEARCH")
        self.admit("SOURCE_RECEIPT", self.root["receipt_id"], "READ", "SEARCH")
        listing = desk_services.inbox(**self.common)
        self.assertEqual(
            [row["receipt_id"] for row in listing["receipts"]], [self.root["receipt_id"]]
        )
        self.assertIsNone(listing["next_page"])
        self.admit("SOURCE_RECEIPT", self.held["receipt_id"], "READ", "SEARCH")
        self.assertEqual(len(desk_services.inbox(**self.common)["receipts"]), 2)
        response = post(
            self.client,
            "/casework/staff/",
            {"action": "source_raw_view", "receipt_id": self.held["receipt_id"]},
            self.page,
        )
        self.assertEqual(response.status_code, 200)
        response = post(
            self.client,
            "/casework/staff/",
            {"action": "source_raw", "receipt_id": self.held["receipt_id"]},
            self.page,
        )
        self.assertEqual(response.status_code, 409)
        self.admit("SOURCE_RECEIPT", self.held["receipt_id"], "EXPORT")
        response = post(
            self.client,
            "/casework/staff/",
            {"action": "source_raw", "receipt_id": self.held["receipt_id"]},
            self.page,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.content, intake.staff_raw(receipt_id=self.held["receipt_id"], **self.common)
        )


@override_settings(
    **{
        **intake_http.DESK_SETTINGS,
        "ROOT_URLCONF": "apps.requester_portal.urls",
        "FATWA_REQUESTER_PORTAL_ENABLED": True,
    }
)
class RequesterSourceHistoryPrivacyTests(PrivacyFixture, TransactionTestCase):
    """The canonical token authorizes the case, not every copied source reply."""

    REPLY = "SOURCE-RECEIPT PRIVATE SYNTHETIC REPLY"
    DIRECT = "DIRECT SYNTHETIC REQUESTER REPLY"

    def setUp(self):
        with override_settings(FATWA_DATA_PRIVACY_ENABLED=False):
            self.receipt = intake_http.receive(simulators.telegram())
            raw = json.loads(simulators.telegram(2, parent=1))
            raw["message"]["text"] = self.REPLY
            self.reply = intake.ingest(
                raw=simulators.raw(raw),
                context=simulators.context("telegram"),
                token=self.receipt["token"],
                synthetic_fixtures_only=True,
            )
            self.assertEqual(self.reply["status"], "FOLLOWUP")
            cases.add_followup(
                token=self.receipt["token"],
                text=self.DIRECT,
                expected_revision=2,
                synthetic_fixtures_only=True,
            )
        self.directory = Directory()
        self.directory.projection_epoch = lambda: repr(self.directory.current)
        self.directory.grant(self.receipt["public_ref"])
        self.authority = Authority()
        configured = override_settings(
            FATWA_DATA_PRIVACY_ENABLED=True,
            FATWA_DATA_PRIVACY_AUTHORITY=self.authority,
            FATWA_CASEWORK_IDENTITY_PROVIDER=self.directory,
        )
        configured.enable()
        self.addCleanup(configured.disable)
        self.target = locate("CASE", self.receipt["case_id"])
        self.original = locate("SOURCE_RECEIPT", self.receipt["receipt_id"])
        self.reply_target = locate("SOURCE_RECEIPT", self.reply["receipt_id"])
        self.requester = services.requester_principal(
            cases.Case.objects.get(pk=self.receipt["case_id"]),
            cases._digest(self.receipt["token"]),
        )
        for target in (self.target, self.original, self.reply_target):
            self.classify(target)
        for target in (self.target, self.original):
            self.allow(target, "CONFIDENTIAL", "READ", principal=self.requester)
        # Exact staff READ and exact requester SEARCH are not requester READ.
        self.allow(self.reply_target, "CONFIDENTIAL", "READ")
        self.allow(self.reply_target, "CONFIDENTIAL", "SEARCH", principal=self.requester)
        self.client = Client(
            enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1"
        )

    def snapshot(self):
        from apps.requester_access_review.services import requester_snapshot

        return requester_snapshot(
            self.receipt["token"], synthetic_fixtures_only=True
        )["requester_history"]

    def grant_reply_read(self):
        return self.allow(
            self.reply_target, "CONFIDENTIAL", "READ", principal=self.requester
        )

    def test_exact_source_read_controls_copied_followup_in_native_snapshot(self):
        denied = self.snapshot()
        self.assertEqual([entry["kind"] for entry in denied], ["question", "followup"])
        self.assertNotIn(self.REPLY, repr(denied))
        self.assertEqual(denied[-1]["text"], self.DIRECT)
        self.assertEqual([entry["evidence_version"] for entry in denied], [1, 3])
        self.assertNotIn(self.reply_target.identifier, repr(denied))

        key = self.grant_reply_read()
        visible = self.snapshot()
        self.assertEqual([entry["kind"] for entry in visible], ["question", "followup", "followup"])
        self.assertEqual([entry["text"] for entry in visible[1:]], [self.REPLY, self.DIRECT])

        del self.authority.grants[key]
        self.assertEqual(self.snapshot(), denied)

    def test_requester_http_hides_and_restores_only_the_bound_source_reply(self):
        path = "/casework/status/"
        response = post(
            self.client, path, {"action": "unlock", "token": self.receipt["token"]},
            self.client.get(path),
        )
        self.assertEqual(response.status_code, 303)
        denied = self.client.get(path)
        self.assertContains(denied, self.DIRECT)
        self.assertNotContains(denied, self.REPLY)
        self.assertContains(denied, 'data-history-kind="followup"', count=1)
        self.assertNotContains(denied, self.reply_target.identifier)
        key = self.grant_reply_read()
        visible = self.client.get(path)
        self.assertContains(visible, self.REPLY)
        self.assertContains(visible, 'data-history-kind="followup"', count=2)
        del self.authority.grants[key]
        denied = self.client.get(path)
        self.assertContains(denied, self.DIRECT)
        self.assertNotContains(denied, self.REPLY)

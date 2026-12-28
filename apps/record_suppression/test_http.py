from unittest.mock import patch
from urllib.parse import urlencode

from django.test import Client, TransactionTestCase, override_settings

from apps.operational_workspace.test_support import CREDENTIALS
from tests.casework.test_http import hidden

from . import catalog, services, views
from .models import SuppressionEvent
from .test_support import FEATURES, Fixture


def send(client, path, fields, page):
    return client.post(
        path,
        urlencode({"csrfmiddlewaretoken": hidden(page, "csrfmiddlewaretoken"), **fields}),
        content_type="application/x-www-form-urlencoded",
    )


class HTTPFixture(Fixture):
    def setUp(self):
        super().setUp()
        self.client = Client(
            enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1"
        )

    def login(self, subject="admin", *, client=None):
        client = client or self.client
        path = "/casework/operations/login/"
        page = client.get(path)
        response = send(client, path, {"credential": CREDENTIALS[subject]}, page)
        self.assertEqual(response.status_code, 303, response.content)
        return client.get(views.OPERATIONAL_PATH)

    def item(self, page):
        result = send(
            self.client,
            views.OPERATIONAL_PATH,
            {"action": "rs_inspect", "kind": "CASE", "identifier": self.receipt["case_id"]},
            page,
        )
        self.assertEqual(result.status_code, 200, result.content)
        return result

    def preview(self, page):
        fields = {
            key: hidden(page, key)
            for key in (
                "kind",
                "identifier",
                "source_digest",
                "head",
                "watermark",
                "request_key",
                "operation",
            )
        }
        return send(
            self.client,
            views.OPERATIONAL_PATH,
            {"action": "rs_preview", **fields, "reason": "قرار إداري <script>لا ينفذ</script>"},
            page,
        )

    def confirm_fields(self, page):
        return {
            "action": "rs_apply",
            "plan": hidden(page, "plan"),
            "proof": hidden(page, "proof"),
            "confirmed": "yes",
        }

    def confirm(self, page):
        return send(self.client, views.OPERATIONAL_PATH, self.confirm_fields(page), page)


@override_settings(**FEATURES)
class SuppressionHTTPTests(HTTPFixture, TransactionTestCase):
    def impact(self, page, identifier=None):
        return send(
            self.client,
            views.OPERATIONAL_PATH,
            {"action": "rs_impact", "identifier": identifier or self.receipt["case_id"]},
            page,
        )

    def test_case_impact_only_counts_independently_authorized_catalog_targets(self):
        before = self.read()
        page = self.item(self.login())
        self.assertContains(page, 'data-action="impact"')
        report = self.impact(page)
        self.assertContains(report, 'data-impact-complete="false"')
        self.assertContains(report, 'data-kind="ANSWER"')
        self.assertContains(report, 'data-visible-count="1"')
        self.assertContains(report, "ليست معاينة إتلاف")
        self.assertNotContains(report, self.answer_id)
        self.assertNotContains(report, self.receipt["case_id"])
        self.assertNotContains(report, self.intake["original_question"])
        self.assertNotContains(report, before["answers"][-1]["text"])
        self.assertNotContains(report, "rs_apply")
        self.assertIn("no-store", report["Cache-Control"])
        self.assertEqual(SuppressionEvent.objects.count(), 0)
        self.assertEqual(self.journal.snapshot(), [])
        self.assertEqual(self.read(), before)

        # Revocation of the exact child audit permission must not leak a hidden
        # resource count or identify the resource; case audit alone is insufficient.
        self.suppression_authority.grants = {
            entry for entry in self.suppression_authority.grants
            if not (entry[0:4] == ("admin", "READ_AUDIT", "ANSWER", self.answer_id))
        }
        hidden = self.impact(report)
        self.assertEqual(hidden.status_code, 200)
        self.assertNotContains(hidden, 'data-kind="ANSWER"')
        self.assertNotContains(hidden, 'data-visible-count="0"')
        self.assertNotContains(hidden, self.answer_id)
        self.assertEqual(self.read(), before)
        self.assertEqual(SuppressionEvent.objects.count(), 0)
        self.assertEqual(self.journal.snapshot(), [])

    def test_case_impact_denies_ungranted_case_unknown_and_child_target_without_mutation(self):
        page = self.item(self.login())
        import uuid

        denied = self.impact(page, identifier=self.answer_id)
        self.assertEqual(denied.status_code, 409)
        self.assertNotIn(self.answer_id.encode(), denied.content)
        missing_id = str(uuid.uuid4())
        denied = self.impact(page, identifier=missing_id)
        self.assertEqual(denied.status_code, 409)
        self.assertNotIn(missing_id.encode(), denied.content)

        self.suppression_authority.grants = {
            entry for entry in self.suppression_authority.grants
            if not (entry[:4] == ("admin", "READ_AUDIT", "CASE", self.receipt["case_id"]))
        }
        denied = self.impact(page)
        self.assertEqual(denied.status_code, 409)
        self.assertNotIn(self.receipt["public_ref"].encode(), denied.content)
        self.assertEqual(SuppressionEvent.objects.count(), 0)
        self.assertEqual(self.journal.snapshot(), [])

    def test_case_impact_excludes_other_authorized_case_and_no_destructive_operation(self):
        import uuid
        from dataclasses import replace

        from apps.casework import services as cases
        from apps.casework.models import Case

        suffix = uuid.uuid4().hex
        other = cases.intake_case(
            **{
                **self.intake,
                "requester_id": "suppression-requester-" + suffix,
                "source_event_id": "suppression-source-" + suffix,
                "idempotency_key": "suppression-intake-" + suffix,
            }
        )
        other_case = Case.objects.get(pk=other["case_id"])
        for subject, actor in self.directory.identities.items():
            self.directory.identities[subject] = replace(
                actor, case_keys=actor.case_keys | {other["public_ref"]}
            )
        saved = cases.save_answer(
            case_id=other["case_id"],
            provider=self.directory,
            subject_id="mufti",
            text="جواب لقضية أخرى خارج الجرد المطلوب",
            expected_revision=other_case.revision,
            expected_evidence_version=other_case.evidence_version,
            synthetic_fixtures_only=True,
        )
        other_answer = saved["answers"][-1]["id"]
        for kind, identifier in (("CASE", other["case_id"]), ("ANSWER", other_answer)):
            self.suppression_authority.choices += ((kind, identifier),)
            target = catalog.target(kind, identifier)
            self.suppression_authority.grants.add(
                ("admin", "READ_AUDIT", kind, identifier, target.source_digest)
            )

        page = self.item(self.login())
        report = self.impact(page)
        self.assertContains(report, 'data-visible-count="1"')
        self.assertNotContains(report, 'data-visible-count="2"')
        self.assertNotContains(report, other["public_ref"])
        self.assertNotContains(report, other_answer)

        # Impact is not an admission route for either future irreversible action.
        fields = {
            key: hidden(page, key)
            for key in ("kind", "identifier", "source_digest", "head", "watermark", "request_key")
        }
        for operation in ("PURGE", "ANONYMIZATION"):
            denied = send(
                self.client,
                views.OPERATIONAL_PATH,
                {"action": "rs_preview", **fields, "operation": operation, "reason": "test"},
                page,
            )
            self.assertEqual(denied.status_code, 409)
        self.assertEqual(SuppressionEvent.objects.count(), 0)
        self.assertEqual(self.journal.snapshot(), [])
        self.assertTrue(self.read())

    def test_case_impact_late_render_revocation_withholds_whole_report(self):
        page = self.item(self.login())
        original = views.render

        def render(*args, **kwargs):
            response = original(*args, **kwargs)
            if args[1] == "record_suppression/impact.html":
                self.suppression_authority.revoke("READ_AUDIT")
            return response

        with patch.object(views, "render", side_effect=render):
            failed = self.impact(page)
        self.assertEqual(failed.status_code, 409)
        self.assertNotIn(b"data-visible-count", failed.content)
        self.assertEqual(SuppressionEvent.objects.count(), 0)
        self.assertEqual(self.journal.snapshot(), [])

    def test_already_suppressed_requester_reload_denies_the_actual_status_route(self):
        from apps.casework_web.requester_workspace import COOKIE

        path = "/casework/status/"
        locked = self.client.get(path)
        self.assertEqual(locked.status_code, 200)
        unlocked = send(
            self.client,
            path,
            {"action": "unlock", "token": self.receipt["token"]},
            locked,
        )
        self.assertEqual(unlocked.status_code, 303)
        self.assertEqual(unlocked["Location"], path)
        current = self.client.get(unlocked["Location"], follow=True)
        self.assertEqual(current.redirect_chain, [])
        self.assertEqual(current.wsgi_request.path, path)
        self.assertContains(current, self.receipt["public_ref"])
        self.assertContains(current, self.intake["original_question"])
        saved_cookie = self.client.cookies[COOKIE].value

        self.change()
        for follow in (False, True):
            self.client.cookies[COOKIE] = saved_cookie
            response = self.client.get(path, follow=follow)
            self.assertNotIn(self.receipt["public_ref"].encode(), response.content)
            self.assertNotIn(self.intake["original_question"].encode(), response.content)
            self.assertEqual(
                response.status_code,
                404,
                {
                    "path": response.wsgi_request.path,
                    "follow": follow,
                    "redirect_chain": getattr(response, "redirect_chain", []),
                    "private_content_absent": True,
                    "status": response.status_code,
                },
            )
            self.assertEqual(response.wsgi_request.path, path)
            self.assertNotIn("Location", response)
            self.assertEqual(getattr(response, "redirect_chain", []), [])
            self.assertIn("no-store", response["Cache-Control"])
            self.assertEqual(response.cookies[COOKIE]["max-age"], 0)

        self.client.cookies[COOKIE] = saved_cookie
        self.assertEqual(self.client.head(path).status_code, 404)
        self.assertEqual(self.client.get(path).status_code, 200)
        self.change("RESTORE")
        unlocked = send(
            self.client,
            path,
            {"action": "unlock", "token": self.receipt["token"]},
            self.client.get(path),
        )
        self.assertEqual(unlocked.status_code, 303)
        restored = self.client.get(path, follow=True)
        self.assertEqual(restored.redirect_chain, [])
        self.assertContains(restored, self.receipt["public_ref"])
        self.assertContains(restored, self.intake["original_question"])

    def test_native_preview_delete_audit_and_restore_preserve_original(self):
        page = self.item(self.login())
        self.assertNotContains(page, self.intake["original_question"])
        preview = self.preview(page)
        self.assertContains(preview, "مراجعة القرار قبل اعتماده")
        self.assertEqual(SuppressionEvent.objects.count(), 0)
        saved = self.confirm(preview)
        self.assertContains(saved, 'data-result="SOFT_DELETE"')
        self.assertEqual(self.confirm(preview).status_code, 409)
        with self.assertRaises(catalog.SuppressionDenied):
            self.read()
        item = self.item(self.client.get(views.OPERATIONAL_PATH))
        self.assertContains(item, 'data-state="SOFT_DELETED"')
        self.assertContains(item, "&lt;script&gt;")
        restored = self.confirm(self.preview(item))
        self.assertContains(restored, 'data-result="RESTORE"')
        self.assertEqual(self.read()["original_question"], self.intake["original_question"])
        self.assertEqual(SuppressionEvent.objects.count(), 2)

    def test_actual_organizer_cannot_admin_and_anonymous_csrf_and_get_mutation_fail(self):
        self.assertEqual(self.client.get(views.OPERATIONAL_PATH).status_code, 409)
        self.assertEqual(self.login("operator").status_code, 409)
        admin = self.login()
        self.assertEqual(admin.status_code, 200)
        self.assertEqual(
            self.client.post(views.OPERATIONAL_PATH, {"action": "rs_open"}).status_code, 403
        )
        self.assertEqual(
            self.client.get(views.OPERATIONAL_PATH + "?action=SOFT_DELETE").status_code, 400
        )
        self.assertEqual(SuppressionEvent.objects.count(), 0)

    def test_changed_source_and_confirmation_proof_do_not_change_journal(self):
        preview = self.preview(self.item(self.login()))
        fields = self.confirm_fields(preview)
        fields["plan"] = fields["plan"].replace('"SOFT_DELETE"', '"RESTORE"')
        self.assertEqual(
            send(self.client, views.OPERATIONAL_PATH, fields, preview).status_code, 400
        )
        self.assertEqual(self.journal.snapshot(), [])
        self.assertEqual(SuppressionEvent.objects.count(), 0)

    def test_late_render_revoke_rolls_back_sql_and_native_reconciliation_retains_suppression(self):
        preview = self.preview(self.item(self.login()))
        original = views.render

        def render(*args, **kwargs):
            response = original(*args, **kwargs)
            if args[1] == "record_suppression/saved.html":
                self.suppression_authority.revoke("SOFT_DELETE")
            return response

        with patch.object(views, "render", side_effect=render):
            failed = self.confirm(preview)
        self.assertEqual(failed.status_code, 409)
        self.assertNotIn(b"data-result=", failed.content)
        self.assertEqual(SuppressionEvent.objects.count(), 0)
        with self.assertRaises(catalog.SuppressionDenied):
            self.read()
        page = self.client.get(views.OPERATIONAL_PATH)
        self.assertContains(page, 'data-action="reconcile"')
        fields = {
            key: hidden(page, key)
            for key in (
                "kind",
                "identifier",
                "source_digest",
                "head",
                "watermark",
                "request_key",
                "operation",
            )
        }
        repair = send(
            self.client,
            views.OPERATIONAL_PATH,
            {"action": "rs_preview", **fields, "reason": "إعادة تطبيق القرار بعد التوقف"},
            page,
        )
        self.assertContains(repair, "RECONCILE")
        self.assertEqual(self.confirm(repair).status_code, 200)
        self.assertTrue(SuppressionEvent.objects.get().recovered)
        with self.assertRaises(catalog.SuppressionDenied):
            self.read()
        self.assertEqual(
            self.confirm(
                self.preview(self.item(self.client.get(views.OPERATIONAL_PATH)))
            ).status_code,
            200,
        )
        self.assertTrue(self.read())

    def test_last_requester_render_cannot_return_a_suppressed_case(self):
        from apps.requester_portal import views as requester_views

        original = requester_views.render
        plan = self.plan()
        fired = False

        def late(*args, **kwargs):
            nonlocal fired
            response = original(*args, **kwargs)
            if args[1] == "requester_portal/portal.html" and not fired:
                fired = True
                with services.apply(plan=plan, confirmed=True, **self.suppression_common()):
                    pass
            return response

        page = self.client.get("/casework/status/")
        unlocked = send(
            self.client,
            "/casework/status/",
            {"action": "unlock", "token": self.receipt["token"]},
            page,
        )
        self.assertEqual(unlocked.status_code, 303, unlocked.content)
        with patch.object(requester_views, "render", side_effect=late):
            response = self.client.get("/casework/status/")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(self.case.public_ref.encode(), response.content)
        # The native request rolled back, but the external decision still vetoes use.
        self.change("RECONCILE")
        self.change("RESTORE")
        self.assertTrue(self.read())

"""Native staff route: explicit selected range, signed browser token and no writes."""

from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from tests.casework.test_http import hidden, post

from .test_tag_candidates import FEATURES, TagFixture


@override_settings(**FEATURES, FATWA_CASE_ORGANIZATION_ENABLED=True,
                   FATWA_AI_GATEWAY_ENABLED=True, FATWA_AI_TAG_HTTP_ENABLED=True)
class TagHTTPTests(TagFixture, TransactionTestCase):
    def login(self, reviewer=False):
        client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        page = client.get("/casework/staff/login/")
        name = "reviewer" if reviewer else "editor"
        self.assertEqual(post(client, "/casework/staff/login/", {
            "credential": f"synthetic-{name}-credential-32-characters",
        }, page).status_code, 303)
        return client, client.get("/casework/staff/")

    def prepare(self, client, page, **changes):
        return post(client, "/casework/staff/ai-tags/", {
            "action": "prepare", "case_ref": self.receipt["public_ref"],
            "revision": "1", "evidence_version": "1", "start": "1", "end": "8",
            **changes,
        }, page)

    def test_native_review_only_and_preserves_every_human_record(self):
        client, home = self.login()
        desk = post(client, "/casework/staff/", {
            "action": "organization_open", "case_ref": self.receipt["public_ref"],
        }, home)
        self.assertContains(desk, "/casework/staff/ai-tags/")
        before = self.snapshot()
        prepared = self.prepare(client, desk)
        self.assertContains(prepared, 'data-tag-state="PREPARED"')
        self.assertContains(prepared, self.evidence.text[1:8])
        self.assertEqual(self.tag_provider.calls, [])
        self.assertIn("no-store", prepared["Cache-Control"])
        result = post(client, "/casework/staff/ai-tags/", {
            "action": "suggest", "state": hidden(prepared, "state"),
        }, prepared)
        self.assertContains(result, 'data-tag-state="UNREVIEWED"')
        self.assertContains(result, self.catalogue.entries[0].label)
        self.assertContains(result, self.evidence.text[1:3])
        self.assertNotContains(result, self.evidence.text)
        self.assertEqual(len(self.tag_provider.calls), 1)
        self.assertIn("no-store", result["Cache-Control"])
        self.assertEqual(before, self.snapshot())

    def test_disabled_forged_stale_extra_fields_and_cross_browser_denied(self):
        client, page = self.login()
        with override_settings(FATWA_AI_TAG_CANDIDATES_ENABLED=False):
            self.assertEqual(self.prepare(client, page).status_code, 404)
        self.assertEqual(self.prepare(client, page, revision="2").status_code, 409)
        self.assertEqual(self.prepare(client, page, unexpected="draft").status_code, 400)
        self.assertEqual(self.prepare(client, page, start="0").status_code, 409)
        prepared = self.prepare(client, page)
        self.assertEqual(prepared.status_code, 200, prepared.content)
        state = hidden(prepared, "state")
        other, other_page = self.login()
        self.assertEqual(post(other, "/casework/staff/ai-tags/", {
            "action": "suggest", "state": state,
        }, other_page).status_code, 400)
        self.assertEqual(post(client, "/casework/staff/ai-tags/", {
            "action": "suggest", "state": state + "!",
        }, prepared).status_code, 400)
        self.assertEqual(client.post("/casework/staff/ai-tags/", {
            "action": "suggest", "state": state,
        }).status_code, 403)
        self.tag_authority.denied.add("TAG_CATALOGUE")
        self.assertEqual(post(client, "/casework/staff/ai-tags/", {
            "action": "suggest", "state": state,
        }, prepared).status_code, 409)
        self.assertFalse(self.tag_provider.calls)

    def test_authority_rechecked_after_preparation_and_result_render(self):
        from . import tag_http
        client, page = self.login()
        real = tag_http.render

        def revoke(*args, **kwargs):
            response = real(*args, **kwargs)
            self.tag_authority.denied.add("TAG_CATALOGUE")
            return response

        with patch.object(tag_http, "render", side_effect=revoke):
            denied = self.prepare(client, page)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, self.evidence.text[1:8], status_code=409)
        self.tag_authority.denied.clear()
        prepared = self.prepare(client, page)
        with patch.object(tag_http, "render", side_effect=revoke):
            denied = post(client, "/casework/staff/ai-tags/", {
                "action": "suggest", "state": hidden(prepared, "state"),
            }, prepared)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, self.catalogue.entries[0].label, status_code=409)
        self.assertEqual(len(self.tag_provider.calls), 1)

    def test_staff_session_expiry_during_provider_denies_result(self):
        client, page = self.login()
        prepared = self.prepare(client, page)
        later = timezone.now() + timedelta(minutes=16)
        patch_clock = patch("apps.casework_web.access.timezone.now", return_value=later)
        self.tag_provider.hook = patch_clock.start
        try:
            denied = post(client, "/casework/staff/ai-tags/", {
                "action": "suggest", "state": hidden(prepared, "state"),
            }, prepared)
        finally:
            patch_clock.stop()
        self.assertIn(denied.status_code, (403, 409))
        self.assertNotContains(denied, self.catalogue.entries[0].label, status_code=denied.status_code)

    def test_outer_session_callback_revocation_withholds_prepared_and_suggested_content(self):
        from apps.staff_sessions import middleware as session_middleware
        from apps.staff_sessions.authority import ReauthenticationRule, SessionAuthority
        from . import tag_http

        class CurrentAuthority(SessionAuthority):
            hook = None

            def projection_epoch(self):
                return "synthetic-tag-session-epoch-v1"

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
        original_render = tag_http.render
        original_final = session_middleware._check
        armed = final_stage = fired = False
        disable_http = False

        def render(*args, **kwargs):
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
                if disable_http:
                    settings.FATWA_AI_TAG_HTTP_ENABLED = False
                else:
                    self.tag_authority.denied.add("TAG_CATALOGUE")

        middleware = [
            "apps.staff_sessions.middleware.SessionContext",
            "apps.data_privacy.integration.PrivacyResponses",
            *FEATURES["MIDDLEWARE"],
        ]
        with override_settings(
            FATWA_STAFF_SESSIONS_ENABLED=True,
            FATWA_STAFF_SESSION_RUNTIME_EPOCH="synthetic-tag-session-runtime-0001",
            FATWA_STAFF_SESSION_AUTHORITY=session,
            MIDDLEWARE=middleware,
        ):
            client, page = self.login()
            session.hook = revoke
            with (
                patch.object(tag_http, "render", side_effect=render),
                patch.object(session_middleware, "_check", side_effect=final_check),
            ):
                refused = self.prepare(client, page)
            self.assertTrue(fired)
            self.assertEqual(refused.status_code, 404)
            self.assertNotContains(refused, self.evidence.text[1:8], status_code=404)
            self.assertFalse(self.tag_provider.calls)

            self.tag_authority.denied.clear()
            session.hook = None
            prepared = self.prepare(client, page)
            self.assertEqual(prepared.status_code, 200, prepared.content)
            armed = final_stage = fired = False
            session.hook = revoke
            with (
                patch.object(tag_http, "render", side_effect=render),
                patch.object(session_middleware, "_check", side_effect=final_check),
            ):
                refused = post(client, "/casework/staff/ai-tags/", {
                    "action": "suggest", "state": hidden(prepared, "state"),
                }, prepared)
            self.assertTrue(fired)
            self.assertEqual(refused.status_code, 404)
            self.assertNotContains(refused, self.catalogue.entries[0].label, status_code=404)
            self.assertEqual(len(self.tag_provider.calls), 1)
            self.tag_authority.denied.clear()
            session.hook = None
            prepared = self.prepare(client, page)
            self.assertEqual(prepared.status_code, 200, prepared.content)
            armed = final_stage = fired = False
            session.hook = revoke
            disable_http = True
            with (
                override_settings(FATWA_AI_TAG_HTTP_ENABLED=True),
                patch.object(tag_http, "render", side_effect=render),
                patch.object(session_middleware, "_check", side_effect=final_check),
            ):
                refused = post(client, "/casework/staff/ai-tags/", {
                    "action": "suggest", "state": hidden(prepared, "state"),
                }, prepared)
            self.assertTrue(fired)
            self.assertEqual(refused.status_code, 404)
            self.assertNotContains(refused, self.catalogue.entries[0].label, status_code=404)

    def test_http_disabled_during_initial_authorization_never_invokes_provider(self):
        client, page = self.login()
        prepared = self.prepare(client, page)
        self.assertEqual(prepared.status_code, 200, prepared.content)

        def disabled(_):
            settings.FATWA_AI_TAG_HTTP_ENABLED = False

        self.tag_authority.hook = disabled
        with override_settings(FATWA_AI_TAG_HTTP_ENABLED=True):
            denied = post(client, "/casework/staff/ai-tags/", {
                "action": "suggest", "state": hidden(prepared, "state"),
            }, prepared)
        self.assertEqual(denied.status_code, 409)
        self.assertFalse(self.tag_provider.calls)

"""Native case/authority boundary for neutral numbered-source fixtures."""
from dataclasses import replace
from unittest.mock import patch

from django.conf import settings
from django.test import TransactionTestCase, override_settings

from apps.casework import services as cases
from apps.casework.models import Case
from apps.research_library.test_support import LibraryFixture

from . import numbered_verse_native as native
from .models import CitationAnchor, CitationReview, CitationSet
from .numbered_verse_registry import AccessContext, EditionRegistry, VerseLocator
from .test_numbered_verse_registry import NOTICE, Authority, edition
from .test_support import FEATURES, FixtureAuthority


@override_settings(**FEATURES)
class NumberedVerseNativeTests(LibraryFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.source = edition("neutral-native", "v1")
        self.authority_verse = Authority()
        self.registry = EditionRegistry((self.source,), authority=self.authority_verse)
        self.citation_authority = FixtureAuthority(self.receipt["public_ref"])
        self.locator = VerseLocator(self.source.binding.edition_ref,
                                   self.source.binding.digest, 1, 1, 2)
        actor = self.directory.identities["editor"]
        self.context = AccessContext(self.directory.provider_id, actor.subject_id,
                                     actor.role, actor.auth_epoch, self.receipt["public_ref"])
        flags = override_settings(
            FATWA_PRECISE_NUMBERED_VERSES_ENABLED=True,
            FATWA_PRECISE_NUMBERED_VERSES_REGISTRY=self.registry,
            FATWA_PRECISE_CITATIONS_AUTHORITY=self.citation_authority,
        )
        flags.enable()
        self.addCleanup(flags.disable)

    def test_exact_case_identity_and_read_no_persistent_changes(self):
        before = Case.objects.get(pk=self.receipt["case_id"]).revision
        self.authority_verse.allow(self.context, "READ", self.locator)
        result = native.read_numbered_verse(**self.common, locator=self.locator)
        self.assertEqual(result.notice, NOTICE)
        self.assertEqual([x.text_bytes for x in result.verses],
                         [b"neutral A  ", "neutral \u0301B".encode()])
        self.assertEqual(result.locator, self.locator)
        self.assertEqual(Case.objects.get(pk=self.receipt["case_id"]).revision, before)
        self.assertFalse(CitationSet.objects.exists())
        self.assertFalse(CitationAnchor.objects.exists())
        self.assertFalse(CitationReview.objects.exists())

    def test_independent_read_and_cite_permissions(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        with self.assertRaises(cases.CaseConflict):
            native.cite_numbered_verse_candidate(**self.common, locator=self.locator)
        self.authority_verse.grants.clear()
        self.authority_verse.allow(self.context, "CITE", self.locator)
        result = native.cite_numbered_verse_candidate(**self.common, locator=self.locator)
        self.assertEqual(result.locator, self.locator)
        self.assertFalse(hasattr(result, "verses"))
        with self.assertRaises(cases.CaseConflict):
            native.read_numbered_verse(**self.common, locator=self.locator)
        self.citation_authority.denied.add("CITE_SOURCE")
        with self.assertRaises(cases.CaseConflict):
            native.cite_numbered_verse_candidate(**self.common, locator=self.locator)

    def test_authorized_numbered_candidate_cannot_cross_canonical_writer_or_sql(self):
        """Synthetic candidate rights do not authorize a new persistent source kind."""
        import uuid
        from dataclasses import asdict

        from django.db import IntegrityError, transaction

        from apps.casework.models import AnswerRevision

        from . import services, sources
        from .boundary import digest, scope, seal

        self.authority_verse.allow(self.context, "READ", self.locator)
        self.authority_verse.allow(self.context, "CITE", self.locator)
        read = native.read_numbered_verse(**self.common, locator=self.locator)
        candidate = native.cite_numbered_verse_candidate(**self.common, locator=self.locator)
        self.assertEqual(read.locator, candidate.locator)
        self.assertEqual(candidate.binding.digest, self.locator.edition_digest)
        before = Case.objects.get(pk=self.receipt["case_id"])
        text = "Fabricated answer phrase"
        descriptor = sources.external("Fabricated reference", "", "", limitation="Metadata only")
        # A typed kind passed in the old container's exact structural shape.
        typed_pin = dict(kind="NUMBERED_VERSE", id="", case_id="", number=1,
                         digest=candidate.binding.digest, part_id="", external={},
                         locator=sources.locator("METADATA", limitation="Not supported"))
        coercion = {**typed_pin, "kind": "EXTERNAL",
                    "locator": asdict(candidate.locator), "external": descriptor}
        disguised = {**typed_pin, "kind": "EXTERNAL", "external": descriptor}
        for pin in (typed_pin, coercion, disguised):
            with self.subTest(kind=pin["kind"], locator=pin["locator"]), self.assertRaises(cases.CaseConflict):
                services.save(
                    **self.common, text=text, expected_revision=before.revision,
                    expected_evidence_version=before.evidence_version, request_key=uuid.uuid4(),
                    confirmed=True, selections=[dict(start=0, end=len(text), phrase=text,
                        source=pin, previous_id="", correction_reason="")],
                )
        with scope(**self.common) as guard, self.assertRaises(cases.CaseConflict):
            sources.select(
                guard, "NUMBERED_VERSE:" + str(uuid.uuid4()),
                owner_case_id=before.pk, location=typed_pin["locator"],
            )
        self.assertFalse(AnswerRevision.objects.filter(case=before).exists())
        self.assertEqual(Case.objects.get(pk=before.pk).revision, before.revision)
        # SQL must reject the unsupported kind even with a correct seal, a
        # current answer, literal phrase, and otherwise valid parent set.
        cases.save_answer(**self.common, text=text, expected_revision=before.revision,
                          expected_evidence_version=before.evidence_version)
        answer = AnswerRevision.objects.get(case=before)
        author = dict(provider_id=answer.provider_id, subject_id=answer.subject_id,
                      auth_epoch=answer.auth_epoch)
        with self.assertRaisesRegex(IntegrityError, "precise source identity invalid"), transaction.atomic():
            record = seal(CitationSet(answer=answer, request_key=uuid.uuid4(),
                                      request_digest=digest(["synthetic rejection"]), count=1, **author))
            seal(CitationAnchor(citation_set=record, ordinal=1, start=0, end=len(text),
                                phrase=text, source=typed_pin, **author))
        self.assertEqual(AnswerRevision.objects.filter(case=before).count(), 1)
        self.assertEqual(Case.objects.get(pk=before.pk).revision, before.revision + 1)
        self.assertFalse(CitationSet.objects.exists())
        self.assertFalse(CitationAnchor.objects.exists())
        self.assertFalse(CitationReview.objects.exists())

    def test_default_off_and_wrong_authorities_fail_closed(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        for flags in (
            {"FATWA_PRECISE_NUMBERED_VERSES_ENABLED": False},
            {"FATWA_PRECISE_NUMBERED_VERSES_ENABLED": 1},
            {"FATWA_PRECISE_NUMBERED_VERSES_REGISTRY": None},
            {"FATWA_PRECISE_CITATIONS_AUTHORITY": None},
        ):
            with self.subTest(flags=flags), override_settings(**flags), self.assertRaises(cases.CaseConflict):
                native.read_numbered_verse(**self.common, locator=self.locator)
        with self.assertRaises(cases.CaseConflict):
            native.read_numbered_verse(**{**self.common, "synthetic_fixtures_only": False}, locator=self.locator)

    def test_case_actor_and_exact_locator_pins_do_not_cross(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        for common, locator in (
            ({**self.common, "subject_id": "other"}, self.locator),
            (self.common, replace(self.locator, edition_digest="0" * 64)),
            (self.common, replace(self.locator, start=2)),
            (self.common, self.locator.__dict__ if hasattr(self.locator, "__dict__") else {"chapter": 1}),
        ):
            with self.subTest(common=common, locator=locator), self.assertRaises(cases.CaseConflict):
                native.read_numbered_verse(**common, locator=locator)

    def test_revocation_by_later_citation_callback_discards_projection(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        count = 0
        def revoke_on_later_callback(values):
            nonlocal count
            if values["kind"] == "NUMBERED_VERSE" and values["action"] == "READ_SOURCE":
                count += 1
                if count >= 2:
                    self.authority_verse.grants.clear()
                    self.authority_verse.epoch += 1
        self.citation_authority.hook = revoke_on_later_callback
        with self.assertRaises(cases.CaseConflict):
            native.read_numbered_verse(**self.common, locator=self.locator)
        self.assertGreaterEqual(count, 2)
        self.assertFalse(CitationSet.objects.exists())

    def test_final_source_epoch_cannot_disable_or_replace_registry(self):
        for action, method, setting, replacement in (
            ("READ", native.read_numbered_verse, native.FLAG, False),
            ("CITE", native.cite_numbered_verse_candidate, native.REGISTRY,
             EditionRegistry((self.source,), authority=self.authority_verse)),
        ):
            self.authority_verse.grants.clear()
            self.authority_verse.allow(self.context, action, self.locator)
            citation_calls, changes = [], []
            self.citation_authority.hook = citation_calls.append
            original = self.authority_verse.projection_epoch

            def mutate_after_return_value_is_captured():
                epoch = original()
                # Only after the registry projection and the later independent
                # citation checks, not during the earlier registry reads.
                if len(citation_calls) >= 2:
                    changes.append(setting)
                    setattr(settings, setting, replacement)
                return epoch

            with self.subTest(action=action), override_settings(
                **{native.FLAG: True, native.REGISTRY: self.registry}
            ), patch.object(
                self.authority_verse, "projection_epoch",
                side_effect=mutate_after_return_value_is_captured,
            ):
                with self.assertRaises(cases.CaseConflict):
                    method(**self.common, locator=self.locator)
            self.assertTrue(changes, "The actual last source epoch callback must execute")
        self.assertFalse(CitationSet.objects.exists())
        self.assertFalse(CitationAnchor.objects.exists())
        self.assertFalse(CitationReview.objects.exists())

    def test_later_citation_epoch_cannot_remove_numbered_registry(self):
        self.authority_verse.allow(self.context, "READ", self.locator)
        citation_calls, source_final, changes = [], [], []
        self.citation_authority.hook = citation_calls.append
        source_epoch = self.authority_verse.projection_epoch
        citation_epoch = self.citation_authority.projection_epoch

        def mark_source_final():
            if len(citation_calls) >= 2:
                source_final.append(True)
            return source_epoch()

        def remove_registry():
            epoch = citation_epoch()
            if source_final:
                changes.append(True)
                setattr(settings, native.REGISTRY, None)
            return epoch

        with override_settings(**{native.REGISTRY: self.registry}), patch.object(
            self.authority_verse, "projection_epoch", side_effect=mark_source_final,
        ), patch.object(self.citation_authority, "projection_epoch", side_effect=remove_registry):
            with self.assertRaises(cases.CaseConflict):
                native.read_numbered_verse(**self.common, locator=self.locator)
        self.assertTrue(changes, "The citation epoch callback after source final pin must execute")
        self.assertFalse(CitationSet.objects.exists())

    def test_one_policy_object_cannot_supply_both_independent_authorities(self):
        class CombinedAuthority(FixtureAuthority, Authority):
            def projection_epoch(self):
                return "combined-policy-v1"

            def permits(self, **kwargs):
                return True

        combined = CombinedAuthority(self.receipt["public_ref"])
        registry = EditionRegistry((self.source,), authority=combined)
        with override_settings(
            FATWA_PRECISE_CITATIONS_AUTHORITY=combined,
            FATWA_PRECISE_NUMBERED_VERSES_REGISTRY=registry,
        ):
            for read in (native.read_numbered_verse, native.cite_numbered_verse_candidate):
                with self.assertRaises(cases.CaseConflict):
                    read(**self.common, locator=self.locator)


    def http_login(self):
        from django.test import Client

        from tests.casework.test_http import post

        client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        login = client.get("/casework/staff/login/")
        response = post(client, "/casework/staff/login/",
                        {"credential": "synthetic-editor-credential-32-characters"}, login)
        self.assertEqual(response.status_code, 303)
        return client, client.get("/casework/staff/")

    def http_post(self, client, page, action, **fields):
        from tests.casework.test_http import post

        return post(client, "/casework/staff/", {
            "case_ref": self.receipt["public_ref"], "action": action, **fields,
        }, page)

    def http_open(self, client, home):
        from tests.casework.test_http import hidden

        editor = self.http_post(client, home, "precise_open")
        self.assertContains(editor, 'value="precise_numbered_open"')
        return self.http_post(client, editor, "precise_numbered_open", state=hidden(editor, "state"))

    def http_preview(self, client, page, operation, **updates):
        from tests.casework.test_http import hidden

        return self.http_post(client, page, "precise_numbered_preview", **{
            "state": hidden(page, "state"), "operation": operation,
            "edition_ref": self.locator.edition_ref, "edition_digest": self.locator.edition_digest,
            "chapter": str(self.locator.chapter), "start": str(self.locator.start),
            "end": str(self.locator.end), **updates,
        })

    @override_settings(FATWA_PRECISE_NUMBERED_VERSES_HTTP_ENABLED=True)
    def test_native_numbered_read_and_cite_never_persist_or_inherit_rights(self):
        client, home = self.http_login()
        before = Case.objects.get(pk=self.receipt["case_id"]).revision
        page = self.http_open(client, home)
        self.assertEqual(page.status_code, 200, page.content)
        self.assertNotContains(page, "neutral A")
        self.assertNotContains(page, self.locator.edition_digest)
        self.authority_verse.allow(self.context, "READ", self.locator)
        read = self.http_preview(client, page, "READ")
        self.assertContains(read, 'id="numbered-read-result"')
        self.assertContains(read, "neutral A  </pre>")
        self.assertContains(read, "neutral ́B</pre>")
        self.assertContains(read, "# fabricated notice")
        self.assertContains(read, self.locator.edition_digest)
        self.citation_authority.denied.add("READ_SOURCE")
        refused = self.http_preview(client, page, "READ")
        self.assertEqual(refused.status_code, 409)
        self.assertNotContains(refused, "neutral A", status_code=409)
        self.citation_authority.denied.clear()
        self.assertEqual(self.http_preview(client, page, "CITE").status_code, 409)
        self.authority_verse.grants.clear()
        self.authority_verse.allow(self.context, "CITE", self.locator)
        cite = self.http_preview(client, page, "CITE")
        self.assertContains(cite, 'id="numbered-candidate-result"')
        self.assertContains(cite, self.locator.edition_digest)
        self.assertNotContains(cite, "neutral A")
        self.assertNotContains(cite, "# fabricated notice")
        self.citation_authority.denied.add("CITE_SOURCE")
        refused = self.http_preview(client, page, "CITE")
        self.assertEqual(refused.status_code, 409)
        self.assertNotContains(refused, self.locator.edition_digest, status_code=409)
        self.citation_authority.denied.clear()
        self.assertEqual(self.http_preview(client, page, "READ").status_code, 409)
        self.assertIn("no-store", cite["Cache-Control"])
        self.assertEqual(Case.objects.get(pk=self.receipt["case_id"]).revision, before)
        self.assertFalse(CitationSet.objects.exists())
        self.assertFalse(CitationAnchor.objects.exists())
        self.assertFalse(CitationReview.objects.exists())

    @override_settings(FATWA_PRECISE_NUMBERED_VERSES_HTTP_ENABLED=True)
    def test_native_numbered_form_exact_pins_csrf_and_late_revocation(self):
        from tests.casework.test_http import hidden

        from . import numbered_verse_http

        client, home = self.http_login()
        page = self.http_open(client, home)
        self.authority_verse.allow(self.context, "READ", self.locator)
        self.assertContains(self.http_preview(client, page, "READ"), "neutral A")
        for updates in ({"edition_digest": "1" * 64}, {"chapter": "2"},
                        {"start": "0"}, {"end": "3"}, {"end": "2e0"},
                        {"state": hidden(page, "state") + "x"},
                        {"case_ref": "forged"}):
            with self.subTest(updates=updates):
                response = self.http_preview(client, page, "READ", **updates)
                self.assertIn(response.status_code, (400, 403, 404, 409))
                self.assertNotIn(b"neutral A", response.content)
        other, other_home = self.http_login()
        response = self.http_preview(other, other_home, "READ", state=hidden(page, "state"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(client.post("/casework/staff/", {"action": "precise_numbered_preview"}).status_code, 403)
        original = numbered_verse_http.render

        def revoke(*args, **kwargs):
            response = original(*args, **kwargs)
            self.authority_verse.grants.clear()
            return response

        with patch.object(numbered_verse_http, "render", side_effect=revoke):
            response = self.http_preview(client, page, "READ")
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(b"neutral A", response.content)
        self.assertFalse(CitationAnchor.objects.exists())
        self.authority_verse.allow(self.context, "READ", self.locator)
        def disable_http(*args, **kwargs):
            response = original(*args, **kwargs)
            settings.FATWA_PRECISE_NUMBERED_VERSES_HTTP_ENABLED = False
            return response
        try:
            with patch.object(numbered_verse_http, "render", side_effect=disable_http):
                response = self.http_preview(client, page, "READ")
            self.assertEqual(response.status_code, 409)
            self.assertNotContains(response, "neutral A", status_code=409)
        finally:
            settings.FATWA_PRECISE_NUMBERED_VERSES_HTTP_ENABLED = True
        self.assertContains(self.http_preview(client, page, "READ"), "neutral A")
        with override_settings(FATWA_PRECISE_NUMBERED_VERSES_HTTP_ENABLED=False):
            editor = self.http_post(client, home, "precise_open")
            self.assertNotContains(editor, "precise_numbered_open")
            self.assertEqual(self.http_preview(client, page, "READ").status_code, 409)

        case = Case.objects.get(pk=self.receipt["case_id"])
        cases.save_answer(**self.common, text="New synthetic draft", expected_revision=case.revision,
                          expected_evidence_version=case.evidence_version)
        refused = self.http_preview(client, page, "READ")
        self.assertEqual(refused.status_code, 409)
        self.assertNotContains(refused, "neutral A", status_code=409)

    @override_settings(FATWA_PRECISE_NUMBERED_VERSES_HTTP_ENABLED=True)
    def test_native_numbered_outer_session_callback_revokes_source_projection(self):
        from apps.staff_sessions import middleware as session_middleware
        from apps.staff_sessions.authority import ReauthenticationRule, SessionAuthority

        from . import numbered_verse_http

        class CurrentSession(SessionAuthority):
            hook = None

            def projection_epoch(self):
                return "synthetic-numbered-candidate-session-v1"

            def permits(self, **values):
                if self.hook:
                    self.hook(values)
                return (
                    values["subject_id"] == "editor" and values["action"] in {"ISSUE", "USE"}
                    and values["resource"]["subject_id"] == "editor"
                    and values["resource"]["surface"] == "CASEWORK"
                )

            def reauthentication(self, **values):
                return ReauthenticationRule(True, 90)

        session = CurrentSession()
        middleware = [
            "apps.staff_sessions.middleware.SessionContext",
            "apps.data_privacy.integration.PrivacyResponses",
            *FEATURES["MIDDLEWARE"],
        ]
        self.authority_verse.allow(self.context, "READ", self.locator)
        with override_settings(
            FATWA_STAFF_SESSIONS_ENABLED=True,
            FATWA_STAFF_SESSION_RUNTIME_EPOCH="synthetic-numbered-candidate-session-v1",
            FATWA_STAFF_SESSION_AUTHORITY=session,
            MIDDLEWARE=middleware,
        ):
            client, home = self.http_login()
            page = self.http_open(client, home)
            self.assertContains(self.http_preview(client, page, "READ"), "neutral A")
            original_render = numbered_verse_http.render
            original_check = session_middleware._check
            armed = final_stage = fired = False

            def compose(*args, **kwargs):
                nonlocal armed
                response = original_render(*args, **kwargs)
                armed = True
                return response

            def final_check(*args, **kwargs):
                nonlocal final_stage
                final_stage = True
                return original_check(*args, **kwargs)

            def revoke(values):
                nonlocal fired
                if armed and final_stage and not fired and values["action"] == "USE":
                    fired = True
                    self.authority_verse.grants.clear()

            session.hook = revoke
            with (patch.object(numbered_verse_http, "render", side_effect=compose),
                  patch.object(session_middleware, "_check", side_effect=final_check)):
                refused = self.http_preview(client, page, "READ")
            self.assertTrue(fired)
            self.assertEqual(refused.status_code, 404)
            self.assertNotContains(refused, "neutral A", status_code=404)
            self.assertNotContains(refused, "# fabricated notice", status_code=404)
            self.assertFalse(CitationAnchor.objects.exists())
            session.hook = None
            self.authority_verse.allow(self.context, "READ", self.locator)
            self.assertContains(self.http_preview(client, page, "READ"), "neutral A")

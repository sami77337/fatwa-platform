"""Native source selection, literal observations and immutable origin ranges."""

from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from apps.casework import services as cases
from apps.casework.models import AnswerRevision, Case, CaseEvent, CaseSource
from apps.data_privacy.test_material_hooks import ExactGrants
from apps.source_rights import services as rights
from apps.source_rights.tests import Authority as RightsAuthority

from . import research_selection as selection
from . import services
from .test_support import FEATURES, SearchFixture
from .text import digest

CONFIG = {**FEATURES, "FATWA_RESEARCH_SELECTION_ENABLED": True}


def passage(result, original, *, start=0, end=None):
    return {
        "case_id": result["case_id"],
        "generation_id": result["generation_id"],
        "document_id": result["document_id"],
        "pin_digest": digest(result["pin"]),
        "start": start,
        "end": len(original) if end is None else end,
    }




class ResearchSelectionContractTests(SimpleTestCase):
    def setUp(self):
        self.selections = [
            dict(case_id=str(uuid4()), generation_id=str(uuid4()),
                 document_id=str(uuid4()), pin_digest="1" * 64, start=0, end=10)
            for _ in range(2)
        ]

    def test_input_bounds_duplicate_phrases_and_ranges(self):
        invalid = [
            ([], ["زكاة"], "CASE"),
            (self.selections * 5, ["زكاة"], "CASE"),
            (self.selections, [], "CASE"),
            (self.selections, ["زكاة"] * 7, "CASE"),
            (self.selections, ["زكاة", "زكاة"], "CASE"),
            (self.selections, [None], "CASE"),
            (self.selections, ["."], "CASE"),
            (self.selections, ["a" * 121], "CASE"),
            (self.selections, ["زكاة"], "PUBLIC"),
        ]
        for field, value in (
            ("start", True), ("start", -1), ("end", 0), ("end", 2001),
            ("end", "10"), ("pin_digest", "ABC"), ("document_id", "x" * 36),
        ):
            malformed = deepcopy(self.selections)
            malformed[0][field] = value
            invalid.append((malformed, ["زكاة"], "CASE"))
        for args in invalid:
            with self.subTest(args=args), self.assertRaises(cases.CaseConflict):
                selection._request(*args)

    def test_literal_repetition_is_bounded_and_offsets_are_exact(self):
        text = "  زَكاةٌ " + "زكاة " * 20
        observations = selection._observations(text, ("زكاة",), start=13)
        self.assertEqual(len(observations[0]["occurrences"]), selection.MAX_OCCURRENCES)
        self.assertIs(observations[0]["limited"], True)
        for occurrence in observations[0]["occurrences"]:
            self.assertEqual(
                text[occurrence["start"] - 13:occurrence["end"] - 13],
                occurrence["text"],
            )

@override_settings(**CONFIG)
class ResearchSelectionTests(SearchFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.other_text = "اصطناعي لا زكاة لعدم الشرط؛ لا يفيد هذا الاختبار حكمًا"
        self.other = self.new_case(self.other_text)
        self.grant(self.other["public_ref"])
        self.build()
        self.build(case_id=self.other["case_id"])
        selected = self.search("اصطناعي", scope="SCOPED", kind="QUESTION")["results"]
        self.assertEqual(len(selected), 2)
        rows = {row["case_id"]: row for row in selected}
        self.first = rows[self.receipt["case_id"]]
        self.second = rows[self.other["case_id"]]
        self.materials = [
            passage(self.first, self.question),
            passage(self.second, self.other_text),
        ]

    def group(self, **updates):
        return selection.group(
            **{
                **self.common,
                "scope": "SCOPED",
                "selections": self.materials,
                "phrases": ["المُعاملاتِ المالية", "زكاة"],
                **updates,
            }
        )

    def test_actual_cross_case_grouping_exact_spans_and_no_combined_ruling(self):
        before = CaseEvent.objects.count()
        start = self.question.index("المُعاملاتِ")
        self.materials[0]["start"] = start
        result = self.group()
        self.assertEqual(result, self.group())
        self.assertEqual(result["status"], "LITERAL_SELECTION_ONLY")
        self.assertFalse(result["generated_answer"])
        self.assertFalse(result["factual_comparison"])
        self.assertEqual(len(result["materials"]), 2)
        originals = [self.question, self.other_text]
        for item, original, requested in zip(
            result["materials"], originals, self.materials, strict=True
        ):
            self.assertEqual(item["locator"], requested)
            self.assertEqual(digest(item["pin"]), requested["pin_digest"])
            self.assertEqual(
                item["text"], original[requested["start"]:requested["end"]]
            )
            for observation in item["observations"]:
                for occurrence in observation["occurrences"]:
                    self.assertEqual(
                        original[occurrence["start"]:occurrence["end"]],
                        occurrence["text"],
                    )
        one, two = result["materials"]
        self.assertEqual(one["observations"][0]["state"], "LITERAL_MATCH")
        self.assertEqual(one["observations"][0]["occurrences"][0]["start"], start)
        self.assertEqual(one["observations"][1]["state"], "NO_LITERAL_MATCH_IN_RANGE")
        self.assertEqual(two["observations"][1]["state"], "LITERAL_MATCH")
        self.assertEqual(two["observations"][0]["state"], "NO_LITERAL_MATCH_IN_RANGE")
        self.assertEqual(
            result["clusters"], [
                {"phrase_indices": [0], "material_indices": [0]},
                {"phrase_indices": [1], "material_indices": [1]},
            ]
        )
        self.assertEqual(CaseEvent.objects.count(), before)
        self.assertEqual(
            CaseSource.objects.get(case_id=self.receipt["case_id"]).original_question,
            self.question,
        )

    def test_same_literal_pattern_groups_materials_even_if_one_negates_phrase(self):
        # Exact substring evidence is not factual agreement. The source text
        # is preserved even where semantically meaningful negation is present.
        result = self.group(phrases=["اصطناعي"])
        self.assertEqual(
            result["clusters"],
            [{"phrase_indices": [0], "material_indices": [0, 1]}],
        )
        self.assertIn("لا زكاة", result["materials"][1]["text"])
        self.assertFalse(result["factual_comparison"])

    def test_no_match_is_only_in_exact_range_not_global_absence_or_negation(self):
        self.materials[1]["end"] = len("اصطناعي لا")
        result = self.group(phrases=["زكاة"])
        self.assertEqual(result["clusters"], [
            {"phrase_indices": [], "material_indices": [0, 1]}
        ])
        for item in result["materials"]:
            self.assertEqual(item["observations"][0], {
                "phrase_index": 0,
                "state": "NO_LITERAL_MATCH_IN_RANGE",
                "occurrences": [],
                "limited": False,
            })

    def test_forged_pin_duplicate_range_stale_generation_or_wrong_case_never_group(self):
        for field, value in (
            ("pin_digest", "1" * 64),
            ("start", True),
            ("end", len(self.question) + 1),
            ("case_id", self.other["case_id"]),
        ):
            invalid = deepcopy(self.materials)
            invalid[0][field] = value
            with self.subTest(field=field), self.assertRaises(cases.CaseConflict):
                self.group(selections=invalid)
        with self.assertRaises(cases.CaseConflict):
            self.group(selections=[self.materials[0], self.materials[0]])
        with self.assertRaises(cases.CaseConflict):
            self.group(scope="CASE")
        self.answer("تغيرت وقائع الفهرس")
        with self.assertRaises(cases.CaseConflict):
            self.group()

    def test_disabled_malformed_flag_and_late_disable_are_fail_closed(self):
        for gate in (False, 1, "true"):
            with (
                override_settings(FATWA_RESEARCH_SELECTION_ENABLED=gate),
                patch.object(selection.policy, "boundary", side_effect=AssertionError("disabled query")),
                self.assertRaises(cases.CaseConflict),
            ):
                self.group()
        original = selection._group

        def disable(*args, **kwargs):
            result = original(*args, **kwargs)
            settings.FATWA_RESEARCH_SELECTION_ENABLED = False
            return result

        with patch.object(selection, "_group", side_effect=disable):
            with self.assertRaises(cases.CaseConflict):
                self.group()

    def test_post_match_rights_change_discards_whole_batch(self):
        for action in ("OPEN", "SEARCH"):
            original = selection._group

            def revoke(*args, **kwargs):
                result = original(*args, **kwargs)
                self.authority.denied.add(action)
                return result

            with patch.object(selection, "_group", side_effect=revoke):
                with self.assertRaises(cases.CaseConflict):
                    self.group()
            self.authority.denied.clear()

    def test_draft_answer_never_used_as_prior_material(self):
        draft = "اصطناعي مسودة غير معتمدة"
        self.answer(draft)
        self.build()
        answer = self.search("اصطناعي", kind="ANSWER")["results"][0]
        selected = [passage(answer, draft), self.materials[1]]
        with patch.object(selection, "_group", side_effect=AssertionError("draft grouped")):
            with self.assertRaises(cases.CaseConflict):
                self.group(selections=selected)


@override_settings(**CONFIG)
class ResearchSelectionPrivacyTests(ExactGrants, SearchFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.saved = "اصطناعي جواب معتمد الزكاة"
        self.answer(self.saved)
        answer = AnswerRevision.objects.get(case_id=self.receipt["case_id"])
        case = Case.objects.get(pk=self.receipt["case_id"])
        cases.record_decision(
            **self.common,
            answer_id=answer.pk,
            expected_revision=case.revision,
            expected_evidence_version=case.evidence_version,
            action="APPROVE",
            note="Explicit synthetic human approval",
        )
        self.build()
        self.privacy_on()
        self.admit("CASE", self.receipt["case_id"], "READ", "SEARCH")
        self.read_key, self.search_key = self.admit("ANSWER", answer.pk, "READ", "SEARCH")
        rows = {row["kind"]: row for row in self.search("اصطناعي")["results"]}
        self.materials = [
            passage(rows["QUESTION"], self.question),
            passage(rows["ANSWER"], self.saved),
        ]

    def group(self):
        return selection.group(
            **self.common,
            selections=self.materials,
            phrases=["الزكاة"],
        )

    def test_exact_approved_answer_read_and_search_remain_independent(self):
        self.assertIn(self.saved, self.group()["materials"][1]["text"])
        self.assertIs(self.group()["materials"][1]["pin"]["approved"], True)
        for key in (self.read_key, self.search_key):
            original = self.privacy.grants.pop(key)
            with patch.object(selection, "_group", side_effect=AssertionError("denied text grouped")):
                with self.assertRaises(cases.CaseConflict):
                    self.group()
            self.privacy.grants[key] = original
        self.assertIn(self.saved, self.group()["materials"][1]["text"])

    def test_late_exact_source_rights_change_rejects_already_built_projection(self):
        original = selection._group

        def revoke(*args, **kwargs):
            result = original(*args, **kwargs)
            del self.privacy.grants[self.search_key]
            return result

        with patch.object(selection, "_group", side_effect=revoke):
            with self.assertRaises(cases.CaseConflict):
                self.group()


@override_settings(**{
    **CONFIG,
    "FATWA_SOURCE_RIGHTS_ENABLED": True,
    "FATWA_SOURCE_RIGHTS_ENFORCED": True,
})
class ResearchSelectionSourceRightsTests(SearchFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(
            FATWA_SOURCE_RIGHTS_AUTHORITY=RightsAuthority(self.receipt["public_ref"])
        ))
        link, _ = self.transcript()
        source = rights.register(
            **self.common, kind="PRIVATE_TRANSCRIPT", target_id=link["link_id"]
        )
        self.proposal = rights.propose(
            **self.common,
            source_id=source["id"],
            expected_number=0,
            uses=["READ"],
            basis="Independently reviewed synthetic source",
            note="No publication or other usage",
            ttl_minutes=10,
        )
        rights.review(
            **{**self.common, "subject_id": "publisher"},
            revision_id=self.proposal["id"],
            action="APPROVE",
            confirmed=True,
            note="Explicit synthetic source review",
        )
        self.build()
        original = self.search("اصطناعي", kind="QUESTION")["results"][0]
        transcript = self.search("لاختبار حفظ النص", kind="TRANSCRIPT")["results"][0]
        self.original = services.open_source(
            **self.common,
            generation_id=transcript["generation_id"],
            document_id=transcript["document_id"],
        )["text"]
        self.materials = [
            passage(original, self.question),
            passage(transcript, self.original),
        ]

    def group(self):
        return selection.group(
            **self.common,
            selections=self.materials,
            phrases=["لاختبار حفظ النص"],
        )

    def test_revoked_source_right_denies_whole_selection_and_derived_counts(self):
        result = self.group()
        self.assertEqual(result["materials"][1]["text"], self.original)
        self.assertEqual(result["materials"][1]["observations"][0]["state"], "LITERAL_MATCH")
        self.assertEqual(result["materials"][1]["pin"]["kind"], "TRANSCRIPT")
        rights.review(
            **{**self.common, "subject_id": "publisher"},
            revision_id=self.proposal["id"],
            action="REVOKE",
            confirmed=True,
            note="Explicit synthetic source rights withdrawn",
        )
        with patch.object(selection, "_group", side_effect=AssertionError("revoked source grouped")):
            with self.assertRaises(cases.CaseConflict):
                self.group()


@override_settings(**CONFIG)
class ResearchSelectionHTTPTests(SearchFixture, TransactionTestCase):
    """Real protected POST, source-open tickets and final-render authority."""

    def setUp(self):
        super().setUp()
        self.other_text = self.question + " other permitted synthetic source 😀زَكاة"
        self.other = self.new_case(self.other_text)
        self.grant(self.other["public_ref"])
        self.build()
        self.build(case_id=self.other["case_id"])
        self.client, self.staff_page = self.login()

    def login(self):
        from django.test import Client

        from tests.casework.test_http import post

        client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        page = client.get("/casework/staff/login/")
        response = post(client, "/casework/staff/login/",
                        {"credential": "synthetic-editor-credential-32-characters"}, page)
        self.assertEqual(response.status_code, 303)
        return client, client.get("/casework/staff/")

    def submit(self, action, response, *, case_ref=None, client=None, **fields):
        from tests.casework.test_http import post

        return post(client or self.client, "/casework/staff/", {
            "action": action, "case_ref": case_ref or self.receipt["public_ref"], **fields,
        }, response)

    def raw_ticket(self, receipt):
        import re
        from html import unescape

        page = self.submit("cs_open", self.staff_page, case_ref=receipt["public_ref"])
        self.assertEqual(page.status_code, 200)
        page = self.submit("cs_search", page, case_ref=receipt["public_ref"],
                           query=self.question.split()[1], mode="LITERAL", kind="QUESTION",
                           scope="CASE", page="1")
        self.assertEqual(page.status_code, 200)
        match = re.search(r'value="cs_source".*?name="state" value="([^"]+)"',
                          page.content.decode(), re.S)
        self.assertIsNotNone(match)
        page = self.submit("cs_source", page, case_ref=receipt["public_ref"],
                           state=unescape(match.group(1)))
        self.assertEqual(page.status_code, 200)
        match = re.search(r'<textarea[^>]*id="research-source-locator"[^>]*>(.*?)</textarea>',
                          page.content.decode(), re.S)
        self.assertIsNotNone(match, "protected source locator missing")
        return unescape(match.group(1))

    def ticket(self, receipt, original, *, start=0, end=None):
        import json

        item = json.loads(self.raw_ticket(receipt))
        self.assertIsNone(item["start"])
        self.assertIsNone(item["end"])
        return {**item, "start": start, "end": len(original) if end is None else end}

    def tickets(self):
        return [self.ticket(self.receipt, self.question, start=2),
                self.ticket(self.other, self.other_text, start=2)]

    def report(self, selected=None, *, client=None, page=None, **fields):
        import json

        return self.submit("cs_research_group", page or self.staff_page, client=client, **{
            "scope": "SCOPED", "selections": json.dumps(
                selected if selected is not None else self.tickets()),
            "phrases": json.dumps([self.question.split()[1], "other"]), **fields,
        })

    def native_fields(self):
        fields = {f"{key}_{i}": "" for i in range(1, 9) for key in ("locator", "start", "end")}
        point = self.other_text.index("😀") + 1
        fields.update({
            "locator_1": self.raw_ticket(self.receipt),
            "start_1": "2", "end_1": str(len(self.question)),
            "locator_2": self.raw_ticket(self.other),
            "start_2": str(point), "end_2": str(point + len("زَكاة")),
            "phrase_lines": "زَكاة\r\n" + self.question.split()[1] + "\r\n",
            "scope": "SCOPED",
        })
        return fields

    def native_report(self, fields, *, client=None, page=None):
        return self.submit("cs_research_group_form", page or self.staff_page, client=client, **fields)

    def test_native_form_uses_unchanged_locators_and_explicit_unicode_offsets(self):
        page = self.submit("cs_open", self.staff_page)
        self.assertContains(page, 'value="cs_research_group_form"')
        self.assertContains(page, 'name="locator_8"')
        self.assertContains(page, 'name="start_1"')
        self.assertContains(page, 'name="end_1"')
        self.assertContains(page, 'name="phrase_lines"')
        fields = self.native_fields()
        before = CaseEvent.objects.count()
        response = self.native_report(fields)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertContains(response, "LITERAL_SELECTION_ONLY")
        self.assertContains(response, '<pre class="original">زَكاة</pre>', html=True)
        self.assertContains(response, f'data-selection-start="{fields["start_2"]}"')
        self.assertContains(response, f'data-selection-end="{fields["end_2"]}"')
        self.assertContains(response, 'value="cs_source"', count=2)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(CaseEvent.objects.count(), before)

    def test_native_form_invalid_partial_forged_stale_and_cross_browser(self):
        import json

        fields = self.native_fields()
        for update in (
            {"start_2": "1e0"}, {"start_2": "١"}, {"start_2": "-1"},
            {"start_2": "000000"}, {"end_2": ""},
            {"start_8": "0"}, {"locator_8": " "},
            {"locator_1": "[" * 1000},
            {"locator_1": json.dumps({"state": "x", "state2": "y"})},
            {"locator_1": fields["locator_1"].replace('"start":null', '"start":0')},
            {"phrase_lines": "زَكاة\n\nother"},
            {"phrase_lines": "زَكاة\rother"},
            {"phrase_lines": "\n".join(str(i) for i in range(7))},
        ):
            with self.subTest(update=update):
                self.assertEqual(self.native_report({**fields, **update}).status_code, 400)
        token = json.loads(fields["locator_1"])
        token["state"] += "x"
        self.assertEqual(self.native_report({**fields, "locator_1": json.dumps(token)}).status_code, 400)
        other_client, other_page = self.login()
        self.assertEqual(self.native_report(fields, client=other_client, page=other_page).status_code, 400)
        self.assertEqual(self.native_report({**fields, "scope": "CASE"}).status_code, 409)
        self.authority.denied.add("SEARCH")
        response = self.native_report(fields)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("زَكاة".encode(), response.content)
        self.assertNotIn(b"LITERAL_SELECTION_ONLY", response.content)
        self.authority.denied.clear()
        self.answer()
        self.build()
        self.assertEqual(self.native_report(fields).status_code, 409)

    def test_native_exact_ranges_original_navigation_no_new_acceptance(self):
        tickets = self.tickets()
        before = CaseEvent.objects.count()
        response = self.report(tickets)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertContains(response, 'id="research-selection-result"')
        self.assertContains(response, "LITERAL_SELECTION_ONLY")
        self.assertContains(response, "NO_LITERAL_MATCH_IN_RANGE")
        self.assertContains(response, "other permitted synthetic source")
        self.assertContains(response, 'data-selection-start="2"', count=2)
        self.assertContains(response, 'value="cs_source"', count=2)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(CaseEvent.objects.count(), before)

    def test_native_malformed_forged_cross_browser_and_scope_denied(self):
        tickets = self.tickets()
        for value in ('[{"state":"x","state":"y"}]', '[' * 1000,
                      '0', '["x"]', ' ' * 40001):
            with self.subTest(value=value[:50]):
                response = self.report(tickets, selections=value)
                self.assertEqual(response.status_code, 400)
        forged = deepcopy(tickets)
        forged[0]["state"] += "x"
        self.assertEqual(self.report(forged).status_code, 400)
        other_client, other_page = self.login()
        self.assertEqual(self.report(tickets, client=other_client, page=other_page).status_code, 400)
        self.assertEqual(self.report(tickets, scope="CASE").status_code, 409)
        self.assertEqual(self.report(tickets, phrases='["x","x"]').status_code, 409)

    def test_native_csrf_disabled_and_stale_or_revoked_deny_whole_response(self):
        from django.test import Client

        tickets = self.tickets()
        anonymous = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        self.assertEqual(anonymous.post("/casework/staff/", {
            "action": "cs_research_group",
        }).status_code, 403)
        with override_settings(FATWA_RESEARCH_SELECTION_ENABLED=False):
            self.assertEqual(self.report(tickets).status_code, 409)
            page = self.submit("cs_open", self.staff_page)
            self.assertNotContains(page, "cs_research_group")
        self.authority.denied.add("SEARCH")
        response = self.report(tickets)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(b"other permitted synthetic source", response.content)
        self.authority.denied.clear()
        self.answer()
        self.build()
        response = self.report(tickets)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(b"other permitted synthetic source", response.content)

    def test_outer_staff_session_callback_cannot_return_revoked_research_projection(self):
        from apps.staff_sessions import middleware as session_middleware
        from apps.staff_sessions.authority import ReauthenticationRule, SessionAuthority

        from . import research_selection_views

        class CurrentAuthority(SessionAuthority):
            hook = None

            def projection_epoch(self):
                return "synthetic-research-selection-session-v1"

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
        original_render = research_selection_views.render
        original_final = session_middleware._check
        middleware = [
            "apps.staff_sessions.middleware.SessionContext",
            "apps.data_privacy.integration.PrivacyResponses",
            *CONFIG["MIDDLEWARE"],
        ]
        with override_settings(
            FATWA_STAFF_SESSIONS_ENABLED=True,
            FATWA_STAFF_SESSION_RUNTIME_EPOCH="synthetic-research-selection-session-v1",
            FATWA_STAFF_SESSION_AUTHORITY=session,
            MIDDLEWARE=middleware,
        ):
            self.client, self.staff_page = self.login()
            tickets = self.tickets()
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
                            settings.FATWA_RESEARCH_SELECTION_ENABLED = False
                        elif operation == "AUTHORITY":
                            replacement = deepcopy(self.authority)
                            self.assertEqual(
                                replacement.projection_epoch(), self.authority.projection_epoch()
                            )
                            settings.FATWA_CANONICAL_SEARCH_AUTHORITY = replacement
                        elif operation == "IDENTITY":
                            settings.FATWA_CASEWORK_IDENTITY_PROVIDER = deepcopy(self.directory)
                        else:
                            self.authority.denied.add(operation)

                with self.subTest(operation=operation):
                    session.hook = revoke
                    try:
                        with (
                            patch.object(research_selection_views, "render", side_effect=compose),
                            patch.object(session_middleware, "_check", side_effect=final_check),
                        ):
                            response = self.report(tickets)
                        self.assertTrue(fired)
                        if operation == "IDENTITY":
                            self.assertIn(response.status_code, (403, 404))
                        else:
                            self.assertEqual(response.status_code, 404)
                        self.assertNotContains(
                            response, "other permitted synthetic source", status_code=response.status_code
                        )
                        self.assertNotContains(
                            response, "LITERAL_SELECTION_ONLY", status_code=response.status_code
                        )
                    finally:
                        session.hook = None
                        self.authority.denied.clear()
                        settings.FATWA_RESEARCH_SELECTION_ENABLED = True
                        settings.FATWA_CANONICAL_SEARCH_AUTHORITY = self.authority
                        settings.FATWA_CASEWORK_IDENTITY_PROVIDER = self.directory
            self.assertContains(self.report(tickets), "LITERAL_SELECTION_ONLY")

    def test_native_late_render_revocation_discards_entire_response(self):
        from django.shortcuts import render

        from . import research_selection_views

        tickets = self.tickets()

        def revoke(*args, **kwargs):
            result = render(*args, **kwargs)
            self.authority.denied.add("SEARCH")
            return result

        with patch.object(research_selection_views, "render", side_effect=revoke):
            response = self.report(tickets)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn(b"other permitted synthetic source", response.content)

"""Real campaign login/CSRF/forms and transactional final rendering, not API wrappers."""

import re
from html import unescape
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings

from apps.casework.models import AnswerRevision, CaseEvent
from apps.data_privacy.test_material_hooks import ExactGrants
from tests.casework.test_http import hidden, post

from . import views
from .models import SearchDocument, SearchGeneration
from .test_support import FEATURES, SearchFixture


@override_settings(**FEATURES)
class CanonicalSearchHTTPTests(SearchFixture, TransactionTestCase):
    def login(self):
        client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        page = client.get("/casework/staff/login/")
        response = post(
            client,
            "/casework/staff/login/",
            {"credential": "synthetic-editor-credential-32-characters"},
            page,
        )
        self.assertEqual(response.status_code, 303, response.content)
        return client, client.get("/casework/staff/")

    def submit(self, action, response, *, client=None, case_ref=None, **fields):
        return post(
            client or self.client,
            "/casework/staff/",
            {"action": action, "case_ref": case_ref or self.receipt["public_ref"], **fields},
            response,
        )

    def open(self):
        self.client, page = self.login()
        page = self.submit("cs_open", page)
        self.assertEqual(page.status_code, 200, page.content)
        return page

    def indexed(self):
        page = self.open()
        page = self.submit("cs_rebuild", page, state=hidden(page, "state"))
        self.assertEqual(page.status_code, 200, page.content)
        return page

    def query(self, page, value="المعاملات", mode="FTS"):
        return self.submit(
            "cs_search", page, query=value, mode=mode, kind="ALL", page="1", scope="CASE"
        )

    def result_state(self, page):
        match = re.search(
            r'value="cs_source".*?name="state" value="([^"]+)"', page.content.decode(), re.S
        )
        self.assertIsNotNone(match)
        return unescape(match.group(1))

    def organize(self, *, version=0, tags=None, note=""):
        import uuid

        from apps.case_organization import services as organization

        return organization.save(
            **self.common,
            tags=["وسم اصطناعي"] if tags is None else tags,
            question_types=["MAKEUP"], note=note, command_id=uuid.uuid4(),
            expected_metadata_version=version, expected_revision=1, expected_evidence_version=1,
        )

    def organization_query(self, response, **changes):
        return self.submit("cs_organization_search", response, **{
            "query": "المعاملات", "mode": "FTS", "kind": "ALL", "page": "1",
            "scope": "CASE", "organization_tag": "وسم اصطناعي",
            "organization_question_type": "MAKEUP", **changes,
        })

    @override_settings(FATWA_CASE_ORGANIZATION_ENABLED=True)
    def test_native_organization_filter_signed_open_and_changed_metadata_deny(self):
        self.organize()
        page = self.indexed()
        self.assertContains(page, 'id="canonical-organization-search-form"')
        found = self.organization_query(page, query="المعاملات المالية")
        self.assertEqual(found.status_code, 200, found.content)
        self.assertEqual(found.context["result"]["total"], 1)
        self.assertContains(found, 'id="canonical-organization-scope"')
        state = self.result_state(found)
        opened = self.submit("cs_source", found, state=state)
        self.assertEqual(opened.status_code, 200, opened.content)
        self.assertEqual(opened.context["opened"]["text"], self.question)
        self.assertTrue(opened.context["opened"]["navigation"]["has_next"])
        next_state = opened.context["opened"]["navigation"]["next_state"]
        next_match = self.submit("cs_source", opened, state=next_state)
        self.assertEqual(next_match.status_code, 200, next_match.content)
        self.assertEqual(next_match.context["opened"]["navigation"]["index"], 1)
        from apps.case_organization import services as organization
        with patch.object(organization, "_rows", side_effect=AssertionError("denied metadata read")):
            self.authority.denied.add("SEARCH")
            denied = self.submit("cs_source", next_match, state=next_state)
            self.assertEqual(denied.status_code, 409)
            self.assertNotContains(denied, "المُعاملاتِ", status_code=409)
            self.authority.denied.remove("SEARCH")
        # Page recovery keeps the exact explicit selection even when results
        # move below the requested page.
        stale_page = self.organization_query(opened, page="2")
        self.assertEqual(stale_page.status_code, 200, stale_page.content)
        form = re.search(
            r'<form\b[^>]*\bid="canonical-first-page"[^>]*>(.*?)</form>',
            stale_page.content.decode(), re.S,
        )
        self.assertIsNotNone(form)
        self.assertIn('name="action" value="cs_organization_search"', form.group(1))
        self.assertIn('name="organization_tag" value="وسم اصطناعي"', form.group(1))
        self.assertIn('name="organization_question_type" value="MAKEUP"', form.group(1))
        self.organize(version=1, note="تحديث ملاحظة اصطناعية")
        denied = self.submit("cs_source", opened, state=next_state)
        self.assertEqual(denied.status_code, 409)
        self.organize(version=2, tags=["وسم جديد"])
        denied = self.submit("cs_source", opened, state=state)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, "المُعاملاتِ", status_code=409)
        self.assertEqual(self.organization_query(opened).context["result"]["total"], 0)

    @override_settings(FATWA_CASE_ORGANIZATION_ENABLED=True)
    def test_organization_metadata_change_during_render_is_rejected_and_rolled_back(self):
        from apps.case_organization.models import OrganizationRevision

        self.organize()
        page = self.indexed()
        original = views.render

        def render_then_edit(*args, **kwargs):
            response = original(*args, **kwargs)
            self.organize(version=1, tags=["محاولة متأخرة"])
            return response

        with patch.object(views, "render", side_effect=render_then_edit):
            denied = self.organization_query(page)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, "المُعاملاتِ", status_code=409)
        self.assertEqual(OrganizationRevision.objects.count(), 1)
        self.assertEqual(OrganizationRevision.objects.get().tags, ["وسم اصطناعي"])

    def test_native_index_search_literal_fuzzy_and_exact_original_open(self):
        before = CaseEvent.objects.count()
        page = self.indexed()
        found = self.query(page)
        self.assertEqual(found.status_code, 200, found.content)
        self.assertContains(found, "1 نتيجة متاحة")
        self.assertContains(
            found, 'class="canonical-hit-reason">سبب ظهور النتيجة: مطابقة عبر الفهرس النصي.'
        )
        self.assertNotContains(found, "canonical-hit-classification")
        self.assertIn("no-store", found["Cache-Control"])
        opened = self.submit("cs_source", found, state=self.result_state(found))
        self.assertEqual(opened.status_code, 200, opened.content)
        self.assertEqual(opened.context["opened"]["text"], self.question)
        self.assertEqual(
            "".join(part["text"] for part in opened.context["opened"]["navigation"]["parts"]),
            self.question,
        )
        literal = self.query(opened, "المعاملات", "LITERAL")
        self.assertContains(literal, "0 نتيجة متاحة")
        fuzzy = self.query(literal, "المعاملاتت", "FUZZY")
        self.assertContains(fuzzy, "1 نتيجة متاحة")
        self.assertContains(fuzzy, "تقريب كتابي اختير صراحة")
        self.assertContains(
            fuzzy,
            'class="canonical-hit-reason">سبب ظهور النتيجة: تقريب كتابي، وليس تطابقًا حرفيًا.',
        )
        exact = self.query(fuzzy, "المالية", "LITERAL")
        self.assertContains(
            exact, 'class="canonical-hit-reason">سبب ظهور النتيجة: مطابقة حرفية.'
        )
        self.assertEqual(CaseEvent.objects.count(), before)

    def test_csrf_unknown_fields_and_unassigned_case_are_denied(self):
        page = self.open()
        missing_csrf = self.client.post(
            "/casework/staff/", {"action": "cs_open", "case_ref": self.receipt["public_ref"]}
        )
        self.assertEqual(missing_csrf.status_code, 403)
        extra = self.submit("cs_open", page, role="MUFTI")
        self.assertEqual(extra.status_code, 400)
        other = self.new_case("سؤال آخر خاص ذو علامة سرية")
        denied = self.submit("cs_open", page, case_ref=other["public_ref"])
        self.assertEqual(denied.status_code, 403)
        self.assertNotContains(denied, "علامة سرية", status_code=403)

    def test_exact_result_form_is_browser_bound_even_for_same_principal(self):
        page = self.query(self.indexed())
        token = self.result_state(page)
        other_client, other_page = self.login()
        denied = self.submit("cs_source", other_page, client=other_client, state=token)
        self.assertEqual(denied.status_code, 400)
        self.assertNotContains(denied, self.question, status_code=400)

    def test_late_render_grant_revocation_never_returns_old_search_html(self):
        page = self.indexed()
        original = views.render

        def render_then_revoke(*args, **kwargs):
            response = original(*args, **kwargs)
            self.authority.denied.add("SEARCH")
            return response

        with patch.object(views, "render", side_effect=render_then_revoke):
            denied = self.query(page)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, "المُعاملاتِ", status_code=409)

    def test_late_render_canonical_edit_rolls_back_and_rejects_mixed_snapshot(self):
        page = self.indexed()
        original = views.render

        def render_then_edit(*args, **kwargs):
            response = original(*args, **kwargs)
            self.answer("تعديل بشري حدث أثناء العرض الاصطناعي")
            return response

        before = CaseEvent.objects.count()
        with patch.object(views, "render", side_effect=render_then_edit):
            denied = self.query(page)
        self.assertEqual(denied.status_code, 409)
        self.assertEqual(CaseEvent.objects.count(), before)
        self.assertFalse(AnswerRevision.objects.exists())

    def test_native_rebuild_and_its_response_are_atomic_under_late_denial(self):
        page = self.open()
        original = views.render

        def render_then_revoke(*args, **kwargs):
            response = original(*args, **kwargs)
            self.authority.denied.add("VIEW")
            return response

        with patch.object(views, "render", side_effect=render_then_revoke):
            denied = self.submit("cs_rebuild", page, state=hidden(page, "state"))
        self.assertEqual(denied.status_code, 409)
        self.assertFalse(SearchGeneration.objects.exists())
        self.assertFalse(SearchDocument.objects.exists())


class CanonicalPaginationPresentationTests(SimpleTestCase):
    def render_page(self, *, total, rows=(), page=8, taxonomy=None):
        values = {
            "query": "سؤال <x>",
            "mode": "FTS",
            "kind": "ANSWER",
            "scope": "SCOPED",
            "page": page,
        }
        return render_to_string(
            "canonical_search/desk.html",
            {
                "desk": {"case_ref": "case-example"},
                "values": values,
                "result": {
                    "total": total,
                    "results": rows,
                    "page": page,
                    "mode": "FTS",
                    "has_previous": page > 1,
                    "has_next": False,
                    "taxonomy": taxonomy,
                },
            },
        )

    def test_empty_late_page_keeps_query_and_filters_when_returning_to_first_page(self):
        taxonomy = {"version_id": "version-example", "node_id": "node-example", "children": True}
        for active_taxonomy in (None, taxonomy):
            with self.subTest(taxonomy=bool(active_taxonomy)):
                html = self.render_page(total=1, taxonomy=active_taxonomy)
                self.assertNotIn(
                    "لا توجد مطابقة",
                    html,
                )
                form = re.search(
                    r'<form\b[^>]*\bid="canonical-first-page"[^>]*>(.*?)</form>', html, re.S
                )
                self.assertIsNotNone(form)
                self.assertIn('role="status"', html)
                self.assertIn(
                    "توجد نتائج مطابقة",
                    html,
                )
                fields = dict(re.findall(r'name="([^"]+)" value="([^"]*)"', form.group(1)))
                self.assertEqual(fields["page"], "1")
                self.assertEqual(fields["query"], "سؤال &lt;x&gt;")
                self.assertEqual(
                    (fields["mode"], fields["kind"], fields["scope"]), ("FTS", "ANSWER", "SCOPED")
                )
                self.assertEqual(fields["case_ref"], "case-example")
                self.assertEqual(
                    fields["action"], "cs_taxonomy_search" if active_taxonomy else "cs_search"
                )
                if active_taxonomy:
                    self.assertEqual(fields["taxonomy_version"], "version-example")
                    self.assertEqual(fields["taxonomy_node"], "node-example")
                    self.assertEqual(fields["taxonomy_children"], "1")
                else:
                    self.assertNotIn("taxonomy_version", fields)

    def test_zero_matches_and_nonempty_page_do_not_offer_stale_page_reset(self):
        empty = self.render_page(total=0, page=1)
        self.assertIn("لا توجد مطابقة", empty)
        self.assertNotIn('id="canonical-first-page"', empty)
        found = self.render_page(
            total=41, page=3, rows=({"label": "Synthetic result", "kind": "ANSWER"},)
        )
        self.assertIn("Synthetic result", found)
        self.assertNotIn('id="canonical-first-page"', found)
        self.assertIn('name="page" value="2"', found)


class CanonicalExplanationPresentationTests(SimpleTestCase):
    def render_result(self, *, mode, taxonomy=None):
        rows = [
            {
                "label": "Synthetic result A",
                "kind": "QUESTION",
                "case_ref": "case-a",
                "excerpt": "<original>A</original>",
                "state": "signed-state-a",
                "mode": mode,
            },
            {
                "label": "Synthetic result B",
                "kind": "ANSWER",
                "case_ref": "case-b",
                "excerpt": "<original>B</original>",
                "state": "signed-state-b",
                "mode": mode,
            },
        ]
        return render_to_string(
            "canonical_search/desk.html",
            {
                "desk": {"case_ref": "case-a"},
                "values": {"query": "example", "mode": mode},
                "result": {"total": 2, "results": rows, "mode": mode, "taxonomy": taxonomy},
            },
        )

    def result_articles(self, html):
        articles = re.findall(r'<article class="canonical-hit"[^>]*>(.*?)</article>', html, re.S)
        self.assertEqual(len(articles), 2)
        return articles

    def test_each_result_carries_its_projected_text_match_method(self):
        for mode, label in (
            ("LITERAL", "مطابقة حرفية"),
            ("FTS", "مطابقة عبر الفهرس النصي"),
            ("FUZZY", "تقريب كتابي، وليس تطابقًا حرفيًا"),
        ):
            with self.subTest(mode=mode):
                articles = self.result_articles(self.render_result(mode=mode))
                for index, article in enumerate(articles):
                    self.assertIn(
                        '<p class="canonical-hit-reason">سبب ظهور النتيجة: ' + label + '.</p>',
                        article,
                    )
                    self.assertNotIn('canonical-hit-classification', article)
                    item = "a" if index == 0 else "b"
                    self.assertIn(
                        f'<input type="hidden" name="state" value="signed-state-{item}">', article
                    )
                    self.assertIn("&lt;original&gt;" + item.upper() + "&lt;/original&gt;", article)

    def test_taxonomy_is_a_separate_scope_filter_not_a_text_match_reason(self):
        taxonomy = {
            "tree_title": "Synthetic taxonomy",
            "version_number": 2,
            "node_name": "Synthetic concept",
            "children": True,
        }
        html = self.render_result(mode="FTS", taxonomy=taxonomy)
        self.assertIn('id="canonical-taxonomy-scope"', html)
        self.assertIn("Synthetic concept", html)
        for article in self.result_articles(html):
            self.assertIn(
                'class="canonical-hit-reason">سبب ظهور النتيجة: مطابقة عبر الفهرس النصي.', article
            )
            self.assertIn(
                '<p class="canonical-hit-classification">نطاق التصنيف: القضية ضمن المرشح التصنيفي '
                'المحدد؛ هذا شرط تصفية مستقل عن المطابقة النصية.</p>',
                article,
            )
            self.assertNotIn("Synthetic concept", article)

    def test_unrecognized_projected_mode_does_not_claim_a_match_reason(self):
        for article in self.result_articles(self.render_result(mode="UNKNOWN")):
            self.assertNotIn('canonical-hit-reason', article)


@override_settings(**FEATURES)
class SemanticSearchHTTPTests(ExactGrants, SearchFixture, TransactionTestCase):
    login = CanonicalSearchHTTPTests.login
    submit = CanonicalSearchHTTPTests.submit
    open = CanonicalSearchHTTPTests.open
    indexed = CanonicalSearchHTTPTests.indexed
    query = CanonicalSearchHTTPTests.query

    def setUp(self):
        super().setUp()
        from .test_semantic_candidates import FixtureRanker
        self.ranker = FixtureRanker()
        config = override_settings(
            FATWA_SEMANTIC_CANDIDATES_ENABLED=True,
            FATWA_SEMANTIC_CANDIDATES_RANKER=self.ranker,
            FATWA_SEMANTIC_CANDIDATES_PIN=self.ranker.pin,
        )
        config.enable()
        self.addCleanup(config.disable)

    def semantic(self, page):
        return self.submit("cs_semantic_search", page, query="الزكاة", kind="ALL", scope="CASE")

    def test_only_explicit_opt_in_ranks_then_opens(self):
        page = self.indexed()
        self.assertContains(page, 'id="canonical-semantic-search-form"')
        page = self.query(page, value="الزكاة")
        self.assertEqual(self.ranker.requests, [])
        page = self.semantic(page)
        self.assertContains(page, 'id="canonical-semantic-candidates"')
        self.assertContains(page, 'id="canonical-results"')
        self.assertEqual(len(self.ranker.requests), 1)
        match = re.search(r'value="cs_semantic_source".*?name="state" value="([^"]+)"', page.content.decode(), re.S)
        self.assertIsNotNone(match)
        state = unescape(match.group(1))
        page = self.submit("cs_semantic_source", page, state=state)
        self.assertContains(page, 'id="canonical-source-text"')
        self.assertEqual(len(self.ranker.requests), 1)

    def test_ranker_unavailable_explicit_fts_fallback(self):
        page = self.indexed()
        with override_settings(FATWA_SEMANTIC_CANDIDATES_ENABLED=False):
            page = self.semantic(page)
        self.assertContains(page, 'id="canonical-semantic-unavailable"')
        self.assertContains(page, 'id="canonical-results"')
        self.assertNotContains(page, 'id="canonical-semantic-candidates"')
        self.assertEqual(self.ranker.requests, [])

    def semantic_state(self, page, *, case_ref):
        match = re.search(
            r'value="cs_semantic_source"[^>]*>\s*<input[^>]*name="case_ref" value="'
            + re.escape(case_ref) + r'"><input[^>]*name="state" value="([^"]+)"',
            page.content.decode(),
        )
        self.assertIsNotNone(match)
        return unescape(match.group(1))

    def test_explicit_case_and_scoped_other_case_token_and_search_revoke(self):
        page = self.indexed()
        other = self.new_case("قضية أخرى اصطناعية مسموحة")
        self.grant(other["public_ref"])
        self.build(case_id=other["case_id"])
        # The login is established after grant updates, so its epoch is current.
        page = self.open()
        page = self.semantic(page)
        ids = {row.document_id for row in self.ranker.requests[-1].candidates}
        self.assertEqual(ids, {str(row.pk) for row in SearchDocument.objects.filter(
            generation__case_id=self.receipt["case_id"]
        )})
        page = self.submit("cs_semantic_search", page, query="الزكاة", kind="ALL", scope="SCOPED")
        self.assertContains(page, 'id="canonical-semantic-candidates"')
        state = self.semantic_state(page, case_ref=other["public_ref"])
        denied = self.submit("cs_semantic_source", page, state=state)
        self.assertEqual(denied.status_code, 400)
        opened = self.submit("cs_semantic_source", page, case_ref=other["public_ref"], state=state)
        self.assertContains(opened, "قضية أخرى اصطناعية مسموحة")
        self.authority.denied.add("SEARCH")
        denied = self.submit("cs_semantic_source", opened, case_ref=other["public_ref"], state=state)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, "قضية أخرى اصطناعية مسموحة", status_code=409)

    def test_old_ranker_pin_and_final_render_revocation_deny_source(self):
        from dataclasses import replace
        page = self.semantic(self.indexed())
        state = self.semantic_state(page, case_ref=self.receipt["public_ref"])
        original = self.ranker.pin
        self.ranker.pin = replace(original, index_sha256="d" * 64)
        with override_settings(FATWA_SEMANTIC_CANDIDATES_PIN=self.ranker.pin):
            denied = self.submit("cs_semantic_source", page, state=state)
        self.assertEqual(denied.status_code, 409)
        self.ranker.pin = original
        actual = views.render

        def revoke(*args, **kwargs):
            response = actual(*args, **kwargs)
            self.authority.denied.add("SEARCH")
            return response

        with patch.object(views, "render", side_effect=revoke):
            denied = self.submit("cs_semantic_source", page, state=state)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, 'id="canonical-source-text"', status_code=409)

    def test_ranker_callback_source_revocation_is_not_fallback(self):
        page = self.indexed()

        def revoke(reply):
            self.authority.denied.add("SEARCH")
            raise RuntimeError("internal error")

        self.ranker.transform = revoke
        denied = self.semantic(page)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, 'id="canonical-results"', status_code=409)

    def test_semantic_open_requires_independent_exact_answer_search_right(self):
        from . import services

        self.answer("جواب خاص اصطناعي عن الزكاة")
        self.build()
        answer_id = AnswerRevision.objects.get(case_id=self.receipt["case_id"]).pk
        self.privacy_on()
        self.admit("CASE", self.receipt["case_id"], "READ", "SEARCH")
        self.admit("ANSWER", answer_id, "READ")
        search_grant = self.admit("ANSWER", answer_id, "SEARCH")[0]
        page = self.open()
        page = self.submit("cs_semantic_search", page, query="الزكاة", kind="ANSWER", scope="CASE")
        self.assertContains(page, 'id="canonical-semantic-candidates"')
        state = self.semantic_state(page, case_ref=self.receipt["public_ref"])
        opened = self.submit("cs_semantic_source", page, state=state)
        self.assertContains(opened, "جواب خاص اصطناعي")
        del self.privacy.grants[search_grant]
        doc = SearchDocument.objects.get(generation__case_id=self.receipt["case_id"], kind="ANSWER")
        self.assertIn("جواب خاص اصطناعي", services.open_source(
            **self.common, generation_id=doc.generation_id, document_id=doc.pk,
        )["text"])
        denied = self.submit("cs_semantic_source", opened, state=state)
        self.assertEqual(denied.status_code, 409)
        self.assertNotContains(denied, "جواب خاص اصطناعي", status_code=409)

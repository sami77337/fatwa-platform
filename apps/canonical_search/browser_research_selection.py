"""Independent protected browser proof for the literal research-range form."""

import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from django.test import LiveServerTestCase, override_settings

from apps.casework import services as cases
from apps.casework.models import AnswerRevision, Case, CaseEvent, CaseSource
from apps.data_privacy.test_material_hooks import ExactGrants

from . import browser_tests as native_search
from .test_support import FEATURES, SearchFixture


OUT = Path(".local/qa/functional-continuation/research-selection-browser")


@override_settings(**{**FEATURES, "FATWA_RESEARCH_SELECTION_ENABLED": True})
class ResearchSelectionBrowserTests(ExactGrants, SearchFixture, LiveServerTestCase):
    host = "127.0.0.1"
    sync = native_search.CanonicalSearchBrowserTests.sync
    form = native_search.CanonicalSearchBrowserTests.form
    submit = native_search.CanonicalSearchBrowserTests.submit

    def open_desk(self, page):
        page.goto(self.live_server_url + "/casework/staff/")
        root = page.locator(
            'form:visible:has([name="action"][value="open"])'
            f':has([name="case_ref"][value="{self.receipt["public_ref"]}"])'
        )
        self.assertEqual(root.count(), 1)
        self.submit(page, "open", form=root)
        self.submit(page, "cs_open")
        self.assertEqual(
            page.locator("#canonical-search-case").inner_text(), self.receipt["public_ref"]
        )

    def login(self, page):
        page.goto(self.live_server_url + "/casework/staff/login/")
        page.locator("#credential").fill("synthetic-editor-credential-32-characters")
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.locator("button[type=submit], button:visible").first.click()
        self.open_desk(page)

    def search_source(self, page, kind, query):
        page.locator("#canonical-query").fill(query)
        page.locator("#canonical-mode").select_option("LITERAL")
        page.locator("#canonical-scope").select_option("SCOPED")
        page.locator("#canonical-kind").select_option(kind)
        self.submit(page, "cs_search")
        result = page.locator(f'.canonical-hit[data-kind="{kind}"] form')
        self.assertEqual(result.count(), 1)
        self.submit(page, "cs_source", form=result)
        locator = page.locator("#research-source-locator")
        self.assertTrue(locator.is_visible())
        self.assertTrue(locator.evaluate("(element) => element.readOnly"))
        ticket = locator.input_value()
        self.assertEqual(page.locator("#research-locator-1").input_value(), ticket)
        self.assertIsNone(json.loads(ticket)["start"])
        self.assertIsNone(json.loads(ticket)["end"])
        self.assertEqual(page.locator("#research-start-1").input_value(), "")
        self.assertEqual(page.locator("#research-end-1").input_value(), "")
        return ticket

    def fill_form(self, page, tickets, ranges, phrases):
        form = page.locator("#research-selection-form")
        self.assertEqual(form.count(), 1)
        for slot, (ticket, (start, end)) in enumerate(zip(tickets, ranges, strict=True), 1):
            form.locator(f"#research-locator-{slot}").fill(ticket)
            form.locator(f"#research-start-{slot}").fill(str(start))
            form.locator(f"#research-end-{slot}").fill(str(end))
        form.locator("#research-phrases").fill("\n".join(phrases) + "\n")
        form.locator("#research-scope").select_option("SCOPED")
        self.assertTrue(form.evaluate("(element) => element.checkValidity()"))
        return form

    def capture(self, page, name):
        page.wait_for_load_state("load", timeout=15000)
        self.assertTrue(page.evaluate("""() => {
            const link = document.querySelector('link[href="/casework/casework.css"]');
            return Boolean(link?.sheet?.cssRules.length
                && getComputedStyle(document.body).margin === '0px');
        }"""))
        widths = {}
        for width in (320, 1280):
            page.set_viewport_size({"width": width, "height": 900})
            self.assertEqual(page.locator("html").get_attribute("dir"), "rtl")
            widths[str(width)] = page.evaluate("document.documentElement.scrollWidth")
            self.assertLessEqual(widths[str(width)], width)
            page.screenshot(path=str(OUT / f"{name}-{width}.png"), full_page=True)
        return widths

    def test_native_range_controls_cross_case_exact_unicode_and_independent_denials(self):
        from playwright.sync_api import sync_playwright

        query = self.question.split()[1]
        marker = "PRIVATE-APPROVED-ANSWER"
        # An astral code point and CRLF precede the selected phrase. A native
        # UTF-16 or DOM-normalized character offset would select the wrong bytes.
        phrase = "\u062d\u064f\u0643\u0645"
        self.other_text = "Other synthetic question"
        self.other = self.new_case(self.other_text)
        self.grant(self.other["public_ref"])
        self.saved = f"{query}\r\n\U0001f642{phrase} {marker}"
        other_common = {**self.common, "case_id": self.other["case_id"]}
        case = Case.objects.get(pk=self.other["case_id"])
        cases.save_answer(
            **other_common, text=self.saved,
            expected_revision=case.revision, expected_evidence_version=case.evidence_version,
        )
        answer = AnswerRevision.objects.get(case_id=case.pk)
        case.refresh_from_db()
        cases.record_decision(
            **other_common, answer_id=answer.pk, expected_revision=case.revision,
            expected_evidence_version=case.evidence_version, action="APPROVE",
            note="Explicit synthetic human approval",
        )
        self.build()
        self.build(case_id=case.pk)
        self.privacy_on()
        self.admit("CASE", self.receipt["case_id"], "READ", "SEARCH")
        self.admit("CASE", self.other["case_id"], "READ", "SEARCH")
        read_key, search_key = self.admit("ANSWER", answer.pk, "READ", "SEARCH")
        before = CaseEvent.objects.count()
        root_start = self.question.index(query)
        # Include the private marker in the exact selected range: a denial must
        # not leak any selected text or derived result; phrases do not contain it.
        answer_start = self.saved.index(phrase)
        ranges = [
            (root_start, root_start + len(query)),
            (answer_start, len(self.saved)),
        ]
        phrases = [query, phrase]
        OUT.mkdir(parents=True, exist_ok=True)
        errors, external = [], []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=os.environ.get("FATWA_FASTBUILD_BROWSER", "/usr/bin/chromium"),
                chromium_sandbox=True,
                args=["--disable-dev-shm-usage"],
            )
            self.assertTrue(browser.is_connected())
            context = browser.new_context(viewport={"width": 320, "height": 900})
            context.tracing.start(screenshots=True, snapshots=True)

            def route(request):
                url = urlsplit(request.request.url)
                if url.scheme != "http" or url.netloc != urlsplit(self.live_server_url).netloc:
                    external.append(request.request.url)
                    request.abort()
                else:
                    request.continue_()

            context.route("**/*", route)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            try:
                self.login(page)
                first = self.search_source(page, "QUESTION", query)
                self.assertEqual(json.loads(first)["case_ref"], self.receipt["public_ref"])
                widths = self.capture(page, "source-native-form")
                self.open_desk(page)
                second = self.search_source(page, "ANSWER", query)
                self.assertEqual(json.loads(second)["case_ref"], self.other["public_ref"])
                self.assertIn(marker, page.locator("#canonical-source-text").text_content())
                form = page.locator("#research-selection-form")
                self.assertFalse(form.evaluate("(element) => element.checkValidity()"))
                self.assertTrue(form.locator("#research-start-1").get_attribute("required") is not None)
                tickets = [first, second]
                form = self.fill_form(page, tickets, ranges, phrases)
                self.submit(page, "cs_research_group_form", form=form)
                result = page.locator("#research-selection-result")
                self.assertIn("LITERAL_SELECTION_ONLY", result.inner_text())
                self.assertIn("NO_LITERAL_MATCH_IN_RANGE", result.inner_text())
                self.assertIn("LITERAL_MATCH", result.inner_text())
                articles = result.locator("article")
                self.assertEqual(articles.count(), 2)
                originals = [self.question, self.saved]
                for slot, (start, end) in enumerate(ranges):
                    article = articles.nth(slot)
                    self.assertEqual(article.get_attribute("data-selection-start"), str(start))
                    self.assertEqual(article.get_attribute("data-selection-end"), str(end))
                    self.assertEqual(
                        article.locator("pre.original").text_content(), originals[slot][start:end]
                    )
                self.assertIn(f"{answer_start}–{answer_start + len(phrase)}: {phrase}", result.inner_text())
                result_widths = self.capture(page, "range-exact-result")
                self.submit(page, "cs_source", form=articles.nth(1).locator("form"))
                self.assertIn(marker, page.locator("#canonical-source-text").text_content())
                self.assertEqual(self.sync(lambda: CaseEvent.objects.count()), before)

                def reject(*, expected=409, selected_ranges=ranges, selected_tickets=tickets):
                    self.open_desk(page)
                    group = self.fill_form(page, selected_tickets, selected_ranges, phrases)
                    response = self.submit(page, "cs_research_group_form", code=expected, form=group)
                    self.assertNotIn(marker.encode(), response.body())
                    self.assertNotIn(b"LITERAL_SELECTION_ONLY", response.body())
                    self.assertEqual(page.locator("#research-selection-result").count(), 0)

                # Native numeric controls accept an individually valid reversed
                # range. The server, not JavaScript, denies that whole request.
                reject(selected_ranges=[ranges[0], (answer_start + 1, answer_start)])
                forged = json.loads(second)
                forged["state"] += "x"
                reject(expected=400, selected_tickets=[first, json.dumps(forged)])
                for key in (read_key, search_key):
                    grant = self.privacy.grants.pop(key)
                    try:
                        reject()
                    finally:
                        self.privacy.grants[key] = grant
                self.assertEqual(self.sync(lambda: CaseEvent.objects.count()), before)

                # A generation change invalidates the exact signed source range.
                self.sync(self.answer)
                self.sync(self.build)
                after_update = self.sync(lambda: CaseEvent.objects.count())
                reject()
                self.assertEqual(self.sync(lambda: CaseEvent.objects.count()), after_update)
                self.assertEqual(
                    self.sync(lambda: CaseSource.objects.get(
                        case_id=self.receipt["case_id"]
                    ).original_question), self.question,
                )
                self.assertEqual(
                    self.sync(lambda: CaseSource.objects.get(
                        case_id=self.other["case_id"]
                    ).original_question), self.other_text,
                )
                self.assertEqual(errors, [])
                self.assertEqual(external, [])
                proof = {
                    "test_id": self.id(),
                    "status": "PASS",
                    "browser_version": browser.version,
                    "sandbox": True,
                    "protected_browser": True,
                    "widths": [320, 1280],
                    "form_scroll_width": widths,
                    "result_scroll_width": result_widths,
                    "cross_case_scoped": True,
                    "native_controls": True,
                    "exact_unicode_ranges": True,
                    "original_reopen": True,
                    "reversed_range_denied": True,
                    "forged_locator_denied": True,
                    "independent_read_and_search_denials": True,
                    "stale_denied": True,
                    "no_implicit_case_events": True,
                    "page_errors": 0,
                    "external_requests": 0,
                    "screenshots_sha256": {
                        file.name: hashlib.sha256(file.read_bytes()).hexdigest()
                        for name in ("source-native-form", "range-exact-result")
                        for width in (320, 1280)
                        for file in (OUT / f"{name}-{width}.png",)
                    },
                }
                (OUT / "result.json").write_text(json.dumps(proof, indent=2) + "\n")
                print("RESEARCH_SELECTION_BROWSER=" + json.dumps(proof), flush=True)
            finally:
                context.tracing.stop(path=str(OUT / "trace.zip"))
                context.close()
                browser.close()

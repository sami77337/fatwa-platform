"""Focused protected semantic-browser evidence outside the pinned 55 aggregate."""

import os
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from django.test import LiveServerTestCase, override_settings

from . import browser_tests as ordinary
from .test_support import FEATURES, SearchFixture

OUT = Path(".local/qa/functional-continuation/semantic-standalone-browser")


@override_settings(**FEATURES)
class SemanticSearchBrowserTests(SearchFixture, LiveServerTestCase):
    host = "127.0.0.1"
    form = ordinary.CanonicalSearchBrowserTests.form
    submit = ordinary.CanonicalSearchBrowserTests.submit
    query = ordinary.CanonicalSearchBrowserTests.query

    def capture(self, page, name):
        for width in (320, 1280):
            page.set_viewport_size({"width": width, "height": 900})
            self.assertEqual(page.locator("html").get_attribute("dir"), "rtl")
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
            page.screenshot(path=str(OUT / f"{name}-{width}.png"), full_page=True)

    def test_native_semantic_opt_in_ordinary_separate_and_search_revocation(self):
        from playwright.sync_api import sync_playwright
        from .test_semantic_candidates import FixtureRanker

        ranker = FixtureRanker()
        OUT.mkdir(parents=True, exist_ok=True)
        external, errors = [], []
        with override_settings(
            FATWA_SEMANTIC_CANDIDATES_ENABLED=True,
            FATWA_SEMANTIC_CANDIDATES_RANKER=ranker,
            FATWA_SEMANTIC_CANDIDATES_PIN=ranker.pin,
        ), sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=os.environ.get("FATWA_FASTBUILD_BROWSER", "/usr/bin/chromium"),
                chromium_sandbox=True, args=["--disable-dev-shm-usage"],
            )
            context = browser.new_context(viewport={"width": 320, "height": 900})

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
                page.goto(self.live_server_url + "/casework/staff/login/")
                page.locator("#credential").fill("synthetic-editor-credential-32-characters")
                with page.expect_navigation(wait_until="domcontentloaded"):
                    page.get_by_role("button", name="دخول المكتب", exact=True).click()
                self.submit(page, "open")
                self.submit(page, "cs_open")
                self.submit(page, "cs_rebuild")
                self.query(page, "الزكاة", "FTS")
                self.assertEqual(ranker.requests, [])
                page.locator("#semantic-query").fill("الزكاة")
                self.submit(page, "cs_semantic_search")
                self.assertEqual(len(ranker.requests), 1)
                self.assertEqual(page.locator("#canonical-semantic-candidates").count(), 1)
                self.assertEqual(page.locator("#canonical-results").count(), 1)
                self.capture(page, "semantic-native-opt-in")
                self.authority.denied.add("SEARCH")
                self.submit(page, "cs_semantic_source", code=409)
                self.assertEqual(page.locator("#canonical-source-text").count(), 0)
                self.assertEqual(errors, [])
                self.assertEqual(external, [])
                images = {
                    str(width): hashlib.sha256(
                        (OUT / f"semantic-native-opt-in-{width}.png").read_bytes()
                    ).hexdigest() for width in (320, 1280)
                }
                (OUT / "result.json").write_text(json.dumps({
                    "status": "PASS",
                    "test_id": (
                        "apps.canonical_search.browser_semantic.SemanticSearchBrowserTests."
                        "test_native_semantic_opt_in_ordinary_separate_and_search_revocation"
                    ),
                    "sandbox": True,
                    "widths": [320, 1280],
                    "ordinary_separate": True,
                    "explicit_opt_in": True,
                    "current_search_revocation": True,
                    "page_errors": 0,
                    "external_requests": 0,
                    "screenshots_sha256": images,
                }, indent=2) + "\n")
            finally:
                context.close()
                browser.close()

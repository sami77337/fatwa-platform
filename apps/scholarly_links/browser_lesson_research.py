"""Independent protected Chromium proof for same-case lesson recording research."""

import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from django.test import LiveServerTestCase

from apps.canonical_search.browser_tests import CanonicalSearchBrowserTests
from apps.canonical_search.models import SearchDocument, SearchGeneration
from apps.public_answer_media.models import RecordingTranscript, TranscriptAction
from apps.public_answer_media.test_support import TEXT

from . import test_lesson_research as native

OUT = Path(".local/qa/functional-continuation/lesson-research-browser")


class LessonResearchBrowserTests(native.LessonResearchHTTPTests, LiveServerTestCase):
    host = "127.0.0.1"
    sync = CanonicalSearchBrowserTests.sync

    def send_form(self, page, action, *, code=200, case_ref=None):
        selector = f'form:visible:has([name="action"][value="{action}"])'
        if case_ref is not None:
            selector += f':has([name="case_ref"][value="{case_ref}"])'
        form = page.locator(selector)
        self.assertEqual(form.count(), 1, action)
        with page.expect_navigation(wait_until="domcontentloaded") as nav:
            form.locator("button:visible").press("Enter")
        self.assertEqual(nav.value.status, code, action)
        self.assertIn("no-store", nav.value.headers.get("cache-control", ""))

    def capture(self, page, label, proof):
        page.wait_for_load_state("load", timeout=15000)
        page.wait_for_function("""() => {
            const link = document.querySelector('link[href="/casework/casework.css"]');
            return Boolean(link?.sheet?.cssRules.length &&
                getComputedStyle(document.body).margin === '0px');
        }""", timeout=10000)
        self.assertEqual(page.locator("html").get_attribute("dir"), "rtl")
        for width in (320, 1280):
            page.set_viewport_size({"width": width, "height": 900})
            observed = page.evaluate("document.documentElement.scrollWidth")
            self.assertLessEqual(observed, width)
            name = f"{label}-{width}.png"
            page.screenshot(path=str(OUT / name), full_page=True)
            image = (OUT / name).read_bytes()
            proof["screenshots_sha256"][name] = hashlib.sha256(image).hexdigest()
            proof["screenshots_bytes"][name] = len(image)
            proof["scroll_widths"][name] = observed

    def test_native_lesson_opens_exact_reviewed_segment_and_denies_revocation(self):
        from playwright.sync_api import sync_playwright

        self.assertEqual(os.environ.get("FATWA_BROWSER_SANDBOX"), "1")
        row = self.reviewed()
        self.build()
        before = tuple(model.objects.count() for model in (
            SearchGeneration, SearchDocument, RecordingTranscript, TranscriptAction,
        ))
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "proof.json").unlink(missing_ok=True)
        proof = {
            "status": "FAIL", "test_id": self.id(), "sandbox": True,
            "protected_browser": False, "widths": [320, 1280],
            "screenshots_sha256": {}, "screenshots_bytes": {}, "scroll_widths": {},
        }
        external, errors = [], []
        origin = self.live_server_url
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["FATWA_FASTBUILD_BROWSER"],
                headless=True, chromium_sandbox=True, args=["--disable-dev-shm-usage"])
            proof["browser_version"] = browser.version
            proof["protected_browser"] = True
            context = browser.new_context(viewport={"width":320,"height":900})
            context.tracing.start(screenshots=True, snapshots=True)
            def guard(route):
                parsed = urlsplit(route.request.url)
                if parsed.scheme != "http" or parsed.netloc != urlsplit(origin).netloc:
                    external.append("blocked")
                    route.abort()
                else:
                    route.continue_()
            context.route("**/*", guard)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(type(error).__name__))
            try:
                page.goto(origin + "/casework/staff/login/")
                page.locator("#credential").fill("synthetic-editor-credential-32-characters")
                with page.expect_navigation(wait_until="domcontentloaded"):
                    page.locator("button[type=submit], button:visible").first.click()
                page.goto(origin + "/casework/staff/")
                self.send_form(page,"open",case_ref=self.receipt["public_ref"])
                self.send_form(page,"scholarly_open")
                self.send_form(page,"lesson_view")
                self.capture(page,"lesson",proof)
                self.send_form(page,"lesson_research")
                expected = f"/casework/staff/recording-transcripts/{row['id']}/segments/0/"
                self.assertIn(TEXT[:21],page.locator("main").inner_text())
                self.assertNotIn(TEXT[21:].strip(),page.locator("main").inner_text())
                self.assertNotIn("PRIVATE-LESSON-PROVENANCE",page.locator("main").inner_text())
                link = page.locator(f'a[href="{expected}"]')
                self.assertEqual(link.count(),1)
                self.capture(page,"reviewed-recording",proof)
                with page.expect_navigation(wait_until="domcontentloaded") as nav:
                    link.click()
                self.assertEqual(nav.value.status,200)
                self.assertIn("no-store",nav.value.headers.get("cache-control",""))
                self.assertIn(TEXT[:21],page.locator("main").inner_text())
                # Return via independent native forms, then remove only the lesson SEARCH grant.
                page.goto(origin + "/casework/staff/")
                self.send_form(page,"open",case_ref=self.receipt["public_ref"])
                self.send_form(page,"scholarly_open")
                self.send_form(page,"lesson_view")
                self.lesson_authority.denied.add("SEARCH_LESSON")
                self.send_form(page,"lesson_research",code=409)
                self.assertNotIn(TEXT[:21],page.locator("body").inner_text())
                self.assertNotIn(expected,page.content())
                self.assertEqual(before,self.sync(lambda: tuple(model.objects.count() for model in (
                    SearchGeneration,SearchDocument,RecordingTranscript,TranscriptAction,
                ))))
                self.assertEqual(errors,[])
                self.assertEqual(external,[])
                proof.update(status="PASS", exact_source_open=True, independent_search_denial=True,
                             unchanged_domain_rows=True, page_errors=len(errors),external_requests=len(external))
            finally:
                context.tracing.stop(path=str(OUT / "trace.zip"))
                context.close()
                browser.close()
                (OUT / "proof.json").write_text(json.dumps(proof,indent=2),encoding="utf8")
                print("LESSON_RESEARCH_BROWSER="+json.dumps(proof),flush=True)

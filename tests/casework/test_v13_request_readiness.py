"""Bounded V13 readiness waits for actual requests, not bundled browser reads."""

from unittest import TestCase

from tests.casework.v13_request_readiness import RequestReadiness


class Clock:
    def __init__(self):
        self.now = 0.0
        self.actions = []

    def __call__(self):
        return self.now

    def pump(self, milliseconds):
        self.now += milliseconds / 1000
        ready = [item for item in self.actions if item[0] <= self.now]
        self.actions = [item for item in self.actions if item[0] > self.now]
        for _, callback in ready:
            callback()


class Request:
    def __init__(self, url, resource_type="other", method="GET", failure=None):
        self.url = url
        self.resource_type = resource_type
        self.method = method
        self.failure = failure


ORIGIN = "http://127.0.0.1:1234"
PDF_STREAM = (
    "chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai/"
    "0f13d043-7809-49e1-9e92-9c6b5bc76bb1"
)


class RequestReadinessTests(TestCase):
    def setUp(self):
        self.clock = Clock()
        self.tracker = RequestReadiness(clock=self.clock)

    def wait(self, seconds=2):
        self.tracker.wait_for_quiet(self.clock.pump, deadline=self.clock() + seconds)

    def test_opaque_native_stream_stays_pending_but_app_reads_complete_and_quiet(self):
        opaque = Request(PDF_STREAM)
        audio = Request(ORIGIN + "/casework/staff/answer-media/audio/", "media")
        pdf = Request(ORIGIN + "/casework/staff/answer-media/pdf/", "document")
        self.tracker.started(opaque)
        self.tracker.started(audio)
        self.tracker.started(pdf)
        # Real route handler can observe the same request again.
        self.tracker.started(pdf)
        self.clock.actions.extend(
            [(0.2, lambda: self.tracker.finished(audio)),
             (0.7, lambda: self.tracker.finished(pdf))]
        )
        self.wait()
        self.assertGreaterEqual(self.clock(), 1.2)
        proof = self.tracker.snapshot()
        self.assertEqual(proof["pending"], [])
        self.assertEqual(proof["completed"], 2)
        self.assertEqual(len(proof["opaque_pending"]), 1)
        self.assertEqual(proof["opaque_pending"][0]["path"], "/" + PDF_STREAM.rsplit("/", 1)[1])

    def test_held_app_media_and_document_are_never_exempt(self):
        for kind in ("media", "document", "other", "fetch"):
            with self.subTest(kind=kind):
                tracker = RequestReadiness(clock=self.clock)
                request = Request(ORIGIN + "/" + PDF_STREAM.rsplit("/", 1)[1], kind)
                tracker.started(request)
                with self.assertRaisesRegex(TimeoutError, "request readiness"):
                    tracker.wait_for_quiet(self.clock.pump, deadline=self.clock() + 0.9)
                self.assertEqual(len(tracker.snapshot()["pending"]), 1)
                self.assertEqual(tracker.snapshot()["opaque_pending"], [])

    def test_bundled_viewer_font_script_and_stream_are_diagnostic_not_budget_reads(self):
        for url, kind in (
            ("chrome://resources/roboto/roboto-medium.woff2", "font"),
            ("chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai/main.js", "script"),
            (PDF_STREAM, "other"),
            (PDF_STREAM + "?internal=1", "other"),
        ):
            with self.subTest(url=url, kind=kind):
                tracker = RequestReadiness(clock=self.clock)
                tracker.started(Request(url, kind))
                tracker.wait_for_quiet(self.clock.pump, deadline=self.clock() + 0.7)
                proof = tracker.snapshot()
                self.assertEqual(proof["pending"], [])
                self.assertEqual(len(proof["opaque_pending"]), 1)
                self.assertEqual(proof["completed"], 0)

    def test_bundled_read_events_remain_diagnostic_and_do_not_release_app_requests(self):
        font = Request("chrome://resources/roboto/roboto-medium.woff2", "font")
        font2 = Request("chrome://resources/roboto/roboto-regular.woff2", "font",
                        failure="net::ERR_ABORTED")
        app = Request(ORIGIN + "/roboto/roboto-medium.woff2", "font")
        self.tracker.started(font)
        self.tracker.started(font2)
        self.tracker.started(app)
        self.tracker.finished(font)
        self.tracker.failed(font2)
        with self.assertRaises(TimeoutError):
            self.wait(seconds=0.7)
        proof = self.tracker.snapshot()
        self.assertEqual(len(proof["pending"]), 1)
        self.assertEqual(proof["opaque_completed"], 1)
        self.assertEqual(proof["opaque_finished"][0]["path"], "/roboto/roboto-medium.woff2")
        self.assertEqual(proof["opaque_failed"][0]["failure"], "net::ERR_ABORTED")
        self.tracker.finished(app)
        self.wait(seconds=0.7)
        self.assertEqual(self.tracker.snapshot()["completed"], 1)

    def test_only_allowlisted_browser_origin_reads_are_exempt(self):
        for url, kind, method in (
            (PDF_STREAM, "other", "POST"),
            (PDF_STREAM.replace("mhjfbmdgcfjbbpaeojofohoefgiehjai", "otherextension"), "other", "GET"),
            ("chrome://other-resources/roboto/roboto-medium.woff2", "font", "GET"),
            ("chrome://resources.evil/roboto/roboto-medium.woff2", "font", "GET"),
            (ORIGIN + "/roboto/roboto-medium.woff2", "font", "GET"),
            ("https://resources/roboto/roboto-medium.woff2", "font", "GET"),
            ("blob:" + ORIGIN + "/" + PDF_STREAM.rsplit("/", 1)[1], "other", "GET"),
        ):
            with self.subTest(url=url, kind=kind, method=method):
                tracker = RequestReadiness(clock=self.clock)
                tracker.started(Request(url, kind, method))
                with self.assertRaises(TimeoutError):
                    tracker.wait_for_quiet(self.clock.pump, deadline=self.clock() + 0.7)
                self.assertEqual(len(tracker.snapshot()["pending"]), 1)

    def test_late_app_request_restarts_the_whole_quiet_window(self):
        early = Request(ORIGIN + "/first", "document")
        late = Request(ORIGIN + "/later", "xhr")
        self.tracker.started(early)
        self.clock.actions.extend(
            [(0.1, lambda: self.tracker.finished(early)),
             (0.4, lambda: self.tracker.started(late)),
             (0.9, lambda: self.tracker.finished(late))]
        )
        self.wait()
        self.assertGreaterEqual(self.clock(), 1.4)
        self.assertEqual(self.tracker.snapshot()["completed"], 2)

    def test_failed_or_blocked_request_remains_in_evidence(self):
        blocked = Request("https://blocked.invalid/x?private=never-emit", "fetch", failure="net::ERR_FAILED")
        self.tracker.started(blocked)
        self.clock.actions.append((0.1, lambda: self.tracker.failed(blocked)))
        self.wait()
        proof = self.tracker.snapshot()
        self.assertEqual(proof["pending"], [])
        self.assertEqual(proof["completed"], 0)
        self.assertEqual(len(proof["failed"]), 1)
        self.assertEqual(proof["failed"][0]["failure"], "net::ERR_FAILED")
        self.assertNotIn("private", repr(proof))

    def test_unobserved_finish_is_not_invented_as_success(self):
        request = Request(ORIGIN + "/not-observed", "xhr")
        self.tracker.finished(request)
        self.wait()
        self.assertEqual(self.tracker.snapshot()["completed"], 0)
        self.assertEqual(len(self.tracker.snapshot()["unmatched_terminal"]), 1)

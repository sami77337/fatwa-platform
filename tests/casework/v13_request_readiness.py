"""V13's test-only request readiness, separate from the real throttle policy.

The throttle window is about requests that can reach the application.
Chrome's built-in PDF viewer can retain internal streams and asset reads even
after HTTP document and media responses complete. Track those separately;
all application HTTP/blob and unexpected-origin requests remain strict.
"""

import time
from urllib.parse import urlsplit


# This is the existing protected V13 route allowlist, not an additional
# network permission. These exact browser-owned origins can't hit Django's
# throttle. Keep their read activity in diagnostics, but not the app budget.
BUNDLED_PDF_ORIGINS = frozenset({
    ("chrome-extension", "mhjfbmdgcfjbbpaeojofohoefgiehjai"),
    ("chrome", "resources"),
})


def _bundled_browser_read(request):
    url = urlsplit(request.url)
    return (
        request.method == "GET"
        and (url.scheme, url.netloc) in BUNDLED_PDF_ORIGINS
    )


def _description(request):
    url = urlsplit(request.url)
    return {
        "method": request.method,
        "resource_type": request.resource_type,
        "origin": f"{url.scheme}://{url.netloc}",
        "path": url.path,
    }


class RequestReadiness:
    """Track request/route start and terminal events across all contexts."""

    def __init__(self, *, clock=time.monotonic):
        self.clock = clock
        self.last_activity = clock()
        self.pending = {}
        self.opaque_pending = {}
        self.completed = 0
        self.opaque_completed = 0
        self.opaque_finished = []
        self.failed_requests = []
        self.opaque_failed = []
        self.unmatched_terminal = []

    def started(self, request):
        pending = self.opaque_pending if _bundled_browser_read(request) else self.pending
        if request in pending:
            return  # The same request can be observed by event and route.
        pending[request] = _description(request)
        if pending is self.pending:
            self.last_activity = self.clock()

    def _terminal(self, request, *, failed):
        opaque = _bundled_browser_read(request)
        pending = self.opaque_pending if opaque else self.pending
        item = pending.pop(request, None)
        if not opaque:
            self.last_activity = self.clock()
        if item is None:
            event = _description(request)
            if failed:
                event["failure"] = request.failure
            self.unmatched_terminal.append(event)
            return
        if failed:
            item["failure"] = request.failure
            (self.opaque_failed if opaque else self.failed_requests).append(item)
        elif opaque:
            self.opaque_completed += 1
            self.opaque_finished.append(item)
        else:
            self.completed += 1

    def finished(self, request):
        self._terminal(request, failed=False)

    def failed(self, request):
        self._terminal(request, failed=True)

    def snapshot(self):
        # Never emit signed query strings, request payloads, or header values.
        return {
            "pending": list(self.pending.values()),
            "completed": self.completed,
            "failed": list(self.failed_requests),
            "opaque_pending": list(self.opaque_pending.values()),
            "opaque_completed": self.opaque_completed,
            "opaque_finished": list(self.opaque_finished),
            "opaque_failed": list(self.opaque_failed),
            "unmatched_terminal": list(self.unmatched_terminal),
        }

    def wait_for_quiet(self, pump, *, deadline):
        """Require a continuous 500 ms quiet period, pumping browser events.

        The caller checks each page's load event first and supplies one
        monotonic deadline. A pending actual request cannot pass merely
        because its response headers, DOM, or unrelated viewer loaded. Internal
        browser reads remain visible in the diagnostic-only opaque counters.
        """
        started = self.clock()
        while True:
            now = self.clock()
            if now >= deadline:
                raise TimeoutError("V13 request readiness exceeded its deadline")
            if not self.pending and now - max(started, self.last_activity) >= 0.5:
                return
            # Playwright's sync event loop must be allowed to dispatch events;
            # time.sleep() would suspend their Python callbacks.
            pump(min(50, max(1, int((deadline - now) * 1000))))

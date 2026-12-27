"""Neutral data only; no real religious corpus is included."""
import unittest
from dataclasses import replace
from hashlib import sha256

from .numbered_verse_registry import AccessContext, SourceUseAuthority

from .hadith_reference import (
    HadithBinding, HadithInput, HadithLocator, HadithRegistry, HadithDenied,
)

BODY = b"ch-A|9a|neutral A  \nch-B|9a|neutral B\n"
NOTICE = b"neutral notice\n"
ROWS = (("ch-A", "9a"), ("ch-B", "9a"))
CONTEXT = AccessContext("test", "reader", "staff", "auth1", "case1")


def digest(data):
    return sha256(data).hexdigest()


class Authority(SourceUseAuthority):
    def __init__(self, actions=("READ", "CITE")):
        self.actions = actions
        self.epoch = "epoch1"
        self.calls = []
        self.deny_late = False
        self.change_epoch = False

    def projection_epoch(self):
        return self.epoch

    def permits(self, *, context, action, binding, locator):
        self.calls.append((context, action, binding, locator))
        if self.change_epoch:
            self.epoch = "epoch2"
        if self.deny_late and len(self.calls) > 1:
            return False
        return context == CONTEXT and action in self.actions


class HadithTests(unittest.TestCase):
    def setUp(self):
        self.pin = HadithBinding("work-A", "ed-A", "v1", digest(BODY),
                                 digest(NOTICE), ROWS)
        self.input = HadithInput(self.pin, BODY, NOTICE)
        self.locator = HadithLocator("work-A", "ed-A", "v1", self.pin.digest,
                                     "ch-A", "9a")
        self.auth = Authority()

    def registry(self, *entries, authority=None):
        return HadithRegistry(entries or (self.input,),
                              authority=self.auth if authority is None else authority)

    def test_read_exact_bytes_notice(self):
        result = self.registry().read(self.locator, context=CONTEXT)
        self.assertEqual(result.text_bytes, b"neutral A  ")
        self.assertEqual(result.notice, NOTICE)
        self.assertEqual(len(self.auth.calls), 2)
        self.assertEqual(self.registry().read(replace(self.locator, chapter="ch-B"),
                                              context=CONTEXT).text_bytes, b"neutral B")

    def test_cite_coordinate_only_independent(self):
        reg = self.registry(authority=Authority(("CITE",)))
        result = reg.cite_candidate(self.locator, context=CONTEXT)
        self.assertEqual(result.locator, self.locator)
        self.assertFalse(hasattr(result, "text_bytes"))
        self.assertFalse(hasattr(result, "notice"))
        with self.assertRaises(HadithDenied):
            reg.read(self.locator, context=CONTEXT)
        with self.assertRaises(HadithDenied):
            self.registry(authority=Authority(("READ",))).cite_candidate(self.locator, context=CONTEXT)

    def test_no_fallback_or_stale_pin(self):
        for field, value in (("work_ref", "other"), ("edition_ref", "other"),
                             ("version_ref", "v2"), ("binding_digest", "0"*64),
                             ("chapter", "unknown"), ("hadith", "10")):
            with self.subTest(field=field), self.assertRaisesRegex(HadithDenied, "^hadith_source_unavailable$"):
                self.registry().read(replace(self.locator, **{field: value}), context=CONTEXT)
        self.assertEqual(self.auth.calls, [])

    def test_exact_digest_order_and_notice_required(self):
        for item in (replace(self.input, raw_text=BODY + b"\n"),
                     replace(self.input, notice=b"other"),
                     replace(self.input, binding=replace(self.pin, coordinates=ROWS[::-1])),
                     replace(self.input, raw_text=bytearray(BODY))):
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.registry(item)

    def test_duplicate_identity_and_coordinates_rejected(self):
        with self.assertRaises(ValueError):
            self.registry(self.input, self.input)
        with self.assertRaises(ValueError):
            replace(self.pin, coordinates=(ROWS[0], ROWS[0]))

    def test_late_recheck_and_epoch_change(self):
        for flag in ("deny_late", "change_epoch"):
            for method in ("read", "cite_candidate"):
                auth = Authority()
                setattr(auth, flag, True)
                with self.subTest(flag=flag, method=method), self.assertRaises(HadithDenied):
                    getattr(self.registry(authority=auth), method)(self.locator, context=CONTEXT)

    def test_default_deny_and_wrong_context(self):
        with self.assertRaises(HadithDenied):
            HadithRegistry((self.input,)).read(self.locator, context=CONTEXT)
        with self.assertRaises(HadithDenied):
            self.registry().read(self.locator, context=replace(CONTEXT, subject_id="other"))
        with self.assertRaises(HadithDenied):
            self.registry().read(self.locator, context={})

    def test_malformed_coordinates_and_source_rejected(self):
        for value in ("", " ch-A", "A|B", "a\n", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                replace(self.locator, chapter=value)
        for body in (b"ch-A|9a|\nch-B|9a|neutral B\n",
                     b"ch-A|9a|\xff\nch-B|9a|neutral B\n",
                     b"ch-A|9a|neutral A\rch-B|9a|neutral B\n",
                     BODY.rstrip(b"\n")):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.registry(HadithInput(replace(self.pin, text_sha256=digest(body)), body, NOTICE))

    def test_unavailable_or_nonliteral_authority_fails_closed(self):
        for method in ("read", "cite_candidate"):
            for behavior in ("exception", "truthy", "bad_epoch"):
                class Bad(Authority):
                    def projection_epoch(self):
                        return None if behavior == "bad_epoch" else "ok"

                    def permits(self, **kwargs):
                        if behavior == "exception":
                            raise RuntimeError("unavailable")
                        return 1

                with self.subTest(method=method, behavior=behavior), self.assertRaises(HadithDenied):
                    getattr(self.registry(authority=Bad()), method)(self.locator, context=CONTEXT)

    def test_successor_version_is_explicit_and_preserves_unicode(self):
        raw = "ch-A|9a|placeholder e\u0301  \nch-B|9a|neutral B\n".encode()
        next_pin = replace(self.pin, version_ref="v2", text_sha256=digest(raw))
        next_locator = replace(self.locator, version_ref="v2", binding_digest=next_pin.digest)
        next_input = HadithInput(next_pin, raw, NOTICE)
        reg = self.registry(self.input, next_input)
        self.assertEqual(reg.read(next_locator, context=CONTEXT).text_bytes,
                         "placeholder e\u0301  ".encode())
        self.assertEqual(reg.read(self.locator, context=CONTEXT).text_bytes, b"neutral A  ")
        with self.assertRaises(HadithDenied):
            self.registry(next_input).read(self.locator, context=CONTEXT)

    def test_unicode_whitespace_only_record_and_blank_notice_rejected(self):
        body = "ch-A|9a|\u00a0\nch-B|9a|neutral B\n".encode()
        with self.assertRaises(ValueError):
            self.registry(HadithInput(replace(self.pin, text_sha256=digest(body)), body, NOTICE))
        notice = b"  \n"
        with self.assertRaises(ValueError):
            self.registry(HadithInput(replace(self.pin, notice_sha256=digest(notice)), BODY, notice))

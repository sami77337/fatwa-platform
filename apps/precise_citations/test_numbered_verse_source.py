"""Synthetic placeholders only: no Quran text or real source bundled."""

import unittest
from dataclasses import replace
from hashlib import sha256

from .numbered_verse_source import SourcePin, read_numbered_source

BODY = "1|1|placeholder A  \n1|2|placeholder \u0301B\n2|1|placeholder C\n".encode()
NOTICE = b"\n\n# fabricated notice\n# end of fabricated notice\n"
METADATA = b'<quran type="metadata" version="test"><suras><sura index="1" ayas="2" start="0"/><sura index="2" ayas="1" start="2"/></suras></quran>'


def pin(text=BODY + NOTICE, metadata=METADATA, notice=NOTICE):
    return SourcePin(
        "synthetic",
        "test-edition",
        "test-variant",
        "test",
        sha256(text).hexdigest(),
        sha256(metadata).hexdigest(),
        sha256(notice).hexdigest(),
        (2, 1),
    )


class NumberedVerseTests(unittest.TestCase):
    def test_exact_text_and_metadata_roundtrip_and_inclusive_range(self):
        corpus = read_numbered_source(BODY + NOTICE, METADATA, pin())
        self.assertEqual(corpus.raw_text, BODY + NOTICE)
        self.assertEqual(corpus.raw_metadata, METADATA)
        self.assertEqual(corpus.notice, NOTICE)
        result = corpus.range(1, 1, 2)
        self.assertEqual(result.pin, pin())
        self.assertEqual([(row.chapter, row.verse) for row in result.verses], [(1, 1), (1, 2)])
        self.assertEqual(result.verses[0].text_bytes, b"placeholder A  ")
        self.assertEqual(result.verses[1].text_bytes, "placeholder \u0301B".encode())
        self.assertEqual(corpus.range(2, 1, 1).verses[0].text_bytes, b"placeholder C")

    def test_source_and_metadata_pin_and_notice_must_match(self):
        for text, metadata, source in (
            (BODY + NOTICE + b"# extra\n", METADATA, pin()),
            (BODY + NOTICE, METADATA + b" ", pin()),
            (BODY + NOTICE, METADATA, replace(pin(), notice_sha256="0" * 64)),
            (BODY, METADATA, pin(BODY, notice=b"")),
            (
                BODY + b"\n\nno notice\n",
                METADATA,
                pin(BODY + b"\n\nno notice\n", notice=b"\n\nno notice\n"),
            ),
        ):
            with self.subTest(), self.assertRaises(ValueError):
                read_numbered_source(text, metadata, source)

    def test_repinning_complete_text_does_not_repin_altered_notice(self):
        altered = BODY + NOTICE.replace(b"fabricated notice", b"changed notice")
        original_pin = pin()
        changed_text_pin = replace(original_pin, text_sha256=sha256(altered).hexdigest())
        self.assertEqual(changed_text_pin.notice_sha256, original_pin.notice_sha256)
        with self.assertRaisesRegex(ValueError, "^invalid_pinned_notice$"):
            read_numbered_source(altered, METADATA, changed_text_pin)

    def test_explicit_source_pin_and_metadata_identity_remain_independent(self):
        with self.assertRaisesRegex(ValueError, "^explicit_source_pin_required$"):
            read_numbered_source(BODY + NOTICE, METADATA, None)
        altered_metadata = METADATA.replace(b'version="test"', b'version="different"')
        with self.assertRaisesRegex(ValueError, "^metadata_identity_mismatch$"):
            read_numbered_source(BODY + NOTICE, altered_metadata, pin(metadata=altered_metadata))
        for changes, reason in (
            ({"source_id": ""}, "invalid_source_identity"),
            ({"metadata_version": " "}, "invalid_source_identity"),
            ({"metadata_sha256": "not-a-digest"}, "invalid_source_digest"),
            ({"chapter_counts": (True, 1)}, "invalid_expected_chapter_counts"),
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaisesRegex(ValueError, "^" + reason + "$"),
            ):
                replace(pin(), **changes)

    def test_even_repinned_malformed_coordinates_or_encoding_are_rejected(self):
        for body in (
            BODY.replace(b"1|2|", b"1|1|"),
            BODY.replace(b"2|1|", b"2|2|"),
            BODY.replace(b"1|1|", b"01|1|"),
            BODY.replace(b"placeholder A  ", b""),
            BODY.replace(b"placeholder A  ", b"\xff"),
            BODY.replace(b"\n", b"\r\n"),
            b"\xef\xbb\xbf" + BODY,
            BODY + b"3|1|extra\n",
        ):
            with self.subTest(), self.assertRaises(ValueError):
                read_numbered_source(body + NOTICE, METADATA, pin(body + NOTICE))

    def test_whitespace_only_unicode_row_is_not_literal_content(self):
        for space in ("\u00a0", "\u2003", "\u202f"):
            body = BODY.replace(b"placeholder A  ", space.encode("utf-8"))
            with self.subTest(space=space), self.assertRaises(ValueError):
                read_numbered_source(body + NOTICE, METADATA, pin(body + NOTICE))

    def test_unicode_edge_space_is_preserved_when_literal_content_exists(self):
        literal = "\u00a0fabricated placeholder\u2003".encode("utf-8")
        body = BODY.replace(b"placeholder A  ", literal)
        corpus = read_numbered_source(body + NOTICE, METADATA, pin(body + NOTICE))
        self.assertEqual(corpus.range(1, 1, 1).verses[0].text_bytes, literal)
        self.assertEqual(corpus.raw_text, body + NOTICE)

    def test_even_repinned_incomplete_or_mismatching_metadata_rejected(self):
        for metadata in (
            METADATA.replace(b'index="2"', b'index="1"'),
            METADATA.replace(b'ayas="2"', b'ayas="1"'),
            METADATA.replace(b'start="2"', b'start="1"'),
            METADATA.replace(b'<sura index="2" ayas="1" start="2"/>', b""),
        ):
            with self.subTest(), self.assertRaises(ValueError):
                read_numbered_source(BODY + NOTICE, metadata, pin(metadata=metadata))

    def test_developer_range_limit_preserves_inclusive_bounds(self):
        body = b"".join(f"1|{n}|fabricated placeholder\n".encode() for n in range(1, 52))
        metadata = b'<quran type="metadata" version="test"><suras><sura index="1" ayas="51" start="0"/></suras></quran>'
        source = replace(pin(body + NOTICE, metadata), chapter_counts=(51,))
        corpus = read_numbered_source(body + NOTICE, metadata, source)
        self.assertEqual(len(corpus.range(1, 2, 51).verses), 50)
        with self.assertRaises(ValueError):
            corpus.range(1, 1, 51)

    def test_bad_or_cross_chapter_range_is_rejected(self):
        corpus = read_numbered_source(BODY + NOTICE, METADATA, pin())
        for args in ((1, 1, 3), (1, 2, 1), (0, 1, 1), (3, 1, 1), (1, 0, 1), (True, 1, 1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                corpus.range(*args)

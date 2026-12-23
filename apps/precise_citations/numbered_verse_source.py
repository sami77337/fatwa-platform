"""Developer-only exact numbered source reader; no routes or scholarly acceptance."""

import re
from dataclasses import dataclass, field
from hashlib import sha256
from xml.etree import ElementTree

MAX_RANGE = 50
MAX_TEXT_BYTES = 4 * 1024 * 1024
MAX_METADATA_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class SourcePin:
    source_id: str
    version: str
    variant: str
    metadata_version: str
    text_sha256: str
    metadata_sha256: str
    notice_sha256: str
    chapter_counts: tuple[int, ...]

    def __post_init__(self):
        for value in (self.source_id, self.version, self.variant, self.metadata_version):
            if type(value) is not str or not 1 <= len(value) <= 200 or not value.strip():
                raise ValueError("invalid_source_identity")
        for digest in (self.text_sha256, self.metadata_sha256, self.notice_sha256):
            if type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError("invalid_source_digest")
        counts = self.chapter_counts
        if (
            type(counts) is not tuple
            or not 1 <= len(counts) <= 114
            or any(type(n) is not int or not 1 <= n <= 300 for n in counts)
            or sum(counts) > 6236
        ):
            raise ValueError("invalid_expected_chapter_counts")


@dataclass(frozen=True, slots=True)
class NumberedVerse:
    chapter: int
    verse: int
    text_bytes: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class VerseRange:
    pin: SourcePin
    verses: tuple[NumberedVerse, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class NumberedSource:
    pin: SourcePin
    raw_text: bytes = field(repr=False)
    raw_metadata: bytes = field(repr=False)
    notice: bytes = field(repr=False)
    _verses: tuple[NumberedVerse, ...] = field(repr=False)

    @property
    def verse_count(self):
        return len(self._verses)

    def range(self, chapter: int, start: int, end: int) -> VerseRange:
        if (
            any(type(n) is not int for n in (chapter, start, end))
            or not 1 <= chapter <= len(self.pin.chapter_counts)
            or not 1 <= start <= end <= self.pin.chapter_counts[chapter - 1]
            or end - start + 1 > MAX_RANGE
        ):
            raise ValueError("invalid_single_chapter_range")
        offset = sum(self.pin.chapter_counts[: chapter - 1])
        return VerseRange(self.pin, self._verses[offset + start - 1 : offset + end])


def _verified_bytes(raw, digest, max_bytes):
    if (
        type(raw) is not bytes
        or not 1 <= len(raw) <= max_bytes
        or sha256(raw).hexdigest() != digest
    ):
        raise ValueError("source_pin_mismatch")
    try:
        decoded = raw.decode("utf-8", errors="strict")
    except UnicodeError:
        raise ValueError("invalid_source_encoding") from None
    if raw.startswith(b"\xef\xbb\xbf") or "\ufffd" in decoded or decoded.encode("utf-8") != raw:
        raise ValueError("invalid_source_encoding")


def _verify_metadata(metadata, pin):
    _verified_bytes(metadata, pin.metadata_sha256, MAX_METADATA_BYTES)
    try:
        root = ElementTree.fromstring(metadata)
    except ElementTree.ParseError:
        raise ValueError("invalid_metadata_xml") from None
    sections = root.findall("suras")
    if (
        root.tag != "quran"
        or root.get("type") != "metadata"
        or root.get("version") != pin.metadata_version
        or len(sections) != 1
    ):
        raise ValueError("metadata_identity_mismatch")
    chapters = list(sections[0])
    if len(chapters) != len(pin.chapter_counts):
        raise ValueError("metadata_chapter_coverage_mismatch")
    offset = 0
    for index, (chapter, count) in enumerate(zip(chapters, pin.chapter_counts), 1):
        if (
            chapter.tag != "sura"
            or chapter.get("index") != str(index)
            or chapter.get("ayas") != str(count)
            or chapter.get("start") != str(offset)
        ):
            raise ValueError("metadata_chapter_coordinate_mismatch")
        offset += count


def read_numbered_source(text: bytes, metadata: bytes, pin: SourcePin) -> NumberedSource:
    """Validate caller-pinned raw bytes and every coordinate; never rewrite text.

    The caller supplies the independent expected counts, identity and immutable
    digests. Validation is technical only, not an independent source attestation.
    """
    if type(pin) is not SourcePin:
        raise ValueError("explicit_source_pin_required")
    _verified_bytes(text, pin.text_sha256, MAX_TEXT_BYTES)
    _verify_metadata(metadata, pin)
    if b"\r" in text or not text.endswith(b"\n"):
        raise ValueError("invalid_numbered_line_endings")
    lines = text.split(b"\n")
    count = sum(pin.chapter_counts)
    notice_lines = lines[count:]
    notice = b"\n".join(notice_lines)
    if (
        len(notice_lines) < 4
        or notice_lines[:2] != [b"", b""]
        or notice_lines[-1] != b""
        or any(not line.startswith(b"#") for line in notice_lines[2:-1])
        or sha256(notice).hexdigest() != pin.notice_sha256
    ):
        raise ValueError("invalid_pinned_notice")
    verses = []
    for chapter, ayahs in enumerate(pin.chapter_counts, 1):
        for verse in range(1, ayahs + 1):
            prefix = f"{chapter}|{verse}|".encode("ascii")
            line = lines[len(verses)]
            literal = line[len(prefix) :]
            # Validate nonemptiness as Unicode while retaining exact original bytes.
            if not line.startswith(prefix) or not literal.decode("utf-8").strip():
                raise ValueError("numbered_coordinate_or_text_mismatch")
            verses.append(NumberedVerse(chapter, verse, literal))
    return NumberedSource(pin, text, metadata, notice, tuple(verses))

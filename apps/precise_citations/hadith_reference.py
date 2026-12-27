"""Developer-only typed exact hadith source reference; not a grading or rights engine."""

import re
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from json import dumps

from .numbered_verse_registry import AccessContext, SourceUseAuthority

MAX_EDITIONS = 4
MAX_ROWS = 50_000
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_RECORD_BYTES = 32 * 1024
MAX_NOTICE_BYTES = 64 * 1024
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _ref(value):
    return type(value) is str and _REF.fullmatch(value) is not None


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _digest(value):
    return sha256(value).hexdigest()


@dataclass(frozen=True, slots=True)
class HadithBinding:
    """Independent explicit pin of an edition's version, bytes and ordered inventory."""

    work_ref: str
    edition_ref: str
    version_ref: str
    text_sha256: str
    notice_sha256: str
    coordinates: tuple[tuple[str, str], ...] = field(repr=False)

    def __post_init__(self):
        if (
            not all(_ref(v) for v in (self.work_ref, self.edition_ref, self.version_ref))
            or not all(_sha(v) for v in (self.text_sha256, self.notice_sha256))
            or type(self.coordinates) is not tuple
            or not 1 <= len(self.coordinates) <= MAX_ROWS
            or any(type(pair) is not tuple or len(pair) != 2 or
                   not all(_ref(v) for v in pair) for pair in self.coordinates)
            or len(set(self.coordinates)) != len(self.coordinates)
        ):
            raise ValueError("invalid_hadith_binding")

    @property
    def digest(self):
        return _digest(dumps({"schema": "hadith-edition.dev.v1", "binding": asdict(self)},
                            ensure_ascii=True, separators=(",", ":"),
                            sort_keys=True).encode("ascii"))


@dataclass(frozen=True, slots=True)
class HadithInput:
    binding: HadithBinding
    raw_text: bytes = field(repr=False)
    notice: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class HadithLocator:
    """One exact edition/version binding and one chapter-local row ID, never fuzzy."""

    work_ref: str
    edition_ref: str
    version_ref: str
    binding_digest: str
    chapter: str
    hadith: str

    def __post_init__(self):
        if (
            not all(_ref(v) for v in (self.work_ref, self.edition_ref, self.version_ref,
                                      self.chapter, self.hadith))
            or not _sha(self.binding_digest)
        ):
            raise ValueError("invalid_hadith_locator")


class HadithDenied(ValueError):
    def __init__(self):
        super().__init__("hadith_source_unavailable")


@dataclass(frozen=True, slots=True)
class HadithRead:
    locator: HadithLocator
    text_bytes: bytes = field(repr=False)
    notice: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class HadithCitationCandidate:
    """Identifier only; no text, approval, grading or persistent citation."""

    locator: HadithLocator


def _valid_bytes(value, *, bound, digest):
    if (type(value) is not bytes or not 1 <= len(value) <= bound or
            _digest(value) != digest or b"\r" in value or b"\x00" in value):
        raise ValueError("invalid_hadith_bytes")
    try:
        if not value.decode("utf-8", errors="strict").strip():
            raise ValueError("invalid_hadith_bytes")
    except UnicodeError:
        raise ValueError("invalid_hadith_bytes") from None


def _parse(entry):
    binding = entry.binding
    _valid_bytes(entry.raw_text, bound=MAX_SOURCE_BYTES, digest=binding.text_sha256)
    _valid_bytes(entry.notice, bound=MAX_NOTICE_BYTES, digest=binding.notice_sha256)
    if not entry.raw_text.endswith(b"\n"):
        raise ValueError("invalid_hadith_records")
    rows = entry.raw_text[:-1].split(b"\n")
    if len(rows) != len(binding.coordinates):
        raise ValueError("invalid_hadith_records")
    texts = []
    for row, (chapter, hadith) in zip(rows, binding.coordinates, strict=True):
        prefix = f"{chapter}|{hadith}|".encode("ascii")
        if not row.startswith(prefix):
            raise ValueError("invalid_hadith_records")
        literal = row[len(prefix):]
        if len(literal) > MAX_RECORD_BYTES or not literal.decode("utf-8").strip():
            raise ValueError("invalid_hadith_records")
        texts.append(literal)
    return tuple(texts)


@dataclass(frozen=True, slots=True, init=False)
class HadithRegistry:
    """Immutable, trusted-local developer snapshot; no I/O, persistence, or routes."""

    _entries: tuple = field(repr=False)
    _authority: SourceUseAuthority | None = field(repr=False)

    def __init__(self, entries, *, authority=None):
        if type(entries) is not tuple or not 1 <= len(entries) <= MAX_EDITIONS:
            raise ValueError("invalid_hadith_registry")
        if authority is not None and not isinstance(authority, SourceUseAuthority):
            raise ValueError("invalid_hadith_authority")
        prepared = []
        identities = set()
        for entry in entries:
            if type(entry) is not HadithInput or type(entry.binding) is not HadithBinding:
                raise ValueError("invalid_hadith_entry")
            pin = entry.binding
            identity = (pin.work_ref, pin.edition_ref, pin.version_ref)
            if identity in identities:
                raise ValueError("duplicate_hadith_edition_version")
            identities.add(identity)
            prepared.append((entry, pin.digest, _parse(entry)))
        object.__setattr__(self, "_entries", tuple(prepared))
        object.__setattr__(self, "_authority", authority)

    def _resolve(self, locator):
        if type(locator) is not HadithLocator:
            raise HadithDenied()
        for entry, pin_digest, texts in self._entries:
            pin = entry.binding
            if (pin.work_ref, pin.edition_ref, pin.version_ref) != (
                locator.work_ref, locator.edition_ref, locator.version_ref
            ):
                continue
            if pin_digest != locator.binding_digest:
                raise HadithDenied()
            try:
                index = pin.coordinates.index((locator.chapter, locator.hadith))
            except ValueError:
                raise HadithDenied() from None
            return entry, texts[index]
        raise HadithDenied()

    def _epoch(self):
        try:
            epoch = self._authority.projection_epoch()
        except Exception:
            raise HadithDenied() from None
        if type(epoch) is not str or not 1 <= len(epoch) <= 131072:
            raise HadithDenied()
        return epoch

    def _permit(self, *, context, action, binding, locator, epoch):
        if self._epoch() != epoch:
            raise HadithDenied()
        try:
            permitted = self._authority.permits(
                context=context, action=action, binding=binding, locator=locator
            )
        except Exception:
            raise HadithDenied() from None
        if permitted is not True or self._epoch() != epoch:
            raise HadithDenied()

    def _project(self, locator, *, context, action):
        if type(context) is not AccessContext or self._authority is None:
            raise HadithDenied()
        entry, text = self._resolve(locator)
        epoch = self._epoch()
        self._permit(context=context, action=action, binding=entry.binding,
                     locator=locator, epoch=epoch)
        if action == "READ":
            result = HadithRead(locator, text, entry.notice)
        elif action == "CITE":
            result = HadithCitationCandidate(locator)
        else:
            raise HadithDenied()
        self._permit(context=context, action=action, binding=entry.binding,
                     locator=locator, epoch=epoch)
        return result

    def read(self, locator, *, context):
        return self._project(locator, context=context, action="READ")

    def cite_candidate(self, locator, *, context):
        return self._project(locator, context=context, action="CITE")

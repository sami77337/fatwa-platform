"""Developer-only exact-edition registry; no Django, I/O, publication or review grants.

Construction is a deliberate trusted-local caller operation. SourcePin validation
does not authenticate a source or establish its scholarly approval or use rights.
Only an independent current authority can allow the offline READ/CITE operations.
Neither operation persists a citation or authorizes EXPORT, AI or public use.
"""

import re
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from json import dumps

from .numbered_verse_source import (
    MAX_RANGE,
    NumberedSource,
    NumberedVerse,
    SourcePin,
    read_numbered_source,
)

MAX_EDITIONS = 16
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _reference(value):
    return type(value) is str and _REF.fullmatch(value) is not None


def _digest(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


@dataclass(frozen=True, slots=True)
class EditionBinding:
    """Explicit stable reference to one entire SourcePin, not a mutable title/path."""

    edition_ref: str
    pin: SourcePin

    def __post_init__(self):
        if not _reference(self.edition_ref) or type(self.pin) is not SourcePin:
            raise ValueError("invalid_numbered_edition")

    @property
    def digest(self):
        # Domain-separated, deterministic encoding includes the reference,
        # metadata identity, every complete digest and ordered chapter count.
        serialized = dumps(
            {"schema": "numbered-edition.dev.v1", "edition_ref": self.edition_ref,
             "pin": asdict(self.pin)},
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        return sha256(serialized).hexdigest()


@dataclass(frozen=True, slots=True)
class EditionInput:
    binding: EditionBinding
    raw_text: bytes = field(repr=False)
    raw_metadata: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class VerseLocator:
    """One edition digest, one chapter, inclusive exact coordinate range."""

    edition_ref: str
    edition_digest: str
    chapter: int
    start: int
    end: int

    def __post_init__(self):
        if (
            not _reference(self.edition_ref)
            or not _digest(self.edition_digest)
            or any(type(value) is not int for value in (self.chapter, self.start, self.end))
            or not 1 <= self.chapter <= 114
            or not 1 <= self.start <= self.end <= 300
            or self.end - self.start + 1 > MAX_RANGE
        ):
            raise ValueError("invalid_numbered_locator")


@dataclass(frozen=True, slots=True)
class AccessContext:
    """Caller-supplied trusted identity scope, never browser or producer claims."""

    provider_id: str
    subject_id: str
    role: str
    auth_epoch: str
    workflow_ref: str

    def __post_init__(self):
        if any(not _reference(value) for value in (
            self.provider_id, self.subject_id, self.role, self.auth_epoch, self.workflow_ref,
        )):
            raise ValueError("invalid_numbered_access_context")


class SourceUseAuthority(ABC):
    """Independent current exact-edition/range/use decision, default deny.

    This is an interface only. Implementers must establish actual authenticated
    identity, independent scientific/source review and rights decisions. Any
    grant, denial, revocation, expiry or identity change must change the
    projection epoch. No source content is passed to authority callbacks.
    """

    @abstractmethod
    def projection_epoch(self):
        raise NotImplementedError

    @abstractmethod
    def permits(self, *, context, action, binding, locator):
        """Return literal True for this independently authorized operation."""
        raise NotImplementedError


class RegistryDenied(ValueError):
    """Do not distinguish unavailable editions from unauthorized selections."""

    def __init__(self):
        super().__init__("numbered_source_unavailable")


@dataclass(frozen=True, slots=True)
class ReadProjection:
    binding: EditionBinding
    locator: VerseLocator
    verses: tuple[NumberedVerse, ...] = field(repr=False)
    notice: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class CitationCandidate:
    """Coordinate identity only; no text, approval or persisted association."""

    binding: EditionBinding
    locator: VerseLocator


@dataclass(frozen=True, slots=True, init=False)
class EditionRegistry:
    """Immutable developer snapshot of explicit, technically validated editions.

    No list/search/default edition is exposed. This is not a process security
    boundary against caller code; trusted local code owns originals and policy.
    """

    _entries: tuple[tuple[EditionBinding, NumberedSource], ...] = field(repr=False)
    authority: SourceUseAuthority | None = field(repr=False)

    def __init__(self, entries, *, authority=None):
        if type(entries) is not tuple or not 1 <= len(entries) <= MAX_EDITIONS:
            raise ValueError("invalid_numbered_registry")
        if authority is not None and not isinstance(authority, SourceUseAuthority):
            raise ValueError("invalid_numbered_authority")
        prepared, refs, identities = [], set(), set()
        for entry in entries:
            if type(entry) is not EditionInput or type(entry.binding) is not EditionBinding:
                raise ValueError("explicit_numbered_edition_required")
            binding, pin = entry.binding, entry.binding.pin
            identity = (pin.source_id, pin.version, pin.variant, pin.metadata_version)
            # One reference cannot resolve to different editions; one explicit
            # edition identity cannot alias or conflict inside a snapshot.
            if binding.edition_ref in refs or identity in identities:
                raise ValueError("duplicate_or_conflicting_numbered_edition")
            source = read_numbered_source(entry.raw_text, entry.raw_metadata, pin)
            prepared.append((binding, source))
            refs.add(binding.edition_ref)
            identities.add(identity)
        object.__setattr__(self, "_entries", tuple(prepared))
        object.__setattr__(self, "authority", authority)

    def _resolve(self, locator):
        if type(locator) is not VerseLocator:
            raise RegistryDenied()
        for binding, source in self._entries:
            if binding.edition_ref != locator.edition_ref:
                continue
            counts = binding.pin.chapter_counts
            if (
                binding.digest != locator.edition_digest
                or locator.chapter > len(counts)
                or locator.end > counts[locator.chapter - 1]
            ):
                raise RegistryDenied()
            return binding, source
        raise RegistryDenied()

    def _epoch(self):
        try:
            epoch = self.authority.projection_epoch()
        except Exception:
            raise RegistryDenied() from None
        if type(epoch) is not str or not 1 <= len(epoch) <= 131072:
            raise RegistryDenied()
        return epoch

    def _permit(self, *, context, action, binding, locator, epoch):
        if self._epoch() != epoch:
            raise RegistryDenied()
        try:
            allowed = self.authority.permits(
                context=context, action=action, binding=binding, locator=locator,
            )
        except Exception:
            raise RegistryDenied() from None
        if allowed is not True or self._epoch() != epoch:
            raise RegistryDenied()

    def _project(self, locator, *, context, action):
        if type(context) is not AccessContext or self.authority is None:
            raise RegistryDenied()
        binding, source = self._resolve(locator)
        epoch = self._epoch()
        self._permit(context=context, action=action, binding=binding, locator=locator, epoch=epoch)
        if action == "READ":
            exact = source.range(locator.chapter, locator.start, locator.end)
            result = ReadProjection(binding, locator, exact.verses, source.notice)
        elif action == "CITE":
            # A CITE decision permits only the exact candidate locator, not
            # display of source bytes or scholarly acceptance of the citation.
            result = CitationCandidate(binding, locator)
        else:
            raise RegistryDenied()
        self._permit(context=context, action=action, binding=binding, locator=locator, epoch=epoch)
        return result

    def read(self, locator, *, context):
        return self._project(locator, context=context, action="READ")

    def cite_candidate(self, locator, *, context):
        return self._project(locator, context=context, action="CITE")

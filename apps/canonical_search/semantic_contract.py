"""Offline ranker contract: opaque, source-pinned candidate IDs, not source bytes."""
import json
import re
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID

MAX_CANDIDATES = 160
MAX_RESULTS = 20
PROFILE = "semantic-candidate-dev-v1"
_HEX = re.compile(r"[a-f0-9]{64}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")


class ContractError(ValueError):
    """Fixed codes only; ranker internals are never returned."""


@dataclass(frozen=True)
class RankerPin:
    model_id: str
    model_sha256: str
    index_sha256: str
    source_manifest_sha256: str
    valid_until: datetime


@dataclass(frozen=True)
class Candidate:
    document_id: str
    generation_id: str
    source_pin_sha256: str


@dataclass(frozen=True)
class RankRequest:
    pin: RankerPin
    query: str
    candidates: tuple[Candidate, ...]
    limit: int

    @property
    def sha256(self):
        payload = asdict(self)
        payload["pin"]["valid_until"] = self.pin.valid_until.isoformat()
        payload["profile"] = PROFILE
        return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":")).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RankResponse:
    pin: RankerPin
    request_sha256: str
    document_ids: tuple[str, ...]


class LocalRanker(ABC):
    """Trusted, provisioned, offline adapter; no callback may search outside IDs.

    Embeddings must be keyed by exact (document, generation, source-pin hash).
    Index artifact/manifest verification belongs to the provisioned adapter.
    No network provider, global ANN, source-text fetch, logging or persistence
    is authorized by this interface. The service never accepts a client ranker.
    """

    @abstractmethod
    def projection_pin(self) -> RankerPin:
        """Pure atomic snapshot of loaded index/model/manifest/expiry."""

    @abstractmethod
    def rank(self, request: RankRequest) -> RankResponse:
        """Only rank the supplied handles, omitting unavailable indexed pins."""


def _hex(value):
    return type(value) is str and _HEX.fullmatch(value) is not None


def _uuid(value):
    if type(value) is not str or len(value) != 36:
        return False
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _utc(value):
    return type(value) is datetime and value.utcoffset() == timedelta(0)


def validate_pin(pin, *, now):
    if (
        type(pin) is not RankerPin
        or type(pin.model_id) is not str
        or _NAME.fullmatch(pin.model_id) is None
        or not all(_hex(value) for value in (
            pin.model_sha256, pin.index_sha256, pin.source_manifest_sha256
        ))
        or not _utc(pin.valid_until)
        or not _utc(now)
        or now >= pin.valid_until
    ):
        raise ContractError("semantic_ranker_pin_invalid_or_expired")


def make_request(*, pin, query, candidates, limit, now):
    validate_pin(pin, now=now)
    if (
        type(query) is not str or not 1 <= len(query) <= 120 or not query.strip()
        or any(unicodedata.category(c) in {"Cc", "Cs"} for c in query)
        or type(limit) is not int or not 1 <= limit <= MAX_RESULTS
        or type(candidates) is not tuple or len(candidates) > MAX_CANDIDATES
    ):
        raise ContractError("semantic_request_invalid_or_capacity")
    ids = set()
    for candidate in candidates:
        if (
            type(candidate) is not Candidate
            or not _uuid(candidate.document_id)
            or not _uuid(candidate.generation_id)
            or not _hex(candidate.source_pin_sha256)
            or candidate.document_id in ids
        ):
            raise ContractError("semantic_candidate_invalid")
        ids.add(candidate.document_id)
    # Stable ordering binds the authorized set; ranker output order is separate.
    return RankRequest(pin, query, tuple(sorted(candidates, key=lambda c: c.document_id)), limit)


def validate_response(request, response, *, now):
    validate_pin(request.pin, now=now)
    if (
        type(response) is not RankResponse
        or type(response.pin) is not RankerPin
        or response.pin != request.pin
        or type(response.request_sha256) is not str
        or response.request_sha256 != request.sha256
        or type(response.document_ids) is not tuple
        or len(response.document_ids) > request.limit
    ):
        raise ContractError("semantic_ranker_response_invalid")
    eligible = {row.document_id: row for row in request.candidates}
    seen = set()
    result = []
    for identifier in response.document_ids:
        if not _uuid(identifier) or identifier not in eligible or identifier in seen:
            raise ContractError("semantic_ranker_response_invalid")
        seen.add(identifier)
        result.append(eligible[identifier])
    return tuple(result)

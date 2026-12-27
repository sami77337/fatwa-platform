"""Bounded offline exact-handle cosine ranking; no corpus search or text retrieval."""
import hashlib
import json
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import MappingProxyType

from . import semantic_contract as contract

MANIFEST_SCHEMA = "semantic-source-manifest-v1"
INDEX_SCHEMA = "semantic-vector-index-v1"
MAX_MODEL_BYTES = 512 * 1024 * 1024
MAX_INDEX_BYTES = 32 * 1024 * 1024
MAX_SOURCE_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_INDEX_ROWS = 4096
MAX_DIMENSION = 1024
UNIT_TOLERANCE = 1e-5
_HANDLE_KEYS = frozenset({"document_id", "generation_id", "source_pin_sha256"})


class RankerError(ValueError):
    """Fixed denial codes, never artifact contents, model output, or query text."""


@dataclass(frozen=True)
class EncoderPin:
    model_id: str
    model_sha256: str
    generation_sha256: str
    dimension: int


class LocalQueryEncoder(ABC):
    """Trusted offline implementation of the exact query embedding generation.

    The factory receives already hash-verified local model bytes. Its generation
    SHA must pin the executed model/preprocessing/tokenizer profile, not a mutable
    provider tag. It must verify that profile independently. The interface does
    not sandbox installed Python code and authorizes no network calls, telemetry,
    persistence, additional model download or text/source lookup.
    """

    @classmethod
    @abstractmethod
    def from_verified_artifact(cls, artifact: bytes, expected: EncoderPin):
        """Load the exact verified model artifact, or fail closed."""

    @abstractmethod
    def projection_pin(self) -> EncoderPin:
        """Pure atomic identity of the loaded model and embedding generation."""

    @abstractmethod
    def embed_query(self, query: str) -> tuple[float, ...]:
        """Return a finite normalized query vector for the exact loaded profile."""


def _now():
    return datetime.now(timezone.utc)


def _artifact(data, expected_sha256, capacity):
    if (
        type(data) is not bytes or not 1 <= len(data) <= capacity
        or hashlib.sha256(data).hexdigest() != expected_sha256
    ):
        raise RankerError("semantic_artifact_invalid_or_capacity")


def _duplicate_free(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RankerError("semantic_artifact_schema_invalid")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise RankerError("semantic_artifact_schema_invalid")


def _decode(data):
    try:
        return json.loads(
            data.decode("utf-8"), object_pairs_hook=_duplicate_free,
            parse_constant=_invalid_constant,
        )
    except (ValueError, UnicodeError, RecursionError):
        raise RankerError("semantic_artifact_schema_invalid") from None


def _object(value, keys):
    if type(value) is not dict or value.keys() != keys:
        raise RankerError("semantic_artifact_schema_invalid")


def _handle(row, *, vector=False):
    _object(row, _HANDLE_KEYS | ({"vector"} if vector else set()))
    candidate = contract.Candidate(row["document_id"], row["generation_id"], row["source_pin_sha256"])
    if (
        not contract._uuid(candidate.document_id)
        or not contract._uuid(candidate.generation_id)
        or not contract._hex(candidate.source_pin_sha256)
    ):
        raise RankerError("semantic_index_handle_invalid")
    return candidate


def _vector(value, dimension):
    if type(value) not in {list, tuple} or len(value) != dimension:
        raise RankerError("semantic_vector_invalid")
    values = []
    for item in value:
        if type(item) not in {int, float}:
            raise RankerError("semantic_vector_invalid")
        try:
            number = float(item)
        except (OverflowError, ValueError):
            raise RankerError("semantic_vector_invalid") from None
        if not math.isfinite(number) or abs(number) > 1 + UNIT_TOLERANCE:
            raise RankerError("semantic_vector_invalid")
        values.append(number)
    squared_norm = math.fsum(number * number for number in values)
    if abs(squared_norm - 1) > UNIT_TOLERANCE:
        raise RankerError("semantic_vector_not_normalized")
    # Correct only bounded float-rounding drift, never silently normalize an
    # arbitrary supplied magnitude. Both index and query use the same rule.
    norm = math.sqrt(squared_norm)
    return tuple(number / norm for number in values)


def _entries(manifest):
    _object(manifest, {"schema", "entries"})
    if (
        manifest["schema"] != MANIFEST_SCHEMA or type(manifest["entries"]) is not list
        or len(manifest["entries"]) > MAX_INDEX_ROWS
    ):
        raise RankerError("semantic_manifest_invalid_or_capacity")
    handles = set()
    ids = set()
    for row in manifest["entries"]:
        handle = _handle(row)
        if handle.document_id in ids:
            raise RankerError("semantic_manifest_duplicate_document")
        ids.add(handle.document_id)
        handles.add(handle)
    return handles


def _index(index, expected_pin, expected_handles):
    _object(index, {
        "schema", "model_id", "model_sha256", "encoder_generation_sha256",
        "source_manifest_sha256", "dimension", "rows",
    })
    dimension = index["dimension"]
    if (
        index["schema"] != INDEX_SCHEMA
        or index["model_id"] != expected_pin.model_id
        or index["model_sha256"] != expected_pin.model_sha256
        or index["source_manifest_sha256"] != expected_pin.source_manifest_sha256
        or not contract._hex(index["encoder_generation_sha256"])
        or type(dimension) is not int or not 1 <= dimension <= MAX_DIMENSION
        or type(index["rows"]) is not list or len(index["rows"]) > MAX_INDEX_ROWS
        or len(index["rows"]) != len(expected_handles)
    ):
        raise RankerError("semantic_index_pin_invalid_or_capacity")
    vectors = {}
    for row in index["rows"]:
        handle = _handle(row, vector=True)
        if handle not in expected_handles or handle in vectors:
            raise RankerError("semantic_index_manifest_mismatch")
        vectors[handle] = _vector(row["vector"], dimension)
    if vectors.keys() != expected_handles:
        raise RankerError("semantic_index_manifest_mismatch")
    return EncoderPin(
        expected_pin.model_id, expected_pin.model_sha256,
        index["encoder_generation_sha256"], dimension,
    ), MappingProxyType(vectors)


@dataclass(frozen=True, init=False)
class PinnedVectorRanker(contract.LocalRanker):
    """Provision through load only; immutable, verified in-memory vector table."""

    _pin: contract.RankerPin
    _encoder_pin: EncoderPin
    _encoder: LocalQueryEncoder = field(repr=False, compare=False)
    _vectors: MappingProxyType = field(repr=False, compare=False)

    @classmethod
    def load(
        cls, *, expected_pin, model_artifact, index_artifact,
        source_manifest_artifact, encoder_type,
    ):
        """Verify exact independently provided hashes before parsing/loading.

        Inputs are explicitly supplied local byte artifacts, not paths, URLs,
        or ORM objects. This loader does not acquire or generate a corpus.
        """
        contract.validate_pin(expected_pin, now=_now())
        _artifact(model_artifact, expected_pin.model_sha256, MAX_MODEL_BYTES)
        _artifact(index_artifact, expected_pin.index_sha256, MAX_INDEX_BYTES)
        _artifact(source_manifest_artifact, expected_pin.source_manifest_sha256,
                  MAX_SOURCE_MANIFEST_BYTES)
        handles = _entries(_decode(source_manifest_artifact))
        encoder_pin, vectors = _index(_decode(index_artifact), expected_pin, handles)
        if not isinstance(encoder_type, type) or not issubclass(encoder_type, LocalQueryEncoder):
            raise RankerError("semantic_encoder_unconfigured")
        try:
            encoder = encoder_type.from_verified_artifact(model_artifact, encoder_pin)
        except Exception:
            raise RankerError("semantic_encoder_unavailable") from None
        if not isinstance(encoder, LocalQueryEncoder):
            raise RankerError("semantic_encoder_unconfigured")
        result = object.__new__(cls)
        object.__setattr__(result, "_pin", expected_pin)
        object.__setattr__(result, "_encoder_pin", encoder_pin)
        object.__setattr__(result, "_encoder", encoder)
        object.__setattr__(result, "_vectors", vectors)
        result.projection_pin()
        return result

    def projection_pin(self):
        contract.validate_pin(self._pin, now=_now())
        try:
            actual = self._encoder.projection_pin()
        except Exception:
            raise RankerError("semantic_encoder_unavailable") from None
        if type(actual) is not EncoderPin or actual != self._encoder_pin:
            raise RankerError("semantic_encoder_pin_changed")
        # A slow local snapshot cannot extend the configured validity window.
        contract.validate_pin(self._pin, now=_now())
        return self._pin

    def rank(self, request):
        pin = self.projection_pin()
        if (
            type(request) is not contract.RankRequest
            or type(request.pin) is not contract.RankerPin or request.pin != pin
        ):
            raise RankerError("semantic_request_pin_mismatch")
        canonical = contract.make_request(
            pin=pin, query=request.query, candidates=request.candidates,
            limit=request.limit, now=_now(),
        )
        if canonical != request:
            raise RankerError("semantic_request_not_canonical")

        # No global search, scan, ANN, fallback, or DB read: only the explicit
        # authorized candidate tuple is visited. Unknown/stale handles omit.
        eligible = []
        for candidate in request.candidates:
            vector = self._vectors.get(candidate)
            if vector is not None:
                eligible.append((candidate.document_id, vector))

        if eligible:
            try:
                raw = self._encoder.embed_query(request.query)
            except Exception:
                raise RankerError("semantic_encoder_unavailable") from None
            query_vector = _vector(raw, self._encoder_pin.dimension)
            scored = [
                (math.fsum(a * b for a, b in zip(query_vector, vector, strict=True)), identifier)
                for identifier, vector in eligible
            ]
            # Stable ID ascending on exactly equal computed scores; never
            # consult an unrequested candidate, nor return scores or text.
            ordered = sorted(scored, key=lambda entry: (-entry[0], entry[1]))
            ids = tuple(identifier for _, identifier in ordered[:request.limit])
        else:
            ids = ()
        self.projection_pin()
        return contract.RankResponse(pin, request.sha256, ids)

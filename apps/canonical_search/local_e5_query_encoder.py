"""Exact offline multilingual-E5-small query encoder; no download or corpus access."""
import hashlib
import json
import unicodedata
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import ClassVar

from .local_semantic_ranker import EncoderPin, LocalQueryEncoder, RankerError

MODEL_ID = "intfloat/multilingual-e5-small"
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
MODEL_BYTES = 470268510
MODEL_SHA256 = "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665"
TOKENIZER_BYTES = 17082730
TOKENIZER_SHA256 = "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"
DIMENSION = 384
_RUNTIME = (("numpy", "2.3.5"), ("onnxruntime", "1.23.2"), ("tokenizers", "0.22.2"))
_INPUTS = {"input_ids", "attention_mask", "token_type_ids"}
_TRUNCATION = {"max_length": 512, "stride": 0, "strategy": "longest_first", "direction": "right"}
_PADDING = {
    "length": None, "pad_to_multiple_of": None, "pad_id": 1, "pad_token": "<pad>",
    "pad_type_id": 0, "direction": "right",
}


def encoder_pin():
    """Identity of the specific executable embedding profile, not model ID alone."""
    profile = {
        "schema": "e5-small-local-embedding-v1", "model": MODEL_ID, "revision": REVISION,
        "model_sha256": MODEL_SHA256, "tokenizer_sha256": TOKENIZER_SHA256,
        "dimension": DIMENSION, "runtime": _RUNTIME, "max_tokens": 512,
        "truncation": _TRUNCATION, "padding": _PADDING,
        "query_prefix": "query: ", "passage_prefix": "passage: ",
        "pooling": "attention-mask-mean+l2", "input_dtype": "int64",
        "output": "last_hidden_state", "provider": "CPUExecutionProvider",
        "execution": "ORT_SEQUENTIAL", "deterministic_compute": True,
        "intra_op_threads": 4, "inter_op_threads": 1,
    }
    generation = hashlib.sha256(
        json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return EncoderPin(MODEL_ID, MODEL_SHA256, generation, DIMENSION)


def _verify(raw, size, digest):
    if type(raw) is not bytes or len(raw) != size or hashlib.sha256(raw).hexdigest() != digest:
        raise RankerError("e5_artifact_pin_mismatch")


def configured_encoder(tokenizer_artifact):
    """Return a trusted factory class binding exact verified local tokenizer bytes."""
    _verify(tokenizer_artifact, TOKENIZER_BYTES, TOKENIZER_SHA256)

    class BoundE5SmallQueryEncoder(E5SmallQueryEncoder):
        _tokenizer_artifact = tokenizer_artifact

    return BoundE5SmallQueryEncoder


@dataclass(frozen=True, init=False)
class E5SmallQueryEncoder(LocalQueryEncoder):
    """Only the explicit verified tokenizer factory may load this model."""

    _tokenizer_artifact: ClassVar[bytes | None] = None
    _tokenizer: object = field(repr=False, compare=False)
    _session: object = field(repr=False, compare=False)
    _np: object = field(repr=False, compare=False)
    _ort: object = field(repr=False, compare=False)
    _pin: EncoderPin

    @classmethod
    def from_verified_artifact(cls, artifact, expected):
        if type(expected) is not EncoderPin or expected != encoder_pin():
            raise RankerError("e5_encoder_generation_mismatch")
        _verify(artifact, MODEL_BYTES, MODEL_SHA256)
        _verify(cls._tokenizer_artifact, TOKENIZER_BYTES, TOKENIZER_SHA256)
        try:
            if any(version(name) != pinned for name, pinned in _RUNTIME):
                raise RankerError("e5_runtime_pin_mismatch")
            import numpy as np
            import onnxruntime as ort
            from tokenizers import Tokenizer

            tok = Tokenizer.from_str(cls._tokenizer_artifact.decode("utf-8"))
            if tok.token_to_id("<pad>") != 1:
                raise RankerError("e5_tokenizer_profile_mismatch")
            tok.enable_truncation(max_length=512, stride=0, strategy="longest_first", direction="right")
            tok.enable_padding(pad_id=1, pad_token="<pad>", pad_type_id=0, direction="right")
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 4
            opts.inter_op_num_threads = 1
            opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            opts.use_deterministic_compute = True
            sess = ort.InferenceSession(
                artifact, sess_options=opts, providers=["CPUExecutionProvider"],
            )
            result = object.__new__(cls)
            object.__setattr__(result, "_tokenizer", tok)
            object.__setattr__(result, "_session", sess)
            object.__setattr__(result, "_np", np)
            object.__setattr__(result, "_ort", ort)
            object.__setattr__(result, "_pin", expected)
            result.projection_pin()
            return result
        except RankerError:
            raise
        except Exception:
            raise RankerError("e5_offline_runtime_unavailable") from None

    def projection_pin(self):
        """Check exact fixed generation and live tokenizer/provider configuration."""
        try:
            sess, tok = self._session, self._tokenizer
            inputs, outputs = sess.get_inputs(), sess.get_outputs()
            opts = sess.get_session_options()
            if (
                self._pin != encoder_pin()
                or sess.get_providers() != ["CPUExecutionProvider"]
                or {item.name for item in inputs} != _INPUTS
                or len(inputs) != 3
                or any(item.type != "tensor(int64)" or len(item.shape) != 2 for item in inputs)
                or len(outputs) != 1
                or outputs[0].name != "last_hidden_state"
                or outputs[0].type != "tensor(float)"
                or len(outputs[0].shape) != 3 or outputs[0].shape[-1] != DIMENSION
                or tok.truncation != _TRUNCATION or tok.padding != _PADDING
                or opts.intra_op_num_threads != 4 or opts.inter_op_num_threads != 1
                or opts.execution_mode != self._ort.ExecutionMode.ORT_SEQUENTIAL
                or opts.use_deterministic_compute is not True
            ):
                raise RankerError("e5_encoder_generation_mismatch")
        except RankerError:
            raise
        except Exception:
            raise RankerError("e5_offline_runtime_unavailable") from None
        return self._pin

    def embed_query(self, query):
        if type(query) is not str or not 1 <= len(query) <= 120:
            raise RankerError("e5_query_invalid")
        return self._embed(query, "query: ")

    def _embed(self, text, prefix):
        """Single-item embedding; private passage path for neutral fixture only."""
        if (
            type(text) is not str or not 1 <= len(text) <= 1000 or not text.strip()
            or prefix not in {"query: ", "passage: "}
            or any(unicodedata.category(c) in {"Cc", "Cs"} for c in text)
        ):
            raise RankerError("e5_query_invalid")
        self.projection_pin()
        np = self._np
        try:
            encoded = self._tokenizer.encode(prefix + text)
            ids = np.array([encoded.ids], dtype=np.int64)
            mask = np.array([encoded.attention_mask], dtype=np.int64)
            if (
                ids.ndim != 2 or ids.shape != mask.shape or not 1 <= ids.shape[1] <= 512
                or not np.isin(mask, [0, 1]).all() or not mask.any()
            ):
                raise RankerError("e5_vector_invalid")
            hidden = self._session.run(
                ["last_hidden_state"],
                {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)},
            )[0]
            if (
                hidden.shape != (1, ids.shape[1], DIMENSION)
                or hidden.dtype != np.float32 or not np.isfinite(hidden).all()
            ):
                raise RankerError("e5_vector_invalid")
            weights = mask[:, :, None]
            pooled = (hidden * weights).sum(1) / weights.sum(1)
            norm = np.linalg.norm(pooled, axis=1, keepdims=True)
            if not np.isfinite(norm).all() or not (norm > 0).all():
                raise RankerError("e5_vector_invalid")
            result = pooled / norm
            if not np.isfinite(result).all() or not np.allclose(
                np.linalg.norm(result, axis=1), 1, atol=1e-6, rtol=0
            ):
                raise RankerError("e5_vector_invalid")
            vector = tuple(map(float, result[0]))
        except RankerError:
            raise
        except Exception:
            raise RankerError("e5_offline_runtime_unavailable") from None
        self.projection_pin()
        return vector

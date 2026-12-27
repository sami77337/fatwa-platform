"""Neutral offline vector fixtures; no real model or user corpus."""
import hashlib
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import UUID

from . import local_semantic_ranker as local
from . import semantic_contract as contract


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def candidate(i):
    return contract.Candidate(str(UUID(int=i)), str(UUID(int=100)), format(i, "064x"))


def identity(candidate):
    return {
        "document_id": candidate.document_id,
        "generation_id": candidate.generation_id,
        "source_pin_sha256": candidate.source_pin_sha256,
    }


class FixtureEncoder(local.LocalQueryEncoder):
    """Artificial 3-axis query embedding; it is not an evaluated language model."""

    loaded = None

    @classmethod
    def from_verified_artifact(cls, artifact, expected):
        assert artifact == b"neutral-fixture-encoder-v1"
        encoder = cls()
        encoder.pin = expected
        encoder.calls = []
        encoder.override = None
        cls.loaded = encoder
        return encoder

    def projection_pin(self):
        return self.pin

    def embed_query(self, query):
        self.calls.append(query)
        return self.override() if self.override else (1.0, 0.0, 0.0)


class PinnedVectorRankerTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 1, 1, tzinfo=timezone.utc)
        clock = patch.object(local, "_now", return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        FixtureEncoder.loaded = None
        self.model = b"neutral-fixture-encoder-v1"
        self.handles = tuple(candidate(i) for i in range(1, 6))
        self.manifest = {
            "schema": local.MANIFEST_SCHEMA,
            "entries": [identity(row) for row in self.handles],
        }
        self.index = {
            "schema": local.INDEX_SCHEMA,
            "model_id": "synthetic-fixture-v1",
            "model_sha256": sha(self.model),
            "encoder_generation_sha256": "8" * 64,
            "source_manifest_sha256": sha(canonical(self.manifest)),
            "dimension": 3,
            "rows": [
                {**identity(row), "vector": vector}
                for row, vector in zip(
                    self.handles,
                    ([1, 0, 0], [0, 1, 0], [1, 0, 0], [-1, 0, 0], [1, 0, 0]),
                )
            ],
        }

    def artifacts(self, *, manifest=None, index=None):
        manifest = canonical(self.manifest) if manifest is None else manifest
        index = canonical(self.index) if index is None else index
        pin = contract.RankerPin(
            self.index["model_id"], sha(self.model), sha(index), sha(manifest),
            self.now + timedelta(minutes=30),
        )
        return dict(
            expected_pin=pin, model_artifact=self.model, index_artifact=index,
            source_manifest_artifact=manifest, encoder_type=FixtureEncoder,
        )

    def load(self, **kwargs):
        return local.PinnedVectorRanker.load(**dict(self.artifacts(), **kwargs))

    def request(self, ranker, *, candidates=None, limit=3):
        return contract.make_request(
            pin=ranker.projection_pin(), query="neutral astronomy query",
            candidates=self.handles[:4] if candidates is None else candidates,
            limit=limit, now=self.now,
        )

    def test_exact_subset_cosine_ranking_stable_ties_no_global_candidates(self):
        ranker = self.load()
        self.assertIsInstance(ranker, contract.LocalRanker)
        request = self.request(ranker, candidates=tuple(reversed(self.handles[:4])))
        response = ranker.rank(request)
        self.assertEqual(response.document_ids, tuple(
            self.handles[i].document_id for i in (0, 2, 1)
        ))
        self.assertEqual(response.request_sha256, request.sha256)
        self.assertEqual(contract.validate_response(request, response, now=self.now),
                         (self.handles[0], self.handles[2], self.handles[1]))
        self.assertEqual(FixtureEncoder.loaded.calls, [request.query])
        self.assertEqual(ranker.rank(request), response)

    def test_rank_accesses_only_explicit_candidate_handles_never_scans_index(self):
        ranker = self.load()
        saved = ranker._vectors
        lookups = []

        class NoScan:
            def get(self, handle):
                lookups.append(handle)
                return saved.get(handle)

            def __iter__(self):
                raise AssertionError("global vector scan")

            def items(self):
                raise AssertionError("global vector scan")

            def values(self):
                raise AssertionError("global vector scan")

        # Only a test seam; the concrete loaded mapping is otherwise immutable.
        object.__setattr__(ranker, "_vectors", NoScan())
        request = self.request(ranker, candidates=(self.handles[1], candidate(99)))
        self.assertEqual(ranker.rank(request).document_ids, (self.handles[1].document_id,))
        self.assertEqual(lookups, list(request.candidates))

    def test_loaded_encoder_must_match_exact_index_generation(self):
        class WrongGeneration(FixtureEncoder):
            @classmethod
            def from_verified_artifact(cls, artifact, expected):
                result = super().from_verified_artifact(artifact, expected)
                result.pin = replace(expected, generation_sha256="f" * 64)
                return result

        with self.assertRaisesRegex(local.RankerError, "semantic_encoder_pin_changed"):
            self.load(encoder_type=WrongGeneration)

    def test_unknown_generation_source_pin_and_unknown_id_are_omitted(self):
        ranker = self.load()
        requested = (
            replace(self.handles[0], generation_id=str(UUID(int=999))),
            replace(self.handles[1], source_pin_sha256="e" * 64),
            candidate(99),
            self.handles[2],
        )
        self.assertEqual(ranker.rank(self.request(ranker, candidates=requested)).document_ids,
                         (self.handles[2].document_id,))
        request = self.request(ranker, candidates=requested[:3])
        before = len(FixtureEncoder.loaded.calls)
        self.assertEqual(ranker.rank(request).document_ids, ())
        self.assertEqual(len(FixtureEncoder.loaded.calls), before)

    def test_all_artifact_byte_tampering_is_rejected_before_encoder_load(self):
        for key in ("model_artifact", "index_artifact", "source_manifest_artifact"):
            args = self.artifacts()
            args[key] += b" "
            with self.subTest(key=key), self.assertRaises(local.RankerError):
                local.PinnedVectorRanker.load(**args)
            self.assertIsNone(FixtureEncoder.loaded)

    def test_pin_exact_linkage_even_with_recomputed_artifact_hash(self):
        for key in ("model_id", "model_sha256", "source_manifest_sha256", "encoder_generation_sha256"):
            altered = dict(self.index, **{key: "wrong"})
            with self.subTest(key=key), self.assertRaises(local.RankerError):
                local.PinnedVectorRanker.load(**self.artifacts(index=canonical(altered)))

    def test_duplicate_ids_and_missing_or_extra_rows_are_rejected(self):
        entries = self.manifest["entries"]
        for rows in (self.index["rows"][:-1], self.index["rows"] + [self.index["rows"][0]],
                     [{**self.index["rows"][0], **identity(candidate(99))}, *self.index["rows"][1:]]):
            altered = dict(self.index, rows=rows)
            with self.assertRaises(local.RankerError):
                local.PinnedVectorRanker.load(**self.artifacts(index=canonical(altered)))
        manifest = canonical(dict(self.manifest, entries=[*entries, entries[0]]))
        index = canonical(dict(self.index, source_manifest_sha256=sha(manifest)))
        with self.assertRaises(local.RankerError):
            local.PinnedVectorRanker.load(**self.artifacts(manifest=manifest, index=index))

    def test_invalid_vectors_are_rejected(self):
        for vector in ([0, 0, 0], [3, 0, 0], [True, 0, 0], [1, 0], [1, 0, 0, 0],
                       [float("inf"), 0, 0], [float("nan"), 0, 0], [10**500, 0, 0],
                       ["1", 0, 0]):
            rows = [{**self.index["rows"][0], "vector": vector}, *self.index["rows"][1:]]
            with self.subTest(vector=str(vector)[:80]), self.assertRaises(local.RankerError):
                local.PinnedVectorRanker.load(**self.artifacts(index=canonical(dict(self.index, rows=rows))))

    def test_strict_json_schema_and_duplicate_keys(self):
        for raw in (
            canonical(self.index)[:-1] + b',"dimension":3}',
            canonical(dict(self.index, unexpected="no")),
            b'{"schema":"wrong"}',
            b'\xff',
        ):
            with self.assertRaises(local.RankerError):
                local.PinnedVectorRanker.load(**self.artifacts(index=raw))

    def test_artifact_capacity_and_dimension_bounds(self):
        with patch.object(local, "MAX_INDEX_ROWS", 4), self.assertRaises(local.RankerError):
            self.load()
        with patch.object(local, "MAX_INDEX_BYTES", 10), self.assertRaises(local.RankerError):
            self.load()
        with patch.object(local, "MAX_MODEL_BYTES", 10), self.assertRaises(local.RankerError):
            self.load()
        for value in (0, True, local.MAX_DIMENSION + 1):
            with self.assertRaises(local.RankerError):
                local.PinnedVectorRanker.load(**self.artifacts(
                    index=canonical(dict(self.index, dimension=value))
                ))

    def test_expired_and_wrong_request_pin_fail_closed(self):
        args = self.artifacts()
        pin = args["expected_pin"]
        with self.assertRaises((local.RankerError, contract.ContractError)):
            self.load(expected_pin=replace(pin, valid_until=self.now))
        ranker = self.load()
        req = self.request(ranker)
        with self.assertRaises(local.RankerError):
            ranker.rank(replace(req, pin=replace(pin, model_sha256="d" * 64)))
        self.clock.return_value = pin.valid_until
        with self.assertRaises((local.RankerError, contract.ContractError)):
            ranker.rank(req)

    def test_forged_request_and_bad_query_embedding_are_rejected(self):
        ranker = self.load()
        req = self.request(ranker)
        for bad in (replace(req, limit=0), replace(req, candidates=req.candidates * 2),
                    replace(req, candidates=tuple(reversed(req.candidates)))):
            with self.assertRaises((local.RankerError, contract.ContractError)):
                ranker.rank(bad)
        for vector in ((0, 0, 0), (1, 0), (float("nan"), 0, 0), (False, 1, 0)):
            FixtureEncoder.loaded.override = lambda: vector
            with self.assertRaises(local.RankerError):
                ranker.rank(req)

    def test_encoder_generation_rollover_during_embedding_denies_entire_response(self):
        ranker = self.load()
        req = self.request(ranker)
        def change():
            FixtureEncoder.loaded.pin = replace(FixtureEncoder.loaded.pin, generation_sha256="b"*64)
            return (1, 0, 0)
        FixtureEncoder.loaded.override = change
        with self.assertRaises(local.RankerError):
            ranker.rank(req)

    def test_expiry_during_embedding_denies_response(self):
        ranker = self.load()
        req = self.request(ranker)
        def expire():
            self.clock.return_value = req.pin.valid_until
            return (1, 0, 0)
        FixtureEncoder.loaded.override = expire
        with self.assertRaises((local.RankerError, contract.ContractError)):
            ranker.rank(req)


if __name__ == "__main__":
    unittest.main()

"""Tests for the fixed offline E5 query generation and optional real neutral run."""
import os
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

from . import local_e5_query_encoder as e5
from .local_semantic_ranker import RankerError


class E5QueryPinTests(unittest.TestCase):
    def test_exact_profile_pin_and_artifact_identities(self):
        pin = e5.encoder_pin()
        self.assertEqual(pin.dimension, 384)
        self.assertEqual(pin.model_sha256, "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665")
        self.assertEqual(len(pin.generation_sha256), 64)
        self.assertEqual(e5.TOKENIZER_SHA256, "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39")

    def test_missing_or_tampered_tokenizer_and_model_fail_before_runtime_import(self):
        with self.assertRaises(RankerError):
            e5.configured_encoder(b"not a verified tokenizer")
        with self.assertRaises(RankerError):
            e5.E5SmallQueryEncoder.from_verified_artifact(b"not verified model", e5.encoder_pin())
        with self.assertRaises(RankerError):
            e5.E5SmallQueryEncoder.from_verified_artifact(
                b"wrong generation", replace(e5.encoder_pin(), generation_sha256="0"*64)
            )


@unittest.skipUnless(
    os.environ.get("FATWA_E5_TEST_ARTIFACTS") and os.environ.get("FATWA_E5_TEST_NEUTRAL_FIXTURE"),
    "exact local artifact and frozen synthetic fixture paths not supplied",
)
class RealE5NeutralTests(unittest.TestCase):
    def test_exact_real_model_and_neutral_candidate_ranker(self):
        from datetime import datetime, timedelta, timezone
        from hashlib import sha256
        import gc
        import json
        import math
        from uuid import UUID

        from tools.dev.semantic_eval import fixture_from_bytes
        from . import local_semantic_ranker as local
        from . import semantic_contract as contract

        artifact_dir = Path(os.environ["FATWA_E5_TEST_ARTIFACTS"])
        fixture = fixture_from_bytes(
            Path(os.environ["FATWA_E5_TEST_NEUTRAL_FIXTURE"]).read_bytes(),
            "52cd16ddacd197125ae546d16741316ba9683e02eae8c8a1a9c0a2a9c12718fa",
            synthetic_only=True,
        )
        model = (artifact_dir / "model.onnx").read_bytes()
        encoder_type = e5.configured_encoder((artifact_dir / "tokenizer.json").read_bytes())
        pin = e5.encoder_pin()
        encoder = encoder_type.from_verified_artifact(model, pin)
        self.assertEqual(encoder.projection_pin(), pin)
        repeated = encoder.embed_query(fixture["queries"][0]["text"])
        self.assertEqual(repeated, encoder.embed_query(fixture["queries"][0]["text"]))
        self.assertEqual(len(repeated), 384)
        self.assertAlmostEqual(math.fsum(v*v for v in repeated), 1.0, places=6)
        with self.assertRaises(FrozenInstanceError):
            encoder._session = None
        with self.assertRaises(RankerError):
            encoder.embed_query("x" * 121)
        encoder._tokenizer.enable_truncation(max_length=511)
        with self.assertRaisesRegex(RankerError, "e5_encoder_generation_mismatch"):
            encoder.embed_query("neutral query")
        encoder._tokenizer.enable_truncation(max_length=512)
        self.assertEqual(encoder.embed_query(fixture["queries"][0]["text"]), repeated)
        handles = {}
        entries, rows = [], []
        for i, (name, text) in enumerate(fixture["docs"].items(), 1):
            handle = contract.Candidate(str(UUID(int=i)), str(UUID(int=100)),
                                        sha256(text.encode()).hexdigest())
            entry = {
                "document_id": handle.document_id, "generation_id": handle.generation_id,
                "source_pin_sha256": handle.source_pin_sha256,
            }
            handles[name] = handle
            entries.append(entry)
            # Private passage helper used only for this frozen fabricated fixture.
            rows.append({**entry, "vector": encoder._embed(text, "passage: ")})
        del encoder
        gc.collect()
        def pack(value):
            return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        manifest = pack({"schema": local.MANIFEST_SCHEMA, "entries": entries})
        index = pack({
            "schema": local.INDEX_SCHEMA, "model_id": pin.model_id,
            "model_sha256": pin.model_sha256,
            "encoder_generation_sha256": pin.generation_sha256,
            "source_manifest_sha256": sha256(manifest).hexdigest(),
            "dimension": pin.dimension, "rows": rows,
        })
        ranker_pin = contract.RankerPin(
            pin.model_id, pin.model_sha256, sha256(index).hexdigest(),
            sha256(manifest).hexdigest(), datetime.now(timezone.utc) + timedelta(hours=1),
        )
        ranker = local.PinnedVectorRanker.load(
            expected_pin=ranker_pin, model_artifact=model, index_artifact=index,
            source_manifest_artifact=manifest, encoder_type=encoder_type,
        )
        hits1 = hits5 = positives = no_answer_candidates = 0
        for q in fixture["queries"]:
            request = contract.make_request(
                pin=ranker_pin, query=q["text"], candidates=tuple(handles.values()),
                limit=5, now=datetime.now(timezone.utc),
            )
            result = ranker.rank(request)
            contract.validate_response(request, result, now=datetime.now(timezone.utc))
            if q["gold"]:
                positives += 1
                expected = handles[q["gold"][0]].document_id
                hits1 += result.document_ids[0] == expected
                hits5 += expected in result.document_ids
            else:
                no_answer_candidates += bool(result.document_ids)
        print(f"REAL_E5_NEUTRAL positives={positives} H@1={hits1} H@5={hits5} "
              f"no_answer_with_candidates={no_answer_candidates} generation={pin.generation_sha256}")
        # Previously frozen experiment's observed fixture retrieval; not a real-corpus criterion.
        self.assertEqual((positives, hits1, hits5, no_answer_candidates), (10, 9, 10, 2))

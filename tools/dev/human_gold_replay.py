"""Offline exact-pool rank execution after frozen gold preflight; no authorization."""
import json
from hashlib import sha256

from apps.canonical_search import local_semantic_ranker as local
from apps.canonical_search import semantic_contract as contract

from .human_gold_intake import (
    IntakeError, decode, manifest_fields, require, validate_judgements,
)


def execute(*, manifest_raw, gold_raw, expected_manifest_sha256,
            expected_gold_sha256, expected_provenance, query_bytes,
            source_manifest_raw, expected_pin, ranker):
    """Return ranked-run-v2 bytes, only after validating all pinned inputs.

    The caller supplies the authorized, independently frozen artifacts and
    provisioned concrete offline ranker. The function neither reads source
    text nor acquires rights, authenticity, human identity, acceptance or time
    attestation. Never pass private queries into an untrusted encoder.
    """
    manifest = decode(manifest_raw, expected_manifest_sha256)
    gold = decode(gold_raw, expected_gold_sha256)
    document_ids, query_pins = manifest_fields(manifest)
    validate_judgements(
        gold, document_ids, query_pins, expected_manifest_sha256, expected_provenance,
    )

    require(type(query_bytes) is dict and query_bytes.keys() == query_pins.keys(),
            "query_bytes_coverage_invalid")
    require(type(ranker) is local.PinnedVectorRanker, "offline_ranker_required")
    try:
        contract.validate_pin(expected_pin, now=local._now())
        require(ranker.projection_pin() == expected_pin, "ranker_pin_changed")
        # A ranker's normal omission of unknown/stale handles is not suitable
        # for fixed-pool evaluation: verify the complete tuple first, including
        # documents that would be below the top-20 return limit.
        local._artifact(source_manifest_raw, expected_pin.source_manifest_sha256,
                        local.MAX_SOURCE_MANIFEST_BYTES)
        indexed = local._entries(local._decode(source_manifest_raw))
        handles = tuple(contract.Candidate(**row) for row in manifest["documents"])
        require(set(handles) <= indexed, "evaluation_source_pin_not_indexed")

        limit = min(contract.MAX_RESULTS, len(handles))
        requests = []
        for identifier, query_sha in query_pins.items():
            raw = query_bytes[identifier]
            require(type(raw) is bytes and 1 <= len(raw) <= 4 * 120
                    and sha256(raw).hexdigest() == query_sha, "query_bytes_pin_invalid")
            query = raw.decode("utf-8", errors="strict")
            requests.append((identifier, query_sha, contract.make_request(
                pin=expected_pin, query=query, candidates=handles,
                limit=limit, now=local._now(),
            )))
        # Finish all artifact and query validation before any encoder call.
        results = []
        for identifier, query_sha, request in requests:
            require(ranker.projection_pin() == expected_pin, "ranker_pin_changed")
            response = ranker.rank(request)
            ranked = contract.validate_response(request, response, now=local._now())
            require(len(ranked) == limit, "evaluation_rank_pool_incomplete")
            results.append({
                "id": identifier, "query_sha256": query_sha,
                "document_ids": [row.document_id for row in ranked],
            })
        require(ranker.projection_pin() == expected_pin, "ranker_pin_changed")
    except (local.RankerError, contract.ContractError, UnicodeError):
        raise IntakeError("offline_replay_rejected") from None

    # The separate evaluator requires an independently recorded hash of these
    # bytes. A v2 rank run binds the checked gold without conferring acceptance.
    return json.dumps({
        "schema": "human-gold-ranked-run-v2",
        "gold_sha256": expected_gold_sha256,
        "source_manifest_sha256": expected_pin.source_manifest_sha256,
        "manifest_sha256": expected_manifest_sha256,
        "model_sha256": expected_pin.model_sha256,
        "index_sha256": expected_pin.index_sha256,
        "rankings": results,
    }, sort_keys=True, separators=(",", ":")).encode("utf-8")

"""Offline, metadata-only evaluation intake; never authenticates provenance."""

import argparse
import json
import math
import re
from hashlib import sha256
from pathlib import Path
from uuid import UUID

MAX_BYTES = 2 * 1024 * 1024
MAX_DOCUMENTS = 160
MAX_QUERIES = 64
MAX_RANKED = 20
PROVENANCE = {"SYNTHETIC_FIXTURE", "OWNER_PROVIDED_HUMAN_JUDGEMENTS"}
HEX = re.compile(r"[0-9a-f]{64}\Z")
REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")


class IntakeError(ValueError):
    """Fixed errors only, without judgment or source contents."""


def require(condition, code):
    if not condition:
        raise IntakeError(code)


def is_digest(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def is_ref(value):
    return type(value) is str and REF.fullmatch(value) is not None


def is_uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except ValueError:
        return False


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def reject_constant(_):
    raise IntakeError("nonfinite_json_constant")


def decode(raw, expected):
    require(
        type(raw) is bytes and 1 <= len(raw) <= MAX_BYTES and is_digest(expected)
        and sha256(raw).hexdigest() == expected,
        "artifact_hash_or_bound_invalid",
    )
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=strict_object,
                          parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise IntakeError("invalid_json") from None


def obj(value, fields):
    require(type(value) is dict and set(value) == set(fields), "schema_invalid")


def manifest_fields(manifest):
    obj(manifest, ("schema", "documents", "queries"))
    require(manifest["schema"] == "human-gold-manifest-v1", "schema_invalid")
    docs, queries = manifest["documents"], manifest["queries"]
    require(type(docs) is list and 1 <= len(docs) <= MAX_DOCUMENTS,
            "documents_bound_invalid")
    require(type(queries) is list and 1 <= len(queries) <= MAX_QUERIES,
            "queries_bound_invalid")
    ids, query_pins = set(), {}
    for row in docs:
        obj(row, ("document_id", "generation_id", "source_pin_sha256"))
        identifier = row["document_id"]
        require(is_uuid(identifier) and is_uuid(row["generation_id"])
                and is_digest(row["source_pin_sha256"]) and identifier not in ids,
                "document_pin_invalid")
        ids.add(identifier)
    for row in queries:
        obj(row, ("id", "query_sha256"))
        require(is_ref(row["id"]) and is_digest(row["query_sha256"])
                and row["id"] not in query_pins
                and row["query_sha256"] not in query_pins.values(), "query_pin_invalid")
        query_pins[row["id"]] = row["query_sha256"]
    return ids, query_pins


def query_rows(rows, query_pins, value_field):
    require(type(rows) is list and len(rows) == len(query_pins), "query_coverage_invalid")
    result = {}
    for row in rows:
        obj(row, ("id", "query_sha256", value_field))
        identifier = row["id"]
        require(is_ref(identifier) and identifier in query_pins and identifier not in result
                and row["query_sha256"] == query_pins[identifier], "query_pin_invalid")
        result[identifier] = row[value_field]
    return result


def validate_judgements(gold, ids, queries, manifest_sha256, expected_provenance):
    """Shared strict pre-run and scoring gate, not a human-identity proof."""
    require(type(expected_provenance) is str and expected_provenance in PROVENANCE,
            "explicit_expected_pins_required")
    obj(gold, ("schema", "provenance", "manifest_sha256", "author_ref", "reviewer_ref",
               "judgements"))
    require(gold["schema"] == "human-gold-judgements-v1"
            and gold["provenance"] == expected_provenance
            and gold["manifest_sha256"] == manifest_sha256
            and is_ref(gold["author_ref"]) and is_ref(gold["reviewer_ref"])
            and gold["author_ref"] != gold["reviewer_ref"], "judgement_provenance_invalid")
    labels = query_rows(gold["judgements"], queries, "labels")
    for labeled in labels.values():
        require(type(labeled) is dict and set(labeled) == ids
                and all(type(v) is str and v in {"RELEVANT", "NOT_RELEVANT"}
                        for v in labeled.values()), "complete_binary_labels_required")
    require(any("RELEVANT" in labeled.values() for labeled in labels.values()),
            "at_least_one_positive_query_required")
    return labels


def evaluate(manifest_raw, gold_raw, run_raw, *, expected_sha256, expected_provenance):
    """Validate externally pinned artifacts, score only fully judged eligible sets.

    The supplied provenance, reviewer, and model/index digests remain assertions.
    No signature or identity is authenticated, no source bytes are fetched,
    and no actual relevance, rights, or model quality acceptance is conferred.
    """
    require(type(expected_sha256) is tuple and len(expected_sha256) == 3
            and type(expected_provenance) is str and expected_provenance in PROVENANCE,
            "explicit_expected_pins_required")
    manifest, gold, run = [
        decode(raw, pin) for raw, pin in zip(
            (manifest_raw, gold_raw, run_raw), expected_sha256
        )
    ]
    ids, queries = manifest_fields(manifest)
    labels = validate_judgements(
        gold, ids, queries, expected_sha256[0], expected_provenance,
    )
    require(type(run) is dict, "schema_invalid")
    fields = ("schema", "manifest_sha256", "model_sha256", "index_sha256", "rankings")
    replay = run.get("schema") == "human-gold-ranked-run-v2"
    if replay:
        obj(run, fields + ("gold_sha256", "source_manifest_sha256"))
        require(run["gold_sha256"] == expected_sha256[1]
                and is_digest(run["source_manifest_sha256"]), "rank_run_gold_pin_invalid")
    else:
        obj(run, fields)
        require(run["schema"] == "human-gold-ranked-run-v1", "rank_run_pin_invalid")
    require(run["manifest_sha256"] == expected_sha256[0]
            and is_digest(run["model_sha256"]) and is_digest(run["index_sha256"]),
            "rank_run_pin_invalid")
    rankings = query_rows(run["rankings"], queries, "document_ids")
    precision, recall, reciprocal, ndcg = [], [], [], []
    no_relevant, empty = 0, 0
    for identifier in queries:
        labeled, ranked = labels[identifier], rankings[identifier]
        require(type(ranked) is list and len(ranked) <= MAX_RANKED
                and all(is_uuid(v) and v in ids for v in ranked)
                and len(set(ranked)) == len(ranked), "rank_ids_invalid")
        if replay:
            require(len(ranked) == min(MAX_RANKED, len(ids)), "replay_rank_pool_incomplete")
        relevant = {d for d in ids if labeled[d] == "RELEVANT"}
        if not relevant:
            no_relevant += 1
            empty += int(not ranked)
            continue
        top = ranked[:5]
        hits = [i for i, document in enumerate(top, 1) if document in relevant]
        precision.append(len(hits) / 5)
        recall.append(len(hits) / len(relevant))
        reciprocal.append(1 / hits[0] if hits else 0)
        ideal = sum(1/math.log2(i+1) for i in range(1, min(5, len(relevant))+1))
        ndcg.append(sum(1/math.log2(i+1) for i in hits) / ideal)
    require(bool(precision), "at_least_one_positive_query_required")
    def mean(values):
        return sum(values) / len(values)

    return {
        "status": "STRUCTURE_VALIDATED_PROVENANCE_UNVERIFIED",
        "provenance_assertion": expected_provenance,
        "artifact_sha256": list(expected_sha256),
        "model_sha256": run["model_sha256"],
        "index_sha256": run["index_sha256"],
        "rank_run_schema": run["schema"],
        "gold_hash_bound": replay,
        "source_manifest_sha256": run.get("source_manifest_sha256"),
        "human_provenance_verified": False,
        "scientific_acceptance": False,
        "source_rights_verified": False,
        "promotion_performed": False,
        "metrics": {
            "positive_queries": len(precision),
            "mean_precision_at_5_fixed": mean(precision),
            "mean_recall_at_5": mean(recall),
            "mean_reciprocal_rank_at_5": mean(reciprocal),
            "mean_ndcg_at_5": mean(ndcg),
            "no_relevant_queries": no_relevant,
            "no_relevant_queries_empty_candidates": empty,
        },
    }


def read_bounded(path):
    with Path(path).open("rb") as source:
        return source.read(MAX_BYTES + 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "gold", "run"):
        parser.add_argument("--" + name, required=True)
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--provenance", choices=sorted(PROVENANCE), required=True)
    args = parser.parse_args()
    try:
        result = evaluate(*(read_bounded(getattr(args, n)) for n in ("manifest", "gold", "run")),
                          expected_sha256=tuple(getattr(args, n+"_sha256")
                                                for n in ("manifest", "gold", "run")),
                          expected_provenance=args.provenance)
    except (IntakeError, OSError):
        parser.exit(2, "intake rejected\n")
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()

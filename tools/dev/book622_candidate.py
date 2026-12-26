"""Standalone merge of independently verified Book622 structural/title exports.

This is NOT the historical owner ZIP adapter, archive, edition, or approval.
Only local exports are read; upstream hashes are declarations supplied by the
caller, not reverified upstream files. Never use the output as a historical pin.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from tools.fiqh_import.owner_r1 import FIQH_BOOK_IDS, INTRODUCTION_IDS

UPSTREAM_DB_SHA256 = "67a2eaf08503814df654459a734fca7df3901d8e0f050259e8828df0cb5ba1ec"
UPSTREAM_TITLE_SHA256 = "0e40043a8981cfca1c733e6cf6a5f6e9d9bc0e40912f931218a6577dd3d04096"
MAX_INPUT_BYTES = 16 * 1024 * 1024
STRUCTURE_FIELDS = frozenset(
    {
        "source_row_id",
        "parent_source_row_id",
        "source_page_id",
        "printed_part",
        "printed_page",
        "source_page_number",
        "source_order",
        "sibling_order",
        "depth",
        "title_text",
    }
)
TITLE_FIELDS = frozenset({"source_row_id", "lucene_title_key", "title"})


class CandidateError(ValueError):
    """A candidate cannot be constructed from invalid or incomplete evidence."""


@dataclass(frozen=True)
class Shape:
    count: int
    roots: tuple[int, ...]
    depth_counts: dict[int, int]


HISTORICAL_SHAPE = Shape(
    11397,
    tuple(sorted(map(int, FIQH_BOOK_IDS | INTRODUCTION_IDS))),
    {1: 32, 2: 475, 3: 10673, 4: 215, 5: 2},
)


def _digest(raw):
    return sha256(raw).hexdigest()


def _encode(value):
    return (
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        + "\n"
    ).encode("utf-8")


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CandidateError("duplicate JSON field")
        result[key] = value
    return result


def _rows(raw, fields, count):
    if not isinstance(raw, bytes) or not (0 < len(raw) <= MAX_INPUT_BYTES):
        raise CandidateError("input type or size")
    try:
        lines = raw.decode("utf-8-sig").split("\n")
        if lines[-1] == "":
            lines.pop()
        if len(lines) != count:
            raise CandidateError("input row count")
        rows = [json.loads(line, object_pairs_hook=_pairs) for line in lines]
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise CandidateError("invalid UTF-8 JSONL") from exc
    if any(not isinstance(row, dict) or set(row) != fields for row in rows):
        raise CandidateError("unexpected row fields")
    return rows


def _positive(value):
    return type(value) is int and value > 0


def _literal(value):
    if not isinstance(value, str) or not value.strip():
        raise CandidateError("missing literal text")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise CandidateError("invalid literal Unicode") from exc
    return value


def _assert_pin(raw, expected):
    if not isinstance(raw, bytes) or _digest(raw) != expected:
        raise CandidateError("input byte identity mismatch")


def merge_candidate(
    structure_raw: bytes,
    title_raw: bytes,
    *,
    structure_sha256: str,
    title_map_sha256: str,
    upstream_db_sha256: str,
    upstream_title_sha256: str,
    shape: Shape = HISTORICAL_SHAPE,
) -> dict[str, bytes]:
    """Return separate deterministic artifacts after full identity/graph checks.

    Custom shapes are for pure tests only; the command line always requires the
    11,397-heading historical structural aggregate. No archive is minted.
    """
    if (upstream_db_sha256, upstream_title_sha256) != (UPSTREAM_DB_SHA256, UPSTREAM_TITLE_SHA256):
        raise CandidateError("unexpected declared upstream source identity")
    _assert_pin(structure_raw, structure_sha256)
    _assert_pin(title_raw, title_map_sha256)
    structure = _rows(structure_raw, STRUCTURE_FIELDS, shape.count)
    titles = _rows(title_raw, TITLE_FIELDS, shape.count)
    title_by_id = {}
    for row in titles:
        identity = row["source_row_id"]
        if (
            not _positive(identity)
            or identity > shape.count
            or identity in title_by_id
            or row["lucene_title_key"] != f"622-{identity}"
        ):
            raise CandidateError("incomplete or ambiguous original title key")
        _literal(row["title"])
        title_by_id[identity] = row
    if set(title_by_id) != set(range(1, shape.count + 1)):
        raise CandidateError("incomplete original title map")

    by_id = {}
    child_counts = Counter()
    roots = []
    depths = Counter()
    paths = {}
    for ordinal, row in enumerate(structure, 1):
        identity, parent = row["source_row_id"], row["parent_source_row_id"]
        if (
            type(identity) is not int
            or identity != ordinal
            or type(row["source_order"]) is not int
            or row["source_order"] != ordinal
            or row["title_text"] is not None
        ):
            raise CandidateError("structural identity, order or title mismatch")
        if (
            not _positive(row["source_page_id"])
            or not _positive(row["printed_page"])
            or (row["source_page_number"] is not None and not _positive(row["source_page_number"]))
        ):
            raise CandidateError("invalid source/printed page")
        _literal(row["printed_part"])
        if parent is None:
            roots.append(identity)
            path = (identity,)
        else:
            if not _positive(parent) or parent not in by_id:
                raise CandidateError("orphan, cycle or non-parent-first order")
            path = (*paths[parent], identity)
        child_counts[parent] += 1
        if (
            type(row["depth"]) is not int
            or row["depth"] != len(path)
            or type(row["sibling_order"]) is not int
            or row["sibling_order"] != child_counts[parent]
        ):
            raise CandidateError("depth or sibling order differs from source-ID order")
        if len(path) > max(shape.depth_counts):
            raise CandidateError("unexpected depth")
        paths[identity] = path
        depths[len(path)] += 1
        by_id[identity] = row
    if tuple(roots) != shape.roots or dict(depths) != shape.depth_counts:
        raise CandidateError("historical structural aggregate mismatch")
    output = []
    for identity, row in by_id.items():
        title = title_by_id[identity]
        path = paths[identity]
        output.append(
            {
                **row,
                "source_book_id": 622,
                "source_id": title["lucene_title_key"],
                "title_text": title["title"],
                "title_origin": "direct_lucene",
                "source_entry_number": None,
                "children_count": child_counts[identity],
                "is_leaf": not child_counts[identity],
                "path_ids": list(path),
                "path_titles": [title_by_id[node]["title"] for node in path],
            }
        )
    artifacts = {
        "reconstructed-candidate.jsonl": b"".join(_encode(row) for row in output),
        "original-id-title-map.jsonl": b"".join(_encode(title_by_id[i]) for i in by_id),
    }
    report = {
        "schema": "book622-reconstructed-candidate-report.v1",
        "status": "RECONSTRUCTED_CANDIDATE",
        "row_count": len(by_id),
        "root_count": len(roots),
        "root_ids": roots,
        "depth_counts": depths,
        "original_title_key_matches": len(title_by_id),
        "source_order_status": "derived_from_increasing_source_id",
        "source_entry_number_status": "NOT_SUPPLIED_ALL_NULL",
        "source_page_number_null_count": sum(x["source_page_number"] is None for x in structure),
        "historical_archive_verified": False,
        "historical_member_bytes_verified": False,
        "owner_acceptance": "NOT_RUN",
        "database_import": "NOT_RUN",
        "upstream_identity_status": "CALLER_DECLARED_PIN_MATCH_NOT_RECHECKED_HERE",
    }
    artifacts["candidate-report.json"] = _encode(report)
    manifest = {
        "schema": "book622-reconstructed-candidate-manifest.v1",
        "status": "RECONSTRUCTED_CANDIDATE",
        "book_id": 622,
        "edition_status": "REVIEW_REQUIRED_NOT_HISTORICAL_OWNER_EDITION",
        "historical_archive_verified": False,
        "historical_member_bytes_verified": False,
        "upstream_identity_status": report["upstream_identity_status"],
        "declared_upstream_db_sha256": upstream_db_sha256,
        "declared_upstream_title_zip_sha256": upstream_title_sha256,
        "observed_structure_sha256": structure_sha256,
        "observed_original_title_map_sha256": title_map_sha256,
        "artifacts": {
            name: {"sha256": _digest(raw), "bytes": len(raw)} for name, raw in artifacts.items()
        },
    }
    artifacts["candidate-manifest.json"] = _encode(manifest)
    return artifacts


def _read(path: Path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise CandidateError("input too large")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--structure", type=Path, required=True)
    parser.add_argument("--title-map", type=Path, required=True)
    parser.add_argument("--structure-sha256", required=True)
    parser.add_argument("--title-map-sha256", required=True)
    parser.add_argument("--upstream-db-sha256", required=True)
    parser.add_argument("--upstream-title-sha256", required=True)
    parser.add_argument("--output-directory", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        artifacts = merge_candidate(
            _read(args.structure),
            _read(args.title_map),
            structure_sha256=args.structure_sha256,
            title_map_sha256=args.title_map_sha256,
            upstream_db_sha256=args.upstream_db_sha256,
            upstream_title_sha256=args.upstream_title_sha256,
        )
        # Fixed names, entirely new directory; no existing evidence is overwritten.
        args.output_directory.mkdir(exist_ok=False)
        for name, raw in artifacts.items():
            (args.output_directory / name).write_bytes(raw)
    except (OSError, CandidateError) as exc:
        parser.exit(1, f"candidate reconstruction failed: {exc}\n")
    print("RECONSTRUCTED_CANDIDATE; no historical archive or owner approval verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

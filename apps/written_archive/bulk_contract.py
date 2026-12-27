"""Bounded validation of supplied partition lineage; parent bytes are not verified."""
from hashlib import sha256
from copy import deepcopy

from apps.upload_security.contract import MAX_BYTES, MAX_FILES
from tools.written_fatwa_preview.partitioner import LINEAGE_SCHEMA, _part_id
from . import contract

_FIELDS = {
    "schema", "parent_sha256", "parent_manifest_sha256", "parent_batch_id",
    "ordered_record_ids", "part_count", "parts", "status", "scanner_clearance",
    "scientific_approval", "publication_authorized", "source_rights_verified",
}
_PART_FIELDS = {"part_number", "batch_id", "sha256", "manifest_sha256", "size",
                "record_ids", "sources", "assets"}


def _require(value):
    contract.require(value, "archive_partition_invalid")


def _hash(value):
    _require(type(value) is str and contract.HEX.fullmatch(value))


def _ids(value):
    _require(type(value) is list and 1 <= len(value) <= contract.MAX_RECORDS)
    return [contract.identifier(item) for item in value]


def validate_envelope(parts, lineage):
    _require(type(parts) is tuple and 1 <= len(parts) <= contract.MAX_BATCHES)
    _require(type(lineage) is dict and set(lineage) == _FIELDS)
    _require(lineage["schema"] == LINEAGE_SCHEMA
             and lineage["status"] == "PARTITIONED_REQUIRES_NATIVE_SCAN_AND_REVIEW")
    for field in ("scanner_clearance", "scientific_approval", "publication_authorized", "source_rights_verified"):
        _require(lineage[field] is False)
    _hash(lineage["parent_sha256"])
    _hash(lineage["parent_manifest_sha256"])
    contract.identifier(lineage["parent_batch_id"])
    ids = _ids(lineage["ordered_record_ids"])
    _require(type(lineage["part_count"]) is int and lineage["part_count"] == len(parts)
             and type(lineage["parts"]) is list and len(lineage["parts"]) == len(parts))
    actual_ids, manifests = [], {}
    for index, (raw, line) in enumerate(zip(parts, lineage["parts"], strict=True), 1):
        _require(type(raw) is bytes and 1 <= len(raw) <= MAX_BYTES
                 and type(line) is dict and set(line) == _PART_FIELDS)
        _require(type(line["part_number"]) is int and line["part_number"] == index
                 and line["batch_id"] == _part_id(lineage["parent_sha256"], index)
                 and line["batch_id"] != lineage["parent_batch_id"]
                 and type(line["size"]) is int and line["size"] == len(raw))
        _hash(line["sha256"])
        _hash(line["manifest_sha256"])
        _require(line["sha256"] == sha256(raw).hexdigest())
        actual_ids.extend(_ids(line["record_ids"]))
        for kind in ("sources", "assets"):
            members = line[kind]
            _require(type(members) is list and len(members) <= MAX_FILES-2)
            seen = set()
            for member in members:
                _require(type(member) is dict and set(member) == {"id", "sha256"})
                mid = contract.identifier(member["id"])
                _hash(member["sha256"])
                _require(mid not in seen)
                seen.add(mid)
                key = (kind, mid)
                _require(manifests.setdefault(key, member["sha256"]) == member["sha256"])
        _require(len(line["sources"]) + len(line["assets"]) <= MAX_FILES-2)
    _require(ids == actual_ids and len(set(ids)) == len(ids))
    return deepcopy(lineage)


def validate_previews(lineage, previews):
    _require(len(previews) == len(lineage["parts"]))
    metadata = {}
    for line, preview in zip(lineage["parts"], previews, strict=True):
        _require(preview["package_sha256"] == line["sha256"]
                 and preview["manifest_sha256"] == line["manifest_sha256"]
                 and preview["batch_id"] == line["batch_id"]
                 and [r["id"] for r in preview["records"]] == line["record_ids"])
        for kind in ("sources", "assets"):
            _require([{"id": m["id"], "sha256": m["sha256"]} for m in preview[kind]] == line[kind])
            for member in preview[kind]:
                key = (kind, member["id"])
                _require(metadata.setdefault(key, member) == member)

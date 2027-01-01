"""Bind exact supplied scientific-reference JSON to a normalized fatwa archive.

Offline structural matching only: no source discovery, proof of scholarly
accuracy, rights, scanner clearance, historical authorship, or publication.
"""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import io
import json
from pathlib import Path
import zipfile

from apps.written_archive import contract
from .archive_word import ArchiveError, _require
from .bundle import MAX_ZIP, _id, _json, _link, _list, _members, _original_name, _read, _shape, _text, read_bundle
from .prepare_partition import _write_private_files
from .transfer import _read as read_file

SCHEMA = "written-fatwa-scientific-companion.v1"
MAX_COMPANION_BYTES = 2 * 1024 * 1024
MAX_REFERENCES = 3000


@dataclass(frozen=True)
class MergedCompanion:
    raw: bytes
    review: list
    receipt: dict


def _pin(raw, expected, limit):
    _require(type(raw) is bytes and 1 <= len(raw) <= limit
             and type(expected) is str and contract.HEX.fullmatch(expected) is not None
             and sha256(raw).hexdigest() == expected, "companion_input_pin_mismatch")


def _match(record, quote):
    """Count overlapping literal matches across exact original text blocks."""
    result = None
    for block in record["question"] + record["answer"]:
        if block["type"] != "text":
            continue
        text = block["text"]
        offset = text.find(quote)
        if offset < 0:
            continue
        if result is not None or text.find(quote, offset + 1) >= 0:
            return None, "AMBIGUOUS_LITERAL_QUOTE"
        result = (block["id"], offset, offset + len(quote), quote)
    return (result, None) if result is not None else (None, "LITERAL_QUOTE_NOT_FOUND")


def merge(*, parent, expected_parent_sha256, companion, expected_companion_sha256,
          companion_name="scientific-references.json"):
    """Bind the exact JSON input and preserve the original ZIP's member bytes."""
    _pin(parent, expected_parent_sha256, MAX_ZIP)
    _pin(companion, expected_companion_sha256, MAX_COMPANION_BYTES)
    _original_name(companion_name)
    original = read_bundle(parent)
    supplied = _shape(_json(companion), "schema fatwas", "scientific_companion")
    _require(supplied["schema"] == SCHEMA, "scientific_companion_schema")
    source_id = "R-" + expected_companion_sha256
    source_path = "sources/" + source_id + ".json"
    _require(not any(s["sha256"] == expected_companion_sha256 or s["id"] == source_id
                     or s["path"].casefold() == source_path.casefold()
                     for s in original["sources"]), "companion_source_already_present")
    with zipfile.ZipFile(io.BytesIO(parent)) as archive:
        members = _members(archive)
        manifest = _json(_read(archive, members["manifest.json"]))
        records = {r["id"]: r for r in manifest["fatwas"]}
        seen_fatwas = set()
        seen_refs = {c["id"] for r in records.values() for c in r["citations"]}
        review, anchored, general, total = [], 0, 0, 0
        for row_no, row in enumerate(_list(supplied["fatwas"], 1000, "companion_fatwas")):
            _shape(row, "fatwa_id references", "companion_fatwa")
            ident = _id(row["fatwa_id"], "companion_fatwa")
            _require(ident in records and ident not in seen_fatwas, "unknown_or_duplicate_companion_fatwa")
            seen_fatwas.add(ident)
            record = records[ident]
            for ref_no, ref in enumerate(_list(row["references"], 500, "companion_references")):
                _shape(ref, "id quote source_name source_locator url source_excerpt verification_status", "companion_reference")
                reference_id = _id(ref["id"], "companion_reference")
                _require(reference_id not in seen_refs, "duplicate_companion_reference_id")
                seen_refs.add(reference_id)
                total += 1
                _require(total <= MAX_REFERENCES, "companion_reference_limit")
                quote = _text(ref["quote"], "companion_quote", 100000, nullable=True)
                _text(ref["source_name"], "companion_source_name")
                _text(ref["source_locator"], "companion_source_locator", nullable=True)
                if ref["url"] is not None:
                    _link(ref["url"])
                _text(ref["source_excerpt"], "companion_source_excerpt", 100000, nullable=True)
                _text(ref["verification_status"], "companion_claimed_status", 128)
                pointer = f"/fatwas/{row_no}/references/{ref_no}"
                if quote is None:
                    anchor = (None, None, None, None)
                    general += 1
                else:
                    anchor, reason = _match(record, quote)
                    if reason is not None:
                        review.append({"fatwa_id": ident, "reference_id": reference_id,
                                       "source_id": source_id, "source_locator": pointer, "reason": reason})
                        continue
                    anchored += 1
                block_id, start, end, literal = anchor
                record["citations"].append({"id": reference_id, "block_id": block_id, "start": start, "end": end,
                                            "quote": literal, "source_name": ref["source_name"],
                                            "source_locator": ref["source_locator"], "url": ref["url"],
                                            "source": {"source_id": source_id, "locator": pointer}})
        _require(total > 0, "empty_scientific_companion")
        manifest["sources"].append({"id": source_id, "kind": "SCIENTIFIC_REFERENCES",
                                    "path": source_path, "original_name": companion_name})
        manifest["batch_id"] = "merged-" + sha256((expected_parent_sha256 + expected_companion_sha256).encode("ascii")).hexdigest()
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            def write(name, raw):
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                z.writestr(info, raw)
            write("manifest.json", json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            for name, info in members.items():
                if name != "manifest.json":
                    write(name, _read(archive, info))
            write(source_path, companion)
    merged = output.getvalue()
    preview = read_bundle(merged)  # canonical validation, including duplicate semantic anchors and all ZIP bounds
    _require(preview["sources"][-1]["sha256"] == expected_companion_sha256, "companion_member_changed")
    receipt = {"status": "COMPANION_MERGED_REVIEW_REQUIRED", "parent_sha256": expected_parent_sha256,
               "companion_sha256": expected_companion_sha256, "merged_sha256": sha256(merged).hexdigest(),
               "merged_manifest_sha256": preview["manifest_sha256"], "merged_bytes": len(merged),
               "record_count": len(preview["records"]), "companion_fatwa_count": len(seen_fatwas),
               "reference_count": total, "merged_anchored_count": anchored, "merged_general_count": general,
               "unresolved_count": len(review), "review_sha256": sha256(_json_bytes(review)).hexdigest(),
               "scanner_clearance": False, "scientific_approval": False,
               "source_rights_verified": False, "publication_authorized": False}
    return MergedCompanion(merged, review, receipt)


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=True, indent=2).encode("ascii")


def write_merged(destination, value):
    _write_private_files(destination, [("merged.zip", value.raw), ("review.json", _json_bytes(value.review)),
                                       ("receipt.json", _json_bytes(value.receipt))])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--parent-sha256", required=True)
    parser.add_argument("--companion", type=Path, required=True)
    parser.add_argument("--companion-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = merge(parent=read_file(args.parent, MAX_ZIP), expected_parent_sha256=args.parent_sha256,
                       companion=read_file(args.companion, MAX_COMPANION_BYTES),
                       expected_companion_sha256=args.companion_sha256, companion_name=args.companion.name)
        write_merged(args.output_dir, result)
    except (ArchiveError, OSError):
        # No private text, source identifiers, file paths or URLs in command output.
        print(json.dumps({"status": "REJECTED", "reason": "scientific_companion_merge_failed"}))
        return 2
    print(json.dumps(result.receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

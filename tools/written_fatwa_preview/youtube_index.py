"""Bind a byte-exact supplied YouTube timestamp index to a fatwa review archive.

An existing recording must match exact video ID and start second. Preserve its
original URL and prior locator in the private match receipt. The v1 recording
schema has no end-time field: the supplied range remains in the exact index
source, not an invented native segment, independent recording or approval.
"""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import zipfile
from urllib.parse import parse_qs, urlsplit

from .archive_word import ArchiveError, _require
from .bundle import MAX_ZIP, _id, _json, _list, _members, _original_name, _read, _recording, _shape, read_bundle
from .prepare_partition import _write_private_files
from .scientific_companion import _json_bytes, _pin
from .transfer import _read as read_file

SCHEMA = "written-fatwa-youtube-index.v1"
MAX_INDEX_BYTES = 2 * 1024 * 1024
MAX_SECONDS = 999999999
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")


@dataclass(frozen=True)
class MergedIndex:
    raw: bytes
    matches: list
    review: list
    receipt: dict


def _time(value, *, optional=False):
    _require((optional and value is None) or (type(value) is int and 0 <= value <= MAX_SECONDS),
             "invalid_index_timestamp")
    return value



def _ambiguous_time_parameters(url):
    # The v1 URL parser defines one t parameter; alternate timing params
    # must not silently override the explicitly supplied range.
    keys = parse_qs(urlsplit(url).query, keep_blank_values=True, max_num_fields=30)
    return bool({"start", "end", "time_continue"} & set(keys))


def merge(*, parent, expected_parent_sha256, index, expected_index_sha256, index_name="youtube-index.json"):
    """Read actual companion bytes, no network, database or inferred authority."""
    _pin(parent, expected_parent_sha256, MAX_ZIP)
    _pin(index, expected_index_sha256, MAX_INDEX_BYTES)
    _original_name(index_name)
    original = read_bundle(parent)
    supplied = _shape(_json(index), "schema recordings", "youtube_index")
    _require(supplied["schema"] == SCHEMA, "youtube_index_schema")
    rows = _list(supplied["recordings"], 1000, "youtube_index_rows")
    _require(bool(rows), "empty_youtube_index")
    source_id = "Y-" + expected_index_sha256
    source_path = "sources/" + source_id + ".json"
    _require(not any(s["sha256"] == expected_index_sha256 or s["id"] == source_id
                     or s["path"].casefold() == source_path.casefold() for s in original["sources"]),
             "index_source_already_present")
    source_by_id = {s["id"]: s for s in original["sources"]}
    original_by_id = {r["id"]: r for r in original["records"]}
    with zipfile.ZipFile(io.BytesIO(parent)) as archive:
        members = _members(archive)
        manifest = _json(_read(archive, members["manifest.json"]))
        records = {r["id"]: r for r in manifest["fatwas"]}
        seen, matches, review = set(), [], []
        for row_no, row in enumerate(rows):
            _shape(row, "fatwa_id video_id start_seconds end_seconds url", "youtube_index_row")
            ident = _id(row["fatwa_id"], "index_fatwa")
            _require(ident not in seen, "duplicate_index_fatwa_id")
            seen.add(ident)
            video_id = row["video_id"]
            _require(type(video_id) is str and VIDEO_ID.fullmatch(video_id) is not None, "invalid_index_video_id")
            start, end = _time(row["start_seconds"]), _time(row["end_seconds"], optional=True)
            link = _recording({"url": row["url"], "source": None}, {}, set())
            pointer = f"/recordings/{row_no}"
            review_row = {"fatwa_id": ident, "source_id": source_id, "source_locator": pointer}
            current = original_by_id.get(ident, {}).get("recording")
            reason = None
            if ident not in records:
                reason = "UNKNOWN_FATWA_ID"
            elif _ambiguous_time_parameters(row["url"]):
                reason = "AMBIGUOUS_INDEX_URL_TIME"
            elif (link["video_id"], link["start_seconds"]) != (video_id, start):
                reason = "INDEX_URL_ID_OR_START_MISMATCH"
            elif end is None:
                reason = "MISSING_END_TIME"
            elif end <= start:
                reason = "INVALID_TIME_RANGE"
            elif current is None:
                reason = "MISSING_ORIGINAL_RECORDING"
            elif _ambiguous_time_parameters(current["url"]):
                reason = "AMBIGUOUS_ORIGINAL_URL_TIME"
            elif (current["video_id"], current["start_seconds"]) != (video_id, start):
                reason = "ORIGINAL_VIDEO_OR_START_MISMATCH"
            elif current["source"] is not None and source_by_id[current["source"]["source_id"]]["kind"] == "YOUTUBE_INDEX":
                reason = "EXISTING_INDEX_PINNED"
            if reason:
                review.append({**review_row, "reason": reason})
                continue
            # Only bind the matching independent bytes and locator. Do not
            # change the original URL or silently replace a prior index pin.
            matches.append({**review_row, "video_id": video_id, "start_seconds": start, "end_seconds": end,
                            "previous_recording_source": current["source"], "status": "SUPPLIED_UNVERIFIED"})
            records[ident]["recording"]["source"] = {"source_id": source_id, "locator": pointer}
        for ident in records:
            if ident not in seen:
                review.append({"fatwa_id": ident, "source_id": None, "source_locator": None,
                               "reason": "MISSING_INDEX_ROW"})
        manifest["sources"].append({"id": source_id, "kind": "YOUTUBE_INDEX",
                                    "path": source_path, "original_name": index_name})
        manifest["batch_id"] = "indexed-" + sha256((expected_parent_sha256 + expected_index_sha256).encode("ascii")).hexdigest()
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
            write(source_path, index)
    merged = output.getvalue()
    preview = read_bundle(merged)
    _require(preview["sources"][-1]["sha256"] == expected_index_sha256, "index_member_changed")
    receipt = {"status": "YOUTUBE_INDEX_MERGED_REVIEW_REQUIRED", "parent_sha256": expected_parent_sha256,
               "index_sha256": expected_index_sha256, "merged_sha256": sha256(merged).hexdigest(),
               "merged_manifest_sha256": preview["manifest_sha256"], "merged_bytes": len(merged),
               "record_count": len(preview["records"]), "index_row_count": len(rows),
               "matched_count": len(matches), "unresolved_count": len(review),
               "matches_sha256": sha256(_json_bytes(matches)).hexdigest(),
               "review_sha256": sha256(_json_bytes(review)).hexdigest(),
               "native_end_time_bound": False, "scanner_clearance": False, "scientific_approval": False,
               "source_rights_verified": False, "publication_authorized": False}
    return MergedIndex(merged, matches, review, receipt)


def write_merged(destination, value):
    _write_private_files(destination, [("merged.zip", value.raw), ("matches.json", _json_bytes(value.matches)),
                                       ("review.json", _json_bytes(value.review)),
                                       ("receipt.json", _json_bytes(value.receipt))])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--parent-sha256", required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--index-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = merge(parent=read_file(args.parent, MAX_ZIP), expected_parent_sha256=args.parent_sha256,
                       index=read_file(args.index, MAX_INDEX_BYTES), expected_index_sha256=args.index_sha256,
                       index_name=args.index.name)
        write_merged(args.output_dir, result)
    except (ArchiveError, OSError):
        print(json.dumps({"status": "REJECTED", "reason": "youtube_index_merge_failed"}))
        return 2
    # Keep actual URLs/video IDs/times and original locators in private files only.
    print(json.dumps(result.receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

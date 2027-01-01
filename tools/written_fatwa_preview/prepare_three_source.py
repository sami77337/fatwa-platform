"""One offline preparation of an exact normalized fatwa archive and both companions.

Reuse the strict scientific/index adapters and existing whole-set partition
transport. No arbitrary Word parsing, external requests, scanner clearance,
historical authorship, source rights, scientific approval or publication.
"""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import io
import json
from pathlib import Path
import zipfile

from apps.written_archive import contract
from . import scientific_companion, youtube_index
from .archive_word import ArchiveError, _require
from .bundle import MAX_ZIP, _members, _read, read_bundle
from .native_transport import decode_transport
from .partitioner import PartitionError, verify_partition_transfer
from .prepare_partition import PreparedPartition, prepare as prepare_partition, _write_private_files
from .scientific_companion import _json_bytes, _pin
from .transfer import _read as read_file



class PreparationFailure(ArchiveError):
    """Only explicitly approved metadata codes are exposed by the CLI."""

    def __init__(self, phase, code):
        self.phase, self.code = phase, code
        super().__init__(code)


# Static allowlists, not a verbatim exception message. PartitionError may also
# contain private record/member identifiers: use only its bounded reason code.
_JSON_CODES = {"malformed_manifest": "malformed_json", "duplicate_json_key": "duplicate_json_key",
               "nonfinite_json_number": "invalid_json_number"}
_SAFE_CODES = {
    "scientific_merge": {**_JSON_CODES, **{code: code for code in (
        "scientific_companion_schema", "unknown_or_duplicate_companion_fatwa",
        "duplicate_companion_reference_id", "companion_reference_limit", "empty_scientific_companion",
        "companion_source_already_present", "invalid_companion_reference_fields", "invalid_companion_fatwa_fields",
        "invalid_scientific_companion_fields", "invalid_companion_fatwas_list", "invalid_companion_references_list",
        "invalid_companion_claimed_status", "invalid_companion_quote", "unsafe_external_link", "duplicate_citation",
    )}},
    "youtube_merge": {**_JSON_CODES, **{code: code for code in (
        "youtube_index_schema", "empty_youtube_index", "duplicate_index_fatwa_id", "invalid_index_timestamp",
        "invalid_index_video_id", "index_source_already_present", "invalid_youtube_index_fields",
        "invalid_youtube_index_row_fields", "invalid_youtube_index_rows_list", "unsafe_external_link",
        "invalid_recording_time", "missing_or_ambiguous_recording_time",
    )}},
    "partition": {code: code for code in (
        "native_member_bytes", "native_asset_pixels", "native_member_count", "native_aggregate_pixels",
        "native_expanded_bytes", "native_zip_bytes", "native_part_count", "unreferenced_source_does_not_fit",
    )},
}


@contextmanager
def _phase(phase, fallback):
    try:
        yield
    except ArchiveError as exc:
        reason = exc.reason if isinstance(exc, PartitionError) else (exc.args[0] if exc.args else None)
        code = _SAFE_CODES.get(phase, {}).get(reason, fallback) if type(reason) is str else fallback
        raise PreparationFailure(phase, code) from None
    except OSError as exc:
        if phase == "output":
            code = "output_exists_or_conflict" if isinstance(exc, FileExistsError) else "output_io_failed"
        elif phase.startswith("read_"):
            code = "input_unreadable"
        else:
            code = fallback
        raise PreparationFailure(phase, code) from None


@dataclass(frozen=True)
class ThreeSourcePreparation:
    scientific: scientific_companion.MergedCompanion
    youtube: youtube_index.MergedIndex
    prepared: PreparedPartition
    files: tuple
    receipt: dict


def _assert_preserved(parent, scientific, final, scientific_raw, index_raw):
    """Check all immutable original field order and ZIP member byte identities."""
    original, middle, merged = (read_bundle(raw) for raw in (parent, scientific, final))
    _require(original["assets"] == middle["assets"] == merged["assets"], "three_source_assets_changed")
    _require(original["sources"] == middle["sources"][:-1]
             and middle["sources"] == merged["sources"][:-1], "three_source_source_list_changed")
    _require(middle["sources"][-1]["kind"] == "SCIENTIFIC_REFERENCES"
             and merged["sources"][-1]["kind"] == "YOUTUBE_INDEX", "three_source_kind_changed")
    _require(len(original["records"]) == len(middle["records"]) == len(merged["records"]),
             "three_source_record_count_changed")
    for old, first, last in zip(original["records"], middle["records"], merged["records"], strict=True):
        for field in ("id", "title", "category", "source", "question", "answer"):
            _require(old[field] == first[field] == last[field], "three_source_original_content_changed")
        _require(old["recording"] == first["recording"], "three_source_scientific_recording_changed")
        _require(old["citations"] == first["citations"][:len(old["citations"])]
                 and first["citations"] == last["citations"], "three_source_citations_changed")
        before, after = old["recording"], last["recording"]
        if before is None:
            _require(after is None, "three_source_recording_invented")
        else:
            _require(after is not None and all(before[k] == after[k] for k in ("url", "video_id", "start_seconds")),
                     "three_source_recording_changed")
    with (zipfile.ZipFile(io.BytesIO(parent)) as origin, zipfile.ZipFile(io.BytesIO(scientific)) as stage,
          zipfile.ZipFile(io.BytesIO(final)) as destination):
        originals, intermediates, finals = (_members(z) for z in (origin, stage, destination))
        for name, info in originals.items():
            if name != "manifest.json":
                _require(name in intermediates and name in finals
                         and _read(origin, info) == _read(stage, intermediates[name]) == _read(destination, finals[name]),
                         "three_source_original_member_changed")
        science_path, index_path = middle["sources"][-1]["path"], merged["sources"][-1]["path"]
        _require(_read(stage, intermediates[science_path]) == _read(destination, finals[science_path]) == scientific_raw
                 and _read(destination, finals[index_path]) == index_raw, "three_source_companion_bytes_changed")
    return merged


def _digest(raw):
    return sha256(raw).hexdigest()


def prepare(*, parent, expected_parent_sha256, scientific, expected_scientific_sha256,
            index, expected_index_sha256, scientific_name="scientific-references.json", index_name="youtube-index.json"):
    # Pin all independent inputs before doing any composition, even if the last
    # companion fails. The three adapters retain their own strict validation.
    with _phase("parent_pin", "input_pin_or_size_mismatch"):
        _pin(parent, expected_parent_sha256, MAX_ZIP)
    with _phase("scientific_pin", "input_pin_or_size_mismatch"):
        _pin(scientific, expected_scientific_sha256, scientific_companion.MAX_COMPANION_BYTES)
    with _phase("index_pin", "input_pin_or_size_mismatch"):
        _pin(index, expected_index_sha256, youtube_index.MAX_INDEX_BYTES)
    with _phase("distinct_inputs", "duplicate_input_hash"):
        _require(len({expected_parent_sha256, expected_scientific_sha256, expected_index_sha256}) == 3,
                 "three_source_inputs_not_distinct")
    with _phase("parent_validation", "invalid_normalized_parent"):
        read_bundle(parent)
    with _phase("scientific_merge", "invalid_scientific_companion"):
        first = scientific_companion.merge(parent=parent, expected_parent_sha256=expected_parent_sha256,
                                           companion=scientific, expected_companion_sha256=expected_scientific_sha256,
                                           companion_name=scientific_name)
        _require(_digest(first.raw) == first.receipt["merged_sha256"], "three_source_scientific_pin_changed")
    with _phase("youtube_merge", "invalid_youtube_index"):
        second = youtube_index.merge(parent=first.raw, expected_parent_sha256=first.receipt["merged_sha256"],
                                     index=index, expected_index_sha256=expected_index_sha256, index_name=index_name)
        _require(_digest(second.raw) == second.receipt["merged_sha256"], "three_source_index_pin_changed")
    with _phase("preservation", "original_content_or_lineage_changed"):
        preview = _assert_preserved(parent, first.raw, second.raw, scientific, index)
    with _phase("partition", "partition_rejected"):
        prepared = prepare_partition(parent=second.raw, expected_parent_sha256=second.receipt["merged_sha256"])
    with _phase("transfer_verification", "lineage_or_carrier_verification_failed"):
        replay = verify_partition_transfer(parent=second.raw, expected_parent_sha256=second.receipt["merged_sha256"],
                                           parts=prepared.partition.parts, lineage=prepared.partition.lineage)
        _require(all(prepared.report.get(k) == v for k, v in replay.items()), "three_source_transfer_changed")
        if prepared.carrier is not None:
            _require(decode_transport(prepared.carrier) == prepared.partition, "three_source_carrier_changed")
    # Save the intermediate receipt/hash, not another duplicate archive of the
    # original sources. The exact first stage remains deterministically replayable
    # from the independent original ZIP and scientific JSON.
    files = [("scientific-receipt.json", _json_bytes(first.receipt)),
             ("scientific-review.json", _json_bytes(first.review)),
             ("youtube-receipt.json", _json_bytes(second.receipt)),
             ("youtube-matches.json", _json_bytes(second.matches)),
             ("youtube-review.json", _json_bytes(second.review)),
             ("merged.zip", second.raw)]
    files.extend((f"part-{ordinal:04d}.zip", raw) for ordinal, raw in enumerate(prepared.partition.parts, 1))
    files.extend([("lineage.json", contract.canonical(prepared.partition.lineage).encode("ascii")),
                  ("partition-receipt.json", _json_bytes(prepared.report))])
    if prepared.carrier is not None:
        files.append(("set.fatwa-parts", prepared.carrier))
    receipt = {"status": "THREE_SOURCE_PREPARED_REVIEW_REQUIRED", "parent_sha256": expected_parent_sha256,
               "scientific_sha256": expected_scientific_sha256, "index_sha256": expected_index_sha256,
               "scientific_intermediate_sha256": first.receipt["merged_sha256"],
               "scientific_intermediate_manifest_sha256": first.receipt["merged_manifest_sha256"],
               "merged_sha256": second.receipt["merged_sha256"], "merged_manifest_sha256": preview["manifest_sha256"],
               "record_count": len(preview["records"]), "source_count": len(preview["sources"]),
               "image_count": len(preview["assets"]), "scientific_anchored_count": first.receipt["merged_anchored_count"],
               "scientific_general_count": first.receipt["merged_general_count"],
               "scientific_unresolved_count": first.receipt["unresolved_count"],
               "youtube_matched_count": second.receipt["matched_count"],
               "youtube_unresolved_count": second.receipt["unresolved_count"],
               "part_count": len(prepared.partition.parts), "lineage_sha256": prepared.report["lineage_sha256"],
               "native_transport_status": prepared.report["native_transport_status"],
               "artifacts": {name: _digest(raw) for name, raw in files},
               "native_end_time_bound": False, "scanner_clearance": False, "scientific_approval": False,
               "source_rights_verified": False, "publication_authorized": False}
    if prepared.carrier is not None:
        receipt.update(native_transport_sha256=prepared.report["native_transport_sha256"],
                       native_transport_bytes=prepared.report["native_transport_bytes"])
    return ThreeSourcePreparation(first, second, prepared, tuple(files), receipt)


def write_prepared(destination, value):
    _write_private_files(destination, (*value.files, ("receipt.json", _json_bytes(value.receipt))))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--parent-sha256", required=True)
    parser.add_argument("--scientific", type=Path, required=True)
    parser.add_argument("--scientific-sha256", required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--index-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        with _phase("read_parent", "input_size_out_of_bounds"):
            parent = read_file(args.parent, MAX_ZIP)
        with _phase("read_scientific", "input_size_out_of_bounds"):
            scientific = read_file(args.scientific, scientific_companion.MAX_COMPANION_BYTES)
        with _phase("read_index", "input_size_out_of_bounds"):
            index = read_file(args.index, youtube_index.MAX_INDEX_BYTES)
        result = prepare(parent=parent, expected_parent_sha256=args.parent_sha256,
                         scientific=scientific, expected_scientific_sha256=args.scientific_sha256,
                         index=index, expected_index_sha256=args.index_sha256,
                         scientific_name=args.scientific.name, index_name=args.index.name)
        with _phase("output", "output_io_failed"):
            write_prepared(args.output_dir, result)
    except PreparationFailure as exc:
        print(json.dumps({"status": "REJECTED", "reason": "three_source_preparation_failed",
                          "failure_phase": exc.phase, "failure_code": exc.code}))
        return 2
    except Exception:
        # Unexpected programming/OS failures also fail closed without dumping
        # a user input, private filesystem path, exception value, or traceback.
        print(json.dumps({"status": "REJECTED", "reason": "three_source_preparation_failed",
                          "failure_phase": "unexpected", "failure_code": "unexpected_preparation_error"}))
        return 2
    print(json.dumps(result.receipt, indent=2))
    return 0 if result.prepared.carrier is not None else 3


if __name__ == "__main__":
    raise SystemExit(main())

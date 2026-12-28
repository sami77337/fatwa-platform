"""Offline receipt-only verification of a transferred written-fatwa package."""
import argparse
import json
from pathlib import Path

from apps.upload_security.contract import MAX_BYTES
from .archive_word import ArchiveError
from .bundle import MAX_ZIP, _json
from .partitioner import MAX_PARTS, verify_partition_transfer

MAX_LINEAGE_BYTES = 512 * 1024


def _read(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not 1 <= len(raw) <= limit:
        raise ArchiveError("transfer_file_size")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--parent-sha256", required=True)
    parser.add_argument("--lineage", type=Path, required=True)
    parser.add_argument("parts", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        if not 1 <= len(args.parts) <= MAX_PARTS:
            raise ArchiveError("transfer_part_count")
        result = verify_partition_transfer(
            parent=_read(args.parent, MAX_ZIP),
            expected_parent_sha256=args.parent_sha256,
            lineage=_json(_read(args.lineage, MAX_LINEAGE_BYTES)),
            parts=tuple(_read(p, MAX_BYTES) for p in args.parts),
        )
    except (ArchiveError, OSError):
        print(json.dumps({"status": "REJECTED", "reason": "transfer_verification_failed"}))
        return 2
    # Intentionally no original text, URLs, identifiers or filesystem paths.
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

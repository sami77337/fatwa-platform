"""Offline receipt-only verification of a transferred written-fatwa package."""
import argparse
import json
import os
from hashlib import sha256
from pathlib import Path

from apps.upload_security.contract import MAX_BYTES
from .archive_word import ArchiveError
from .bundle import MAX_ZIP, _json
from .partitioner import MAX_PARTS, verify_partition_transfer
from .native_transport import encode_transport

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
    parser.add_argument("--native-transport", type=Path, help="write one bounded private transport; never overwrite")
    parser.add_argument("parts", type=Path, nargs="+")
    args = parser.parse_args(argv)
    try:
        if not 1 <= len(args.parts) <= MAX_PARTS:
            raise ArchiveError("transfer_part_count")
        lineage = _json(_read(args.lineage, MAX_LINEAGE_BYTES))
        parts = tuple(_read(p, MAX_BYTES) for p in args.parts)
        result = verify_partition_transfer(
            parent=_read(args.parent, MAX_ZIP),
            expected_parent_sha256=args.parent_sha256,
            lineage=lineage,
            parts=parts,
        )
        if args.native_transport is not None:
            # Verify against the independently pinned original before creating
            # any carrier. Native admission still does not verify those bytes.
            carrier = encode_transport(parts, lineage)
            fd = os.open(args.native_transport, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(carrier)
            except OSError:
                args.native_transport.unlink(missing_ok=True)
                raise
            result.update(native_transport_sha256=sha256(carrier).hexdigest(),
                          native_transport_bytes=len(carrier))
    except (ArchiveError, OSError):
        print(json.dumps({"status": "REJECTED", "reason": "transfer_verification_failed"}))
        return 2
    # Intentionally no original text, URLs, identifiers or filesystem paths.
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

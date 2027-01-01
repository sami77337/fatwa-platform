"""Prepare the exact normalized written-fatwa parent for bounded native admission.

Offline only. Preserve the original parent separately. A prepared carrier still
requires independently authorized native scanning, storage and human review.
"""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile

from apps.written_archive import contract
from .archive_word import ArchiveError
from .bundle import MAX_ZIP
from .native_transport import MAGIC, MAX_HEADER_BYTES, MAX_TRANSPORT_BYTES, encode_transport
from .partitioner import PartitionResult, partition_bundle, verify_partition_transfer
from .transfer import _read


@dataclass(frozen=True)
class PreparedPartition:
    partition: PartitionResult
    carrier: bytes | None
    report: dict


def prepare(*, parent, expected_parent_sha256):
    """Use the independent parent pin before reading or partitioning its records."""
    if (type(parent) is not bytes or not 1 <= len(parent) <= MAX_ZIP
            or type(expected_parent_sha256) is not str
            or contract.HEX.fullmatch(expected_parent_sha256) is None
            or sha256(parent).hexdigest() != expected_parent_sha256):
        raise ArchiveError("transfer_parent_pin_mismatch")
    partition = partition_bundle(parent)
    report = verify_partition_transfer(
        parent=parent, expected_parent_sha256=expected_parent_sha256,
        parts=partition.parts, lineage=partition.lineage,
    )
    header = contract.canonical(partition.lineage).encode("ascii")
    size = len(MAGIC) + 4 + len(header) + sum(map(len, partition.parts))
    carrier = None
    if not 1 <= len(header) <= MAX_HEADER_BYTES or size > MAX_TRANSPORT_BYTES:
        report["native_transport_status"] = "BLOCKED_TRANSPORT_LIMIT"
    else:
        carrier = encode_transport(partition.parts, partition.lineage)
        report.update(native_transport_status="READY_REQUIRES_NATIVE_SCAN_AND_REVIEW",
                      native_transport_sha256=sha256(carrier).hexdigest(),
                      native_transport_bytes=len(carrier))
    return PreparedPartition(partition, carrier, report)


def _write_private_files(destination, files):
    """Exclusive private directory; write the completion receipt last.

    Validate/prepare all bytes before invoking this function. Existing paths
    are never overwritten. If writing fails, remove only our own files; a
    directory without a completion receipt is not a usable prepared set.
    """
    destination.mkdir(mode=0o700)
    created = []

    def write(name, raw):
        path = destination / name
        fd, temporary = tempfile.mkstemp(prefix=".preparing-", dir=destination)
        temporary = Path(temporary)
        try:
            with os.fdopen(fd, "wb") as stream:
                if stream.write(raw) != len(raw):
                    raise OSError("short partition write")
                stream.flush()
                os.fsync(stream.fileno())
            # A same-directory hard link publishes completed bytes atomically
            # without overwriting an existing destination, including the final
            # receipt. Unsupported filesystems fail closed; no direct-write
            # fallback can expose a partial final file.
            os.link(temporary, path)
            created.append(path)
        finally:
            temporary.unlink(missing_ok=True)

    try:
        for name, raw in files:
            write(name, raw)
    except OSError:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        destination.rmdir()
        raise



def write_prepared(destination, prepared):
    files = [(f"part-{ordinal:04d}.zip", raw)
             for ordinal, raw in enumerate(prepared.partition.parts, 1)]
    files.append(("lineage.json", contract.canonical(prepared.partition.lineage).encode("ascii")))
    if prepared.carrier is not None:
        files.append(("set.fatwa-parts", prepared.carrier))
    files.append(("receipt.json", json.dumps(prepared.report, indent=2).encode("ascii")))
    _write_private_files(destination, files)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=Path, required=True)
    parser.add_argument("--parent-sha256", required=True)
    parser.add_argument("--output-dir", type=Path, required=True,
                        help="new private directory; never overwrite")
    args = parser.parse_args(argv)
    try:
        prepared = prepare(parent=_read(args.parent, MAX_ZIP),
                           expected_parent_sha256=args.parent_sha256)
        write_prepared(args.output_dir, prepared)
    except (ArchiveError, OSError):
        # Do not print input paths, original contents, record IDs or private URLs.
        print(json.dumps({"status": "REJECTED", "reason": "partition_preparation_failed"}))
        return 2
    print(json.dumps(prepared.report, indent=2))
    return 0 if prepared.carrier is not None else 3


if __name__ == "__main__":
    raise SystemExit(main())

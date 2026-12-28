"""One bounded file carrying the supplied ordered ZIPs and canonical lineage.

This is not a ZIP of ZIPs or an alternate archive. No payload decompression,
file extraction, parent verification, scanning or storage happens here.
Every part must still pass the independent native bulk admission service.
"""
from apps.upload_security.contract import MAX_BYTES
from apps.written_archive import contract
from apps.written_archive.bulk_contract import validate_envelope

from .archive_word import ArchiveError
from .bundle import _json
from .partitioner import PartitionResult

MAGIC = b"FATWA-PARTITION-1\n"
# Leave room for bounded multipart fields beneath the unchanged 262144-byte
# native request cap. No compression or arbitrary outer payload is permitted.
MAX_TRANSPORT_BYTES = 250000
MAX_HEADER_BYTES = 65536


def _require(value):
    if not value:
        raise ArchiveError("archive_partition_transport_invalid")


def encode_transport(parts, lineage):
    supplied = validate_envelope(parts, lineage)
    header = contract.canonical(supplied).encode("ascii")
    _require(1 <= len(header) <= MAX_HEADER_BYTES)
    _require(len(MAGIC) + 4 + len(header) + sum(map(len, parts)) <= MAX_TRANSPORT_BYTES)
    return MAGIC + len(header).to_bytes(4, "big") + header + b"".join(parts)


def decode_transport(raw):
    header_offset = len(MAGIC) + 4
    _require(type(raw) is bytes and header_offset < len(raw) <= MAX_TRANSPORT_BYTES
             and raw.startswith(MAGIC))
    header_size = int.from_bytes(raw[len(MAGIC):header_offset], "big")
    cursor = header_offset + header_size
    _require(1 <= header_size <= MAX_HEADER_BYTES and cursor < len(raw))
    header = raw[header_offset:cursor]
    lineage = _json(header)
    _require(type(lineage) is dict and type(lineage.get("parts")) is list
             and 1 <= len(lineage["parts"]) <= contract.MAX_BATCHES)
    parts = []
    for line in lineage["parts"]:
        _require(type(line) is dict and type(line.get("size")) is int)
        size = line["size"]
        _require(1 <= size <= MAX_BYTES and cursor + size <= len(raw))
        parts.append(raw[cursor:cursor + size])
        cursor += size
    _require(cursor == len(raw))
    parts = tuple(parts)
    supplied = validate_envelope(parts, lineage)
    # A single canonical encoding avoids ambiguity in transport identity, and
    # validate_envelope already checked every supplied exact hash/ordered ID.
    _require(header == contract.canonical(supplied).encode("ascii"))
    return PartitionResult(parts, supplied)

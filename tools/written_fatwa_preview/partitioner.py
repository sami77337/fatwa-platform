"""Offline whole-record partitioning for the existing native ZIP envelope.

No scanner bypass or admission: every emitted ZIP still requires independently
authorized native preflight. Retain the original parent bytes and private lineage.
The pure function returns all parts and lineage or raises without returning any
partial batch. Manifest JSON is serialized afresh, but every record value and
every declared source/image member byte is preserved. No image re-encoding,
source slicing, external requests, filesystem extraction, or publication.
"""
import io
import json
import zipfile
from dataclasses import dataclass
from hashlib import sha256

from apps.upload_security.contract import MAX_BYTES, MAX_FILES
from apps.written_archive.contract import MAX_BATCHES
from .archive_word import ArchiveError
from .bundle import MAX_ZIP, _json, _members, _read, read_bundle
from .native_preflight import NATIVE_MAX_PIXELS

MAX_PARTS = MAX_BATCHES
LINEAGE_SCHEMA = "written-fatwa-native-partition.v1"


class PartitionError(ArchiveError):
    """A bounded unsplittable input; identifiers only, never record contents."""

    def __init__(self, reason, *, record_id=None, member_ids=()):
        self.reason = reason
        self.record_id = record_id
        self.member_ids = tuple(member_ids)
        suffix = ":" + record_id if record_id else ""
        if self.member_ids:
            suffix += ":" + ",".join(self.member_ids)
        super().__init__(reason + suffix)


@dataclass(frozen=True)
class PartitionResult:
    parts: tuple[bytes, ...]
    lineage: dict


class _DoesNotFit(Exception):
    def __init__(self, reason, member_ids=()):
        self.reason = reason
        self.member_ids = tuple(member_ids)


def _sha(raw):
    return sha256(raw).hexdigest()


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _zip_entry(archive, path, content):
    # Stable ordering, fixed timestamp, portable file mode; no source ZIP
    # metadata is copied to the generated package. Member content is exact.
    member = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
    member.create_system = 3
    member.external_attr = 0o100600 << 16
    archive.writestr(member, content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def _dependencies(record, assets):
    source_ids = set()
    asset_ids = set()

    def source(ref):
        if ref is not None:
            source_ids.add(ref["source_id"])

    source(record["source"])
    if record["recording"] is not None:
        source(record["recording"]["source"])
    for citation in record["citations"]:
        source(citation["source"])
    for block in record["question"] + record["answer"]:
        if block["type"] == "image":
            aid = block["asset_id"]
            asset_ids.add(aid)
            source(assets[aid]["source"])
    return source_ids, asset_ids


def _part_id(parent_sha, number):
    return f"part-{parent_sha}-{number:04d}"


class _Partition:
    def __init__(self, raw):
        # The normal parent limits remain in force. Also cap aggregate decoding
        # work at the existing maximum number of archive batches' pixel budget.
        self.parent = read_bundle(raw, native_pixel_budget=MAX_PARTS*NATIVE_MAX_PIXELS)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = _members(archive)
            self.manifest = _json(_read(archive, members["manifest.json"]))
            self.files = {
                path: _read(archive, info) for path, info in members.items() if path != "manifest.json"
            }
        self.assets = {a["id"]: a for a in self.parent["assets"]}
        self.sources = {s["id"]: s for s in self.parent["sources"]}
        self.dependencies = {
            r["id"]: _dependencies(r, self.assets) for r in self.manifest["fatwas"]
        }

    def build(self, number, records, extra_sources=()):
        batch_id = _part_id(self.parent["package_sha256"], number)
        if batch_id == self.parent["batch_id"]:
            raise PartitionError("parent_part_identity_collision")
        source_ids, asset_ids = set(extra_sources), set()
        for record in records:
            sources, assets = self.dependencies[record["id"]]
            source_ids.update(sources)
            asset_ids.update(assets)

        sources = [source for source in self.manifest["sources"] if source["id"] in source_ids]
        assets = [asset for asset in self.manifest["assets"] if asset["id"] in asset_ids]
        declared = sources + assets
        # Give explicit single-member blockers before aggregate bounds.
        for member in declared:
            if not 1 <= len(self.files[member["path"]]) <= MAX_BYTES:
                raise _DoesNotFit("native_member_bytes", (member["id"],))
        for asset in assets:
            meta = self.assets[asset["id"]]
            if meta["width"]*meta["height"] > NATIVE_MAX_PIXELS:
                raise _DoesNotFit("native_asset_pixels", (asset["id"],))
        if 1 + len(declared) > MAX_FILES - 1:
            raise _DoesNotFit("native_member_count", tuple(m["id"] for m in declared))
        if sum(self.assets[a["id"]]["width"]*self.assets[a["id"]]["height"] for a in assets) > NATIVE_MAX_PIXELS:
            raise _DoesNotFit("native_aggregate_pixels", tuple(a["id"] for a in assets))

        manifest = {
            "schema": self.manifest["schema"], "batch_id": batch_id,
            "sources": sources, "assets": assets, "fatwas": records,
        }
        manifest_bytes = _json_bytes(manifest)
        if len(manifest_bytes) + sum(len(self.files[m["path"]]) for m in declared) > MAX_BYTES:
            raise _DoesNotFit("native_expanded_bytes", tuple(m["id"] for m in declared))

        with io.BytesIO() as output:
            with zipfile.ZipFile(output, mode="w", allowZip64=False) as archive:
                _zip_entry(archive, "manifest.json", manifest_bytes)
                for member in declared:
                    _zip_entry(archive, member["path"], self.files[member["path"]])
            part = output.getvalue()
        if not 1 <= len(part) <= MAX_BYTES:
            raise _DoesNotFit("native_zip_bytes", tuple(m["id"] for m in declared))
        return part

    def _split_for_extra_source(self, groups, parts, source_id):
        # Normal first-fit packing is cheap. Only try an extra split when no
        # existing part accepts an otherwise indivisible unused source. Keep
        # row order, previously placed sources, and the existing part bound.
        if len(groups) >= MAX_PARTS or len(self.files[self.sources[source_id]["path"]]) > MAX_BYTES:
            return None
        for index, (records, extra) in enumerate(groups):
            if len(records) < 2:
                continue

            # Inserting a part changes the following deterministic part IDs.
            # Rebuild each shifted ZIP, checking its *actual* compressed bound.
            try:
                tail = [
                    self.build(old_index+2, tail_records, tail_extra)
                    for old_index, (tail_records, tail_extra) in enumerate(groups[index+1:], index+1)
                ]
            except _DoesNotFit:
                continue

            # Prefer the largest possible left prefix, retaining contiguous
            # order. Try the new source on each side, then redistribute any
            # earlier unused sources rather than dropping or duplicating them.
            for cut in range(len(records)-1, 0, -1):
                chunks = (records[:cut], records[cut:])
                for target in (0, 1):
                    assigned = [set(), set()]
                    assigned[target].add(source_id)
                    try:
                        candidate = [
                            self.build(index+side+1, chunks[side], assigned[side])
                            for side in (0, 1)
                        ]
                    except _DoesNotFit:
                        continue
                    for previous in sorted(extra):
                        for side in (0, 1):
                            try:
                                rebuilt = self.build(
                                    index+side+1, chunks[side], assigned[side] | {previous}
                                )
                            except _DoesNotFit:
                                continue
                            assigned[side].add(previous)
                            candidate[side] = rebuilt
                            break
                        else:
                            break
                    else:
                        replacement = [(chunks[side], assigned[side]) for side in (0, 1)]
                        return (
                            groups[:index] + replacement + groups[index+1:],
                            parts[:index] + candidate + tail,
                        )
        return None

    def split(self):
        groups, parts = [], []
        current = []
        last_part = None
        for record in self.manifest["fatwas"]:
            try:
                candidate = self.build(len(groups)+1, current+[record])
            except _DoesNotFit as exc:
                if not current:
                    # The same record cannot shed any required source/image
                    # bytes; no partial conversion is returned.
                    raise PartitionError(exc.reason, record_id=record["id"], member_ids=exc.member_ids) from exc
                groups.append((current, set()))
                parts.append(last_part)
                if len(groups) >= MAX_PARTS:
                    raise PartitionError("native_part_count", record_id=record["id"])
                current = [record]
                try:
                    last_part = self.build(len(groups)+1, current)
                except _DoesNotFit as exc:
                    raise PartitionError(exc.reason, record_id=record["id"], member_ids=exc.member_ids) from exc
            else:
                current.append(record)
                last_part = candidate
        if current:
            groups.append((current, set()))
            parts.append(last_part)

        # The bundle parser tolerates unused declared sources. Do not silently
        # discard their original bytes: preserve them in a deterministic
        # earliest fitting part, or safely split a contiguous group to fit it.
        # If no bounded placement is found, block the entire conversion.
        used = set().union(*(dependencies[0] for dependencies in self.dependencies.values()))
        for source in self.manifest["sources"]:
            sid = source["id"]
            if sid in used:
                continue
            for index, (records, extra) in enumerate(groups):
                try:
                    candidate = self.build(index+1, records, extra | {sid})
                except _DoesNotFit:
                    continue
                extra.add(sid)
                parts[index] = candidate
                break
            else:
                repartitioned = self._split_for_extra_source(groups, parts, sid)
                if repartitioned is None:
                    raise PartitionError("unreferenced_source_does_not_fit", member_ids=(sid,))
                groups, parts = repartitioned
        return tuple(parts)

    def verify(self, parts):
        """Explicitly validate all emitted bytes before returning any result."""
        seen_records = []
        seen_sources = {}
        seen_assets = {}
        lines = []
        for number, part in enumerate(parts, 1):
            preview = read_bundle(part, native_pixel_budget=NATIVE_MAX_PIXELS)
            with zipfile.ZipFile(io.BytesIO(part)) as archive:
                members = _members(archive)
                if (len(part) > MAX_BYTES or len(members) > MAX_FILES-1
                        or sum(m.file_size for m in members.values()) > MAX_BYTES):
                    raise PartitionError("emitted_part_bound")
                for path, member in members.items():
                    if path != "manifest.json" and _read(archive, member) != self.files.get(path):
                        raise PartitionError("emitted_member_bytes_changed")
            if preview["batch_id"] != _part_id(self.parent["package_sha256"], number):
                raise PartitionError("emitted_part_identity")
            seen_records.extend(preview["records"])
            for source in preview["sources"]:
                if self.sources.get(source["id"]) != source:
                    raise PartitionError("emitted_source_changed", member_ids=(source["id"],))
                seen_sources[source["id"]] = source
            for asset in preview["assets"]:
                if self.assets.get(asset["id"]) != asset:
                    raise PartitionError("emitted_asset_changed", member_ids=(asset["id"],))
                seen_assets[asset["id"]] = asset
            lines.append({
                "part_number": number, "batch_id": preview["batch_id"],
                "sha256": preview["package_sha256"], "manifest_sha256": preview["manifest_sha256"],
                "size": len(part), "record_ids": [r["id"] for r in preview["records"]],
                "sources": [{"id": s["id"], "sha256": s["sha256"]} for s in preview["sources"]],
                "assets": [{"id": a["id"], "sha256": a["sha256"]} for a in preview["assets"]],
            })
        if seen_records != self.parent["records"] or seen_sources != self.sources or seen_assets != self.assets:
            raise PartitionError("partition_lineage_incomplete")
        return {
            "schema": LINEAGE_SCHEMA, "parent_sha256": self.parent["package_sha256"],
            "parent_manifest_sha256": self.parent["manifest_sha256"],
            "parent_batch_id": self.parent["batch_id"],
            "ordered_record_ids": [r["id"] for r in self.parent["records"]],
            "part_count": len(parts), "parts": lines,
            "status": "PARTITIONED_REQUIRES_NATIVE_SCAN_AND_REVIEW",
            "scanner_clearance": False, "scientific_approval": False,
            "publication_authorized": False, "source_rights_verified": False,
        }


def partition_bundle(raw):
    """Return PartitionResult; caller must retain parent, parts, private lineage.

    Deterministic within the pinned ZIP implementation. Parts are consecutive
    whole-record groups, not arbitrary byte chunks. Native storage has a global
    capacity: this cap is only a structural maximum, not a statement of live
    capacity. No data is written or scanned here.
    """
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_ZIP:
        raise ArchiveError("archive_size")
    partition = _Partition(raw)
    parts = partition.split()
    if not 1 <= len(parts) <= MAX_PARTS:
        raise PartitionError("native_part_count")
    return PartitionResult(parts, partition.verify(parts))


def verify_partition_transfer(*, parent, expected_parent_sha256, parts, lineage):
    """Recheck a received partition against separately pinned original bytes.

    The parent must be retained separately and the digest obtained from its
    authorized sender, not copied from the received lineage. All parts must be
    in the original order. This offline technical result does not imply trust,
    scanner clearance, scientific review, admission, or source-use rights.
    """
    from apps.written_archive import contract
    from apps.written_archive.bulk_contract import validate_envelope

    if (type(parent) is not bytes or not 1 <= len(parent) <= MAX_ZIP
            or type(expected_parent_sha256) is not str
            or contract.HEX.fullmatch(expected_parent_sha256) is None
            or _sha(parent) != expected_parent_sha256):
        raise PartitionError("transfer_parent_pin_mismatch")
    supplied = validate_envelope(parts, lineage)
    if supplied["parent_sha256"] != expected_parent_sha256:
        raise PartitionError("transfer_parent_pin_mismatch")
    partition = _Partition(parent)
    derived = partition.verify(parts)
    if contract.canonical(supplied) != contract.canonical(derived):
        raise PartitionError("transfer_lineage_mismatch")
    return {
        "status": "TRANSFER_MATCH_REVIEW_REQUIRED",
        "parent_bytes_verified": True,
        "parent_sha256": expected_parent_sha256,
        "parent_manifest_sha256": derived["parent_manifest_sha256"],
        "lineage_sha256": contract.digest(contract.canonical(derived)),
        "part_count": len(parts),
        "record_count": len(partition.parent["records"]),
        "source_count": len(partition.sources),
        "asset_count": len(partition.assets),
        "scanner_clearance": False,
        "scientific_approval": False,
        "source_rights_verified": False,
        "publication_authorized": False,
    }

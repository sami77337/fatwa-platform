"""Pure, default-off verification of a proposed synthetic public dataset release.

No publication, export, file discovery, extraction, database, or permission write.
Callers must supply server-owned current release and redistribution review
snapshots, and a common atomic policy projection epoch.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date


class ReleaseError(ValueError):
    """Fixed safe codes, not potentially sensitive manifest/source values."""


_ID = re.compile(r"synthetic-[a-zA-Z0-9_-]{1,80}", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_PATH = re.compile(r"items/[0-9]{4}\.[a-z0-9]{1,5}", re.ASCII)
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
_MAX_MANIFEST = 128 * 1024
_MAX_TOTAL = 8 * 1024 * 1024
_MAX_ITEMS = 20
_MAX_FILES = 40
_KEYS = frozenset({
    "schema", "synthetic", "dataset_id", "version", "release_date",
    "previous_manifest_sha256", "description", "fields", "license_id",
    "license_terms_sha256", "items", "files",
})
_ITEM_KEYS = frozenset({
    "ordinal", "item_id", "source_id", "source_version", "source_sha256", "file_paths",
})
_FILE_KEYS = frozenset({"path", "size", "sha256"})


@dataclass(frozen=True)
class FilePin:
    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class ReleaseGrant:
    manifest_sha256: str
    dataset_id: str
    version: int
    author_id: str
    reviewer_id: str
    revision: int
    approved: bool
    reviewer_current: bool
    expires_at: int


@dataclass(frozen=True)
class ItemGrant:
    manifest_sha256: str
    item_id: str
    source_id: str
    source_version: int
    source_sha256: str
    license_id: str
    license_terms_sha256: str
    revision: int
    public_version_current: bool
    redistribute_metadata: bool
    redistribute_files: tuple[FilePin, ...]
    expires_at: int


@dataclass(frozen=True)
class Verification:
    manifest_sha256: str
    dataset_id: str
    version: int
    release_date: str
    item_count: int
    file_count: int
    total_bytes: int

    @property
    def published(self) -> bool:
        return False


def _require(condition, code):
    if not condition:
        raise ReleaseError(code)


def _id(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def _path(value):
    return type(value) is str and _PATH.fullmatch(value) is not None


def _version(value):
    return type(value) is int and 1 <= value <= 2**53 - 1


def _date(value):
    if type(value) is not str or _DATE.fullmatch(value) is None:
        raise ReleaseError("invalid_release_date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ReleaseError("invalid_release_date") from None


def _wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _parse(raw):
    _require(type(raw) is bytes and 1 <= len(raw) <= _MAX_MANIFEST, "manifest_size")
    try:
        manifest = json.loads(raw.decode("utf-8"))
        canonical = _wire(manifest)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ReleaseError("invalid_manifest") from None
    _require(raw == canonical and type(manifest) is dict and set(manifest) == _KEYS,
             "invalid_manifest_schema")
    _require(manifest["schema"] == "fatwa.public-dataset-release.v1"
             and manifest["synthetic"] is True
             and _id(manifest["dataset_id"]) and _version(manifest["version"])
             and _id(manifest["license_id"]) and _digest(manifest["license_terms_sha256"]),
             "invalid_manifest_identity")
    _date(manifest["release_date"])
    description = manifest["description"]
    _require(type(description) is str and 1 <= len(description) <= 160
             and description.startswith("Synthetic ")
             and not any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in description),
             "invalid_description")
    fields = manifest["fields"]
    _require(type(fields) is list and 1 <= len(fields) <= 20
             and all(_id(field) for field in fields) and fields == sorted(set(fields)),
             "invalid_field_scope")
    return manifest


def _previous(manifest, previous):
    if manifest["version"] == 1:
        _require(previous is None and manifest["previous_manifest_sha256"] is None,
                 "invalid_initial_version")
    else:
        _require(type(previous) is Verification
                 and _digest(previous.manifest_sha256)
                 and _id(previous.dataset_id) and previous.dataset_id == manifest["dataset_id"]
                 and _version(previous.version)
                 and manifest["version"] == previous.version + 1
                 and manifest["previous_manifest_sha256"] == previous.manifest_sha256
                 and _date(manifest["release_date"]) >= _date(previous.release_date),
                 "invalid_predecessor")


def _files(entries, files):
    _require(type(entries) is list and 1 <= len(entries) <= _MAX_FILES,
             "invalid_file_scope")
    _require(type(files) is dict and len(files) == len(entries), "file_set_mismatch")
    pins = {}
    total = 0
    for f in entries:
        _require(type(f) is dict and set(f) == _FILE_KEYS
                 and _path(f["path"]) and f["path"] not in pins
                 and type(f["size"]) is int and 1 <= f["size"] <= _MAX_TOTAL
                 and _digest(f["sha256"]), "invalid_file_pin")
        raw = files.get(f["path"])
        _require(type(raw) is bytes and len(raw) == f["size"]
                 and _sha(raw) == f["sha256"], "file_integrity")
        total += len(raw)
        _require(total <= _MAX_TOTAL, "file_size_bound")
        pins[f["path"]] = FilePin(f["path"], f["size"], f["sha256"])
    _require(list(pins) == sorted(pins) and set(files) == set(pins), "file_set_or_order")
    return pins, total


def _items(entries, pins):
    _require(type(entries) is list and 1 <= len(entries) <= _MAX_ITEMS,
             "invalid_item_scope")
    items = {}
    source_versions = {}
    consumed = set()
    for ordinal, item in enumerate(entries, 1):
        _require(type(item) is dict and set(item) == _ITEM_KEYS
                 and type(item["ordinal"]) is int and item["ordinal"] == ordinal
                 and _id(item["item_id"]) and item["item_id"] not in items
                 and _id(item["source_id"]) and _version(item["source_version"])
                 and _digest(item["source_sha256"]), "invalid_item_identity")
        source_version = (item["source_id"], item["source_version"])
        # A single exact immutable source version has one source identity.
        # Distinct files can share that version; their individual byte pins
        # are separate from the source version digest.
        _require(source_versions.setdefault(source_version, item["source_sha256"])
                 == item["source_sha256"], "source_version_digest_conflict")
        paths = item["file_paths"]
        _require(type(paths) is list and 1 <= len(paths) <= _MAX_FILES
                 and all(_path(p) and p in pins and p not in consumed for p in paths)
                 and paths == sorted(set(paths)), "invalid_item_file_scope")
        consumed.update(paths)
        items[item["item_id"]] = tuple(pins[p] for p in paths)
    _require(consumed == set(pins), "unassigned_file")
    return items


def _read(callback, *args):
    try:
        return callback(*args)
    except Exception:
        raise ReleaseError("authority_unavailable") from None


def _release(grant, manifest, identity, now):
    _require(type(grant) is ReleaseGrant
             and _digest(grant.manifest_sha256) and grant.manifest_sha256 == identity
             and _id(grant.dataset_id) and grant.dataset_id == manifest["dataset_id"]
             and _version(grant.version) and grant.version == manifest["version"]
             and _id(grant.author_id) and _id(grant.reviewer_id)
             and grant.author_id != grant.reviewer_id and _version(grant.revision)
             and grant.approved is True and grant.reviewer_current is True
             and type(grant.expires_at) is int and now < grant.expires_at <= 2**53 - 1,
             "release_review_required")


def _item(grant, item, manifest, identity, files, now):
    _require(type(grant) is ItemGrant and _digest(grant.manifest_sha256)
             and grant.manifest_sha256 == identity
             and _id(grant.item_id) and grant.item_id == item["item_id"]
             and _id(grant.source_id) and grant.source_id == item["source_id"]
             and _version(grant.source_version)
             and grant.source_version == item["source_version"]
             and _digest(grant.source_sha256) and grant.source_sha256 == item["source_sha256"]
             and _id(grant.license_id) and grant.license_id == manifest["license_id"]
             and _digest(grant.license_terms_sha256)
             and grant.license_terms_sha256 == manifest["license_terms_sha256"]
             and _version(grant.revision) and grant.public_version_current is True
             and grant.redistribute_metadata is True
             and type(grant.redistribute_files) is tuple
             and all(type(pin) is FilePin and _path(pin.path) and type(pin.size) is int
                     and _digest(pin.sha256) for pin in grant.redistribute_files)
             and grant.redistribute_files == files
             and type(grant.expires_at) is int and now < grant.expires_at <= 2**53 - 1,
             "redistribution_review_required")


def _clock(current):
    _require(callable(current), "invalid_verification_clock")
    value = _read(current)
    _require(type(value) is int and 0 <= value < 2**53, "invalid_verification_clock")
    return value


def verify(raw: bytes, files: dict[str, bytes], *, release_current, item_current,
           projection_epoch, previous: Verification | None = None, now,
           enabled: bool = False, synthetic: bool = False) -> Verification:
    """Check exact versioned bytes and separately approved redistribution scope.

    `previous` is the retained trusted prior head supplied by the integration,
    not a standalone authorization. The verifier cannot enforce current DB CAS
    or backup rollback. `projection_epoch` must jointly track all live approvals,
    exact source-publication state, license, identity, and expiry across all
    callback results; a static/unversioned provider is not an eligible adapter.
    `now` must read the authoritative clock on each call, not a precomputed
    timestamp. Finite grant expiry is checked again at receipt construction.
    """
    _require(enabled is True and synthetic is True, "dataset_verifier_disabled")
    started_at = _clock(now)
    manifest = _parse(raw)
    _previous(manifest, previous)
    identity = _sha(raw)
    _require(type(files) is dict and 1 <= len(files) <= _MAX_FILES
             and all(_path(path) and type(data) is bytes for path, data in files.items()),
             "invalid_file_container")
    snapshot = files.copy()
    pins, size = _files(manifest["files"], snapshot)
    items = _items(manifest["items"], pins)

    epoch = _read(projection_epoch)
    _require(_version(epoch), "invalid_projection_epoch")
    approval = _read(release_current)
    _release(approval, manifest, identity, started_at)
    verified = {}
    for item in manifest["items"]:
        identifier = item["item_id"]
        grant = _read(item_current, identifier)
        _item(grant, item, manifest, identity, items[identifier], started_at)
        verified[identifier] = grant

    # Recheck explicitly, then compare the shared version after all policy
    # callbacks. Repeat reads alone cannot detect cross-callback revocation.
    current_release = _read(release_current)
    _release(current_release, manifest, identity, started_at)
    _require(current_release == approval, "release_review_changed")
    for item in manifest["items"]:
        identifier = item["item_id"]
        grant = _read(item_current, identifier)
        _item(grant, item, manifest, identity, items[identifier], started_at)
        _require(grant == verified[identifier], "redistribution_review_changed")
    final_epoch = _read(projection_epoch)
    _require(_version(final_epoch) and final_epoch == epoch, "authority_changed")
    _require(len(files) == len(snapshot)
             and all(_path(path) and type(data) is bytes for path, data in files.items())
             and files == snapshot, "file_snapshot_changed")
    # Finite deadlines expire without a durable policy write. Sample the live
    # clock after policy callbacks and byte checks, independently of the epoch.
    final_time = _clock(now)
    _require(final_time >= started_at, "verification_clock_regressed")
    _require(final_time < approval.expires_at, "release_review_required")
    _require(all(final_time < grant.expires_at for grant in verified.values()),
             "redistribution_review_required")
    return Verification(identity, manifest["dataset_id"], manifest["version"],
                        manifest["release_date"], len(items), len(pins), size)

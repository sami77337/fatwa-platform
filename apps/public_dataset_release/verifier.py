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


@dataclass(frozen=True)
class TransitionInspection:
    """Bounded metadata counts; no previous source ID, file path or payload."""

    verification: Verification
    previous_manifest_sha256: str | None
    sources_added: int
    sources_removed: int
    sources_retained: int
    items_added: int
    items_removed: int
    items_changed: int
    items_unchanged: int
    files_added: int
    files_removed: int
    files_changed: int
    files_unchanged: int
    fields_added: int
    fields_removed: int
    license_changed: bool

    @property
    def published(self) -> bool:
        return False

    @property
    def previous_release_authenticated(self) -> bool:
        # A caller-supplied historical receipt is not durable release evidence.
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
    return _verify(raw, files, release_current=release_current, item_current=item_current,
                   projection_epoch=projection_epoch, previous=previous, now=now,
                   enabled=enabled, synthetic=synthetic)


def _snapshot_files(files):
    _require(type(files) is dict and 1 <= len(files) <= _MAX_FILES
             and all(_path(path) and type(data) is bytes for path, data in files.items()),
             "invalid_file_container")
    return files.copy()


def _same_files(files, snapshot):
    return (type(files) is dict and len(files) == len(snapshot)
            and all(_path(path) and type(data) is bytes for path, data in files.items())
            and files == snapshot)


def _verify(raw, files, *, release_current, item_current, projection_epoch, previous,
            now, enabled, synthetic, inspection=None):
    _require(enabled is True and synthetic is True, "dataset_verifier_disabled")
    started_at = _clock(now)
    manifest = _parse(raw)
    _previous(manifest, previous)
    identity = _sha(raw)
    snapshot = _snapshot_files(files)
    pins, size = _files(manifest["files"], snapshot)
    items = _items(manifest["items"], pins)

    epoch = _read(projection_epoch)
    _require(_version(epoch), "invalid_projection_epoch")
    if inspection is not None:
        _require(inspection.epoch == epoch, "authority_changed")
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
    if inspection is not None:
        # Finish the historical head callback before the shared final epoch.
        inspection.recheck_head()
    final_epoch = _read(projection_epoch)
    _require(_version(final_epoch) and final_epoch == epoch, "authority_changed")
    if inspection is not None:
        # Only pure bounded byte comparisons remain after all authority callbacks.
        inspection.check_bytes()
    _require(_same_files(files, snapshot), "file_snapshot_changed")
    # Finite deadlines expire without a durable policy write. Sample the live
    # clock after policy callbacks and byte checks, independently of the epoch.
    final_time = _clock(now)
    _require(final_time >= started_at, "verification_clock_regressed")
    _require(final_time < approval.expires_at, "release_review_required")
    _require(all(final_time < grant.expires_at for grant in verified.values()),
             "redistribution_review_required")
    if inspection is not None:
        # The clock seam must be pure; still compare byte containers once
        # more, without any additional callbacks or source reads.
        inspection.check_bytes()
    return Verification(identity, manifest["dataset_id"], manifest["version"],
                        manifest["release_date"], len(items), len(pins), size)


def _inspect_bytes(raw, files):
    manifest = _parse(raw)
    snapshot = _snapshot_files(files)
    pins, size = _files(manifest["files"], snapshot)
    items = _items(manifest["items"], pins)
    receipt = Verification(_sha(raw), manifest["dataset_id"], manifest["version"],
                           manifest["release_date"], len(items), len(pins), size)
    return manifest, pins, snapshot, receipt


def _same_receipt(actual, expected):
    if expected is None:
        return actual is None
    return (
        type(actual) is Verification
        and type(actual.manifest_sha256) is str
        and type(actual.dataset_id) is str
        and type(actual.release_date) is str
        and all(type(value) is int for value in (
            actual.version, actual.item_count, actual.file_count, actual.total_bytes,
        ))
        and actual == expected
    )


@dataclass(frozen=True)
class _InspectionScope:
    epoch: int
    previous_current: object
    previous: Verification | None
    previous_files: dict | None
    previous_snapshot: dict | None
    files: dict
    snapshot: dict

    def recheck_head(self):
        current = _read(self.previous_current)
        _require(_same_receipt(current, self.previous), "predecessor_changed")

    def check_bytes(self):
        _require(_same_files(self.files, self.snapshot), "file_snapshot_changed")
        if self.previous_snapshot is not None:
            _require(_same_files(self.previous_files, self.previous_snapshot),
                     "predecessor_file_snapshot_changed")


def _delta(before, after):
    shared = set(before) & set(after)
    changed = sum(before[key] != after[key] for key in shared)
    return len(set(after) - set(before)), len(set(before) - set(after)), changed, len(shared) - changed


def _source_versions(manifest):
    return {(item["source_id"], item["source_version"]): item["source_sha256"]
            for item in manifest["items"]}


def inspect_transition(raw: bytes, files: dict[str, bytes], *, previous_current,
                       previous_raw: bytes | None = None,
                       previous_files: dict[str, bytes] | None = None,
                       release_current, item_current, projection_epoch, now,
                       enabled: bool = False, synthetic: bool = False) -> TransitionInspection:
    """Inspect exact supplied predecessor and candidate bytes, not a release.

    previous_current is a server-owned callback supplying the independently
    pinned current historical receipt (or None for a genuinely initial version).
    The common atomic projection epoch must additionally cover that head.
    This cannot authenticate a historical release or durable head, determine
    actual redistribution rights, or recall externally distributed copies.
    No original files, source identities, paths, or rights records are returned.
    """
    _require(enabled is True and synthetic is True, "dataset_verifier_disabled")
    _require(callable(now), "invalid_verification_clock")
    manifest, pins, snapshot, expected = _inspect_bytes(raw, files)
    epoch = _read(projection_epoch)
    _require(_version(epoch), "invalid_projection_epoch")
    previous = _read(previous_current)
    _previous(manifest, previous)
    old_snapshot = None
    if previous is None:
        _require(previous_raw is None and previous_files is None, "unexpected_predecessor_bytes")
        old = {"items": [], "fields": []}
        old_pins = {}
    else:
        old, old_pins, old_snapshot, prior_receipt = _inspect_bytes(previous_raw, previous_files)
        _require(_same_receipt(previous, prior_receipt), "predecessor_identity_mismatch")
        # Retain our own exact reconstruction rather than an authority-owned
        # object whose implementation might overwrite its fields later.
        previous = prior_receipt
        _require(
            (old["version"] == 1 and old["previous_manifest_sha256"] is None)
            or (old["version"] > 1 and _digest(old["previous_manifest_sha256"])),
            "invalid_predecessor",
        )
    old_sources, sources = _source_versions(old), _source_versions(manifest)
    source_shared = set(old_sources) & set(sources)
    _require(all(old_sources[key] == sources[key] for key in source_shared),
             "source_version_digest_conflict")
    item_delta = _delta({item["item_id"]: item for item in old["items"]},
                        {item["item_id"]: item for item in manifest["items"]})
    file_delta = _delta(old_pins, pins)
    field_added = len(set(manifest["fields"]) - set(old["fields"]))
    field_removed = len(set(old["fields"]) - set(manifest["fields"]))
    license_changed = previous is not None and any(
        manifest[key] != old[key] for key in ("license_id", "license_terms_sha256")
    )
    scope = _InspectionScope(epoch, previous_current, previous, previous_files,
                             old_snapshot, files, snapshot)
    receipt = _verify(raw, files, release_current=release_current, item_current=item_current,
                      projection_epoch=projection_epoch, previous=previous, now=now,
                      enabled=enabled, synthetic=synthetic, inspection=scope)
    _require(_same_receipt(receipt, expected), "file_snapshot_changed")
    return TransitionInspection(
        receipt, previous.manifest_sha256 if previous else None,
        len(set(sources) - set(old_sources)), len(set(old_sources) - set(sources)), len(source_shared),
        *item_delta, *file_delta, field_added, field_removed, license_changed,
    )

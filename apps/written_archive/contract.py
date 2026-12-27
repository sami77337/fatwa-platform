"""Pure identity/index contract. A normalized record is not a scientific decision."""
import json
import re
from hashlib import sha256

from apps.upload_security.contract import MAX_BYTES
from tools.written_fatwa_preview.archive_word import ArchiveError

SCHEMA = "written-fatwa-bundle-preview.v1"
NAMESPACE = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}\Z")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z")
HEX = re.compile(r"[a-f0-9]{64}\Z")
MAX_RECORDS = 1000
MAX_BATCHES = 32
MAX_PREVIEW = 2 * 1024 * 1024


def require(value, code="archive_integrity"):
    if not value:
        raise ArchiveError(code)


def namespace(value):
    # Explicit, authority-scoped lower-case namespace. Never infer one from batch_id.
    require(type(value) is str and NAMESPACE.fullmatch(value), "archive_namespace")
    return value


def identifier(value):
    require(type(value) is str and ID.fullmatch(value), "archive_id")
    return value


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def derive_index(raw, preview):
    require(type(raw) is bytes and 1 <= len(raw) <= MAX_BYTES)
    require(
        type(preview) is dict
        and preview.get("schema") == SCHEMA
        and preview.get("package_sha256") == sha256(raw).hexdigest()
        and type(preview.get("manifest_sha256")) is str
        and HEX.fullmatch(preview["manifest_sha256"])
        and preview.get("publication_authorized") is False
        and preview.get("scientific_approval") is False
        and preview.get("source_rights_verified") is False
        and preview.get("status") == "REVIEW_REQUIRED"
        and type(preview.get("records")) is list
        and 1 <= len(preview["records"]) <= MAX_RECORDS
        and type(preview.get("sources")) is list
        and type(preview.get("assets")) is list
    )
    identifier(preview.get("batch_id"))
    require(len(canonical(preview).encode()) <= MAX_PREVIEW)
    seen, entries = set(), []
    for ordinal, value in enumerate(preview["records"], 1):
        require(type(value) is dict and value.get("status") == "REVIEW_REQUIRED")
        source_row_id = identifier(value.get("id"))
        require(source_row_id not in seen, "archive_duplicate_row")
        seen.add(source_row_id)
        payload = canonical(value)
        entries.append({
            "ordinal": ordinal,
            "source_row_id": source_row_id,
            "record_payload": payload,
            "record_sha256": digest(payload),
        })
    return entries

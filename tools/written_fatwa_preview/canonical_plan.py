"""Offline synthetic-only historical fatwa -> canonical import feasibility plan.

No database/session, scanner verdict, authority, requester, actor, Case or
Decision is created. The plan is a structural handoff, never executable
approval. Original supplied blocks and reference pins remain unchanged.
"""
import io
import zipfile
from hashlib import sha256

from apps.upload_security.contract import MAX_BYTES, MAX_FILES
from apps.written_archive import contract
from .archive_word import ArchiveError
from .bundle import _members, read_bundle
from .native_preflight import NATIVE_MAX_PIXELS

SCHEMA = "written-fatwa-canonical-plan.v1"
MAX_SELECTED = 20
# Current casework.services.MAX_TEXT; deliberately fail closed if an adapter
# later needs a higher limit. This pure module imports no Django services.
MAX_CASE_TEXT = 16000


def _hash(value):
    contract.require(type(value) is str and contract.HEX.fullmatch(value), "plan_invalid_hash")
    return value


def _candidate(blocks):
    # No inferred paragraph separator, dropped image, or altered whitespace.
    if len(blocks) != 1 or blocks[0]["type"] != "text":
        return None
    value = blocks[0]["text"]
    if (not value.strip() or len(value) > MAX_CASE_TEXT or "\x00" in value
            or any(0xD800 <= ord(c) <= 0xDFFF for c in value)):
        return None
    return value


def _preview(raw):
    contract.require(type(raw) is bytes and 1 <= len(raw) <= MAX_BYTES, "plan_native_size")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = _members(archive)
            contract.require(len(members) <= MAX_FILES - 1 and
                             sum(member.file_size for member in members.values()) <= MAX_BYTES,
                             "plan_native_expanded_size")
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        raise ArchiveError("plan_archive_invalid") from exc
    preview = read_bundle(raw, native_pixel_budget=NATIVE_MAX_PIXELS)
    return preview, contract.derive_index(raw, preview)


def build_plan(*, raw, namespace, producer_batch_id, expected_raw_sha256, selection,
               synthetic_fixtures_only=False):
    """Only exact selected records may be planned; no source/right assertions accepted."""
    contract.require(synthetic_fixtures_only is True, "plan_synthetic_required")
    namespace = contract.namespace(namespace)
    producer_batch_id = contract.identifier(producer_batch_id)
    _hash(expected_raw_sha256)
    contract.require(type(raw) is bytes and 1 <= len(raw) <= MAX_BYTES
                     and sha256(raw).hexdigest() == expected_raw_sha256, "plan_raw_mismatch")
    contract.require(type(selection) is list and 1 <= len(selection) <= MAX_SELECTED,
                     "plan_selection_bound")
    selected = {}
    for item in selection:
        contract.require(type(item) is dict and set(item) == {"source_row_id", "record_sha256"},
                         "plan_selection_shape")
        ident = contract.identifier(item["source_row_id"])
        contract.require(ident not in selected, "plan_duplicate_row")
        selected[ident] = _hash(item["record_sha256"])
    preview, index = _preview(raw)
    contract.require(preview["batch_id"] == producer_batch_id, "plan_batch_mismatch")
    by_id = {row["source_row_id"]: row for row in index}
    records = []
    for ident, expected_digest in selected.items():
        row = by_id.get(ident)
        contract.require(row is not None and row["record_sha256"] == expected_digest, "plan_record_mismatch")
        record = preview["records"][row["ordinal"] - 1]
        q, a = _candidate(record["question"]), _candidate(record["answer"])
        assets_used = {block["asset_id"] for section in ("question", "answer")
                       for block in record[section] if block["type"] == "image"}
        assets = [asset for asset in preview["assets"] if asset["id"] in assets_used]
        refs = [record["source"], *(asset["source"] for asset in assets),
                *(citation["source"] for citation in record["citations"])]
        if record["recording"] is not None:
            refs.append(record["recording"]["source"])
        sources_used = {ref["source_id"] for ref in refs if ref is not None}
        sources = [source for source in preview["sources"] if source["id"] in sources_used]
        holds = []
        if q is None: holds.append("QUESTION_NOT_LOSSLESS_SCALAR")
        if a is None: holds.append("ANSWER_NOT_LOSSLESS_SCALAR")
        if record["source"] is None: holds.append("MISSING_EDITED_SOURCE")
        records.append({
            "source_row_id": ident,
            "ordinal": row["ordinal"],
            "record_sha256": expected_digest,
            "logical_source_key": contract.digest(contract.canonical([namespace, ident])),
            "source_record": record,
            "assets": assets, "sources": sources,
            "scalar_candidate": None if holds else {"original_question": q, "historical_answer_text": a},
            "structural_holds": holds,
            "source_issues": record["issues"],
            "historic_authorship": "UNVERIFIED_NO_ATTRIBUTION_ASSIGNED",
            "staff_answer_author": None, "requester_identity": None,
            "state": "HELD_FOR_MAPPING" if holds else "TEXT_FIT_ONLY",
        })
    plan = {
        "schema": SCHEMA, "namespace": namespace, "producer_batch_id": producer_batch_id,
        "raw_sha256": expected_raw_sha256, "manifest_sha256": preview["manifest_sha256"],
        "records": records,
        "gates": {
            "native_historical_intake": "NOT_AVAILABLE",
            "current_archive_access": "NOT_ESTABLISHED",
            "current_exact_scan": "NOT_ESTABLISHED",
            "independent_import_review": "NOT_ESTABLISHED",
            "historical_authorship": "NOT_ESTABLISHED",
            "source_rights": "NOT_ESTABLISHED",
            "scientific_review": "NOT_ESTABLISHED",
        },
        "case_creation_authorized": False, "answer_creation_authorized": False,
        "scientific_approval": False, "publication_authorized": False,
        "source_rights_verified": False,
        "status": "PLAN_ONLY_REVIEW_REQUIRED",
    }
    payload = contract.canonical(plan)
    contract.require(len(payload.encode()) <= contract.MAX_PREVIEW, "plan_output_bound")
    return {**plan, "plan_sha256": contract.digest(payload)}


def validate_plan(plan, **request):
    """Re-derive exact plan and reject any tampering or speculative authority fields."""
    expected = build_plan(**request)
    try:
        contract.require(type(plan) is dict and contract.canonical(plan) == contract.canonical(expected),
                         "plan_changed")
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ArchiveError("plan_changed") from exc
    return expected

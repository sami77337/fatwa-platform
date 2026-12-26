"""Pure developer proof for a fabricated ASR receipt-to-review worksheet.

There is deliberately no audio decoder, provider, CLI, file-system access,
application import, worker, storage, or submission API. The in-memory fixture
markers are not real audio/model bytes. Hashes bind only the supplied synthetic
receipt values and do not prove processing permission or human acceptance.
"""

from hashlib import sha256

FIXTURE_BYTES = b"fatwa-dev-asr-fabricated-non-audio-v1"
FIXTURE_MODEL_BYTES = b"fatwa-dev-asr-fabricated-non-model-v1"
FIXTURE_DURATION_MS = 1000
MAX_TEXT_CHARS = 10000
MAX_DIAGNOSTICS = 64
REQUIRED_KEYS = frozenset(
    {
        "schema",
        "fixture_kind",
        "fixture_sha256",
        "model_sha256",
        "observed_text",
        "observed_text_sha256",
    }
)
DIAGNOSTIC_KEYS = frozenset({"start_ms", "end_ms", "observed_text"})


class WorksheetError(ValueError):
    """A synthetic worksheet cannot be constructed."""


def _literal(value):
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_TEXT_CHARS or not value.strip():
        raise WorksheetError("expected nonempty bounded literal text")
    try:
        return value.encode("utf-8")
    except UnicodeError as exc:
        raise WorksheetError("invalid Unicode literal") from exc


def review_worksheet(
    fixture: bytes, receipt: dict, *, synthetic_fixture_only: bool = False
) -> dict:
    """Build a review worksheet only after explicit, fixed-fixture opt-in.

    The result suggests text for a later manual review; it cannot supply
    application mutation parameters. Time observations remain unverified and
    never become approved or auto-populated source segments. A human separately
    checks original media, chooses reason/change kind, and uses the existing
    authorized workflow. This helper has no such workflow or permissions.
    """
    if synthetic_fixture_only is not True or type(fixture) is not bytes or fixture != FIXTURE_BYTES:
        raise WorksheetError("fixed fabricated fixture opt-in required")
    if type(receipt) is not dict or set(receipt) not in (
        REQUIRED_KEYS,
        REQUIRED_KEYS | {"diagnostics"},
    ):
        raise WorksheetError("unexpected receipt fields")
    if (
        receipt["schema"] != "asr-synthetic-receipt.v1"
        or receipt["fixture_kind"] != "FABRICATED_NON_AUDIO"
        or receipt["fixture_sha256"] != sha256(fixture).hexdigest()
        or receipt["model_sha256"] != sha256(FIXTURE_MODEL_BYTES).hexdigest()
    ):
        raise WorksheetError("fixture receipt identity mismatch")
    text = receipt["observed_text"]
    digest = sha256(_literal(text)).hexdigest()
    if receipt["observed_text_sha256"] != digest:
        raise WorksheetError("observed text digest mismatch")
    diagnostics = receipt.get("diagnostics", [])
    if type(diagnostics) is not list or len(diagnostics) > MAX_DIAGNOSTICS:
        raise WorksheetError("invalid diagnostic list")
    detached = []
    for row in diagnostics:
        if type(row) is not dict or set(row) != DIAGNOSTIC_KEYS:
            raise WorksheetError("unexpected diagnostic fields")
        start, end = row["start_ms"], row["end_ms"]
        if (
            type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= FIXTURE_DURATION_MS
        ):
            raise WorksheetError("invalid diagnostic time range")
        _literal(row["observed_text"])
        detached.append({"start_ms": start, "end_ms": end, "observed_text": row["observed_text"]})
    return {
        "schema": "asr-synthetic-review-worksheet.v1",
        "status": "DRAFT_FOR_MANUAL_REVIEW",
        "fixture_kind": "FABRICATED_NON_AUDIO",
        "fixture_sha256": receipt["fixture_sha256"],
        "model_sha256": receipt["model_sha256"],
        "observed_text": text,
        "observed_text_sha256": digest,
        "unverified_time_diagnostics": detached,
        "suggested_manual_fields": {"text": text, "segments": []},
        "approved": False,
        "persisted": False,
        "warnings": [
            "Fabricated non-audio fixture only; no provider or source permission verified.",
            "Machine text may change meaning. Independent human review is required.",
            "Diagnostic times are unverified; no application segments have been created.",
            "No reason, change kind, case identity, recording identity or submission supplied.",
        ],
    }

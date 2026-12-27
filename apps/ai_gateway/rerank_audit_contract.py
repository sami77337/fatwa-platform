"""Strict metadata projection for the durable synthetic rerank ledger."""

import json
import re
from hashlib import sha256
from uuid import UUID

from .contract import ProviderSpec
from .rerank_contract import HEX, PROMPT_VERSION, SCHEMA_VERSION, TASK, TASK_VERSION, AuditEvent

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
FINAL = ("SUCCEEDED", "ABSTAINED", "PROVIDER_FAILED", "OUTPUT_REJECTED", "REVOKED", "ABORTED")
NEGATIVE_TERMINAL = ("REVOKED", "ABORTED")


def _uuid(value):
    try:
        if type(value) is str and str(UUID(value)) == value:
            return value
    except ValueError:
        pass
    raise ValueError("audit identity")


def _hex(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def audit_fields(event):
    """Produce the only persisted fields; no raw provider key, text, or rank IDs."""
    if type(event) is not AuditEvent:
        raise ValueError("audit event")
    if (event.task, event.task_version, event.prompt_version, event.schema_version) != (
        TASK, TASK_VERSION, PROMPT_VERSION, SCHEMA_VERSION,
    ):
        raise ValueError("audit task versions")
    spec = event.provider
    if (type(spec) is not ProviderSpec or spec.mode != "SYNTHETIC"
            or any(type(v) is not str or not IDENTIFIER.fullmatch(v)
                   for v in (spec.key, spec.model_id, spec.model_version, spec.adapter_version))):
        raise ValueError("audit provider pin")
    if not _hex(event.context_digest) or not _hex(event.batch_digest):
        raise ValueError("audit digest")
    if event.status not in ("ADMITTED", *FINAL):
        raise ValueError("audit status")
    if (event.status == "SUCCEEDED" and not _hex(event.rank_digest)) or (
        event.status != "SUCCEEDED" and event.rank_digest != ""
    ):
        raise ValueError("audit result digest")
    profile = json.dumps(
        [spec.key, spec.model_id, spec.model_version, spec.adapter_version, spec.mode],
        ensure_ascii=True, separators=(",", ":"),
    ).encode("ascii")
    return dict(
        attempt_id=_uuid(event.attempt_id),
        run_id=_uuid(event.run_id),
        batch_digest=event.batch_digest,
        context_digest=event.context_digest,
        task=event.task,
        task_version=event.task_version,
        prompt_version=event.prompt_version,
        schema_version=event.schema_version,
        model_id=spec.model_id,
        model_version=spec.model_version,
        adapter_version=spec.adapter_version,
        provider_mode=spec.mode,
        profile_digest=sha256(profile).hexdigest(),
        stage="ADMISSION" if event.status == "ADMITTED" else "FINAL",
        status=event.status,
        rank_digest=event.rank_digest,
    )

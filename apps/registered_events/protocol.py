"""Synthetic, metadata-only registered-event protocol (no transport/persistence).

Callers must supply the *server-owned* current subscription, approved public or
integration-scoped opaque resource alias, and keys. No automatic source hooks,
subscription registration, durable outbox, or HTTP routes exist here.
"""
import hashlib
import hmac
import json
import re
from dataclasses import dataclass, replace
from typing import Callable


class ProtocolError(ValueError):
    """Fixed safe error; errors never echo source values or keys."""


EVENT_TYPES = frozenset({"EXPORT_COMPLETED", "PUBLICATION_CHANGED"})
_ID = re.compile(r"synthetic-[a-zA-Z0-9_-]{1,80}", re.ASCII)
_DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
_EVENT_DOMAIN = b"fatwa-event.v1\0"
_ACK_DOMAIN = b"fatwa-event-ack.v1\0"
_STATE_DOMAIN = b"fatwa-event-state.v1\0"


@dataclass(frozen=True)
class SourceEvent:
    event_type: str
    resource: str
    version: int


@dataclass(frozen=True)
class Subscription:
    subscription_id: str
    revision: int
    event_type: str
    resource: str
    platform_key_id: str
    receiver_key_id: str
    expires_at: int


@dataclass(frozen=True)
class Delivery:
    source: SourceEvent
    subscription: Subscription
    event_id: str
    body: bytes
    signature: str
    state: str = "READY"
    attempt: int = 0
    ack_sha256: str = ""
    state_signature: str = ""

    @property
    def downstream_work_completed(self) -> bool:
        # Receipt acknowledgement is never proof of work on the other system.
        return False


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise ProtocolError(code)


def _id(value: object) -> bool:
    return type(value) is str and _ID.fullmatch(value) is not None


def _digest(value: object) -> bool:
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def _version(value: object) -> bool:
    return type(value) is int and 1 <= value <= 2**53 - 1


def _key(value: bytes) -> None:
    _require(type(value) is bytes and 32 <= len(value) <= 128, "invalid_key")


def _hmac_key_block(value: bytes) -> bytes:
    """Canonical effective SHA-256 HMAC key block, not a stored key or digest."""
    _key(value)
    if len(value) > hashlib.sha256().block_size:
        value = hashlib.sha256(value).digest()
    return value.ljust(hashlib.sha256().block_size, b"\x00")


def _wire(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def _sign(key: bytes, domain: bytes, body: bytes) -> str:
    _key(key)
    return hmac.new(key, domain + body, hashlib.sha256).hexdigest()


def _validate_source(source: SourceEvent) -> None:
    _require(
        type(source) is SourceEvent
        and type(source.event_type) is str
        and source.event_type in EVENT_TYPES
        and _id(source.resource)
        and _version(source.version),
        "invalid_source_event",
    )


def _validate_subscription(grant: Subscription, source: SourceEvent, now: int) -> None:
    _require(
        type(grant) is Subscription
        and _id(grant.subscription_id)
        and _version(grant.revision)
        and type(grant.event_type) is str
        and grant.event_type == source.event_type
        and _id(grant.resource)
        and grant.resource == source.resource
        and _id(grant.platform_key_id)
        and _id(grant.receiver_key_id)
        and grant.platform_key_id != grant.receiver_key_id
        and type(grant.expires_at) is int
        and now < grant.expires_at <= 2**53 - 1,
        "subscription_unavailable",
    )


def _scope(source: SourceEvent, current: Callable[[], Subscription | None], now: int,
           enabled: bool, synthetic: bool) -> Subscription:
    _require(enabled is True and synthetic is True, "event_protocol_disabled")
    _require(type(now) is int and 0 <= now < 2**53, "invalid_clock")
    _validate_source(source)
    try:
        grant = current()
    except Exception:
        raise ProtocolError("subscription_unavailable") from None
    _validate_subscription(grant, source, now)
    return grant


def _final(source: SourceEvent, pinned: Subscription, *, current, now, enabled, synthetic) -> None:
    grant = _scope(source, current, now, enabled, synthetic)
    _require(grant == pinned, "subscription_changed")


def _body(source: SourceEvent, grant: Subscription) -> tuple[str, bytes]:
    metadata = {
        "schema": "fatwa.registered-event.v1",
        "event_type": source.event_type,
        "resource": source.resource,
        "version": source.version,
        "subscription_id": grant.subscription_id,
        "subscription_revision": grant.revision,
        "platform_key_id": grant.platform_key_id,
    }
    event_id = hashlib.sha256(_EVENT_DOMAIN + _wire(metadata)).hexdigest()
    return event_id, _wire({**metadata, "event_id": event_id})


def _seal(delivery: Delivery, platform_key: bytes) -> Delivery:
    grant = delivery.subscription
    sealed = _wire({
        "event_id": delivery.event_id,
        "state": delivery.state,
        "attempt": delivery.attempt,
        "ack_sha256": delivery.ack_sha256,
        "receiver_key_id": grant.receiver_key_id,
        "expires_at": grant.expires_at,
    })
    return replace(delivery, state_signature=_sign(platform_key, _STATE_DOMAIN, sealed))


def prepare(source: SourceEvent, *, current, platform_key: bytes, now: int,
            enabled: bool = False, synthetic: bool = False) -> Delivery:
    """Construct an idempotent metadata envelope; not an actual event capture."""
    grant = _scope(source, current, now, enabled, synthetic)
    event_id, body = _body(source, grant)
    result = _seal(Delivery(source, grant, event_id, body,
                            _sign(platform_key, _EVENT_DOMAIN, body)), platform_key)
    _final(source, grant, current=current, now=now, enabled=enabled, synthetic=synthetic)
    return result


def _validate_delivery(delivery: Delivery, *, current, platform_key, now, enabled, synthetic):
    _require(type(delivery) is Delivery, "invalid_delivery")
    grant = _scope(delivery.source, current, now, enabled, synthetic)
    _require(grant == delivery.subscription, "subscription_changed")
    event_id, body = _body(delivery.source, grant)
    _require(
        delivery.event_id == event_id and type(delivery.body) is bytes and delivery.body == body
        and _digest(delivery.signature)
        and hmac.compare_digest(delivery.signature, _sign(platform_key, _EVENT_DOMAIN, body)),
        "invalid_event_envelope",
    )
    _require(
        type(delivery.state) is str
        and type(delivery.attempt) is int
        and ((delivery.state == "READY" and delivery.attempt == 0 and delivery.ack_sha256 == "")
             or (delivery.state in ("AWAITING_ACK", "UNKNOWN") and delivery.attempt == 1
                 and delivery.ack_sha256 == "")
             or (delivery.state == "ACKNOWLEDGED" and delivery.attempt == 1
                 and _digest(delivery.ack_sha256))),
        "invalid_delivery_state",
    )
    _require(_digest(delivery.state_signature) and hmac.compare_digest(
        delivery.state_signature, _seal(delivery, platform_key).state_signature),
        "invalid_state_signature")
    return grant


def reserve(delivery: Delivery, *, current, platform_key: bytes, now: int,
            enabled: bool = False, synthetic: bool = False) -> Delivery:
    """One explicit fixture attempt; never authorizes a real send."""
    grant = _validate_delivery(delivery, current=current, platform_key=platform_key,
                               now=now, enabled=enabled, synthetic=synthetic)
    _require(delivery.state == "READY", "reservation_not_allowed")
    result = _seal(replace(delivery, state="AWAITING_ACK", attempt=1), platform_key)
    _final(delivery.source, grant, current=current, now=now, enabled=enabled, synthetic=synthetic)
    return result


def mark_unknown(delivery: Delivery, *, current, platform_key: bytes, now: int,
                 enabled: bool = False, synthetic: bool = False) -> Delivery:
    """Conservatively mark uncertain attempt, never resend or claim failure."""
    grant = _validate_delivery(delivery, current=current, platform_key=platform_key,
                               now=now, enabled=enabled, synthetic=synthetic)
    _require(delivery.state in ("AWAITING_ACK", "UNKNOWN"), "unknown_not_allowed")
    result = _seal(replace(delivery, state="UNKNOWN"), platform_key)
    _final(delivery.source, grant, current=current, now=now, enabled=enabled, synthetic=synthetic)
    return result


def acknowledge(delivery: Delivery, *, raw: bytes, signature: str, current,
                platform_key: bytes, receiver_key: bytes, now: int,
                enabled: bool = False, synthetic: bool = False) -> Delivery:
    """Accept only a signed receipt of this exact uncertain/current attempt."""
    grant = _validate_delivery(delivery, current=current, platform_key=platform_key,
                               now=now, enabled=enabled, synthetic=synthetic)
    _require(delivery.state in ("AWAITING_ACK", "UNKNOWN", "ACKNOWLEDGED"),
             "acknowledgement_not_allowed")
    _key(receiver_key)
    _require(
        not hmac.compare_digest(_hmac_key_block(platform_key), _hmac_key_block(receiver_key)),
        "key_separation_required",
    )
    # Compare exact canonical bytes: unknown/duplicate fields, malformed JSON,
    # encodings and noncanonical input all fail without parsing attacker input.
    expected = _wire({
        "schema": "fatwa.registered-event-ack.v1",
        "event_id": delivery.event_id,
        "subscription_id": grant.subscription_id,
        "subscription_revision": grant.revision,
        "attempt": delivery.attempt,
        "receiver_key_id": grant.receiver_key_id,
        "status": "RECEIVED",
    })
    _require(type(raw) is bytes and raw == expected and _digest(signature)
             and hmac.compare_digest(signature, _sign(receiver_key, _ACK_DOMAIN, raw)),
             "invalid_acknowledgement")
    ack_hash = hashlib.sha256(_ACK_DOMAIN + raw).hexdigest()
    _require(delivery.state != "ACKNOWLEDGED" or delivery.ack_sha256 == ack_hash,
             "conflicting_acknowledgement")
    result = _seal(replace(delivery, state="ACKNOWLEDGED", ack_sha256=ack_hash), platform_key)
    _final(delivery.source, grant, current=current, now=now, enabled=enabled, synthetic=synthetic)
    return result


def stage(previous: Delivery | None, candidate: Delivery, *, current, platform_key: bytes,
          now: int, enabled: bool = False, synthetic: bool = False) -> Delivery:
    """Validate a stream cursor transition without writing or deleting records.

    The caller must retain the full existing history and atomically perform CAS
    against its actual head. A new event cannot replace an unresolved attempt;
    after rotation, a new explicit stream is required rather than scope rebinding.
    """
    grant = _validate_delivery(candidate, current=current, platform_key=platform_key,
                               now=now, enabled=enabled, synthetic=synthetic)
    _require(candidate.state == "READY", "only_ready_candidate_allowed")
    result = candidate
    if previous is not None:
        previous_grant = _validate_delivery(previous, current=current, platform_key=platform_key,
                                            now=now, enabled=enabled, synthetic=synthetic)
        _require(
            previous_grant == grant
            and previous.source.event_type == candidate.source.event_type
            and previous.source.resource == candidate.source.resource,
            "event_stream_changed",
        )
        if candidate.event_id == previous.event_id:
            result = previous
        else:
            _require(previous.state == "ACKNOWLEDGED"
                     and candidate.source.version > previous.source.version,
                     "stale_or_unresolved_event")
    _final(candidate.source, grant, current=current, now=now,
           enabled=enabled, synthetic=synthetic)
    return result

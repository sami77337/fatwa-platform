"""Pure signed record codec/replay for the synthetic registered-event ledger."""
import hashlib
import hmac
import json
from dataclasses import asdict, dataclass, field

from . import protocol as p


class LedgerError(ValueError):
    """Fixed safe denial code."""


DOMAIN = b"fatwa-event-ledger.v1\0"
MAX_ENTRIES = 64
MAX_PAYLOAD = 4096
ACTIONS = frozenset({"CAPTURE", "RESERVE", "UNKNOWN", "ACK"})
FIELDS = frozenset({
    "schema", "owner", "stream", "sequence", "previous_digest", "owner_revision",
    "occurred_at", "action", "delivery", "ack_body", "ack_signature",
})


@dataclass(frozen=True)
class Keys:
    platform: bytes = field(repr=False)
    receiver: bytes = field(repr=False)
    ledger: bytes = field(repr=False)


@dataclass(frozen=True)
class Head:
    sequence: int
    digest: str


@dataclass(frozen=True)
class Record:
    payload: str
    digest: str


@dataclass(frozen=True)
class View:
    owner: str
    stream: str
    head: Head
    delivery: p.Delivery | None = None
    owner_revision: int = 0
    occurred_at: int = 0


def require(condition, code):
    if not condition:
        raise LedgerError(code)


def validate_keys(keys):
    require(type(keys) is Keys, "event_ledger_keys_unavailable")
    values = (keys.platform, keys.receiver, keys.ledger)
    require(all(type(k) is bytes and 32 <= len(k) <= 128 for k in values),
            "event_ledger_keys_unavailable")
    effective = tuple(p._hmac_key_block(key) for key in values)
    require(
        not any(
            hmac.compare_digest(effective[i], effective[j])
            for i, j in ((0, 1), (0, 2), (1, 2))
        ),
        "event_ledger_keys_unavailable",
    )


def _digest(keys, raw):
    return hmac.new(keys.ledger, DOMAIN + raw, hashlib.sha256).hexdigest()


def _mapping(delivery):
    value = asdict(delivery)
    value["body"] = delivery.body.decode("ascii")
    return value


def _transition(view, *, action, source, event_id, ack_raw, ack_signature,
                subscription, now, keys):
    common = {"current": lambda: subscription, "platform_key": keys.platform,
              "now": now, "enabled": True, "synthetic": True}
    previous = view.delivery
    require(action in ACTIONS, "event_ledger_action_invalid")
    require(type(event_id) is str and event_id == (previous.event_id if previous else ""),
            "event_ledger_event_changed")
    if action != "ACK":
        require(ack_raw == b"" and ack_signature == "", "event_ledger_ack_unexpected")
    try:
        if action == "CAPTURE":
            require(type(source) is p.SourceEvent, "event_ledger_source_invalid")
            candidate = p.prepare(source, **common)
            return p.stage(previous, candidate, **common)
        require(previous is not None and source is None, "event_ledger_source_invalid")
        if action == "RESERVE":
            return p.reserve(previous, **common)
        if action == "UNKNOWN":
            return p.mark_unknown(previous, **common)
        return p.acknowledge(previous, raw=ack_raw, signature=ack_signature,
                             receiver_key=keys.receiver, **common)
    except p.ProtocolError:
        raise LedgerError("event_ledger_protocol_denied") from None


def _body(view, *, action, owner_revision, now, delivery, ack_raw, ack_signature):
    require(type(owner_revision) is int and p._version(owner_revision)
            and owner_revision >= view.owner_revision, "event_ledger_owner_revision_changed")
    require(type(now) is int and view.occurred_at <= now < 2**53, "event_ledger_clock_changed")
    return {
        "schema": "fatwa.event-ledger-record.v1", "owner": view.owner,
        "stream": view.stream, "sequence": view.head.sequence + 1,
        "previous_digest": view.head.digest, "owner_revision": owner_revision,
        "occurred_at": now, "action": action,
        "delivery": _mapping(delivery),
        "ack_body": ack_raw.decode("ascii"), "ack_signature": ack_signature,
    }


def build(view, *, action, owner, stream, owner_revision, subscription, now, keys,
          source=None, event_id="", ack_raw=b"", ack_signature=""):
    """Return one append-only record or None on exact idempotent replay.

    View must come from actual locked journal replay. The caller must perform
    durable CAS and not treat a freely constructed view as external authority.
    """
    validate_keys(keys)
    require(type(view) is View and p._id(owner) and p._id(stream)
            and owner == view.owner and stream == view.stream, "event_ledger_scope_invalid")
    require(type(action) is str and action in ACTIONS, "event_ledger_action_invalid")
    require(type(ack_raw) is bytes and len(ack_raw) <= 2048
            and type(ack_signature) is str, "event_ledger_ack_invalid")
    result = _transition(view, action=action, source=source, event_id=event_id,
                         ack_raw=ack_raw, ack_signature=ack_signature,
                         subscription=subscription, now=now, keys=keys)
    body = _body(view, action=action, owner_revision=owner_revision, now=now,
                 delivery=result, ack_raw=ack_raw, ack_signature=ack_signature)
    if result == view.delivery:
        return None
    require(view.head.sequence < MAX_ENTRIES, "event_ledger_capacity")
    raw = p._wire(body)
    require(len(raw) <= MAX_PAYLOAD, "event_ledger_payload_bound")
    return Record(raw.decode("ascii"), _digest(keys, raw))


def replay(records, *, owner, stream, keys):
    """Verify every row by exact protocol replay, not only its signed fields."""
    validate_keys(keys)
    require(p._id(owner) and p._id(stream), "event_ledger_scope_invalid")
    require(type(records) in (tuple, list) and len(records) <= MAX_ENTRIES,
            "event_ledger_capacity")
    view = View(owner, stream, Head(0, ""))
    for row in records:
        try:
            require(type(row) is Record and type(row.payload) is str
                    and 1 <= len(row.payload) <= MAX_PAYLOAD and p._digest(row.digest),
                    "event_ledger_record_invalid")
            raw = row.payload.encode("ascii")
            body = json.loads(raw)
            require(type(body) is dict and set(body) == FIELDS and p._wire(body) == raw
                    and hmac.compare_digest(row.digest, _digest(keys, raw)),
                    "event_ledger_record_invalid")
            # The stored subscription is historical evidence only. Current
            # authority is separately checked by the durable service.
            saved = body["delivery"]
            grant = p.Subscription(**saved["subscription"])
            source = p.SourceEvent(**saved["source"]) if body["action"] == "CAPTURE" else None
            expected = build(
                view, action=body["action"], owner=owner, stream=stream, keys=keys,
                owner_revision=body["owner_revision"], subscription=grant,
                now=body["occurred_at"], source=source,
                event_id=view.delivery.event_id if view.delivery else "",
                ack_raw=body["ack_body"].encode("ascii"), ack_signature=body["ack_signature"],
            )
            require(expected == row, "event_ledger_replay_mismatch")
            # Exact byte comparison above binds all metadata and signed state.
            delivery = p.Delivery(
                source=p.SourceEvent(**saved["source"]),
                subscription=grant,
                **{key: value for key, value in saved.items()
                   if key not in ("source", "subscription", "body")},
                body=saved["body"].encode("ascii"),
            )
            view = View(owner, stream, Head(body["sequence"], row.digest), delivery,
                        body["owner_revision"], body["occurred_at"])
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
            raise LedgerError("event_ledger_replay_denied") from None
    return view

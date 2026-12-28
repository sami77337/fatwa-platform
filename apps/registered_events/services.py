"""Default-off owned PostgreSQL ledger; no sender, HTTP route, or source hook."""
import json
import os
from hashlib import sha256

from django.conf import settings
from django.db import connection
from django.utils import timezone

from apps.delivery_queue import services as queue
from apps.platform_recovery.integration import require_admission

from . import ledger_codec as c, protocol as p
from .authority import Grant, LedgerAuthority
from .models import EventLedgerEntry


def _now():
    return int(timezone.now().timestamp())


def _configuration():
    authority = getattr(settings, "FATWA_REGISTERED_EVENT_LEDGER_AUTHORITY", None)
    c.require(os.environ.get("FATWA_PRODUCTION") == "0"
              and getattr(settings, "FATWA_REGISTERED_EVENT_LEDGER_ENABLED", False) is True
              and isinstance(authority, LedgerAuthority), "event_ledger_disabled")
    return authority


def _epoch(authority):
    try:
        value = authority.projection_epoch()
    except Exception:
        raise c.LedgerError("event_ledger_authority_unavailable") from None
    c.require(type(value) is str and 1 <= len(value) <= 8192,
              "event_ledger_authority_unavailable")
    return value


def _scope(authority, *, owner, stream, action):
    try:
        grant = authority.resolve(owner=owner, stream=stream, action=action)
    except Exception:
        raise c.LedgerError("event_ledger_authority_unavailable") from None
    now = _now()
    c.require(type(grant) is Grant
              and p._id(grant.owner) and grant.owner == owner
              and p._id(grant.stream) and grant.stream == stream
              and type(grant.action) is str and grant.action == action
              and p._version(grant.revision) and type(grant.expires_at) is int
              and now < grant.expires_at <= 2**53 - 1
              and type(grant.subscription) is p.Subscription, "event_ledger_owner_denied")
    c.validate_keys(grant.keys)
    _head(grant.minimum_head)
    try:
        sub = grant.subscription
        source = p.SourceEvent(sub.event_type, sub.resource, 1)
        p._scope(source, lambda: sub, now, True, True)
    except p.ProtocolError:
        raise c.LedgerError("event_ledger_subscription_denied") from None
    return grant


def _final(authority, epoch, grant):
    require_admission()
    c.require(_configuration() is authority and _epoch(authority) == epoch,
              "event_ledger_authority_changed")
    current = _scope(authority, owner=grant.owner, stream=grant.stream, action=grant.action)
    c.require(current == grant and _configuration() is authority
              and _epoch(authority) == epoch
              and _configuration() is authority
              and _now() < min(grant.expires_at, grant.subscription.expires_at),
              "event_ledger_authority_changed")
    # The final epoch reader can return the old epoch during a configuration
    # change. Both the live feature/authority and maintenance admission must
    # still hold after the last authority callback, before returning a view.
    require_admission()


def _fingerprint():
    rows = tuple(EventLedgerEntry.objects.order_by("pk").values_list(
        "pk", "payload_sha256", "digest")[:2049])
    c.require(len(rows) <= 2048, "event_ledger_capacity")
    return rows



def _require_bound_subscription_stream(grant):
    """Independent stream aliases cannot create another cursor for a subscription revision."""
    # The first immutable CAPTURE pins the subscription revision for that
    # stream. All service appends (and SQL inserts) share the advisory lock.
    # Inspect at most the existing 32 first entries, and use other streams'
    # indexed metadata only to deny; this is not a grant or HMAC verification
    # of the unrelated streams.
    first_entries = tuple(EventLedgerEntry.objects.filter(sequence=1)
                          .exclude(stream=grant.stream)
                          .order_by("pk")
                          .values_list("payload", "payload_sha256")[:33])
    c.require(len(first_entries) <= 32, "event_ledger_capacity")
    current = (grant.subscription.subscription_id, grant.subscription.revision)
    for payload, payload_sha256 in first_entries:
        try:
            c.require(type(payload) is str and 1 <= len(payload) <= c.MAX_PAYLOAD
                      and sha256(payload.encode("ascii")).hexdigest() == payload_sha256,
                      "event_ledger_stream_binding_unavailable")
            subscription = json.loads(payload)["delivery"]["subscription"]
            identity = (subscription["subscription_id"], subscription["revision"])
            c.require(p._id(identity[0]) and p._version(identity[1]),
                      "event_ledger_stream_binding_unavailable")
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
            raise c.LedgerError("event_ledger_stream_binding_unavailable") from None
        c.require(identity != current, "event_ledger_subscription_stream_conflict")


def _history(grant):
    rows = list(EventLedgerEntry.objects.filter(stream=grant.stream).order_by("sequence")[
        : c.MAX_ENTRIES + 1
    ])
    c.require(len(rows) <= c.MAX_ENTRIES, "event_ledger_capacity")
    records = []
    for row in rows:
        try:
            body = json.loads(row.payload)
            c.require(row.owner == grant.owner and row.stream == grant.stream
                      and row.payload_sha256 == sha256(row.payload.encode("ascii")).hexdigest()
                      and row.owner == body["owner"] and row.stream == body["stream"]
                      and row.sequence == body["sequence"] and row.action == body["action"]
                      and row.previous_digest == body["previous_digest"]
                      and row.event_id == body["delivery"]["event_id"]
                      and row.state == body["delivery"]["state"], "event_ledger_row_binding")
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
            raise c.LedgerError("event_ledger_row_binding") from None
        records.append(c.Record(row.payload, row.digest))
    view = c.replay(records, owner=grant.owner, stream=grant.stream, keys=grant.keys)
    floor = grant.minimum_head
    c.require(
        floor.sequence <= view.head.sequence
        and (floor.sequence == 0 or rows[floor.sequence - 1].digest == floor.digest),
        "event_ledger_below_current_floor",
    )
    c.require(grant.revision >= view.owner_revision, "event_ledger_owner_revision_changed")
    if view.delivery is not None:
        try:
            p._validate_delivery(view.delivery, current=lambda: grant.subscription,
                                 platform_key=grant.keys.platform, now=_now(),
                                 enabled=True, synthetic=True)
        except p.ProtocolError:
            raise c.LedgerError("event_ledger_current_subscription_denied") from None
    return view


def _head(value):
    c.require(type(value) is c.Head and type(value.sequence) is int
              and 0 <= value.sequence <= c.MAX_ENTRIES
              and ((value.sequence == 0 and type(value.digest) is str and value.digest == "")
                   or (value.sequence > 0 and p._digest(value.digest))),
              "event_ledger_head_invalid")


def _append(rec):
    body = json.loads(rec.payload)
    return EventLedgerEntry.objects.create(
        owner=body["owner"], stream=body["stream"], sequence=body["sequence"],
        action=body["action"], event_id=body["delivery"]["event_id"],
        state=body["delivery"]["state"], previous_digest=body["previous_digest"],
        payload=rec.payload, payload_sha256=sha256(rec.payload.encode("ascii")).hexdigest(),
        digest=rec.digest,
    )


def _run(*, owner, stream, action, expected, synthetic_fixtures_only,
         source=None, event_id="", ack_raw=b"", ack_signature=""):
    c.require(synthetic_fixtures_only is True and p._id(owner) and p._id(stream)
              and type(action) is str and action in c.ACTIONS | {"READ"},
              "event_ledger_synthetic_scope_required")
    _head(expected)
    authority = _configuration()
    # This context uses the existing owned PostgreSQL and recovery admission
    # guard before starting its transaction. No alternative DB is admitted.
    with queue.synthetic_queue_atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(371411,1)")
        before = _fingerprint()
        epoch = _epoch(authority)
        grant = _scope(authority, owner=owner, stream=stream, action=action)
        c.require(_fingerprint() == before, "event_ledger_unexpected_write")
        view = _history(grant)
        c.require(view.head == expected, "event_ledger_stale_head")
        after = before
        if action == "READ":
            c.require(view.delivery is not None, "event_ledger_stream_unavailable")
        else:
            if action == "CAPTURE":
                c.require(event_id == "", "event_ledger_event_changed")
                event_id = view.delivery.event_id if view.delivery else ""
            rec = c.build(
                view, action=action, owner=owner, stream=stream,
                owner_revision=grant.revision, subscription=grant.subscription,
                now=_now(), keys=grant.keys, source=source, event_id=event_id,
                ack_raw=ack_raw, ack_signature=ack_signature,
            )
            if rec is not None:
                # Stream identity is independent of the signed event ID. A
                # duplicate grant on a second stream must not reset its
                # source-version cursor or permit a second reservation.
                # Preserve historical exact no-ops and receipt reconciliation.
                if action in {"CAPTURE", "RESERVE"}:
                    _require_bound_subscription_stream(grant)
                # Reserve enough journal slots for the longest remaining legal
                # path, including UNKNOWN then an authentic late ACK. Apply
                # admission only to new writes, never to historical replay or
                # exact idempotent no-ops. A legacy AWAITING_ACK may still use
                # its last slot for a valid ACK, without consuming it on UNKNOWN.
                completion_rows = {"CAPTURE": 4, "RESERVE": 3, "UNKNOWN": 2, "ACK": 1}
                c.require(
                    view.head.sequence + completion_rows[action] <= c.MAX_ENTRIES,
                    "event_ledger_completion_capacity",
                )
                row = _append(rec)
                after = tuple(sorted((*before, (row.pk, row.payload_sha256, row.digest))))
                view = _history(grant)
                c.require(view.head == c.Head(expected.sequence + 1, rec.digest),
                          "event_ledger_append_mismatch")
        _final(authority, epoch, grant)
        c.require(_fingerprint() == after and _now() < min(
            grant.expires_at, grant.subscription.expires_at), "event_ledger_unexpected_write")
        return view


def read(*, owner, stream, expected, synthetic_fixtures_only=False):
    """Read only the exact current stream head; stale/foreign tokens deny."""
    return _run(owner=owner, stream=stream, action="READ", expected=expected,
                synthetic_fixtures_only=synthetic_fixtures_only)


def execute(*, owner, stream, action, expected, synthetic_fixtures_only=False,
            source=None, event_id="", ack_raw=b"", ack_signature=""):
    """Append an explicit fixture state transition against the exact head."""
    c.require(type(action) is str and action in c.ACTIONS, "event_ledger_action_invalid")
    return _run(owner=owner, stream=stream, action=action, expected=expected,
                synthetic_fixtures_only=synthetic_fixtures_only, source=source,
                event_id=event_id, ack_raw=ack_raw, ack_signature=ack_signature)

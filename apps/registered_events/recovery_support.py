"""Seed exact synthetic durable events and prove fresh current restored reads."""
from dataclasses import asdict, replace

from django.db import IntegrityError, transaction
from django.test import override_settings

from . import ledger_codec as c, services
from .models import EventLedgerEntry
from .test_ledger_support import KEYS, OWNER, STREAM, acknowledge_bytes, configured, source


TABLES = (EventLedgerEntry._meta.db_table,)
FUNCTIONS = ("re_ledger_guard()",)
TRIGGERS = ("re_ledger_guard",)
DENIAL_CHECKS = {
    "ledger_disabled": 1,
    "missing_authority": 1,
    "wrong_owner": 1,
    "revoked_read": 1,
    "stale_head": 1,
    "changed_subscription": 1,
    "expired_subscription": 1,
    "newer_current_floor": 1,
    "changed_ledger_key": 1,
}


def _pins():
    return list(EventLedgerEntry.objects.filter(stream=STREAM).order_by("sequence").values(
        "owner", "stream", "sequence", "action", "event_id", "state", "previous_digest",
        "payload", "payload_sha256", "digest",
    ))


def populate():
    common = {"owner": OWNER, "stream": STREAM, "synthetic_fixtures_only": True}
    with configured() as authority:
        first = services.execute(**common, action="CAPTURE", expected=c.Head(0, ""),
                                 source=source())
        reserved = services.execute(**common, action="RESERVE", expected=first.head,
                                    event_id=first.delivery.event_id)
        unknown = services.execute(**common, action="UNKNOWN", expected=reserved.head,
                                   event_id=reserved.delivery.event_id)
        raw, signature = acknowledge_bytes(unknown.delivery)
        received = services.execute(**common, action="ACK", expected=unknown.head,
                                    event_id=unknown.delivery.event_id,
                                    ack_raw=raw, ack_signature=signature)
        authority.floor = received.head
        assert services.read(**common, expected=received.head) == received
        assert received.delivery.state == "ACKNOWLEDGED"
        assert not received.delivery.downstream_work_completed
        return {"head": asdict(received.head), "event_id": received.delivery.event_id,
                "state": received.delivery.state, "rows": _pins()}


def verify_restored(pins):
    before = _pins()
    assert before == pins["rows"]
    head = c.Head(**pins["head"])
    checks = dict.fromkeys(DENIAL_CHECKS, 0)
    common = {"owner": OWNER, "stream": STREAM, "synthetic_fixtures_only": True}
    with configured() as authority:
        # A fresh external fixture owner authority and retained floor, not a
        # grant/key/identity inferred from the restored journal.
        authority.floor = head

        def read(**changed):
            return services.read(**{**common, "expected": head, **changed})

        def deny(name, **changed):
            try:
                read(**changed)
            except c.LedgerError:
                checks[name] += 1
            else:
                raise AssertionError("restored ledger allowed denial: " + name)

        def positive():
            result = read()
            assert result.head == head and result.delivery.event_id == pins["event_id"]
            assert result.delivery.state == pins["state"]
            assert result.delivery.downstream_work_completed is False

        positive()
        with override_settings(FATWA_REGISTERED_EVENT_LEDGER_ENABLED=False):
            deny("ledger_disabled")
        with override_settings(FATWA_REGISTERED_EVENT_LEDGER_AUTHORITY=None):
            deny("missing_authority")
        deny("wrong_owner", owner="synthetic-unrelated-owner")
        authority.denied.add("READ")
        deny("revoked_read")
        authority.denied.clear()
        deny("stale_head", expected=c.Head(0, ""))
        subscription = authority.subscription
        authority.subscription = replace(subscription, revision=2)
        deny("changed_subscription")
        authority.subscription = replace(subscription, expires_at=1)
        deny("expired_subscription")
        authority.subscription = subscription
        authority.floor = c.Head(head.sequence+1, "0"*64)
        deny("newer_current_floor")
        authority.floor = head
        authority.keys = replace(KEYS, ledger=b"4"*32)
        deny("changed_ledger_key")
        authority.keys = KEYS
        positive()

    for mutation in (
        lambda: EventLedgerEntry.objects.filter(stream=STREAM, sequence=1).update(state="UNKNOWN"),
        lambda: EventLedgerEntry.objects.filter(stream=STREAM, sequence=1).delete(),
    ):
        try:
            with transaction.atomic():
                mutation()
            raise AssertionError("restored immutable ledger accepted mutation")
        except IntegrityError:
            pass
    assert checks == DENIAL_CHECKS
    assert _pins() == before
    return {"status": "PASS", "nonempty_tables": len(TABLES),
            "exact_event_history_preserved": True, "denial_checks": checks,
            "denied_read_count": sum(checks.values()), "positive_reads_after_denial": True,
            "receipt_is_not_downstream_work": True, "restored_rows_are_not_current_grants": True}

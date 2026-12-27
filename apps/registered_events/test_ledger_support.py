"""Independent synthetic authority for native fixtures and restoring readers."""
from contextlib import contextmanager
from hashlib import sha256
import hmac

from django.test import override_settings

from . import ledger_codec as c, protocol as p
from .authority import Grant, LedgerAuthority


OWNER = "synthetic-recovery-owner"
STREAM = "synthetic-recovery-stream"
KEYS = c.Keys(b"1"*32, b"2"*32, b"3"*32)


def source():
    return p.SourceEvent("EXPORT_COMPLETED", "synthetic-recovery-export", 1)


class Authority(LedgerAuthority):
    # Fixed otherwise-independent fixture values keep source and restored
    # reader's subscription exact; real keys are never restored from a row.
    def __init__(self):
        self.subscription = p.Subscription(
            "synthetic-recovery-sub", 1, source().event_type, source().resource,
            "synthetic-recovery-platform-key", "synthetic-recovery-ack-key", 4102444800,
        )
        self.denied = set()
        self.floor = c.Head(0, "")
        self.keys = KEYS
        self.revoke_second = False
        self.calls = 0

    def projection_epoch(self):
        return repr((sorted(self.denied), self.subscription, self.floor))

    def resolve(self, *, owner, stream, action):
        self.calls += 1
        if self.revoke_second and self.calls == 2:
            self.denied.add(action)
        if owner != OWNER or stream != STREAM or action in self.denied:
            return None
        return Grant(owner, stream, action, 1, self.subscription.expires_at,
                     self.subscription, self.floor, self.keys)


def acknowledge_bytes(delivery):
    sub = delivery.subscription
    raw = p._wire({
        "schema": "fatwa.registered-event-ack.v1", "event_id": delivery.event_id,
        "subscription_id": sub.subscription_id, "subscription_revision": sub.revision,
        "receiver_key_id": sub.receiver_key_id, "attempt": delivery.attempt,
        "status": "RECEIVED",
    })
    return raw, hmac.new(KEYS.receiver, b"fatwa-event-ack.v1\0"+raw, sha256).hexdigest()


@contextmanager
def configured():
    authority = Authority()
    with override_settings(FATWA_REGISTERED_EVENT_LEDGER_ENABLED=True,
                           FATWA_REGISTERED_EVENT_LEDGER_AUTHORITY=authority):
        yield authority

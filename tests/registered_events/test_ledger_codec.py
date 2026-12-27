"""Executed protocol replay with immutable signed metadata records."""
import hashlib
import hmac
import json
import unittest
from dataclasses import replace

from apps.registered_events import ledger_codec as c, protocol as p


OWNER = "synthetic-owner-1"
STREAM = "synthetic-stream-1"
SUB = p.Subscription("synthetic-sub-1", 1, "EXPORT_COMPLETED", "synthetic-export-1",
                     "synthetic-platform-key", "synthetic-ack-key", 1000)
SOURCE = p.SourceEvent(SUB.event_type, SUB.resource, 1)
KEYS = c.Keys(b"a"*32, b"b"*32, b"c"*32)


def ack(delivery):
    raw = p._wire({
        "schema": "fatwa.registered-event-ack.v1", "event_id": delivery.event_id,
        "subscription_id": SUB.subscription_id, "subscription_revision": SUB.revision,
        "receiver_key_id": SUB.receiver_key_id, "attempt": delivery.attempt,
        "status": "RECEIVED",
    })
    return raw, hmac.new(KEYS.receiver, b"fatwa-event-ack.v1\0"+raw,
                         hashlib.sha256).hexdigest()


class CodecTests(unittest.TestCase):
    def replay(self, rows=(), **kw):
        return c.replay(rows, owner=kw.get("owner", OWNER), stream=STREAM,
                        keys=kw.get("keys", KEYS))

    def transition(self, rows=(), action="CAPTURE", source=SOURCE, **kw):
        view = self.replay(rows)
        return c.build(view, action=action, source=source if action == "CAPTURE" else None,
                       event_id=kw.get("event_id", view.delivery.event_id if view.delivery else ""),
                       ack_raw=kw.get("ack_raw", b""), ack_signature=kw.get("ack_signature", ""),
                       owner=OWNER, stream=STREAM, owner_revision=kw.get("revision", 1),
                       subscription=kw.get("subscription", SUB), now=kw.get("now", 100),
                       keys=KEYS)

    def test_full_receipt_replay_is_exact_and_metadata_only(self):
        first = self.transition()
        second = self.transition([first], "RESERVE")
        third = self.transition([first, second], "UNKNOWN")
        current = self.replay([first, second, third])
        raw, signature = ack(current.delivery)
        fourth = self.transition([first, second, third], "ACK", ack_raw=raw,
                                 ack_signature=signature)
        replay = self.replay([first, second, third, fourth])
        self.assertEqual(replay.head.sequence, 4)
        self.assertEqual(replay.head.digest, fourth.digest)
        self.assertEqual(replay.delivery.state, "ACKNOWLEDGED")
        self.assertFalse(replay.delivery.downstream_work_completed)
        self.assertNotIn(KEYS.platform.decode(), fourth.payload)
        self.assertNotIn(KEYS.receiver.decode(), fourth.payload)
        self.assertNotIn(KEYS.ledger.decode(), fourth.payload)
        self.assertEqual(self.replay([first, second, third, fourth]), replay)
        self.assertIsNone(self.transition([first, second, third, fourth], "ACK",
                                         ack_raw=raw, ack_signature=signature))
        self.assertIsNone(self.transition([first, second, third, fourth]))
        new = self.transition([first, second, third, fourth], source=replace(SOURCE, version=2))
        self.assertEqual(self.replay([first, second, third, fourth, new]).delivery.source.version, 2)

    def test_no_resend_and_no_unresolved_version_replacement(self):
        first = self.transition()
        second = self.transition([first], "RESERVE")
        for action, source in [("RESERVE", SOURCE), ("CAPTURE", replace(SOURCE, version=2))]:
            with self.assertRaises(c.LedgerError):
                self.transition([first, second], action, source=source)
        third = self.transition([first, second], "UNKNOWN")
        with self.assertRaises(c.LedgerError):
            self.transition([first, second, third], "RESERVE")

    def test_invalid_ack_cannot_append(self):
        first = self.transition()
        second = self.transition([first], "RESERVE")
        raw, _ = ack(self.replay([first, second]).delivery)
        with self.assertRaises(c.LedgerError):
            self.transition([first, second], "ACK", ack_raw=raw, ack_signature="0"*64)

    def test_corruption_and_reordering_are_not_valid_history(self):
        first = self.transition()
        second = self.transition([first], "RESERVE")
        for rows in ([second], [second, first], [first, first],
                     [first, replace(second, payload=second.payload+" ")],
                     [first, replace(second, digest="0"*64)]):
            with self.assertRaises(c.LedgerError):
                self.replay(rows)

    def test_scope_key_and_revision_changes_fail_closed(self):
        first = self.transition(revision=2)
        with self.assertRaises(c.LedgerError):
            self.replay([first], owner="synthetic-other")
        with self.assertRaises(c.LedgerError):
            self.replay([first], keys=replace(KEYS, ledger=b"d"*32))
        for kw in [{"revision": 1}, {"subscription": replace(SUB, revision=2)}, {"now": 99}]:
            with self.assertRaises(c.LedgerError):
                self.transition([first], "RESERVE", **kw)

    def test_stale_or_wrong_event_head_rejected_for_transition(self):
        first = self.transition()
        with self.assertRaises(c.LedgerError):
            self.transition([first], "RESERVE", event_id="0"*64)
        self.assertIsNone(self.transition([first]))
        with self.assertRaises(c.LedgerError):
            self.transition([first], "ACK", ack_raw=b"{}", ack_signature="0"*64)

    def test_signed_but_forged_snapshot_does_not_replay(self):
        first = self.transition()
        wrong = json.loads(first.payload)
        wrong["delivery"]["state"] = "ACKNOWLEDGED"
        forged_raw = p._wire(wrong)
        forged = c.Record(forged_raw.decode(), hmac.new(
            KEYS.ledger, c.DOMAIN+forged_raw, hashlib.sha256).hexdigest())
        with self.assertRaises(c.LedgerError):
            self.replay([forged])

    def test_key_separation_rejects_equivalent_hmac_key_blocks(self):
        pairs = [(KEYS.platform, KEYS.platform+b"\x00"),
                 (b"z"*80, hashlib.sha256(b"z"*80).digest())]
        for key, equivalent in pairs:
            for keys in (c.Keys(key, equivalent, KEYS.ledger),
                         c.Keys(key, KEYS.receiver, equivalent),
                         c.Keys(KEYS.platform, key, equivalent)):
                with self.subTest(lengths=tuple(map(len, (
                    keys.platform, keys.receiver, keys.ledger)))), self.assertRaises(c.LedgerError):
                    c.validate_keys(keys)
        # Retain valid distinct long key support rather than requiring 32 bytes.
        c.validate_keys(c.Keys(b"a"*80, b"b"*80, b"c"*80))

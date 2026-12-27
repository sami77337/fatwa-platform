"""Offline exact-event contract: no live network, database, or provider."""
import hashlib
import hmac
import json
import unittest
from dataclasses import replace

from apps.registered_events import protocol as p


KEY = b"a" * 32
ACK_KEY = b"b" * 32
SOURCE = p.SourceEvent("EXPORT_COMPLETED", "synthetic-resource-1", 4)
GRANT = p.Subscription("synthetic-subscriber-1", 2, "EXPORT_COMPLETED",
                       "synthetic-resource-1", "synthetic-platform-key",
                       "synthetic-receiver-key", 1000)


class ProtocolTests(unittest.TestCase):
    def make(self, grant=GRANT, source=SOURCE, enabled=True, synthetic=True):
        return p.prepare(source, current=lambda: grant, platform_key=KEY, now=100,
                         enabled=enabled, synthetic=synthetic)

    def next(self, delivery, **kwargs):
        return p.reserve(delivery, current=lambda: GRANT, platform_key=KEY,
                         now=100, enabled=True, synthetic=True, **kwargs)

    def ack(self, delivery, *, body=None, signature=None, grant=GRANT):
        if body is None:
            body = {"schema": "fatwa.registered-event-ack.v1",
                    "event_id": delivery.event_id,
                    "subscription_id": GRANT.subscription_id,
                    "subscription_revision": GRANT.revision,
                    "attempt": delivery.attempt,
                    "receiver_key_id": GRANT.receiver_key_id,
                    "status": "RECEIVED"}
        raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
        auth = signature if signature is not None else hmac.new(
            ACK_KEY, b"fatwa-event-ack.v1\0" + raw, hashlib.sha256).hexdigest()
        return p.acknowledge(delivery, raw=raw, signature=auth, current=lambda: grant,
                             platform_key=KEY, receiver_key=ACK_KEY,
                             now=100, enabled=True, synthetic=True)

    def test_default_off_and_explicit_fixture_only(self):
        with self.assertRaises(p.ProtocolError):
            self.make(enabled=False)
        with self.assertRaises(p.ProtocolError):
            self.make(synthetic=False)
        with self.assertRaises(p.ProtocolError):
            self.make(enabled=1)
        with self.assertRaises(p.ProtocolError):
            self.make(source=replace(SOURCE, resource="real-resource"))

    def test_source_and_subscription_exactly_match(self):
        for source in (replace(SOURCE, resource="synthetic-resource-2"),
                       replace(SOURCE, event_type="PUBLICATION_CHANGED"),
                       replace(SOURCE, version=True), replace(SOURCE, version=0)):
            with self.subTest(source=source), self.assertRaises(p.ProtocolError):
                self.make(source=source)
        for grant in (replace(GRANT, expires_at=100), replace(GRANT, revision=0),
                      replace(GRANT, event_type="ANY"), replace(GRANT, resource="*")):
            with self.subTest(grant=grant), self.assertRaises(p.ProtocolError):
                self.make(grant=grant)

    def test_exact_metadata_only_envelope_and_stable_identity(self):
        a, b = self.make(), self.make()
        self.assertEqual(a, b)
        self.assertEqual(a.state, "READY")
        event = json.loads(a.body)
        self.assertEqual(event, {
            "schema": "fatwa.registered-event.v1",
            "event_id": a.event_id,
            "event_type": "EXPORT_COMPLETED",
            "resource": "synthetic-resource-1",
            "version": 4,
            "subscription_id": "synthetic-subscriber-1",
            "subscription_revision": 2,
            "platform_key_id": "synthetic-platform-key",
        })
        self.assertEqual(a.signature, hmac.new(KEY, b"fatwa-event.v1\0" + a.body,
                                             hashlib.sha256).hexdigest())
        self.assertNotIn(KEY, a.body)
        self.assertNotEqual(a.event_id, self.make(source=replace(SOURCE, version=5)).event_id)
        self.assertNotEqual(a.event_id, self.make(grant=replace(GRANT, revision=3)).event_id)

    def test_late_grant_change_rejects_before_projection(self):
        reads = iter((GRANT, replace(GRANT, revision=3)))
        with self.assertRaises(p.ProtocolError):
            p.prepare(SOURCE, current=lambda: next(reads), platform_key=KEY,
                      now=100, enabled=True, synthetic=True)

    def test_changed_or_revoked_grant_blocks_attempt_and_ack(self):
        first = self.make()
        active = self.next(first)
        with self.assertRaises(p.ProtocolError):
            p.reserve(first, current=lambda: None, platform_key=KEY, now=100,
                      enabled=True, synthetic=True)
        with self.assertRaises(p.ProtocolError):
            self.ack(active, grant=replace(GRANT, revision=3))

    def test_ack_is_receipt_only_and_exact_replay_is_idempotent(self):
        active = self.next(self.make())
        self.assertEqual(active.state, "AWAITING_ACK")
        self.assertEqual(active.attempt, 1)
        received = self.ack(active)
        self.assertEqual(received.state, "ACKNOWLEDGED")
        self.assertFalse(received.downstream_work_completed)
        self.assertEqual(self.ack(received), received)
        with self.assertRaises(p.ProtocolError):
            self.next(received)

    def test_unauthenticated_or_wrong_event_ack_is_rejected(self):
        active = self.next(self.make())
        with self.assertRaises(p.ProtocolError):
            self.ack(active, signature="0" * 64)
        body = {"schema": "fatwa.registered-event-ack.v1",
                "event_id": "0" * 64, "subscription_id": GRANT.subscription_id,
                "subscription_revision": GRANT.revision, "attempt": 1,
                "receiver_key_id": GRANT.receiver_key_id, "status": "RECEIVED"}
        with self.assertRaises(p.ProtocolError):
            self.ack(active, body=body)
        body["event_id"] = active.event_id
        body["status"] = "COMPLETED"
        with self.assertRaises(p.ProtocolError):
            self.ack(active, body=body)

    def test_unknown_outcome_never_auto_reserves_again(self):
        active = self.next(self.make())
        with self.assertRaises(p.ProtocolError):
            self.next(active)
        unknown = p.mark_unknown(active, current=lambda: GRANT, platform_key=KEY,
                                 now=100, enabled=True, synthetic=True)
        self.assertEqual(unknown.state, "UNKNOWN")
        with self.assertRaises(p.ProtocolError):
            self.next(unknown)
        self.assertEqual(self.ack(unknown).state, "ACKNOWLEDGED")

    def test_malformed_and_tampered_local_envelope_does_not_advance(self):
        original = self.make()
        for corrupt in (replace(original, body=original.body+b" "),
                        replace(original, signature="0"*64),
                        replace(original, event_id="0"*64),
                        replace(original, attempt=2)):
            with self.subTest(corrupt=corrupt), self.assertRaises(p.ProtocolError):
                self.next(corrupt)

    def test_ack_cannot_create_attempt_or_report_completed_work(self):
        with self.assertRaises(p.ProtocolError):
            self.ack(self.make())
        active = self.next(self.make())
        body = {"schema": "fatwa.registered-event-ack.v1",
                "event_id": active.event_id, "subscription_id": GRANT.subscription_id,
                "subscription_revision": GRANT.revision, "attempt": 1,
                "receiver_key_id": GRANT.receiver_key_id, "status": "RECEIVED",
                "private_text": "fixture text"}
        with self.assertRaises(p.ProtocolError):
            self.ack(active, body=body)

    def test_new_version_advances_cursor_replay_does_not_rewind(self):
        first = self.make()
        version5 = self.make(source=replace(SOURCE, version=5))
        def stage(previous, candidate):
            return p.stage(previous, candidate, current=lambda: GRANT, platform_key=KEY,
                           now=100, enabled=True, synthetic=True)
        self.assertEqual(stage(None, first), first)
        self.assertEqual(stage(first, first), first)
        with self.assertRaises(p.ProtocolError):
            stage(first, version5)
        advanced = stage(self.ack(self.next(first)), version5)
        self.assertEqual(advanced, version5)
        with self.assertRaises(p.ProtocolError):
            stage(advanced, first)

    def test_replay_cannot_replace_receipt_with_ready_state(self):
        first = self.make()
        received = self.ack(self.next(first))
        self.assertEqual(p.stage(received, first, current=lambda: GRANT, platform_key=KEY,
                                now=100, enabled=True, synthetic=True), received)
        with self.assertRaises(p.ProtocolError):
            p.stage(None, received, current=lambda: GRANT, platform_key=KEY,
                    now=100, enabled=True, synthetic=True)

    def test_forged_local_ack_state_cannot_advance_cursor(self):
        original = self.make()
        forged = replace(original, state="ACKNOWLEDGED", attempt=1, ack_sha256="0"*64)
        future = self.make(source=replace(SOURCE, version=5))
        with self.assertRaises(p.ProtocolError):
            p.stage(forged, future, current=lambda: GRANT, platform_key=KEY,
                    now=100, enabled=True, synthetic=True)

    def test_publication_event_requires_independently_matched_grant(self):
        source = p.SourceEvent("PUBLICATION_CHANGED", SOURCE.resource, 4)
        grant = replace(GRANT, event_type="PUBLICATION_CHANGED")
        event = self.make(grant=grant, source=source)
        self.assertEqual(json.loads(event.body)["event_type"], "PUBLICATION_CHANGED")
        self.assertNotEqual(event.event_id, self.make().event_id)
        with self.assertRaises(p.ProtocolError):
            self.make(grant=GRANT, source=source)

    def test_hmac_equivalent_receiver_keys_are_not_independent(self):
        pairs = [(KEY, KEY + b"\x00"), (b"a"*80, hashlib.sha256(b"a"*80).digest())]
        for platform, equivalent_receiver in pairs:
            with self.subTest(platform_length=len(platform)):
                first = p.prepare(SOURCE, current=lambda: GRANT, platform_key=platform,
                                  now=100, enabled=True, synthetic=True)
                active = p.reserve(first, current=lambda: GRANT, platform_key=platform,
                                   now=100, enabled=True, synthetic=True)
                raw = p._wire({
                    "schema": "fatwa.registered-event-ack.v1",
                    "event_id": active.event_id,
                    "subscription_id": GRANT.subscription_id,
                    "subscription_revision": GRANT.revision,
                    "attempt": 1, "receiver_key_id": GRANT.receiver_key_id,
                    "status": "RECEIVED",
                })
                signature = hmac.new(equivalent_receiver, b"fatwa-event-ack.v1\0"+raw,
                                     hashlib.sha256).hexdigest()
                # Independently show these distinct byte strings produce the
                # same HMAC, so raw inequality cannot establish separation.
                self.assertNotEqual(platform, equivalent_receiver)
                self.assertEqual(signature, hmac.new(
                    platform, b"fatwa-event-ack.v1\0"+raw, hashlib.sha256).hexdigest())
                with self.assertRaises(p.ProtocolError):
                    p.acknowledge(active, raw=raw, signature=signature,
                                  current=lambda: GRANT, platform_key=platform,
                                  receiver_key=equivalent_receiver, now=100,
                                  enabled=True, synthetic=True)

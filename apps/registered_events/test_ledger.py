"""Owned PostgreSQL native service/trigger/concurrency boundary."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from django.conf import settings
from django.db import IntegrityError, close_old_connections, transaction
from django.test import TransactionTestCase, override_settings

from apps.delivery_queue import services as queue

from . import ledger_codec as c, services
from .models import EventLedgerEntry
from .test_ledger_support import Authority, OWNER, STREAM, acknowledge_bytes, configured, source


class LedgerTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.authority = self.enterContext(configured())
        self.empty = c.Head(0, "")

    def call(self, command="CAPTURE", expected=None, **kw):
        return services.execute(
            owner=OWNER, stream=STREAM, action=command,
            expected=self.empty if expected is None else expected,
            synthetic_fixtures_only=True, **kw,
        )

    def read(self, head):
        return services.read(owner=OWNER, stream=STREAM, expected=head,
                             synthetic_fixtures_only=True)

    def test_native_full_receipt_history_and_exact_replay(self):
        one = self.call(source=source())
        same = self.call(expected=one.head, source=source())
        self.assertEqual(one, same)
        two = self.call("RESERVE", one.head, event_id=one.delivery.event_id)
        three = self.call("UNKNOWN", two.head, event_id=two.delivery.event_id)
        raw, signature = acknowledge_bytes(three.delivery)
        four = self.call("ACK", three.head, event_id=three.delivery.event_id,
                         ack_raw=raw, ack_signature=signature)
        self.assertEqual(self.read(four.head), four)
        self.assertEqual(four.delivery.state, "ACKNOWLEDGED")
        self.assertFalse(four.delivery.downstream_work_completed)
        self.assertEqual(EventLedgerEntry.objects.count(), 4)
        self.assertEqual(self.call("ACK", four.head, event_id=four.delivery.event_id,
                                   ack_raw=raw, ack_signature=signature), four)
        self.assertEqual(EventLedgerEntry.objects.count(), 4)

    def test_owner_and_exact_head_are_not_implied_by_event_identity(self):
        one = self.call(source=source())
        for owner, head in [("synthetic-other-owner", one.head), (OWNER, self.empty)]:
            with self.subTest(owner=owner), self.assertRaises(c.LedgerError):
                services.read(owner=owner, stream=STREAM, expected=head,
                              synthetic_fixtures_only=True)
        self.authority.denied.add("READ")
        with self.assertRaises(c.LedgerError):
            self.read(one.head)
        self.authority.denied.clear()
        self.assertEqual(self.read(one.head), one)

    def test_uncertain_attempt_never_resends_and_stale_cas_does_not_append(self):
        one = self.call(source=source())
        two = self.call("RESERVE", one.head, event_id=one.delivery.event_id)
        with self.assertRaises(c.LedgerError):
            self.call("RESERVE", one.head, event_id=one.delivery.event_id)
        three = self.call("UNKNOWN", two.head, event_id=two.delivery.event_id)
        with self.assertRaises(c.LedgerError):
            self.call("RESERVE", three.head, event_id=three.delivery.event_id)
        self.assertEqual(EventLedgerEntry.objects.count(), 3)

    def test_same_subscription_revision_cannot_open_second_stream(self):
        first = self.call(source=source())
        awaiting = self.call("RESERVE", first.head, event_id=first.delivery.event_id)
        # Simulate a misconfigured current authority offering the same
        # subscription revision on a different stream and owner. It cannot
        # establish another attempt or bypass an unresolved version.
        alternates = ("synthetic-other-stream", "synthetic-other-version-stream")
        original_resolve = self.authority.resolve

        def resolve(*, owner, stream, action):
            if stream in alternates:
                grant = original_resolve(owner=OWNER, stream=STREAM, action=action)
                return replace(grant, owner=owner, stream=stream)
            return original_resolve(owner=owner, stream=stream, action=action)

        self.authority.resolve = resolve
        for owner, version, stream in ((OWNER, 1, alternates[0]),
                                       ("synthetic-other-owner", 2, alternates[1])):
            with self.subTest(owner=owner, version=version), self.assertRaises(c.LedgerError):
                services.execute(
                    owner=owner, stream=stream, action="CAPTURE", expected=self.empty,
                    source=replace(source(), version=version), synthetic_fixtures_only=True,
                )
        self.assertEqual(self.read(awaiting.head), awaiting)
        self.assertEqual(EventLedgerEntry.objects.count(), 2)

    def test_legacy_duplicate_stream_cannot_reserve_another_attempt(self):
        first = self.call(source=source())
        awaiting = self.call("RESERVE", first.head, event_id=first.delivery.event_id)
        alternate = "synthetic-legacy-stream"
        original_resolve = self.authority.resolve

        def resolve(*, owner, stream, action):
            grant = original_resolve(owner=OWNER, stream=STREAM, action=action)
            return replace(grant, stream=stream)

        self.authority.resolve = resolve
        # The legacy SQL/codec contract admitted this duplicate READY history;
        # reproduce it without calling the prospective service admission rule.
        record = c.build(
            c.View(OWNER, alternate, self.empty), action="CAPTURE",
            owner=OWNER, stream=alternate, owner_revision=1,
            subscription=self.authority.subscription, now=services._now(),
            keys=self.authority.keys, source=source(),
        )
        with queue.synthetic_queue_atomic():
            services._append(record)
        legacy = c.replay([record], owner=OWNER, stream=alternate, keys=self.authority.keys)
        self.assertEqual(legacy.delivery.event_id, first.delivery.event_id)
        with self.assertRaises(c.LedgerError):
            services.execute(
                owner=OWNER, stream=alternate, action="RESERVE", expected=legacy.head,
                event_id=legacy.delivery.event_id, synthetic_fixtures_only=True,
            )
        self.assertEqual(EventLedgerEntry.objects.count(), 3)
        raw, signature = acknowledge_bytes(awaiting.delivery)
        done = self.call("ACK", awaiting.head, event_id=awaiting.delivery.event_id,
                         ack_raw=raw, ack_signature=signature)
        self.assertEqual(done.delivery.state, "ACKNOWLEDGED")
        self.assertFalse(done.delivery.downstream_work_completed)
        with self.assertRaises(c.LedgerError):
            self.call(expected=done.head, source=replace(source(), version=2))
        self.assertEqual(EventLedgerEntry.objects.count(), 4)

    def test_distinct_subscription_revision_may_open_separate_stream(self):
        first = self.call(source=source())
        alternate = "synthetic-next-revision"
        original_resolve = self.authority.resolve

        def resolve(*, owner, stream, action):
            grant = original_resolve(owner=OWNER, stream=STREAM, action=action)
            if stream == alternate:
                return replace(grant, stream=stream,
                               subscription=replace(grant.subscription, revision=2))
            return grant

        self.authority.resolve = resolve
        rotated = services.execute(
            owner=OWNER, stream=alternate, action="CAPTURE", expected=self.empty,
            source=source(), synthetic_fixtures_only=True,
        )
        self.assertNotEqual(rotated.delivery.event_id, first.delivery.event_id)
        self.assertEqual(EventLedgerEntry.objects.count(), 2)
        self.assertEqual(self.read(first.head), first)

    def test_final_authority_revocation_rolls_back_append(self):
        self.authority.revoke_second = True
        with self.assertRaises(c.LedgerError):
            self.call(source=source())
        self.assertEqual(EventLedgerEntry.objects.count(), 0)

    def test_last_epoch_callback_cannot_disable_ledger_and_commit(self):
        # The final epoch may return the previous epoch during concurrent
        # configuration rotation. Recheck the enabled/authority identity
        # after that callback, before retaining the state transition.
        original_epoch = self.authority.projection_epoch
        calls = 0

        def epoch():
            nonlocal calls
            calls += 1
            result = original_epoch()
            if calls == 3:
                settings.FATWA_REGISTERED_EVENT_LEDGER_ENABLED = False
            return result

        self.authority.projection_epoch = epoch
        with override_settings(FATWA_REGISTERED_EVENT_LEDGER_ENABLED=True):
            with self.assertRaises(c.LedgerError):
                self.call(source=source())
        self.assertEqual(calls, 3)
        self.assertEqual(EventLedgerEntry.objects.count(), 0)
        self.authority.projection_epoch = original_epoch
        self.assertEqual(self.call(source=source()).head.sequence, 1)

    def test_last_epoch_callback_cannot_replace_ledger_and_disclose(self):
        recorded = self.call(source=source())
        original_epoch = self.authority.projection_epoch
        calls = 0

        def epoch():
            nonlocal calls
            calls += 1
            result = original_epoch()
            if calls == 3:
                settings.FATWA_REGISTERED_EVENT_LEDGER_AUTHORITY = Authority()
            return result

        self.authority.projection_epoch = epoch
        with override_settings(FATWA_REGISTERED_EVENT_LEDGER_AUTHORITY=self.authority):
            with self.assertRaises(c.LedgerError):
                self.read(recorded.head)
        self.assertEqual(calls, 3)
        self.assertEqual(EventLedgerEntry.objects.count(), 1)
        self.authority.projection_epoch = original_epoch
        self.assertEqual(self.read(recorded.head), recorded)

    def test_disabled_missing_authority_and_non_fixture_denied(self):
        one = self.call(source=source())
        with override_settings(FATWA_REGISTERED_EVENT_LEDGER_ENABLED=False):
            with self.assertRaises(c.LedgerError):
                self.read(one.head)
        with override_settings(FATWA_REGISTERED_EVENT_LEDGER_AUTHORITY=None):
            with self.assertRaises(c.LedgerError):
                self.read(one.head)
        with self.assertRaises(c.LedgerError):
            services.read(owner=OWNER, stream=STREAM, expected=one.head,
                          synthetic_fixtures_only=False)

    def test_native_trigger_rejects_mutation_deletion_and_fabricated_sequence(self):
        self.call(source=source())
        entry = EventLedgerEntry.objects.get()
        for mutation in (
            lambda: EventLedgerEntry.objects.filter(pk=entry.pk).update(state="ACKNOWLEDGED"),
            lambda: EventLedgerEntry.objects.filter(pk=entry.pk).delete(),
            lambda: EventLedgerEntry.objects.create(
                owner=entry.owner, stream=entry.stream, sequence=4, previous_digest=entry.digest,
                action=entry.action, event_id=entry.event_id, state=entry.state,
                payload=entry.payload, payload_sha256=entry.payload_sha256, digest=entry.digest,
            ),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                mutation()
        self.assertEqual(EventLedgerEntry.objects.count(), 1)

    def test_concurrent_exact_head_has_one_winner(self):
        one = self.call(source=source())
        def reserve():
            close_old_connections()
            try:
                self.call("RESERVE", one.head, event_id=one.delivery.event_id)
                return True
            except c.LedgerError:
                return False
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: reserve(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(EventLedgerEntry.objects.count(), 2)

    def legacy_history(self, actions):
        """Seed actual signed transitions valid under the original row/replay contract."""
        records = []
        view = c.View(OWNER, STREAM, self.empty)
        with queue.synthetic_queue_atomic():
            for action in actions:
                event_id = view.delivery.event_id if view.delivery else ""
                event = None
                raw, signature = b"", ""
                if action == "CAPTURE":
                    version = view.delivery.source.version + 1 if view.delivery else 1
                    event = replace(source(), version=version)
                elif action == "ACK":
                    raw, signature = acknowledge_bytes(view.delivery)
                record = c.build(
                    view, action=action, owner=OWNER, stream=STREAM,
                    owner_revision=1, subscription=self.authority.subscription,
                    now=services._now(), keys=self.authority.keys,
                    source=event, event_id=event_id, ack_raw=raw, ack_signature=signature,
                )
                self.assertIsNotNone(record)
                services._append(record)
                records.append(record)
                view = c.replay(records, owner=OWNER, stream=STREAM, keys=self.authority.keys)
        self.assertEqual(self.read(view.head), view)
        return view

    def test_exact_capacity_leaves_room_for_unknown_and_authentic_late_ack(self):
        prior = self.legacy_history(["CAPTURE", "RESERVE", "ACK"] * 20)
        self.assertEqual(prior.head.sequence, 60)
        ready = self.call(expected=prior.head, source=replace(source(), version=21))
        awaiting = self.call("RESERVE", ready.head, event_id=ready.delivery.event_id)
        unknown = self.call("UNKNOWN", awaiting.head, event_id=awaiting.delivery.event_id)
        raw, signature = acknowledge_bytes(unknown.delivery)
        done = self.call("ACK", unknown.head, event_id=unknown.delivery.event_id,
                         ack_raw=raw, ack_signature=signature)
        self.assertEqual(done.head.sequence, 64)
        self.assertEqual(done.delivery.state, "ACKNOWLEDGED")
        self.assertFalse(done.delivery.downstream_work_completed)
        self.assertEqual(self.call("ACK", done.head, event_id=done.delivery.event_id,
                                   ack_raw=raw, ack_signature=signature), done)
        with self.assertRaises(c.LedgerError):
            self.call(expected=done.head, source=replace(source(), version=22))
        self.assertEqual(EventLedgerEntry.objects.count(), 64)
        self.assertEqual(self.read(done.head), done)

    def test_new_capture_denied_when_full_completion_has_insufficient_room(self):
        prior = self.legacy_history(["CAPTURE", "RESERVE", "ACK"] * 19
                                    + ["CAPTURE", "RESERVE", "UNKNOWN", "ACK"])
        self.assertEqual(prior.head.sequence, 61)
        self.assertEqual(self.call(expected=prior.head, source=prior.delivery.source), prior)
        with self.assertRaisesRegex(c.LedgerError, "event_ledger_completion_capacity"):
            self.call(expected=prior.head, source=replace(source(), version=21))
        self.assertEqual(EventLedgerEntry.objects.count(), 61)
        self.assertEqual(self.read(prior.head), prior)

    def test_legacy_ready_prefix_cannot_reserve_without_late_ack_headroom(self):
        ready = self.legacy_history(["CAPTURE", "RESERVE", "ACK"] * 19
                                    + ["CAPTURE", "RESERVE", "UNKNOWN", "ACK", "CAPTURE"])
        self.assertEqual(ready.head.sequence, 62)
        self.assertEqual(ready.delivery.state, "READY")
        self.assertEqual(self.call(expected=ready.head, source=ready.delivery.source), ready)
        with self.assertRaisesRegex(c.LedgerError, "event_ledger_completion_capacity"):
            self.call("RESERVE", ready.head, event_id=ready.delivery.event_id)
        self.assertEqual(EventLedgerEntry.objects.count(), 62)
        self.assertEqual(self.read(ready.head), ready)

    def test_legacy_awaiting_prefix_keeps_last_slot_for_authentic_ack(self):
        awaiting = self.legacy_history(["CAPTURE", "RESERVE", "ACK"] * 19
                                       + ["CAPTURE", "RESERVE", "UNKNOWN", "ACK",
                                          "CAPTURE", "RESERVE"])
        self.assertEqual(awaiting.head.sequence, 63)
        self.assertEqual(awaiting.delivery.state, "AWAITING_ACK")
        with self.assertRaisesRegex(c.LedgerError, "event_ledger_completion_capacity"):
            self.call("UNKNOWN", awaiting.head, event_id=awaiting.delivery.event_id)
        self.assertEqual(EventLedgerEntry.objects.count(), 63)
        raw, signature = acknowledge_bytes(awaiting.delivery)
        done = self.call("ACK", awaiting.head, event_id=awaiting.delivery.event_id,
                         ack_raw=raw, ack_signature=signature)
        self.assertEqual(done.head.sequence, 64)
        self.assertEqual(done.delivery.state, "ACKNOWLEDGED")
        self.assertEqual(self.read(done.head), done)

    def test_current_floor_blocks_stale_backup_prefix(self):
        one = self.call(source=source())
        self.authority.floor = c.Head(2, "0"*64)
        with self.assertRaises(c.LedgerError):
            self.read(one.head)
        with self.assertRaises(c.LedgerError):
            self.call("RESERVE", one.head, event_id=one.delivery.event_id)
        self.authority.floor = one.head
        self.assertEqual(self.read(one.head), one)

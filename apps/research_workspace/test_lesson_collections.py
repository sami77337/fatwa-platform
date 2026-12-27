"""Synthetic PostgreSQL/native evidence for same-case direct lesson collections."""

from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from django.db import connection
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from apps.casework import services as cases
from apps.casework.models import Case
from apps.scholarly_links import services as scholarly
from apps.scholarly_links.models import SeriesVersion
from apps.scholarly_links.tests import HTTP_FEATURES, Fixture
from tests.casework.test_http import post

from . import collections
from .models import ResearchItem
from .rights import ResearchRights, Resource


class LessonRights(ResearchRights):
    def __init__(self, fixture):
        self.fixture = fixture
        self.denied = set()

    def projection_epoch(self):
        return repr(sorted(self.denied))

    def permits(self, **kw):
        return (
            kw["provider_id"] == self.fixture.directory.provider_id
            and kw["subject_id"] == "mufti-a"
            and kw["auth_epoch"] == "epoch-1"
            and kw["case_ref"] in {r["public_ref"] for r in self.fixture.receipts}
            and kw["action"] in {"DISCOVER", "READ_METADATA"}
            and (kw["resource"].kind, kw["action"]) not in self.denied
        )


@override_settings(**{
    **HTTP_FEATURES,
    "FATWA_RESEARCH_WORKSPACE_ENABLED": True,
    "FATWA_RESEARCH_COLLECTIONS_ENABLED": True,
})
class LessonCollectionTests(Fixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.rights = LessonRights(self)
        self.directory.projection_epoch = lambda: repr([
            (key, row.role, row.active, sorted(row.case_keys), row.auth_epoch,
             row.valid_until.isoformat(), row.valid_until > timezone.now())
            for key, row in sorted(self.directory.identities.items())
        ])
        settings = override_settings(FATWA_RESEARCH_WORKSPACE_RIGHTS=self.rights)
        settings.enable()
        self.addCleanup(settings.disable)

    def create(self):
        case = Case.objects.get(pk=self.receipt["case_id"])
        return collections.create_collection(
            **self.common(), expected_case_revision=case.revision,
            expected_evidence_version=case.evidence_version, title="Private lesson collection",
        )

    def add(self, collection, resource):
        case = Case.objects.get(pk=self.receipt["case_id"])
        return collections.change_collection(
            **self.common(), expected_case_revision=case.revision,
            expected_evidence_version=case.evidence_version,
            expected_revision=collection["collection_revision"],
            collection_id=collection["id"], action="ADD", resource=resource,
            note="PRIVATE LESSON NOTE",
        )

    def read(self, collection):
        return collections.read_collection(**self.common(), collection_id=collection["id"])

    def test_metadata_without_full_scholarly_graph_entry_and_exact_pin(self):
        version = self.lesson(title="FIRST LESSON")
        self.authority.revoke("READ_MEDIA", "LESSON")
        seen_sql, seen_actions = [], []
        original = self.authority.permits

        def capture(**kw):
            seen_actions.append(kw["action"])
            return original(**kw)

        def capture_sql(execute, sql, params, many, context):
            seen_sql.append(sql)
            return execute(sql, params, many, context)

        # All canonical case scopes prelock citation dependencies with the
        # shared graph advisory key before taking a case row lock. Do not
        # mistake this existing safety boundary for a full lesson graph read.
        with (
            patch.object(self.authority, "permits", side_effect=capture),
            patch.object(scholarly, "_graph_lock", side_effect=AssertionError("unexpected scholarly graph entry")),
            connection.execute_wrapper(capture_sql),
        ):
            resource = collections.lesson_version_resource(**self.common(), version_id=version.pk)
            self.assertEqual(resource, Resource("LESSON_VERSION", str(version.pk), version.sha256))
            collection = self.add(self.create(), resource)
            item = self.read(collection)["items"][0]
            self.assertEqual(item["title"], "FIRST LESSON")
            opened = collections.open_items(
                **self.common(), collection_id=collection["id"],
                expected_revision=collection["collection_revision"], item_ids=[item["id"]],
            )["opened"][0]["opened"]
        self.assertEqual(opened["number"], version.number)
        self.assertNotIn("source", opened)
        self.assertNotIn("raw", opened)
        self.assertNotIn("READ_MEDIA", seen_actions)
        self.assertNotIn("CITE", seen_actions)
        self.assertNotIn("EXPORT", seen_actions)
        graph_locks = [
            i for i, sql in enumerate(seen_sql)
            if "pg_advisory_xact_lock(546131,1)" in sql
        ]
        case_locks = [
            i for i, sql in enumerate(seen_sql)
            if '"casework_case"' in sql and "FOR UPDATE" in sql.upper()
        ]
        self.assertTrue(graph_locks, "canonical dependency prelock must remain active")
        self.assertTrue(case_locks, "canonical case rows must be locked")
        self.assertLess(graph_locks[0], case_locks[0])
        self.assertEqual(ResearchItem.objects.get(pk=item["id"]).resource, asdict(resource))
        from apps.delivery_queue.services import synthetic_queue_atomic
        from .source_rights_adapter import SourceRightsAdapter

        with synthetic_queue_atomic():
            strict = SourceRightsAdapter()
            request = dict(
                provider_id=self.directory.provider_id, subject_id="mufti-a", auth_epoch="epoch-1",
                case_ref=self.receipt["public_ref"], resource=resource,
            )
            self.assertTrue(strict.permits(**request, action="READ_METADATA"))
            for action in ("READ_MEDIA", "CITE", "EXPORT"):
                self.assertFalse(strict.permits(**request, action=action))
        with self.assertRaises(cases.CaseConflict):
            self.add(collection, replace(resource, sha256="0" * 64))
        with self.assertRaises(cases.CaseConflict):
            collections.lesson_version_resource(
                **self.common(self.receipts[1]), version_id=version.pk,
            )
        self.authority.revoke("READ_LESSON", "LESSON")
        item = self.read(collection)["items"][0]
        self.assertFalse(item["available"])
        self.assertNotIn("title", item)
        self.assertNotIn("note", item)

    def test_new_revision_does_not_retarget_and_workspace_grants_are_required(self):
        version = self.lesson(title="FIRST LESSON", source_part_id=None)
        self.rights.denied.add(("LESSON_VERSION", "DISCOVER"))
        with self.assertRaises(cases.CaseConflict):
            collections.lesson_version_resource(**self.common(), version_id=version.pk)
        self.rights.denied.clear()
        self.rights.denied.add(("LESSON_VERSION", "READ_METADATA"))
        with self.assertRaises(cases.CaseConflict):
            collections.lesson_version_resource(**self.common(), version_id=version.pk)
        self.rights.denied.clear()
        resource = collections.lesson_version_resource(**self.common(), version_id=version.pk)
        collection = self.add(self.create(), resource)
        current_series = SeriesVersion.objects.filter(series=version.lesson.series).latest("number")
        newer = scholarly.save_lesson(
            **self.common(), **self.pins(), series_id=version.lesson.series_id,
            expected_series_version=current_series.number, lesson_id=version.lesson_id,
            expected_lesson_version=1, title="SECOND LESSON", category_id=version.category_id,
            provenance="synthetic revised lesson", source_part_id=None, command_id=uuid4(),
        )
        self.assertNotEqual(newer.sha256, version.sha256)
        self.assertEqual(self.read(collection)["items"][0]["title"], "FIRST LESSON")

    def test_late_workspace_callback_rejects_revoked_scholarly_grant(self):
        version = self.lesson(source_part_id=None)
        original = self.rights.permits
        calls = 0

        def change(**kw):
            nonlocal calls
            if kw["resource"].kind == "LESSON_VERSION" and kw["action"] == "READ_METADATA":
                calls += 1
                if calls == 2:
                    self.authority.revoke("READ_LESSON", "LESSON")
            return original(**kw)

        with patch.object(self.rights, "permits", side_effect=change):
            with self.assertRaises(cases.CaseConflict):
                collections.lesson_version_resource(**self.common(), version_id=version.pk)
        self.assertGreaterEqual(calls, 2)
        self.assertEqual(ResearchItem.objects.count(), 0)

    def test_native_lesson_selection_and_revoked_note(self):
        version = self.lesson(title="PRIVATE NATIVE LESSON")
        self.create()
        client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        login = client.get("/casework/staff/login/")
        self.assertEqual(post(client, "/casework/staff/login/", {
            "credential": self.directory.credentials["mufti-a"],
        }, login).status_code, 303)
        home = client.get("/casework/staff/")
        selected = post(client, "/casework/staff/", {
            "action": "lesson_view", "case_ref": self.receipt["public_ref"],
            "lesson_version_id": str(version.pk),
        }, home)
        self.assertContains(selected, "research_collect_lesson")
        chooser = post(client, "/casework/staff/", {
            "action": "research_collect_lesson", "case_ref": self.receipt["public_ref"],
            "lesson_version_id": str(version.pk),
        }, selected)
        self.assertContains(chooser, "PRIVATE NATIVE LESSON")
        saved = post(client, "/casework/staff/", {
            "action": "research_collection_add", "case_ref": self.receipt["public_ref"],
            "state": chooser.context["result"]["collections"][0]["state"],
            "source_state": chooser.context["source_state"], "note": "PRIVATE NATIVE LESSON NOTE",
        }, chooser)
        self.assertContains(saved, "PRIVATE NATIVE LESSON")
        self.assertContains(saved, "PRIVATE NATIVE LESSON NOTE")
        self.authority.revoke("READ_LESSON", "LESSON")
        later = post(client, "/casework/staff/", {
            "action": "research_collection_open", "case_ref": self.receipt["public_ref"],
            "state": saved.context["result"]["state"],
        }, saved)
        self.assertEqual(later.status_code, 200)
        self.assertNotContains(later, "PRIVATE NATIVE LESSON")
        self.assertNotContains(later, "PRIVATE NATIVE LESSON NOTE")



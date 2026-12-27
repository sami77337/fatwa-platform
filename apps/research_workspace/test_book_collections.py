"""Native same-case saved book versions, with independent source grants."""

from dataclasses import asdict, replace

from django.test import TransactionTestCase, override_settings

from apps.casework import services as cases
from apps.research_library import services as library_services
from apps.research_library.test_support import FEATURES as BOOK_FEATURES, LibraryFixture, payload

from . import collections
from .models import ResearchItem
from .rights import Resource
from .tests import SyntheticRights

# Exact same-case book versions are a separate source kind: no TOC proxy and no
# authority inferred from item ID, metadata VIEW, or an old reviewed version.
@override_settings(**{
    **BOOK_FEATURES,
    "FATWA_RESEARCH_WORKSPACE_ENABLED": True,
    "FATWA_RESEARCH_COLLECTIONS_ENABLED": True,
})
class BookCollectionTests(LibraryFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.rights = SyntheticRights(self.receipt["public_ref"])
        configured = override_settings(FATWA_RESEARCH_WORKSPACE_RIGHTS=self.rights)
        configured.enable()
        self.addCleanup(configured.disable)

    def write(self, **changes):
        return super().write(**{
            "file_bytes": b"synthetic local book text",
            "filename": "book.txt", "media_type": "text/plain", **changes,
        })

    def create(self):
        return collections.create_collection(
            **self.common, expected_case_revision=1,
            expected_evidence_version=1, title="Private book collection",
        )

    def add_book(self, collection, resource, note="PRIVATE BOOK NOTE"):
        return collections.change_collection(
            **self.common, expected_case_revision=1, expected_evidence_version=1,
            expected_revision=collection["collection_revision"],
            collection_id=collection["id"], action="ADD", resource=resource, note=note,
        )

    def read(self, collection):
        return collections.read_collection(**self.common, collection_id=collection["id"])

    def test_exact_book_pin_read_and_independent_rights(self):
        raw = self.write(payload=payload(title="FIRST PRIVATE BOOK"))
        with self.assertRaises(cases.CaseConflict):
            collections.library_book_resource(**self.common, version_id=raw["version_id"])
        approved = self.approve(raw, uses=["READ"])
        resource = collections.library_book_resource(
            **self.common, version_id=approved["version_id"],
        )
        self.assertEqual(resource, Resource("BOOK_VERSION", approved["version_id"], approved["digest"]))
        collection = self.add_book(self.create(), resource)
        item = self.read(collection)["items"][0]
        self.assertEqual(item["title"], "FIRST PRIVATE BOOK")
        saved = ResearchItem.objects.get(pk=item["id"])
        self.assertEqual(saved.resource, asdict(resource))
        self.assertNotIn("FIRST PRIVATE BOOK", str(saved.resource))
        opened = collections.open_items(
            **self.common, collection_id=collection["id"],
            item_ids=[item["id"]], expected_revision=collection["collection_revision"],
        )["opened"][0]["opened"]
        self.assertEqual(opened["number"], 1)
        self.assertNotIn("history", opened)
        self.assertTrue(opened["has_file"])
        with self.assertRaises(cases.CaseConflict):
            library_services.authorize_material(
                **self.common, version_id=approved["version_id"], usage="CITE"
            )
        with self.assertRaises(cases.CaseConflict):
            self.add_book(collection, replace(resource, sha256="0" * 64))
        newer = self.write(
            namespace=approved["namespace"], external_id=approved["external_id"],
            expected_version=1, payload=payload(title="SECOND PRIVATE BOOK"),
        )
        self.assertNotEqual(newer["digest"], approved["digest"])
        self.assertEqual(self.read(collection)["items"][0]["title"], "FIRST PRIVATE BOOK")
        self.authority.denied.add(("READ", approved["digest"]))
        item = self.read(collection)["items"][0]
        self.assertFalse(item["available"])
        self.assertNotIn("note", item)
        self.assertNotIn("title", item)

    def test_discover_read_metadata_non_book_and_strict_adapter(self):
        approved = self.approve(self.write(), uses=["READ"])
        self.rights.denied.add(("BOOK_VERSION", "DISCOVER"))
        with self.assertRaises(cases.CaseConflict):
            collections.library_book_resource(**self.common, version_id=approved["version_id"])
        self.rights.denied.clear()
        self.rights.denied.add(("BOOK_VERSION", "READ_METADATA"))
        with self.assertRaises(cases.CaseConflict):
            collections.library_book_resource(**self.common, version_id=approved["version_id"])
        self.rights.denied.clear()
        # Strict external registry does not own native library material; its
        # exact book identity check must still reject any other requested use.
        from apps.research_workspace.source_rights_adapter import SourceRightsAdapter
        from apps.delivery_queue.services import synthetic_queue_atomic
        with synthetic_queue_atomic():
            policy = SourceRightsAdapter()
            kw = dict(provider_id=self.directory.provider_id, subject_id="editor",
                      auth_epoch="epoch-1", case_ref=self.receipt["public_ref"],
                      resource=Resource("BOOK_VERSION", approved["version_id"], approved["digest"]))
            self.assertTrue(policy.permits(**kw, action="READ_METADATA"))
            self.assertFalse(policy.permits(**kw, action="CITE"))
            self.assertFalse(policy.permits(**kw, action="EXPORT"))
        non_book = self.approve(self.write(payload=payload(kind="DOCUMENT")), uses=["READ"])
        with self.assertRaises(cases.CaseConflict):
            collections.library_book_resource(**self.common, version_id=non_book["version_id"])

    def test_late_workspace_callback_cannot_release_revoked_book(self):
        from unittest.mock import patch

        approved = self.approve(self.write(), uses=["READ"])
        original = self.rights.permits
        late_calls = 0

        def changing(**kw):
            nonlocal late_calls
            if kw["resource"].kind == "BOOK_VERSION" and kw["action"] == "READ_METADATA":
                late_calls += 1
                if late_calls == 2:
                    self.authority.denied.add(("READ", approved["digest"]))
            return original(**kw)

        with patch.object(self.rights, "permits", side_effect=changing):
            with self.assertRaises(cases.CaseConflict):
                collections.library_book_resource(
                    **self.common, version_id=approved["version_id"],
                )
        self.assertGreaterEqual(late_calls, 2)
        self.assertEqual(ResearchItem.objects.count(), 0)

    def test_native_from_library_exact_selection_and_revocation(self):
        from django.test import Client
        from tests.casework.test_http import post

        row = self.approve(self.write(payload=payload(title="PRIVATE BOOK TITLE")), uses=["READ"])
        self.create()
        client = Client(enforce_csrf_checks=True, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        login = client.get("/casework/staff/login/")
        authenticated = post(client, "/casework/staff/login/", {
            "credential": "synthetic-editor-credential-32-characters",
        }, login)
        self.assertEqual(authenticated.status_code, 303)
        # Existing library action and existing collection chooser are both native.
        page = client.get("/casework/staff/")
        selected = post(client, "/casework/staff/", {
            "action": "rl_item", "case_ref": self.receipt["public_ref"],
            "version_id": row["version_id"],
        }, page)
        self.assertContains(selected, "research_collect_book")
        chooser = post(client, "/casework/staff/", {
            "action": "research_collect_book", "case_ref": self.receipt["public_ref"],
            "version_id": row["version_id"],
        }, selected)
        self.assertContains(chooser, "PRIVATE BOOK TITLE")
        source_state = chooser.context["source_state"]
        collection_state = chooser.context["result"]["collections"][0]["state"]
        saved = post(client, "/casework/staff/", {
            "action": "research_collection_add", "case_ref": self.receipt["public_ref"],
            "state": collection_state, "source_state": source_state,
            "note": "PRIVATE NATIVE NOTE",
        }, chooser)
        self.assertContains(saved, "PRIVATE BOOK TITLE")
        self.assertContains(saved, "PRIVATE NATIVE NOTE")
        self.authority.denied.add(("READ", row["digest"]))
        later = post(client, "/casework/staff/", {
            "action": "research_collection_open", "case_ref": self.receipt["public_ref"],
            "state": saved.context["result"]["state"],
        }, saved)
        self.assertEqual(later.status_code, 200)
        self.assertNotContains(later, "PRIVATE BOOK TITLE")
        self.assertNotContains(later, "PRIVATE NATIVE NOTE")

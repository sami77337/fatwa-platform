"""Pure tests of the authorized library-book DTO identity/projection contract."""
from copy import deepcopy
from unittest import TestCase

from .book_contract import book_projection

VERSION = "f266977c-8a40-4f76-82bb-aba73d61b81b"
DIGEST = "a" * 64


def authorized_dto():
    return {
        "version_id": VERSION,
        "digest": DIGEST,
        "number": 2,
        "payload": {
            "kind": "BOOK", "title": "عنوان كتاب تجريبي",
            "work_title": "عمل اصطناعي", "edition_label": "طبعة 2",
            "creator": "مؤلف اصطناعي", "source_locator": "ص 10",
            "source_version": "fixture-2", "recorded_text": "PRIVATE TEXT",
            "rights_basis": "PRIVATE BASIS", "provenance": "PRIVATE PROVENANCE",
        },
        "file": {"filename": "PRIVATE NAME", "sha256": "b" * 64},
        "history": [{"note": "PRIVATE NOTE"}],
    }


class BookCollectionContractTests(TestCase):
    def test_exact_version_and_bounded_metadata_only(self):
        result = book_projection(authorized_dto(), VERSION, DIGEST)
        self.assertEqual(result, {
            "title": "عنوان كتاب تجريبي", "work_title": "عمل اصطناعي",
            "edition_label": "طبعة 2", "creator": "مؤلف اصطناعي",
            "source_locator": "ص 10", "source_version": "fixture-2",
            "number": 2, "has_file": True,
        })
        self.assertNotIn("PRIVATE", str(result))

    def test_rejects_wrong_kind_id_digest_and_version_number(self):
        for change in (
            {"version_id": "a"}, {"digest": "b" * 64},
            {"number": True}, {"number": 0}, {"number": 65},
            {"payload": {**authorized_dto()["payload"], "kind": "AUDIO"}},
        ):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    book_projection({**authorized_dto(), **change}, VERSION, DIGEST)

    def test_missing_title_or_invalid_file_state_does_not_leak(self):
        data = deepcopy(authorized_dto())
        del data["payload"]["title"]
        with self.assertRaises(ValueError):
            book_projection(data, VERSION, DIGEST)
        data = authorized_dto()
        data["file"] = "not a file DTO"
        with self.assertRaises(ValueError):
            book_projection(data, VERSION, DIGEST)

    def test_descriptive_reference_is_marked_without_a_file(self):
        row = authorized_dto()
        row["file"] = None
        self.assertFalse(book_projection(row, VERSION, DIGEST)["has_file"])

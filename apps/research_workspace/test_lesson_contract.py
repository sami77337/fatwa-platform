"""Pure exact LessonVersion metadata projection tests."""

from unittest import TestCase

from .lesson_contract import lesson_projection

VERSION = "c63301c0-f76e-4d8f-9a54-124d098e5fed"
DIGEST = "a" * 64


def dto():
    return {
        "version_id": VERSION, "sha256": DIGEST, "version": 2,
        "title": "درس اصطناعي", "series_title": "سلسلة اختبار",
        "category": "تصنيف محلي", "owner_case_ref": "PRIVATE CASE",
        "source": {"sha256": "b" * 64, "filename": "PRIVATE FILE"},
        "can_read_media": False, "teachers": [{"name": "PRIVATE TEACHER"}],
        "history": [{"actor": "PRIVATE ACTOR"}], "provenance": "PRIVATE SOURCE",
    }


class LessonCollectionContractTests(TestCase):
    def test_pins_exact_version_and_returns_metadata_not_media(self):
        self.assertEqual(lesson_projection(dto(), VERSION, DIGEST), {
            "title": "درس اصطناعي", "series_title": "سلسلة اختبار",
            "category": "تصنيف محلي", "number": 2,
        })

    def test_wrong_id_digest_and_noninteger_version_denied(self):
        for alteration in (
            {"version_id": "other"}, {"sha256": "b" * 64},
            {"version": True}, {"version": 0}, {"version": 129},
        ):
            with self.subTest(alteration=alteration):
                with self.assertRaises(ValueError):
                    lesson_projection({**dto(), **alteration}, VERSION, DIGEST)

    def test_invalid_uuid_missing_title_and_wrong_metadata_type_denied(self):
        with self.assertRaises(ValueError):
            lesson_projection({**dto(), "version_id": "bad"}, "bad", DIGEST)
        for alteration in ({"title": ""}, {"series_title": None}, {"category": {"unsafe": "field"}}):
            with self.subTest(alteration=alteration):
                with self.assertRaises(ValueError):
                    lesson_projection({**dto(), **alteration}, VERSION, DIGEST)

    def test_media_availability_absent_or_true_does_not_change_metadata(self):
        original = dto()
        without = {key: value for key, value in original.items() if key not in {"source", "can_read_media"}}
        self.assertEqual(
            lesson_projection(without, VERSION, DIGEST),
            lesson_projection({**original, "can_read_media": True}, VERSION, DIGEST),
        )

"""Pure minimum projection of a previously authorized, exact native book DTO."""

import re
from uuid import UUID

FIELDS = ("title", "work_title", "edition_label", "creator", "source_locator", "source_version")


def book_projection(dto, version_id, digest):
    """Never interpret a source as an authorization, or return file/history data."""
    try:
        if (
            type(version_id) is not str
            or str(UUID(version_id)) != version_id
            or type(digest) is not str
            or re.fullmatch(r"[a-f0-9]{64}", digest) is None
            or type(dto) is not dict
            or dto["version_id"] != version_id
            or dto["digest"] != digest
            or type(dto["number"]) is not int
            or not 1 <= dto["number"] <= 64
            or type(dto["payload"]) is not dict
            or dto["payload"]["kind"] != "BOOK"
            or (dto["file"] is not None and type(dto["file"]) is not dict)
        ):
            raise ValueError()
        values = {key: dto["payload"][key] for key in FIELDS}
        if (
            any(type(value) is not str or len(value) > 4000 for value in values.values())
            or not values["title"].strip()
            or not values["work_title"].strip()
            or not values["source_version"].strip()
        ):
            raise ValueError()
        return {**values, "number": dto["number"], "has_file": dto["file"] is not None}
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("research_book_source_changed") from exc

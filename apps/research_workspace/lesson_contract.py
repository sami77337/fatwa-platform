"""Minimum projection of a previously authorized exact native lesson version."""

import re
from uuid import UUID

FIELDS = ("title", "series_title", "category")


def lesson_projection(dto, version_id, digest):
    """Validate exact identity and omit all recording, history and actor fields."""
    try:
        if (
            type(version_id) is not str
            or str(UUID(version_id)) != version_id
            or type(digest) is not str
            or re.fullmatch(r"[a-f0-9]{64}", digest) is None
            or type(dto) is not dict
            or dto["version_id"] != version_id
            or dto["sha256"] != digest
            or type(dto["version"]) is not int
            or not 1 <= dto["version"] <= 128
        ):
            raise ValueError()
        values = {key: dto[key] for key in FIELDS}
        if any(type(v) is not str or not v.strip() or len(v) > 4000 for v in values.values()):
            raise ValueError()
        return {**values, "number": dto["version"]}
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError("research_lesson_source_changed") from exc

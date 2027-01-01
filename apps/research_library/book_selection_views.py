"""Native browser-bound book-range source and literal selection forms."""

from django.core.signing import BadSignature
from django.middleware.csrf import get_token
from django.shortcuts import render

from apps.canonical_search import research_selection
from apps.canonical_search import views as search_views
from apps.canonical_search.research_selection_views import MAX_PHRASE_JSON, MAX_TICKET
from apps.canonical_search.text import canonical
from apps.casework_web.guard import private
from apps.casework_web.views import InvalidForm

from . import book_selection

SLOTS = tuple(range(1, research_selection.MAX_MATERIALS + 1))
FIELDS = {"phrase_lines"} | {f"{key}_{i}" for i in SLOTS for key in ("locator", "start", "end")}
STATE = {"kind", "case_ref", "version_id", "version_digest", "blob_sha256", "binding"}


def _offset(value):
    if (
        type(value) is not str
        or not 1 <= len(value) <= len(str(book_selection.MAX_TEXT))
        or not value.isascii()
        or not value.isdecimal()
        or int(value) > book_selection.MAX_TEXT
    ):
        raise InvalidForm("book_research_offset_invalid")
    return int(value)


def _selection(request, base, fields, slot):
    locator, start, end = (fields[f"{key}_{slot}"] for key in ("locator", "start", "end"))
    if not any((locator, start, end)):
        return None
    if not locator or len(locator) > MAX_TICKET:
        raise InvalidForm("book_research_locator_invalid")
    try:
        state = search_views._read_state(
            request, base, {"case_ref": fields["case_ref"], "state": locator}
        )
    except (BadSignature, ValueError, TypeError) as exc:
        raise InvalidForm("book_research_locator_invalid") from exc
    if set(state) != STATE or state["kind"] != "research-book-v1":
        raise InvalidForm("book_research_locator_invalid")
    return {key: state[key] for key in ("version_id", "version_digest", "blob_sha256")} | {
        "start": _offset(start),
        "end": _offset(end),
    }


def _phrases(raw):
    if type(raw) is not str or not 1 <= len(raw) <= MAX_PHRASE_JSON:
        raise InvalidForm("book_research_phrase_capacity")
    raw = raw.replace("\r\n", "\n")
    if "\r" in raw:
        raise InvalidForm("book_research_phrase_separator")
    if raw.endswith("\n"):
        raw = raw[:-1]
    rows = raw.split("\n")
    if not 1 <= len(rows) <= research_selection.MAX_PHRASES or any(not row.strip() for row in rows):
        raise InvalidForm("book_research_phrase_lines")
    return rows


def source(request, base, fields):
    with book_selection.source_projection(**base, version_id=fields["version_id"]) as source:
        state = search_views._state(
            request,
            base,
            {
                "kind": "research-book-v1",
                "case_ref": source["case_ref"],
                **{
                    key: source["pin"][key]
                    for key in ("version_id", "version_digest", "blob_sha256")
                },
            },
        )
        if len(state) > MAX_TICKET:
            raise InvalidForm("book_research_locator_capacity")
        get_token(request)
        return private(
            render(
                request,
                "research_library/book_research_source.html",
                {
                    "source": source,
                    "locator": state,
                    "slots": SLOTS,
                    "case_ref": fields["case_ref"],
                    "maximum": book_selection.MAX_TEXT,
                },
            )
        )


def compare(request, base, fields):
    book_selection.enabled(base["provider"])
    rows = [_selection(request, base, fields, slot) for slot in SLOTS]
    with book_selection.compare_projection(
        **base,
        selections=[row for row in rows if row is not None],
        phrases=_phrases(fields["phrase_lines"]),
    ) as result:
        entries = [
            {"material": material, "pin_json": canonical(material["pin"])}
            for material in result["materials"]
        ]
        get_token(request)
        return private(
            render(
                request,
                "research_library/book_research_result.html",
                {
                    "result": result,
                    "entries": entries,
                    "case_ref": fields["case_ref"],
                },
            )
        )

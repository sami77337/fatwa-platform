"""Native synthetic POST for explicitly selected, exact source ranges."""

import json

from django.middleware.csrf import get_token
from django.shortcuts import render

from apps.casework import services as cases
from apps.casework_web.guard import private
from apps.casework_web.views import InvalidForm

from . import research_selection
from .text import canonical, digest

MAX_TICKET = 4096
MAX_SELECTION_JSON = 40000
MAX_PHRASE_JSON = 4096
ITEM_KEYS = {"case_ref", "state", "start", "end"}
STATE_KEYS = {
    "binding", "kind", "case_ref", "case_id", "generation_id", "document_id",
    "pin_digest", "open_action", "open_state",
}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidForm("research_selection_duplicate_key")
        result[key] = value
    return result


def _invalid_constant(_):
    raise InvalidForm("research_selection_json_invalid")


def _array(value, limit):
    if type(value) is not str or not 1 <= len(value) <= limit:
        raise InvalidForm("research_selection_json_capacity")
    try:
        rows = json.loads(value, object_pairs_hook=_unique, parse_constant=_invalid_constant)
    except (ValueError, RecursionError, OverflowError) as exc:
        raise InvalidForm("research_selection_json_invalid") from exc
    if type(rows) is not list:
        raise InvalidForm("research_selection_array_required")
    return rows


def source_locator(request, base, opened, selected):
    """Issue a short-lived browser locator only after native OPEN and SEARCH.

    Ordinary query and semantic-result opening already enforce both exact rights
    inside the canonical projection. A dictionary/shadow direct source open
    can be read-only, and does not issue this research selection locator.
    """
    if not research_selection.available() or not opened or not selected:
        return ""
    if "query" in selected:
        open_action = "cs_source"
    elif "ranker_pin_digest" in selected:
        open_action = "cs_semantic_source"
    else:
        return ""
    if opened["pin"]["kind"] == "ANSWER" and opened["pin"].get("approved") is not True:
        return ""
    from . import views

    research_selection._enabled(base["provider"])
    case_ref = opened["case_ref"]
    state = views._state(request, base, {
        "kind": "research-source-v1",
        "case_ref": case_ref,
        "case_id": opened["case_id"],
        "generation_id": opened["generation_id"],
        "document_id": opened["document_id"],
        "pin_digest": digest(opened["pin"]),
        "open_action": open_action,
        "open_state": views._state(request, base, {**selected, "case_ref": case_ref}),
    })
    if len(state) > MAX_TICKET:
        # Do not make independent source opening depend on an oversized optional
        # composition ticket. No selection or implicit partial range is issued.
        return ""
    return canonical({
        "case_ref": case_ref, "state": state, "start": None, "end": None,
    })


def _selection(request, base, row):
    from . import views

    if (
        type(row) is not dict
        or set(row) != ITEM_KEYS
        or type(row["case_ref"]) is not str
        or not 1 <= len(row["case_ref"]) <= 40
        or type(row["state"]) is not str
        or not 1 <= len(row["state"]) <= MAX_TICKET
        or type(row["start"]) is not int
        or type(row["end"]) is not int
    ):
        raise InvalidForm("research_selection_locator_invalid")
    state = views._read_state(request, base, row)
    if (
        set(state) != STATE_KEYS
        or state["kind"] != "research-source-v1"
        or state["open_action"] not in {"cs_source", "cs_semantic_source"}
        or type(state["open_state"]) is not str
        or not 1 <= len(state["open_state"]) <= MAX_TICKET
    ):
        raise InvalidForm("research_selection_state_invalid")
    return (
        {
            **{key: state[key] for key in ("case_id", "generation_id", "document_id", "pin_digest")},
            "start": row["start"], "end": row["end"],
        },
        {"case_ref": state["case_ref"], "action": state["open_action"], "state": state["open_state"]},
    )


def handle(request, base, fields):
    """Reject the whole native projection if any selection or final grant changed."""
    research_selection._enabled(base["provider"])
    rows = _array(fields["selections"], MAX_SELECTION_JSON)
    phrases = _array(fields["phrases"], MAX_PHRASE_JSON)
    if not 2 <= len(rows) <= research_selection.MAX_MATERIALS:
        raise InvalidForm("research_selection_capacity")
    selections, reopen = zip(*(_selection(request, base, row) for row in rows), strict=True)
    # Rendering and private response creation are inside this very same native
    # boundary. Never call standalone group() and render its result afterwards.
    with research_selection.projection(
        **base, scope=fields["scope"], selections=list(selections), phrases=phrases,
    ) as result:
        material_rows = []
        for material, source in zip(result["materials"], reopen, strict=True):
            if material["case_ref"] != source["case_ref"]:
                raise cases.CaseConflict("research_selection_unavailable")
            material_rows.append({
                "material": material, "source": source,
                "pin_json": canonical(material["pin"]),
            })
        get_token(request)
        return private(render(request, "canonical_search/research_selection.html", {
            "case_ref": fields["case_ref"], "result": result, "material_rows": material_rows,
        }))

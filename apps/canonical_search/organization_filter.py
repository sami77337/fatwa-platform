"""Explicit current organization filtering inside an authorized canonical scope."""

from django.apps import apps

from apps.casework import services as cases


def available():
    if not apps.is_installed("apps.case_organization"):
        return False
    from apps.case_organization import services as organization

    return organization.enabled()


def choices():
    if not available():
        return ()
    from apps.case_organization import services as organization

    return tuple(organization.QUESTION_TYPES.items())


def prepare(context, *, tag=None, question_type=None):
    if tag is None and question_type is None:
        return None
    if (
        not available()
        or context.action not in {"SEARCH", "OPEN"}
        or context.organization_selection is not None
    ):
        raise cases.CaseConflict("search_organization_unavailable")
    from apps.case_organization import services as organization

    tag = "" if tag is None else tag
    question_type = "" if question_type is None else question_type
    organization._text(tag, 48, optional=True)
    organization._text(question_type, 32, optional=True)
    if not (tag or question_type) or (
        question_type and question_type not in organization.QUESTION_TYPES
    ):
        raise cases.CaseConflict("search_organization_filter_invalid")
    context.organization_selection = Selection(context, organization, tag, question_type)
    return context.organization_selection


class Selection:
    def __init__(self, context, organization, tag, question_type):
        self.context, self.organization = context, organization
        self.info = {
            "tag": tag,
            "question_type": question_type,
            "question_type_label": organization.QUESTION_TYPES.get(question_type, ""),
        }
        self.pins = {}

    @staticmethod
    def _pins(rows):
        return tuple((str(row.pk), row.version, row.sha256) for row in rows)

    def includes(self, case, *, kind="ALL", opened_pin=None):
        key = str(case.pk)
        if (
            self.context.cases.get(key) is not case
            or (self.context.action == "OPEN" and (
                opened_pin is None or (key, "SEARCH") not in self.context.extra_permissions
            ))
            or key not in self.context.documents
        ):
            raise cases.CaseConflict("search_organization_scope_invalid")
        if self.context.action == "OPEN":
            # Ordinary OPEN uses READ. Filtered reopening additionally requires
            # the exact source be SEARCH-eligible before metadata is examined.
            self.context.require_organization_search_source(case, opened_pin)
        if not any(
            kind == "ALL" or source.kind == kind
            for source in self.context.documents[key].values()
        ):
            return False
        if not available():
            raise cases.CaseConflict("search_organization_unavailable")
        rows = self.organization._rows(case)
        pins = self._pins(rows)
        if self.pins.setdefault(key, pins) != pins:
            raise cases.CaseConflict("search_organization_changed")
        if not rows:
            return False
        latest = rows[-1]
        return (
            (not self.info["tag"] or self.info["tag"] in latest.tags)
            and (not self.info["question_type"] or self.info["question_type"] in latest.question_types)
        )

    def version(self, case_id):
        return self.pins[str(case_id)][-1][1]

    def finish(self):
        if not available():
            raise cases.CaseConflict("search_organization_unavailable")
        # Canonical case locks remain held; compare the full verified history
        # after all source, identity and render callbacks, including absence.
        for key, pins in self.pins.items():
            if self._pins(self.organization._rows(self.context.cases[key])) != pins:
                raise cases.CaseConflict("search_organization_changed")

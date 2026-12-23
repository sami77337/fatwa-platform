"""Render-only accessibility evidence for the ordinary selected-export desk."""

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from tests.editorial_demo.test_comparison_accessibility import RenderedPage


class ExportControlContextTests(SimpleTestCase):
    def test_selected_and_history_controls_keep_distinct_context_and_original_forms(self):
        first = {
            "id": "synthetic-job-1",
            "state_label": "synthetic state",
            "state": "PARTIAL",
            "attempt": 1,
            "revision": 4,
            "request_key": "synthetic-request-1",
            "can_queue": True,
            "can_build": False,
            "can_download": True,
            "can_cancel": True,
        }
        selected = {**first, "request_key": "synthetic-selected-request"}
        other = {
            **first,
            "id": "synthetic-job-2",
            "request_key": "synthetic-request-2",
            "attempt": 1,
            "state": "QUEUED",
            "revision": 7,
            "can_queue": False,
            "can_build": True,
            "can_download": False,
        }
        html = render_to_string(
            "selected_exports/desk.html",
            {
                "case_ref": "synthetic-case",
                "selected_job": selected,
                "jobs": [first, other],
                "csrf_token": "synthetic-csrf",
            },
        )
        page = RenderedPage(html).root
        groups = page.find("div", **{"class": "job-actions"})
        self.assertEqual(len(groups), 3)
        (selected_section,) = page.find("section", id="selected-export-job")
        self.assertIn(selected["id"], selected_section.text)
        action_fields = {
            "exports_job": (),
            "exports_queue": ("revision", "request_key"),
            "exports_build": ("request_key",),
            "exports_download": ("request_key",),
            "exports_cancel": ("revision", "request_key"),
        }
        action_names = set()
        group_labels = set()
        for group, job, context in zip(
            groups,
            (selected, first, other),
            ("المهمة المحددة", "المهام المحفوظة", "المهام المحفوظة"),
        ):
            self.assertEqual(group.attrs.get("role"), "group")
            self.assertIn(context, group.attrs["aria-label"])
            self.assertIn(job["id"], group.attrs["aria-label"])
            group_labels.add(group.attrs["aria-label"])
            seen = set()
            for form in group.find("form"):
                self.assertEqual(form.attrs, {"method": "post", "action": "/casework/staff/"})
                fields = {node.attrs["name"]: node.attrs["value"] for node in form.find("input")}
                action = fields["action"]
                seen.add(action)
                expected = {
                    "action": action,
                    "case_ref": "synthetic-case",
                    "job_id": job["id"],
                    "csrfmiddlewaretoken": "synthetic-csrf",
                    **{field: str(job[field]) for field in action_fields[action]},
                }
                self.assertEqual(fields, expected)
                (button,) = form.find("button", type="submit")
                name = button.attrs["aria-label"]
                self.assertTrue(name.startswith(button.text.strip()))
                self.assertIn(context, name)
                self.assertIn(job["id"], name)
                action_names.add(name)
            self.assertEqual(
                seen,
                {"exports_job", "exports_cancel"}
                | {
                    action
                    for action, flag in (
                        ("exports_queue", "can_queue"),
                        ("exports_build", "can_build"),
                        ("exports_download", "can_download"),
                    )
                    if job[flag]
                },
            )
        self.assertEqual(len(group_labels), 3)
        self.assertEqual(len(action_names), 11)
        ids = [node.attrs["id"] for node in page.find() if "id" in node.attrs]
        self.assertEqual(len(ids), len(set(ids)))

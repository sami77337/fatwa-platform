"""Offline pairing tests with fabricated archives; these are not QA receipts."""
import hashlib
import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from infra.dev import functional_continuation_receipt as registry
from infra.dev import functional_scope_receipt as completion
from infra.dev import functional_verify as campaign
from infra.dev import pilot_receipt_pair as pair

HEAD = "a" * 40
RUN = "123456"
ATTEMPT = "2"
HOLD = {"gate_b": "NOT_PASSED", "gates_c_d_e": "HOLD", "phase_01": "BLOCKED",
        "deployment": "NOT_DEPLOYED"}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(data):
    return json.dumps(data, sort_keys=True).encode()


def fixture(major):
    """Minimal archive matching the emitted envelope and hashes, not real results."""
    files = {}
    def add(path, data):
        raw = data if isinstance(data, bytes) else encoded(data)
        files[path] = raw
        return {"path": ".local/qa/" + path, "sha256": sha(raw), "size": len(raw)}

    base = f"functional-completion/pg{major}"
    continuation = f"functional-continuation/pg{major}"
    plans = {name: json.loads(path.read_bytes()) for name, path in (
        ("completion", completion.PLAN), ("continuation", registry.PLAN),
    )}
    stages = []
    stage_proofs = []
    journeys = (*registry.PRIOR_BROWSER_JOURNEYS, *registry.NEW_BROWSER_JOURNEYS)
    browser_ids = sorted(j[0] for j in journeys)
    logs = {
        "affected": b"\n" + b"-" * 70 + b"\nRan 12 tests in 1.0s\n\nOK\n",
        "browser": ("\n".join(f"{i.rsplit('.', 1)[-1]} ({i}) ... ok" for i in browser_ids)
                    + "\nRan 55 tests in 1.0s\n\nOK\n").encode(),
    }
    for name, command in pair.stage_commands().items():
        raw = logs.get(name, b"synthetic fixture only\n")
        if name in pair.SEPARATE:
            method = pair.SEPARATE[name][0].rsplit(".", 1)[-1]
            raw = f"{method} ({pair.SEPARATE[name][0]}) ... ok\nRan 1 test in 1.0s\n\nOK\n".encode()
        pin = add(f"{base}/{name}.log", raw)
        stage = dict(name=name, command=command, exit_code=0, log_sha256=pin["sha256"])
        if name in {"research_selection_browser", "lesson_research_browser", "affected"}:
            stage["runner_log_bytes"] = len(raw)
        stages.append(stage)
        stage_proofs.append({**pin, "stage": name, "command": command})
    b_log = next(p for p in stage_proofs if p["stage"] == "browser")
    b_log = {k: b_log[k] for k in ("path", "sha256", "size")}
    browser_proofs = []
    completion_proofs = []
    for name, path, kind in journeys:
        row = dict(test_id=name, execution_log=b_log)
        if kind != "execution_log":
            member = path.removeprefix(".local/qa/")
            row.update(add(member, {"status": "PASS"}))
            prefix = str(Path(member).parent).replace("\\", "/")
            # The consumer checks archived bytes, not actual browser semantics.
            row["artifacts"] = [add(prefix + "/fixture-320.png", b"unit-test only 320"),
                                add(prefix + "/fixture-1280.png", b"unit-test only 1280")]
            if kind not in {"assignments", "casework"}:
                row["artifacts"].append(add(prefix + "/fixture-trace.zip", b"unit fixture only"))
            row["evidence_kind"] = "json_and_execution_log"
        else:
            row["evidence_kind"] = "execution_log"
        browser_proofs.append(row)
    for path in completion.BROWSER_PROOFS:
        member = "functional-completion/" + path
        completion_proofs.append({"path": ".local/qa/" + member, "sha256": sha(files[member])})
    other_proofs = {}
    for name, (test_id, path, images) in pair.SEPARATE.items():
        folder = path.rsplit("/", 1)[0]
        screenshots = {key: add(folder + "/" + image, b"unit fixture only")["sha256"]
                       for key, image in images.items()}
        pin = add(path, {"test_id": test_id, "status": "PASS", "sandbox": True,
                         "screenshots_sha256": screenshots})
        other_proofs[name + "_proof"] = {k: pin[k] for k in ("path", "sha256")} | {"test_id": test_id}
    expected_tables = sorted({*registry.PRIOR_TABLES, *(
        table for group in registry.NEW_WORKFLOWS.values() for table in group
    )})
    expected_workflows = sorted({*registry.PRIOR_WORKFLOWS, *registry.NEW_WORKFLOWS})
    restored = {w: {"fixture_only": True} for w in expected_workflows}
    recovery = {
        **{key: True for key in pair.RECOVERY_TRUE}, "status": "PASS", "tested_sha": HEAD,
        "postgres_major": major, "plaintext_dump_present": False,
        "tables": {t: {"rows": 1} for t in expected_tables},
        "additional_workflows": expected_workflows, "restored_workflow_results": restored,
    }
    rec_pin = add(f"functional-continuation/recovery-pg{major}.json", recovery)
    scanner = add("upload-security-engine/result.json", {
        "schema": "fatwa.upload-security.clamav-acceptance.v1", "status": "PASSED",
        "real_engine_verified": True, "tested_sha": HEAD, "workflow_run_id": RUN,
        "workflow_run_attempt": ATTEMPT, "production_changed": False,
        "domain_rows_written": False, "main_merged": False, "deployment": "NOT_DEPLOYED",
        "failure_stage": None,
    })
    e = {
        "tested_sha": HEAD, "postgres": f"postgres (PostgreSQL) {major}.7",
        "status": "PASS", "browser_requested": True, "stages": stages,
        "scope_audit_status": "PASS", "continuation_scope_status": "PASS",
        **other_proofs,
    }
    add(f"{base}/execution.json", e)
    add(f"{continuation}/execution.json", e)
    add(f"{base}/scope-audit.json", {
        "schema": "fatwa.functional-scope-execution.v1", "status": "PASS", "tested_sha": HEAD,
        "postgres": e["postgres"], "scope_plan_sha256": sha(completion.PLAN.read_bytes()),
        "source_inventory": plans["completion"]["source_inventory"], "release_state": HOLD,
        "protected_browser_proofs": completion_proofs,
    })
    add(f"{continuation}/scope-audit.json", {
        "schema": "fatwa.functional-continuation-scope-receipt.v1", "status": "PASS",
        "tested_sha": HEAD, "postgres_major": major,
        "scope_plan_sha256": sha(registry.PLAN.read_bytes()),
        "source_inventory": plans["continuation"]["source_inventory"], "release_state": HOLD,
        "affected_tests": 12, "executed_test_labels": campaign.LABELS,
        "protected_browser_tests": len(browser_ids), "protected_browser_test_ids": browser_ids,
        "browser_proofs": browser_proofs, "stage_receipts": stage_proofs,
        "actual_upload_engine_proof": {**scanner, "tested_sha": HEAD, "workflow_run_id": RUN},
        "encrypted_recovery_proof": {**rec_pin, "total_nonempty_tables": len(expected_tables),
                                     "restored_workflow_results": restored},
    })
    return files


class PilotPairTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.root = Path(self.root.name)

    def archive(self, name, files, extra=None):
        path = self.root / name
        with zipfile.ZipFile(path, "w") as archive:
            for member, raw in files.items():
                archive.writestr(member, raw)
            if extra:
                archive.writestr(*extra)
        return path, sha(path.read_bytes())

    def check(self, first=None, second=None):
        return pair.verify_pair(
            first or self.archive("17.zip", fixture(17)),
            second or self.archive("18.zip", fixture(18)),
            expected_sha=HEAD, run_id=RUN, run_attempt=ATTEMPT,
        )

    def test_valid_pair_is_consistency_only_no_approval(self):
        report = self.check()
        self.assertEqual(report["status"], "SYNTHETIC_QA_PAIR_CONSISTENT")
        self.assertFalse(report["archive_origin_independently_authenticated"])
        self.assertEqual(report["release_state"], HOLD)
        self.assertEqual(report["owner_acceptance"], "NOT_EVALUATED")
        self.assertEqual([m["postgres_major"] for m in report["majors"]], [17, 18])
        self.assertNotIn("completed_original_owner_points", report)

    def test_mixed_major_head_and_run_rejected(self):
        with self.assertRaises(pair.ReceiptError):
            self.check(second=self.archive("wrong.zip", fixture(17)))
        for field, value in (("tested_sha", "b"*40), ("workflow_run_id", "999"),
                             ("workflow_run_attempt", "1")):
            with self.subTest(field=field):
                files = fixture(18)
                name = "functional-completion/pg18/execution.json" if field == "tested_sha" else "upload-security-engine/result.json"
                changed = json.loads(files[name])
                changed[field] = value
                files[name] = encoded(changed)
                if field == "tested_sha":
                    files["functional-continuation/pg18/execution.json"] = files[name]
                else:
                    scope = "functional-continuation/pg18/scope-audit.json"
                    receipt = json.loads(files[scope])
                    pin = receipt["actual_upload_engine_proof"]
                    pin["sha256"] = sha(files[name])
                    pin["size"] = len(files[name])
                    if field == "workflow_run_id":
                        pin[field] = value
                    files[scope] = encoded(receipt)
                with self.assertRaisesRegex(pair.ReceiptError, "exact-head" if field == "tested_sha" else "Scanner proof run"):
                    self.check(second=self.archive("wrong.zip", files))

    def test_resealed_ambiguous_affected_log_rejected(self):
        # Update every hash and count declaration, so only the semantic gate
        # rejects the malformed runner stream, not its integrity pins.
        for transform in (
            lambda raw: raw + b"unexpected output\n",
            lambda raw: raw + raw,
            lambda raw: b"Ran 1 test in 1.0s\n\nOK\n" + raw,
            lambda raw: b"FAILED (errors=1)\n" + raw,
            lambda raw: raw.replace(b"-" * 70 + b"\n", b""),
        ):
            with self.subTest(transform=transform):
                files = fixture(17)
                path = "functional-completion/pg17/affected.log"
                raw = files[path] = transform(files[path])
                for base in ("functional-completion/pg17", "functional-continuation/pg17"):
                    name = base + "/execution.json"
                    e = json.loads(files[name])
                    next(row for row in e["stages"] if row["name"] == "affected").update(
                        log_sha256=sha(raw), runner_log_bytes=len(raw)
                    )
                    files[name] = encoded(e)
                name = "functional-continuation/pg17/scope-audit.json"
                receipt = json.loads(files[name])
                ref = next(row for row in receipt["stage_receipts"] if row["stage"] == "affected")
                ref.update(sha256=sha(raw), size=len(raw))
                files[name] = encoded(receipt)
                with self.assertRaisesRegex(pair.ReceiptError, "Affected test count or success differs"):
                    self.check(first=self.archive("ambiguous.zip", files))

    def test_old_receipt_count_cannot_be_reinterpreted(self):
        files = fixture(17)
        path = "functional-continuation/pg17/scope-audit.json"
        receipt = json.loads(files[path])
        receipt["affected_tests"] = 1
        files[path] = encoded(receipt)
        with self.assertRaisesRegex(pair.ReceiptError, "Affected test count or success differs"):
            self.check(first=self.archive("old-count.zip", files))

    def test_missing_runner_boundary_cannot_be_inferred(self):
        files = fixture(17)
        for base in ("functional-completion/pg17", "functional-continuation/pg17"):
            name = base + "/execution.json"
            e = json.loads(files[name])
            affected = next(row for row in e["stages"] if row["name"] == "affected")
            affected.pop("runner_log_bytes")
            files[name] = encoded(e)
        with self.assertRaisesRegex(pair.ReceiptError, "Affected test count or success differs"):
            self.check(first=self.archive("old-boundary.zip", files))

    def test_mutated_missing_or_failed_evidence_rejected(self):
        for name in ("functional-completion/pg17/affected.log",
                     "functional-continuation/recovery-pg17.json",
                     "functional-continuation/lesson-research-browser/lesson-320.png"):
            with self.subTest(name=name):
                files = fixture(17)
                files[name] = b"mutated after receipt"
                with self.assertRaises(pair.ReceiptError):
                    self.check(first=self.archive("changed.zip", files))
        files = fixture(17)
        files.pop("functional-continuation/lesson-research-browser/proof.json")
        with self.assertRaises(pair.ReceiptError):
            self.check(first=self.archive("missing.zip", files))
        files = fixture(17)
        name = "functional-completion/pg17/execution.json"
        e = json.loads(files[name])
        e["status"] = "SERVICE_HTTP_RECOVERY_ONLY"
        files[name] = files["functional-continuation/pg17/execution.json"] = encoded(e)
        with self.assertRaises(pair.ReceiptError):
            self.check(first=self.archive("failed.zip", files))

    def test_archive_hash_duplicate_and_path_escape_rejected(self):
        path, digest = self.archive("17.zip", fixture(17))
        with self.assertRaises(pair.ReceiptError):
            self.check(first=(path, "0"*64))
        for name in ("../escape.txt", "/absolute.txt", "C:/absolute.txt", "functional-completion/../escape.txt",
                     "functional-completion/pg17/execution.json".upper()):
            with self.subTest(name=name):
                with self.assertRaises(pair.ReceiptError):
                    self.check(first=self.archive("unsafe.zip", fixture(17), (name, b"unsafe")))

    def test_symlink_and_duplicate_receipt_keys_rejected(self):
        info = zipfile.ZipInfo("link.txt")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaisesRegex(pair.ReceiptError, "Unsupported archive member"):
            self.check(first=self.archive("unsafe.zip", fixture(17), (info, b"target")))
        files = fixture(17)
        path = "functional-completion/pg17/execution.json"
        files[path] = files["functional-continuation/pg17/execution.json"] = b'{"status":"PASS","status":"FAILED"}'
        with self.assertRaisesRegex(pair.ReceiptError, "Duplicate receipt JSON key"):
            self.check(first=self.archive("duplicate.zip", files))

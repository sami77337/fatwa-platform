"""Receipt rejection probes; temporary verifier inputs are not execution evidence."""

import copy
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import chdir, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from infra.dev import functional_continuation_receipt as receipts
from infra.dev.functional_verify import BROWSER_LABELS, LABELS

REPOSITORY = Path(__file__).resolve().parents[2]
HEAD = "1234567890abcdef1234567890abcdef12345678"


class ContinuationReceiptTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="receipt-rejection-")))
        plan = json.loads((REPOSITORY / receipts.PLAN).read_text())
        verifier_source = Path("infra/dev/functional_continuation_receipt.py")
        paths = {
            verifier_source,
            Path("apps/upload_security/acceptance.py"),
            receipts.PLAN,
            Path(plan["source_inventory"]["path"]),
            Path(plan["source_inventory"]["specification_path"]),
            Path(plan["source_inventory"]["decision_path"]),
            Path(plan["previous_batch"]["scope_plan_path"]),
        }
        for group in plan["groups"]:
            paths.add(Path(group["contract"]))
            for name in [
                *group["service_test_classes"],
                *(browser["test_class"] for browser in receipts.group_browser_journeys(group)),
            ]:
                paths.add(Path(name.rsplit(".", 1)[0].replace(".", "/") + ".py"))
        for path in paths:
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPOSITORY / path, folder / path)
        self.enterContext(chdir(folder))
        # Execute the unmodified verifier from its isolated fixture tree.
        # The real checkout guard remains active; these inputs are unit-test
        # fixtures, never a hosted scanner or acceptance receipt.
        self.enterContext(patch.object(sys, "path", list(sys.path)))
        spec = importlib.util.spec_from_file_location(
            "functional_continuation_receipt_fixture", folder / verifier_source
        )
        if spec is None or spec.loader is None:
            self.fail("Could not load the copied receipt verifier")
        self.fixture_receipts = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.fixture_receipts)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "FATWA_BROWSER_SANDBOX": "1",
                    "GITHUB_RUN_ID": "receipt-fixture-run",
                    "GITHUB_RUN_ATTEMPT": "1",
                },
            )
        )

        def git(command, **kwargs):
            if command == ["git", "rev-parse", "HEAD"]:
                return HEAD + "\n"
            if command == ["git", "status", "--porcelain", "--untracked-files=normal"]:
                return ""
            self.fail(f"Unexpected command in pure receipt probe: {command}")

        self.enterContext(patch.object(receipts.subprocess, "check_output", side_effect=git))
        self.log_root = Path("logs")
        self.log_root.mkdir()
        self.execution = {
            "tested_sha": HEAD,
            "postgres": "postgres (PostgreSQL) 17.11",
            "started_at_epoch": time.time() - 2,
            "status": "PASS",
            "browser_requested": True,
            "stages": [],
        }
        for stage in (
            "system",
            "migrations",
            "recording",
            "recording_player",
            "offline_client",
            "affected",
            "recovery",
        ):
            self.log(stage, "verifier fixture\n" + "-" * 70 + "\nRan 1 test in 0.001s\n\nOK\n")
        self.browser_log()
        tables = [*receipts.PRIOR_TABLES]
        tables.extend(name for names in receipts.NEW_WORKFLOWS.values() for name in names)
        self.recovery = {
            "tested_sha": HEAD,
            "status": "PASS",
            "postgres_major": 17,
            "source_unchanged": True,
            "source_frozen": True,
            "fresh_process_readers": True,
            "restored_private_storage_used": True,
            "restored_unchanged_after_readers": True,
            "all_restored_originals_verified_after_readers": True,
            "source_originals_unchanged": True,
            "encrypted": True,
            "plaintext_dump_present": False,
            "additional_workflows": [*receipts.PRIOR_WORKFLOWS, *receipts.NEW_WORKFLOWS],
            "tables": {name: {"rows": 1, "sha256": "d" * 64} for name in tables},
            "durable_original_references": [
                {"table": "research_library_libraryblob", "backend": "private-filesystem-v1"}
            ],
            "restored_workflow_results": {
                helper: {"fixture": True}
                for helper in (*receipts.PRIOR_WORKFLOWS, *receipts.NEW_WORKFLOWS)
            },
        }
        for helper, checks in receipts.RESTORED_DENIAL_CHECKS.items():
            self.recovery["restored_workflow_results"][helper] = {
                "denial_checks": checks.copy(),
                "denied_read_count": sum(checks.values()),
                "positive_reads_after_denial": True,
            }
        self.recovery["restored_workflow_results"]["apps.written_archive.recovery_support"].update(
            archive_recovery_fields()
        )
        self.recovery["restored_workflow_results"]["apps.ai_gateway.recovery_support"].update(
            {"status": "PASS", "nonempty_tables": 4, "original_bytes_preserved": True,
             "real_provider_quality": "NOT_EVALUATED"}
        )
        self.recovery["restored_workflow_results"]["apps.registered_events.recovery_support"].update(
            {"status": "PASS", "nonempty_tables": 1, "exact_event_history_preserved": True,
             "receipt_is_not_downstream_work": True, "restored_rows_are_not_current_grants": True}
        )
        self.recovery_path = Path(".local/qa/functional-continuation/recovery-pg17.json")
        self.json(self.recovery_path, self.recovery)
        # Deliberate temporary verifier inputs; these never leave this fixture
        # or count as actual scanner execution evidence.
        from apps.upload_security.acceptance import BENIGN, EICAR

        scanner = {"mode": "CONFIGURED", "engine_version": "verifier-fixture-version"}
        self.engine = {
            "schema": "fatwa.upload-security.clamav-acceptance.v1",
            "status": "PASSED",
            "real_engine_verified": True,
            "tested_sha": HEAD,
            "failure_stage": None,
            "production_changed": False,
            "domain_rows_written": False,
            "main_merged": False,
            "deployment": "NOT_DEPLOYED",
            "workflow_run_id": "receipt-fixture-run",
            "workflow_run_attempt": "1",
            "scanner": scanner,
            "executable_sha256": "e" * 64,
            "signature_source_reported_by_operator": "https://database.clamav.net",
            "profile": ["--official-db-only=yes", "--bytecode-unsigned=no"],
            "databases": [
                {"name": name, "sha256": "d" * 64, "size": 512, "declared_signatures": 1}
                for name in ("main.cvd", "daily.cvd", "bytecode.cvd")
            ],
            "samples": [
                {
                    "name": name,
                    "sha256": receipts.sha(raw),
                    "size": len(raw),
                    "expected": status,
                    "status": status,
                    "complete": True,
                    "scanned_files": 1,
                    "loaded_signatures": 1,
                    "spec": scanner,
                }
                for name, raw, status in (
                    ("BENIGN_SYNTHETIC", BENIGN, "CLEAN"),
                    ("EICAR_STANDARD_68_BYTES", EICAR, "BLOCKED"),
                )
            ],
            "reports": [
                {
                    "return_code": code,
                    "report": "verifier fixture",
                    "report_sha256": receipts.sha(b"verifier fixture"),
                }
                for code in (0, 1)
            ],
        }
        self.engine_path = Path(".local/qa/upload-security-engine/result.json")
        self.json(self.engine_path, self.engine)
        for _, path, schema in (*receipts.PRIOR_BROWSER_JOURNEYS, *receipts.NEW_BROWSER_JOURNEYS):
            if path is None:
                continue
            proof = {
                "status": "PASS",
                "sandbox": True,
                "widths": [320, 1280],
                "page_errors": [],
                "external_requests": [],
            }
            if schema == "quality":
                proof["browser_errors"] = proof.pop("page_errors")
            elif schema == "assignments":
                proof["browser_sandbox"] = proof.pop("sandbox")
            elif schema == "casework":
                proof.pop("sandbox")
                proof["views"] = [
                    {"width": width, "rtl": True, "no_overflow": True}
                    for width in proof.pop("widths")
                ]
                proof.update(tests_run=1, unsafe_url_requests=0)
            self.json(path, proof)
            directory = Path(path).parent
            for width in (320, 1280):
                (directory / f"verifier-fixture-{width}.png").write_bytes(b"verifier fixture")
            if schema not in {"assignments", "casework"}:
                with zipfile.ZipFile(directory / "trace.zip", "w") as archive:
                    archive.writestr("verifier-fixture.trace", '{"fixture": true}')

    def json(self, path, value):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value) + "\n")

    def log(self, stage, text):
        raw = text.encode()
        (self.log_root / (stage + ".log")).write_bytes(raw)
        self.execution["stages"] = [row for row in self.execution["stages"] if row["name"] != stage]
        self.execution["stages"].append(
            {
                "name": stage,
                "exit_code": 0,
                "command": ["verifier-fixture", stage],
                "log_sha256": receipts.sha(raw),
                **({"runner_log_bytes": len(raw)} if stage == "affected" else {}),
            }
        )

    def browser_log(self, identities=None):
        if identities is None:
            identities = [
                row[0] for row in (*receipts.PRIOR_BROWSER_JOURNEYS, *receipts.NEW_BROWSER_JOURNEYS)
            ]
        lines = []
        for index, identity in enumerate(identities):
            method = identity.rsplit(".", 1)[1]
            # Real Django startup/HTTP output can interrupt the first status line.
            detail = (
                "Found 55 test(s).\nSystem check identified no issues.\nok" if index == 0 else "ok"
            )
            lines.append(f"{method} ({identity}) ... {detail}")
        self.log("browser", "\n".join(lines) + f"\nRan {len(identities)} tests in 0.001s\n\nOK\n")

    def receipt(self):
        return self.fixture_receipts.write_continuation_receipt(
            self.execution, self.log_root, labels=LABELS, browser_labels=BROWSER_LABELS
        )

    def test_full_inventory_records_all_prior_and_additional_evidence(self):
        result = self.receipt()
        self.assertEqual(result["protected_browser_tests"], 55)
        self.assertEqual(
            (result["prior_browser_journeys"], result["additional_browser_journeys"]), (8, 47)
        )
        self.assertEqual(
            (result["browser_json_proofs"], result["browser_log_only_proofs"]), (54, 1)
        )
        self.assertEqual(len(result["browser_proofs"]), 55)
        recovery = result["encrypted_recovery_proof"]
        self.assertEqual(recovery["total_nonempty_tables"], 113)
        self.assertEqual(
            (recovery["prior_nonempty_table_count"], recovery["new_nonempty_table_count"]), (22, 91)
        )
        self.assertEqual(len(recovery["restored_workflow_results"]), 44)
        self.assertEqual(recovery["fresh_process_denied_reads"], 340)
        self.assertEqual(result["completed_additional_original_owner_points"], 107)
        self.assertEqual(result["actual_upload_engine_proof"]["tested_sha"], HEAD)

    def test_affected_receipt_requires_one_real_terminal_summary(self):
        terminal = "-" * 70 + "\nRan 12 tests in 1.001s\n\nOK\n"
        self.log("affected", "runner fixture\n" + terminal)
        self.assertEqual(self.receipt()["affected_tests"], 12)
        for log in (
            "Ran 1 test in 1.00s\n\nOK\n\n" + terminal,
            terminal + terminal,
            terminal + "trailing fabricated output\n",
            "FAILED (errors=1)\n" + terminal,
            "test_fixture ... skipped 'unavailable'\n" + terminal,
            "Ran 12 tests in 1.001s\n\nOK\n",
            terminal.replace("Ran 12", "Ran 0"),
            terminal.replace("\nOK\n", "\nOK (skipped=1)\n"),
        ):
            with self.subTest(log=log):
                self.log("affected", log)
                with self.assertRaisesRegex(RuntimeError, "Service evidence"):
                    self.receipt()

    def test_affected_runner_prefix_is_required_and_stdout_remains_hash_pinned(self):
        runner = "-" * 70 + "\nRan 12 tests in 1.001s\n\nOK\n"
        stdout = "Found 12 test(s).\nSystem check identified no issues.\n"
        self.log("affected", runner + stdout)
        stage = self.execution["stages"][-1]
        stage["runner_log_bytes"] = len(runner.encode())
        self.assertEqual(self.receipt()["affected_tests"], 12)
        for wrong in (None, 0, True, len(runner.encode()) - 1, len(runner + stdout) + 1):
            with self.subTest(wrong=wrong):
                stage["runner_log_bytes"] = wrong
                with self.assertRaisesRegex(RuntimeError, "Service evidence"):
                    self.receipt()
        stage["runner_log_bytes"] = len(runner.encode())
        (self.log_root / "affected.log").write_text(runner + "changed stdout\n")
        with self.assertRaisesRegex(RuntimeError, "Stage log bytes changed"):
            self.receipt()

    def test_combined_research_stage_log_stays_pinned_in_continuation_receipt(self):
        # Deliberate synthetic stage receipt: downstream accounting still pins
        # the complete log (including stdout), without changing its 55-browser
        # proof scope or relying on the new runner-byte metadata.
        stage_name = "research_selection_browser"
        runner = "runner-stream fixture\n"
        stdout = "stdout-stream fixture\n"
        self.log(stage_name, runner + stdout)
        stage = self.execution["stages"][-1]
        stage["runner_log_bytes"] = len(runner.encode())
        result = self.receipt()
        self.assertEqual(result["protected_browser_tests"], 55)
        pinned = next(row for row in result["stage_receipts"] if row["stage"] == stage_name)
        self.assertEqual(pinned["sha256"], stage["log_sha256"])
        # Corrupt only stdout; the full raw-log hash remains authoritative.
        (self.log_root / (stage_name + ".log")).write_text(runner + "changed stdout\n")
        with self.assertRaisesRegex(RuntimeError, "Stage log bytes changed"):
            self.receipt()

    def test_verifier_rejects_an_unrelated_working_directory(self):
        with self.assertRaisesRegex(RuntimeError, "outside the checked-out project"):
            receipts.actual_upload_engine_proof(HEAD)

    def test_synthetic_missing_stale_or_incomplete_engine_cannot_certify_uploads(self):
        self.engine_path.unlink()
        with self.assertRaisesRegex(RuntimeError, "Actual upload engine evidence is absent"):
            self.fixture_receipts.actual_upload_engine_proof(HEAD)
        for changes, message in (
            ({"status": "UNAVAILABLE"}, "did not pass"),
            ({"real_engine_verified": False}, "did not pass"),
            ({"tested_sha": "a" * 40}, "did not pass"),
            ({"workflow_run_id": "other-run"}, "another workflow"),
            ({"scanner": {"mode": "SYNTHETIC", "engine_version": "fixture"}}, "provenance"),
            ({"databases": self.engine["databases"][:2]}, "snapshot is incomplete"),
            ({"samples": self.engine["samples"][:1]}, "samples are incomplete"),
            ({"reports": []}, "diagnostics"),
        ):
            self.json(self.engine_path, {**self.engine, **changes})
            with self.subTest(changes=changes), self.assertRaisesRegex(RuntimeError, message):
                self.fixture_receipts.actual_upload_engine_proof(HEAD)
        invalid = copy.deepcopy(self.engine)
        invalid["samples"][1]["status"] = "CLEAN"
        self.json(self.engine_path, invalid)
        with self.assertRaisesRegex(RuntimeError, "benign and EICAR"):
            self.fixture_receipts.actual_upload_engine_proof(HEAD)
        self.json(self.engine_path, self.engine)
        self.fixture_receipts.actual_upload_engine_proof(HEAD)

    def test_missing_or_replaced_journey_cannot_pass_despite_all_json_proofs(self):
        identities = [
            row[0] for row in (*receipts.PRIOR_BROWSER_JOURNEYS, *receipts.NEW_BROWSER_JOURNEYS)
        ]
        without_audio = [identity for identity in identities if "BrowserAudioTests" not in identity]
        for observed, reason in (
            (without_audio, "Exactly 55"),
            (without_audio + ["unrelated.tests.ExampleTests.test_other"], "omitted or replaced"),
        ):
            with self.subTest(reason=reason):
                self.browser_log(observed)
                with self.assertRaisesRegex(RuntimeError, reason):
                    self.receipt()

    def test_missing_replaced_or_empty_prior_and_new_tables_cannot_pass(self):
        for name in (
            "research_workspace_researchcollectionevent",
            "material_import_roundtripreceipt",
            "canonical_search_searchdocument",
            "public_answer_media_transcriptaction",
            "precise_citations_citationanchor",
            "case_attachments_caseattachment",
            "answer_media_answerpart",
            "identity_registry_identitymembership",
            "publication_schedules_scheduleoutcome",
            "publication_destinations_destinationrecord",
            "publication_destinations_destinationversion",
            "publication_destinations_destinationevent",
            "development_taxonomy_caseclassification",
            "canonical_search_shadowcomparison",
            "public_teaching_teachingaction",
            "composite_delivery_compositeretry",
            "arabic_search_eval_canonicalbenchmarkrun",
            "arabic_search_eval_canonicalbenchmarkdecision",
            "written_archive_archivebatch",
            "written_archive_archiverecord",
            "written_archive_archivereviewevent",
            "ai_gateway_rerankauditentry",
            "registered_events_eventledgerentry",
        ):
            for operation in ("omit", "replace", "empty"):
                with self.subTest(name=name, operation=operation):
                    recovery = copy.deepcopy(self.recovery)
                    if operation == "empty":
                        recovery["tables"][name]["rows"] = 0
                    else:
                        previous = recovery["tables"].pop(name)
                        if operation == "replace":
                            recovery["tables"][name + "_unrelated"] = previous
                    self.json(self.recovery_path, recovery)
                    with self.assertRaisesRegex(
                        RuntimeError, "113 prior and new|empty prior or new"
                    ):
                        self.receipt()

    def test_prior_workflow_must_have_its_fresh_reader_receipt(self):
        for name in ("apps.public_knowledge.recovery_support", "apps.written_archive.recovery_support"):
            with self.subTest(name=name):
                recovery = copy.deepcopy(self.recovery)
                recovery["additional_workflows"].remove(name)
                self.json(self.recovery_path, recovery)
                with self.assertRaisesRegex(RuntimeError, "prior or new workflow"):
                    self.receipt()

    def test_missing_or_changed_fresh_process_denial_proof_cannot_pass(self):
        for helper in receipts.RESTORED_DENIAL_CHECKS:
            for operation in ("missing", "mapping", "count", "positive_read"):
                with self.subTest(helper=helper, operation=operation):
                    recovery = copy.deepcopy(self.recovery)
                    results = recovery["restored_workflow_results"]
                    if operation == "missing":
                        results.pop(helper)
                    elif operation == "mapping":
                        # Preserve the aggregate while substituting a different
                        # denial kind; exact individual trust checks are required.
                        checks = results[helper]["denial_checks"]
                        key = next(iter(checks))
                        checks["unrelated_denial"] = checks.pop(key)
                    elif operation == "count":
                        results[helper]["denied_read_count"] -= 1
                    else:
                        results[helper]["positive_reads_after_denial"] = False
                    self.json(self.recovery_path, recovery)
                    with self.assertRaisesRegex(
                        RuntimeError, "forty-four fresh-process|denial proof"
                    ):
                        self.receipt()
        recovery = copy.deepcopy(self.recovery)
        recovery["restored_workflow_results"].pop("apps.public_knowledge.recovery_support")
        self.json(self.recovery_path, recovery)
        with self.assertRaisesRegex(RuntimeError, "forty-four fresh-process"):
            self.receipt()

    def test_missing_or_stale_prior_and_new_proofs_cannot_pass_all_55_tests(self):
        for path in (
            ".local/qa/case-assignments/browser/assignments.json",
            ".local/qa/v6-casework/browser/evidence.json",
            ".local/qa/functional-continuation/library-browser/result.json",
            ".local/qa/functional-continuation/citations-browser/result.json",
            ".local/qa/functional-continuation/search-recording-browser/result.json",
            ".local/qa/functional-continuation/identities-browser/result.json",
            ".local/qa/functional-continuation/taxonomy-browser/result.json",
            ".local/qa/functional-continuation/public-teaching-browser/result.json",
        ):
            for operation in ("omit", "stale"):
                with self.subTest(path=path, operation=operation):
                    artifact = Path(path)
                    raw = artifact.read_bytes()
                    if operation == "omit":
                        artifact.unlink()
                    else:
                        os.utime(artifact, (0, 0))
                    try:
                        with self.assertRaisesRegex(RuntimeError, "Missing or stale"):
                            self.receipt()
                    finally:
                        artifact.write_bytes(raw)

    def test_missing_actual_page_error_evidence_cannot_be_substituted_by_console_key(self):
        path = Path(".local/qa/functional-continuation/citations-browser/result.json")
        proof = json.loads(path.read_text())
        proof["console_errors"] = proof.pop("page_errors")
        self.json(path, proof)
        with self.assertRaisesRegex(RuntimeError, "Browser error or unexpected external request"):
            self.receipt()

    def test_service_only_run_remains_pending_with_zero_browser_credit(self):
        self.execution.update(status="SERVICE_HTTP_RECOVERY_ONLY", browser_requested=False)
        self.execution["stages"] = [
            row for row in self.execution["stages"] if row["name"] != "browser"
        ]
        result = self.receipt()
        self.assertEqual(result["status"], "PENDING_PROTECTED_BROWSER")
        self.assertEqual(result["completed_additional_original_owner_points"], 0)
        self.assertEqual(result["protected_browser_tests"], 0)
        self.assertEqual(result["browser_proofs"], [])


def archive_recovery_fields():
    # Deliberate verifier fixture only, not a native recovery receipt.
    return {
        "status": "PASS",
        "nonempty_tables": 3,
        "archive_exact_bytes_preserved": True,
        "ordered_records_preserved": True,
        "review_event_chain_preserved": True,
        "restored_rows_are_not_current_grants": True,
        "source_rights_verified": False,
        "scientific_approval_created": False,
        "publication_authorized": False,
    }


class WrittenArchiveRecoveryProofTests(unittest.TestCase):
    def test_independent_archive_proof_requires_every_exact_positive_and_denied_claim(self):
        expected = archive_recovery_fields()
        receipts.require_written_archive_recovery(expected)
        for name, value in expected.items():
            with self.subTest(field=name, case="missing"), self.assertRaisesRegex(RuntimeError, "archive recovery"):
                receipts.require_written_archive_recovery({k:v for k,v in expected.items() if k!=name})
            bad = (not value) if type(value) is bool else None
            with self.subTest(field=name,case="changed"), self.assertRaisesRegex(RuntimeError, "archive recovery"):
                receipts.require_written_archive_recovery({**expected,name:bad})
        # bool/int substitutions compare equal in Python but are not proof.
        for name in ("archive_exact_bytes_preserved","ordered_records_preserved","review_event_chain_preserved",
                     "restored_rows_are_not_current_grants","source_rights_verified",
                     "scientific_approval_created","publication_authorized"):
            with self.subTest(field=name,case="numeric"), self.assertRaisesRegex(RuntimeError, "archive recovery"):
                receipts.require_written_archive_recovery({**expected,name:int(expected[name])})

class NewLedgerRecoveryProofTests(unittest.TestCase):
    def test_positive_proofs_cannot_be_replaced_by_nonempty_results(self):
        rerank = {"status": "PASS", "nonempty_tables": 4,
                  "original_bytes_preserved": True, "real_provider_quality": "NOT_EVALUATED"}
        events = {"status": "PASS", "nonempty_tables": 1,
                  "exact_event_history_preserved": True, "receipt_is_not_downstream_work": True,
                  "restored_rows_are_not_current_grants": True}
        receipts.require_new_ledger_recovery(rerank, events)
        for key in rerank:
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "AI rerank audit recovery"):
                receipts.require_new_ledger_recovery({k:v for k,v in rerank.items() if k != key}, events)
        for key in events:
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "Registered-event ledger recovery"):
                receipts.require_new_ledger_recovery(rerank, {k:v for k,v in events.items() if k != key})


class SemanticBrowserProofTests(unittest.TestCase):
    def test_separate_stage_exact_proof_and_denials(self):
        import hashlib
        from infra.dev.functional_verify import SEMANTIC_BROWSER_TEST, verify_semantic_browser

        with tempfile.TemporaryDirectory() as folder, patch.dict(
            os.environ, {"FATWA_BROWSER_SANDBOX": "1"}
        ):
            started = time.time() - 1
            path = Path(folder) / "result.json"
            hashes = {}
            for width in (320, 1280):
                image = path.parent / f"semantic-native-opt-in-{width}.png"
                image.write_bytes(f"synthetic proof {width}".encode())
                hashes[str(width)] = hashlib.sha256(image.read_bytes()).hexdigest()
            proof = {
                "test_id": SEMANTIC_BROWSER_TEST, "status": "PASS", "sandbox": True,
                "widths": [320, 1280], "ordinary_separate": True,
                "explicit_opt_in": True, "current_search_revocation": True,
                "page_errors": 0, "external_requests": 0, "screenshots_sha256": hashes,
            }
            path.write_text(json.dumps(proof))
            method = SEMANTIC_BROWSER_TEST.rsplit(".", 1)[-1]
            log = f"{method} ({SEMANTIC_BROWSER_TEST}) ... ok\n\nRan 1 test in 1s\n\nOK\n"
            self.assertEqual(verify_semantic_browser(log, started=started, proof_path=path)["test_id"],
                             SEMANTIC_BROWSER_TEST)
            for changed in (
                log.replace("Ran 1 test", "Ran 2 tests"),
                log.replace(SEMANTIC_BROWSER_TEST, "unrelated.test"),
                log.replace("... ok", "... skipped"),
            ):
                with self.assertRaises(RuntimeError):
                    verify_semantic_browser(changed, started=started, proof_path=path)
            for field, value in (
                ("sandbox", False), ("page_errors", 1), ("external_requests", 1),
                ("current_search_revocation", False), ("widths", [1280]),
            ):
                path.write_text(json.dumps({**proof, field: value}))
                with self.assertRaises(RuntimeError):
                    verify_semantic_browser(log, started=started, proof_path=path)
            path.write_text(json.dumps(proof))
            with self.assertRaises(RuntimeError):
                verify_semantic_browser(log, started=time.time() + 10, proof_path=path)
            (path.parent / "semantic-native-opt-in-320.png").write_bytes(b"changed")
            with self.assertRaises(RuntimeError):
                verify_semantic_browser(log, started=started, proof_path=path)

class ResearchSelectionBrowserProofTests(unittest.TestCase):
    def test_separate_native_range_stage_rejects_wrong_method_and_stale_or_incomplete_proofs(self):
        import hashlib
        from infra.dev.functional_verify import (
            RESEARCH_SELECTION_BROWSER_TEST, verify_research_selection_browser,
            verify_research_selection_stage, run_stage,
        )

        with tempfile.TemporaryDirectory() as folder, patch.dict(
            os.environ, {"FATWA_BROWSER_SANDBOX": "1"}
        ):
            started = time.time() - 1
            path = Path(folder) / "result.json"
            hashes = {}
            for name in ("source-native-form", "range-exact-result"):
                for width in (320, 1280):
                    image = path.parent / f"{name}-{width}.png"
                    image.write_bytes(f"synthetic proof {name}-{width}".encode())
                    hashes[image.name] = hashlib.sha256(image.read_bytes()).hexdigest()
            claims = (
                "cross_case_scoped", "native_controls", "exact_unicode_ranges",
                "original_reopen", "reversed_range_denied", "forged_locator_denied",
                "independent_read_and_search_denials", "stale_denied", "no_implicit_case_events",
            )
            proof = {
                "test_id": RESEARCH_SELECTION_BROWSER_TEST, "status": "PASS",
                "sandbox": True, "protected_browser": True, "widths": [320, 1280],
                "browser_version": "synthetic test value",
                "form_scroll_width": {"320": 320, "1280": 1280},
                "result_scroll_width": {"320": 320, "1280": 1280},
                "page_errors": 0, "external_requests": 0, "screenshots_sha256": hashes,
                **dict.fromkeys(claims, True),
            }
            path.write_text(json.dumps(proof))
            method = RESEARCH_SELECTION_BROWSER_TEST.rsplit(".", 1)[-1]
            log = (
                f"{method} ({RESEARCH_SELECTION_BROWSER_TEST}) ... ok\n\n"
                "Ran 1 test in 1s\n\nOK\n"
            )
            verify = lambda **kwargs: verify_research_selection_browser(
                kwargs.pop("log", log), started=kwargs.pop("started", started),
                proof_path=path,
            )
            self.assertEqual(verify()["test_id"], RESEARCH_SELECTION_BROWSER_TEST)
            # The isolated runner must report exactly this one successful test,
            # not just include its name somewhere among other result lines.
            for changed in (
                "test_other (unrelated.tests.ExampleTests.test_other) ... ok\n" + log,
                log + log.splitlines()[0] + "\n",
                "untrusted text: " + log,
                log.rstrip("\n"),
                "OK\n" + log.removesuffix("OK\n"),
            ):
                with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                    verify(log=changed)
            for changed in (
                log.replace("Ran 1 test", "Ran 2 tests"),
                log.replace(RESEARCH_SELECTION_BROWSER_TEST, "unrelated.test"),
                log.replace("... ok", "... skipped"),
            ):
                with self.assertRaises(RuntimeError):
                    verify(log=changed)
            # Full log remains hash-pinned, but only the independently captured
            # stderr prefix can certify the runner result. Reproduce both actual
            # hosted durations with synthetic proof bytes, not acceptance evidence.
            capture = path.parent / "research_selection_browser.log"
            prefix = f"{method} ({RESEARCH_SELECTION_BROWSER_TEST}) ... "
            stdout = (
                "Found 1 test(s).\nSystem check identified no issues (0 silenced).\n"
                "RESEARCH_SELECTION_BROWSER=" + json.dumps(proof) + "\n"
            )
            for elapsed in ("12.559s", "9.399s"):
                finish = f"ok\n\n{'-' * 70}\nRan 1 test in {elapsed}\n\nOK\n"
                legacy = prefix + stdout + finish
                with self.subTest(elapsed=elapsed), self.assertRaises(RuntimeError):
                    verify(log=legacy)
                cmd = [
                    sys.executable, "-c",
                    "import sys; "
                    f"sys.stderr.write({prefix!r}); sys.stderr.flush(); "
                    f"sys.stdout.write({stdout!r}); sys.stdout.flush(); "
                    f"sys.stderr.write({finish!r}); sys.stderr.flush()",
                ]
                result, runner_bytes = run_stage(cmd, dict(os.environ), capture, protect_runner=True)
                stage = {
                    "name": "research_selection_browser", "exit_code": result.returncode,
                    "log_sha256": hashlib.sha256(capture.read_bytes()).hexdigest(),
                    "runner_log_bytes": runner_bytes,
                }
                self.assertEqual(verify_research_selection_stage(
                    capture, stage, started=started, proof_path=path,
                )["test_id"], RESEARCH_SELECTION_BROWSER_TEST)
                for changes in (
                    {"exit_code": 1}, {"exit_code": False}, {"runner_log_bytes": None},
                    {"runner_log_bytes": 0}, {"runner_log_bytes": True},
                    {"runner_log_bytes": len(capture.read_bytes()) + 1},
                    {"log_sha256": "0" * 64}, {"name": "unrelated"},
                ):
                    with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                        verify_research_selection_stage(
                            capture, {**stage, **changes}, started=started, proof_path=path,
                        )
                with self.assertRaises(RuntimeError):
                    verify_research_selection_stage(
                        capture, stage, started=started, proof_path=path.parent / "missing.json",
                    )
                # A result printed to stdout cannot substitute for the runner.
                wrong = "test_other (unrelated.ExampleTests.test_other) ... " + finish
                spoof = [
                    sys.executable, "-c",
                    f"import sys; sys.stdout.write({log!r}); sys.stderr.write({wrong!r})",
                ]
                result, runner_bytes = run_stage(spoof, dict(os.environ), capture, protect_runner=True)
                fake_stage = {
                    **stage, "exit_code": result.returncode, "runner_log_bytes": runner_bytes,
                    "log_sha256": hashlib.sha256(capture.read_bytes()).hexdigest(),
                }
                with self.assertRaises(RuntimeError):
                    verify_research_selection_stage(
                        capture, fake_stage, started=started, proof_path=path,
                    )
                # A real child returning nonzero with an otherwise good result
                # and complete proof remains ineligible for a successful receipt.
                result, runner_bytes = run_stage(
                    [*cmd[:-1], cmd[-1] + "; sys.exit(7)"],
                    dict(os.environ), capture, protect_runner=True,
                )
                self.assertEqual(result.returncode, 7)
                failed_stage = {
                    **stage, "exit_code": result.returncode, "runner_log_bytes": runner_bytes,
                    "log_sha256": hashlib.sha256(capture.read_bytes()).hexdigest(),
                }
                with self.assertRaises(RuntimeError):
                    verify_research_selection_stage(
                        capture, failed_stage, started=started, proof_path=path,
                    )
            with patch.dict(os.environ, {"FATWA_BROWSER_SANDBOX": "0"}):
                with self.assertRaises(RuntimeError):
                    verify()
            for field, value in (
                ("sandbox", 1), ("protected_browser", False), ("page_errors", False),
                ("external_requests", 1), ("widths", [1280]),
                ("form_scroll_width", {"320": 550, "1280": 1280}),
                ("screenshots_sha256", {k: v for k, v in hashes.items() if k != "source-native-form-320.png"}),
                *((claim, False) for claim in claims),
            ):
                with self.subTest(field=field):
                    path.write_text(json.dumps({**proof, field: value}))
                    with self.assertRaises(RuntimeError):
                        verify()
            path.write_text(json.dumps(proof))
            with self.assertRaises(RuntimeError):
                verify(started=time.time() + 10)
            (path.parent / "range-exact-result-1280.png").write_bytes(b"changed")
            with self.assertRaises(RuntimeError):
                verify()

    def test_runner_capture_keeps_stdout_between_split_writes_out_of_verification(self):
        from infra.dev import functional_verify as verify

        identity = verify.RESEARCH_SELECTION_BROWSER_TEST
        method = identity.rsplit(".", 1)[1]
        prefix = f"{method} ({identity}) ... "
        # Exact observed ordering on hosted PG17/PG18 (job 163288371146 /
        # 163288371001); the proof payload is intentionally synthetic here.
        for elapsed in ("12.559s", "9.399s"):
            with self.subTest(elapsed=elapsed), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "research_selection_browser.log"
                stdout = "Found 1 test(s).\nSystem check identified no issues (0 silenced).\nRESEARCH_SELECTION_BROWSER=fixture\n"
                finish = f"ok\n\n{'-' * 70}\nRan 1 test in {elapsed}\n\nOK\n"
                code = (
                    "import sys; "
                    f"sys.stderr.write({prefix!r}); sys.stderr.flush(); "
                    f"sys.stdout.write({stdout!r}); sys.stdout.flush(); "
                    f"sys.stderr.write({finish!r}); sys.stderr.flush()"
                )
                result, runner_bytes = verify.run_stage(
                    [sys.executable, "-c", code], dict(os.environ), path, protect_runner=True,
                )
                raw = path.read_bytes()
                runner = (prefix + finish).encode()
                self.assertEqual(result.returncode, 0)
                self.assertEqual(raw[:runner_bytes].replace(b"\r\n", b"\n"), runner)
                self.assertEqual(raw[runner_bytes:].replace(b"\r\n", b"\n"), stdout.encode())
                self.assertEqual(raw.count(b"RESEARCH_SELECTION_BROWSER="), 1)


class LessonResearchBrowserProofTests(unittest.TestCase):
    """Synthetic receipt inputs, not protected browser evidence."""

    def setUp(self):
        import hashlib
        import struct
        import zlib

        from infra.dev import functional_verify as verify

        self.verify = verify
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        env = patch.dict(os.environ, {"FATWA_BROWSER_SANDBOX": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.started = time.time() - 1
        self.path = Path(temporary.name) / "proof.json"
        self.log_path = self.path.parent / "lesson_research_browser.log"
        self.test_id = verify.LESSON_RESEARCH_BROWSER_TEST
        method = self.test_id.rsplit(".", 1)[1]
        self.runner = f"{method} ({self.test_id}) ... ok\n\nRan 1 test in 1.00s\n\nOK\n"
        self.stdout = "Found 1 test(s).\nSystem check identified no issues (0 silenced).\n"

        def png(width):
            def chunk(name, payload):
                return (struct.pack(">I", len(payload)) + name + payload
                        + struct.pack(">I", zlib.crc32(name + payload)))
            return (b"\x89PNG\r\n\x1a\n"
                    + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 900, 8, 0, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(b"\0" * (width + 1) * 900))
                    + chunk(b"IEND", b""))

        self.images = {}
        self.proof = {
            "status": "PASS", "test_id": self.test_id, "sandbox": True, "protected_browser": True,
            "browser_version": "159.0.0.1", "widths": [320, 1280],
            "screenshots_sha256": {}, "screenshots_bytes": {}, "scroll_widths": {},
            "exact_source_open": True, "independent_search_denial": True,
            "unchanged_domain_rows": True, "page_errors": 0, "external_requests": 0,
        }
        for label in ("lesson", "reviewed-recording"):
            for width in (320, 1280):
                name = f"{label}-{width}.png"
                content = png(width)
                self.images[name] = content
                (self.path.parent / name).write_bytes(content)
                self.proof["screenshots_sha256"][name] = hashlib.sha256(content).hexdigest()
                self.proof["screenshots_bytes"][name] = len(content)
                self.proof["scroll_widths"][name] = width
        self.path.write_text(json.dumps(self.proof), encoding="utf-8")
        self.stage = self.write_log(self.runner, self.stdout)

    def write_log(self, runner, stdout):
        import hashlib

        raw = (runner + stdout).encode("utf-8")
        self.log_path.write_bytes(raw)
        return {"name": "lesson_research_browser", "exit_code": 0,
                "log_sha256": hashlib.sha256(raw).hexdigest(), "runner_log_bytes": len(runner.encode("utf-8")),
                "command": [sys.executable, "manage.py", "test", self.test_id,
                            "--noinput", "--verbosity", "2"]}

    def validate(self, stage=None, *, started=None):
        return self.verify.verify_lesson_research_stage(
            self.log_path, self.stage if stage is None else stage,
            started=self.started if started is None else started, proof_path=self.path,
        )

    def test_protected_exact_one_test_and_fresh_four_matching_pngs(self):
        result = self.validate()
        self.assertEqual(result["test_id"], self.test_id)
        self.assertEqual(result["path"], str(self.path))
        self.assertEqual(len(result["sha256"]), 64)

    def test_rejects_wrong_test_extra_tests_skips_and_unpinned_runner_stream(self):
        variants = (
            self.runner.replace(self.test_id, "unrelated.Test.test_other"),
            self.runner.replace("... ok", "... skipped 'not available'"),
            self.runner.replace("Ran 1 test", "Ran 2 tests"),
            self.runner.replace("\nOK\n", "\nOK (skipped=1)\n"),
            self.runner.replace("\nOK\n", "\nFAILED (errors=1)\n"),
            self.runner.replace("\n\nRan", "\ntest_other (unrelated.Test.test_other) ... ok\n\nRan"),
            self.runner + "\nOK\n",
            self.runner + "\nmalformed extra ... ok\n",
            self.runner + "\nRan invalid extra\n",
        )
        for runner in variants:
            with self.subTest(runner=runner), self.assertRaises(RuntimeError):
                self.validate(self.write_log(runner, self.stdout))
        with self.assertRaises(RuntimeError):
            self.validate(self.write_log("test_other (unrelated.Test.test_other) ... ok\nRan 1 test in 1s\nOK\n",
                                         self.runner))
        stage = self.write_log(self.runner, self.stdout)
        for changes in (
            {"exit_code": 1}, {"exit_code": False}, {"name": "other"},
            {"runner_log_bytes": True}, {"runner_log_bytes": 0},
            {"runner_log_bytes": len(self.log_path.read_bytes()) + 1},
            {"log_sha256": "0" * 64}, {"command": [sys.executable, "manage.py", "test", "other"]},
        ):
            with self.subTest(changes=changes), self.assertRaises(RuntimeError):
                self.validate({**stage, **changes})

    def test_rejects_stale_missing_wrong_size_width_or_unprotected_proof(self):
        import hashlib

        for field, value in (
            ("test_id", "unrelated"), ("sandbox", 1), ("protected_browser", False),
            ("unexpected_private_content", "must not exist"),
            ("browser_version", ""), ("widths", [1280]), ("page_errors", False),
            ("external_requests", 1), ("unchanged_domain_rows", False),
            ("exact_source_open", False), ("independent_search_denial", False),
            ("screenshots_bytes", {**self.proof["screenshots_bytes"], "lesson-320.png": 1}),
            ("scroll_widths", {**self.proof["scroll_widths"], "lesson-320.png": 321}),
        ):
            self.path.write_text(json.dumps({**self.proof, field: value}), encoding="utf-8")
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                self.validate()
        self.path.write_text(json.dumps(self.proof), encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.validate(started=time.time() + 5)
        with patch.dict(os.environ, {"FATWA_BROWSER_SANDBOX": "0"}), self.assertRaises(RuntimeError):
            self.validate()
        name = "lesson-320.png"
        image = self.path.parent / name
        image.unlink()
        with self.assertRaises(RuntimeError):
            self.validate()
        image.write_bytes(b"changed")
        with self.assertRaises(RuntimeError):
            self.validate()
        wrong = self.images["lesson-1280.png"]
        image.write_bytes(wrong)
        proof = {**self.proof,
                 "screenshots_sha256": {**self.proof["screenshots_sha256"], name: hashlib.sha256(wrong).hexdigest()},
                 "screenshots_bytes": {**self.proof["screenshots_bytes"], name: len(wrong)}}
        self.path.write_text(json.dumps(proof), encoding="utf-8")
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_runner_capture_retains_split_writes_without_using_stdout_as_result(self):
        import hashlib

        prefix, suffix = self.runner.split("... ", 1)
        prefix += "... "
        code = ("import sys; "
                f"sys.stderr.write({prefix!r}); sys.stderr.flush(); "
                f"sys.stdout.write({self.stdout!r}); sys.stdout.flush(); "
                f"sys.stderr.write({suffix!r}); sys.stderr.flush()")
        result, runner_bytes = self.verify.run_stage(
            [sys.executable, "-c", code], dict(os.environ), self.log_path, protect_runner=True,
        )
        raw = self.log_path.read_bytes()
        self.assertEqual(raw[:runner_bytes].replace(b"\r\n",b"\n"), self.runner.encode())
        self.assertEqual(raw[runner_bytes:].replace(b"\r\n",b"\n"), self.stdout.encode())
        stage = {**self.stage, "exit_code": result.returncode, "runner_log_bytes": runner_bytes,
                 "log_sha256": hashlib.sha256(raw).hexdigest()}
        self.assertEqual(self.validate(stage)["test_id"], self.test_id)

    def test_synthetic_stage_diagnostics_do_not_escape_into_aggregate_stdout(self):
        outer = io.StringIO()
        with redirect_stdout(outer):
            self.test_main_cannot_reach_affected_work_without_mandatory_lesson_proof()
        self.assertNotIn("synthetic stage fixture", outer.getvalue())
        self.assertNotIn("Ran 1 test", outer.getvalue())

    def test_main_cannot_reach_affected_work_without_mandatory_lesson_proof(self):
        from types import SimpleNamespace

        observed = []
        legacy_browser_labels = list(self.verify.BROWSER_LABELS)

        def command_output(command, **kwargs):
            if command[0] == "git":
                return HEAD + "\n" if command[1] == "rev-parse" else ""
            return "postgres (PostgreSQL) 17.12\n"

        def stage_run(command, env, path, *, protect_runner=False):
            observed.append((path.stem, command, protect_runner))
            if path.stem == "lesson_research_browser":
                raw = self.runner.encode()
                path.write_bytes(raw)
                return SimpleNamespace(returncode=0), len(raw)
            path.write_bytes(b"synthetic stage fixture\n")
            return SimpleNamespace(returncode=0), None

        with (tempfile.TemporaryDirectory() as folder, chdir(folder),
            patch.object(sys, "argv", ["functional_verify", "--browser", "--pg-bin", "/synthetic"]),
            patch.dict(os.environ, {"FATWA_BROWSER_SANDBOX": "1", "EXPECTED_SHA": HEAD}),
            patch.object(self.verify.subprocess, "check_output", side_effect=command_output),
            patch.object(self.verify, "run_stage", side_effect=stage_run),
        ):
            # The simulated run deliberately prints a fake inner runner summary.
            # Keep those diagnostics local, never in the outer test runner log.
            diagnostics = io.StringIO()
            with redirect_stdout(diagnostics):
                with self.assertRaisesRegex(RuntimeError, "lesson research browser proof"):
                    self.verify.main()
            self.assertIn("synthetic stage fixture", diagnostics.getvalue())
            self.assertIn("Ran 1 test", diagnostics.getvalue())
            receipt = json.loads(Path(".local/qa/functional-completion/pg17/execution.json").read_text())
        names = [row[0] for row in observed]
        self.assertEqual(names[-3:], ["semantic_browser", "research_selection_browser", "lesson_research_browser"])
        self.assertNotIn("affected", names)
        self.assertNotIn("recovery", names)
        self.assertTrue(observed[-1][2])
        self.assertEqual(observed[-1][1][3], self.test_id)
        self.assertEqual(receipt["status"], "FAILED_LESSON_RESEARCH_BROWSER_PROOF")
        self.assertEqual(self.verify.BROWSER_LABELS, legacy_browser_labels)

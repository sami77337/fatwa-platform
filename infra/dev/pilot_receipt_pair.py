"""Offline cross-major archive consistency; never a release or owner acceptance."""
import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import zipfile
from pathlib import Path, PurePosixPath

try:
    from . import functional_continuation_receipt as registry
    from . import functional_scope_receipt as completion
    from . import functional_verify as campaign
except ImportError:  # direct CLI invocation
    import functional_continuation_receipt as registry
    import functional_scope_receipt as completion
    import functional_verify as campaign


RELEASE_STATE = {"gate_b": "NOT_PASSED", "gates_c_d_e": "HOLD", "phase_01": "BLOCKED",
                 "deployment": "NOT_DEPLOYED"}
MAX_ARCHIVE = 512 * 1024 * 1024
MAX_MEMBER = 64 * 1024 * 1024
MAX_TOTAL = 2 * 1024 * 1024 * 1024
MAX_MEMBERS = 5000
QA = ".local/qa/"
RECOVERY_TRUE = (
    "source_unchanged", "source_frozen", "fresh_process_readers",
    "restored_private_storage_used", "restored_unchanged_after_readers",
    "all_restored_originals_verified_after_readers", "source_originals_unchanged", "encrypted",
)
SEPARATE = {
    "semantic_browser": (
        campaign.SEMANTIC_BROWSER_TEST, str(campaign.SEMANTIC_BROWSER_PROOF.as_posix()).removeprefix(QA),
        {str(w): f"semantic-native-opt-in-{w}.png" for w in (320, 1280)},
    ),
    "research_selection_browser": (
        campaign.RESEARCH_SELECTION_BROWSER_TEST,
        campaign.RESEARCH_SELECTION_BROWSER_PROOF.as_posix().removeprefix(QA),
        {f"{name}-{w}.png": f"{name}-{w}.png"
         for name in ("source-native-form", "range-exact-result") for w in (320, 1280)},
    ),
    "lesson_research_browser": (
        campaign.LESSON_RESEARCH_BROWSER_TEST,
        campaign.LESSON_RESEARCH_BROWSER_PROOF.as_posix().removeprefix(QA),
        {f"{name}-{w}.png": f"{name}-{w}.png"
         for name in ("lesson", "reviewed-recording") for w in (320, 1280)},
    ),
}


class ReceiptError(ValueError):
    """Missing/mixed/inconsistent evidence, never a launch decision."""


def require(ok, message):
    if not ok:
        raise ReceiptError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def hexpin(value, length=64):
    require(type(value) is str and re.fullmatch(rf"[a-fA-F0-9]{{{length}}}", value),
            "Invalid digest/commit pin")
    return value.lower()


def _member_name(name):
    require(type(name) is str and name and "\\" not in name and ":" not in name
            and "\x00" not in name and all(ord(c) >= 32 for c in name)
            and all(part not in {"", ".", ".."} for part in name.rstrip("/").split("/"))
            and not name.startswith("/"), "Unsafe archive member path")
    return name


def _bad_constant(_):
    raise ReceiptError("Invalid JSON constant")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate receipt JSON key")
        result[key] = value
    return result


class Archive:
    """One pinned read-only ZIP, no extraction or following embedded paths."""
    def __init__(self, file, expected_digest):
        self.file = file
        self.digest = hexpin(expected_digest)
        st = os.fstat(file.fileno())
        require(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= MAX_ARCHIVE,
                "Archive file unavailable or oversized")
        require(hashlib.file_digest(file, "sha256").hexdigest() == self.digest,
                "Archive SHA-256 mismatch")
        file.seek(0)
        self.zip = zipfile.ZipFile(file)
        self.members = {}
        folded = set()
        infos = self.zip.infolist()
        require(0 < len(infos) <= MAX_MEMBERS, "Archive member count exceeded")
        total = 0
        for info in infos:
            name = _member_name(info.orig_filename)
            require(name == info.filename, "Archive member name changed during decoding")
            mode = stat.S_IFMT(info.external_attr >> 16)
            require(not info.flag_bits & 1 and mode in (0, stat.S_IFREG, stat.S_IFDIR)
                    and (mode != stat.S_IFDIR or info.is_dir())
                    and (mode != stat.S_IFREG or not info.is_dir()), "Unsupported archive member")
            key = name.rstrip("/").casefold()
            require(key not in folded, "Duplicate archive member")
            folded.add(key)
            total += info.file_size
            require(0 <= info.file_size <= MAX_MEMBER and total <= MAX_TOTAL,
                    "Archive expanded bounds exceeded")
            if not info.is_dir():
                self.members[name] = info
        self.original_stamp = (st.st_size, st.st_mtime_ns)

    def raw(self, name):
        name = _member_name(name)
        require(name in self.members, "Required archived proof is missing")
        info = self.members[name]
        with self.zip.open(info) as stream:
            data = stream.read(info.file_size + 1)
        require(0 < len(data) == info.file_size, "Archived proof size changed")
        return data

    def data(self, name):
        value = json.loads(self.raw(name), object_pairs_hook=_unique,
                           parse_constant=_bad_constant)
        require(type(value) is dict, "Receipt must be a JSON object")
        return value

    def pin(self, ref, name=None):
        require(type(ref) is dict and type(ref.get("path")) is str
                and ref["path"].startswith(QA), "Invalid archived artifact pin")
        member = _member_name(ref["path"].removeprefix(QA))
        require(name is None or member == name, "Archived artifact path differs")
        raw = self.raw(member)
        require(sha(raw) == hexpin(ref.get("sha256")), "Archived artifact bytes changed")
        if "size" in ref:
            require(type(ref["size"]) is int and ref["size"] == len(raw), "Artifact size changed")
        return member

    def finish(self):
        self.zip.close()
        st = os.fstat(self.file.fileno())
        require((st.st_size, st.st_mtime_ns) == self.original_stamp, "Archive changed during inspection")


def stage_commands():
    """Current exact invocation shape; executable and PostgreSQL bin paths are local."""
    return {
        "system": ["python", "manage.py", "check"],
        "migrations": ["python", "manage.py", "makemigrations", "--check", "--dry-run"],
        "recording": ["node", "--test", "apps/browser_audio/test_capture_worklet.mjs"],
        "recording_player": ["node", "--test", "apps/public_answer_media/test_player.mjs"],
        "offline_client": ["node", "--test", "apps/research_library/static/research_library/offline/core.test.mjs"],
        "browser": ["python", "manage.py", "test", *campaign.BROWSER_LABELS, "--noinput", "--verbosity", "2"],
        **{name: ["python", "manage.py", "test", test[0], "--noinput", "--verbosity", "2"]
           for name, test in SEPARATE.items()},
        "affected": ["python", "manage.py", "test", *campaign.LABELS, "--noinput", "--verbosity", "2"],
        "recovery": ["python", "-m", "tests.casework.functional_recovery", "--pg-bin", "postgres-bin"],
    }


def _command_ok(actual, expected):
    if type(actual) is not list or len(actual) != len(expected) or any(type(arg) is not str or not arg for arg in actual):
        return False
    if expected[0] == "node":
        return actual == expected
    return actual[1:-1] == expected[1:-1] and (
        actual[-1] == expected[-1] or expected[-1] == "postgres-bin"
    )


def _verify_archive(archive, major, expected_sha, run_id, run_attempt):
    base, continuation = f"functional-completion/pg{major}", f"functional-continuation/pg{major}"
    execution = archive.data(base + "/execution.json")
    require(archive.raw(base + "/execution.json") == archive.raw(continuation + "/execution.json"),
            "Major execution copies differ")
    require(execution.get("tested_sha") == expected_sha and execution.get("status") == "PASS"
            and execution.get("browser_requested") is True
            and execution.get("scope_audit_status") == execution.get("continuation_scope_status") == "PASS"
            and re.match(rf"^postgres \(PostgreSQL\) {major}\.[0-9]+(?:\s|$)", execution.get("postgres", "")),
            "Major exact-head protected execution is incomplete or mixed")
    commands = stage_commands()
    stages = execution["stages"]
    require(type(stages) is list and [s["name"] for s in stages] == list(commands),
            "Mandatory stage order or identity changed")
    stage_by_name = {s["name"]: s for s in stages}
    stage_logs = {}
    for name, stage in stage_by_name.items():
        raw = archive.raw(f"{base}/{name}.log")
        require(type(stage["exit_code"]) is int and stage["exit_code"] == 0
                and _command_ok(stage["command"], commands[name])
                and sha(raw) == hexpin(stage["log_sha256"]), "Stage command/exit/log pin invalid")
        if name in {"affected", "browser"} | SEPARATE.keys():
            stage_logs[name] = raw
    a = archive.data(base + "/scope-audit.json")
    b = archive.data(continuation + "/scope-audit.json")
    for receipt, schema, plan in (
        (a, "fatwa.functional-scope-execution.v1", completion.PLAN),
        (b, "fatwa.functional-continuation-scope-receipt.v1", registry.PLAN),
    ):
        require(receipt.get("schema") == schema and receipt.get("status") == "PASS"
                and receipt.get("tested_sha") == expected_sha and receipt.get("release_state") == RELEASE_STATE
                and receipt.get("scope_plan_sha256") == sha(plan.read_bytes())
                and receipt.get("source_inventory") == json.loads(plan.read_bytes())["source_inventory"],
                "Scope receipt identity or held release state differs")
    require(a["postgres"] == execution["postgres"] and type(b["postgres_major"]) is int
            and b["postgres_major"] == major and b["executed_test_labels"] == campaign.LABELS,
            "Receipt runtime or labels mixed")
    scopes = b["stage_receipts"]
    require(type(scopes) is list and [p["stage"] for p in scopes] == list(commands),
            "Continuation stage bindings differ")
    for p in scopes:
        name = p["stage"]
        archive.pin(p, f"{base}/{name}.log")
        require(p["command"] == stage_by_name[name]["command"]
                and p["sha256"] == stage_by_name[name]["log_sha256"], "Stage receipt disagrees with execution")
    affected = stage_logs["affected"].decode("utf8").replace("\r\n", "\n")
    counts = re.findall(r"^Ran (\d+) tests? in [^\n]+$", affected, re.MULTILINE)
    require(len(counts) == 1 and int(counts[0]) > 0 and type(b["affected_tests"]) is int
            and b["affected_tests"] == int(counts[0]) and "\nOK\n" in affected
            and not re.search(r"\.\.\. skipped|OK \(skipped=|^FAILED(?: |$)", affected, re.MULTILINE),
            "Affected test count or success differs")
    browser = stage_logs["browser"].decode("utf8").replace("\r\n", "\n")
    # Reuse the existing exact browser identity parser; no new acceptance rule.
    try:
        observed = registry.require_browser_journeys(browser)
    except RuntimeError as exc:
        raise ReceiptError("Protected aggregate log does not match registered journeys") from exc
    require(b["protected_browser_test_ids"] == observed and b["protected_browser_tests"] == len(observed),
            "Protected browser identities differ")
    expected = {row[0]: row for row in (*registry.PRIOR_BROWSER_JOURNEYS, *registry.NEW_BROWSER_JOURNEYS)}
    proofs = b["browser_proofs"]
    require(type(proofs) is list and len(proofs) == len(expected)
            and set(p["test_id"] for p in proofs) == set(expected), "Protected proof inventory differs")
    for proof in proofs:
        test_id, path, schema = expected[proof["test_id"]]
        archive.pin(proof["execution_log"], f"{base}/browser.log")
        if schema == "execution_log":
            require(proof["evidence_kind"] == "execution_log", "Wrong execution-only proof kind")
            continue
        member = archive.pin(proof, path.removeprefix(QA))
        require(proof["evidence_kind"] == "json_and_execution_log"
                and archive.data(member)["status"] == "PASS", "Protected proof identity/status differs")
        artifacts = proof["artifacts"]
        require(type(artifacts) is list and len(artifacts) >= 2, "Protected proof artifacts omitted")
        seen = set()
        for artifact in artifacts:
            artifact_member = archive.pin(artifact)
            require(PurePosixPath(artifact_member).parent == PurePosixPath(member).parent
                    and artifact_member not in seen, "Protected artifact location or duplicate differs")
            seen.add(artifact_member)
        require(all(any(p.endswith(f"-{w}.png") for p in seen) for w in (320, 1280))
                and (schema in {"assignments", "casework"} or any(
                    "trace" in PurePosixPath(p).name and p.endswith(".zip") for p in seen
                )), "Protected screenshot or trace pin omitted")
    prior = a["protected_browser_proofs"]
    require(type(prior) is list and len(prior) == len(completion.BROWSER_PROOFS),
            "Prior protected browser proof inventory differs")
    for ref, path in zip(prior, completion.BROWSER_PROOFS, strict=True):
        archive.pin(ref, "functional-completion/" + path)
    for name, (test_id, path, images) in SEPARATE.items():
        ref = execution[name + "_proof"]
        archive.pin(ref, path)
        proof = archive.data(path)
        require(ref["test_id"] == proof["test_id"] == test_id and proof["status"] == "PASS"
                and proof["sandbox"] is True and set(proof["screenshots_sha256"]) == set(images),
                "Separate protected journey proof differs")
        raw = stage_logs[name]
        if name != "semantic_browser":
            count = stage_by_name[name]["runner_log_bytes"]
            require(type(count) is int and 0 < count <= len(raw), "Isolated runner stream pin invalid")
            raw = raw[:count]
        log = raw.decode("utf8").replace("\r\n", "\n")
        method = test_id.rsplit(".", 1)[-1]
        require(f"{method} ({test_id}) ... ok" in log
                and re.findall(r"^Ran (\d+) tests? in [^\n]+$", log, re.MULTILINE) == ["1"]
                and "\nOK\n" in log
                and not re.search(r"\.\.\. skipped|OK \(skipped=|^FAILED(?: |$)", log, re.MULTILINE),
                "Separate protected runner log differs")
        folder = path.rsplit("/", 1)[0]
        for label, filename in images.items():
            require(sha(archive.raw(folder + "/" + filename))
                    == hexpin(proof["screenshots_sha256"][label]), "Separate screenshot bytes changed")
    recovery_ref = b["encrypted_recovery_proof"]
    path = archive.pin(recovery_ref, f"functional-continuation/recovery-pg{major}.json")
    recovery = archive.data(path)
    tables = {*registry.PRIOR_TABLES, *(table for group in registry.NEW_WORKFLOWS.values() for table in group)}
    workflows = {*registry.PRIOR_WORKFLOWS, *registry.NEW_WORKFLOWS}
    require(recovery["tested_sha"] == expected_sha and recovery["status"] == "PASS"
            and type(recovery["postgres_major"]) is int and recovery["postgres_major"] == major
            and all(recovery[key] is True for key in RECOVERY_TRUE)
            and recovery["plaintext_dump_present"] is False and set(recovery["tables"]) == tables
            and all(type(row["rows"]) is int and row["rows"] > 0 for row in recovery["tables"].values())
            and set(recovery["additional_workflows"]) == workflows
            and len(recovery["additional_workflows"]) == len(workflows)
            and set(recovery["restored_workflow_results"]) == workflows
            and recovery_ref["restored_workflow_results"] == recovery["restored_workflow_results"]
            and recovery_ref["total_nonempty_tables"] == len(tables), "Encrypted recovery receipt differs")
    scanner_ref = b["actual_upload_engine_proof"]
    scanner_path = archive.pin(scanner_ref, "upload-security-engine/result.json")
    scanner = archive.data(scanner_path)
    require(scanner["schema"] == "fatwa.upload-security.clamav-acceptance.v1"
            and scanner["status"] == "PASSED" and scanner["failure_stage"] is None
            and scanner["real_engine_verified"] is True
            and scanner["tested_sha"] == scanner_ref["tested_sha"] == expected_sha
            and scanner["workflow_run_id"] == scanner_ref["workflow_run_id"] == run_id
            and scanner["workflow_run_attempt"] == run_attempt
            and all(scanner[field] is False for field in ("production_changed", "domain_rows_written", "main_merged"))
            and scanner["deployment"] == "NOT_DEPLOYED", "Scanner proof run or deployment state differs")
    return {
        "postgres_major": major, "postgres": execution["postgres"], "archive_sha256": archive.digest,
        "affected_tests": int(counts[0]), "protected_browser_tests": len(observed) + len(SEPARATE),
        "encrypted_recovery_tables": len(tables), "restored_workflows": len(workflows),
        "scanner_sha256": scanner_ref["sha256"],
    }


def verify_pair(pg17, pg18, *, expected_sha, run_id, run_attempt):
    expected_sha = hexpin(expected_sha, 40)
    require(type(run_id) is str and re.fullmatch(r"[1-9][0-9]{0,19}", run_id)
            and type(run_attempt) is str and re.fullmatch(r"[1-9][0-9]{0,8}", run_attempt),
            "Invalid expected workflow identity")
    require(hexpin(pg17[1]) != hexpin(pg18[1]), "The same archive cannot cover two majors")
    results = []
    try:
        for major, (path, digest) in ((17, pg17), (18, pg18)):
            path = Path(path)
            require(path.is_file() and not path.is_symlink(), "Archive file unavailable")
            with path.open("rb") as file:
                archive = Archive(file, digest)
                try:
                    results.append(_verify_archive(archive, major, expected_sha, run_id, run_attempt))
                finally:
                    archive.finish()
    except (OSError, zipfile.BadZipFile, KeyError, TypeError, AttributeError, UnicodeError,
            IndexError, RuntimeError, NotImplementedError, EOFError) as exc:
        raise ReceiptError("Malformed, missing or unreadable archived evidence") from exc
    except ValueError as exc:
        if isinstance(exc, ReceiptError):
            raise
        raise ReceiptError("Malformed archived evidence") from exc
    for key in ("affected_tests", "protected_browser_tests", "encrypted_recovery_tables", "restored_workflows", "scanner_sha256"):
        require(results[0][key] == results[1][key], "Pair observations differ across PostgreSQL majors")
    return {
        "schema": "fatwa.synthetic-pilot-receipt-pair.v1", "status": "SYNTHETIC_QA_PAIR_CONSISTENT",
        "tested_sha": expected_sha, "declared_workflow_run_id": run_id,
        "declared_workflow_run_attempt": run_attempt, "archive_origin_independently_authenticated": False,
        "majors": results, "owner_acceptance": "NOT_EVALUATED", "release_state": dict(RELEASE_STATE),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("expected-sha", "run-id", "run-attempt", "pg17", "pg17-sha256", "pg18", "pg18-sha256"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    try:
        try:
            checkout = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
            dirty = subprocess.check_output(
                ["git", "status", "--porcelain", "--untracked-files=normal"], text=True
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            raise ReceiptError("Run from the exact source checkout") from None
        require(checkout == hexpin(args.expected_sha, 40) and not dirty,
                "Expected head is not the clean checked-out source")
        report = verify_pair((args.pg17, args.pg17_sha256), (args.pg18, args.pg18_sha256),
                             expected_sha=args.expected_sha, run_id=args.run_id, run_attempt=args.run_attempt)
    except ReceiptError as exc:
        print(json.dumps({"status": "INCOMPLETE_OR_INCONSISTENT", "reason": str(exc),
                          "owner_acceptance": "NOT_EVALUATED", "release_state": RELEASE_STATE}, indent=2))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

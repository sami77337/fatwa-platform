"""Verify the completed synthetic workflows and bind evidence to the tested commit."""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LABELS = [
    "tests.wave7_foundation.test_runner_lifecycle",
    "tests.casework.test_functional_continuation_receipt",
    "tests.casework.test_pilot_receipt_pair",
    "tests.casework.test_editor_profile_compatibility",
    "tests.casework.test_session_deadline",
    "tests.casework.test_campaign.CampaignProfileTests",
    "apps.case_assignments.tests",
    "apps.case_assignments.review_tests",
    "apps.case_organization.tests",
    "apps.research_workspace.test_collections",
    "apps.research_workspace.test_book_collections",
    "apps.research_workspace.test_book_contract",
    "apps.research_workspace.test_lesson_collections",
    "apps.research_workspace.test_lesson_contract",
    "apps.research_workspace.test_collection_migration",
    "apps.content_reports.tests",
    "apps.content_reports.test_review",
    "apps.content_reports.test_requester_review",
    "apps.team_workspace.tests",
    "tests.casework.test_v7_workspace",
    "apps.mufti_workspace.tests",
    "apps.mufti_workspace.workflow_tests",
    "apps.mufti_workspace.journey_tests",
    "apps.pilot_workbench.tests",
    "apps.research_workspace.tests",
    "apps.research_workspace.test_source_rights",
    "apps.requester_portal.tests",
    "apps.requester_portal.workflow_tests",
    "apps.browser_audio.test_boundaries",
    "apps.scholarly_links.tests",
    "apps.scholarly_links.test_lesson_research",
    "apps.public_knowledge.tests",
    "apps.public_knowledge.test_scholarly",
    "apps.public_knowledge.test_late_catalog",
    "apps.library_preview.tests",
    "apps.library_preview.test_collection_navigation",
    "tests.casework.test_v12_catalog_expiry",
    "apps.selected_exports.tests",
    "apps.selected_exports.test_durability",
    "apps.data_quality.tests",
    "apps.data_quality.test_review",
    "apps.research_library.tests",
    "apps.research_library.test_http",
    "apps.research_library.test_storage",
    "apps.research_library.test_offline",
    "apps.research_library.test_recovery",
    "apps.material_import.test_formats",
    "apps.material_import.tests",
    "apps.material_import.test_roundtrip",
    "apps.material_import.test_recovery",
    "apps.public_collections.tests",
    "apps.public_collections.test_scholarly",
    "apps.public_collections.test_recovery",
    "apps.case_lifecycle.tests",
    "apps.case_lifecycle.test_delivery",
    "apps.case_lifecycle.test_recovery",
    "apps.case_attachments.storage_gc_tests",
    "apps.canonical_search.tests",
    "apps.canonical_search.test_http",
    "apps.canonical_search.test_taxonomy",
    "apps.canonical_search.test_rights",
    "apps.canonical_search.test_recovery",
    "apps.canonical_search.test_recordings",
    "apps.canonical_search.test_matches",
    "apps.canonical_search.test_research_selection",
    "apps.canonical_search.test_match_http",
    "apps.canonical_search.test_match_recovery",
    "apps.canonical_search.test_semantic_candidates",
    "apps.canonical_search.test_semantic_contract",
    "apps.canonical_search.test_local_semantic_ranker",
    "apps.canonical_search.test_local_semantic_ranker_native",
    "apps.canonical_search.test_local_e5_query_encoder.E5QueryPinTests",
    "apps.public_answer_media.tests",
    "apps.public_answer_media.test_http",
    "apps.public_answer_media.test_recovery",
    "apps.public_answer_media.test_citation_integration",
    "apps.precise_citations.tests",
    "apps.precise_citations.test_numbered_verse_source",
    "apps.precise_citations.test_numbered_verse_registry",
    "apps.precise_citations.test_numbered_verse_native",
    "apps.precise_citations.test_hadith_reference",
    "apps.precise_citations.test_hadith_native",
    "apps.precise_citations.test_http",
    "apps.precise_citations.test_sources",
    "apps.precise_citations.test_recovery",
    "apps.case_attachments.tests",
    "apps.case_attachments.media_tests",
    "apps.case_attachments.video_tests",
    "apps.staff_shell.tests",
    "apps.answer_media.test_youtube",
    "apps.answer_media.test_youtube_recovery",
    "apps.answer_media.test_related",
    "apps.identity_registry.tests",
    "apps.identity_registry.test_http",
    "apps.identity_registry.test_recovery",
    "apps.public_reader_tools.tests",
    "apps.public_reader_tools.test_recovery",
    "apps.material_api.tests",
    "apps.material_api.test_recovery",
    "apps.publication_schedules.tests",
    "apps.publication_schedules.test_recovery",
    "apps.publication_destinations.tests",
    "apps.publication_destinations.test_navigation",
    "apps.publication_destinations.test_recovery",
    "apps.composite_delivery.test_selection",
    "apps.composite_delivery.test_selection_recovery",
    "apps.development_taxonomy.tests",
    "apps.development_taxonomy.test_http",
    "apps.development_taxonomy.test_recovery",
    "apps.canonical_search.test_governance",
    "apps.canonical_search.test_governance_http",
    "apps.canonical_search.test_governance_recovery",
    "apps.public_teaching.tests",
    "apps.public_teaching.test_http",
    "apps.public_teaching.test_recovery",
    "apps.answer_media.tests",
    "apps.answer_media.tests_storage",
    "apps.composite_delivery.tests",
    "apps.composite_delivery.test_desk",
    "apps.composite_delivery.test_retry",
    "apps.composite_delivery.test_retry_recovery",
    "apps.case_lifecycle.test_retry",
    "apps.library_preview.test_references",
    "apps.library_preview.test_reference_recovery",
    "apps.operational_workspace.tests",
    "apps.operational_workspace.test_http",
    "apps.operational_workspace.test_written_archive",
    "apps.source_case_intake.tests",
    "apps.source_case_intake.http_tests",
    "apps.written_archive.test_contract",
    "apps.written_archive.tests",
    "apps.written_archive.test_recovery",
    "apps.written_archive.test_review",
    "apps.written_archive.test_image_projection",
    "apps.written_archive.test_image_raster",
    "tools.written_fatwa_preview.test_native_preflight",
    "tools.written_fatwa_preview.test_partitioner",
    "tools.written_fatwa_preview.test_transfer",
    "apps.written_archive.test_bulk",
    "apps.written_archive.test_bulk_contract",
    "tools.written_fatwa_preview.test_canonical_plan",
    "tools.dev.test_human_gold_intake",
    "tools.written_fatwa_preview.test_bundle",
    "tools.written_fatwa_preview.test_archive_word",
    "tools.written_fatwa_preview.test_three_way",
    "apps.operational_workspace.test_recovery",
    "apps.operational_workspace.test_retry",
    "apps.operational_workspace.test_notes",
    "apps.operational_workspace.test_notes_recovery",
    "tests.casework.test_delivery",
    "apps.arabic_search_eval.test_benchmark",
    "apps.arabic_search_eval.test_benchmark_http",
    "apps.arabic_search_eval.test_benchmark_recovery",
    "apps.composite_delivery.test_publication_proposal",
    "apps.arabic_search_eval.test_review",
    "apps.arabic_search_eval.test_ranking",
    "apps.arabic_search_eval.test_services",
    "apps.arabic_search_eval.test_v14_batch",
    "apps.operational_workspace.test_metadata",
    "apps.operational_workspace.test_metadata_recovery",
    "apps.operational_workspace.test_lesson_links",
    "apps.operational_workspace.test_lesson_recovery",
    "apps.case_assignments.test_coordination",
    "apps.operational_workspace.test_coordination",
    "apps.operational_workspace.test_coordination_recovery",
    "apps.ai_gateway.tests",
    "apps.ai_gateway.test_http",
    "apps.ai_gateway.test_campaign",
    "apps.ai_gateway.test_recovery",
    "apps.ai_gateway.test_rerank",
    "apps.ai_gateway.test_rerank_contract",
    "apps.ai_gateway.test_rerank_audit",
    "apps.ai_gateway.test_rerank_audit_contract",
    "apps.ai_gateway.test_tag_contract",
    "apps.ai_gateway.test_tag_candidates",
    "apps.ai_gateway.test_tag_http",
    "tests.registered_events.test_protocol",
    "apps.registered_events.test_ledger",
    "apps.registered_events.test_recovery",
    "tests.registered_events.test_ledger_codec",
    "tests.public_dataset_release.test_verifier",
    "apps.private_media.test_signed_links",
    "apps.private_media.test_signed_citation_links",
    "apps.private_media.test_signed_entrypoints",
    "apps.private_media.test_link_recovery",
    "apps.operational_workspace.test_transcripts",
    "apps.operational_workspace.test_transcript_sources",
    "apps.operational_workspace.test_transcript_recovery",
    "apps.operational_workspace.test_publication",
    "apps.operational_workspace.test_publication_sources",
    "apps.operational_workspace.test_publication_recovery",
    "apps.staff_sessions.tests",
    "apps.staff_sessions.test_recovery",
    "apps.staff_sessions.test_campaign",
    "apps.data_privacy.test_campaign",
    "apps.data_privacy.test_catalog",
    "apps.data_privacy.test_citation_hooks",
    "apps.data_privacy.test_delivery_hooks",
    "apps.data_privacy.test_ledger",
    "apps.data_privacy.test_management",
    "apps.data_privacy.test_material_hooks",
    "apps.data_privacy.test_operational_hooks",
    "apps.data_privacy.test_private_hooks",
    "apps.data_privacy.test_public_derivatives",
    "apps.data_privacy.test_reader_exports",
    "apps.data_privacy.test_recovery",
    "apps.data_privacy.test_scholarly_hooks",
    "apps.data_privacy.test_source_hooks",
    "apps.data_privacy.test_source_purpose",
    "apps.ai_gateway.privacy_tests",
    "apps.ai_gateway.privacy_http_tests",
    "apps.data_quality.privacy_tests",
    "apps.team_updates.privacy_tests",
    "apps.identity_registry.privacy_tests",
    "tests.casework.test_v11_rights_boundaries",
    "apps.data_privacy.test_publication_plans",
    "apps.data_privacy.test_private_work",
    "apps.data_privacy.test_public_discovery",
    "apps.data_privacy.test_workspace_search",
    "apps.data_privacy.test_workspace_overview",
    "apps.permission_sets.test_http",
    "apps.permission_sets.test_recovery",
    "apps.permission_sets.tests",
    "apps.upload_security.test_acceptance",
    "apps.upload_security.test_admission",
    "apps.upload_security.test_clamav",
    "apps.upload_security.test_entrypoints",
    "apps.upload_security.test_http",
    "apps.upload_security.test_ledger",
    "apps.upload_security.test_privacy",
    "apps.upload_security.test_recovery",
    "apps.upload_security.test_transcripts",
    "apps.staff_mfa.test_campaign",
    "apps.staff_mfa.test_downgrade",
    "apps.staff_mfa.test_primitives",
    "apps.staff_mfa.test_recovery",
    "apps.staff_mfa.tests",
    "apps.record_suppression.test_http",
    "apps.record_suppression.test_recording_impact",
    "apps.record_suppression.test_readers",
    "apps.record_suppression.test_recovery",
    "apps.record_suppression.test_sessions",
    "apps.record_suppression.tests",
    "apps.media_derivatives.test_deadlines",
    "apps.media_derivatives.test_execution",
    "apps.media_derivatives.test_existing_sources",
    "apps.media_derivatives.test_http",
    "apps.media_derivatives.test_jobs",
    "apps.media_derivatives.test_mfa",
    "apps.media_derivatives.test_privacy",
    "apps.media_derivatives.test_recovery",
    "apps.derived_maintenance.test_callback_order",
    "apps.derived_maintenance.test_http",
    "apps.derived_maintenance.test_integrity",
    "apps.derived_maintenance.test_owner_responses",
    "apps.derived_maintenance.test_recovery",
    "apps.derived_maintenance.test_sessions",
    "apps.derived_maintenance.test_sources",
    "apps.derived_maintenance.tests",
]

BROWSER_LABELS = [
    "apps.research_library.offline_browser_tests",
    "tests.casework.test_functional_completion_browser",
    "apps.case_assignments.browser_tests",
    "apps.browser_audio.test_browser.BrowserAudioTests.test_pause_resume_preserves_one_recording_and_excludes_paused_time",
    "apps.scholarly_links.browser_tests",
    "apps.public_knowledge.browser_tests",
    "apps.selected_exports.browser_tests",
    "apps.data_quality.browser_tests",
    "apps.research_library.browser_tests",
    "apps.material_import.browser_tests",
    "apps.public_collections.browser_tests",
    "apps.case_lifecycle.browser_tests",
    "apps.canonical_search.browser_tests",
    "apps.canonical_search.browser_recordings",
    "apps.canonical_search.browser_matches",
    "apps.public_answer_media.browser_tests",
    "apps.precise_citations.browser_tests",
    "apps.case_attachments.video_browser_tests",
    "apps.staff_shell.browser_tests",
    "apps.answer_media.browser_youtube",
    "apps.answer_media.browser_related",
    "apps.identity_registry.browser_tests",
    "apps.public_reader_tools.browser_tests",
    "apps.material_api.browser_tests",
    "apps.publication_schedules.browser_tests",
    "apps.publication_destinations.browser_tests",
    "apps.composite_delivery.browser_selection",
    "apps.development_taxonomy.browser_tests",
    "apps.canonical_search.browser_governance",
    "apps.public_teaching.browser_tests",
    "apps.composite_delivery.browser_retry",
    "apps.library_preview.browser_references",
    "apps.operational_workspace.browser_tests",
    "apps.operational_workspace.browser_notes",
    "apps.arabic_search_eval.browser_benchmark",
    "apps.operational_workspace.browser_metadata",
    "apps.operational_workspace.browser_lessons",
    "apps.operational_workspace.browser_coordination",
    "apps.ai_gateway.browser_tests",
    "apps.private_media.browser_tests",
    "apps.operational_workspace.browser_transcripts",
    "apps.operational_workspace.browser_publication",
    "apps.staff_sessions.browser_tests",
    "apps.data_privacy.browser_tests",
    "apps.data_privacy.browser_work",
    "apps.permission_sets.browser_tests",
    "apps.upload_security.browser_tests",
    "apps.staff_mfa.browser_tests",
    "apps.record_suppression.browser_tests",
    "apps.media_derivatives.browser_tests",
    "apps.derived_maintenance.browser_tests",
]



SEMANTIC_BROWSER_TEST = (
    "apps.canonical_search.browser_semantic.SemanticSearchBrowserTests."
    "test_native_semantic_opt_in_ordinary_separate_and_search_revocation"
)
SEMANTIC_BROWSER_PROOF = Path(".local/qa/functional-continuation/semantic-standalone-browser/result.json")


def verify_semantic_browser(log, *, started, proof_path=SEMANTIC_BROWSER_PROOF):
    """Require exact separate protected proof without altering the prior 55."""
    method = SEMANTIC_BROWSER_TEST.rsplit(".", 1)[-1]
    if os.environ.get("FATWA_BROWSER_SANDBOX") != "1" or (
        re.findall(r"^Ran (\d+) tests? in [^\n]+$", log, re.MULTILINE) != ["1"]
        or f"{method} ({SEMANTIC_BROWSER_TEST}) ... ok" not in log
        or "\nOK\n" not in log
        or re.search(r"\.\.\. skipped|OK \(skipped=", log)
    ):
        raise RuntimeError("Separate protected semantic browser journey failed or changed")
    if proof_path.stat().st_mtime < started:
        raise RuntimeError("Separate semantic proof is stale")
    raw = proof_path.read_bytes()
    proof = json.loads(raw)
    if (
        proof.get("test_id") != SEMANTIC_BROWSER_TEST
        or proof.get("status") != "PASS"
        or proof.get("sandbox") is not True
        or proof.get("widths") != [320, 1280]
        or any(proof.get(field) is not True for field in (
            "ordinary_separate", "explicit_opt_in", "current_search_revocation",
        ))
        or any(type(proof.get(field)) is not int or proof[field] != 0 for field in (
            "page_errors", "external_requests",
        ))
        or set(proof.get("screenshots_sha256", {})) != {"320", "1280"}
    ):
        raise RuntimeError("Separate semantic browser proof is invalid")
    for width, expected in proof["screenshots_sha256"].items():
        image = proof_path.parent / f"semantic-native-opt-in-{width}.png"
        if image.stat().st_mtime < started or hashlib.sha256(image.read_bytes()).hexdigest() != expected:
            raise RuntimeError("Separate semantic browser screenshot is stale or changed")
    return {"path": str(proof_path), "sha256": hashlib.sha256(raw).hexdigest(),
            "test_id": SEMANTIC_BROWSER_TEST}


RESEARCH_SELECTION_BROWSER_TEST = (
    "apps.canonical_search.browser_research_selection.ResearchSelectionBrowserTests."
    "test_native_range_controls_cross_case_exact_unicode_and_independent_denials"
)
RESEARCH_SELECTION_BROWSER_PROOF = Path(
    ".local/qa/functional-continuation/research-selection-browser/result.json"
)


def verify_research_selection_browser(log, *, started, proof_path=RESEARCH_SELECTION_BROWSER_PROOF):
    """Require the separate native range journey without claiming a historic owner point."""
    method = RESEARCH_SELECTION_BROWSER_TEST.rsplit(".", 1)[-1]
    results = list(re.finditer(r"^(\S+) \(([^()\n]+)\) \.\.\. ([^\n]*)$", log, re.MULTILINE))
    counts = list(re.finditer(r"^Ran (\d+) tests? in [^\n]+$", log, re.MULTILINE))
    summaries = list(re.finditer(r"^OK\n", log, re.MULTILINE))
    if os.environ.get("FATWA_BROWSER_SANDBOX") != "1" or (
        len(results) != 1
        or results[0].groups() != (method, RESEARCH_SELECTION_BROWSER_TEST, "ok")
        or len(counts) != 1 or counts[0].group(1) != "1"
        or len(summaries) != 1
        or not results[0].end() < counts[0].start() < summaries[0].start()
        or re.search(r"\.\.\. skipped|OK \(skipped=|^FAILED(?: |$)", log, re.MULTILINE)
    ):
        raise RuntimeError("Separate protected research range browser journey failed or changed")
    if not proof_path.is_file() or proof_path.stat().st_mtime < started:
        raise RuntimeError("Separate research range proof is missing or stale")
    raw = proof_path.read_bytes()
    proof = json.loads(raw)
    image_names = {
        f"{name}-{width}.png"
        for name in ("source-native-form", "range-exact-result")
        for width in (320, 1280)
    }
    if (
        type(proof) is not dict
        or proof.get("test_id") != RESEARCH_SELECTION_BROWSER_TEST
        or proof.get("status") != "PASS"
        or proof.get("sandbox") is not True
        or proof.get("protected_browser") is not True
        or proof.get("widths") != [320, 1280]
        or any(type(width) is not int for width in proof["widths"])
        or type(proof.get("browser_version")) is not str
        or not proof["browser_version"]
        or any(proof.get(field) is not True for field in (
            "cross_case_scoped", "native_controls", "exact_unicode_ranges",
            "original_reopen", "reversed_range_denied", "forged_locator_denied",
            "independent_read_and_search_denials", "stale_denied", "no_implicit_case_events",
        ))
        or any(type(proof.get(field)) is not int or proof[field] != 0 for field in (
            "page_errors", "external_requests",
        ))
        or any(proof.get(field) != {"320": 320, "1280": 1280}
               or any(type(value) is not int for value in proof[field].values())
               for field in (
            "form_scroll_width", "result_scroll_width",
        ))
        or type(proof.get("screenshots_sha256")) is not dict
        or set(proof["screenshots_sha256"]) != image_names
    ):
        raise RuntimeError("Separate research range browser proof is invalid")
    for name, expected in proof["screenshots_sha256"].items():
        image = proof_path.parent / name
        if (
            not image.is_file()
            or image.stat().st_mtime < started
            or hashlib.sha256(image.read_bytes()).hexdigest() != expected
        ):
            raise RuntimeError("Separate research range browser screenshot is missing, stale or changed")
    return {"path": str(proof_path), "sha256": hashlib.sha256(raw).hexdigest(),
            "test_id": RESEARCH_SELECTION_BROWSER_TEST}


def run_stage(command, env, path, *, protect_runner=False):
    """Retain all bytes, but keep the isolated unittest stderr stream intact."""
    if not protect_runner:
        with path.open("w") as log:
            return subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT), None
    # Django's verbose unittest runner uses stderr and writes the test prefix
    # and result separately. System checks/proof output goes to stdout. Merging
    # the live streams can split the result line, as seen on PG17 and PG18.
    # Capture each stream independently, then concatenate them without losing
    # bytes. Pin the boundary in the stage receipt; only the runner stream can
    # certify the exact test result, never arbitrary stdout.
    with path.open("wb") as log, tempfile.TemporaryFile(mode="w+b") as stdout:
        result = subprocess.run(command, env=env, stdout=stdout, stderr=log)
        runner_bytes = log.tell()
        stdout.seek(0)
        shutil.copyfileobj(stdout, log)
    return result, runner_bytes


def verify_research_selection_stage(path, stage, *, started, proof_path=RESEARCH_SELECTION_BROWSER_PROOF):
    """Check the pinned successful runner stream and independent browser proof."""
    if not path.is_file() or path.stat().st_mtime < started:
        raise RuntimeError("Separate research range stage log is missing or stale")
    raw = path.read_bytes()
    runner_bytes = stage.get("runner_log_bytes")
    if (
        stage.get("name") != "research_selection_browser"
        or type(stage.get("exit_code")) is not int or stage["exit_code"] != 0
        or hashlib.sha256(raw).hexdigest() != stage.get("log_sha256")
        or type(runner_bytes) is not int or not 0 < runner_bytes <= len(raw)
    ):
        raise RuntimeError("Separate research range stage receipt is invalid")
    return verify_research_selection_browser(
        raw[:runner_bytes].decode("utf8").replace("\r\n", "\n"),
        started=started,
        proof_path=proof_path,
    )



LESSON_RESEARCH_BROWSER_TEST = (
    "apps.scholarly_links.browser_lesson_research.LessonResearchBrowserTests."
    "test_native_lesson_opens_exact_reviewed_segment_and_denies_revocation"
)
LESSON_RESEARCH_BROWSER_PROOF = Path(
    ".local/qa/functional-continuation/lesson-research-browser/proof.json"
)


def verify_lesson_research_browser(log, *, started, proof_path=LESSON_RESEARCH_BROWSER_PROOF):
    """One exact protected lesson journey, outside historical browser accounting."""
    method = LESSON_RESEARCH_BROWSER_TEST.rsplit(".", 1)[-1]
    results = list(re.finditer(r"^(\S+) \(([^()\n]+)\) \.\.\. ([^\n]*)$", log, re.MULTILINE))
    counts = list(re.finditer(r"^Ran (\d+) tests? in [0-9]+(?:\.[0-9]+)?s$", log, re.MULTILINE))
    summaries = list(re.finditer(r"^OK\n", log, re.MULTILINE))
    if (
        os.environ.get("FATWA_BROWSER_SANDBOX") != "1"
        or len(results) != 1
        or re.findall(r"^[^\n]* \.\.\. (?:ok|FAIL|ERROR|skipped[^\n]*|expected failure|unexpected success)$",
                      log, re.MULTILINE) != [f"{method} ({LESSON_RESEARCH_BROWSER_TEST}) ... ok"]
        or len(re.findall(r"^Ran ", log, re.MULTILINE)) != 1
        or results[0].groups() != (method, LESSON_RESEARCH_BROWSER_TEST, "ok")
        or len(counts) != 1 or counts[0].group(1) != "1"
        or len(summaries) != 1
        or not results[0].end() < counts[0].start() < summaries[0].start()
        or re.search(r"\.\.\. skipped|OK \(skipped=|^FAILED(?: |$)", log, re.MULTILINE)
    ):
        raise RuntimeError("Separate protected lesson research browser journey failed or changed")
    if (
        not proof_path.is_file() or proof_path.stat().st_mtime < started
        or not 0 < proof_path.stat().st_size <= 64 * 1024
    ):
        raise RuntimeError("Separate lesson research browser proof is missing, stale or oversized")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate proof key")
            result[key] = value
        return result

    raw = proof_path.read_bytes()
    try:
        proof = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError):
        raise RuntimeError("Separate lesson research browser proof is malformed") from None
    image_widths = {f"{label}-{width}.png": width
                    for label in ("lesson", "reviewed-recording") for width in (320, 1280)}
    expected_fields = {
        "status", "test_id", "sandbox", "protected_browser", "widths", "browser_version",
        "screenshots_sha256", "screenshots_bytes", "scroll_widths", "exact_source_open",
        "independent_search_denial", "unchanged_domain_rows", "page_errors", "external_requests",
    }
    if (
        type(proof) is not dict or set(proof) != expected_fields
        or proof.get("test_id") != LESSON_RESEARCH_BROWSER_TEST
        or proof.get("status") != "PASS"
        or proof.get("sandbox") is not True
        or proof.get("protected_browser") is not True
        or proof.get("widths") != [320, 1280]
        or any(type(value) is not int for value in proof["widths"])
        or type(proof.get("browser_version")) is not str
        or re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,7}){3}", proof["browser_version"]) is None
        or any(proof.get(field) is not True for field in (
            "exact_source_open", "independent_search_denial", "unchanged_domain_rows",
        ))
        or any(type(proof.get(field)) is not int or proof[field] != 0 for field in (
            "page_errors", "external_requests",
        ))
        or any(type(proof.get(field)) is not dict or set(proof[field]) != set(image_widths)
               for field in ("screenshots_sha256", "screenshots_bytes", "scroll_widths"))
    ):
        raise RuntimeError("Separate lesson research browser proof is invalid")
    for name, width in image_widths.items():
        image = proof_path.parent / name
        size = proof["screenshots_bytes"][name]
        expected = proof["screenshots_sha256"][name]
        measured = proof["scroll_widths"][name]
        if (
            type(size) is not int or not 33 <= size <= 16 * 1024 * 1024
            or type(expected) is not str or re.fullmatch(r"[a-f0-9]{64}", expected) is None
            or type(measured) is not int or not 0 < measured <= width
            or not image.is_file() or image.stat().st_mtime < started
            or image.stat().st_size != size
        ):
            raise RuntimeError("Separate lesson screenshot is missing, stale or invalid")
        data = image.read_bytes()
        if (
            len(data) != size or hashlib.sha256(data).hexdigest() != expected
            or data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
        ):
            raise RuntimeError("Separate lesson screenshot bytes changed")
        actual_width, height = struct.unpack(">II", data[16:24])
        if actual_width != width or not 900 <= height <= 20_000:
            raise RuntimeError("Separate lesson screenshot dimensions invalid")
    return {"path": str(proof_path), "sha256": hashlib.sha256(raw).hexdigest(),
            "test_id": LESSON_RESEARCH_BROWSER_TEST}


def verify_lesson_research_stage(path, stage, *, started, proof_path=LESSON_RESEARCH_BROWSER_PROOF):
    """Pin the actual runner stream, command, complete combined log and proof."""
    if not path.is_file() or path.stat().st_mtime < started or not 0 < path.stat().st_size <= 8 * 1024 * 1024:
        raise RuntimeError("Separate lesson research stage log is missing, stale or oversized")
    raw = path.read_bytes()
    runner_bytes = stage.get("runner_log_bytes")
    command = stage.get("command")
    if (
        stage.get("name") != "lesson_research_browser"
        or type(stage.get("exit_code")) is not int or stage["exit_code"] != 0
        or type(command) is not list or len(command) != 7
        or type(command[0]) is not str or not command[0]
        or command[1:] != ["manage.py", "test", LESSON_RESEARCH_BROWSER_TEST, "--noinput", "--verbosity", "2"]
        or hashlib.sha256(raw).hexdigest() != stage.get("log_sha256")
        or type(runner_bytes) is not int or not 0 < runner_bytes <= len(raw)
    ):
        raise RuntimeError("Separate lesson research stage receipt is invalid")
    try:
        runner = raw[:runner_bytes].decode("utf8").replace("\r\n", "\n")
    except UnicodeError:
        raise RuntimeError("Separate lesson research runner log is malformed") from None
    return verify_lesson_research_browser(runner, started=started, proof_path=proof_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--pg-bin", required=True)
    args = parser.parse_args()
    if args.browser and os.environ.get("FATWA_BROWSER_SANDBOX") != "1":
        parser.error("Protected browser evidence requires FATWA_BROWSER_SANDBOX=1")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if head != os.environ.get("EXPECTED_SHA", head):
        parser.error("Checkout differs from the requested commit")

    def clean_source():
        if subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=normal"], text=True
        ).strip():
            parser.error("Verification requires a clean committed source tree")
        if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != head:
            parser.error("Source commit changed during verification")

    clean_source()
    version = subprocess.check_output(
        [str(Path(args.pg_bin) / "postgres"), "--version"], text=True
    ).strip()
    major = version.split()[2].split(".")[0]
    if major not in {"17", "18"}:
        parser.error("PostgreSQL17 or18 required")
    output = Path(".local/qa/functional-completion") / ("pg" + major)
    output.mkdir(parents=True, exist_ok=True)
    receipt = {
        "tested_sha": head,
        "postgres": version,
        "python": sys.version,
        "browser_requested": args.browser,
        "stages": [],
        "status": "RUNNING",
        "started_at_epoch": time.time(),
    }
    env = {
        **os.environ,
        "FATWA_RECOVERY_PG_BIN": str(Path(args.pg_bin).resolve()),
        "FATWA_TEST_PG_BIN": str(Path(args.pg_bin).resolve()),
    }
    stages = [
        ("system", [sys.executable, "manage.py", "check"]),
        ("migrations", [sys.executable, "manage.py", "makemigrations", "--check", "--dry-run"]),
        ("recording", ["node", "--test", "apps/browser_audio/test_capture_worklet.mjs"]),
        ("recording_player", ["node", "--test", "apps/public_answer_media/test_player.mjs"]),
        (
            "offline_client",
            [
                "node",
                "--test",
                "apps/research_library/static/research_library/offline/core.test.mjs",
            ],
        ),
        (
            "affected",
            [sys.executable, "manage.py", "test", *LABELS, "--noinput", "--verbosity", "2"],
        ),
        (
            "recovery",
            [sys.executable, "-m", "tests.casework.functional_recovery", "--pg-bin", args.pg_bin],
        ),
    ]
    if args.browser:
        # Surface native browser failures before the longer service/recovery
        # stages. Completion still requires every unchanged mandatory stage.
        stages.insert(
            next(index for index, (name, _) in enumerate(stages) if name == "affected"),
            (
                "browser",
                [
                    sys.executable,
                    "manage.py",
                    "test",
                    *BROWSER_LABELS,
                    "--noinput",
                    "--verbosity",
                    "2",
                ],
            ),
        )
        stages.insert(
            next(index for index, (name, _) in enumerate(stages) if name == "browser") + 1,
            ("semantic_browser", [
                sys.executable, "manage.py", "test", SEMANTIC_BROWSER_TEST,
                "--noinput", "--verbosity", "2",
            ]),
        )
        stages.insert(
            next(index for index, (name, _) in enumerate(stages) if name == "semantic_browser") + 1,
            ("research_selection_browser", [
                sys.executable, "manage.py", "test", RESEARCH_SELECTION_BROWSER_TEST,
                "--noinput", "--verbosity", "2",
            ]),
        )
        stages.insert(
            next(index for index, (name, _) in enumerate(stages) if name == "research_selection_browser") + 1,
            ("lesson_research_browser", [
                sys.executable, "manage.py", "test", LESSON_RESEARCH_BROWSER_TEST,
                "--noinput", "--verbosity", "2",
            ]),
        )
    for name, command in stages:
        path = output / (name + ".log")
        result, runner_bytes = run_stage(
            command, env, path, protect_runner=name in {"research_selection_browser", "lesson_research_browser", "affected"}
        )
        raw = path.read_bytes()
        clean_source()
        print(name.upper() + " EXIT=" + str(result.returncode), flush=True)
        print(raw.decode(errors="replace"), flush=True)
        receipt["stages"].append(
            {
                "name": name,
                "command": command,
                "exit_code": result.returncode,
                "log_sha256": hashlib.sha256(raw).hexdigest(),
                **({"runner_log_bytes": runner_bytes} if runner_bytes is not None else {}),
            }
        )
        receipt["status"] = "FAILED" if result.returncode else "RUNNING"
        (output / "execution.json").write_text(json.dumps(receipt, indent=2) + "\n")
        if result.returncode:
            return result.returncode
        if name == "lesson_research_browser":
            try:
                receipt["lesson_research_browser_proof"] = verify_lesson_research_stage(
                    path, receipt["stages"][-1], started=receipt["started_at_epoch"],
                )
            except RuntimeError:
                receipt["status"] = "FAILED_LESSON_RESEARCH_BROWSER_PROOF"
                (output / "execution.json").write_text(json.dumps(receipt, indent=2) + "\n")
                raise
            (output / "execution.json").write_text(json.dumps(receipt, indent=2) + "\n")
    if args.browser:
        receipt["semantic_browser_proof"] = verify_semantic_browser(
            (output / "semantic_browser.log").read_text(),
            started=receipt["started_at_epoch"],
        )
        receipt["research_selection_browser_proof"] = verify_research_selection_stage(
            output / "research_selection_browser.log",
            next(stage for stage in receipt["stages"] if stage["name"] == "research_selection_browser"),
            started=receipt["started_at_epoch"],
        )
        receipt["lesson_research_browser_proof"] = verify_lesson_research_stage(
            output / "lesson_research_browser.log",
            next(stage for stage in receipt["stages"] if stage["name"] == "lesson_research_browser"),
            started=receipt["started_at_epoch"],
        )
        proof = json.loads(Path(".local/qa/functional-completion/browser/result.json").read_text())
        if proof.get("status") != "PASS" or proof.get("sandbox") is not True:
            raise RuntimeError("Protected browser proof missing")
    receipt["status"] = "PASS" if args.browser else "SERVICE_HTTP_RECOVERY_ONLY"
    from functional_continuation_receipt import write_continuation_receipt
    from functional_scope_receipt import write_scope_receipt

    try:
        accounting = write_scope_receipt(receipt, output, labels=LABELS)
        continuation = write_continuation_receipt(
            receipt, output, labels=LABELS, browser_labels=BROWSER_LABELS
        )
    except Exception:
        receipt["status"] = "FAILED_SCOPE_ACCOUNTING"
        (output / "execution.json").write_text(json.dumps(receipt, indent=2) + "\n")
        raise
    receipt["scope_audit_status"] = accounting["status"]
    receipt["completed_original_owner_points"] = accounting["completed_original_owner_points"]
    receipt["continuation_scope_status"] = continuation["status"]
    receipt["completed_additional_original_owner_points"] = continuation[
        "completed_additional_original_owner_points"
    ]
    (output / "execution.json").write_text(json.dumps(receipt, indent=2) + "\n")
    (Path(".local/qa/functional-continuation") / ("pg" + major) / "execution.json").write_text(
        json.dumps(receipt, indent=2) + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

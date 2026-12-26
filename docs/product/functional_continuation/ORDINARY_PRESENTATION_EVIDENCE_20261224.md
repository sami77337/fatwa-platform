# Bounded ordinary presentation evidence — 2026-12-24

**Development review only. No new whole-point credit.** This is a handoff for the
ordinary search, teaching, research collection and export presentation fixes
between `263fd49021a8fd616c192d14a5348bbb3d6a4ed6` and
`df76530b891617d66401e356ae3d78e2b15087e5`. It is not a replacement for
the 556-point inventory, `scope_plan.json`, or [RECEIPTS.md](RECEIPTS.md).
Historical point associations below are directional, not new matrix statuses.
No assertion about product-wide accessibility, scientific quality, semantic
retrieval, corpus completeness or deployment is made.

## Exact-source proof boundaries

* `42430dac2841930a607ab5069554fb3c4142fb3d`: historical integrated
  service-run receipt, 1595 tests per supported major; one prior outstanding
  error per major. Workspaces: run [51477402389](https://github.com/sami77337/fatwa-platform/actions/runs/51477402389).
* `fa134fd8fd4c3246e5e055208a400bf2452eea16`: historical exact-head
  ordinary test methods named below appeared as passing in the PG17/18
  workspace logs of run [51557410021](https://github.com/sami77337/fatwa-platform/actions/runs/51557410021);
  neither integrated workspace completed without errors. This does not transfer
  whole-point credit to a later tree.
* `df76530b891617d66401e356ae3d78e2b15087e5`: local scoped tests for
  the newer collection Arabic normalization, scholar recording adjacency and
  selected export format/requested file presentation passed; the current
  complete campaign receipt is not established. Run
  [51566635795](https://github.com/sami77337/fatwa-platform/actions/runs/51566635795)
  must be evaluated at its actual final attempt, not assumed successful.

## Candidate behavior and ordinary evidence still required

Labels below are source-defined method names, not a substitute for a receipt;
check exact log lines at the intended tested head. In particular, the three
pure browse-reason methods are not claimed to have executed in the workspace
log.

| Owner point association | Narrow behavior and tests | Additional ordinary whole-point evidence |
|---|---|---|
| 230–232 (explain search results) | `apps.library_preview.test_match_reasons.BrowseReasonTests.test_matched_fields_and_neutral_reason_never_add_body`, `test_reference_cross_field_phrase_is_neutral`, `test_simultaneous_matches_have_unique_labels_without_extra_text`; `apps.library_preview.tests.PreviewTests.test_catalog_displays_projected_match_reasons_without_body_or_link_changes` (last method hosted on fa134fd). | Native query and visible correct explanations for representative supported match modes; original text and navigation remain intact. No semantic retrieval inference from labels. |
| 218, 233 (exact phrase/jump) | `apps.library_preview.tests.AnswerMatchNavigationTests`: `test_search_result_detail_jump_and_return_keep_exact_normalized_phrase`, `test_blank_or_unmatched_query_keeps_plain_complete_original_body`, `test_overlong_answer_keeps_original_body_without_guessed_target` (hosted fa134fd). | The full point 233 also has the existing registered native question/answer match journey; this first-answer jump does not replace previous/next navigation or prove every documented match mode. Use the existing scope-plan browser result for that full journey. |
| 221, 291 (Arabic normalization/collections) | `apps.public_collections.tests.CollectionArabicSearchTests`: `test_arabic_search_normalizes_title_introduction_and_member_without_rewriting`, `test_normalized_empty_query_retains_topic_filter` (df76530 local scoped). | Native query submission verifies the original title, member, order, links, and retained topic filter. Existing whole-point collection composition journey remains separate and required by the scope plan. |
| 226, 290 (lesson search/series) | `apps.public_teaching.test_http.TeachingCatalogSearchTests`: `test_default_and_blank_show_original_catalog_and_links`, `test_arabic_query_matches_title_and_series_topic_without_rewriting_links`, `test_summary_and_scholar_name_are_searchable`, `test_no_match_shows_query_empty_state_and_clear_link`, `test_catalog_query_does_not_change_other_query_contracts`, `test_normalized_empty_queries_are_unfiltered` (hosted fa134fd). | Ordinary browser: submit vocalized variant of a known synthetic fixture, open the same series and recording, verify no-match and clear-search behavior. Use existing registered whole-point teaching catalogue journey for ordered-series and playback evidence. |
| 256 (accessibility), 281 (scholar materials) | `apps.public_teaching.test_http.TeachingCatalogSearchTests.test_lesson_recording_has_accessible_name_from_escaped_title` (hosted fa134fd); `test_scholar_links_each_current_recording_beside_its_metadata` (local df76530). | Actual browser accessible recording name and ordinary scholar-to-recording navigation. This single label does not certify WCAG 2.2 AA; an actual appropriate accessibility review and whole registered scholar/teaching journey are separate. |
| Public library navigation support (no new stand-alone owner point claimed) | `apps.research_library.test_http.LibraryCatalogPaginationTests.test_final_allowed_page_has_no_dead_next_link_and_explains_limit`, `test_earlier_page_retains_next_link_and_exact_end_has_no_limit_notice` (hosted fa134fd). | Native navigation to final available page and refine query; no claim that pagination establishes a whole search/collection point. |
| 341 (comparison) | `apps.research_workspace.tests.ResearchCollectionComparisonPresentationTests.test_compare_requires_two_available_materials`, `test_two_available_materials_keep_native_comparison` (hosted fa134fd). | Existing ordinary comparison journey must display the intended distinct selected materials; the enablement and label tests alone do not prove full comparison workflow. |
| 357–366 (export context; supporting presentation only) | `apps.selected_exports.tests.ExportControlContextTests.test_selected_and_history_controls_keep_distinct_context_and_original_forms` (hosted fa134fd); `test_selected_job_displays_its_own_format_and_requested_files_mode` (local df76530). | Actual representative existing synthetic export (each supported claimed format as applicable), archive contents and integrity/manifest checks. A selected requested file mode or format is not proof of the resulting bytes, nor evidence for every export subtype or unimplemented format. |

## Handoff checklist (do not introduce a second completion ledger)

- [ ] Confirm final tested product SHA and unchanged relevant exact source/test
      definitions; read actual final run attempt and logs.
- [ ] Check the relevant method lines on both supported PostgreSQL majors,
      distinguish ordinary isolated render/HTTP checks from native browser
      receipts, and record any skipped, failed or unavailable stage.
- [ ] Follow the existing `scope_plan.json` and `RECEIPTS.md` for each
      complete registered point and inspect the exact existing browser result
      path, not merely the presence of a test name or unrelated successful run.
- [ ] Keep outstanding broader owner requirements separate from this ordinary
      evidence note. No duplicate execution credit for overlapping point IDs
      or repeated tests.
- [ ] No point status changes or denominator changes from this document.

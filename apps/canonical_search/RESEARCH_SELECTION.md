# Literal research-material grouping (protected native, optional)

This bounded development projection contributes to owner items 235–241,
SPEC-U05-021/022/023. It is **not** an AI Research Results launch or a verified
semantic/factual comparison. Owner acceptance remains HOLD. Ordinary search,
source opening and the existing manual collections comparison are unchanged.

The internal entry point is `apps.canonical_search.research_selection.group`.
It is default-off (`FATWA_RESEARCH_SELECTION_ENABLED is True` is required, in
addition to the existing development-only canonical search gate). It uses the
configured staff identity and existing native source authorization. No new
schema, authority, network/provider calls, canonical case mutation, saved
research note, generated answer, citation set, publication or delivery.

## Request

* Supply the existing canonical search service arguments `case_id`, `subject_id`,
  `provider`, `synthetic_fixtures_only`. CASE is the default; SCOPED explicitly
  uses the existing bounded current staff scope (not a new cross-case grant).
* Select 2–8 distinct search documents, each with its exact `case_id`,
  `generation_id`, `document_id` and SHA-256 `pin_digest` calculated with
  `apps.canonical_search.text.digest(result["pin"])`. Supply explicit
  `start` and `end` Python Unicode character offsets into that original
  document (exclusive end, maximum 2,000 characters per selection). The existing
  source-open entry point can supply the original before these ranges are chosen.
  Neither offsets nor saved document identifiers are permission tokens.
* Supply 1–6 distinct literal phrases (existing bounded query validation).
  Case folding, normalization, approximate/fuzzy or semantic matching would
  change the nature of the claim and are deliberately not used here.

## Result and authorization

All selected documents must still belong to current canonical index generations
and match the pinned source bytes/version. Each must have independent current
OPEN/READ and SEARCH authority on the exact source, including existing privacy,
scope, suppression, transcript rights and recording review/source checks where
applicable. A current unapproved answer draft is not eligible as prior material.
A stale, malformed, unauthorized or unapproved selection rejects the entire
batch; no partial composition or source-derived count escapes. The existing
canonical locked projection rechecks rights, source history, identity, expiry,
byte pins and privacy after all observations and before native return. The
optional feature flag is also checked after that boundary.

The result consists only of original selected passage text, source label, case
reference, exact pin, locator (including original range), existing recording
segment URL when available, and exact literal occurrences within that range.
Occurrence offsets are relative to the original canonical document (not the
trimmed excerpt) and each occurrence is verified by that original substring.
Occurrences cap at sixteen per phrase per selected range, with an explicit
`limited` marker. Cluster keys are lists of the user-supplied phrase indices
literally present; cluster values are material indices. A phrase can be
`NO_LITERAL_MATCH_IN_RANGE`; this does not mean absent elsewhere in the source,
false, negated, or not mentioned in the wider scholarly corpus.

The labels and cluster membership express only literal occurrence, not verified
fact, shared ruling, contradiction, relevance, coverage of the corpus or
authorship by the Sheikh. Two passages containing the same words can reach
different conclusions; a phrase can occur inside a negation. Original text is
not rewritten, and there is no synthesized religious answer.

## Remaining boundary

The synthetic protected staff workspace now delegates cs_research_group and cs_research_group_form on
its existing /casework/staff/ POST route. It uses the same authenticated staff
cookie, CSRF protection, form-field validation, request budget and loopback
guard. With the independent feature flag enabled, an ordinary or semantic
source opened after current OPEN/READ and SEARCH checks supplies a short-lived
signed browser locator template. Direct READ-only source openings and draft
answers do not issue locators. The native form accepts 2–8 distinct source locators copied without changes;
each slot has independent beginning/end numeric controls, and phrases are
entered one per line (1–6). The original JSON POST remains compatible and
uses explicit Unicode offsets and a bounded JSON phrase array. The native
form translates only complete fixed slots and leaves literal phrase text
unchanged apart from explicit line separators. It introduces no JavaScript,
client persistence or CSP allowances. Scope is
CASE unless SCOPED is explicitly selected. Duplicate JSON keys, malformed
locators, wrong browser binding, stale pinned sources and denied authority reject
the whole request. The native output is private/no-store, rendered while the
canonical scope and source locks are held, and subject to final grant and flag
checks after rendering; the original-source navigation retains its existing
signed exact source-opening state. No new route, persisted note or scientific
claim is involved. The form is a limited development aid, not the final design. Lesson/book adapters, retrieval/ranking
of related materials, provider-backed source-bounded suggestions, authenticated
scholarly facts, independent specialist evaluation and actual user workflow
acceptance are separate unimplemented gates. No new source is granted by the
projection and no existing review or citation authorization is inferred.

# Literal research-material grouping (backend only, optional)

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

No browser/API route is introduced by this internal service. Future UI work
must keep selection explicit, preserve exact pins/offsets through protected
rendering, expose nonmention and truncation honestly, and use authorized original
navigation rather than guessed links. Lesson/book adapters, retrieval/ranking
of related materials, provider-backed source-bounded suggestions, authenticated
scholarly facts, independent specialist evaluation and actual user workflow
acceptance are separate unimplemented gates. No new source is granted by the
projection and no existing review or citation authorization is inferred.

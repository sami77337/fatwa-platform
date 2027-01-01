# Proposed numbered-verse citation contract (decision draft only)

Owner 547, base df76530b891617d66401e356ae3d78e2b15087e5. This proposal is
not a supported kind, implementation, migration, provider, approval, grant,
license determination or production flag. No original source content is in
this document. Read alongside NUMBERED_VERSE_SOURCE.md and README.md; their
existing boundaries and restrictions remain unchanged.

## Decision 1: immutable edition and provenance

A candidate must be uniquely pinned by the existing explicit SourcePin:
source identifier, edition/version, script variant, metadata edition/version,
SHA-256 of the entire original source, entire coordinate metadata and complete
notice, and the independently established ordered per-chapter verse counts.
An eventual registry would bind one reviewed immutable reference to the full
pin (not merely a human title or a mutable local path). A successor edition or
changed byte/hash/count/notice is a different candidate and must repeat review;
it cannot silently retarget a citation. Do not choose a default variant or derive
the expected pin from the same unreviewed bytes used for validation.

The recorded local candidate check reports technical completeness only: 114
chapters, 6,236 ordered coordinates, no missing/duplicate/unexpected coordinates,
strict UTF-8, metadata start indices matched, no rewrite, original roundtrip and
notice retained. The existing reader documentation additionally records 190
bounded range reads reconstructing the original. No original or digest value is
embedded here, and neither report is independent scientific review.

## Decision 2: exactly one proposed locator shape

Illustrative, entirely fabricated logical record (names are provisional):

    {edition_ref: "synthetic-edition-A", chapter: 2, start: 1, end: 2}

All three numeric coordinates are integers, 1-based, inclusive, with a single
chapter. Chapter and verse bounds must be checked against the independently
recorded counts of that exact edition; the current reader caps each range at
50 coordinate records. No aliases, textual title lookup, fuzzy matching,
cross-chapter ranges, inferred coordinates, translations, tafsir, page/time
fallback or implicit edition substitution. Preserve the exact source verse
bytes and complete notice separately; neither normalization nor automatic
correction is allowed. Coordinates locate source records, not the existing
answer-anchor offsets. The answer anchor's own literal occurrence semantics
and independent answer review remain unchanged.

The logical record is not a serialized wire/schema commitment. A separately
reviewed source binding and locator representation is needed; an existing
digital, external, PDF, or time locator must not be repurposed to pretend these
coordinates are supported. An isolated developer registry/locator candidate now exists (see
NUMBERED_VERSE_REGISTRY.md); no native supported source kind is implemented.

## Decision 3: separate source-use decisions, not implied by a technical pass

Record separate pending READ (original display), CITE (persisted association)
and EXPORT (print or serialized output) decisions tied to the exact edition
reference, proposed user workflow and retained provenance. No assumed global
public or staff rights, no scientific approval inferred from acquisition or
checksums, and no permission inferred from an available coordinate or from any
other source kind. All are not authorized by this proposal. Independent
scientific/source and rights reviews must document the permitted edition,
script, exact source and notice requirements separately. In particular, a
source notice retained locally is not itself a license/use decision; export
cannot be inferred from a citation decision. No AI ingestion or external
provider processing is proposed. Existing precise-citation authorization,
answer review and publication/delivery boundaries remain unchanged.

## Review and acceptance checkpoints (all pending for integrated use)

- Independent source reviewer confirms edition identity, independently pinned
  text, metadata, notice and counts, script/numbering convention and verified
  source provenance; records the named source/custodian and reviewer role, scope and limits, never replaces the original. Record a non-passing determination (including mismatch, incomplete count, truncation or disagreement), the responsible reviewer, unresolved evidence and disposition; no candidate advances until resolved and re-reviewed.
- Independent scientific reviewer attests the selected edition and documented
  range convention; validate exact literal content, including boundary and
  edition-specific conventions, against independently reviewed evidence.
  Technical completeness alone cannot satisfy this checkpoint.
- Authorized rights owner records explicit READ, CITE, EXPORT decisions and
  notice/attribution requirements for each actual enabled use; unspecified uses
  stay unavailable. Record reviewer identity/role, independence, decision scope, date and any expiration or withdrawal terms. A decision against, expired or withdrawn for any use leaves that use unavailable.
- Architectural review approves a distinct numbered source/locator contract,
  exact edition binding and separation from current answer anchor semantics;
  no schema, routes, runtime flags or existing source identities change under
  this proposal. A future implementation is a separate reviewed decision.
- Future synthetic-only tests shall distinguish two immutable fabricated
  editions, check valid first/last and 50-record ranges, reject invalid numeric
  ranges or mismatched pinned metadata/originals, preserve literal Unicode
  bytes and verify independent source-use decisions. Include ordinary
  native compose/read/review/export lifecycle evidence for enabled uses only,
  with exact historical citation identity retained. Existing tests remain
  authoritative for existing kinds; do not skip or relax any current check.
- Actual exact-head integrated and recovery evidence plus approval records are
  required before any rollout decision. Demonstrate only independently approved
  source/use scope; record untested workflows and withheld uses separately.

## Status

Local-only technical reader, isolated offline registry/locator and fabricated
unit tests exist; source contract
approval, scientific/rights decisions, production integration and owner 547
acceptance remain pending. No files, original bytes, license text, actual
coordinate excerpts, credentials, grants, external requests or publication
are authorized by this decision draft.

## Native persistence boundary evidence

The existing native numbered-source adapter is a protected, synthetic-coordinate
preview only. Its CITE result may be inspected but is not a canonical citation
pin or a handoff authorization. The existing writer checks eight exact
source-container fields, then accepts only LIBRARY, ANSWER and EXTERNAL in
sources.validate_pin; the SQL precise_history_guard independently rejects
any other kind, even for a correctly sealed anchor with a current canonical
answer and literal phrase. The neutral native test exercises both boundaries
after two independently permitted READ and CITE operations. Descriptive
EXTERNAL references retain their existing legitimate behavior and must not
claim authentic edition verification: a candidate locator is not an EXTERNAL
metadata locator, and an edition digest is not a descriptor digest.

A reviewed durable transition therefore needs a single explicit decision
covering all of these linked changes before implementation:

1. Exact immutable edition and review-lineage identities, their binding to the
   full independently pinned edition record (including notice/metadata bytes
   and coordinates), and explicit current revocation/expiry semantics.
2. A distinct server-authenticated typed source pin and coordinate locator
   in canonical source validation, SQL source identity/locator validation,
   exact source selection, and corrected historical lineage. Define how the
   immutable source identities are resolved and validated after restore; never
   relabel an existing EXTERNAL reference as a verified numbered citation.
3. Separate explicit READ, CITE and any EXPORT grants for the exact approved
   edition/range and current identity, with no change to answer-version review,
   append-only seals, publication or delivery approvals. Define the reviewer
   authentication and immutable authoritative event timeline for scientific
   and source-use decisions; a technically valid candidate proves neither.
4. Native editor/save/read/correction/review and all downstream projection,
   print/export, dependency checks, withdrawal, restore and encrypted recovery
   behavior for that typed source. Without an authorized exact source resolver,
   fail closed rather than outputting only coordinates as if verified.

No schema migration, durable record, new permission, corpus or scientific
acceptance is authorized by this checklist. Existing source kinds and their
historical seals must remain compatible. The decision remains HOLD.

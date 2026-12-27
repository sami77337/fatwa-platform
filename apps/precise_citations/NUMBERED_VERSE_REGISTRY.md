# Exact numbered-edition registry candidate (developer-only)

This isolated pure-Python candidate narrows the gap documented in
NUMBERED_VERSE_CONTRACT_PROPOSAL.md (owner 547). It does not approve that
decision draft for integrated use. Its registry uses explicitly supplied
`EditionInput` objects: a stable, caller-specified `EditionBinding` containing
the complete immutable `SourcePin`, plus original text and metadata bytes. It
uses the existing exact reader, does not retrieve anything, and does not
infer trusted pins from supplied files. At most 16 entries are accepted.
A repeated reference or repeated source/version/variant/metadata-version
identity is rejected even when the bytes match. A different candidate or
successor version requires a different binding and independent review.

The domain-separated SHA-256 binding digest includes the explicit reference,
all four source identities, all three complete byte digests and the exact
ordered per-chapter count tuple. A typed `VerseLocator` contains that exact
reference and digest, plus chapter/start/end, all strictly integer, 1-based
inclusive and one chapter, at most 50 records. Source counts are checked.
No title aliases, default edition, fuzzy lookup, fallback to another source,
cross-chapter expansion or text-based coordinate inference. A locator pinned
against a prior snapshot cannot silently retarget a substituted version.

The explicit `SourceUseAuthority` interface independently evaluates READ
and CITE against the exact binding, locator and trusted caller context:
provider/subject/role/auth epoch/workflow ref. No default authority, and
malformed, denied, expired/revoked or unavailable decisions fail closed.
Each operation checks the authority's projection epoch before/after each
decision and repeats authorization before returning; an implementation must
honestly include all grant changes and expiry inputs in that epoch. No source
bytes are passed to authorization callbacks. READ permits the bounded literal
verse bytes and exact notice, not the entire original. CITE returns a typed
`CitationCandidate` (binding and locator only), no text or notice, no persisted
association. A READ grant does not authorize CITE and vice versa. No EXPORT,
public listing, source/file-serving, AI, persistence or runtime integration.

The immutable snapshot retains the verified original bytes internally to
preserve provenance. This is an isolated developer library and not a security
boundary against arbitrary Python caller code; the real application must
bind its actual authenticated identity, independent source/scientific decision,
rights authority, current session and final response checks, and separately
authorize persistence/approval/publishing. No production flags/routes/models,
existing precise-citation kinds or answer-anchor semantics are changed.

All fixtures are fabricated neutral placeholders, not a real numbered
scripture or a claim of linguistic/scholarly verification. No original source
or external data is included. Tests:

```sh
python -B -m unittest -v apps.precise_citations.test_numbered_verse_source apps.precise_citations.test_numbered_verse_registry
```

Verified 24/24 tests (10 previous reader, 14 new registry) on Python 3.12 and
3.13, compiling exact source modules in memory in a read-only executor.
Native PostgreSQL, HTTP, protected browser, recovery and actual source/use
rights evidence remain unexecuted for this isolated slice; independent
scientific/source approval and all actual owner acceptance remain pending.

# Optional exact book-text range comparison

**Synthetic development only; disabled by default, NOT_DEPLOYED, GATES_HOLD.**
This bounded slice contributes to owner 215–218/235–241 and SPEC-U05-001/002,
U05-019/021–024, alongside U14-016/017. It compares explicitly selected
literal text passages, not a unified search result, AI factual clustering,
similar legal cases, generated conclusions or rulings. The existing canonical
range workflow and its request format are unchanged.

The existing library desk offers a native source selection on an eligible
BOOK version. Only currently latest, independently reviewed, available exact
UTF-8 text originals are admitted (at most 16,000 Unicode code points).
Descriptive metadata or recorded_text cannot substitute for original bytes.
PDF, OCR, arbitrary uploads, external URLs and non-book materials are excluded.
The source view issues a browser/actor/authorization-epoch/case-bound signed
15-minute locator carrying exact version ID, version digest and blob SHA-256.
It cannot grant access. Copy that unchanged locator into the native fixed
range controls for two to eight distinct books of the same current case
and one to six separate literal phrases. Each selected range is at most
2,000 code points, with exclusive end; decoding does not normalize Unicode,
CRLF or other whitespace. Each original excerpt, exact version, offsets and
literal match/no-match-in-range observations remain separate. No-match does
not establish absence elsewhere or factual disagreement. Opening the source
again repeats all authorization, latest-version and original-byte checks.

The separate FATWA_BOOK_RESEARCH_SELECTION_ENABLED flag defaults to False.
Existing synthetic native library and canonical-search registration are
required. The exact configured LibraryAuthority must separately permit VIEW,
READ and the *new explicit runtime SEARCH action* for each chosen namespace,
external ID and version digest. SEARCH is not added to the durable use
approval enum and never inferred from VIEW/READ/CITE. A current independently
reviewed READ use remains required, as do CASE and LIBRARY_VERSION SEARCH
privacy when applicable, existing suppression/scan/storage checks, native
staff identity/session/CSRF and exact same-case scope. Old adapters that
do not explicitly permit SEARCH deny this path. There is no production
policy, new authority implementation, role grant, CITE, DOWNLOAD, EXPORT,
publication, provider call or data write. Real processing/role policy and
scientific acceptance remain HOLD.

The native report is all-or-nothing. Existing library staff boundary holds
the case lock and pins head/history/version, configured authority, identity,
expiry and actual file bytes; scan and privacy projections retain their own
current independent pins. Final pure guards run through rendered response
and final staff-session callbacks. An earlier valid locator cannot release
a stale, withdrawn or differently authorized selection.

Coverage lives in the already registered apps.research_library.test_http
module. This does not establish actual book corpus provenance/rights,
specialist retrieval quality, mixed canonical/book/lesson comparison,
real AI research results, global/private cross-case workspace policy, or
production readiness. No completion percentage is inferred.

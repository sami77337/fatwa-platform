# Exact same-case book in a private collection — development candidate

Owner 339 has wider scope than this slice. The pre-existing collection kinds
REFERENCE, TRANSCRIPT, KNOWLEDGE and APPROVED_FATWA remain unchanged.
BOOK_VERSION is a separate exact LibraryVersion identity, not a TOC heading,
search ordinal or canonical fatwa. Only native BOOK items from the same case
are eligible. Existing approved versions remain separately pinned; a new version
does not retarget an old item.

Native entry: open the current library desk's chosen book version with a live
READ grant, choose "حفظ نسخة الكتاب في مجموعة خاصة", select a collection and add
a private note. The first POST is CSRF-bound, validates the exact database
version in the case, obtains both workspace DISCOVER/READ_METADATA and the
native library READ/approval lease, and signs the verified resource to the current
browser/case/identity. The subsequent ADD repeats all checks; no client-supplied
digest or approval is trusted.

Only UUID/digest and the private note are persisted by collection services.
Projection includes bounded authorized metadata, not raw bytes, filenames,
review notes, rights-basis labels or full provenance history. The actual
reader link explicitly opens the pinned native version. A saved slot is
discoverable to its collection owner only; if a source becomes unavailable the
title, pin and private note are hidden. Removal does not require resurrecting
source access. No source content is copied and no source/answer is changed.

SourceRightsAdapter is an exact canonical identity predicate for this
new kind, not a grant: native LibraryAuthority READ, library approval lease,
scan/storage integrity and privacy still apply independently. BOOK_VERSION
maps to the actual LIBRARY_VERSION privacy target. No CITE/EXPORT/DOWNLOAD
or publication permission is inferred. Successful native library pure pins
are retained across the collection's final mixed-resource projection and the
staff-session final checks. Original app/default-off/recovery boundaries remain.

The forward-only migration 0004 expands just the existing JSON resource-kind
trigger whitelist, preserving prior immutability and digest checks. No new
tables or source grants.

Tests: python -m unittest apps.research_workspace.test_book_contract validates
the pure identity and metadata limiter. Native PostgreSQL/HTTP scenarios
apps.research_workspace.test_book_collections are registered in the functional
runner: exact save/open, unapproved/other kind/forged digest denial, old version
identity, separate READ/CITE/EXPORT, private note hidden after revocation,
late callback revocation, actual library→chooser→collection forms.
They require the project's owned synthetic PostgreSQL profile; compilation
alone is not a runtime PASS. No real source, final acceptance, production
migration, deployment or whole point 339 completion. Direct LessonVersion is a
distinct remaining adapter.

Follow-up candidate: [LESSON_VERSION](LESSON_COLLECTIONS.md) adds the same-case
metadata-only lesson adapter on a separate review branch. The earlier scope of
the book adapter remains unchanged.

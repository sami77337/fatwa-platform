# Exact same-case lesson in private collections — development candidate

The direct LESSON_VERSION resource extends the exact approved-fatwa, native book,
reference heading, transcript and approved-knowledge resource kinds. Owner 339
is broader than this bounded synthetic extension: no hadith corpus, cross-case
sharing, unrestricted catalogue or production acceptance is claimed.

Open the exact lesson in the existing staff lesson reader and select
"حفظ نسخة الدرس في مجموعة خاصة". This button is present only for a same-case
lesson with the workspace and collection features both enabled. The CSRF-bound
POST resolves the immutable LessonVersion UUID and digest on the server and
checks workspace DISCOVER and READ_METADATA plus the canonical ScholarlyAuthority
READ_LESSON and privacy on the lesson and series. The chooser uses the existing
signed identity/case/browser/version state; ADD reauthorizes before writing the
owner-only pointer and optional private note. Later readers repeat every grant.
An unavailable selection hides the title, resource pin and its associated note.

The new same-case metadata-only domain reader never opens media, requests
READ_MEDIA, requests CITE/EXPORT, loads history or exposes recording filenames,
source bytes, teacher identity, provenance or unrelated relations. It deliberately
does not take the scholarly graph advisory lock inside the already-held
collection case lock, avoiding a graph→case / case→graph lock inversion.
The full lesson reader retains the original graph-first scope. Current case lock,
immutable lesson/series/category seals, private source classifications, exact
source fingerprint and authority epoch are verified. Final successful metadata
pins include an opaque identity-policy snapshot and a single-query exact row/case
snapshot; all are rechecked after mixed collection readers, rendering and final
staff session callbacks. No new document or media content enters a collection.
The collection link opens the exact native lesson reader, which independently
rechecks its own grants. A later version never retargets an existing pointer.

The forward-only 0005 migration adds only LESSON_VERSION to the existing JSON
resource-kind trigger. Existing guard, ownership, digest and version-history
constraints remain. No new tables, source grants or scientific/publication
authority are introduced.

Tests:
- python -m unittest apps.research_workspace.test_lesson_contract (pure)
- apps.research_workspace.test_lesson_collections (registered native synthetic
  PostgreSQL/HTTP tests): exact save/open, wrong digest and other-case rejection,
  metadata independent of denied READ_MEDIA, no graph-lock acquisition,
  separate use denial, newer version does not retarget, late callback revocation,
  native chooser and hidden note after revocation.
Only actual executed evidence counts. No real content or deployment.

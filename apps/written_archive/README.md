# Historical written-fatawa archive (synthetic native service candidate)

This is a new private, write-once historical archive, independent of Case. It
does **not** turn an uploaded manuscript into a fatwa draft, canonical answer,
scholarly decision, or public edition.

## API and identity

The app is installed only in the campaign development composition, with the
explicit `FATWA_WRITTEN_ARCHIVE_STORE_ENABLED=False` and independent
`FATWA_WRITTEN_ARCHIVE_STORE_AUTHORITY=None` defaults. The service itself exposes no HTTP route; the independent synthetic
MFA/CSRF-bound operational adapter is documented in
[WRITTEN_ARCHIVE.md](../operational_workspace/WRITTEN_ARCHIVE.md).
The earlier ephemeral preview (OPEN/SCAN/PREVIEW) neither enables this store nor
grants archive access. The internal synthetic service requires a current
configured operational identity, a separate ArchiveStoreAuthority, the
owned PostgreSQL guard and existing recovery admission. When sessions are
enabled, only a current operations RequestDirectory may be passed. No browser
inputs supply provider, subject, epoch, or role. The operational adapter
binds MFA, CSRF, current route grants and final response/middleware checks;
that does not activate the production service.

Independently authorized actions:

* SCAN_STAGE: exact namespace, package SHA-256 and size.
* STORE: same plus explicit producer batch ID and preview digest.
* READ_INDEX: namespace and requested batch ID or source row ID, before lookup.
* SCAN_READ: exact stored package bytes in scoped archive.
* READ_ARCHIVE: exact package plus preview/receipt digests.
* READ_RECORD: exact package and exactly selected stable record ID/digest.
  Returns only the selected record (no whole-batch preview or count). The private
  record template identifies each supplied citation and recording as
  `SUPPLIED_UNVERIFIED`, renders only its supplied citation name, locator, URL
  and normalized source reference (ID/locator), and distinguishes recording
  start from an end time not bound by the native record schema. No raw companion
  bytes, extra source metadata or end time are fetched or disclosed. These
  supplied record fields are not independent source READ/CITE rights.

All methods require synthetic_fixtures_only=True and explicit current grants.
Actual configured authority, directory, session/MFA gates and scanner settings are
rechecked after the final authority/scan callbacks, including the native
fixture commit/return boundary. Returning a stale epoch from a removed or
disabled configuration cannot admit storage or record disclosure.
A stable lowercase namespace is separately authorized; producer batch_id never
creates or chooses that namespace. IDs are exact strings (leading zeroes remain).
The same uploader provider/subject may replay the **same exact ZIP** in the same
namespace under current STORE permission; a different ZIP with the same producer
batch ID, a conflicting namespace+record ID in any batch, or another actor's
replay is rejected as a whole. Different independently authorized namespaces
never silently merge, even when raw bytes match. There is no destructive update,
idempotency-key substitute, replacement, or reinterpretation of old approval.

## Storage and scanning

ArchiveBatch retains original inline ZIP bytea, canonical preview, historical
ephemeral scan-file list/spec/policy, exact SHA-256/size/manifest/preview hashes,
fixed review-required schema, and actual uploading provider/subject/epoch.
ArchiveRecord indexes each fatwa in declared order using exact source ID,
canonical record text and SHA-256. All source and image member bytes remain
inside the ZIP: source version locators and digests are unverified manifest
metadata, **not** rights or attribution authority.

The existing native preflight bounds the raw and expanded ZIP to 192000 bytes,
21 members, and 4M aggregate decoded pixels. It checks the envelope and all
members with current scanner admission before interpretation, rejects old
blocked/stale ledger bytes, and records historical evidence only. No canonical
quarantine admission or durable CLEAN receipt is created; each full read
reverifies/re-scans exact archived bytes under current scanner/identity/grants.
The private service returns no original bytes or downloadable URL.
No file storage adapter, source rights, source byte exposure, human archive
review decision, scientific approval, canonical Case or publication is created.
The initial archive is additionally bounded to 32 batches globally. Larger real
corpora, dedicated archive scope retention/classification, source-version rights
decisions and technical/scientific review remain future work, not implicit
support now.

## Integrity and recovery

SQL triggers check original byte hash/size, payload seals, immutable relationships,
namespace/row identity, and deferred completeness of the archive index. UPDATE
and DELETE reject on both tables. SQL does not implement a ZIP interpreter; the
trusted service re-parses original bytes and checks every indexed record at read.
Application custody does not defend against arbitrary privileged PostgreSQL/Python
administration. Migration 0002 only adds guards; reversing migration 0001 would
delete historical data and is not a retention operation.

Inline bytea is covered by the database backup baseline of all rows. No
private-filesystem GC owner registration is needed. The recovery service fixture
creates a neutral two-record ZIP through the archive service; the actual
functional encrypted recovery harness is explicitly registered for both new
tables and verifies fresh-process exact bytes, ordered index, read-after-denial
with an independent current synthetic identity, and rejection of mutable history.
No sessions, rights or source permissions are restored from archive contents.
Native PG17/18 tests and the full encrypted drill remain mandatory; the isolated
local run in the authoring environment has only pure tests and Python compilation.

Verification:

    python infra/dev/with_casework_postgres.py --pg-bin /path/to/pgsql/bin --major 17 --settings config.settings.campaign_review -- python manage.py test apps.written_archive.test_contract apps.written_archive.tests apps.written_archive.test_recovery --noinput --verbosity 2

Repeat on PG18, then the existing aggregate native functional and encrypted restore
campaign. No production configuration, deployment or real source ingestion is
included by this candidate.

### Technical/editorial observation service (synthetic development only)

`review.append_review` and `review.read_history` are service-only operations.
Both require the already current store/read/scan grants, a freshly rescanned exact
record, and a separate configured `ArchiveReviewAuthority` with explicit
`APPEND_REVIEW` or `READ_REVIEW_HISTORY` grants. Settings
`FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED=True` and
`FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY` must be provided; absent defaults deny.
Appender must be a different subject from the original uploader. The caller
supplies namespace, producer batch ID, source row ID, exact receipt/record digest
and, to append, the previous event digest (empty for initial event). Events are
immutable and bounded to eight per record; stale concurrent append is rejected.

The only observations are TECHNICAL or EDITORIAL, ISSUE_NOTED or NO_ISSUE_NOTED.
No free-form ruling or edited text is accepted. A recorded observation does not
change REVIEW_REQUIRED, verify source rights, approve scholarship, publish
anything, or create a live Case. Restored events are historical evidence, not
current access or review grants. The separately default-off operational route is available for the synthetic
review workflow; no production activation is included.

A reader with only the exact selected-record projection (namespace, stable row
ID, immutable record digest) may also use `review.read_selected_history` and
`review.append_selected_review`. The exact parent is resolved only after the
current READ_INDEX grant; SCAN_READ, READ_RECORD and the same independent full
READ_REVIEW_HISTORY or APPEND_REVIEW mandate bind the actual existing parent,
record and uploader internally. No READ_ARCHIVE right is needed or created.
The selected projection exposes only finding, kind, sequence, predecessor
and observation digest, plus the REVIEW_REQUIRED/false approval markers; it
does not disclose actor identities, parent pins or internal row/event IDs.
Stale predecessor, self-review, scanner denial, revocation, and immutable
history checks are identical to the full-pin path. The native operational
MFA/CSRF route provides selected-record history and append forms under the
existing default-off review gate, and retains authority through final response
middleware. This is not historical authorship or scholarly approval.

### Atomic supplied-part intake (synthetic, default off)

`bulk.stage_partition` takes the ordered exact part ZIP bytes and offline
partition lineage. It requires the existing synthetic store gate, an additional
`FATWA_WRITTEN_ARCHIVE_BULK_ENABLED=True` setting and an explicit current
`STORE_PARTITION` store-authority action bound to the canonical lineage digest
and ordered part hashes, plus every existing per-part SCAN_STAGE and STORE
grant. All exact parts are scanned before any database write; receipt and grant
pins are rechecked under one native transaction and existing advisory lock. The entire receipt set
is rechecked after the last part's grant callbacks and retained together; an
earlier scan expiring while a later grant or scanner pin is checked rolls back
every new part; one callback-free final monotonic deadline check covers the
whole supplied receipt set.
Mixed preexisting/new batches are denied; exact all-present replay is allowed.
The returned receipt covers the supplied set, not a new durable parent ledger.
The original parent digest is producer-asserted; no original parent bytes,
source rights, scholarly approval, Case creation or publication are verified.
The optional MFA/CSRF-protected operational route now admits a *limited*
single-file transport of this supplied set when the bulk setting is explicitly
enabled. It does not activate production or extend the request/upload cap.
See the operational archive contract for exact framing and retained bounds.

### Exact-record canonical feasibility projection (synthetic service only)

The offline planner is now available against exactly one stored archive record
through `services.plan_record`. Callers supply the authorized namespace,
producer batch ID, stored ZIP SHA-256, batch receipt digest, exact source row
ID and record digest; no raw package is accepted from the caller. The service
requires current READ_INDEX, SCAN_READ and READ_RECORD, freshly scans the
stored bytes, derives the existing pure canonical feasibility plan, checks
its exact digest under an independent PLAN_CANONICAL store-authority action,
and rechecks all grants/scan pins before return and through final session
middleware (when sessions are enabled). A denied plan returns no metadata
or partial plan; granting READ_RECORD does not implicitly grant this richer
projection. No sibling records, original ZIP or member bytes are returned.

The plan uses the existing offline schema unchanged: the gate placeholders
describe unestablished import/approval prerequisites, not the authorized
read-time receipt. A scalar text fit merely indicates shape compatibility.
Exact text, attachments and source metadata are not converted into a Case,
AnswerRevision, CaseDecision, scientific approval or publication.

Before any actual historical import can be implemented, the owner must provide
a durable historical origin and author-attribution rule separate from the
current uploader/editor, exact source-version identities and use-right
decisions, an independently reviewed record mapping (including images and
multiblock records), and a historical acceptance/publication authorization
contract. Existing website intake needs a real requester and issues requester
tracking/capabilities; existing answer saving records the current staff
identity. Neither can be used to impersonate historical authors or invent a
requester. Historical intake remains deliberately unavailable. No HTTP route
or production setting is changed.

A reader limited to a single exact record may instead use
`services.plan_selected_record` with namespace, source row ID and its
immutable record digest. The same read/index/scan checks and the same exact
`PLAN_CANONICAL` grant bind the full internally derived plan and parent.
The returned `written-fatwa-record-plan-projection.v1` is deliberately not
the full offline plan schema: it excludes parent ID, ZIP/manifest/receipt
hashes and row ordinal. Its `plan_sha256` identifies the authorized underlying
plan, not a digest of the redacted projection. No batch-wide read right,
source-use authorization or canonical mutation is implied.

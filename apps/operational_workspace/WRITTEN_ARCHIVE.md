# Written fatwa archive native preview and private staging — isolated development slice
The ZIP/JSON contract in tools/written_fatwa_preview is the optional normalized producer format; the default path performs ephemeral technical review. It is explicitly default-off and synthetic-only. The existing operational workspace and current staff session + MFA features must be enabled, with an independent ArchiveAuthority for OPEN, SCAN (exact package SHA/size), and PREVIEW (same exact bytes plus batch ID). No actual actor can be supplied via browser fields. All authority snapshots, actual session, scan pins, deadlines and existing sticky-denied bytes are rechecked through final response middleware. At the final response boundary, an old epoch or scan spec returned by a callback cannot survive removal of the actual configured preview authority, identity, feature, policy or scanner: the current exact immutable scanner spec is rechecked after the route/identity epoch checks, then callback-free configuration and monotonic receipt pins are checked. As in the rest of the application, this relies on trusted configured providers returning honest, current atomic revisions/specs; arbitrary code that lies about or mutates its own authority is outside the synthetic trust boundary. The current global POST cap is unchanged.

Native route: /casework/operations/written-archive/. Bound envelope and expanded total each 192000 bytes, 21 members plus envelope, 4M aggregate decoded pixels. Only an explicit configured scanner with exact complete CLEAN verdict for envelope and every member can admit interpretation; SYNTHETIC scanner allowed only with its existing explicit opt-in. The receipt is ephemeral, not a durable malware clearance or source-use grant. An existing stale or blocked quarantine receipt remains a denial. No locks held over scan invocation, no Case or new quarantine row created, no original media bytes offered, no links fetched, no external calls. Display text is escaped; images are ordered metadata placeholders. Original raw ZIP and original image delivery remain unavailable. The optional derivative route below is separately configured. A real production flow requires separately reviewed retention, source-use rights, recovery and production policy.

Tests: tools.written_fatwa_preview.test_native_preflight (pure scanner boundary), apps.operational_workspace.test_written_archive (native campaign HTTP with actual synthetic MFA login). Registered in functional_verify. Actual HTTP tests must pass on supported PostgreSQL majors before considering this slice verified.


## Optional private owned staging and exact reads

On the same route, when the independent archive store feature and authority are configured, the staff member can reselect the exact ZIP, enter its SHA-256 displayed by preview, explicitly confirm synthetic-only storage, and provide an authorized namespace. The server verifies the exact expected hash before scanning or storing. A receipt displays only its identity/digests and review-required state. Batch and record reads use an exact namespace plus producer batch ID or source row ID respectively, never a global index. They require separate READ_INDEX, SCAN_READ and READ_ARCHIVE or READ_RECORD grants; STORE requires SCAN_STAGE and STORE. Existing OPEN, real MFA/session, loopback, CSRF, body cap, exact current scan and immutable storage service remain mandatory. No raw download, original-image delivery, new Case, scientific approval, source-use rights, or publication is provided. The authorized exact selected-record view alone offers same-tab user-clicked links to existing supplied HTTPS citation URLs and the supplied YouTube start URL. They are escaped exact values (no rewrite, fetch, proxy, auto-load or new grant), marked SUPPLIED_UNVERIFIED, and use no-referrer/noreferrer. Missing URLs remain plain unavailable labels; batch and ephemeral previews remain plain text. No validation of destination content, recording duration or scientific attribution is implied. Store is append-only/idempotent for the same exact bytes and uploader; the service checks authority before commit; an authority change after commit can suppress the receipt without erasing the immutable staged batch. The separate service still defaults off and refuses production; staging is not a release or clearance.

Native tests are included in the already registered apps.operational_workspace.test_written_archive module, including real MFA, independent grants, exact-byte persistence, bounded forms, no sibling disclosure on single-record read, and revocation during rendering or transaction.


## Optional independent technical/editorial observations

On the same route, a separately configured default-off review authority enables exact history and confirmed append forms. Supply the namespace, producer batch ID, source row ID, batch receipt digest and record digest. Appending requires the exact prior event digest (empty only for the first), one of TECHNICAL/EDITORIAL, one of ISSUE_NOTED/NO_ISSUE_NOTED, and explicit confirmation. No reviewer identity or role comes from the form. Existing OPEN, READ_INDEX, SCAN_READ and READ_RECORD are mandatory; the separate READ_REVIEW_HISTORY and APPEND_REVIEW grants do not imply each other. The immutable uploader cannot append even if the authority offers that action. Successful append returns only the selected note receipt, not unrestricted history. Exact history returns only the selected record’s review chain (maximum eight observations). A stale predecessor rejects the entire write; authority, actual session, archive and scanner pins are checked before commit and through final response middleware. The read-history response additionally retains its exact chain snapshot. A postcommit revocation suppresses the receipt but does not discard an immutable event. The technical/editorial state remains REVIEW_REQUIRED, not scientific approval, source-right verification or publication. Original bytes/images remain unavailable; the separate private derivative route below grants no original-image access.

Three additional actual-MFA native HTTP tests use separate fabricated uploader and reviewer identities, enforce exact forms, confirmation, independent grants and stale-predecessor denial, and verify rollback on precommit revocation and response suppression on post-render revocation. They are in the already registered operational written archive module.


## Optional private bounded image derivative

When the default-off IMAGE_READ authority is configured, the authorized exact batch read supplies up to 256 POST forms corresponding only to verified image placements in the stored batch (no forms for ephemeral preview). The route also accepts exact caller-supplied placement pins under the same independently checked rights. The form binds namespace, producer batch ID, raw archive SHA-256, batch receipt digest, source row ID, normalized record digest, question/answer section, block ID, asset ID, and asset SHA-256. Current real MFA/session, OPEN, READ_INDEX, SCAN_READ, READ_RECORD and independent IMAGE_READ are required. The native service freshly scans and verifies original immutable ZIP/member identity and exact placement before generating a bounded pixel-only PNG derivative; the HTTP layer verifies result shape, PNG magic, byte bound and derivative digest. It returns only the derivative with private no-store, nosniff, restrictive CSP, inline fixed filename and same-origin resource policy. Neither raw source bytes, archive paths, data URIs nor public image URLs appear in the forms. Current scope and scanner pins remain bound through final session middleware. No Case, scientific approval, source-right authorization or publication is created.

The existing native HTTP module adds actual-MFA tests for sanitized successful PNG projection, mismatched placement and independent grants, CSRF and authority revocation after response creation. Independent image service and raster tests are in apps.written_archive.test_image_projection and apps.written_archive.test_image_raster. Production remains off.

### Record-only image access

An authorized single-record read now supplies up to 256 forms for that record's
image placements. A special POST takes only namespace, source row ID, immutable
record digest, section, block ID and asset ID. The caller receives neither the
parent receipt nor asset hash; the server derives and verifies those exact pins
from the freshly scanned immutable archive under READ_INDEX, SCAN_READ and
READ_RECORD, then requires the identical independent exact IMAGE_READ grant.
READ_ARCHIVE is not implied or required. This path has the same final session,
scanner and authority checks and returns only the private PNG derivative, no
sibling/parent metadata or original bytes. No source-use or publication grant.

## Optional exact historical conversion feasibility in the staff workspace

A successfully authorized stored batch read provides bounded (first 256)
exact record-plan forms from that already disclosed batch and its immutable
receipt. A separate explicit form accepts an authorized namespace, exact
producer batch ID, raw SHA-256, receipt digest, source row ID and row digest.
A single-record read remains unchanged and does not disclose the parent receipt.
Both forms POST only those pins to the same MFA/session/CSRF-protected route;
no original upload, arbitrary identity, or caller-supplied plan is accepted.

The service independently requires current READ_INDEX, SCAN_READ, READ_RECORD
and PLAN_CANONICAL (including its derived plan digest), with fresh scans and
authority/session pins through the final response. The private no-store view
shows only the selected row, its related source/image metadata, structural
holds or TEXT_FIT_ONLY, the exact plan digest and unestablished gates.
No raw bytes, native historical Case/AnswerRevision, scholarly approval,
rights grant, conversion command or release is exposed. Existing storage
and preview default-off settings and synthetic-only guard remain mandatory.

Native actual-MFA HTTP regressions cover the exact pinned forms, held image
and scalar-only structural states, no sibling disclosure, malformed/repeated
fields, independent grants and final session-use revocation. These tests
remain in the existing early PostgreSQL operational archive module.

### Record-only feasibility

An authorized single-record reader can now request conversion feasibility
directly from that record's page, submitting only its namespace, row ID and
immutable record digest. The server derives the parent pins internally from
the exact rescanned archive; the independent `PLAN_CANONICAL` authority
still receives the complete original pin set and plan digest. The response
shows feasibility, selected source/image metadata and the underlying
authorized plan digest, but never the parent batch identifier, ZIP/manifest/
receipt hashes, ordinal or siblings. `READ_ARCHIVE` is neither granted nor
required. All existing session, CSRF, scanner, feature and final response
guards apply. This is not a historical import or scientific approval.


## Optional single-file bounded supplied-part admission

The existing operational archive route offers a separately default-off bulk
form when FATWA_WRITTEN_ARCHIVE_BULK_ENABLED and the existing storage feature
are configured. A real authenticated current MFA/session actor explicitly
submits the one transport file, its expected SHA-256, an authorized namespace
and confirmation that this is a synthetic fixture. The transport has a fixed
magic, a four-byte length, canonical ASCII JSON lineage (at most 65536 bytes)
and exactly the supplied ordered part ZIP bytes, concatenated without
compression. The strict parser checks the exact part hashes, sizes and order,
rejects duplicate keys, malformed/noncanonical headers and trailing bytes,
and never decompresses, interprets or stores the envelope itself.

The transport file is at most 250000 bytes and every ZIP remains at most
192000 bytes; the existing native HTTP request limit of 262144 bytes and
one uploaded file per request are unchanged. The existing expanded/member,
pixel, scan and global archive storage bounds remain independent. Larger
sets, or sets that cannot fit multipart overhead, are denied before any
storage and require a separately authorized durable transport design; this
is not general large-file intake. The offline transfer tool can create a
single private transport only after checking the original against its
separately obtained exact SHA-256 and verifying all received parts.

Native service admission is bulk.stage_partition, not a loop of independent
store requests: independent current STORE_PARTITION over ordered hashes and
lineage digest, each SCAN_STAGE and STORE grant, scan of exact ZIP/member
bytes, retained actor/session/MFA/OPEN/grant/scanner/receipt pins, one
transaction and existing advisory lock. All new parts commit together or
none do. Exact same-uploader all-present replay is idempotent; mixed
preexisting/new sets are rejected. A later response-time revocation suppresses
the complete receipt but does not erase an already committed immutable set.

The private receipt shows only the partition lineage hash, parent hash
explicitly attributed to the producer and each admitted part receipt. Native
parent_bytes_verified stays false; offline transfer matching is not server
proof of the parent, independent source lineage/rights, historical identity,
scientific approval or publication. No parent ledger, Case, AnswerRevision,
approval, source rights, raw file download or publication is created.

### Exact selected-record observation workflow (synthetic review gate)

A staff member granted only READ_RECORD may now select that same record's
observation history from its projected stable ID and SHA-256. The actions
`read_selected_history` and `append_selected_review` accept the namespace,
source row ID and record digest, not parent pins, and use the same current
store, scan and exact independent review authority as the existing full-pin
actions. The parent is resolved internally. A history or append response
provides only the selected observation chain, with kind/finding, sequence
and digest; it excludes parent/actor identifiers and other records. A form
for the next observation carries the last visible predecessor digest; stale
submissions fail and the uploader still cannot review the imported record.
No scientific approval or publication transition is implied.

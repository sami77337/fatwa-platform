# Public dataset release candidate manifest — synthetic verifier

**NOT_DEPLOYED / Gate B NOT_PASSED / Gates C,D,E HOLD / OWNER ACCEPTANCE HOLD.**

Owner 369, 372 / SPEC-U13-021 distinguishes a public dataset release (version,
date, scope, fields, provenance and distribution basis) from an existing
private export or a public read API. The source requirement also calls for
authorized licensing, correction and withdrawal history; copies distributed
outside the platform cannot be forcibly recalled.

Based on exact draft integration head
`68ad7407a5609571fc95bbdccb09bcbad70887d3`, inspected:
- `apps/material_api/README.md`: current GET/HEAD material metadata and
  downloadable versions, not a public dataset distribution grant.
- `apps/selected_exports/README.md` and `serialization.py`: independently
  authorized private selection, export and ZIP integrity, not a public dataset.
- `apps/source_rights/services.py`: READ/CITE/RELATE/PREVIEW_METADATA
  represent separate uses, not authorization to redistribute original files.
- Pinned original SPEC-U13-021 in
  `docs/product/v12_scope_evidence/specifications.json` (acceptance HOLD).

An earlier external proposal was reported on a separate device, but its bytes
were not available to this isolated implementation. No claim of reading or
implementing that external proposal is made.

## Executable scope

The standalone verifier is off unless both `enabled=True` and
`synthetic=True` are passed explicitly. It creates no release, export,
publication, signed grant, HTTP response, user or source-rights row. No live
data, private files, provider credentials, network, or archive extraction.

The manifest is canonical UTF-8 JSON with one exact versioned schema:
- Synthetic opaque dataset identity and sequential release version; declared
  release date and exact previous manifest identity.
- Synthetic bounded scope description, explicit ordered unique field aliases,
  license identity and exact license terms SHA-256 (not a license invented or
  attributed by the verifier).
- Ordered items, each with exact source identity, immutable source version
  number and source digest, and explicit ordered file paths. A repeated
  `(source_id, source_version)` pair must retain the same source digest; disjoint
  files may derive from one source version and separate source versions retain
  their own exact pins and current redistribution review. The file digest pins
  are not substitutes for the source version digest.
- Ordered unique safe paths, exact sizes and SHA-256s. Every file is owned by
  exactly one declared item and every item lists its actual file scope.

Bounds: 20 items / 40 files / 8 MiB total / 128 KiB manifest. This validator
accepts bytes in memory, not filesystem paths or ZIP members. It checks bytes
and the declared field-scope metadata; it is not a parser or privacy redactor
of arbitrary file payloads. Data format schemas and content/privacy validation
remain required before any actual public release.

The release review must be an independent currently authorized human decision
bound to the **exact manifest digest**, dataset, version, distinct author and
reviewer, review revision and expiry. Each item must independently have a
current exact source version/public availability plus explicit redistribution
of metadata and precisely identified file pins, exact license identity/terms,
current revision and expiry. Current publication, download, public API access,
READ, CITE and EXPORT cannot substitute for that record. Prior release
approval/redistribution does not carry to a changed manifest/version.

The server-owned authority snapshots must expose a shared current projection
epoch covering identity/review revocation, exact source and rights pins,
licensing, expiry and all item checks. First and final read equality plus final
epoch catches late or cross-callback changes if the authority implements its
contract. The verifier's `now` argument must be a side-effect-free authoritative clock
callback returning integer epoch seconds; precomputed timestamps are rejected.
The clock is sampled initially and again after all policy callbacks and the
final byte-mapping check. A regressing clock or review/item deadline reached by
the final check denies the receipt even if the durable policy revision did not
change. The caller must retain the transaction/lock and recheck current expiry
through any future serialization/persistence: static epoch values, external
unversioned providers, or caller assertions are not eligible real adapters.
A pure test epoch and simulated clock are not production authority evidence.

For version 2+, the verifier requires the exact immediately previous retained
manifest identity for the same dataset and a non-regressing date. The trusted
current predecessor must come from a protected persistent head: a freely
constructed or stale Python object is not durable historical proof. The
verification receipt carries only identity, version/date and bounded counts,
and `published` is always false. It cannot grant source access or publication.

## Remaining work

A real implementation must add independent human registration/approval and
release rights review against actual canonical public source versions and
payload schemas; immutable release/correction/withdrawal history; atomic
version/head CAS, source and grant snapshot transactions, private staging and
durable release receipts; bounded safe packaging, no-secret/content checks,
release/revocation/download behavior, and PostgreSQL/native/restore tests.
The existing source-rights service only defines READ, CITE, RELATE and
PREVIEW_METADATA; none grants redistribution. A public availability pin,
owner-authorized exact license terms and explicit metadata/file redistribution
grants must be supplied by independent accountable authorities before binding
a persistent head to any real release. Creating a test-only grant database
would not satisfy this dependency. No license/source rights, public sharing,
release decision or recall promise is inferred. This verifier confers **no owner-row acceptance credit**.

Pure tests:
```sh
python -m unittest -v tests.public_dataset_release.test_verifier
```
Tests exercise only synthetic objects and byte mappings, not Django, PostgreSQL,
native UI, publication, external source rights, or encrypted recovery.

## Read-only transition inspection (synthetic-only; default-off)

`inspect_transition(...)` adds bounded correction-candidate diagnostics
without changing the existing verifier API. It requires explicit synthetic
admission and the same independent current release-review and per-item
redistribution grants as `verify`. There is no redistribution grant inferred
from private export or public READ. The extra server-owned
`previous_current()` callback supplies an independently pinned current
historical `Verification`, or None for an initial version; its changes
must be covered by the same atomic projection epoch. For version two or
later, caller-supplied previous manifest bytes and its complete bounded file
mapping must match every field/count/identity of that receipt. These bytes
are not retrieved, published or returned by inspection.

A shared exact source ID and immutable version must have the same source
digest in the immediate predecessor and candidate. The inspection reports
only aggregate additions/removals/retention for source versions, additions/
removals/changes for item identities and file paths, field-count changes,
whether the license pin changed, and the ordinary candidate verification
receipt. It returns no source IDs, file paths, source digests, text, file
contents, grants, ZIP or public link. A file path unchanged in byte identity
may still have a different item owner; the separate item delta reflects
that difference. A removed item is an omission from the proposed next
scope, not a verified withdrawal decision or recall promise.

The predecessor callback is repeated after every candidate authority
callback and before the final shared epoch. Both caller-supplied byte
mappings are compared against their exact snapshots after that epoch,
before the final authoritative clock and once more after it, without any
additional callbacks (the clock must still be side-effect-free). A stale head, changed byte mapping,
review/rights withdrawal, or expired grant discards the whole inspection.
The historical source-digest check covers only the immediately previous
manifest; a persistent all-history immutable source registry is still
required to detect a source removed in an earlier release and later
reintroduced with a contradictory pin. No history is stored here.

The `previous_release_authenticated` and `published` properties always
return false. A supplied synthetic receipt is NOT proof of a durable
historical release or current production predecessor. An actual approved
payload schema, independent source-specific redistribution license and
review, persistent head/correction/withdrawal history and native/restore
evidence remain HOLD. This adds no owner-row acceptance credit.

# Written fatwa three-file preview (development only)

The owner will supply three original files: a YouTube time index, a scientific-reference file, and an edited numbered Word document. This scoped, offline adapter reads one observed Word layout: a numbered header linked to a YouTube recording, Heading1 title, سؤال question, جواب answer paragraphs. Exact original file and paragraph digests, paragraph indexes, link anchors and literal quote candidates are preserved. It does not fetch links, assert source accuracy or compare a recording to the edited text. Invalid or unrecognized body structures (including tracked changes and tables) fail closed; not a generic DOCX parser.

The supplied edited text is not an independently verified verbatim transcript, and external citations from the file are unverified. A future two-file adapter must bind their actual bytes and precise source locators to the internal normalized sidecar rows. `reconcile` validates exact IDs, recording identity and seconds, and the literal answer span of each supplied source reference. It flags missing citations; does not create source rights, roles, approval, or publication. Its file hash and row locators are caller assertions until the actual sidecar parsers bind them to source bytes. It never compares or overwrites existing canonical AnswerRevision, CaseDecision, or PublicationEdition objects.

## Tests

```
python -m unittest -v tools.written_fatwa_preview.test_archive_word tools.written_fatwa_preview.test_three_way
```

All checked-in fixtures are neutral synthetic examples. No owner document, source URLs, fatwa text, real account data or private preview result is committed. The actual observed sample layout passed an independent local paragraph/link equality check; it is held privately and not a product-native import or scientific acceptance. The second and third file formats have not yet been supplied, so the internal normalized contract is not an accepted external format.

Next: bind actual three-file input/source receipts, validate every source version/right, keep the Sheikh's authorship assertion separate from actual uploader/editor identity, obtain exact human scholarly/meaning and publication decisions through the existing canonical workflows. No URL is resolved as evidence by its existence alone.

**NOT_DEPLOYED / GATES_HOLD.**

## Media-aware normalized bundle (v1)
The owner clarified that fixed Word parsing is not required; ChatGPT can normalize the three inputs and include question/answer images as ordered blocks. The new preferred **development preview** is a ZIP with `manifest.json`, `assets/` and optional `sources/`. See [the Arabic producer instructions](PRODUCER_AR.md) for the precise input contract and example. The prior Word/three-way adapter remains isolated and optional.

```
python -m tools.written_fatwa_preview.bundle path/to/batch.zip
python -m unittest -v tools.written_fatwa_preview.test_bundle tools.written_fatwa_preview.test_archive_word tools.written_fatwa_preview.test_three_way
```

The preview computes exact package, manifest, source and image SHA-256 internally, preserves supplied text/ordered placements, verifies static PNG/JPEG decoding and structure, rejects conflicting/unsafe ZIP members, unknown IDs, exact anchor mismatches and unexpected authority claims. Missing references, image descriptions, source mappings, timestamps and unanchored citations remain review issues, not fabricated evidence. The CLI prints only counts, receipt and issue codes. Pillow is already pinned in the project's requirements.

No raw owner material is checked in. A neutral fixture includes identical original filenames for distinct images and reuses one image in several blocks. Original source documents are inert receipts: not parsed by this validator; locator and normalized content remain producer assertions until a real comparison takes place. Raster decoding is not publication clearance or malware scanning; never serve untrusted originals directly, and perform protected storage, content sanitization/privacy, source rights and human review before publication. No Django storage, authentication or canonical state transitions are introduced here.


## Independently verify a received partition

Retain the original parent ZIP separately, obtain its SHA-256 independently from
the authorized producer, and retain the ordered native parts and lineage JSON
without reserializing them. The offline verifier checks the actual parent bytes,
all declared source/image bytes, exact ordered normalized records and supplied
lineage against the transferred part bytes. It rejects omitted or reordered
records, changed source/images and even internally consistent forged lineage.
The output contains digests and counts only, not original content or URLs.

```sh
python -m tools.written_fatwa_preview.transfer \
  --parent original.zip --parent-sha256 <independently-pinned-sha256> \
  --lineage lineage.json part-0001.zip part-0002.zip
```

A success means the exact parts reconstruct the supplied pinned parent content.
It is not proof of the external origin, scientific accuracy, source rights, malware
clearance, or native admission. Do not obtain the expected parent digest from the
received lineage itself. Without the optional carrier output below, this command does not alter or
store the files; all native scan and authority requirements remain independent. The native bulk service
still treats unverified parent lineage as producer-asserted and is not changed by
this offline check.


### Optional native single-file carrier for a small supplied part set

After obtaining the independent original parent SHA-256, the same offline
verification command can additionally create a private carrier:

    python -m tools.written_fatwa_preview.transfer --parent original.zip \
      --parent-sha256 EXPECTED_SHA256 --lineage lineage.json \
      --native-transport set.fatwa-parts part-0001.zip part-0002.zip

The file is created exclusively (no overwrite), with owner read/write
permissions where supported; the report gives its SHA-256 and byte length,
without printing its contents. It is a compact, uncompressed, canonical
lineage header and the exact ordered ZIP bytes and must fit 250000 bytes.
A set that does not fit requires a different authorized transport; do not
split the set into separate admission actions or relax HTTP bounds. The
private optional native operational store form still requires actual MFA,
session, explicit exact aggregate/part grants and a fresh independent scan
of every part. It treats the parent as producer-asserted even after this
offline comparison; no scientific approval, source rights or publication.

## Prepare a new exact parent partition (operator CLI)

For a complete normalized ZIP, obtain its expected SHA-256 independently and
keep the original unchanged. The producer no longer needs a Python console or
manually constructed parts and lineage:

    python -m tools.written_fatwa_preview.prepare_partition --parent original.zip \
      --parent-sha256 EXPECTED_SHA256 --output-dir prepared-batch

The command creates a new private directory (never overwrite): consecutive
`part-0001.zip`, `part-0002.zip`, ...; exact `lineage.json`; and `receipt.json`
published atomically only when the complete local preparation succeeds. Each
completed file is flushed, then linked into its final name without overwrite
(on filesystems supporting same-directory hard links; otherwise preparation
rejects). Use a private destination with owner-only access. It also writes
`set.fatwa-parts` if the full set fits the already bounded native envelope.
Each source/image member stays byte-identical, records remain consecutive and
ordered, and the independent transfer verifier rechecks the retained parent.
The parent itself is not copied, modified or admitted to the server.

- Exit 0 / `READY_REQUIRES_NATIVE_SCAN_AND_REVIEW`: the exact carrier can be
  submitted to the existing private native whole-set form by a currently
  authorized staff reviewer. Use the carrier hash from the receipt.
- Exit 3 / `BLOCKED_TRANSPORT_LIMIT`: the full verified offline part set is
  preserved, but no native carrier is emitted. Do not submit the parts separately
  or increase a scan or HTTP limit. A reviewed durable transport is still needed.
- Exit 2: rejected parent, unsplittable record/asset, existing destination or
  write failure. Never use a directory without a valid completion receipt; any
interrupted set must be reverified against the retained parent and exact parts.

No transfer or storage call, scanner clearance, scientific/source-rights
approval or publication occurs. The native service still independently checks
all configured bounds and scans and keeps the parent producer-asserted.

## Bind a scientific reference companion (offline only)

Ask the source-preparation assistant for a **UTF-8 JSON** file in this exact
schema. The optional Word companion is for human review; do not treat a Word
copy or a claim of verification as a parsed fact or scholarly approval.

```json
{
  "schema": "written-fatwa-scientific-companion.v1",
  "fatwas": [
    {
      "fatwa_id": "000001",
      "references": [
        {
          "id": "R000001-1",
          "quote": "exact literal excerpt from the fatwa",
          "source_name": "Source work and edition",
          "source_locator": "volume 1, page 25",
          "url": "https://example.org/page",
          "source_excerpt": "Supplied excerpt from the reference work",
          "verification_status": "verified"
        }
      ]
    }
  ]
}
```

- Keep `fatwa_id` precisely as the original string, including leading zeros;
  never re-number it. Use a unique reference `id` throughout the companion,
  distinct from existing citation IDs. Multiple references in one fatwa are fine.
- `quote` is only the literal excerpt of the original fatwa, not the quote taken
  from the external source. Use null for a genuinely general reference; it stays
  unanchored. Do not normalize spelling, spacing, diacritics or punctuation.
- `source_name` is required; `source_locator`, `url` (HTTPS only) and
  `source_excerpt` can be null when missing. `verification_status` is a bounded
  supplied label retained inside the exact JSON; it **never** establishes approval.
- Do not add fields claiming authority, approval, rights, publication or an
  external source ID. Duplicate IDs, unknown fatwas, malformed data and
  mismatched input digests reject the entire merge.

Obtain both independent SHA-256 pins; keep both inputs unchanged and operate
in a private directory:

    python -m tools.written_fatwa_preview.scientific_companion \
      --parent original.zip --parent-sha256 PARENT_SHA256 \
      --companion scientific-references.json --companion-sha256 COMPANION_SHA256 \
      --output-dir merged-review

The new ZIP keeps all original question/answer/image/recording blocks and all
other source member bytes. It adds the exact companion file as a separate
`SCIENTIFIC_REFERENCES` source and uses the exact JSON Pointer into that file
for each reference. Only a unique literal match in an existing text block
becomes a Unicode-range citation. Repeated or absent excerpts remain in the
original companion, with their IDs and reason in `review.json`; they create
no span or citation. Existing citations remain unchanged; all new citations are
`SUPPLIED_UNVERIFIED`, even if the producer said verified. The merged batch ID
is a new deterministic identity, not an overwrite of the original.

`merged.zip`, `review.json` and final `receipt.json` are completed and flushed
before each final filename is linked atomically into a new private directory
(no overwrite); the receipt is published last. Never use an interrupted set
without a valid completion receipt. The receipt binds input/output hashes and review
metadata. Exit 0 means structural merge only; exit 2 means rejection. The
receipt gives the new SHA-256 for `prepare_partition`; its existing native
carrier limits, independent scanner/grants and human review still apply. No
external source is fetched, no historical authorship/canonical case is created,
and no scientific/source-rights or publication decision is inferred.

## Bind the independent YouTube timestamp index (offline only)

The source-preparation assistant should supply an exact **UTF-8 JSON** file
with the existing fatwa IDs as strings and explicit timestamps in integer
seconds. The video ID and the `t` in the HTTPS YouTube link must agree:

```json
{
  "schema": "written-fatwa-youtube-index.v1",
  "recordings": [
    {"fatwa_id":"000001", "video_id":"abcdefghijk", "start_seconds":12,
     "end_seconds":27, "url":"https://www.youtube.com/watch?v=abcdefghijk&t=12s"}
  ]
}
```

`end_seconds` may be null only when the true end is not supplied; that row
is held for review, not guessed. Never derive an end from the next fatwa in a
list. Preserve leading zeros in IDs; duplicate IDs, malformed schema or unsafe
URLs reject the whole index. Unknown/missing fatwa IDs, missing original
recording, conflicting start/video, ambiguous URL timing, invalid/missing range
or an existing index pin are recorded for review without changing the original
recording. No recording is introduced merely because the index proposes it.

Obtain independent SHA-256 pins for the existing normalized parent (including
any prior scientific companion) and exact index file:

    python -m tools.written_fatwa_preview.youtube_index \
      --parent original.zip --parent-sha256 PARENT_SHA256 \
      --index youtube-index.json --index-sha256 INDEX_SHA256 \
      --output-dir indexed-review

The new private directory contains `merged.zip`, `matches.json`, `review.json`
and the last-published `receipt.json`. Never overwrite: each final file is
flushed before atomic exclusive publication. Keep the previous parent and
exact index separately. Every matched row keeps the original recording URL
and changes only its locator to the exact JSON Pointer into the new independent
`YOUTUBE_INDEX` bytes; the prior recording source locator remains in the private
match metadata and unchanged original parent. All original question, answer,
image, citation, scientific-companion and other source member bytes remain
unchanged. The new package is a distinct deterministic batch.

The normalized v1 recording only stores URL/start and one source locator. The
exact supplied end time is retained in the independent index and private match
receipt, **not** a verified native segment or automatically transferred end-time
binding. All recordings remain `SUPPLIED_UNVERIFIED`. Exit 0 means structural
merge/review, not successful reconciliation of every row; exit 2 means reject.
The receipt lists matched/unresolved counts and exact hashes; use the new
merged ZIP pin with `prepare_partition` for its bounded independent carrier.
No video is fetched, no source-use grant or scientific approval is inferred,
and no historical Case, answer, publication or external delivery is created.

## One-command preparation of the three independently supplied inputs

For the complete producer workflow use the reviewed normalized parent ZIP
(edited-fatwa original remains an unchanged `EDITED_FATWAS` member), the
strict scientific companion JSON, and the strict YouTube index JSON. Obtain
all three independent SHA-256 values before preparing anything:

    python -m tools.written_fatwa_preview.prepare_three_source \
      --parent original.zip --parent-sha256 PARENT_SHA256 \
      --scientific scientific-references.json --scientific-sha256 SCIENTIFIC_SHA256 \
      --index youtube-index.json --index-sha256 INDEX_SHA256 \
      --output-dir complete-review

This is not a generic DOCX/XLSX/PDF parser. Normalize the edited document into
its exact ordered paragraph/image blocks using the reviewed v1 bundle contract
above. Keep the original edited file, complete parent, independent companion
JSONs and their independently obtained pins. A human-readable Word reference
file may accompany the JSON, but is not silently imported as structured proof.

The orchestrator runs the existing scientific merge, then the existing YouTube
index merge, then the existing partition/transfer verifier. It independently
checks original record order, question/answer blocks, images, source member
bytes, existing citations, original recording URL/video/start, and both
companion byte identities. It adds no verified end time, permission, citation or
new canonical record beyond what the individual reviewed adapters allow.

The new private directory contains only the final `merged.zip`, per-stage
receipts/review lists (`scientific-receipt.json`, `scientific-review.json`,
`youtube-receipt.json`, `youtube-matches.json`, `youtube-review.json`), exact
ordered part ZIPs/`lineage.json`/`partition-receipt.json`, and the native
`set.fatwa-parts` if it fits the existing cap. The final `receipt.json` records
all input hashes, scientific intermediate ZIP and manifest hashes, final ZIP and
lineage hashes, per-stage counts, artifact hashes and review-only status. The
intermediate ZIP is not duplicated; re-run the scientific adapter using the
retained exact original and scientific companion (same source filename) to
reproduce its hash. See PRODUCER_THREE_AR.md for a copy-ready Arabic producer prompt. Keep
all files private. Completed filenames are linked exclusively; the final receipt
is published last. Do not use an interrupted set without verifying its complete
receipt and referenced artifact hashes.

Exit 0: complete prepared carrier, still requires independent authorization,
scanning and human review. Exit 3: valid complete offline partition set above
transport cap; carrier absent, never submit independent parts or increase limits.
Exit 2: rejected input, conflicting duplicate/invalid data, unsplittable record,
existing output or I/O failure; no usable output set. A successful preparation
can have unresolved citations/index rows; inspect both review lists. No scientific
approval, source rights, scanner clearance, external call, production admission
or publication is implied.

### Operator diagnostics and safety

Exit 2 retains the generic rejection status and adds fixed metadata fields
`failure_phase` and `failure_code`. The operator can distinguish input read /
SHA-256 pin / malformed parent / scientific or index contract / native resource
bound / preservation or transfer / output collision and I/O errors. For
example, `scientific_pin / input_pin_or_size_mismatch` requests rechecking the
scientific file's independently obtained hash; `scientific_merge /
unknown_or_duplicate_companion_fatwa` requests checking exact IDs; `partition /
native_member_bytes` identifies an unsplittable member, not an authorization to
raise limits; `output / output_exists_or_conflict` requests a new directory.
No exception message, path, URL, record ID, quotation or source text is printed.
No change to exit 0/3, valid archive bytes, native bounds, or grants. See
OPERATOR_THREE_AR.md for the short Arabic checklist.

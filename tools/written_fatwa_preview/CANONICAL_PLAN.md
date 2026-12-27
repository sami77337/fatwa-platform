# Historical fatwa canonical feasibility plan (synthetic only)

The existing preview preserves a producer's edited fatwa, source and image
blocks. This additional pure preflight asks whether a selected exact record
could fit the current scalar canonical Case/AnswerRevision text contract
without dropping a block or guessing a separator.

The native source-case service is for requester-origin messages and creates
requester capabilities through website intake. The material importer applies
independently reviewed plans to library materials, not Cases. The canonical
save-answer service attributes a revision to the current authorized staff
actor. None constitutes authorization to migrate historical Sheikh answers;
technical/editorial archive review is not scholarly acceptance.

`build_plan` accepts a caller-supplied synthetic ZIP, explicit namespace and
producer batch ID, exact package SHA-256, and 1–20 ordered unique selected
`{"source_row_id": ..., "record_sha256": ...}` pins. The normalized row digest
uses the existing archive index contract. It validates bounded envelope,
expanded members and decoded pixels. The logical key derives from namespace
and source-row ID; this is not a database ID or intake source-event ID. The
exact package/manifest/row digests separately bind the selected content.

Each selected row preserves the unchanged original ordered question/answer
blocks, citations, recording, relevant exact source metadata and asset
identities/digests. A single meaningful text block per question/answer may
produce the exact scalar candidate within the existing 16000-character
canonical limit. Image/mixed/multiple-block and missing-edited-source rows
are explicitly held, never flattened. The scalar candidate is labelled
`TEXT_FIT_ONLY`, not import-ready. Historical answer text remains distinct
from a current staff-authored revision. No historical author, staff author,
requester identity, Case, AnswerRevision, CaseDecision, or publication is
fabricated. The plan carries separate unestablished rights, current access,
scan, independent review, historical authorship, and scholarly gates.

`validate_plan(plan, **same_request)` rederives the entire plan and refuses
any modifications, including forged approval flags or changed source bytes.
A digest is consistency evidence only, not proof of source authenticity,
permission, or a scanner verdict. The plan does not access the archive DB,
check current permissions, persist, expose an HTTP route, or permit execution.
A real historical import requires a separately authorized durable origin,
authorship, rights and independent review contract.

Tests: `python -m unittest tools.written_fatwa_preview.test_canonical_plan -v`.

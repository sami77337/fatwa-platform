# Owner gold intake preflight (offline)

Current real specialist gold is not provided or approved. This tool is only
an exact-artifact preflight and binary-relevance metric calculator, separate
from the existing synthetic native canonical FTS review and semantic ranker.
No database, model, network access, source bytes, user query content, or
production configuration is needed. Do not treat fixture passes as human gold.

Supply three bounded UTF-8 JSON files (max 2 MiB each) and their independently
recorded expected SHA-256 hashes. Duplicate keys, changed artifacts, unknown
fields, incomplete or missing labels, unrecognized IDs, and mixed provenance
are rejected. No raw text is accepted. The trusted export process should
calculate query hashes on exact UTF-8 query bytes and pin each actual source
version using its canonical source-pin digest. Verify rights and identity
separately before creating any real export.

- Manifest: schema `human-gold-manifest-v1`; documents list of unique
  `document_id`, `generation_id` (canonical UUIDs), `source_pin_sha256`;
  queries list of `id`, `query_sha256`. Maximum 160 documents, 64 queries.
- Gold: schema `human-gold-judgements-v1`; exact `manifest_sha256`;
  exact provenance assertion `SYNTHETIC_FIXTURE` or
  `OWNER_PROVIDED_HUMAN_JUDGEMENTS`; distinct opaque `author_ref` and
  `reviewer_ref`; judgements list of `id`, `query_sha256`, and `labels`
  mapping **every manifest document ID** to RELEVANT or NOT_RELEVANT.
  Partial judgements cannot be scored. The tool does not authenticate the
  supplied author, reviewer, or provenance labels.
- Rank run: schema `human-gold-ranked-run-v1`; exact `manifest_sha256`,
  `model_sha256`, `index_sha256`; rankings for exactly each query, with
  its `id`, `query_sha256`, and ordered `document_ids` (0–20 distinct
  eligible IDs). The rank-run hash pins the submitted artifact, not a
  verified execution of its claimed model/index.

```sh
python -m tools.dev.human_gold_intake \
  --manifest manifest.json --manifest-sha256 <recorded-sha256> \
  --gold gold.json --gold-sha256 <recorded-sha256> \
  --run ranked.json --run-sha256 <recorded-sha256> \
  --provenance OWNER_PROVIDED_HUMAN_JUDGEMENTS
```

Returns aggregate precision@5 (fixed denominator five), recall@5, MRR@5,
binary nDCG@5 on positive queries; at least one positive is required.
Counts of queries with no RELEVANT document and empty candidates are
reported separately; an empty candidate set is not a model abstention or
proof of a no-answer decision beyond this exact eligible pool. No thresholds,
engineering acceptance or promotion are inferred. Output always sets
human_provenance_verified, scientific_acceptance, source_rights_verified and
promotion_performed to false. No individual query or document is emitted.

Dependency-free synthetic tests:
`python -m unittest tools.dev.test_human_gold_intake`.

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

## Offline execution of the exact frozen eligible pool

For a later authorized internal run (not a live search endpoint),
`tools.dev.human_gold_replay.execute(...)` can produce the ranked run directly
using the existing concrete, provisioned `PinnedVectorRanker`. This closes
the gap between the manifest and what a separately supplied model actually
ranks. Before any encoder call, it checks the complete binary judgments
against both externally pinned manifest and gold bytes, all exact UTF-8
query bytes against their manifest SHA-256 hashes, and all document UUID,
generation UUID and source-pin SHA tuples against the exact, pinned source
manifest used by the loaded ranker. The ordinary retriever may omit
unavailable/stale handles; a fixed evaluation pool may not, even if that
document might rank below the top 20.

The trusted caller passes the independently reviewed `RankerPin`, exact
source manifest bytes, the already loaded concrete offline ranker, the
manifest and gold bytes plus both pinned digests and expected provenance,
and a mapping `query_bytes` of exact query IDs to UTF-8 bytes (at most
120 characters per query). No filesystem, database, network, model download,
authorization, source-text lookup or persistence is performed here. All
requests are prepared before the first rank call. The exact model/index
pin and validity are rechecked for the whole batch, and any invalid or
incomplete result denies the entire returned artifact. Rankings use only
the eligible pool and do not consult relevance labels.

The returned `human-gold-ranked-run-v2` byte artifact adds
`gold_sha256` and `source_manifest_sha256`. Independently retain its exact
SHA-256 and score it using the preflight command above. The evaluator
rejects a v2 artifact scored against replaced gold, even if the replacement
is rehashed and internally well-formed. Existing v1 artifacts still support
the old structural-only evaluation, reported with `gold_hash_bound=false`.
Neither v1 nor v2 authenticates execution, rights, reviewer identity,
qualifications, chronology, scientific correctness, corpus completeness,
or source-manifest origin simply because these hashes match. A complete
ranked run is not abstention, model promotion, owner acceptance, or release.

No owner gold or private text was used. Tests use the existing fabricated
3-axis offline encoder, and must not be treated as learned model metrics:

```sh
python -m unittest tools.dev.test_human_gold_intake \
  tools.dev.test_human_gold_replay \
  apps.canonical_search.test_local_semantic_ranker \
  apps.canonical_search.test_semantic_contract
```

Required before real execution: separately authorized exact corpus/source
versions and embedding index, actual independently qualified human judgments
frozen before result disclosure with retained evidence of disagreements and
reviewer identity, independent run reviewer, approved evaluation thresholds,
and the actual provisioned offline encoder/model/index/profile. None is
inferred or created by this utility. The native service, production defaults
and rights checks are unchanged.

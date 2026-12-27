# Offline exact-handle vector ranker

**NOT_DEPLOYED / GATES_HOLD.** This implements a concrete, bounded, in-memory
cosine retriever behind the existing default-off `LocalRanker` interface.
It is not a concrete production language model, model installer, index builder,
corpus loader, global ANN, semantic-search endpoint, relevance evaluation, or
human-approved answer service. No configuration, HTTP route, migration, native
search policy, or existing lexical mode is changed.

## Provisioning contract

A trusted local provisioning step calls
`PinnedVectorRanker.load(expected_pin=..., model_artifact=...,
index_artifact=..., source_manifest_artifact=..., encoder_type=...)`.
The three inputs must be local immutable bytes, not a URL, path or ORM resource.
The expected `RankerPin` is independently supplied by the operator; its
model ID, three exact-byte SHA-256 digests, and UTC expiry must be validated
against the independently approved artifacts, not just calculated from arbitrary
untrusted data. This code checks the bytes against those pins before parsing or
invoking the query encoder. It cannot establish source-use rights, authenticity
of a freely supplied pin, or relevance quality.

### Strict versioned JSON artifact schemas

The source manifest lists exact handle tuples:

    {"schema":"semantic-source-manifest-v1","entries":[
        {"document_id":"<canonical UUID>","generation_id":"<canonical UUID>",
         "source_pin_sha256":"<64 lowercase hex>"}
    ]}

The vector artifact binds the manifest and verified model plus independently
versioned query-embedding generation. Its rows contain exactly the manifest
handles, with one normalized vector per document:

    {"schema":"semantic-vector-index-v1",
     "model_id":"<exact RankerPin model ID>","model_sha256":"<model bytes SHA-256>",
     "encoder_generation_sha256":"<exact embedding profile SHA-256>",
     "source_manifest_sha256":"<manifest bytes SHA-256>","dimension":3,
     "rows":[{"document_id":"<canonical UUID>","generation_id":"<canonical UUID>",
              "source_pin_sha256":"<64 lowercase hex>","vector":[1,0,0]}]}

Both are exact SHA-pinned UTF-8 JSON with no duplicate object keys, unknown
fields, invalid IDs, NaN/infinity, repeated document IDs, missing or extra
manifest rows. The index requires dimension 1–1024; vectors and query
embeddings must be finite numeric (not booleans), exact dimension and squared
norm within 1e-5 of 1. Bounded rounding drift is normalized equally on both
sides. Artifacts are limited to 512 MiB model bytes, 32 MiB vector-index JSON,
2 MiB source-manifest JSON, and 4096 manifest/vector rows. Both row and byte
limits apply. The index is immutable in memory and is not scanned at query time.
The limits are development guardrails, not production latency/memory evidence.
The previously evaluated E5-base artifact exceeds this model size limit; no
E5-small or E5-base binary was loaded, tested or activated in this change.

### Query encoder seam

A trusted `LocalQueryEncoder` factory receives the already hash-verified model
bytes and exact `EncoderPin(model_id, model_sha256, generation_sha256,
dimension)`. It must validate and bind the actual executable local model,
tokenizer, query preprocessing, and preprocessing generation to these pins.
Its projection must reflect that loaded generation, and query embedding must
return a finite normalized vector. A change of model/profile, unavailable
encoder, malformed embedding or expiration fails closed. As with the existing
native trusted adapter contract, this is not an OS sandbox or proof that arbitrary
installed Python code honors the interface. No network adapter, model retrieval,
source-text fetch, telemetry or persistence is implemented or authorized.

## Ranking

The native service first computes its currently authorized handles and exact
generation/source pins. The local ranker checks the request's exact
model/index/manifest/expiry pin and canonical request, then performs dictionary
lookups **only for explicitly requested exact handle tuples**. Unknown or stale
generation/source pins are omitted. It does not inspect or search unrequested
vectors, even if they happen to share a nearest similarity. If no indexed handle
matches, it returns an empty unjudged candidate tuple without embedding the query.
For at most 160 matched request handles it computes unit-vector dot products
(cosine), sorts descending with exact score ties broken by document UUID ascending,
and returns at most the explicitly requested 20 IDs. No scores, source text,
citations, answer, relevance judgement or access decision leave the ranker.
The model/profile validity and expiry are checked again after embedding/ranking,
then the existing native authorization scope still rechecks its independent
rights/current-state snapshots before returning and source open reauthorizes.

## Verification and limits

Offline neutral fixtures use a deliberately artificial deterministic three-axis
query encoder, not a learned model or user-corpus relevance benchmark.

- `python -m unittest apps.canonical_search.test_local_semantic_ranker apps.canonical_search.test_semantic_contract`
  checks exact subset ranking/ties, lookup-only access, malformed/oversize inputs,
  index and manifest linkage, artifact byte tamper, unknown/stale pins, expiry,
  encoder generation rollovers, malformed/nonfinite embeddings and response binding.
- `python manage.py test apps.canonical_search.test_local_semantic_ranker_native --settings=apps.canonical_search.settings`
  composes the concrete ranker with the real PostgreSQL synthetic scope and exact
  source-open path. Use the existing campaign's owned database/environment.

Real model quality and artifact provenance, a lawful real-corpus embedding
index with exact native version lineage, independent human gold, calibration,
abstention/no-answer precision, cost/latency/resource evaluation, deployment and
owner acceptance remain explicitly open. Empty candidate output is not abstention
or a verified no-answer decision.

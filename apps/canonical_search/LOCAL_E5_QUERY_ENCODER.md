# Exact offline multilingual-E5-small query adapter

**NOT_DEPLOYED / GATES_HOLD / neutral synthetic evaluation only.** The adapter is
a concrete optional query encoder for the existing default-off
PinnedVectorRanker. No settings, native policy, HTTP routes, dependencies,
corpus, migration, model download or installation change is introduced.
There is no remote fallback, index generation for user data or answer generation.
The model weights and tokenizer remain local and are not committed.

## Pinned local artifacts and generation

The pre-existing, previously verified official model artifacts were re-read and
SHA-256 checked before running this adapter:

| Artifact | Exact bytes | SHA-256 |
|---|---:|---|
| intfloat/multilingual-e5-small model.onnx | 470268510 | ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665 |
| tokenizer.json | 17082730 | 0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39 |

Source model revision: 614241f622f53c4eeff9890bdc4f31cfecc418b3, previously
recorded in tools/dev/semantic_eval.py and the existing model experiment
documentation (declared MIT; not a legal rights determination).

Use the pre-provisioned, exact offline runtime: Python 3.13.15 was measured;
numpy 2.3.5, onnxruntime 1.23.2 and tokenizers 0.22.2 are checked by the
factory before import. CPUExecutionProvider only, 4 intra-op and 1 inter-op
threads, ORT_SEQUENTIAL, deterministic compute enabled. Exact tokenizer bytes
are required; right truncate to 512 tokens and pad ID 1, right padding and
zero token-type IDs. The query gets exactly "query: " prefixed; the private
passage helper gets "passage: " only for synthetic fixture verification.
The ONNX last_hidden_state must match the 384-dimensional float32 sequence;
attention-mask mean pooling plus L2 normalization yields a finite unit
vector. The adapter checks these live session/provider/tokenizer settings again
before and after inference. No model/vector/query text is logged or persisted.

Generation SHA-256:
50ae1d3a2e0f4af6b804a0567c13787e70ebbb54296edb1f954ee319d1572ba4.
It binds the exact two artifact hashes, source revision, runtime package pins,
tokenizer/preprocess/output configuration, CPU and deterministic execution
profile. Any future change to executed preprocessing semantics must create a
new version/profile, rebuild corresponding embeddings and be evaluated anew.

## Optional provisioning seam

Use local byte artifacts only, not network URLs:

    from apps.canonical_search.local_e5_query_encoder import configured_encoder, encoder_pin

    encoder_type = configured_encoder(verified_local_tokenizer_bytes)
    exact_embedding_pin = encoder_pin()

Pass encoder_type to PinnedVectorRanker.load with the independently approved
RankerPin, exact local model bytes, source manifest and vector index bytes.
The vector index must have the same model ID/hash, encoder generation SHA and
dimension. The loader remains the existing default-off trust boundary and the
native scope still controls which exact source-pinned IDs may be ranked.
The query encoder itself is trusted local code, not an OS sandbox.
No runtime installation or artifact fetching occurs on import or load.

## Actual offline verification

The existing frozen 20-document/12-query neutral fixture SHA-256
52cd16ddacd197125ae546d16741316ba9683e02eae8c8a1a9c0a2a9c12718fa
was checked against the previously recorded receipt before inference. No
fixture labels or query/document bytes were changed, copied into the
repository, or taken from user corpus data. The concrete model and tokenizer
were loaded from their byte artifacts through the adapter, exposure to the
existing exact-handle ranker was tested, and normalized repeated embeddings,
input bounds and tokenizer generation drift were checked.

With artifact and fixture environment paths explicitly supplied, the combined
offline suite passes 23 tests (three new encoder tests and 20 existing ranker
and contract tests). Measured fixture: 9/10 Hit@1 and 10/10 Hit@5, matching
the earlier experiment; both no-answer controls still returned candidates.
There is no abstention, quality generalization, specialist gold, source rights,
production capacity or publication claim. The repeated fixture is a regression
demonstration, not new independent relevance evidence.

Run the pure tests without any artifact paths; the real test is skipped.
To rerun the optional real test with already present exact artifacts, set
FATWA_E5_TEST_ARTIFACTS to the authorized local directory containing model.onnx
and tokenizer.json, and FATWA_E5_TEST_NEUTRAL_FIXTURE to the previously frozen
synthetic fixture. Then run:

    python -m unittest apps.canonical_search.test_local_e5_query_encoder apps.canonical_search.test_local_semantic_ranker apps.canonical_search.test_semantic_contract

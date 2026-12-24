# Isolated Arabic dense-retrieval development experiment

**SYNTHETIC_ONLY / NOT_DEPLOYED / WHOLE-POINT ACCEPTANCE HOLD.** Owner 227 asks for
Vector/Semantic Search. `tools/dev/semantic_eval.py` is an explicit local experiment,
not an application endpoint, index, source pipeline, or replacement for canonical
FTS. It cannot download models, install dependencies, call an API, or publish.
Run only with fabricated neutral data; the fixture flag is a declaration, not a
classifier or authorization to send actual corpus data.

## Reproduction

- Prepare an isolated, already-provisioned Python environment. The measured
  runtime was Python 3.13.15, `onnxruntime==1.23.2`, `tokenizers==0.22.2`,
  `numpy==2.3.5` (official PyPI binary wheels and all transitive dependencies
  individually checked against registry size/SHA256 before offline hash-locked
  installation). No dependencies are installed by the runner.
- Supply the official, pinned `onnx/model.onnx` and `onnx/tokenizer.json` in a local
  artifact directory. The runner checks both exact sizes and SHA256 before loading.
  These are public model-card metadata, not a commercial-use/redistribution opinion:
  [E5-Small](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx)
  and [E5-Base](https://huggingface.co/intfloat/multilingual-e5-base/tree/d128750597153bb5987e10b1c3493a34e5a4502a/onnx),
  declared MIT; exact revisions, sizes and hashes are in `MODELS`. No weights,
  tokenizers, source data, model code, credentials or result vectors are committed.
- A UTF-8 JSON fixture has `synthetic_only: true`, `docs` mapping IDs to fabricated
  strings, and `queries` containing `id`, `text`, `gold` (one known answer or `[]`),
  `hard_negative` (known distractor IDs), `kind` (`lexical`, `paraphrase`, or
  `no_answer`), and optional `reason`. Freeze the exact bytes and SHA256 before
  model inference; never tune these labels after scores.
- Use explicit local paths and a new result filename outside the repository:

```text
python -m tools.dev.semantic_eval --synthetic-only --model small \
  --fixture <frozen-neutral-fixture.json> --fixture-sha256 <sha256> \
  --artifacts <local-model-directory> --output <new-report.json>
python -m unittest tests.dev.test_semantic_eval
```

`base` is the other exact model switch. CPU only, four threads, 512 token limit,
query:/passage: prefixes, attention-mask mean pooling and L2 normalization; compare
cosine ranking to a simple positive normalized-token overlap baseline (not real
PostgreSQL FTS). Fixed P@5 and returned-count P@5 are both present; Recall@5,
MRR@5, nDCG@5 and top-1/top-3 are reported over positives. Hard-negative passes
use only positives with designated hard negatives; the eligible denominator is explicit.
Query embedding latency measures tokenization and encoder/pooling/normalization only,
not cosine scoring/sorting, end-to-end FTS, or browser latency.
No-answer controls retain top candidates/scores separately, **not** as proven
abstention. The output retains complete ranks, runtime measurements and fixture
hash, refuses overwrite, and never selects a model or changes application behavior.

## Observations on the independent frozen neutral holdout

The independently authored 20-document, 12-query fixture (10 positives, two
no-answer controls) has SHA256
`52cd16ddacd197125ae546d16741316ba9683e02eae8c8a1a9c0a2a9c12718fa`.
The external local reports are not repository fixtures or official owner receipts.
The runner independently produced identical rankings and scores to that earlier
experiment on both models; metrics below are measured on this exact fixture, not
generalizable acceptance results.

| Metric | Token overlap | Small | Base |
|---|---:|---:|---:|
| Hit@1 | 6/10 | 9/10 | 8/10 |
| Recall@5 | .70 | 1.00 | 1.00 |
| MRR@5 | .65 | .95 | .90 |
| Hard negatives below gold | not compared here | 10/10 | 9/10 |
| Warm CPU query embedding median | not measured | ~9 ms | ~29 ms |
| Peak working set | not measured | ~1.18 GB | ~2.21 GB |

Base won the earlier six-document smoke (4/4 versus 2/4 top-1), demonstrating why
selection solely on the initial examples is unsound. Both holdout models return
ranked candidates for the two no-answer queries; no score threshold was calibrated.

The separately frozen *blind* top-five chat selections were exploratory, not part
of this runner: Sonnet 5.5 had 9/9 valid positive and 2/2 valid no-answer choices
(one invalid/truncated, conservative 11/12); Opus 5.5 had 3/3 valid positive and
2/2 valid no-answer choices (five invalid, two unknown interrupted, conservative
5/12). On their five common valid cases both were 5/5; the direct Small model was
3/3 on the common positives, with no calibrated abstention mechanism. Known
launcher list charges were $0.1156825 and $0.140428 respectively, including
invalid receipts, with two interrupted Opus charges unknown; dashboard charges
were not verified. No relative-model superiority or scientific acceptance follows.
The runner does not implement chat reranking or make any paid call.

Before proposing any application change, obtain a lawful independently judged
specialist corpus, compare the actual canonical FTS path, evaluate calibrated
no-answer detection on independent fixtures, assess deployment/source policy and
capture integrated evidence. No claim of whole-point 227 or 243 completion.

## DEV-ONLY: abstention calibration and blind top-five selections

A separate fabricated E5-Small calibration fixture (8 neutral documents, 16
queries: 8 positives and 8 near-domain missing-answer controls) was frozen before
inference, SHA256
`91462a82982ca2f8b82c64823487200c53117fcc12e78e41bae78e0ab3f76c3c`.
The preregistered rule was to accept only when top cosine similarity is strictly
greater than the maximum top score across calibration negatives. Calibration
selected `0.8761105927927448`; the rule was frozen before evaluation on the
distinct previously frozen 12-query holdout above. No holdout tuning occurred.

| Dataset / method | Correct positives | Correct NONE | False accepts (negative) | False rejects (positive) |
|---|---:|---:|---:|---:|
| New calibration / raw top-one Small | 8/8 | 0/8 | 8 | 0 |
| New calibration / threshold Small | 2/8 | 8/8 | 0 | 6 |
| Prior holdout / unchanged threshold Small | 5/10 | 2/2 | 0 | 5 |
| New calibration / blind Sonnet 5.5 | 8/8 | 8/8 | 0 | 0 |
| New calibration / blind Opus 5.5 | 8/8 | 8/8 | 0 | 0 |

All five rows had zero wrong positive selections. The threshold is too
conservative to propose for deployment: it rejected half of holdout positives.
On the new calibration fixture, separately frozen blind chat packets provided
each model exactly the five actual Small candidates sorted by identifier, not
rank, with no labels, scores, no-answer flags or reasons. Gold candidate coverage
was 8/8; each model made 16/16 valid choices with no post-result rule/label tuning.
These were selections on calibration data, **not an independent reranker
validation**. Both models tied; no statistical superiority follows.

Reported launcher list cost was $0.1198865 for Sonnet and $0.268262 for Opus
(total $0.3881485; actual MWAPI dashboard billing unverified). Median per-call
wall/API latency was 6.372/4.976 seconds for Sonnet and 6.931/5.055 seconds for
Opus. Local Small query embedding median was 8.094 ms on calibration, not
comparable to end-to-end paid-call latency. Sonnet was less costly in these
receipts, but neither result establishes performance on real data.

External frozen receipt SHA256:
- Threshold evaluation (calibration plus distinct holdout):
  `b877f4f06d46d1bdc4f93af27f77e3f7393a277f3392a78b9bb781a72c9878cd`
- Verified independent blind scoring:
  `2603c553bf6d06aa7145caf81a3e11b887c81a9f63a98d4a51d9e7acde5a52b4`

**SYNTHETIC_ONLY / NOT_DEPLOYED.** No production relevance, source access or
specialist scientific validation is established; no threshold or reranker was
added to the app. No dataset, packet text, model artifacts, or vectors were
committed, and no FTS behavior changed. The next evidence step is a larger,
independently judged, lawful corpus and integrated comparison against canonical
FTS, with independently frozen no-answer evaluation.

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

## Expanded synthetic evaluation (128 queries, two disjoint intent-family splits)

A separate author froze 40 neutral intent families, 80 documents and 128 queries
before model inference. Each split has 20 families, 40 documents and 64 queries:
20 direct, 20 paraphrase, 20 same-topic no-answer and four out-of-domain controls.
Methodology was independently critiqued; individual relevance labels were not
independently adjudicated by a specialist. Queries in each family are correlated.
The manifest SHA256 is `531ea0374f2132d3a153ef36bdc41bea1e02df9ab4934f4f26a89cd301f7c36e`;
calibration SHA256 `85694ec3d4e068068ce537df0722675aa7cb5aed353f09282dcf3a58cf53fdd8`;
holdout SHA256 `ea2eec756fbe755e1e8868bd9e25d438bd4ed63b173addce116f6a4eca64bd30`.
The external isolated adapter raised the query bound from 32 to 64 and permitted
explicit no-answer distractor IDs; pinned model artifacts, inference, scoring,
and original fixture bytes were unchanged. No threshold was tuned on these splits.

| Split / model | Positive H@1 /40 | H@3 /40 | R@5 /40 | MRR@5 | nDCG@5 | Hard-negative order /40 | Paraphrase H@1 /20 / R@5 /20 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Calibration / Small | 31 | 40 | 40 | .8875 | .9170 | 31 | 16 / 20 |
| Calibration / Base | 34 | 40 | 40 | .9250 | .9446 | 34 | 18 / 20 |
| Calibration / token overlap | 23 | 32 | 33 | .6854 | .7212 | 26 | 8 / 13 |
| Holdout / Small | 33 | 37 | 38 | .8729 | .8923 | 33 | 15 / 18 |
| Holdout / Base | 32 | 38 | 39 | .8800 | .9043 | 32 | 14 / 19 |
| Holdout / token overlap | 25 | 30 | 33 | .6954 | .7274 | 28 | 8 / 13 |

Direct holdout H@1 was 18/20 for both dense models and 17/20 for token overlap;
all three reached 20/20 direct R@5. Both positive queries per holdout family hit
top-1 in 14/20 families with Small, 13/20 Base, 7/20 token overlap. This is a
simple exact-token comparator, **not canonical PostgreSQL FTS**. Warm embedding
median/p95 on holdout was 8.60/10.48 ms for Small, 27.22/32.68 ms for Base;
peak process working set ~1.185 GB and ~2.209 GB respectively. These timings
exclude cosine scoring/sorting, database and browser latency. Both dense models
returned candidates for all 24 no-answer controls per split; holdout same-topic
negative median/max top scores were .8535/.8919 (Small), .8442/.8810 (Base),
versus OOD .7822/.8024 and .7553/.7626. No calibrated abstention claim follows.

### Paired blind selection on the expanded holdout only

Both paid models received exactly the top-five Small candidates sorted by ID,
with labels, ranks, scores and no-answer flags withheld. Candidate coverage was
38/40: two paraphrase gold documents were absent (`QF26P`, `QF31P`), never added
back. Each model returned 64/64 valid selections; independent scoring verified
packet and receipt hashes and found **identical choices on all 64 queries**.

| Method | Positive correct /40 | Reachable correct /38 | Positive rejects | No-answer NONE /24 | False accepts /24 | Overall correct /64 |
|---|---:|---:|---:|---:|---:|---:|
| Small direct top-one | 33 | 33 | 0 | 0 | 24 | 33 |
| Sonnet 5.5 blind selection | 38 | 38 | 2 | 24 | 0 | 62 |
| Opus 5.5 blind selection | 38 | 38 | 2 | 24 | 0 | 62 |

Both chat models corrected the same five reachable positive mistakes. The two
positive NONE responses had missing gold in the retrieved candidate pool, not
reranker misselection. Each abstained on 20/20 same-topic and 4/4 OOD controls;
Small direct had no abstention policy by construction. This is positive evidence
on a synthetic selection task, not a calibrated or production guarantee. Reported
launcher list estimates (actual dashboard billing unverified) were $0.5277151
Sonnet versus $1.161523 Opus; median per-call wall/API 7.872/5.866 s versus
7.147/5.191 s. On this paired fixture there was no quality advantage for Opus.

### Exploratory candidate generation, after prior holdout observation

Fixed methods compared the exact existing rankings, without creating data or
calling models. Unweighted RRF used k=60 over full available Small/Base/token
lists (missing contributes zero; ties by identifier). Candidate unions preserve
all top-five members; no gold added. Positive reachability and candidate slots:

| Method | Calibration /40 | Holdout /40 | Holdout candidate slots /64 queries |
|---|---:|---:|---:|
| Small top 5 | 40 | 38 | 320 |
| Base top 5 (reference) | 40 | 39 | 320 |
| Union Small+Base top 5 each | 40 | 39 | 431 |
| Union Small+token top 5 each | 40 | 38 | 407 |
| RRF all three top 5 | 37 | 37 | 320 |
| RRF all three top 10 | 39 | 39 | 640 |

Base and the dense union recover QF26P only; QF31P remains missing. The dense
union adds 34.7% candidate slots versus Small and reaches no more gold than Base
alone on this fixture. All methods return candidates for all 24 no-answer cases.
No reranker was evaluated on these expanded pools. This is exploratory on an
already-seen synthetic holdout, not an independent method choice or production
improvement claim.

External evidence SHA256: stratified local inference
`e380937f8ba8a953eb366f5ffdf8687d300bac9f28c092f31010f2c54e4f9bbb`;
independent paired blind scoring
`c63125d8bc22a9a7ea34284dc66afbb5a2af4f183d35fc004c29ba0e18db6176`;
exploratory candidate coverage
`46d3742204a6010d6e899eea206dda7213ba46eb80a7ace1a0a253023eea65aa`.
No actual corpus, raw data, weights, credentials or vectors are committed. No
production retrieval/approval/source permissions changed. Owner 227 and 243
whole-point acceptance remain open pending lawful specialist data, canonical FTS
comparison, independent calibration and integrated acceptance evidence.

## DEV-ONLY: hosted ordinary FTS and balanced neutral diagnostic

At exact head `2975d170c7e28f50a69ff2aba53401a967dd57be`, hosted functional
run 51586123188, PostgreSQL 17 job 159441249698 and PostgreSQL 18 job
159441249607 emitted identical `CANONICAL_FTS_NEUTRAL_HOLDOUT` receipts and
the test passed in each. The earlier 20-document fixture (SHA256
`52cd16ddacd197125ae546d16741316ba9683e02eae8c8a1a9c0a2a9c12718fa`)
supported 8/12 queries: seven positives returned no ranked rows and one negative
returned none. Four queries exceeded the ordinary eight-distinct-term bound
(three positives, one negative); they are excluded, not ranking misses.
Both suites ran 1,608 tests and retained one historical migration error
(`test_guard_migration_preserves_populated_bindings_and_signed_evidence`).
This is a hosted diagnostic receipt, **not** a broad FTS failure or suite pass.
The bare PostgreSQL simple-configuration AND diagnostic is consistent with
the empty rows; an all-term conjunction can fail even when topical terms match.
Do not relax the application query guard or infer that unrelated queries fail.

A distinct, independently authored neutral balanced set was frozen before
inference: 28 documents and 42 eligible queries per split (14 direct, 14
paraphrase, 14 same-topic negatives) plus 14 separate over-limit positives.
All source manifest hashes and exact pinned normalization counts were verified;
eligible queries have 4–7 distinct terms, long queries 12–16. The latter were
not ranked or mixed into the shared denominator. Two natural 21-query batches
per model/split retained all 28 documents and unchanged query text.

| Split / E5 | Positive H@1 /28 | R@5 /28 | MRR@5 | Paraphrase H@1 /14 | R@5 /14 | MRR@5 |
|---|---:|---:|---:|---:|---:|---:|
| Calibration / Small | 21 | 27 | .8333 | 7 | 13 | .6667 |
| Calibration / Base | 25 | 28 | .9315 | 11 | 14 | .8631 |
| Holdout / Small | 27 | 28 | .9762 | 13 | 14 | .9524 |
| Holdout / Base | 26 | 27 | .9464 | 12 | 13 | .8929 |

All direct strata had 14/14 H@1, 14/14 R@5 and MRR@5 1.0. Both models returned
all 28 candidates for every negative (14/14 per split; not abstention).
CPU query embedding median across batches was 7.75–8.52 ms Small and
22.44–24.99 ms Base; peak process memory ~1.185 GB and ~2.209 GB respectively.
These are local embedding measurements, not end-to-end search times. See the
exact hosted balanced comparator below.

A separate preregistered **calibration-only** bare PostgreSQL 17.12 constants
experiment (no app tables) compared AND with one-or-more/two-or-more distinct
lexeme matches, ranked by matched count with ID ties for the latter two,
top-five cap. No holdout inference or lexical tuning:

| Fixed lexical method | Positive H@1 /28 | R@5 /28 | MRR@5 | Direct H@1/R@5 /14 | Paraphrase H@1/R@5 /14 | Negative returned-any /14 |
|---|---:|---:|---:|---:|---:|---:|
| AND | 0 | 0 | 0 | 0/0 | 0/0 | 0 |
| >=1 | 14 | 18 | .5625 | 12/13 | 2/5 | 14 |
| >=2 | 11 | 12 | .4107 | 10/11 | 1/1 | 3 |

Uncapped negative candidate totals were 0, 39, and 5 respectively. These
trade-offs do not validate a lexical engine change.

The earlier fixed abstention rule (accept top cosine strictly above the
maximum calibration negative) was reapplied separately without tuning.
Calibration Small threshold .8674935463792293 accepted 10/28 correct
positives (10 direct, 0 paraphrase); Base threshold .8451388578701624 accepted
13/28 (13 direct, 0 paraphrase); both rejected 14/14 negatives by construction.
On the distinct holdout:

| Model | Total accepts /42 | Correct positives /28 | Wrong positive accepts | Positive rejects /28 | Direct/paraphrase correct /14 each | Negative false accepts /14 | True rejects /14 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Small | 9 | 8 | 0 | 20 | 8/0 | 1 | 13 |
| Base | 14 | 10 | 0 | 18 | 8/2 | 4 | 10 |

Thresholds were frozen before reading raw holdout receipts in this diagnostic,
but aggregate holdout ranking and negative score ranges had already been
observed. Not newly blind. The rule discards most answerable paraphrases while
still admitting negatives; it is not a deployment candidate on this evidence.

A single separate Opus 5.5 architecture review recommended diagnosis before
changes, calibration-only selection of fixed methods and a genuinely independent
holdout with predefined endpoints and failure attribution. Verified one-turn
receipt, reported list estimate $0.087151 (dashboard unverified); this is
advisory, not executed feature or independent product validation.

External SHA256 evidence (frozen local receipts, no raw material committed):
- Balanced manifest `4471886cfc943c93a214c06a4fcb7b9eacebf40a95431b1c22c69b00a8a4bdb3`
- Independent E5 scoring `20f3ed9e55dab6ff613a697a08dfaaeddcb2c61c7171a62f41998a55bb2f57cc`
- Lexical preregistration `11843438febe604f8543a9a7ff66a15c4745c786a008f6e05204968dda535fac`, receipt `a26cc125d25b65f5e6082748d1e124d1a036a745fa8093248fcda8b4e6ff78f8`
- Fixed threshold `8b9d78079bfbf19e88f2dba8c468a03555e8ada3afb874ed75906a119e9a44c8`, metrics `07971c6b40a6b364d6722e2a2129db1ec340a9ec320554fcbd4fbe5a305d28a8`
- Architecture review `fce3f09a6aafd22926b81e6d6a963746e23dd4106d7900b5a1ba680065aa420c`

No product behavior, rights, source or index changes; no real/specialist data,
new owner acceptance, paid calls or new inference for this documentation.
The exact comparable hosted balanced receipt is documented below; lawful
independent specialist data and a genuinely unseen validation split remain open.

### Exact hosted balanced holdout comparison

At head `0be9c3f81f5c63ca167c9c21e164ae8bd607585d`, functional run
51596352234, PostgreSQL 17 job 159475101115 and PostgreSQL 18 job
159475101025 emitted identical `CANONICAL_FTS_BALANCED_HOLDOUT` markers
followed by test `ok`. Both used the same 28 documents and 42 eligible
queries as E5, verified against the frozen holdout SHA256
`1b92c642c588c8f96a748ad265b8e734763dc7a5be57f2f5b2fedaf50529a49a`.
Every eligible query returned an empty ranking. The separate known-positive
control returned only its expected document and is excluded from scoring;
the 14 over-limit positives (SHA256
`117c913d307b889c42fd8577c0e3171cef724936c247546d0149468911f432b2`)
had zero runtime invocations, so their support is static-only.

| Same eligible holdout | Positive H@1 /28 | H@3 /28 | R@5 /28 | MRR@5 | Direct H@1/R@5 /14 | Paraphrase H@1/R@5 /14 | Negative returned-any /14 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Native ordinary FTS (PG17 or PG18) | 0 | 0 | 0 | 0 | 0/0 | 0/0 | 0 |
| Local Small | 27 | 28 | 28 | .9762 | 14/14 | 13/14 | 14 |
| Local Base | 26 | 27 | 27 | .9464 | 14/14 | 12/13 | 14 |

Local E5 ranking receipts are the same independent scoring artifact above;
no inference was repeated. FTS returned zero candidates for all negatives;
E5 returned 28 each. This is candidate presence, not calibrated abstention
accuracy. These results support a narrow synthetic finding, not general
FTS failure, model selection or deployment readiness. The known-positive
control demonstrates that the ordinary native path can return a result.

Both hosted browser groups passed 55/55 tests. Each functional suite ran
1,619 tests. PG17 retained one historical migration error and no assertion
failures; PG18 retained the same historical migration error plus one existing
upload scan ledger timing-related assertion failure. Both functional suites
therefore failed; neither the new diagnostic's passing receipt nor the
browser groups establish whole-suite or owner acceptance. No diagnosis or
transience claim is made for the additional assertion.

No changes to the product, permissions, query bounds, source access or
deployment follow from these synthetic diagnostics. Next evidence is a
lawful independent specialist corpus and a genuinely unseen validation
split with predefined comparison endpoints; no new official owner credit.

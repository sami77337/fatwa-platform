# Local offline ASR comparison — development evidence only

A Windows CPU-only experiment compared the existing multilingual Whisper Small
with multilingual Whisper Medium. This does not complete the transcript
workflow, activate an ASR provider, grant use of real sources, or constitute
scholarly acceptance.

## Provenance and measurement

- Existing verified whisper.cpp **b5907**, Windows x64, four threads, Arabic
  language, no GPU and no prompt; all extracted executables and DLLs matched
  the verified release ZIP (SHA-256
  `ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b`).
- Candidate model: official multilingual (not English-only) `ggml-medium.bin`,
  [vendor revision fb5ed9369c26eaf08392504d8446da431e0fffb9](https://huggingface.co/ggerganov/whisper.cpp/blob/fb5ed9369c26eaf08392504d8446da431e0fffb9/ggml-medium.bin),
  MIT metadata; 1,533,763,059 bytes, SHA-256
  `6c14d5adee5f86394037b4e4e8b59f1673b6cee10e3cf0b11bbdbee79c156208`.
  The full file size and digest matched the vendor's pinned metadata.
- Small comparator SHA-256
  `1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b`.
- Both models used the same three unchanged earlier public speech clips,
  verified by SHA-256 before inference. One longer clip uses an approximate
  printed reference with presumed heading, not a freshly adjudicated spoken
  transcript; two short clips have exact published labels. No audio, transcript
  or source content is reproduced here.
- The scorer recalculated the prior comparison edits before running. NFC,
  removed combining marks and punctuation, collapsed whitespace, no alef
  folding; word edit distance and character edit distance excluding spaces.
  Each model ran once per clip using a separate process; measured elapsed
  wall time includes loading and inference, and peak working set is the
  maximum measured Windows process peak, not total system memory.

## Measured results

| Measure | Small | Medium |
| --- | ---: | ---: |
| All clips: word edits / reference words | 4/25 (16%) | 2/25 (8%) |
| All clips: character edits / reference characters | 4/119 (3.36%) | 0/119 (0%) |
| Longer approximate-reference clip: word edits | 1/21 | 0/21 |
| Longer approximate-reference clip: character edits | 1/104 | 0/104 |
| Two exact-label short clips: word edits | 3/4 (75%) | 2/4 (50%) |
| Two exact-label short clips: character edits | 3/15 (20%) | 0/15 (0%) |
| Total elapsed seconds (three processes) | 8.50 | 28.32 |
| Peak working set (MiB) | 769.92 | 2093.91 |

Medium correctly recovered the one-word short label but still incurred two
word edits out of three on the other short clip due to word segmentation,
even with zero character edits under space-excluding CER. The zero CER is not
perfect transcription or scientific validation. The measured Medium trial was
about 3.33 times slower and used 2.72 times the process peak working set.

Raw comparison receipt remains local (not committed), SHA-256
`e1e27f25b1d55763c797f3ae01b4f7c7000d9937081ecf5e43249bfc1b00504d`.
Its local scoring script SHA-256 is
`dc57411a58f2e5fba077b6104f014c1ce3fb7dc0be5ec936dfdb4539f058e22e`.
All six runs completed successfully without a network provider, real user
audio, or additional software installation during inference.

## Supplement: neutral FLEURS validation subset (DEV-ONLY)

A separate offline comparison used Google
[FLEURS](https://huggingface.co/datasets/google/fleurs)
([Conneau et al., 2022](https://arxiv.org/abs/2205.12446)), CC BY 4.0, Arabic
(Egypt) configuration `ar_eg`, validation split, official data revision
`70bb2e84b976b7e960aa89f1c648e09c59f894dd`. From the first 24 published
validation rows, ten distinct published IDs were screened for neutral content
and selected: zero-based rows 2, 3, 5, 8, 9, 11, 12, 15, 17, 19. No personal,
religious, or sensitive text was selected; no real user audio was involved.
The official test viewer did not serve rows within its scan limit (HTTP 422),
and the test archive exceeded the experiment's 100 MB acquisition bound;
this is validation evidence only.

The selected original WAVs total 7,373,380 bytes and 115.20 seconds. Originals
are unchanged; local FFmpeg-derived mono 16 kHz PCM16 copies were used for
both models. The local manifest pins the official row provenance, exact
published raw/normalized references, both original and derived SHA-256
digests, byte counts, and durations. Neither raw recordings nor transcript
text is committed. Both existing verified model hashes above were rechecked;
the whisper-cli executable SHA-256 was
`5d6dfed3346283b7deda6059540903c9fcffb438bdb9691dbbef8703215e74ab`.
Same CPU4 Arabic/no-GPU/no-prompt setup and scoring as the earlier comparison,
using the published **raw reference**. All 20 runs completed; all 10 original
and 10 evaluation audio digests and all 20 scoring rows were independently
recomputed against the receipts.

| Measure (micro aggregate across ten clips) | Small | Medium |
| --- | ---: | ---: |
| Word edits / reference words (WER) | 38/191 (19.90%) | 15/191 (7.85%) |
| Character edits / reference characters (CER, no spaces) | 54/863 (6.26%) | 24/863 (2.78%) |
| Total elapsed seconds (ten processes each) | 34.882894 | 115.220308 |
| Real-time factor (elapsed/audio duration) | 0.302803 | 1.000176 |
| Peak process working set (MiB) | 771.484375 | 2094.777344 |

Local-only immutable evidence identifiers (SHA-256):

- Manifest: `b41f974792c0bac9b5119b8b6d805ede54642c6ec7a2c0ac4fae54865589255b`.
- Comparison receipt: `afd6314cfb650e9eec859918d9685857482e7ba293d6e204bb1dcece78edcf9f`.
- Evaluation script: `9c64ba69924ec2de97612d3ac5c576840ac041de5599ea23233cbaed33e8a86a`.

Medium reduced observed word edits by 60.53%, but took 3.30 times as long
and 2.72 times the peak process working set. This supports a candidate
human-reviewed Medium quality lane and a Small fast-draft lane, not automatic
acceptance. The ten rows are a hand-screened convenience subset of read
speech, not a statistically representative test; distinct speaker identities
or speaker disjointness were not established. No domain-specific, noisy,
long-form, dialectal, or scientific accuracy is established. No real user
content, API upload, paid inference, source permission, provider activation,
production setting, or scientific acceptance resulted.

## Next decision

Medium is a candidate for slower, human-reviewed draft transcription,
not a production default or a replacement for human editorial verification.
Small retains an observed speed and memory advantage. Neither the earlier
three clips nor the separate screened validation subset demonstrate robust Arabic
dialect, word-boundary, specialist terminology, or name accuracy. Before any
actual integration, obtain separate decisions about authorized inputs,
privacy and provider processing, scientific review, representative independent
reference transcripts, and approval criteria. No active provider, pipeline,
access, source, or deployment setting changes follow from this experiment.

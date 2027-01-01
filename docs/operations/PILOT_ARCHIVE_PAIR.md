# Offline synthetic pilot receipt pair

This command consumes the existing two **functional-completion** archives. It
never downloads, extracts or executes their contents, accesses a deployment, or
creates authorization. It is a consistency preflight, not a new CI campaign,
not a substitute for the producer checks, and not a launch decision.

From a clean checkout of the exact tested commit (using Python 3.13), preserving
repository bytes with LF/UTF-8, and keeping the receipt ZIPs outside that checkout:

```sh
python infra/dev/pilot_receipt_pair.py \
  --expected-sha <40-character-tested-commit> \
  --run-id <workflow-run-id> --run-attempt <attempt> \
  --pg17 /path/to/functional-completion-pg17.zip --pg17-sha256 <trusted-zip-sha256> \
  --pg18 /path/to/functional-completion-pg18.zip --pg18-sha256 <trusted-zip-sha256>
```

Supply independently recorded trusted archive SHA-256 values, not hashes from
inside the archives. Hashes computed only from untrusted copies establish
integrity but not origin. A successful result means the two supplied archived
receipts and their pinned evidence agree with the declared exact commit,
PostgreSQL major versions and common scanner prerequisite run/attempt. It does
not authenticate GitHub, attest current source rights, evaluate a scholarly
claim, replay restore, or confer production approval. The major execution
receipts do not independently encode GitHub run identifiers; the common pinned
scanner prerequisite is their run/attempt boundary. A trusted operator must
independently bind the two artifact identities to the intended GitHub run.

The consumer rejects mixed or missing evidence, unsuccessful or service-only
execution, omitted required protected journeys, stale/mutated evidence relative
to pins, malformed archives, and unsafe archive member names. It checks all
required stage logs and archived protected proof references; the independent
lesson, research and semantic browser journeys remain outside the historic
55-method browser denominator. It checks the published recovery proof's exact
table/workflow inventory, without performing database restore. ZIP inspection
is read-only, with finite archive/member/expanded-size limits. It does not
validate unreferenced entries as evidence or replace the existing live producer
validators.

The affected service stage now retains the exact stderr runner prefix and the
following stdout bytes under one full-log digest. Both producer and consumer
require one positive, terminal unittest result in that prefix, matching the
receipt count, with no second summary, skipped test, or failure marker anywhere
in the log. Self-test diagnostics are captured privately, not emitted as runner
results. Older archives lacking the runner boundary or containing a mixed
summary (including a nested synthetic `Ran 1 test`) are incomplete for this
pair check even if the hosted job itself succeeded. Preserve those archives
and regenerate a fresh exact-head campaign; do not edit their counts or logs.

Expected exit 0: `SYNTHETIC_QA_PAIR_CONSISTENT` with per-major observed counts.
Expected exit 1: `INCOMPLETE_OR_INCONSISTENT`. Both results leave gate B
`NOT_PASSED`, gates C/D/E `HOLD`, Phase 01 `BLOCKED`, deployment
`NOT_DEPLOYED` and owner acceptance `NOT_EVALUATED`. No owner points are
credited by this tool. A run from an earlier commit, incomplete archive, or one
major alone cannot be silently substituted. If artifacts have expired or the
current exact pair is unavailable, obtain a new authorized synthetic campaign
through the existing workflow; this utility will not trigger it.

Manual/non-production pilot prerequisites remain governed by the approved
release gate/checklist: exact operator/owner authorization and real inputs,
reviewed permissions and retention decisions, isolated topology and storage,
backup/PITR/RPO/RTO restoration evidence and operational acceptance. Synthetic
pair consistency is only one mechanical evidence check.

Unit tests use fabricated ZIP contents to exercise the consumer, never as
actual platform or operator evidence:

```sh
python -m unittest tests.casework.test_pilot_receipt_pair -v
```

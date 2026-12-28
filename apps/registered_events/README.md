# Registered integration event contract — synthetic protocol only

**NOT_DEPLOYED / Gate B NOT_PASSED / Gates C,D,E HOLD / OWNER ACCEPTANCE HOLD.**

Owner 371 and outbound portion of 411, SPEC-U13-025: registered systems may
receive events about a requested completed export or a changed published
version. Restricted metadata, event identity/version, receipt integrity and
replay/late-arrival handling are separate from a subscriber completing its work
or from approving publication.

This branch adds a pure executable contract, not the complete outbound feature.
Default arguments disable all operations; strict synthetic aliases are required.
The server must independently attest to the canonical current subscription, its
exact resource/action, current revision/expiry and both key identities. There
is no wildcard or implicit grant. It must supply an integration-approved opaque
alias (never case UUID, user identity, private text, filename, URL or artifact).
No live keys or real inputs were accessed.

The outgoing body contains exactly schema, event type/ID, opaque resource
alias, source version, subscription ID/revision and platform key ID.
Deterministic IDs separate resource, event type, version and subscription
revision. The HMAC signs canonical ASCII JSON with a fixed event-specific
domain; local state has a separate signature domain. An independently keyed
ACK has exact fields and canonical bytes; extra, malformed, conflicting,
wrong-attempt or unauthorized acknowledgements fail closed. No raw ACK or
key is returned or retained by the protocol.

State machine:

- READY -> AWAITING_ACK: one explicit fixture reservation (not a send).
- AWAITING_ACK -> UNKNOWN: unknown outcome (no automatic retry).
- AWAITING_ACK or UNKNOWN -> ACKNOWLEDGED: authentic exact receipt only.
- Repeated identical ACK is idempotent; ACK cannot create an attempt.
- Replaying the same captured event preserves the latest supplied state.
  A new version can advance the stream cursor only after the preceding
  version has authentic ACK state. An old version cannot replace a newer
  one. Source/version ordering, subscription revision and current scope
  remain separate; no rebinding to a changed grant is permitted.

Current authorization is checked before and after each operation. Immutable
record signatures protect against forged/tampered fields, but they cannot
detect replay of an older legitimately signed state from an untrusted store.
The eventual durable owner must retain append-only receipts, a protected
monotonic head/CAS, and current-trust recovery checks. Repeated independent calls
with a stale input are **not** database idempotency or exactly-once delivery.

## Existing and remaining seams

At parent 04b180942db583643a5b8fe0164fb249b62205e1:

- `apps/webhook_ingress/transport.py` is incoming authenticated capture,
  not a subscription/outbound client.
- `apps/selected_exports/models.py` and `services.py`: immutable job,
  export events and private artifact; only exact verified complete READY
  result (not PARTIAL or expired) can be a candidate input subject to a
  separately authorized export-specific subscription.
- `apps/publication_destinations/models.py` and `services.py`: versioned
  destination evidence including SIMULATED_PUBLISHED. Never convert simulated
  evidence into an actual public release. Real publication change must come
  from a current canonical authorized publication-version transition.
- `apps/material_api` is a GET/HEAD-only material API; neither that nor a
  delivery queue receipt establishes external integration completion.

Next: independently reviewed registration/authority and key provider;
atomic source capture in canonical transactions; append-only persistent
outbox/attempts and CAS; exact source/current rights rechecks before dispatch;
bounded worker/reconciliation and allowlisted TLS destination security;
PostgreSQL 17/18 rollback/concurrency/replay/revocation tests; mandatory
encrypted recovery inventory + old-backup rollback denials. Real endpoint
credentials, policy, consent and live integration tests remain separate.
No registration UI, DB schema, HTTP route, source hook, network client,
worker, or recovery inventory was added here.

Run from repository root:
```sh
python -m unittest -v tests.registered_events.test_protocol
```
These pure tests do not execute Django, PostgreSQL, browser, HTTP, worker,
source capture or restore, and confer no owner-row completion credit.

## Durable synthetic metadata ledger (next development slice)

The separate Django service (`models.py`, `services.py`, `ledger_codec.py`)
uses the same event protocol above. It has one bounded append-only PostgreSQL
table, `registered_events_eventledgerentry`, no sender or subscription-creation
route. The mechanism is **default-off**. It requires the existing owned
PostgreSQL synthetic-transaction and recovery admission guard plus a separately
configured server-owned `LedgerAuthority`. Each READ/CAPTURE/RESERVE/UNKNOWN/
ACK is independently scoped to an exact synthetic owner, stream, subscription,
grant revision, and expiry; no wildcard or public API access is authority.
The configured authority provides independent platform/receiver/ledger keys,
which are never stored in rows. Separation is tested on effective SHA-256 HMAC
key blocks: zero-padding aliases and long-key/digest aliases are rejected even
when their raw bytes differ. This is not a key-generation/entropy test. Only the already-verified canonical event and
ACK metadata/signature (no private source content) are retained.

Each stream holds at most 64 entries, and at most 32 streams are allowed. The
service takes the fixed PostgreSQL transaction advisory lock before current
authority and head resolution, checks the expected sequence/digest CAS, replays
all existing signed records through the pure protocol, and appends at most one
record. Exact repeated capture/ACK/current UNKNOWN under the current head do
not create another row. A source version may advance only after authentic
receipt acknowledgement; an unresolved attempt cannot be reserved again.
The first immutable CAPTURE binds a subscription ID/revision to a single
stream, across owner aliases. Before any new CAPTURE or RESERVE, the service
checks other bounded first rows under the same global lock. A misconfigured
authority offering the same subscription revision on another stream cannot
create a second event cursor, replay a captured event into a second attempt,
or advance a source version past an unresolved earlier stream. A genuinely
different subscription revision may still use its own explicitly granted
stream. This prospective guard does not reject historical signed rows or
exact no-ops and does not prevent UNKNOWN or an authentic ACK for a previously
reserved legacy attempt. Existing duplicated legacy histories cannot make
further CAPTURE/RESERVE writes; an authentic receipt remains receipt evidence
only, not proof of which ambiguous downstream attempt ran. This is not a
real subscription registry or remediation/migration of old histories.

New append admission preserves sufficient space in the existing 64-entry
stream for the longest remaining legal completion path: CAPTURE needs four
slots, RESERVE three, UNKNOWN two, and ACK one. Denial leaves the exact prior
head and authority unchanged. Exact idempotent no-ops remain available at full
capacity; previously signed history remains replayable. A legacy awaiting
attempt may still record an authentic ACK in the last slot, but must not
consume that slot by marking UNKNOWN. Existing history already exhausting all
slots cannot be repaired by this rule; it does not reset a stream, enlarge the
cap, reopen an attempt, or enable automatic resend.

The immutable SQL trigger enforces sequence, owner binding, previous digest,
state shape, exact indexed payload SHA and row update/delete denials. Service
replay additionally checks the HMAC-sealed record and exact protocol transition;
an SQL payload hash alone cannot authorize or verify a receipt. The final
current authority and epoch, source subscription/expiry and whole bounded
table fingerprint are checked before transaction commit. Late revocation or
unexpected callback writes roll back the new row. The final epoch result is
not sufficient if its reader disables or replaces the configured ledger
authority while returning the old epoch: the live configuration and
maintenance admission are rechecked after that callback, for both reads and
appends.

The explicit retained current-head floor in the server-owned grant denies a
stale restored prefix or mismatched head even if a caller supplies that old
head as CAS. The synthetic fixture establishes that floor independently from
the restored rows. No production mechanism atomically advancing the external
current floor is included: real integration requires separately durable
current-floor management and reconciliation after a crash, stale backup or
key rotation. A database snapshot alone is not an authority or proof that
the current floor remains accurate.

The isolated test settings `apps.registered_events.test_settings` include this
app without changing shared campaign settings. Native test labels:
`apps.registered_events.test_ledger`, `apps.registered_events.test_recovery`.
Pure executed labels: `tests.registered_events.test_protocol`,
`tests.registered_events.test_ledger_codec`. The recovery adapter's
`populate()` seeds four actual transition rows, and `verify_restored()` checks
the exact retained state and nine separate current-access denials, reopens
successfully with freshly restored authority, and probes SQL update/delete
denials. It must be registered in the integrated encrypted fresh-process
recovery inventory before claiming the actual drill has run. Local pure tests
and syntax checks do not establish native PostgreSQL execution, migration,
concurrency or full encrypted recovery.

Central integration still requires the application and test labels in the
campaign profile, recovery helper, table/function/trigger and denial count in
the exact receipt, and the corresponding current-head native/restore CI.
No real subscription authority, canonical source integration, external
endpoint, sender/retry worker, actual delivery, publication, or subscriber
completion is supplied here. Scope remains partial owner 371/outbound 411.

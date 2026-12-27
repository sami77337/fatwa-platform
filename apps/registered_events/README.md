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

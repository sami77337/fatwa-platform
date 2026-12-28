# Development-only semantic candidate adapter

NOT_DEPLOYED / GATES_HOLD. This does not activate semantic search, a model, AI
answers, relevance judgements, scholarly acceptance, publication, or a ranker
provider. Existing LITERAL/FTS/FUZZY semantics remain unchanged; the native staff desk exposes an independent, explicitly requested candidates projection only when the development feature flag is enabled. The
existing neutral/balanced semantic holdout fixtures remain separate evaluation
evidence; passing contract tests is not evidence of model quality or abstention.

## Native service and explicit staff projection

Server-owned settings, all absent/default off:

- FATWA_SEMANTIC_CANDIDATES_ENABLED (literal True required)
- FATWA_SEMANTIC_CANDIDATES_RANKER (trusted provisioned offline LocalRanker)
- FATWA_SEMANTIC_CANDIDATES_PIN (exact frozen RankerPin)

The existing FATWA_PRODUCTION=0, explicit synthetic-fixtures acknowledgement,
canonical search enablement/authority, owned PostgreSQL/recovery boundary and
configured identity provider remain mandatory. The separate artifact-pinned
[offline local vector ranker](LOCAL_SEMANTIC_RANKER.md) provides a concrete
bounded candidate retriever, without a real model/remote provider, download,
network API, persisted embedding store, or migration. Configuration **does not** itself prove a model/index is authentic.
A future provisioned adapter must independently verify its model and index
artifact hashes, source manifest identity, validity window, and exact embedding
binding to document ID, generation ID, source-pin SHA-256. Do not use an external
network provider or an unconstrained global ANN under this contract; the local
ranker is trusted code, not an OS/process sandbox.

`semantic_candidates.candidates(**base, value, scope="CASE", kind="ALL", limit=20)`
is a backend-only, explicitly opt-in candidate read. CASE and SCOPED use the
existing search-native case grants and current independent source rights.
A candidate pool is produced solely from current, integrity-verified canonical
generations, selecting requested kinds before the ranker receives handles.
The rank request contains only the bounded query, opaque authorized document
IDs, generation IDs and hashes of exact current source pins, not original text,
normalized text, case refs, labels, citations or other source payloads. The
candidate set is canonicalized, and model/index/source-manifest identity,
expiry, query, exact candidate handles and limit are bound to the request SHA.
Ranker responses must echo that request SHA and exact pin, return only a
unique ordered subset of supplied IDs, and cannot introduce invented IDs.

Native `cs_semantic_search` is a separate POST form, not a new value in
the LITERAL/FTS/FUZZY mode selector. It displays ordinary FTS results as
ordinary FTS results, separately from unjudged candidates. Known local
ranker/configuration/index failures return an explicit unavailable notice and
ordinary results rather than inventing semantic results. Source or identity
revocation still denies the projection; technical fallback is not a substitute
for authorization. The opt-in does not install or activate any model. Direct
source opening uses a session-bound signed native token, exact current
generation and source-pin digest, ranker-pin digest, and independently
reauthorized OPEN and SEARCH permissions. It presents the original without a
fabricated literal highlight or a second ranking request. Source rights,
authority and configuration continue to be checked through final rendering.

A maximum of 160 eligible candidates and 20 returned IDs is enforced; excessive
candidate pools, stale/missing/cleared generations, invalid/expired pins,
unavailable rankers and malformed results fail closed. The backend candidate API never implicitly falls back to FTS; the native
staff projection explicitly displays its independent FTS results. Empty candidates (including no returned IDs) are unjudged,
not an abstention/no-answer judgement. Ranker work is bounded in cardinality,
not wall-clock latency; production workload timing and index memory are not
accepted. No ranker callback occurs for an empty eligible pool.

The response contains identifiers and current pin hashes plus its pinned ranker
identity, not snippets or scores. Each result carries the authorized case ID
(not supplied to the ranker), generation ID and document ID so that the
existing `services.open_source` may reauthorize the original at open time.
There is no persisted/approved semantic result or access capability. Native
scope rechecks grants, source rights, identity validity, actual recording bytes,
source and index snapshots after the ranker callback; the ranker settings and
current immutable pin are rechecked after these callbacks and before native
pure final checks. A late change denies the response.

## Verification

Dependency-free synthetic contract tests:
`python -m unittest apps.canonical_search.test_semantic_contract`

Native PostgreSQL tests (same owned synthetic campaign setup as canonical
search): `python manage.py test apps.canonical_search.test_semantic_candidates
--settings=apps.canonical_search.settings`. The campaign runner must supply
its existing PostgreSQL/recovery environment and synthetic fixture grants.
Tests cover fail-closed configuration, ranker input isolation, independently
withdrawn transcript rights, stale generations, injection and duplicate
response IDs, callback revocation and pin changes, and empty unjudged sets.
Real-corpus human gold, calibration, no-answer precision, verified runtime
adapter/artifacts, source-use rights, and production activation remain open.

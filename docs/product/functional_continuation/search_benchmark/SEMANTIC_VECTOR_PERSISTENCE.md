# Synthetic vector persistence experiment

Dev-only, not an application index. No product routes, real data, network, model execution, or production storage are involved.

The bounded SQLite store preserves normalized binary64 vectors and checks model/revision, dimension, fixture fingerprint and a canonical stored-byte fingerprint. Opening for verification is read-only. It refuses to overwrite an existing file. The caller supplies a verified synthetic fixture and vectors. The store is not an authority for model or corpus acceptance.

Local measurement: existing E5-Small frozen synthetic neutral holdout, 20 passages by 384 dimensions and 12 queries, reopened into original ordering. All 20 vectors compared bit-identical, all 12 full ordered ID rankings matched the existing report and maximum absolute score difference was 0.0. Read-only reopen left file SHA unchanged. SQLite file: 98,304 bytes. Fixture SHA: 52cd16ddacd197125ae546d16741316ba9683e02eae8c8a1a9c0a2a9c12718fa; local vector artifact SHA: 86a903a6af03a16f37de466f66f28d66db52da1cbf58ba62798feeff44d330e2; reference report SHA: 4276114fe990bdd255a3807d6db67ae7868f2f3a36a71405b92ceea59b083c58. No vectors or SQLite file committed.

The experiment does not demonstrate performance at scale, abstention, corpus authorization, retrieval quality, production integration, or owner acceptance.

# Typed hadith reference candidate (developer-only)

This deliberately isolated pure-Python adapter does not grade hadiths,
perform takhrij, infer source authority from a title, or approve a citation.
No religious data, real corpus, live provider, activation setting, Django
model, route, persistent association or database migration is included.
Existing precise-citation kinds and numbered verse behavior are unchanged.

A trusted local operator supplies a separately established explicit
`HadithBinding` of a work reference, edition reference, version reference,
SHA-256 of original adapter text bytes, SHA-256 of exact notice bytes, and
ordered immutable inventory of (chapter, hadith) identifiers. This is a
contract for **adapter bytes**, not evidence of a particular printed edition
or the digest of a different original carrier such as PDF. Before real
acceptance, record source provenance, carrier identity and exact crosswalk
to adapter rows independently. Never derive an authoritative pin merely
from a producer's upload.

The bounded registry accepts 1–4 editions, each up to 50,000 rows, 8 MiB
text, 32 KiB per record, 64 KiB notice. UTF-8 is strict. The proposed
adapter format is exactly `chapter|hadith|literal bytes\n` per row. It is
not a parser for external provider formats. Row order and coordinates
must precisely match the independent inventory, including count. Opaque
ASCII identifiers allow edition-defined numbering (including e.g. a
suffix) without interpreting its meaning. The same identifier may occur
in another chapter, but a duplicate chapter/identifier pair is rejected.
No alias/default edition, automatic cross-edition match, text search,
fuzzy matching, implicit renumbering, or range expansion. A domain-separated
binding digest commits to all these fields. Version substitutions are
rejected even if the caller presents a familiar title or identifier.

A typed `HadithLocator` carries the complete work/edition/version identity,
binding digest, chapter and hadith coordinate. The registry is immutable
and retains validated literal originals privately; READ returns only the
single selected row's exact bytes and the exact notice. CITE returns a
locator-only candidate with neither source text nor notice. It is not an
approval. A READ grant does not imply CITE, nor vice versa. No EXPORT,
public display, AI use, authenticity claim, or persistent association is
authorized. There is no list/default lookup.

The adapter reuses the existing trusted-local `AccessContext` and
`SourceUseAuthority` interface, but requires independent current decisions
against **HadithBinding and HadithLocator**. An existing numbered-source
policy must not be implicitly shared as a grant; a real implementation must
explicitly recognize these types and exact identities. No source text
passes into authorization callbacks. Denial, wrong types, unavailable
authority or exception, nonliteral True, epoch mismatch, or late denial
fail closed. Authorizations are checked twice against the same current
projection epoch and must cover identity, authentication, workflow, exact
edition and locator, and independent READ or CITE use. The authority must
provide an honest epoch which changes on revocation, expiry, and any
relevant identity/rights change. The local library is not a security
boundary against arbitrary Python callers.

Before application integration, establish the corpus rights and edition
identity with independently verified evidence, explicitly approve the
scientific/source review, wire actual authenticated actor and rights
authority with final-response/persistence checks, and separately authorize
and test publication/export. This adapter does not establish authenticity,
verify chains or grading, approve quotations, or replace a scholarly
review. No claim of a real religious witness is made.

Tests (neutral fabricated placeholders only):

```sh
python -B -m unittest -v apps.precise_citations.test_numbered_verse_source \
  apps.precise_citations.test_numbered_verse_registry \
  apps.precise_citations.test_hadith_reference
```

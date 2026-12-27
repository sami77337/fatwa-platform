# Exact numbered verse source reader (developer-only)

Owner point 547 remains incomplete. This offline component accepts explicit
locally supplied text and metadata bytes and an immutable `SourcePin`, not a
URL, user-facing selector, default edition, AI output or external provider.
No source text, metadata download or license notice is bundled in this repository.

`SourcePin` contains the explicit source/version/variant, metadata version,
SHA-256 of both complete originals and the exact notice trailer, and the separately
established chapter-count tuple. Callers must establish trust in all these inputs;
recomputing hashes from arbitrary untrusted bytes does not authenticate a source.
The reader checks the exact ordered numeric coordinates against both the expected
counts and the metadata's chapter indices, verse counts and cumulative start
offsets. It verifies the two-blank-line copyright trailer and its complete hash.
The original bytes and copyright block remain intact and available on the result.
A single-chapter inclusive range of at most 50 coordinate records returns the
exact UTF-8 text bytes alongside the original pin. No trimming, Unicode
normalization, correction, joining or insertion/removal of basmala is performed.
The metadata check addresses the chapter-coordinate inventory, not unrelated
metadata sections or scholarly approval of the source.

Synthetic developer tests:

```sh
python -B -m unittest apps.precise_citations.test_numbered_verse_source -v
```

A separate local-only verification used the chosen downloaded Tanzil Uthmani v1.1
numbered source plus official metadata v1.0, with 114 expected chapters and 6,236
coordinates. Reconstruction of every coordinate record and the complete notice
from 190 bounded range reads exactly equalled the original bytes. This does not
establish independent scholarly approval or authorize integration, publication,
rights changes, or AI processing. The exact wording of every selected verse is
not independently reviewed here. Existing production routes and gates are untouched.

See [NUMBERED_VERSE_REGISTRY.md](NUMBERED_VERSE_REGISTRY.md) for the isolated
exact edition/locator candidate and independently gated READ/CITE preview.
No existing route, source kind, approval or runtime integration changed.

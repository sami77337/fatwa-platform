# Fatwa bundle preview implementation plan
> Execute inline; no production write/deployment. 
**Goal:** Build and test a private single-ZIP intake validator and a producer guide.
**Architecture:** Extend the existing isolated tools/written_fatwa_preview package, keep previous adapters unchanged. Validate manifest + bytes all-or-nothing, return a review-required preview with receipts.
**Tech Stack:** Python stdlib, Pillow raster verification.
**Spec:** docs/superpowers/specs/2026-12-27-fatwa-bundle.md
## Constraints
No automatic scientific approval; no input publication fields; no extraction to filesystem; no network. Exact block order, text and image identity retained. All original file hashes computed.
## Steps
- [x] Add neutral test_bundle.py and confirm missing contract fails.
- [x] Implement bundle.py read_bundle(bytes), reject unsafe ZIP and identity/anchor failures. Validate PNG/JPEG and bounded bytes.
- [x] Run old and new suites, including repeated asset use, filename collisions, absent references and malformed or malicious inputs.
- [x] Include producer guide and neutral package generator; verify synthetic fixture using actual validator.
- [ ] Publish code only to isolated review branch and compare exact Git blobs.

Evidence: 39 new tests + 25 prior tests (64/64, Python 3.12 with Pillow 13.0.0 and Python 3.13 with Pillow 11.1.0). Private actual Word sample normalized to 16 records, 16 questions, 48 answer paragraphs and 16 recording links, exact source SHA preserved; zero actual images/references supplied. No real source material committed. Not native application integration or production acceptance.

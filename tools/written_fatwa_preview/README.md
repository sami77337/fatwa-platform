# Written fatwa three-file preview (development only)

The owner will supply three original files: a YouTube time index, a scientific-reference file, and an edited numbered Word document. This scoped, offline adapter reads one observed Word layout: a numbered header linked to a YouTube recording, Heading1 title, سؤال question, جواب answer paragraphs. Exact original file and paragraph digests, paragraph indexes, link anchors and literal quote candidates are preserved. It does not fetch links, assert source accuracy or compare a recording to the edited text. Invalid or unrecognized body structures (including tracked changes and tables) fail closed; not a generic DOCX parser.

The supplied edited text is not an independently verified verbatim transcript, and external citations from the file are unverified. A future two-file adapter must bind their actual bytes and precise source locators to the internal normalized sidecar rows. `reconcile` validates exact IDs, recording identity and seconds, and the literal answer span of each supplied source reference. It flags missing citations; does not create source rights, roles, approval, or publication. Its file hash and row locators are caller assertions until the actual sidecar parsers bind them to source bytes. It never compares or overwrites existing canonical AnswerRevision, CaseDecision, or PublicationEdition objects.

## Tests

```
python -m unittest -v tools.written_fatwa_preview.test_archive_word tools.written_fatwa_preview.test_three_way
```

All checked-in fixtures are neutral synthetic examples. No owner document, source URLs, fatwa text, real account data or private preview result is committed. The actual observed sample layout passed an independent local paragraph/link equality check; it is held privately and not a product-native import or scientific acceptance. The second and third file formats have not yet been supplied, so the internal normalized contract is not an accepted external format.

Next: bind actual three-file input/source receipts, validate every source version/right, keep the Sheikh's authorship assertion separate from actual uploader/editor identity, obtain exact human scholarly/meaning and publication decisions through the existing canonical workflows. No URL is resolved as evidence by its existence alone.

**NOT_DEPLOYED / GATES_HOLD.**

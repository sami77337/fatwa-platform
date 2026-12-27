# Native hadith locator candidate: default off

This native developer-only service consumes the exact typed registry in
`HADITH_REFERENCE.md` and adds the existing canonical case lock, current
configured MUFTI identity, case privacy checks, and independent citation
and source-use authority decisions. No Django schema, URL, UI, migration,
production settings, database import, or public endpoint is added.

Both `FATWA_PRECISE_CITATIONS_ENABLED` and
`FATWA_PRECISE_HADITH_ENABLED` must be literal True, the environment
must be non-production (`FATWA_PRODUCTION=0`), the server must explicitly
configure `FATWA_PRECISE_HADITH_REGISTRY`, and the trusted caller must
supply the current configured identity provider and literal
`synthetic_fixtures_only=True`. Default missing values deny. This
does not permit real data; these are neutral developer fixture contracts
only.

The citation authority receives the current authenticated subject, auth
epoch, exact case ref, explicit HADITH resource kind, and READ_SOURCE or
CITE_SOURCE as separate current uses. A domain-separated canonical digest
commits to the complete typed locator (work, edition, version, binding
digest, chapter and hadith identifiers). The immutable binding digest is
the resource version pin. Neither identity nor an edition digest is a use
grant. The independent source authority receives its own READ/CITE action
and exact binding/locator; it must recognize these types and current
case-bound identity. An arbitrary caller-supplied AccessContext is not
accepted. The two policies must be distinct objects and both must permit
the action. They must provide honest pure projection generations that
change on relevant identity, rights, and expiration changes.

The read result contains only exact selected row bytes and notice.
The cite result contains only the typed candidate locator; there is no
automatic source-text extraction, database citation association,
publication, hadith grading, or truth claim. Late callbacks, source
registry or authority swaps, case/identity changes and projection epoch
changes invalidate the projection before return. Retained pure pins
participate in final-response and staff-session checks where configured.

Native service tests (require the repo's real PostgreSQL/Django test
environment):

```sh
python manage.py test apps.precise_citations.test_hadith_native --noinput
```

The exact local neutral registry tests remain separately runnable with
the standard-library unittest entry point. Real corpus provenance,
source-use evidence, scientific acceptance and any future persistent
citation/export workflow remain separate owner gates.

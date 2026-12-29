# Synthetic reviewed-list tag candidates (non-production)

Scope: owner 168–169, 190, 197; SPEC-U04-010 and SPEC-U04-011, with the
non-ruling constraints of D-044/046/064/068. This is a partial service-only
fixture, not acceptance of these full requirements. No approved production tag
catalogue, durable human review/accept/reject/edit workflow, or real Luna
integration is asserted.

- Separate default-off FATWA_AI_TAG_CANDIDATES_ENABLED and independently
  configured FATWA_AI_TAG_AUTHORITY, FATWA_AI_TAG_PROVIDER and
  FATWA_AI_TAG_REVIEWED_CATALOGUE settings. Explicit synthetic profile only;
  no CONFIGURED mode, credentials, outbound network, or provider implementation.
- The catalogue is a finite immutable reviewed-list snapshot (1–64 entries),
  explicit identity/version, reviewer and review ID/timestamp. The caller pins
  the full catalogue digest. A fixture is not an assertion that the owner has
  approved a real catalogue. Current exact independent authority (not the
  catalogue object's claim) is separately required for the reviewed list and
  every admitted source. The current actor cannot be the listed reviewer.
  No implicit conversion from human free-form OrganizationRevision tags or
  from other taxonomy lists.
- The caller must explicitly select a single direct native original question,
  exact evidence row/digest, current canonical/evidence versions and a bounded
  nonempty character range. Attached/transcript/source-receipt copied evidence
  is deliberately denied until a separate exact-source contract is approved.
  Canonical scope/identity, independent EDIT boundary, current classification
  READ and AI (when applicable), independently pinned AI task/destination
  USE/PROCESS_CONTEXT for the case, catalogue, evidence and exact range are
  separate. No role or permission is added.
- Provider input includes only the selected literal window and permitted
  catalogue IDs/labels, no case identifiers or other user data. The shared
  process worker slot and deadline apply. Two current native authorization
  transactions surround the provider call; original authority, privacy and
  source pins are checked through the final boundary. No model output can
  supply a new label, text, ruling, source claim, action or trust grant.
- At most five distinct existing tag IDs with exact in-window Unicode
  character ranges. Empty is abstention, not evidence of irrelevance.
  Results are ephemeral and explicitly UNREVIEWED, never OrganizationRevision,
  CaseDecision, answer, publication, delivery or taxonomy changes. This is an
  input for a future independently authorized human review workflow.
- Native integration is a service, no endpoint or user-interface change.
  Production list management, signed provenance, real-provider authority and
  consent, quality/retention acceptance, durable review and HTTP/browser
  journeys remain external or later scoped requirements.

Verification labels: apps.ai_gateway.test_tag_contract (pure)
and apps.ai_gateway.test_tag_candidates (native synthetic PostgreSQL).

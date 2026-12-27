"""Independent immutable audit, retaining metadata after candidate clearance."""

import uuid

import django.db.models.deletion
from django.db import migrations, models

SQL = r"""
CREATE FUNCTION ai_rerank_audit_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prior ai_gateway_rerankauditentry%ROWTYPE;
BEGIN
 IF TG_OP <> 'INSERT' THEN
  RAISE EXCEPTION 'ai rerank audit immutable' USING ERRCODE='23514';
 END IF;
 IF NEW.canonical_payload::jsonb IS DISTINCT FROM to_jsonb(NEW)-ARRAY['canonical_payload','digest','created_at']
  OR NEW.digest<>encode(sha256(convert_to(NEW.canonical_payload,'UTF8')),'hex')
  OR NEW.context_digest !~ '^[a-f0-9]{64}$'
  OR NEW.batch_digest !~ '^[a-f0-9]{64}$'
  OR NEW.profile_digest !~ '^[a-f0-9]{64}$'
  OR NEW.task<>'CITATION_RERANK' OR NEW.task_version<>'citation-rerank.v1'
  OR NEW.prompt_version<>'citation-rerank-ids.v1' OR NEW.schema_version<>'citation-permutation.v1'
  OR NEW.provider_mode<>'SYNTHETIC'
  OR NEW.model_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
  OR NEW.model_version !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
  OR NEW.adapter_version !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
  OR (NEW.status='SUCCEEDED' AND NEW.rank_digest !~ '^[a-f0-9]{64}$')
  OR (NEW.status<>'SUCCEEDED' AND NEW.rank_digest<>'')
  OR NOT ((NEW.stage='ADMISSION' AND NEW.status='ADMITTED') OR
    (NEW.stage='FINAL' AND NEW.status IN ('SUCCEEDED','ABSTAINED','PROVIDER_FAILED','OUTPUT_REJECTED','REVOKED','ABORTED')))
 THEN RAISE EXCEPTION 'ai rerank audit invalid' USING ERRCODE='23514'; END IF;
 IF NOT EXISTS(SELECT 1 FROM ai_gateway_gatewayrun WHERE id=NEW.run_id AND task='CITATION_CANDIDATES')
 THEN RAISE EXCEPTION 'ai rerank original run required' USING ERRCODE='23514'; END IF;
 IF NEW.stage='FINAL' THEN
  SELECT * INTO prior FROM ai_gateway_rerankauditentry
   WHERE attempt_id=NEW.attempt_id AND stage='ADMISSION' FOR UPDATE;
  IF prior.id IS NULL OR
   to_jsonb(prior)-ARRAY['id','stage','status','rank_digest','canonical_payload','digest','created_at']
   IS DISTINCT FROM to_jsonb(NEW)-ARRAY['id','stage','status','rank_digest','canonical_payload','digest','created_at']
  THEN RAISE EXCEPTION 'ai rerank exact admission required' USING ERRCODE='23514'; END IF;
 END IF;
 IF NEW.stage='ADMISSION' OR NEW.status NOT IN ('REVOKED','ABORTED') THEN
  IF NOT EXISTS(SELECT 1 FROM ai_gateway_candidatebatch b
    JOIN ai_gateway_gatewayoutcome o ON o.run_id=b.run_id AND o.status='SUCCEEDED'
    WHERE b.run_id=NEW.run_id AND b.digest=NEW.batch_digest AND jsonb_array_length(b.entries)>0)
  THEN RAISE EXCEPTION 'ai rerank exact batch unavailable' USING ERRCODE='23514'; END IF;
 END IF;
 NEW.created_at:=statement_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER ai_rerank_audit_entry_guard BEFORE INSERT OR UPDATE OR DELETE
 ON ai_gateway_rerankauditentry FOR EACH ROW EXECUTE FUNCTION ai_rerank_audit_guard();
"""
REVERSE = """
DROP TRIGGER ai_rerank_audit_entry_guard ON ai_gateway_rerankauditentry;
DROP FUNCTION ai_rerank_audit_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("ai_gateway", "0002_integrity")]
    operations = [
        migrations.CreateModel(
            name="RerankAuditEntry",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("canonical_payload", models.TextField()),
                ("digest", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("attempt_id", models.UUIDField()),
                ("batch_digest", models.CharField(max_length=64)),
                ("context_digest", models.CharField(max_length=64)),
                ("task", models.CharField(max_length=32)),
                ("task_version", models.CharField(max_length=64)),
                ("prompt_version", models.CharField(max_length=64)),
                ("schema_version", models.CharField(max_length=64)),
                ("model_id", models.CharField(max_length=128)),
                ("model_version", models.CharField(max_length=128)),
                ("adapter_version", models.CharField(max_length=128)),
                ("provider_mode", models.CharField(max_length=16)),
                ("profile_digest", models.CharField(max_length=64)),
                ("stage", models.CharField(max_length=16)),
                ("status", models.CharField(max_length=24)),
                ("rank_digest", models.CharField(blank=True, max_length=64)),
                ("run", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="ai_gateway.gatewayrun")),
            ],
        ),
        migrations.AddConstraint(
            model_name="rerankauditentry",
            constraint=models.UniqueConstraint(fields=("attempt_id", "stage"), name="ai_rerank_audit_stage_unique"),
        ),
        migrations.RunSQL(SQL, REVERSE),
    ]

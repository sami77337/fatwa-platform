"""Exact immutable review observation. Current independent grants are service-only."""
import uuid

import django.db.models.deletion
from django.db import migrations, models


SQL = r"""
CREATE FUNCTION wa_review_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r written_archive_archiverecord%ROWTYPE; b written_archive_archivebatch%ROWTYPE;
        prev written_archive_archivereviewevent%ROWTYPE; body jsonb;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'written archive review immutable' USING ERRCODE='23514'; END IF;
 PERFORM pg_advisory_xact_lock(748663,1);
 SELECT * INTO r FROM written_archive_archiverecord WHERE id=NEW.record_id;
 IF NOT FOUND THEN RAISE EXCEPTION 'written archive review record missing' USING ERRCODE='23514'; END IF;
 SELECT * INTO b FROM written_archive_archivebatch WHERE id=r.batch_id;
 IF NOT FOUND OR NEW.namespace IS DISTINCT FROM r.namespace
 OR NEW.namespace IS DISTINCT FROM b.namespace
 OR NEW.producer_batch_id IS DISTINCT FROM b.producer_batch_id
 OR NEW.batch_digest IS DISTINCT FROM b.digest
 OR NEW.record_sha256 IS DISTINCT FROM r.record_sha256
 OR NEW.subject_id=b.subject_id
 OR NEW.provider_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
 OR NEW.subject_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
 OR NEW.auth_epoch !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'
 OR NEW.role NOT IN ('MUFTI','ORGANIZER','ORGANIZER_ADMIN')
 OR NEW.kind NOT IN ('TECHNICAL','EDITORIAL')
 OR NEW.finding NOT IN ('ISSUE_NOTED','NO_ISSUE_NOTED')
 OR NEW.sequence NOT BETWEEN 1 AND 8
 OR octet_length(NEW.canonical_payload) NOT BETWEEN 1 AND 4000
 OR NEW.digest<>encode(sha256(convert_to(NEW.canonical_payload,'UTF8')),'hex')
 THEN RAISE EXCEPTION 'written archive review invalid' USING ERRCODE='23514'; END IF;
 body:=to_jsonb(NEW)-ARRAY['canonical_payload','digest','created_at'];
 IF NEW.canonical_payload::jsonb IS DISTINCT FROM body
 THEN RAISE EXCEPTION 'written archive review seal invalid' USING ERRCODE='23514'; END IF;
 SELECT * INTO prev FROM written_archive_archivereviewevent WHERE record_id=NEW.record_id
 ORDER BY sequence DESC LIMIT 1;
 IF FOUND THEN
  IF NEW.sequence<>prev.sequence+1 OR NEW.previous_digest<>prev.digest
  THEN RAISE EXCEPTION 'written archive stale review chain' USING ERRCODE='23514'; END IF;
 ELSIF NEW.sequence<>1 OR NEW.previous_digest<>''
 THEN RAISE EXCEPTION 'written archive review chain invalid' USING ERRCODE='23514'; END IF;
 NEW.created_at:=statement_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER wa_review_guard BEFORE INSERT OR UPDATE OR DELETE ON written_archive_archivereviewevent
 FOR EACH ROW EXECUTE FUNCTION wa_review_guard();
"""

REVERSE = """
DROP TRIGGER wa_review_guard ON written_archive_archivereviewevent;
DROP FUNCTION wa_review_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("written_archive", "0002_integrity")]
    operations = [
        migrations.CreateModel(
            name="ArchiveReviewEvent",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("namespace", models.CharField(max_length=80)),
                ("producer_batch_id", models.CharField(max_length=80)),
                ("batch_digest", models.CharField(max_length=64)),
                ("record_sha256", models.CharField(max_length=64)),
                ("provider_id", models.CharField(max_length=128)),
                ("subject_id", models.CharField(max_length=128)),
                ("auth_epoch", models.CharField(max_length=64)),
                ("role", models.CharField(max_length=20)),
                ("kind", models.CharField(max_length=12)),
                ("finding", models.CharField(max_length=20)),
                ("sequence", models.PositiveIntegerField()),
                ("previous_digest", models.CharField(blank=True, max_length=64)),
                ("canonical_payload", models.TextField()),
                ("digest", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("record", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                            related_name="review_events", to="written_archive.archiverecord")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("record", "sequence"), name="wa_review_sequence"),
                models.CheckConstraint(condition=models.Q(("sequence__gte",1),("sequence__lte",8)),
                                       name="wa_review_bound"),
            ]},
        ),
        migrations.RunSQL(SQL, REVERSE),
    ]

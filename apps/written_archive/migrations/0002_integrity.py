"""Append-only exact-byte, exact-index guards; ZIP interpretation stays in the service."""
from django.db import migrations

SQL = r"""
CREATE FUNCTION wa_batch_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p jsonb; s jsonb; b jsonb;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'written archive immutable' USING ERRCODE='23514'; END IF;
 PERFORM pg_advisory_xact_lock(748663,1);
 IF NEW.namespace !~ '^[a-z0-9][a-z0-9_-]{0,79}$'
 OR NEW.producer_batch_id !~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$'
 OR NEW.raw_size NOT BETWEEN 1 AND 192000
 OR octet_length(NEW.raw)<>NEW.raw_size
 OR NEW.raw_sha256<>encode(sha256(NEW.raw),'hex')
 OR NEW.manifest_sha256 !~ '^[a-f0-9]{64}$'
 OR NEW.preview_sha256<>encode(sha256(convert_to(NEW.preview_payload,'UTF8')),'hex')
 OR NEW.scan_sha256<>encode(sha256(convert_to(NEW.scan_payload,'UTF8')),'hex')
 OR NEW.digest<>encode(sha256(convert_to(NEW.canonical_payload,'UTF8')),'hex')
 OR NEW.provider_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
 OR NEW.subject_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
 OR NEW.auth_epoch !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$'
 OR octet_length(NEW.preview_payload) NOT BETWEEN 1 AND 2097152
 OR octet_length(NEW.scan_payload) NOT BETWEEN 1 AND 16000
 OR octet_length(NEW.canonical_payload) NOT BETWEEN 1 AND 16000
 OR (SELECT count(*) FROM written_archive_archivebatch)>=32 THEN
  RAISE EXCEPTION 'written archive receipt invalid' USING ERRCODE='23514';
 END IF;
 b:=to_jsonb(NEW)-ARRAY['raw','preview_payload','scan_payload','canonical_payload','digest','created_at'];
 IF NEW.canonical_payload::jsonb IS DISTINCT FROM b THEN
  RAISE EXCEPTION 'written archive seal invalid' USING ERRCODE='23514'; END IF;
 p:=NEW.preview_payload::jsonb;
 s:=NEW.scan_payload::jsonb;
 IF jsonb_typeof(p) IS DISTINCT FROM 'object'
 OR NOT p ?& ARRAY['schema','batch_id','package_sha256','manifest_sha256','sources','assets','records','source_mapping_status','status','publication_authorized','scientific_approval','source_rights_verified']
 OR p-ARRAY['schema','batch_id','package_sha256','manifest_sha256','sources','assets','records','source_mapping_status','status','publication_authorized','scientific_approval','source_rights_verified']<>'{}'::jsonb
 OR p->>'source_mapping_status' IS DISTINCT FROM 'PRODUCER_ASSERTED_UNVERIFIED'
 OR p->>'schema' IS DISTINCT FROM 'written-fatwa-bundle-preview.v1'
 OR NEW.preview_schema IS DISTINCT FROM p->>'schema'
 OR p->>'package_sha256' IS DISTINCT FROM NEW.raw_sha256
 OR p->>'manifest_sha256' IS DISTINCT FROM NEW.manifest_sha256
 OR p->>'batch_id' IS DISTINCT FROM NEW.producer_batch_id
 OR p->>'status' IS DISTINCT FROM 'REVIEW_REQUIRED'
 OR p->'publication_authorized' IS DISTINCT FROM 'false'::jsonb
 OR p->'scientific_approval' IS DISTINCT FROM 'false'::jsonb
 OR p->'source_rights_verified' IS DISTINCT FROM 'false'::jsonb
 OR jsonb_typeof(p->'records') IS DISTINCT FROM 'array'
 OR jsonb_typeof(p->'sources') IS DISTINCT FROM 'array'
 OR jsonb_typeof(p->'assets') IS DISTINCT FROM 'array'
 OR jsonb_typeof(s) IS DISTINCT FROM 'object'
 OR NOT s ?& ARRAY['kind','durable_clearance','scanner','policy','files']
 OR s-ARRAY['kind','durable_clearance','scanner','policy','files']<>'{}'::jsonb
 OR s->>'kind' IS DISTINCT FROM 'EPHEMERAL_EXACT_SCAN_AT_INTAKE'
 OR s->'durable_clearance' IS DISTINCT FROM 'false'::jsonb
 OR jsonb_typeof(s->'scanner') IS DISTINCT FROM 'object'
 OR jsonb_typeof(s->'policy') IS DISTINCT FROM 'object'
 OR jsonb_typeof(s->'files') IS DISTINCT FROM 'array'
 THEN RAISE EXCEPTION 'written archive payload invalid' USING ERRCODE='23514'; END IF;
 IF NEW.record_count<>jsonb_array_length(p->'records')
 OR NEW.record_count NOT BETWEEN 1 AND 1000
 OR EXISTS(SELECT 1 FROM jsonb_array_elements(p->'records') r WHERE
      jsonb_typeof(r) IS DISTINCT FROM 'object'
      OR NOT r ?& ARRAY['id','title','category','source','question','answer','recording','citations','issues','status']
      OR r-ARRAY['id','title','category','source','question','answer','recording','citations','issues','status']<>'{}'::jsonb
      OR jsonb_typeof(r->'question') IS DISTINCT FROM 'array'
      OR jsonb_typeof(r->'answer') IS DISTINCT FROM 'array'
      OR jsonb_typeof(r->'citations') IS DISTINCT FROM 'array'
      OR jsonb_typeof(r->'issues') IS DISTINCT FROM 'array'
      OR jsonb_typeof(r->'id') IS DISTINCT FROM 'string'
      OR r->>'id' !~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$'
      OR r->>'status' IS DISTINCT FROM 'REVIEW_REQUIRED')
 OR NEW.record_count<>(SELECT count(DISTINCT r->>'id') FROM jsonb_array_elements(p->'records') r)
 OR jsonb_array_length(s->'files') NOT BETWEEN 2 AND 22
 OR s->'files'->0 IS DISTINCT FROM jsonb_build_array(NEW.raw_sha256,NEW.raw_size)
 OR jsonb_array_length(s->'files')<>jsonb_array_length(p->'sources')+jsonb_array_length(p->'assets')+2
 THEN RAISE EXCEPTION 'written archive index invalid' USING ERRCODE='23514'; END IF;
 NEW.created_at:=statement_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER wa_batch_guard BEFORE INSERT OR UPDATE OR DELETE ON written_archive_archivebatch
 FOR EACH ROW EXECUTE FUNCTION wa_batch_guard();

CREATE FUNCTION wa_record_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE b written_archive_archivebatch%ROWTYPE; r jsonb;
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'written archive immutable' USING ERRCODE='23514'; END IF;
 PERFORM pg_advisory_xact_lock(748663,1);
 SELECT * INTO b FROM written_archive_archivebatch WHERE id=NEW.batch_id FOR UPDATE;
 IF NOT FOUND OR NEW.namespace IS DISTINCT FROM b.namespace OR NEW.ordinal NOT BETWEEN 1 AND b.record_count
 OR NEW.source_row_id !~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$'
 OR NEW.record_sha256<>encode(sha256(convert_to(NEW.record_payload,'UTF8')),'hex')
 THEN RAISE EXCEPTION 'written archive row invalid' USING ERRCODE='23514'; END IF;
 r:=(b.preview_payload::jsonb->'records')->(NEW.ordinal-1);
 IF r->>'id' IS DISTINCT FROM NEW.source_row_id OR r IS DISTINCT FROM NEW.record_payload::jsonb
 THEN RAISE EXCEPTION 'written archive row binding invalid' USING ERRCODE='23514'; END IF;
 NEW.created_at:=statement_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER wa_record_guard BEFORE INSERT OR UPDATE OR DELETE ON written_archive_archiverecord
 FOR EACH ROW EXECUTE FUNCTION wa_record_guard();

CREATE FUNCTION wa_batch_complete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF (SELECT count(*) FROM written_archive_archiverecord WHERE batch_id=NEW.id)<>NEW.record_count
 THEN RAISE EXCEPTION 'written archive incomplete' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER wa_batch_complete AFTER INSERT ON written_archive_archivebatch
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION wa_batch_complete();
"""

REVERSE = """
DROP TRIGGER wa_batch_complete ON written_archive_archivebatch;
DROP TRIGGER wa_record_guard ON written_archive_archiverecord;
DROP TRIGGER wa_batch_guard ON written_archive_archivebatch;
DROP FUNCTION wa_batch_complete();
DROP FUNCTION wa_record_guard();
DROP FUNCTION wa_batch_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("written_archive", "0001_initial")]
    operations = [migrations.RunSQL(SQL, REVERSE)]

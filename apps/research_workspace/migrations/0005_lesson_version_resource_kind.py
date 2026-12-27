"""Align the item kind constraint with the native exact lesson-version collection type."""
from django.db import migrations


# Forward-only: restoring the earlier allowed kinds would make already-saved
# lesson-version entries incompatible with ordinary later updates.
SQL = r"""
CREATE OR REPLACE FUNCTION research_collection_item_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='UPDATE' AND (NEW.collection_id,NEW.resource,NEW.resource_sha256,NEW.created_at)
     IS DISTINCT FROM (OLD.collection_id,OLD.resource,OLD.resource_sha256,OLD.created_at) THEN
  RAISE EXCEPTION 'research source binding immutable' USING ERRCODE='23514';
 END IF;
 IF jsonb_typeof(NEW.resource)<>'object' OR NEW.resource->>'kind' NOT IN ('REFERENCE','TRANSCRIPT','KNOWLEDGE','APPROVED_FATWA','BOOK_VERSION','LESSON_VERSION')
 OR NEW.resource_sha256 !~ '^[a-f0-9]{64}$' THEN
  RAISE EXCEPTION 'research source binding invalid' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
"""


class Migration(migrations.Migration):
    dependencies = [("research_workspace", "0004_book_version_resource_kind")]
    operations = [migrations.RunSQL(SQL)]

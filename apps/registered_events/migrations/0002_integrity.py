"""Native bounded, immutable sequence; cryptographic replay stays in service."""
from django.db import migrations


SQL = r"""
CREATE FUNCTION re_ledger_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prior registered_events_eventledgerentry%ROWTYPE; b jsonb;
BEGIN
 IF TG_OP<>'INSERT' THEN
  RAISE EXCEPTION 'registered event immutable' USING ERRCODE='23514';
 END IF;
 PERFORM pg_advisory_xact_lock(371411,1);
 IF NEW.owner !~ '^synthetic-[a-zA-Z0-9_-]{1,80}$'
 OR NEW.stream !~ '^synthetic-[a-zA-Z0-9_-]{1,80}$'
 OR NEW.sequence NOT BETWEEN 1 AND 64
 OR NEW.event_id !~ '^[a-f0-9]{64}$'
 OR NEW.digest !~ '^[a-f0-9]{64}$'
 OR NEW.payload_sha256<>encode(sha256(convert_to(NEW.payload,'UTF8')),'hex')
 OR octet_length(NEW.payload) NOT BETWEEN 1 AND 4096
 OR NEW.action NOT IN ('CAPTURE','RESERVE','UNKNOWN','ACK')
 OR NEW.state NOT IN ('READY','AWAITING_ACK','UNKNOWN','ACKNOWLEDGED')
 THEN RAISE EXCEPTION 'registered event invalid' USING ERRCODE='23514'; END IF;
 b:=NEW.payload::jsonb;
 IF jsonb_typeof(b) IS DISTINCT FROM 'object'
 OR NOT b ?& ARRAY['schema','owner','stream','sequence','previous_digest','owner_revision',
                    'occurred_at','action','delivery','ack_body','ack_signature']
 OR b-ARRAY['schema','owner','stream','sequence','previous_digest','owner_revision',
            'occurred_at','action','delivery','ack_body','ack_signature']<>'{}'::jsonb
 OR b->>'schema' IS DISTINCT FROM 'fatwa.event-ledger-record.v1'
 OR b->>'owner' IS DISTINCT FROM NEW.owner
 OR b->>'stream' IS DISTINCT FROM NEW.stream
 OR b->'sequence' IS DISTINCT FROM to_jsonb(NEW.sequence)
 OR b->>'previous_digest' IS DISTINCT FROM NEW.previous_digest
 OR b->>'action' IS DISTINCT FROM NEW.action
 OR jsonb_typeof(b->'delivery') IS DISTINCT FROM 'object'
 OR b->'delivery'->>'event_id' IS DISTINCT FROM NEW.event_id
 OR b->'delivery'->>'state' IS DISTINCT FROM NEW.state
 THEN RAISE EXCEPTION 'registered event row binding invalid' USING ERRCODE='23514'; END IF;
 SELECT * INTO prior FROM registered_events_eventledgerentry
 WHERE stream=NEW.stream ORDER BY sequence DESC LIMIT 1 FOR UPDATE;
 IF FOUND THEN
  IF NEW.owner IS DISTINCT FROM prior.owner OR NEW.sequence<>prior.sequence+1
  OR NEW.previous_digest IS DISTINCT FROM prior.digest
  OR NOT (
    (NEW.action='CAPTURE' AND NEW.state='READY' AND prior.state='ACKNOWLEDGED'
     AND NEW.event_id<>prior.event_id)
    OR (NEW.action='RESERVE' AND NEW.state='AWAITING_ACK' AND prior.state='READY'
        AND NEW.event_id=prior.event_id)
    OR (NEW.action='UNKNOWN' AND NEW.state='UNKNOWN' AND prior.state='AWAITING_ACK'
        AND NEW.event_id=prior.event_id)
    OR (NEW.action='ACK' AND NEW.state='ACKNOWLEDGED'
        AND prior.state IN ('AWAITING_ACK','UNKNOWN') AND NEW.event_id=prior.event_id)
  )
  THEN RAISE EXCEPTION 'registered event sequence invalid' USING ERRCODE='23514'; END IF;
 ELSE
  IF NEW.sequence<>1 OR NEW.previous_digest<>'' OR NEW.action<>'CAPTURE' OR NEW.state<>'READY'
  OR (SELECT count(DISTINCT stream) FROM registered_events_eventledgerentry)>=32
  THEN RAISE EXCEPTION 'registered event first sequence invalid' USING ERRCODE='23514'; END IF;
 END IF;
 NEW.created_at:=statement_timestamp(); RETURN NEW;
END $$;
CREATE TRIGGER re_ledger_guard BEFORE INSERT OR UPDATE OR DELETE
 ON registered_events_eventledgerentry FOR EACH ROW EXECUTE FUNCTION re_ledger_guard();
"""

REVERSE = """
DROP TRIGGER re_ledger_guard ON registered_events_eventledgerentry;
DROP FUNCTION re_ledger_guard();
"""


class Migration(migrations.Migration):
    dependencies = [("registered_events", "0001_initial")]
    operations = [migrations.RunSQL(SQL, REVERSE)]

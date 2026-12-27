"""Internal normalized sidecar contract, NOT a parser for unseen index/reference files.
Caller-supplied sidecar file hashes/row locators and references remain assertions
until an adapter binds them to the actual source bytes; no network or database.
"""
import copy
import re
from .archive_word import ArchiveError, _require, _https, _video

DIGEST=re.compile(r'[a-f0-9]{64}\Z')
VIDEO_KEYS={'source_row_id','url','row_locator'}
CITATION_KEYS={'source_row_id','paragraph','start','end','anchor_text','source_name','source_locator','source_url','row_locator'}

def _bounded_text(value, label, limit=2000):
    _require(isinstance(value,str) and 0<len(value)<=limit and bool(value.strip()),'invalid_'+label)
    _require(not any(ord(ch)<32 and ch not in ('\t','\n','\r') for ch in value),'invalid_'+label)
    return value

def _sidecar(data,kind,keys):
    _require(isinstance(data,dict) and set(data)=={'file_sha256','kind','rows'} and data['kind']==kind,'wrong_sidecar_contract')
    _require(isinstance(data['file_sha256'],str) and DIGEST.fullmatch(data['file_sha256']) is not None,'missing_sidecar_file_digest')
    _require(isinstance(data['rows'],list) and len(data['rows'])<=10000,'sidecar_row_limit')
    locators=set()
    for row in data['rows']:
        _require(isinstance(row,dict) and set(row)==keys,'unexpected_sidecar_fields')
        _bounded_text(row['source_row_id'],'source_row_id',12)
        locator=_bounded_text(row['row_locator'],'row_locator',200)
        _require(locator not in locators,'duplicate_source_row_locator')
        locators.add(locator)
    return data['rows']

def reconcile(word,index,references):
    _require(isinstance(word,dict) and word.get('schema')=='written-fatwa-word-preview.v0' and word.get('publication_authorized') is False and word.get('scientific_approval') is False,'untrusted_word_preview')
    _require(isinstance(word.get('file_sha256'),str) and DIGEST.fullmatch(word['file_sha256']) is not None,'missing_word_file_digest')
    records=copy.deepcopy(word['records'])
    by_id={r['source_row_id']:r for r in records}
    _require(len(records)==len(by_id) and bool(records),'duplicate_or_missing_word_id')
    for r in records:
        _require(r['status']=='REVIEW_REQUIRED','invalid_word_review_status')
        r['scientific_references']=[]
    ix=_sidecar(index,'YOUTUBE_INDEX',VIDEO_KEYS)
    refs=_sidecar(references,'SCIENTIFIC_REFERENCES',CITATION_KEYS)
    _require(len({word['file_sha256'],index['file_sha256'],references['file_sha256']})==3,'distinct_input_file_digest_required')
    index_ids=set()
    for row in ix:
        id=row['source_row_id'];_require(id in by_id and id not in index_ids,'unknown_or_duplicate_index_id')
        index_ids.add(id)
        video=_video({'url':row['url']})
        doc=by_id[id]['recording']
        _require(video['video_id']==doc['video_id'] and video['start_seconds']==doc['start_seconds'],'recording_id_or_timestamp_mismatch')
        by_id[id]['recording_index']={**row,'status':'SUPPLIED_UNVERIFIED','sidecar_file_sha256':index['file_sha256']}
    _require(index_ids==set(by_id),'missing_index_rows')
    seen=set()
    for row in refs:
        id=row['source_row_id'];_require(id in by_id,'unknown_fatwa_reference_id')
        _require(type(row['paragraph']) is int and type(row['start']) is int and type(row['end']) is int,'invalid_citation_span')
        answer={p['paragraph']:p for p in by_id[id]['answer_paragraphs']}
        _require(row['paragraph'] in answer,'citation_not_in_answer_for_fatwa')
        text=answer[row['paragraph']]['text'];start,end=row['start'],row['end']
        _require(0<=start<end<=len(text) and text[start:end]==row['anchor_text'],'citation_text_mismatch')
        _bounded_text(row['source_name'],'source_name')
        _bounded_text(row['source_locator'],'source_locator')
        _https(row['source_url'])
        sig=(id,row['paragraph'],start,end,row['source_name'],row['source_locator'],row['source_url'])
        _require(sig not in seen,'duplicate_scientific_reference')
        seen.add(sig)
        by_id[id]['scientific_references'].append({**row,'status':'SUPPLIED_UNVERIFIED','sidecar_file_sha256':references['file_sha256']})
    for r in records:
        r['citation_status']='SUPPLIED_REFERENCES_REQUIRE_VERIFICATION' if r['scientific_references'] else 'MISSING_SCIENTIFIC_REFERENCES'
    return {'schema':'written-fatwa-three-way-preview.v0','namespace':word['namespace'],'inputs':{'word':word['file_sha256'],'index':index['file_sha256'],'scientific_references':references['file_sha256']},'sidecar_provenance':'CALLER_ASSERTED_PENDING_ACTUAL_FILE_ADAPTER','records':records,'status':'REVIEW_REQUIRED','publication_authorized':False,'scientific_approval':False,'source_rights_verified':False}

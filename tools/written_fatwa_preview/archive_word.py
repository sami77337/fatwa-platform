"""Bounded local preview of the supplied numbered, styled Word format.

No database, external requests, provider authentication, or publication. The
document's rendition is treated as the supplied edited answer, not a transcript
verified against the recording. External links are retained as unverified
metadata. A caller must keep the original bytes in an authorized private store.
"""
import hashlib
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, parse_qs

W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
R='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
REL='{http://schemas.openxmlformats.org/package/2006/relationships}'
MAX_DOC=10_000_000
MAX_UNCOMPRESSED=40_000_000
MAX_RECORDS=1000
MAX_PARAGRAPHS=20_000
MAX_PARAGRAPH_CHARS=40_000
HEADER=re.compile(r'فتوى رقم\s+([0-9]{1,12})\s*/\s*(\S(?:.*\S)?)\s*\Z')
NAMESPACE=re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\Z')
QUOTES=re.compile(r'«([^«»]+)»|﴿([^﴿﴾]+)﴾')

class ArchiveError(ValueError):
    """Input is missing, ambiguous, malformed, or outside this preview format."""

def _require(condition, message):
    if not condition: raise ArchiveError(message)

def _digest(value):
    return hashlib.sha256(value).hexdigest()

def _xml(z, name):
    try:
        raw=z.read(name)
        text=raw.decode('utf-8-sig', errors='strict')
        _require('<!DOCTYPE' not in text.upper() and '<!ENTITY' not in text.upper(),'unsupported_xml_declaration')
        return ET.fromstring(text)
    except (KeyError,UnicodeError,ET.ParseError,zipfile.BadZipFile) as e:
        raise ArchiveError('malformed_document_package') from e

def _https(target):
    _require(isinstance(target,str) and len(target)<=4096 and not any(c.isspace() or ord(c)<32 or ord(c)==127 for c in target),'unsafe_external_link')
    try:
        u=urlsplit(target)
        _require(u.scheme=='https' and bool(u.hostname) and u.username is None and u.password is None and u.port in (None,443),'unsafe_external_link')
    except ValueError as e: raise ArchiveError('unsafe_external_link') from e
    return u

def _rels(z):
    root=_xml(z,'word/_rels/document.xml.rels')
    _require(root.tag==REL+'Relationships','malformed_relationships')
    result={}
    seen=set()
    for rel in root:
        rid=rel.get('Id')
        _require(rel.tag==REL+'Relationship' and bool(rid) and rid not in seen,'duplicate_or_invalid_relationship')
        seen.add(rid)
        if rel.get('Type')==R[1:-1]+'/hyperlink':
            _require(rel.get('TargetMode')=='External','unsupported_link_target')
            url=rel.get('Target');_https(url)
            result[rid]=url
    return result

def _para(p,index,rels):
    style_node=p.find(W+'pPr/'+W+'pStyle')
    style=style_node.get(W+'val') if style_node is not None else None
    chunks=[];links=[];offset=0
    def emit(text):
        nonlocal offset
        chunks.append(text);offset+=len(text)
        _require(offset<=MAX_PARAGRAPH_CHARS,'paragraph_limit')
    def consume_run(run):
        for ch in run:
            if ch.tag==W+'rPr':continue
            if ch.tag==W+'t':emit(ch.text or '')
            elif ch.tag==W+'tab':emit('\t')
            elif ch.tag in {W+'br',W+'cr'}:
                _require(ch.get(W+'type') in (None,'textWrapping'),'unsupported_break_type')
                emit('\n')
            else:raise ArchiveError('unsupported_inline_content')
    for item in p:
        if item.tag in {W+'pPr',W+'bookmarkStart',W+'bookmarkEnd'}:continue
        if item.tag==W+'r':consume_run(item);continue
        if item.tag==W+'hyperlink':
            rid=item.get(R+'id');_require(rid in rels and item.get(W+'anchor') is None,'missing_or_internal_link')
            start=offset
            for child in item:
                _require(child.tag==W+'r','unsupported_hyperlink_content')
                consume_run(child)
            _require(offset>start,'empty_hyperlink')
            links.append({'paragraph':index,'start':start,'end':offset,'url':rels[rid],'relationship_id':rid})
            continue
        raise ArchiveError('unsupported_paragraph_content')
    text=''.join(chunks)
    for link in links:link['text']=text[link['start']:link['end']]
    return {'paragraph':index,'style':style,'text':text,'text_sha256':_digest(text.encode('utf-8')),'links':links}

def _video(anchor):
    url=anchor['url'];u=_https(url);q=parse_qs(u.query,keep_blank_values=True)
    if u.hostname in ('www.youtube.com','youtube.com','m.youtube.com') and u.path=='/watch':
        _require(len(q.get('v',[]))==1 and re.fullmatch(r'[\w-]{11}',q['v'][0],re.ASCII) is not None,'invalid_video_id')
        _require(len(q.get('t',[]))==1 and re.fullmatch(r'[0-9]{1,9}s?',q['t'][0]) is not None,'missing_or_invalid_recording_time')
        return {**anchor,'kind':'YOUTUBE_RECORDING_LINK','video_id':q['v'][0],'start_seconds':int(q['t'][0].removesuffix('s')),'status':'SUPPLIED_UNVERIFIED'}
    raise ArchiveError('unsupported_recording_link_format')

def read_archive(data, *, namespace):
    """Extract a transaction-free, read-only candidate manifest, all or nothing."""
    _require(isinstance(namespace,str) and NAMESPACE.fullmatch(namespace) is not None,'explicit_archive_namespace_required')
    _require(type(data) is bytes and 0<len(data)<=MAX_DOC,'document_size')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            items=z.infolist()
            _require(len(items)<=500 and len({i.filename for i in items})==len(items) and sum(i.file_size for i in items)<=MAX_UNCOMPRESSED,'package_limit_or_duplicate_entry')
            _require(all(not i.flag_bits&1 for i in items),'encrypted_package_not_supported')
            rels=_rels(z);root=_xml(z,'word/document.xml')
            _require(root.tag==W+'document','wrong_document_root')
            body=root.find(W+'body');_require(body is not None,'missing_body')
            ps=[]
            for item in body:
                if item.tag==W+'sectPr':continue
                _require(item.tag==W+'p','unsupported_document_body')
                ps.append(_para(item,len(ps)+1,rels))
                _require(len(ps)<=MAX_PARAGRAPHS,'paragraph_limit')
    except (zipfile.BadZipFile, RuntimeError, OSError) as e:
        raise ArchiveError('malformed_document_package') from e

    records=[]; current=None; ids=set()
    def finish():
        if current is None:return
        _require(current.get('title') and current.get('question') and current.get('answer_paragraphs'),'incomplete_record')
        answer=current['answer_paragraphs']
        _require(all(p['text'].strip() for p in answer),'empty_answer_paragraph')
        current['answer_text_sha256']=_digest('\n'.join(p['text'] for p in answer).encode('utf-8'))
        current['citation_links']=[{**link,'status':'SUPPLIED_UNVERIFIED','kind':'EXTERNAL_REFERENCE_LINK'} for p in answer for link in p['links']]
        current['quote_candidates']=[{'paragraph':p['paragraph'],'start':m.start(1 if m.group(1) is not None else 2),'end':m.end(1 if m.group(1) is not None else 2),'text':m.group(1) if m.group(1) is not None else m.group(2),'status':'UNCLASSIFIED_REVIEW_REQUIRED'} for p in answer for m in QUOTES.finditer(p['text'])]
        current['last_paragraph']=answer[-1]['paragraph']
        records.append(current)
        _require(len(records)<=MAX_RECORDS,'record_limit')
    for p in ps:
        header=HEADER.fullmatch(p['text'])
        if header:
            finish();id,category=header.groups()
            _require(id not in ids,'duplicate_source_row_id')
            _require(len(p['links'])==1 and p['links'][0]['text']==id,'recording_link_must_anchor_exact_id')
            ids.add(id)
            current={'source_row_id':id,'header':p,'category':category,'recording':_video(p['links'][0]),'first_paragraph':p['paragraph'],'answer_paragraphs':[],'status':'REVIEW_REQUIRED','original_sheikh_wording_status':'NOT_PROVIDED_AS_TRANSCRIPT'}
        elif current is None:
            raise ArchiveError('content_before_first_record')
        elif p['style']=='Heading1' and 'title' not in current and 'question' not in current:
            _require(bool(p['text'].strip()) and not p['links'],'invalid_title')
            current['title']=p
        elif p['style']=='سؤال' and 'title' in current and 'question' not in current:
            _require(bool(p['text'].strip()) and not p['links'],'invalid_question')
            current['question']=p
        elif p['style']=='جواب' and 'question' in current:
            current['answer_paragraphs'].append(p)
        else:raise ArchiveError('unexpected_paragraph_order_or_style')
    finish();_require(bool(records),'missing_records')
    return {'schema':'written-fatwa-word-preview.v0','namespace':namespace,'file_sha256':_digest(data),'file_size':len(data),'source_paragraph_count':len(ps),'records':records,'source_kind':'SUPPLIED_EDITED_DOCUMENT','publication_authorized':False,'source_rights_verified':False,'scientific_approval':False}

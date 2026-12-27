"""Private preview of the versioned, media-aware written-fatwa exchange ZIP.

No DB, extraction, networking, automatic source verification, or publication.
Original bytes must be retained by the authorized caller. Hashes bind exact
supplied bytes; a source locator is a producer assertion, not a verified mapping.
"""
import copy
import io
import json
import re
import stat
import warnings
import zipfile
from urllib.parse import parse_qs
from PIL import Image, UnidentifiedImageError

from .archive_word import ArchiveError, _require, _digest, _https

MAX_ZIP=64*1024*1024
MAX_TOTAL=128*1024*1024
MAX_MANIFEST=8*1024*1024
MAX_IMAGE=8*1024*1024
MAX_SOURCE=32*1024*1024
MAX_ENTRIES=2001
MAX_PIXELS=16_000_000
ID=re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z')
PATH=re.compile(r'(?:assets|sources)/[A-Za-z0-9][A-Za-z0-9_-]{0,79}\.[A-Za-z0-9]{1,10}\Z')
SOURCE_KINDS={'EDITED_FATWAS','YOUTUBE_INDEX','SCIENTIFIC_REFERENCES'}
IMAGE_FORMATS={'png':('PNG','image/png'),'jpg':('JPEG','image/jpeg'),'jpeg':('JPEG','image/jpeg')}


def _shape(value,fields,label):
    _require(type(value) is dict and set(value)==set(fields.split()),'invalid_'+label+'_fields')
    return value


def _list(value,limit,label):
    _require(type(value) is list and len(value)<=limit,'invalid_'+label+'_list')
    return value


def _id(value,label):
    _require(type(value) is str and ID.fullmatch(value) is not None,'invalid_'+label+'_id')
    return value


def _text(value,label,limit=2000,*,blank=False,nullable=False):
    if nullable and value is None:return value
    _require(type(value) is str and len(value)<=limit and (blank or bool(value.strip())),'invalid_'+label)
    _require(not any((ord(c)<32 and c not in '\n\r\t') or 0xD800<=ord(c)<=0xDFFF or ord(c)==127 for c in value),'invalid_'+label)
    return value


def _unique(value,seen,label):
    _require(value not in seen,'duplicate_'+label)
    seen.add(value)


def _json(data):
    def pairs(items):
        result={}
        for k,v in items:
            _require(k not in result,'duplicate_json_key')
            result[k]=v
        return result
    def invalid_constant(_):
        raise ArchiveError('nonfinite_json_number')
    try:
        return json.loads(data.decode('utf-8',errors='strict'),object_pairs_hook=pairs,parse_constant=invalid_constant)
    except ArchiveError:raise
    except (UnicodeError,ValueError,RecursionError) as e:raise ArchiveError('malformed_manifest') from e


def _members(z):
    infos=z.infolist()
    _require(0<len(infos)<=MAX_ENTRIES,'archive_entry_limit')
    total=0; names=set(); result={}
    for i in infos:
        name=i.orig_filename
        _require(i.filename==name and (name=='manifest.json' or PATH.fullmatch(name) is not None),'unsafe_archive_path')
        _unique(name.casefold(),names,'archive_path')
        kind=stat.S_IFMT(i.external_attr>>16)
        _require(not i.is_dir() and kind in (0,stat.S_IFREG) and not i.flag_bits&1,'unsupported_archive_entry')
        _require(i.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED),'unsupported_archive_compression')
        cap=MAX_MANIFEST if name=='manifest.json' else MAX_IMAGE if name.startswith('assets/') else MAX_SOURCE
        _require(0<i.file_size<=cap,'archive_member_size')
        total+=i.file_size;_require(total<=MAX_TOTAL,'archive_total_size')
        result[name]=i
    _require('manifest.json' in result,'missing_manifest')
    return result


def _read(z,info):
    # bounded read even if malformed headers lie about size; zipfile checks CRC
    with z.open(info) as f:
        b=f.read(info.file_size+1)
        _require(len(b)==info.file_size and not f.read(1),'archive_member_size_mismatch')
    return b


def _declare_path(path,id,prefix,members,used):
    _require(type(path) is str and PATH.fullmatch(path) is not None and path.startswith(prefix+'/'+id+'.') and path in members,'invalid_declared_path')
    _unique(path,used,'declared_path')
    return path


def _original_name(name):
    _text(name,'original_name',255)
    _require('/' not in name and '\\' not in name and not any(c in name for c in '\n\r\t'),'invalid_original_name')
    return name


def _source_ref(value,sources,*kinds):
    if value is None:return
    _shape(value,'source_id locator','source_ref')
    sid=_id(value['source_id'],'source')
    _require(sid in sources and sources[sid]['kind'] in kinds,'unknown_or_wrong_source_kind')
    _text(value['locator'],'source_locator',2000)


def _image(raw,path,*,pixel_budget=MAX_PIXELS):
    ext=path.rsplit('.',1)[1].lower()
    _require(ext in IMAGE_FORMATS,'unsupported_image_type')
    expected,media=IMAGE_FORMATS[ext]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw),formats=[expected]) as im:
                _require(im.format==expected and getattr(im,'n_frames',1)==1,'invalid_image_format')
                w,h=im.size
                _require(0<w<=8192 and 0<h<=8192 and w*h<=min(MAX_PIXELS,pixel_budget),'image_dimensions')
                im.verify()
            # verify() alone does not force decoding JPEG data.
            with Image.open(io.BytesIO(raw),formats=[expected]) as im: im.load()
    except ArchiveError:raise
    except (OSError,ValueError,SyntaxError,Image.DecompressionBombError,Image.DecompressionBombWarning,UnidentifiedImageError) as e:
        raise ArchiveError('invalid_image_bytes') from e
    return {'media_type':media,'width':w,'height':h}


def _link(value):
    _require(type(value) is str and '\\' not in value,'unsafe_external_link')
    return _https(value)


def _recording(value,sources,issues):
    if value is None:
        issues.add('MISSING_RECORDING');return None
    _shape(value,'url source','recording')
    _source_ref(value['source'],sources,'YOUTUBE_INDEX','EDITED_FATWAS')
    if value['source'] is None:issues.add('MISSING_RECORDING_SOURCE')
    u=_link(value['url'])
    try:q=parse_qs(u.query,keep_blank_values=True,max_num_fields=30)
    except ValueError as e:raise ArchiveError('invalid_recording_query') from e
    if u.hostname in ('www.youtube.com','youtube.com','m.youtube.com') and u.path=='/watch':
        _require(len(q.get('v',[]))==1,'invalid_recording_id')
        vid=q['v'][0]
    elif u.hostname=='youtu.be':
        _require('v' not in q,'ambiguous_recording_id')
        vid=u.path.removeprefix('/')
    else:raise ArchiveError('unsupported_recording_link')
    _require(re.fullmatch(r'[A-Za-z0-9_-]{11}',vid) is not None,'invalid_recording_id')
    _require(not u.fragment and 'start' not in q and len(q.get('t',[]))==1,'missing_or_ambiguous_recording_time')
    t=q['t'][0]
    _require(re.fullmatch(r'[0-9]{1,9}s?',t) is not None,'invalid_recording_time')
    return {**value,'video_id':vid,'start_seconds':int(t.removesuffix('s')),'status':'SUPPLIED_UNVERIFIED'}


def _blocks(value,seen,assets,used,issues):
    value=_list(value,2000,'blocks')
    _require(bool(value),'empty_content')
    meaningful=False
    for block in value:
        _require(type(block) is dict,'invalid_block')
        typ=block.get('type')
        if typ=='text':
            _shape(block,'id type text','text_block')
            _text(block['text'],'block_text',100000,blank=True)
            meaningful|=bool(block['text'].strip())
        elif typ=='image':
            _shape(block,'id type asset_id alt','image_block')
            aid=_id(block['asset_id'],'asset')
            _require(aid in assets,'unknown_image')
            used.add(aid);meaningful=True
            _text(block['alt'],'image_alt',2000,nullable=True)
            if block['alt'] is None:issues.add('MISSING_IMAGE_ALT')
            if assets[aid]['source'] is None:issues.add('MISSING_IMAGE_SOURCE')
        else:raise ArchiveError('unsupported_block_type')
        _unique(_id(block['id'],'block'),seen,'block_id')
    _require(meaningful,'empty_content')
    return value


def _citation(value,by_block,sources,seen,semantic_seen,issues):
    _shape(value,'id block_id start end quote source_name source_locator url source','citation')
    _unique(_id(value['id'],'citation'),seen,'citation_id')
    _text(value['source_name'],'citation_source_name')
    _text(value['source_locator'],'citation_source_locator',nullable=True)
    if value['source_locator'] is None:issues.add('MISSING_CITATION_LOCATOR')
    if value['url'] is None:issues.add('MISSING_CITATION_URL')
    else:_link(value['url'])
    _source_ref(value['source'],sources,'SCIENTIFIC_REFERENCES','EDITED_FATWAS')
    if value['source'] is None:issues.add('MISSING_CITATION_SOURCE')
    anchor=tuple(value[k] for k in ('block_id','start','end','quote'))
    if all(x is None for x in anchor):
        issues.add('UNANCHORED_CITATION')
    else:
        block,start,end,quote=anchor
        _id(block,'citation_block')
        _require(block in by_block and by_block[block]['type']=='text' and type(start) is int and type(end) is int,'invalid_citation_anchor')
        _text(quote,'citation_quote',100000)
        text=by_block[block]['text']
        _require(0<=start<end<=len(text) and text[start:end]==quote,'citation_text_mismatch')
    _unique((*anchor,value['source_name'],value['source_locator'],value['url']),semantic_seen,'citation')
    return {**value,'status':'SUPPLIED_UNVERIFIED'}


def read_bundle(data,*,native_pixel_budget=None):
    """Return review-only preview for one exact ZIP; fail entire malformed input."""
    _require(type(data) is bytes and 0<len(data)<=MAX_ZIP,'archive_size')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            members=_members(z)
            manifest_bytes=_read(z,members['manifest.json'])
            m=_shape(_json(manifest_bytes),'schema batch_id sources assets fatwas','manifest')
            _require(m['schema']=='written-fatwa-bundle.v1','unsupported_schema')
            batch=_id(m['batch_id'],'batch')
            declared={'manifest.json'}
            sources={}
            for s in _list(m['sources'],100,'sources'):
                _shape(s,'id kind path original_name','source')
                sid=_id(s['id'],'source')
                _require(sid not in sources and isinstance(s['kind'],str) and s['kind'] in SOURCE_KINDS,'duplicate_or_invalid_source')
                p=_declare_path(s['path'],sid,'sources',members,declared)
                _original_name(s['original_name'])
                raw=_read(z,members[p])
                sources[sid]={**s,'sha256':_digest(raw),'size':len(raw),'status':'SUPPLIED_UNVERIFIED'}
            assets={}
            remaining_pixels=native_pixel_budget
            _require(remaining_pixels is None or (type(remaining_pixels) is int and remaining_pixels>0),'invalid_pixel_budget')
            for a in _list(m['assets'],1500,'assets'):
                _shape(a,'id path original_name source','asset')
                aid=_id(a['id'],'asset');_require(aid not in assets,'duplicate_asset_id')
                p=_declare_path(a['path'],aid,'assets',members,declared)
                _original_name(a['original_name']);_source_ref(a['source'],sources,'EDITED_FATWAS')
                raw=_read(z,members[p])
                info=_image(raw,p,pixel_budget=MAX_PIXELS if remaining_pixels is None else remaining_pixels)
                if remaining_pixels is not None:remaining_pixels-=info['width']*info['height']
                assets[aid]={**a,**info,'sha256':_digest(raw),'size':len(raw),'status':'SUPPLIED_UNVERIFIED'}
            _require(declared==set(members),'undeclared_archive_member')
            ids=set(); used=set(); records=[]
            for r in _list(m['fatwas'],1000,'fatwas'):
                _shape(r,'id title category source question answer recording citations','fatwa')
                _unique(_id(r['id'],'fatwa'),ids,'fatwa_id')
                _text(r['title'],'title',5000);_text(r['category'],'category',2000,nullable=True)
                _source_ref(r['source'],sources,'EDITED_FATWAS')
                issues=set();blocks=set()
                if r['source'] is None:issues.add('MISSING_EDITED_SOURCE')
                if r['category'] is None:issues.add('MISSING_CATEGORY')
                q=_blocks(r['question'],blocks,assets,used,issues)
                a=_blocks(r['answer'],blocks,assets,used,issues)
                by_block={b['id']:b for b in q+a}
                recording=_recording(r['recording'],sources,issues)
                cids=set();semantic=set()
                citations=[_citation(c,by_block,sources,cids,semantic,issues) for c in _list(r['citations'],500,'citations')]
                if not citations:issues.add('MISSING_SCIENTIFIC_REFERENCES')
                records.append({**r,'recording':recording,'citations':citations,'issues':sorted(issues),'status':'REVIEW_REQUIRED'})
            _require(bool(records),'missing_fatwas')
            _require(used==set(assets),'unreferenced_asset')
    except ArchiveError:raise
    except (zipfile.BadZipFile,RuntimeError,OSError,TypeError,ValueError,OverflowError,NotImplementedError,RecursionError) as e:
        raise ArchiveError('malformed_bundle') from e
    return {'schema':'written-fatwa-bundle-preview.v1','batch_id':batch,'package_sha256':_digest(data),
            'manifest_sha256':_digest(manifest_bytes),'sources':list(sources.values()),'assets':list(assets.values()),
            'records':copy.deepcopy(records),'source_mapping_status':'PRODUCER_ASSERTED_UNVERIFIED',
            'status':'REVIEW_REQUIRED','publication_authorized':False,'scientific_approval':False,'source_rights_verified':False}


def main():
    """Structural summary without exposing manuscript contents or image bytes."""
    import argparse
    from collections import Counter
    from pathlib import Path
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip_path",type=Path)
    args=parser.parse_args()
    try:
        with args.zip_path.open("rb") as f:data=f.read(MAX_ZIP+1)
        p=read_bundle(data)
    except (ArchiveError,OSError) as exc:
        print(json.dumps({'status':'REJECTED','reason':str(exc) if isinstance(exc,ArchiveError) else 'unreadable_file'}))
        return 2
    print(json.dumps({
        'status':p['status'],'package_sha256':p['package_sha256'],
        'record_count':len(p['records']),'image_count':len(p['assets']),
        'source_count':len(p['sources']),
        'recording_count':sum(r['recording'] is not None for r in p['records']),
        'citation_count':sum(len(r['citations']) for r in p['records']),
        'issue_counts':dict(Counter(i for r in p['records'] for i in r['issues'])),
        'scientific_approval':False,'publication_authorized':False,'source_rights_verified':False
    },ensure_ascii=False,indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())

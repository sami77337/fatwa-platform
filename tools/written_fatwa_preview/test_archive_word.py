import unittest, zipfile, io, hashlib, json
from xml.sax.saxutils import escape, quoteattr
from .archive_word import read_archive, ArchiveError

W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
REL='http://schemas.openxmlformats.org/package/2006/relationships'
VIDEO='https://www.youtube.com/watch?v=abcdefghijk&t=12s'
SOURCE='https://example.org/source?page=6'
def run(t): return '<w:r><w:t xml:space="preserve">'+escape(t)+'</w:t></w:r>'
def link(id,t):return '<w:hyperlink r:id='+quoteattr(id)+'>'+run(t)+'</w:hyperlink>'
def para(style,parts):
 return '<w:p>'+ ('<w:pPr><w:pStyle w:val='+quoteattr(style)+'/></w:pPr>' if style else '')+parts+'</w:p>'
def row(n='000001',question='سؤالٌ',answer=None,head=None):
 return [para(None,run('فتوى رقم  ')+link('rId1',n)+run('     /     باب')) if head is None else head,
 para('Heading1',run('عنوان')),para('سؤال',run(question)),
 para('جواب',answer if answer is not None else run('نصٌّ «نقل» ')+link('rId2','مرجع')+run(' ﴿نص﴾'))]
def pack(ps, targets=None, extra=None):
 targets=targets or {'rId1':VIDEO,'rId2':SOURCE}
 document=f'<w:document xmlns:w="{W}" xmlns:r="{R}"><w:body>'+''.join(ps)+'<w:sectPr/></w:body></w:document>'
 rel=f'<Relationships xmlns="{REL}">'+''.join('<Relationship Id='+quoteattr(k)+' Type='+quoteattr(R+'/hyperlink')+' Target='+quoteattr(v)+' TargetMode="External"/>' for k,v in targets.items())+'</Relationships>'
 b=io.BytesIO()
 with zipfile.ZipFile(b,'w',compression=zipfile.ZIP_DEFLATED) as z:
  z.writestr('word/document.xml',document);z.writestr('word/_rels/document.xml.rels',rel)
  for name, data in (extra or {}).items():z.writestr(name,data)
 return b.getvalue()
class ArchiveTests(unittest.TestCase):
 def read(self,b):return read_archive(b,namespace='neutral-synthetic')
 def test_one_record_extracted(self):
  self.assertEqual(len(self.read(pack(row()))["records"]),1)
 def test_exact_content_and_provenance(self):
  raw=pack(row());result=self.read(raw);r=result['records'][0]
  self.assertEqual(result['file_sha256'],hashlib.sha256(raw).hexdigest())
  self.assertEqual(r['source_row_id'],'000001')
  self.assertEqual(r['question']['text'],'سؤالٌ')
  self.assertEqual(r['answer_paragraphs'][0]['text'],'نصٌّ «نقل» مرجع ﴿نص﴾')
  self.assertEqual(r['recording']['url'],VIDEO)
  self.assertEqual(r['recording']['start_seconds'],12)
  self.assertEqual(r['question']['paragraph'],3)
  self.assertEqual(r['answer_paragraphs'][0]['paragraph'],4)
  self.assertEqual(r['original_sheikh_wording_status'],'NOT_PROVIDED_AS_TRANSCRIPT')
  self.assertEqual(r['status'],'REVIEW_REQUIRED')
  self.assertEqual(r['citation_links'][0]['url'],SOURCE)
  self.assertEqual(r['citation_links'][0]['status'],'SUPPLIED_UNVERIFIED')
  link=r['citation_links'][0];self.assertEqual(r['answer_paragraphs'][0]['text'][link['start']:link['end']],'مرجع')
  self.assertEqual([q['text'] for q in r['quote_candidates']],['نقل','نص'])
  self.assertFalse(result['publication_authorized'])
  self.assertEqual(self.read(raw),result)
 def test_no_invented_reference_url(self):
  r=self.read(pack(row(answer=run('قال في «كتاب» نصًّا.'))))['records'][0]
  self.assertEqual(r['citation_links'],[])
  self.assertEqual(r['quote_candidates'][0]['status'],'UNCLASSIFIED_REVIEW_REQUIRED')
 def test_preserves_inline_tabs_and_breaks(self):
  r=self.read(pack(row(answer='<w:r><w:t>أ</w:t><w:tab/><w:t>ب</w:t><w:br/><w:t>ج</w:t></w:r>')))['records'][0]
  self.assertEqual(r['answer_paragraphs'][0]['text'],'أ\tب\nج')
 def test_multirecord_distinct_ids(self):
  r=self.read(pack(row()+row('000002')))
  self.assertEqual([x['source_row_id'] for x in r['records']],['000001','000002'])
 def test_duplicate_blocks_entire_import(self):
  with self.assertRaises(ArchiveError): self.read(pack(row()+row()))
 def test_wrong_header_hyperlink_label(self):
  head=para(None,run('فتوى رقم  000001 ')+link('rId1','wrong')+run(' / باب'))
  with self.assertRaises(ArchiveError):self.read(pack(row(head=head)))
 def test_unsafe_source_url_not_accepted(self):
  with self.assertRaises(ArchiveError):self.read(pack(row(),{'rId1':VIDEO,'rId2':'javascript:alert(1)'}))
 def test_missing_question_blocks(self):
  a=row();del a[2]
  with self.assertRaises(ArchiveError):self.read(pack(a))
 def test_unknown_body_content_blocks_not_silently_dropped(self):
  with self.assertRaises(ArchiveError):self.read(pack(row()+[para('Unknown',run('غير متوقع'))]))
 def test_unresolved_link_blocks(self):
  with self.assertRaises(ArchiveError):self.read(pack(row(),{'rId1':VIDEO}))
 def test_tracked_answer_rejected_instead_of_silent_filter(self):
  with self.assertRaises(ArchiveError):self.read(pack(row(answer='<w:ins>'+run('نص')+'</w:ins>')))
 def test_invalid_recording_time_no_invented_timestamp(self):
  with self.assertRaises(ArchiveError):self.read(pack(row(),{'rId1':'https://www.youtube.com/watch?v=abcdefghijk&t=abc','rId2':SOURCE}))
 def test_missing_archive_namespace(self):
  with self.assertRaises(ArchiveError):read_archive(pack(row()),namespace='')
if __name__=='__main__':unittest.main()

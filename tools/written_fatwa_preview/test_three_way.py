import copy, unittest
from .archive_word import read_archive,ArchiveError
from .test_archive_word import pack,row,VIDEO,SOURCE
from .three_way import reconcile
D1='a'*64; D2='b'*64
class ThreeWayTests(unittest.TestCase):
 def setup(self):
  return read_archive(pack(row()),namespace='neutral-synthetic')
 def video(self):
  return {'file_sha256':D1,'kind':'YOUTUBE_INDEX','rows':[{'source_row_id':'000001','url':VIDEO,'row_locator':'row 1'}]}
 def citation(self):
  return {'file_sha256':D2,'kind':'SCIENTIFIC_REFERENCES','rows':[{'source_row_id':'000001','paragraph':4,'start':5,'end':9,'anchor_text':'«نقل','source_name':'مرجع تجريبي','source_locator':'صفحة 6','source_url':SOURCE,'row_locator':'row 1'}]}
 def test_joins_three_without_approval(self):
  source=self.setup(); before=copy.deepcopy(source); r=reconcile(source,self.video(),self.citation())
  self.assertEqual(source,before)
  self.assertEqual(r['status'],'REVIEW_REQUIRED')
  self.assertEqual(len(r['records']),1)
  self.assertEqual(r['records'][0]['recording_index']['url'],VIDEO)
  self.assertEqual(r['records'][0]['scientific_references'][0]['source_url'],SOURCE)
  self.assertEqual(r['records'][0]['scientific_references'][0]['status'],'SUPPLIED_UNVERIFIED')
  self.assertFalse(r['publication_authorized'])
 def test_unknown_fatwa_id_rejected(self):
  q=self.citation();q['rows'][0]['source_row_id']='000002'
  with self.assertRaises(ArchiveError):reconcile(self.setup(),self.video(),q)
 def test_wrong_timestamp_rejected(self):
  v=self.video();v['rows'][0]['url']=VIDEO.replace('12s','13s')
  with self.assertRaises(ArchiveError):reconcile(self.setup(),v,self.citation())
 def test_duplicate_index_rejected(self):
  v=self.video();v['rows'].append(copy.deepcopy(v['rows'][0]))
  with self.assertRaises(ArchiveError):reconcile(self.setup(),v,self.citation())
 def test_duplicate_citation_rejected(self):
  c=self.citation();c['rows'].append(copy.deepcopy(c['rows'][0]))
  with self.assertRaises(ArchiveError):reconcile(self.setup(),self.video(),c)
 def test_wrong_exact_span_rejected(self):
  c=self.citation();c['rows'][0]['anchor_text']='غير مطابق'
  with self.assertRaises(ArchiveError):reconcile(self.setup(),self.video(),c)
 def test_missing_citations_flags_for_review(self):
  c=self.citation();c['rows']=[]
  r=reconcile(self.setup(),self.video(),c)
  self.assertEqual(r['records'][0]['citation_status'],'MISSING_SCIENTIFIC_REFERENCES')
  self.assertEqual(r['status'],'REVIEW_REQUIRED')
 def test_missing_recording_index_rejected(self):
  v=self.video();v['rows']=[]
  with self.assertRaises(ArchiveError):reconcile(self.setup(),v,self.citation())
 def test_unsafe_citation_url_rejected(self):
  c=self.citation();c['rows'][0]['source_url']='javascript:bad'
  with self.assertRaises(ArchiveError):reconcile(self.setup(),self.video(),c)
 def test_imported_approval_flag_rejected(self):
  c=self.citation();c['rows'][0]['approved']=True
  with self.assertRaises(ArchiveError):reconcile(self.setup(),self.video(),c)
 def test_swapped_input_identity_rejected(self):
  with self.assertRaises(ArchiveError):reconcile(self.setup(),self.citation(),self.video())
if __name__=='__main__':unittest.main()

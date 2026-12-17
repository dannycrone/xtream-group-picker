import unittest,tempfile,threading
from pathlib import Path
import app
class Tests(unittest.TestCase):
 def test_explicit_language_tags(self):
  for name in ['EN - Home Alone','4K-EN - Stick','4K-EN-DV - Film','UHD EN | Film']:self.assertTrue(app.english_title(name),name)
  for name in ['DE - Film','4K-ES-HDR - Film','PT - Film','4K-D+ - Film','Netflix Film','English Patient']:self.assertFalse(app.english_title(name),name)
 def make_picker(self):
  p=app.Picker.__new__(app.Picker);p.settings={'keep':['live-uk'],'hours':12,'movies':{'keep':None,'english_only':False},'series':{'keep':None,'english_only':False}};p.lock=threading.Lock();p.snapshot=None;p.result=None
  p.vod={'movies':{'groups':[{'category_id':'1','category_name':'Mixed'},{'category_id':'2','category_name':'Other'}],'items':[{'stream_id':1,'category_id':'1','name':'EN - Film'},{'stream_id':2,'category_id':'1','name':'DE - Film'},{'stream_id':3,'category_id':'2','name':'4K-EN - Other'}]}}
  return p
 def test_migration_preserves_full_vod(self):self.assertEqual(len(self.make_picker().vod_items('movies')),3)
 def test_category_and_language_intersection(self):
  p=self.make_picker();p.settings['movies']={'keep':['1'],'english_only':True};self.assertEqual([i['stream_id'] for i in p.vod_items('movies')],[1]);self.assertEqual(p.vod_state('movies')['groups'][0]['english_count'],1)
 def test_empty_selection_is_empty(self):
  p=self.make_picker();p.settings['movies']['keep']=[];self.assertEqual(p.vod_items('movies'),[])
 def test_save_preserves_live_without_fetch(self):
  p=self.make_picker();p.api=lambda **kw:self.fail('provider fetch during save')
  with tempfile.TemporaryDirectory() as folder:
   previous=app.SETTINGS;app.SETTINGS=Path(folder)/'picker.json'
   try:
    p.save({'keep':['live-uk'],'hours':12,'movies':{'keep':['1'],'english_only':True}})
    self.assertEqual(p.settings['keep'],['live-uk']);self.assertEqual(p.settings['series']['keep'],None);self.assertEqual(len(p.vod_items('movies')),1)
   finally:app.SETTINGS=previous
if __name__=='__main__':unittest.main()

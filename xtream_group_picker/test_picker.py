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
  p.vod["movies"]=app.pack_vod(p.vod["movies"])
  return p
 def test_migration_preserves_full_vod(self):self.assertEqual(len(list(self.make_picker().vod_items('movies'))),3)
 def test_category_and_language_intersection(self):
  p=self.make_picker();p.settings['movies']={'keep':['1'],'english_only':True};self.assertEqual([i['stream_id'] for i in p.vod_items('movies')],[1]);self.assertEqual(p.vod_state('movies')['groups'][0]['english_count'],1)
 def test_empty_selection_is_empty(self):
  p=self.make_picker();p.settings['movies']['keep']=[];self.assertEqual(list(p.vod_items('movies')),[])
 def test_save_preserves_live_without_fetch(self):
  p=self.make_picker();p.api=lambda **kw:self.fail('provider fetch during save')
  with tempfile.TemporaryDirectory() as folder:
   previous=app.SETTINGS;app.SETTINGS=Path(folder)/'picker.json'
   try:
    p.save({'keep':['live-uk'],'hours':12,'movies':{'keep':['1'],'english_only':True}})
    self.assertEqual(p.settings['keep'],['live-uk']);self.assertEqual(p.settings['series']['keep'],None);self.assertEqual(len(list(p.vod_items('movies'))),1)
   finally:app.SETTINGS=previous
class CacheTests(unittest.TestCase):
    def test_upgrade_refresh_failure_and_restart(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            with patch.multiple(app, DATA=data, SETTINGS=data/"picker.json",
                                SNAPSHOT=data/"snapshot.json.gz"):
                self.check_cache(data)

    def check_cache(self, data):
        options = dict(provider_url="https://example.invalid", provider_password="test",
                       player_password="example_test_123")
        groups = [dict(category_id="1", category_name="UK")]
        channels = [dict(category_id="1", epg_channel_id="abc")]
        guide = ('<tv source="Demo"><channel id="abc"/><programme channel="abc">'
                 '<title>Café</title></programme><programme channel="xyz"/></tv>')
        items = [dict(category_id=str(i%2), name="EN - Film", stream_id=i)
                 for i in range(600)]
        app.write(app.SETTINGS, dict(keep=["1"], hours=12))
        app.write(app.SNAPSHOT, dict(groups=groups, channels=channels, guide=guide))
        app.write(data/"vod.json.gz", dict(movies=dict(groups=groups, items=items)))
        picker = app.Picker(options)
        self.assertEqual(list(picker.vod_items("movies")), items)
        expected = picker.result
        root = app.ET.fromstring(expected[2])
        self.assertEqual(root.get("source"), "Demo")
        self.assertEqual(len(root.findall("programme")), 1)
        self.assertEqual(root.findtext("programme/title"), "Café")
        picker.api = lambda action: (groups if "categories" in action else
                                     channels if "live" in action else items)
        for payload in (guide.encode(), app.gzip.compress(guide.encode())):
            picker.fetch = lambda _: payload
            picker.refresh()
            self.assertEqual(picker.result, expected)
        picker.refresh_vod()
        picker.fetch = lambda _: b"<tv/>"
        with self.assertRaises(ValueError):
            picker.refresh()
        self.assertEqual(picker.result, expected)
        restarted = app.Picker(options)
        self.assertEqual(restarted.result, expected)
        self.assertEqual(list(restarted.vod_items("series", "1")), items[1::2])
        restarted.save(dict(keep=[], hours=12))
        self.assertEqual(len(app.ET.fromstring(restarted.result[2])), 0)

if __name__ == "__main__":
    unittest.main()

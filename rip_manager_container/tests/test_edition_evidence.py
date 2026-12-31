import unittest, tempfile
from pathlib import Path
from tv_edition_evidence import match,PADDING,PROFILES

class Test(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name)
        self.job={'title':'The Flash','year':2014,'media_type':'tv','barcode':'5051892205948','season':3,'disc':6}
        self.cat={'title':'The Flash','show_id':13,'episodes':[{'number':i,'title':f'Episode {i}'} for i in range(1,24)]}
        self.tracks=self.generate(3,6)
    def tearDown(self):self.tmp.cleanup()
    def generate(self,s,d):
        refs=PROFILES[(s,d)][2];dur=[x+PADDING for x in refs]
        values=[('B1_t00.mkv',sum(dur))]+[(f'C{i}_t{i:02}.mkv',x) for i,x in enumerate(dur,1)]+[('D1_t10.mkv',140.)]
        for name,sec in values:(self.folder/name).touch()
        return [{'path':name,'duration_seconds':sec,'title':''} for name,sec in values]
    def m(self):return match(self.job,self.folder,self.tracks,self.cat,lambda p:'25/1')
    def test_unique_match(self):
        a,e=self.m();self.assertEqual([x['number'] for x in a if x['role']=='episode'],[21,22,23]);self.assertEqual(len(a),len(self.tracks));self.assertIn('BBFC',e)
        self.assertEqual([x['path'] for x in a if x['role']=='archive_only'],['B1_t00.mkv']);self.assertEqual([x['path'] for x in a if x['role']=='extra'],['D1_t10.mkv'])
    def test_wrong_or_missing_barcode(self):
        for x in ['',None,'5051892212847']:
            self.job['barcode']=x;self.assertIsNone(self.m())
    def test_incorrect_show_year_disc_or_media(self):
        for k,x in [('year',2015),('disc',5),('media_type','movie'),('title','Flash')]:
            old=self.job[k];self.job[k]=x;self.assertIsNone(self.m());self.job[k]=old
        self.cat['show_id']=12;self.assertIsNone(self.m())
    def test_duration_swap(self):
        self.tracks[1]['duration_seconds'],self.tracks[2]['duration_seconds']=self.tracks[2]['duration_seconds'],self.tracks[1]['duration_seconds'];self.assertIsNone(self.m())
    def test_missing_or_corrupt_play_all(self):
        self.tracks[0]['duration_seconds']-=20;self.assertIsNone(self.m());self.tracks.pop(0);self.assertIsNone(self.m())
    def test_long_extra_or_tag_conflict(self):
        self.tracks[-1]['duration_seconds']=2420;self.assertIsNone(self.m());self.tracks[-1]['duration_seconds']=140;self.tracks[1]['title']='Wrong title';self.assertIsNone(self.m())
    def test_missing_episode_or_duplicate_track(self):
        old=self.tracks.pop(2);self.assertIsNone(self.m());self.tracks.insert(2,old);self.tracks.append(old);self.assertIsNone(self.m())
    def test_bad_fps_and_path(self):
        self.assertIsNone(match(self.job,self.folder,self.tracks,self.cat,lambda p:'30/1'));self.tracks[1]['path']='../C1_t01.mkv';self.assertIsNone(self.m())
    def test_equal_runtime_needs_identification(self):
        self.job.update(season=4,disc=3,barcode='5051892212847');self.tracks=self.generate(4,3);self.assertIsNone(self.m())
    def test_s4d4_unique(self):
        self.job.update(season=4,disc=4,barcode='5051892212847');self.tracks=self.generate(4,4);r=self.m();self.assertIsNotNone(r);self.assertEqual([x['number'] for x in r[0] if x['role']=='episode'],[15,16,17,18,19])
    def test_numerical_ambiguity_is_not_a_guess(self):
        self.job.update(season=4,disc=4,barcode='5051892212847');self.tracks=self.generate(4,4);self.tracks[4]['duration_seconds']=2440.5+PADDING;self.assertIsNone(self.m())
if __name__=='__main__':unittest.main()

import unittest, tempfile
from pathlib import Path
from unittest.mock import patch
import tv_episodes, tv_disc_evidence, tv_edition_evidence
from test_edition_evidence import Test

class Integration(unittest.TestCase):
 def test_auto_entry_path(self):
  fixture=Test();fixture.setUp()
  try:
   job,folder,tracks,cat=fixture.job,fixture.folder,fixture.tracks,fixture.cat
   with patch.object(tv_episodes.tv_specials,'_verified_disc',return_value=(job,folder,[])),patch.object(tv_episodes,'_tracks',return_value=tracks),patch.object(tv_episodes,'catalogue',return_value=cat),patch.object(tv_episodes,'match',return_value=None),patch.object(tv_disc_evidence,'match',return_value=None),patch.object(tv_edition_evidence,'match',side_effect=lambda j,f,t,c:tv_edition_evidence_real(j,f,t,c,probe=lambda p:'25/1')),patch.object(tv_episodes,'publish',return_value='published') as pub:
    self.assertEqual(tv_episodes.automatically_publish(99,job),'published'); args=pub.call_args.args;self.assertEqual(args[0],99);self.assertEqual([a['number'] for a in args[1] if a['role']=='episode'],[21,22,23]);pub.reset_mock();job['barcode']=None;self.assertIsNone(tv_episodes.automatically_publish(99,job));pub.assert_not_called()
  finally:fixture.tearDown()
tv_edition_evidence_real=tv_edition_evidence.match
if __name__=='__main__':unittest.main()

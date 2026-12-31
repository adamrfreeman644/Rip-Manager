import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import local_ai, tv_episodes, tv_subtitle_evidence
class TestAIEntry(unittest.TestCase):
 def test_review_only_and_retry(self):
  with tempfile.TemporaryDirectory() as td:
   f=Path(td);job={'title':'The Flash','year':2014,'season':4,'disc':3,'barcode':'5051892212847','media_type':'tv'};cat={'show_id':13,'url':'https://tvmaze.com/shows/13','episodes':[{'number':n,'title':f'Episode {n}','summary':'test'} for n in range(1,24)]};names=['x1.mkv','x2.mkv','x3.mkv','x4.mkv'];files=[{'path':n} for n in names]
   for n in names:(f/n).touch()
   calls=[]
   def model(messages,schema):
    data=json.loads(messages[1]['content']); es=data['files']; calls.append(len(es)); self.assertEqual([e['number'] for e in data['catalogue']['episodes']],[10,11,12,13,14]);
    if len(es)>1:return 'malformed'
    return json.dumps({'files':[{'path':es[0]['path'],'role':'episode','candidate_episode':10,'reason':'candidate only'}]})
   with patch.object(local_ai,'_folder',return_value=(f,job)),patch.object(local_ai,'_inventory',return_value=files),patch.object(local_ai,'plans',return_value=[]),patch.object(local_ai.archive,'file_metadata',return_value={'duration_seconds':2446}),patch.object(tv_episodes,'catalogue',return_value=cat),patch.object(tv_episodes,'dvd_context',return_value=[]),patch.object(tv_subtitle_evidence,'enrich'),patch.object(local_ai,'_call',side_effect=model),patch.object(local_ai,'_save') as save:
    plan=local_ai.propose('test',expected_folder=f)
    self.assertEqual(plan['rules_version'],4);self.assertEqual(plan['operations'],[]);self.assertEqual(len(plan['review']),4);self.assertEqual(sum(1 for n in calls if n==1),4);save.assert_called_once()
if __name__=='__main__':unittest.main()

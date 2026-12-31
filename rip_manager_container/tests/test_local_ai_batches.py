import unittest,json
from local_ai_batches import classify,catalogue_for_review
S={'type':'object','properties':{'files':{'items':{'properties':{'reason':{'type':'string'}}}}}}
class Test(unittest.TestCase):
 def setUp(self):
  self.job={'title':'The Flash','year':2014,'season':4,'disc':3,'barcode':'5051892212847'}
  self.cat={'show_id':13,'episodes':[{'number':n,'title':str(n),'summary':'a'*350} for n in range(1,24)],'dvd_orders':[{}]}
  self.evidence=[{'path':f'file{i}.mkv'} for i in range(7)]
 def test_edition_limit(self):
  a=catalogue_for_review(self.job,self.cat);self.assertEqual([e['number'] for e in a['episodes']],[10,11,12,13,14]);self.assertIn('expected_pal_seconds',a['episodes'][0]);self.assertEqual(len(a['episodes'][0]['summary']),180);self.assertEqual(len(self.cat['episodes']),23)
  self.job['barcode']=None;self.assertEqual(len(catalogue_for_review(self.job,self.cat)['episodes']),23)
 def test_batch(self):
  lens=[]
  def call(msgs,schema):
   es=json.loads(msgs[1]['content'])['files'];lens.append(len(es));return json.dumps({'files':[{'path':e['path'],'role':'episode','reason':'evidence','candidate_episode':10} for e in es]})
  out=classify(call,self.job,self.evidence,self.cat,S);self.assertEqual(lens,[3,3,1]);self.assertEqual(len(out['files']),7)
 def test_retry_and_unknown(self):
  calls=[]
  def call(msgs,schema):
   es=json.loads(msgs[1]['content'])['files'];calls.append(len(es))
   if len(es)>1:return 'bad JSON'
   if es[0]['path']=='file1.mkv':return 'bad JSON'
   return json.dumps({'files':[{'path':es[0]['path'],'role':'extra','reason':'short'}]})
  out=classify(call,self.job,self.evidence[:3],self.cat,S);self.assertEqual(len(out['files']),3);self.assertEqual(sum(x['role']=='unknown' for x in out['files']),1);self.assertLessEqual(len(calls),5)
 def test_outside_edition_or_injected_path(self):
  e=self.evidence[:1]
  def bad(msgs,schema):return json.dumps({'files':[{'path':e[0]['path'],'role':'episode','candidate_episode':19,'reason':'x'}]})
  self.assertEqual(classify(bad,self.job,e,self.cat,S)['files'][0]['role'],'unknown')
  def injected(msgs,schema):return json.dumps({'files':[{'path':'../other.mkv','role':'episode','reason':'x'}]})
  self.assertEqual(classify(injected,self.job,e,self.cat,S)['files'][0]['path'],e[0]['path'])
if __name__=='__main__':unittest.main()

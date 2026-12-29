import os, json, unittest, tempfile
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient


@patch.dict(os.environ, MC_LLM_BASE_URL='https://example.invalid/v1', MC_LLM_MODEL='test',
            MC_LLM_API_KEY='dummy', MC_LLM_MEMORY_CONTACTS='demo-alex')
class Joint(unittest.TestCase):
    def setUp(self):
        from backend.app import app, store
        self.store=store
        folder=tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        db=patch.object(store,'DB_PATH',os.path.join(folder.name,'memory.db'))
        db.start(); self.addCleanup(db.stop); store.init_db(reset=True)
        self.c=TestClient(app)
        self.post=patch('backend.ai.llm.httpx.post'); self.mock=self.post.start(); self.addCleanup(self.post.stop)
        self.reply=dict(kind='tentative',explicit='尝试',uncertain='时间',follow_up='何时？',highlight='',why='尽量')
        self.kw=dict(session_id=self.id(),mode='understand',text='我尽量',contact_id='demo-alex')

    def analyze(self,**kw):
        self.mock.return_value=httpx.Response(200,request=httpx.Request('POST','https://example.invalid'),json={'choices':[{'message':{'content':json.dumps(self.reply)}}]})
        return self.c.post('/analyze',json={**self.kw,**kw})

    def data(self):return json.loads(self.mock.call_args.kwargs['json']['messages'][1]['content'])

    def audio(self,flags=None):
        data=dict(status='ok',text='原文',segments=[],pauses=[dict(start_s=.5,end_s=1.15)],silent=False,duration_s=2.0,
                  pause_available=True,quality_flags=flags or [],vad_engine='silero_v6',acoustic_features={'private':123})
        with patch('backend.app.transcriber.transcribe',return_value=data):
            return self.c.post('/transcribe',data={'session_id':self.id(),'contact_id':'demo-alex'},files={'audio':('x.wav',b'x')}).json()['turn_id']

    def test_both(self):
        tid=self.audio(); self.reply['evidence_ids']=['p1','m1']
        r=self.analyze(turn_id=tid,share_memory=True,share_pauses=True)
        self.assertEqual(r.status_code,200,r.text); d=self.data()
        self.assertEqual(set(d),{'context','text','pauses','memory'})
        self.assertEqual(d['pauses'],[dict(id='p1',duration_ms=650)])
        self.assertEqual(set(d['memory'][0]),{'id','phrase','meaning','scene'})
        self.assertEqual(d['memory'][0]['phrase'],'我尽量');self.assertNotIn('alex',str(d).lower())
        self.assertEqual(r.json()['evidence_ids'],['p1','m1'])
        self.reply.pop('evidence_ids');self.analyze(turn_id=tid)
        self.assertEqual(set(self.data()),{'context','text'})

    def test_revoke(self):
        self.store.set_authorization('demo-alex',False);self.analyze(share_memory=True)
        self.assertNotIn('memory',self.data())

    def test_no_policy(self):
        os.environ.pop('MC_LLM_MEMORY_CONTACTS');self.analyze(share_memory=True)
        self.assertNotIn('memory',self.data())

    def test_pure_text(self):
        self.analyze(share_pauses=True,pauses=[{'start_s':0,'end_s':1}]);self.assertNotIn('pauses',self.data())

    def test_degraded(self):
        self.analyze(share_pauses=True,turn_id=self.audio(['LOW_CONTRAST']));self.assertNotIn('pauses',self.data())

    def test_invalid_reference(self):
        self.reply['evidence_ids']=['m1'];r=self.analyze(share_pauses=True,turn_id=self.audio());self.assertEqual(r.status_code,503)

    def test_switch(self):
        self.assertEqual(self.analyze(turn_id=self.audio(),contact_id='demo-bella').status_code,409);self.mock.assert_not_called()

    def test_deps(self):
        from backend.speech.start_speech import extras
        with patch.dict(os.environ,MC_SPEECH='sensevoice'):
            self.assertEqual(extras([]),[])
            self.assertTrue(any(p.startswith('opencc') for p in extras(['--benchmark','folder'])))

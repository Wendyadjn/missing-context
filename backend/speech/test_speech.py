import io
import json
import os
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from . import transcriber as t
from .benchmark import metrics, norm


def wav(value):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setparams((1,2,16000,0,'NONE',''))
        w.writeframes(value.to_bytes(2,'little')*16000)
    return buf.getvalue()


class TestSpeech(unittest.TestCase):
    def test_low_contrast_never_exposes_gap(self):
        def vad(raw, r):
            r.update(pause_available=True, pauses=[dict(start_s=.1,end_s=.6)])
            return True
        with patch.object(t, 'enrich', vad),patch.dict(os.environ, MC_VAD='silero'):
            r=t.transcribe(wav(800),engine='demo')
        self.assertIn('LOW_CONTRAST',r['quality_flags'])
        self.assertFalse(r['pause_available'])
        self.assertEqual(r['pauses'],[])

    def test_bad_and_silent(self):
        for data,status in [(b'bad','invalid'),(wav(0),'silent')]:
            r=t.transcribe(data,'旧稿',provider=lambda _: self.fail())
            self.assertEqual((r['status'],r['text'],r['pauses']),(status,'',[]))

    def test_failure_no_hint(self):
        def bad(_): raise TimeoutError
        with patch.dict(os.environ,MC_VAD='energy'):
            r=t.transcribe(wav(800),'旧稿',provider=bad)
        self.assertEqual((r['status'],r['text']),('asr_failed',''))

    def test_word_timestamps(self):
        from types import SimpleNamespace as NS
        import numpy as np
        token=NS(start=np.float64(.1),end=np.float64(.4),word='好')
        with patch('backend.speech.local_asr.whisper_model') as m, patch.object(t,'enrich',return_value=True):
            m.return_value.transcribe.return_value=([NS(text='好',words=[token])],None)
            r=t.transcribe(wav(800),engine='whisper')
        self.assertEqual(r['alignment'],'word')
        json.dumps(r,allow_nan=False)

    def test_numeric_and_negation(self):
        c=dict(expected_text='不是十五号，是五十号。',focus_tokens=['不是','五十号'])
        self.assertEqual(norm(c['expected_text']),norm('不是15號，是50號'))
        r=metrics(c,dict(status='ok',text='是十五号是五号'))
        self.assertFalse(r['numbers'])
        self.assertFalse(r['negation'])
        self.assertEqual(r['missed'],c['focus_tokens'])

    def test_no_fake_alignment(self):
        with patch.dict(os.environ,MC_VAD='energy'):
            r=t.transcribe(wav(800),provider=lambda _:dict(text='原话',alignment='none'))
        self.assertEqual(r['alignment'],'none')
        self.assertTrue(all(not s['text'] for s in r['segments']))


class ReviewChecks(unittest.TestCase):
    def test_invalid_suite_exits_with_report(self):
        from . import benchmark as bm
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{}):
            root=Path(tmp)
            cases=json.loads((bm.ROOT/'evaluation/speech_prompts.json').read_text(encoding='utf8'))
            ids=[c['id'] for c in cases['asr_benchmark']]
            ids.extend(c['id']+'_'+v for c in cases['prosody_contrast_pairs'] for v in 'AB')
            for name in ids:(root/(name+'.wav')).write_bytes(b'bad')
            real=bm.transcribe
            def probe(data,**kw):
                if data==b'bad':return real(data,**kw)
                return dict(status='ok',vad_engine='silero_v6')
            dest=root/'result.json'
            with patch.object(bm,'transcribe',probe),self.assertRaises(SystemExit) as cm:
                bm.main([tmp,'--out',str(dest)])
            self.assertTrue(cm.exception.code)
            out=json.loads(dest.read_text(encoding='utf8'))
            self.assertFalse(out['complete'])
            for engine in out['engines'].values():
                s=engine['summary']
                self.assertEqual(s['failed'],20)
                self.assertEqual(s['invalid_audio'],20)
                for k in ('cer','median_ms','mean_ms','p95_ms'):self.assertIsNone(s[k])

    def test_wrong_text_is_not_execution_failure(self):
        from . import benchmark as bm
        good=dict(status='ok',text='错',alignment='none',elapsed_ms=73,vad_engine='silero_v6',
                  pause_available=True,acoustic_features={'voiced_frames':20})
        with patch.object(bm,'transcribe',side_effect=[good,dict(status='asr_failed',elapsed_ms=1)]):
            s=bm.summary([bm.evaluate('whisper','asr_01',dict(expected_text='不',focus_tokens=['不']),b'x') for _ in range(2)])
        self.assertEqual((s['successful'],s['failed'],s['cer'],s['median_ms']),(1,1,1,73))

    def test_anchors_are_not_segments(self):
        token=dict(text='好',start_s=.3,end_s=.36)
        with patch.dict(os.environ,MC_VAD='energy'):
            r=t.transcribe(wav(800),provider=lambda _:dict(text='好',alignment='none',token_anchors=[token]))
        self.assertEqual(r['token_anchors'],[token])
        self.assertEqual(r['alignment'],'none')
        self.assertNotIn(token,r['segments'])

    def test_team_keeps_configuration_and_requires_consent(self):
        from .start_speech import configure_text
        with patch.dict(os.environ,MC_LLM_BASE_URL='https://example.invalid/v1',MC_LLM_API_KEY='dummy',MC_LLM_MODEL='test'):
            with patch('builtins.input',return_value='n'),self.assertRaises(SystemExit):configure_text(True)
            with patch('builtins.input',return_value='y'):configure_text(True)
            self.assertEqual(os.environ['MC_LLM_MODEL'],'test')
            configure_text(False)
            self.assertEqual(os.environ['MC_LLM_MODEL'],'')

    def test_interrupted_download(self):
        import tempfile,hashlib
        from .start_speech import download
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'weight'
            dest.with_name('weight.part').write_bytes(b'abc')
            reply=io.BytesIO(b'def');reply.status=206;reply.headers={'Content-Range':'bytes 3-5/6'}
            with patch('urllib.request.urlopen',return_value=reply) as mock:
                download('https://example.invalid/weight',dest,hashlib.sha256(b'abcdef').hexdigest())
            self.assertEqual(mock.call_args.args[0].get_header('Range'),'bytes=3-')
            self.assertEqual(dest.read_bytes(),b'abcdef')

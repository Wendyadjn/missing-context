"""python -m backend.speech.benchmark FOLDER --engines sensevoice whisper"""
import argparse
import json
import math
import os
from pathlib import Path
import re
from statistics import median,mean
import unicodedata

from .transcriber import transcribe
from functools import lru_cache

@lru_cache(maxsize=1)
def converter():
    from opencc import OpenCC
    return OpenCC("t2s")

ROOT = Path(__file__).resolve().parents[2]
DIGITS='零一二三四五六七八九'


def norm(s):
    def zh(match):
        n=int(match.group())
        if n<10: return DIGITS[n]
        return (DIGITS[n//10] if n>=20 else '')+'十'+(DIGITS[n%10] if n%10 else '')
    s=converter().convert(unicodedata.normalize('NFKC',s)).lower()
    s=re.sub(r'(?<![0-9])[1-9]?[0-9](?![0-9])',zh,s)
    return ''.join(c for c in s if c.isalnum())


def distance(a,b):
    prev=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        cur=[i]
        for j,y in enumerate(b,1):
            cur.append(min(cur[-1]+1,prev[j]+1,prev[j-1]+(x!=y)))
        prev=cur
    return prev[-1]


def metrics(case, result):
    ref=norm(case['expected_text'])
    hyp=norm(result['text']) if result['status']=='ok' else ''
    stats=dict(edits=distance(ref,hyp),chars=len(ref),focus_n=len(case['focus_tokens']),
               missed=[t for t in case['focus_tokens'] if norm(t) not in hyp])
    for key,pat in [('numbers',r'[零一二三四五六七八九十百两0-9]+'),('negation',r'[不没别]')]:
        x,y=re.findall(pat,ref),re.findall(pat,hyp)
        stats[key]=x==y if x else None
        stats[key+'_extra']=not x and bool(y)
    return stats


def summary(rows):
    from collections import Counter
    counts = Counter(row['result']['status'] for row in rows)
    successes = [row for row in rows if row['result']['status'] == 'ok']
    scored = [row for row in successes if 'scores' in row]
    scores = [row['scores'] for row in scored]
    times = sorted(row['result']['elapsed_ms'] for row in scored)
    gaps = [row['gap_presence_matches_instruction'] for row in rows
            if 'gap_presence_matches_instruction' in row]
    def fraction(key):
        values = [s[key] for s in scores if s[key] is not None]
        return [sum(values), len(values)]
    total = sum(s['focus_n'] for s in scores)
    return dict(total=len(rows), successful=len(successes), failed=len(rows)-len(successes),
        status_counts=dict(counts), invalid_audio=counts['invalid'], asr_failed=counts['asr_failed'],
        quality_degraded=sum(row['degraded'] for row in rows),
        gaps_matched=gaps.count(True), gaps_mismatched=gaps.count(False), gaps_unavailable=gaps.count(None),
        asr_n=len(scores), word_aligned=sum(row['result']['alignment']=='word' for row in scored),
        cer=round(sum(s['edits'] for s in scores)/sum(s['chars'] for s in scores),4) if scores else None,
        numbers=fraction('numbers'),negation=fraction('negation'),
        focus=[total-sum(len(s['missed']) for s in scores),total],
        mean_ms=round(mean(times),1) if times else None, median_ms=median(times) if times else None,
        p95_ms=times[math.ceil(len(times)*.95)-1] if times else None)


def evaluate(model, key, case, data):
    try:
        result=transcribe(data,engine=model)
    except Exception as exc:
        result=dict(status='execution_error',error=type(exc).__name__,quality_flags=[])
    if result['status']=='ok' and not result.get('text','').strip():
        result['status']='asr_failed'
    ok=result['status']=='ok'
    degraded=ok and (result.get('vad_engine')!='silero_v6' or not result.get('acoustic_features')
                     or not result.get('pause_available') or 'INSUFFICIENT_VOICING' in result.get('quality_flags',[]))
    row=dict(id=key,result=result,degraded=degraded)
    if key.startswith('asr_'):
        row['reference']=case['expected_text']
        if ok: row['scores']=metrics(case,result)
    else:
        available=ok and result.get('pause_available') and result.get('vad_engine')=='silero_v6'
        row['gap_presence_matches_instruction']=(bool(result['pauses'])==key.endswith('_B')) if available else None
    return row


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--engines',nargs='+',choices=['sensevoice','whisper','vosk'],default=['sensevoice','whisper'])
    parser.add_argument('--out',type=Path,default=ROOT/'.venv'/'speech-results.json')
    parser.add_argument('--repeats',type=int,default=1)
    args=parser.parse_args(argv)
    if not 1<=args.repeats<=50: parser.error('重复次数应为 1–50')
    if args.out.suffix.lower()!='.json': parser.error('请指定独立 JSON 报告路径')
    prompts=json.loads((ROOT/'evaluation/speech_prompts.json').read_text(encoding='utf8'))
    cases={c['id']:c for c in prompts['asr_benchmark']}
    for pair in prompts['prosody_contrast_pairs']:
        for ver in 'AB': cases[pair['id']+'_'+ver]=pair
    audio={}
    for file in args.folder.iterdir():
        if file.stem in cases and file.suffix.lower() in ('.wav','.webm','.m4a','.mp3','.ogg'):
            if file.stem in audio: raise SystemExit('重复编号：'+file.stem)
            audio[file.stem]=file.read_bytes()
    os.environ['MC_VAD']='silero'
    out={'missing':sorted(set(cases)-set(audio)),'repeats':args.repeats,'engines':{},'complete':False}
    failed=bool(out['missing'])
    ready=[]
    for model in dict.fromkeys(args.engines):
        try:
            warm=transcribe((Path(__file__).parent/'check.wav').read_bytes(),engine=model)
        except Exception as exc:
            warm={'status':'execution_error','error':type(exc).__name__}
        if warm['status']!='ok' or warm.get('vad_engine')!='silero_v6':
            out['engines'][model]={'warmup_failed':warm};failed=True;continue
        ready.append(model)
        out['engines'][model]={'rows':[], 'warmup_ms':warm.get('elapsed_ms')}
    for run in range(args.repeats):
        for idx,(key,case) in enumerate(cases.items()):
            if key not in audio: continue
            for model in (ready if (idx+run)%2==0 else reversed(ready)):
                row=evaluate(model,key,case,audio[key]);row['repeat']=run+1
                out['engines'][model]['rows'].append(row)
    for model in ready:
        entry=out['engines'][model]
        report=entry['summary']=summary(entry['rows'])
        if report['failed'] or report['quality_degraded'] or report['gaps_unavailable']:failed=True
        print(model,report,flush=True)
    out['complete']=not failed
    args.out.parent.mkdir(exist_ok=True,parents=True)
    args.out.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
    if failed: raise SystemExit('评测不完整：请查看报告的 missing、warmup_failed、failed 和 quality_degraded。')


if __name__=='__main__': main()

"""Drop-in speech middleware. Callable provider: canonical WAV bytes -> timed segments."""
import io
from .decoder import decode
from .acoustics import enrich
import os
import wave
import math
import time
from array import array
from sys import byteorder
from .local_asr import windows, vosk_cn, whisper_cn, sense_cn


def measure(raw, r):
    samples = array('h',raw)
    if byteorder!='little': samples.byteswap()
    levels=[]
    for i in range(0,len(samples)-159,160):
        frame=samples[i:i+160]
        levels.append(math.sqrt(sum(v*v for v in frame)/160))
    peak=max(levels)
    if peak<300:
        r['quality_flags'].append('LOW_LEVEL')
        r.update(silent=True,status='silent')
        r['notes'].append('音量过低，请靠近麦克风重录。')
        return
    noise=sorted(levels)[len(levels)//5]
    if noise*3>=peak:
        r['quality_flags'].append('LOW_CONTRAST')
        r['notes'].append('能量对比不足，无法可靠定位停顿。')
        return
    threshold=max(noise*3,peak*.1,80)
    active=[i for i,v in enumerate(levels) if v>threshold]
    # Suppress isolated short edge sounds before measuring internal gaps.
    blocks=[]
    for idx in active:
        if not blocks or idx-blocks[-1][-1]>5:
            blocks.append([])
        blocks[-1].append(idx)
    # Only trim the outer edges, never suppress quiet syllables inside speech.
    while blocks and len(blocks[0])<12:
        blocks.pop(0)
    while blocks and len(blocks[-1])<12:
        blocks.pop()
    active=[idx for group in blocks for idx in group]
    if not active:
        r['notes'].append('缺少稳定发声区间，停顿不可测。')
        return
    first=prev=active[0]
    for i in active[1:]:
        if (i-prev-1)*10>=250:
            end=round((prev+1)*.01,2)
            r['segments'].append(dict(start_s=round(first*.01,2),end_s=end,text=''))
            r['pauses'].append(dict(start_s=end,end_s=round(i*.01,2)))
            first=i
        prev=i
    r['segments'].append(dict(start_s=round(first*.01,2),end_s=round((prev+1)*.01,2),text=''))
    r['pause_available']=True


def transcribe(data, hint='', *, provider=None, engine=None):
    started=time.perf_counter()
    r=_run(data,hint,provider=provider,engine=engine)
    r['elapsed_ms']=round((time.perf_counter()-started)*1000)
    return r


def _run(data, hint='', *, provider=None, engine=None):
    mode = 'custom' if provider else (engine or os.getenv('MC_SPEECH','demo'))
    result = dict(text='', segments=[], pauses=[], duration_s=None, silent=False,
                  engine=mode, vad_engine=None, acoustic_features=None, notes=[], status='invalid', pause_available=False,
                  speech_regions=[], quality_flags=[], alignment='none', elapsed_ms=0)
    try:
        raw=decode(data)
        n=len(raw)//2
    except Exception as exc:
        result['quality_flags'].append('DECODER_MISSING' if isinstance(exc,ImportError) else 'DECODE_FAILED')
        result['notes'].append('无法读取：请用 0.25–30 秒的短音频并检查解码依赖。')
        return result
    result['duration_s'] = round(n/16000, 4)
    measure(raw,result)
    if result['silent']:
        return result
    result['speech_regions'] = [dict(start_s=q['start_s'],end_s=q['end_s']) for q in result['segments']]
    result['vad_engine']='energy'
    if (mode in ('sensevoice','whisper') or os.getenv('MC_VAD')=='silero') and not enrich(raw,result):
        return result
    if mode == 'demo':
        result.update(status='demo',text=hint.strip())
        result['notes'].append('演示字幕来自样例或手输；低能量区间来自录音。')
    else:
        buf=io.BytesIO()
        with wave.open(buf,'wb') as output:
            output.setparams((1,2,16000,0,'NONE',''))
            output.writeframes(raw)
        result['status']='asr_failed'
        try:
            fn = provider or {'windows':windows,'vosk':vosk_cn,'whisper':whisper_cn,'sensevoice':sense_cn}[mode]
            raw_result = fn(buf.getvalue())
            if isinstance(raw_result, dict):
                parts = raw_result.get('segments') or []
                text = raw_result.get('text', '').strip()
                unit = raw_result.get('alignment', 'segment')
            else:
                parts = list(raw_result)
                text = ''.join(p['text'] for p in parts).strip()
                unit = 'phrase' if mode=='windows' else 'segment'
            if not text:
                result['notes'].append('未识别到文字，请回听或手填。')
            else:
                result.update(text=text, status='ok')
                if unit=='none':
                    result['notes'].append('当前引擎只返回整句；可回听人声区间，不提供逐字对齐。')
                elif valid_times(parts, text, n/16000) and unit in ('phrase','word','segment'):
                    result.update(segments=parts, alignment=unit)
                else:
                    result['notes'].append('识别时间戳缺失或不可靠，仅显示可测量的声音区间。')
        except Exception as exc:
            result['notes'].append('转写失败（%s），请检查本机引擎或手动填写。'%type(exc).__name__)
    return result


def valid_times(parts, text, duration):
    try:
        prev = 0
        for part in parts:
            a,b = part['start_s'], part['end_s']
            if not prev <= a < b <= duration or not isinstance(part['text'],str):
                return False
            prev = b
        return ''.join(''.join(q['text'] for q in parts).split()) == ''.join(text.split())
    except (KeyError, TypeError, ValueError):
        return False

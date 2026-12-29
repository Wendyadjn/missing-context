"""Speech-only adapter for B's transcribe(data, hint). Times are seconds from WAV start."""
import io
from .decoder import decode
from .acoustics import enrich
import os
import wave
import math
import time
from array import array
from sys import byteorder
from .local_asr import MODEL, windows, vosk_cn, whisper_cn, sense_cn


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
    """Only explicit demo mode may copy a hint. ASR never uses the previous draft."""
    started = time.perf_counter()
    mode = 'custom' if provider is not None else (engine or os.getenv('MC_SPEECH', 'demo'))
    r = dict(text='', segments=[], pauses=[], duration_s=None, silent=False,
             engine=mode, vad_engine=None, acoustic_features=None, notes=[],
             status='invalid', pause_available=False, speech_regions=[], token_anchors=[],
             quality_flags=[], alignment='none', elapsed_ms=0)
    try:
        raw = decode(data)
    except Exception as exc:
        missing = isinstance(exc, ImportError)
        r['quality_flags'].append('DECODER_MISSING' if missing else 'DECODE_FAILED')
        r['notes'].append('缺少解码依赖 PyAV。' if missing else '无法解码，请使用 0.25–30 秒的短录音。')
        # B uses this legacy flag as the playback gate, not a physical silence label.
        r['silent'] = True
    else:
        _process(raw, hint, provider, r)
    # Match evaluation/speech_prompts.json, even if Silero located regions.
    if set(r['quality_flags']) & {'LOW_LEVEL','LOW_CONTRAST','NO_SPEECH_DETECTED','VAD_UNAVAILABLE'}:
        r.update(pause_available=False, pauses=[])
    if r['status'] == 'ok' and not r['pause_available'] and not any('停顿不可测' in n for n in r['notes']):
        r['notes'].append('停顿不可测，不代表没有停顿。')
    r['elapsed_ms'] = round((time.perf_counter() - started) * 1000)
    return r


def _process(raw, hint, provider, r):
    mode = r['engine']
    duration = len(raw) / 32000
    r['duration_s'] = round(duration, 4)
    measure(raw, r)
    if r['silent']:
        return
    r['speech_regions'] = [dict(start_s=q['start_s'], end_s=q['end_s']) for q in r['segments']]
    r['vad_engine'] = 'energy'
    if mode in ('sensevoice', 'whisper') or os.getenv('MC_VAD') == 'silero':
        if not enrich(raw, r):
            return
    if not r['pause_available']:
        r['notes'].append('停顿不可测，不代表没有停顿。')
    if mode == 'demo':
        r.update(status='demo', text=(hint or '').strip())
        r['notes'].append('演示模式：文字来自样例或手填，并非自动识别。')
    else:
        _recognize(raw, provider, duration, r)
    # B already displays notes. No new UI, endpoint, or reasoning hook required.
    f = r.get('acoustic_features') or {}
    pitch = (f.get('f0_hz') or {}).get('median')
    level = f.get('intensity_median_db')
    if pitch is not None:
        r['notes'].append(f'基频中位数 {pitch} Hz。')
    if level is not None:
        r['notes'].append(f'录音强度中位数 {level} dB（未校准）。')


def _recognize(raw, provider, duration, r):
    mode = r['engine']
    r['status'] = 'asr_failed'
    engines = {'windows': windows, 'vosk': vosk_cn, 'whisper': whisper_cn, 'sensevoice': sense_cn}
    fn = provider if provider is not None else engines.get(mode)
    if fn is None:
        return _fail(r, 'UNKNOWN_ENGINE', '转写引擎配置有误。')
    if mode == 'vosk' and not (MODEL / 'am' / 'final.mdl').is_file():
        return _fail(r, 'MODEL_MISSING', '未找到 Vosk 中文模型，请检查 models 目录。')
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as out:
        out.setparams((1, 2, 16000, 0, 'NONE', ''))
        out.writeframes(raw)
    try:
        res = fn(buf.getvalue())
        if isinstance(res, dict):
            text = res.get('text', '').strip()
            parts = res.get('segments') or []
            unit = res.get('alignment', 'segment')
        else:
            parts = list(res)
            text = ''.join(p['text'] for p in parts).strip()
            unit = 'phrase' if mode == 'windows' else 'segment'
    except ImportError:
        return _fail(r, 'DEPENDENCY_MISSING', '缺少所选引擎的依赖。')
    except FileNotFoundError:
        return _fail(r, 'MODEL_MISSING', '缺少模型文件或识别程序。')
    except Exception:
        return _fail(r, 'ASR_ERROR', '本机转写失败。')
    if not text:
        return _fail(r, 'EMPTY_TRANSCRIPT', '未识别到文字。')
    r.update(text=text, status='ok')
    if isinstance(res, dict) and valid_times(res.get('token_anchors'), text, duration):
        r['token_anchors'] = res['token_anchors']
    if unit in ('word','phrase','segment') and valid_times(parts, text, duration):
        r.update(alignment=unit, segments=[dict(text=p['text'], start_s=p['start_s'],
                                              end_s=p['end_s']) for p in parts])
    else:
        r['quality_flags'].append('UNALIGNED')
        r['notes'].append('无可靠文字对齐，时间轴仅供回听声音区间。')


def _fail(r, code, message):
    r['quality_flags'].append(code)
    r['notes'].insert(0, message + '未生成新字幕；请先核对或替换输入框中的原稿。')


def valid_times(parts, text, duration):
    if not isinstance(parts, (list, tuple)) or not parts:
        return False
    prev = 0
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get('text'), str):
            return False
        a, b = part.get('start_s'), part.get('end_s')
        if any(type(v) not in (int, float) for v in (a,b)) or not prev <= a < b <= duration:
            return False
        prev = b
    return ''.join(''.join(q['text'] for q in parts).split()) == ''.join(text.split())

"""Local observations only. All times refer to the uncut 16 kHz PCM."""

import functools
import hashlib
import os
from pathlib import Path


@functools.lru_cache(maxsize=1)
def _silero(path):
    import onnxruntime as ort
    if hashlib.sha256(path.read_bytes()).hexdigest() != '4cbf549b8326f60f80f2536d9eefeb450a9abe83365a098031c89719f1be17d2':
        raise ValueError('unexpected VAD asset')
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), opts, providers=['CPUExecutionProvider'])


def _regions(x):
    # Short utterances only. Same v6 ONNX input contract as faster-whisper 1.2.1.
    import numpy as np
    default = Path(__file__).resolve().parents[2]/'models'/'silero_vad_v6.onnx'
    path = Path(os.getenv('MC_VAD_MODEL') or default)
    if not path.is_file() and not os.getenv('MC_VAD_MODEL'):
        from importlib.util import find_spec
        spec = find_spec('faster_whisper')
        if spec and spec.origin:
            path = Path(spec.origin).parent/'assets'/'silero_vad_v6.onnx'
    session = _silero(path)
    frames = np.pad(x, (0, -len(x) % 512)).reshape(-1,512)
    inputs = np.zeros((len(frames),576),dtype=np.float32)
    inputs[:,64:] = frames
    inputs[1:,:64] = frames[:-1,-64:]
    state = np.zeros((1,1,128),dtype=np.float32)
    prob = session.run(None,dict(input=inputs,h=state,c=state.copy()))[0].reshape(-1)
    if len(prob) != len(frames): raise ValueError('unexpected VAD frame count')
    # Hysteresis: start at .5, end below .35 for >=200 ms. No trimming or padding.
    start = silence = None
    regions = []
    for i, value in enumerate(prob):
        pos = i*512
        if value >= .5:
            if start is None: start=pos
            silence=None
        elif value < .35 and start is not None:
            if silence is None: silence=pos
            if pos-silence >= 3200:
                if silence-start > 1536: regions.append((start/16000,silence/16000))
                start=silence=None
    if start is not None and len(x)-start > 1536:
        regions.append((start/16000,len(x)/16000))
    return regions


def _frames(series, values, regions):
    import numpy as np
    t=series.xs()
    mask=np.zeros(len(t),dtype=bool)
    for start,end in regions:
        mask |= (t>=start)&(t<end)
    return values[mask & np.isfinite(values)]


def prosody(x, regions):
    import numpy as np
    import parselmouth as pm
    sound=pm.Sound(x.astype('float64'),sampling_frequency=16000)
    pitch=sound.to_pitch(time_step=.01,pitch_floor=75,pitch_ceiling=500)
    intensity=sound.to_intensity(minimum_pitch=75,time_step=.01)
    f=_frames(pitch,pitch.selected_array['frequency'],regions)
    f=f[f>0]
    db=_frames(intensity,intensity.values[0],regions)
    out={'voiced_frames':len(f),'f0_hz':None,'intensity_median_db':None,
         'speech_duration_s':round(sum(b-a for a,b in regions),3)}
    if len(f)>=10:
        out['f0_hz']=dict(zip(['p10','median','p90'],[round(float(n),1) for n in np.percentile(f,[10,50,90])]))
    if len(db)>=10:
        out['intensity_median_db']=round(float(np.median(db)),1)
    return out


def enrich(raw,r):
    try:
        import numpy as np
        x=np.frombuffer(raw,dtype='<i2').astype('float32')/32768
        regions=_regions(x)
    except Exception as err:
        r['quality_flags'].append('VAD_UNAVAILABLE')
        r['notes'].append('Silero 不可用（%s），仅提供能量法估计。'%type(err).__name__)
        return True
    intervals=[dict(start_s=round(a,4),end_s=round(b,4)) for a,b in regions]
    gaps=[dict(start_s=round(b,4),end_s=round(c,4)) for (_,b),(c,_) in zip(regions,regions[1:]) if c-b>=.25]
    r.update(vad_engine='silero_v6',speech_regions=intervals,segments=[dict(t,text='') for t in intervals],
             pause_available=bool(intervals),pauses=gaps)
    if not intervals:
        r['quality_flags'].append('NO_SPEECH_DETECTED')
        r['notes'].append('未定位到人声，不显示声学证据。')
        r.update(status='no_speech',silent=True)
        return False
    try:
        r['acoustic_features']=prosody(x,regions)
        if r['acoustic_features']['f0_hz'] is None:
            r['quality_flags'].append('INSUFFICIENT_VOICING')
    except Exception as err:
        r['quality_flags'].append('PROSODY_UNAVAILABLE')
        r['notes'].append('音高与强度不可用（%s）。'%type(err).__name__)
    return True

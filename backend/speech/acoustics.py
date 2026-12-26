"""Local observations only. All times refer to the uncut 16 kHz PCM."""



def _regions(x):
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    opts = VadOptions(threshold=0.5, min_speech_duration_ms=96,
                      min_silence_duration_ms=200, speech_pad_ms=0)
    return [(s['start']/16000, s['end']/16000) for s in get_speech_timestamps(x, opts)]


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

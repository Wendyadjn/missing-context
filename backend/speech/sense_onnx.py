"""CPU adapter for ModelScope iic/SenseVoiceSmall-onnx, Mandarin short audio."""
import functools
import itertools
import os
import json
import re


@functools.lru_cache(maxsize=1)
def load(folder):
    import numpy as np
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(folder/'model_quant.onnx'), opts, providers=['CPUExecutionProvider'])
    tokens = json.loads((folder/'tokens.json').read_text(encoding='utf8'))
    cmvn = [np.fromstring(line.split('[')[1].split(']')[0], sep=' ', dtype=np.float32)
            for line in (folder/'am.mvn').read_text().splitlines() if line.startswith('<LearnRateCoef>')]
    if len(cmvn) != 2 or any(len(row) != 560 for row in cmvn):
        raise ValueError('SenseVoice CMVN mismatch')
    return session, tokens, cmvn


def recognize(folder, samples):
    import kaldi_native_fbank as knf
    import numpy as np
    session, tokens, (shift, scale) = load(folder)
    opts = knf.FbankOptions()
    opts.frame_opts.dither = 0
    opts.frame_opts.window_type = 'hamming'
    opts.mel_opts.num_bins = 80
    bank = knf.OnlineFbank(opts)
    bank.accept_waveform(16000, (samples*32768).tolist())
    bank.input_finished()
    frames = np.stack([bank.get_frame(i) for i in range(bank.num_frames_ready)])
    # LFR: stack seven frames every six frames, replicating at both edges.
    ix = np.arange(0, len(frames), 6)[:,None] + np.arange(-3,4)
    features = frames[ix.clip(0, len(frames)-1)].reshape(1,-1,560)
    features = ((features+shift)*scale).astype(np.float32)
    logits, lengths = session.run(None, {'speech':features,
        'speech_lengths':np.array([features.shape[1]],np.int32),
        'language':np.array([3],np.int32), 'textnorm':np.array([15],np.int32)})
    ids = logits[0,:int(lengths[0])].argmax(axis=-1)
    text = ''.join(tokens[i] for i,_ in itertools.groupby(ids) if i != 0)
    text = re.sub(r'<\|[^|]*\|>', '', text).replace('▁',' ').strip()
    # Optional CTC emission spans, NOT forced alignment or full word durations.
    if os.getenv('MC_SENSE_CTC') == '1':
        parts = emission_spans(ids, tokens, text, len(samples)/16000)
        if parts:
            return dict(text=text,segments=[],alignment='none',token_anchors=parts)
    return dict(text=text,segments=[],alignment='none')


def emission_spans(ids, tokens, text, duration):
    """For this export only: four metadata frames, LFR hop 6 x 10 ms.
    See QwenAudio/SenseVoice model.py and sherpa-onnx SenseVoice decoder.
    Greedy emissions locate a token, not its articulatory boundaries.
    """
    if len(ids)<=4 or not all(re.fullmatch(r'<\|[^|]*\|>',tokens[i]) for i in ids[:4]):
        return []
    pos=0
    spans=[]
    for token, frames in itertools.groupby(ids[4:]):
        start=pos
        pos+=sum(1 for _ in frames)
        if token==0:
            continue
        symbol=tokens[token]
        if symbol.startswith('<'):
            return []
        unit=symbol.replace('▁',' ').strip()
        if not unit:
            continue
        left=max(0, start*60-30)/1000
        right=min(duration,(pos*60-30)/1000)
        if right<=left:
            return []
        spans.append(dict(text=unit,start_s=left,end_s=right))
    if ''.join(p['text'] for p in spans)!=''.join(text.split()):
        return []
    return spans

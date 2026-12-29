"""Local speech recognizers. No prompt, history or network requests."""
import io, wave, os
import re
import base64
import functools
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
MODEL = HERE.parents[1] / 'models' / 'vosk-model-small-cn-0.22'


def windows(wav):
    proc = subprocess.run([str(HERE / 'WinSpeech.exe')], input=wav,
                          capture_output=True, timeout=45, check=True)
    parts = []
    for line in proc.stdout.splitlines():
        a, b, text = line.split(b'\t')
        parts.append(dict(start_s=int(a)/1e7, end_s=int(b)/1e7,
                          text=base64.b64decode(text).decode('utf-8')))
    return parts


@functools.lru_cache(maxsize=1)
def _model():
    from vosk import Model, SetLogLevel
    SetLogLevel(-1)
    return Model(str(MODEL))


def vosk_cn(wav):
    from vosk import KaldiRecognizer
    rec = KaldiRecognizer(_model(), 16000)
    rec.SetWords(True)
    chunks = []
    with wave.open(io.BytesIO(wav), 'rb') as src:
        while True:
            data = src.readframes(4000)
            if not data:
                break
            if rec.AcceptWaveform(data):
                chunks.append(json.loads(rec.Result()))
    chunks.append(json.loads(rec.FinalResult()))
    words = [dict(start_s=w.get('start'), end_s=w.get('end'), text=w['word'])
             for c in chunks for w in c.get('result', [])]
    text = ' '.join(c.get('text','') for c in chunks)
    text = re.sub(r'(?<=[一-鿿]) +(?=[一-鿿])', '', text).strip()
    return dict(text=text, segments=words, alignment='word')


@functools.lru_cache(maxsize=1)
def whisper_model():
    from faster_whisper import WhisperModel
    return WhisperModel(os.getenv('MC_WHISPER_MODEL','small'), device='cpu', compute_type='int8',cpu_threads=4)


def whisper_cn(wav):
    # Keep the input timeline intact. Acoustic measurements use the same uncut WAV.
    segments, _ = whisper_model().transcribe(io.BytesIO(wav), language='zh',
        word_timestamps=True, vad_filter=False, condition_on_previous_text=False, beam_size=3)
    parts = list(segments)
    text = ''.join(s.text for s in parts)
    if all(s.words for s in parts):
        words = [dict(start_s=float(w.start),end_s=float(w.end),text=w.word) for s in parts for w in s.words]
        return dict(text=text,segments=words,alignment='word')
    return dict(text=text,segments=[dict(start_s=float(s.start),end_s=float(s.end),text=s.text) for s in parts],alignment='phrase')


@functools.lru_cache(maxsize=1)
def sense_model():
    import sherpa_onnx
    folder=Path(os.getenv('MC_SENSE_DIR',str(MODEL.parent/'sensevoice')))
    if not all((folder/f).is_file() for f in ['model.int8.onnx','tokens.txt']):
        raise FileNotFoundError('Missing SenseVoice weights')
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(folder/'model.int8.onnx'), tokens=str(folder/'tokens.txt'),
        language='zh',use_itn=False,provider='cpu',num_threads=4)


def sense_cn(wav):
    import numpy as np
    with wave.open(io.BytesIO(wav),'rb') as reader:
        x=np.frombuffer(reader.readframes(reader.getnframes()),'<i2').astype('float32')/32768
    folder = Path(os.getenv('MC_SENSE_DIR', str(MODEL.parent/'sensevoice')))
    if (folder/'model_quant.onnx').is_file():
        from .sense_onnx import recognize
        return recognize(folder, x)
    model = sense_model()
    stream = model.create_stream()
    stream.accept_waveform(16000,x)
    model.decode_stream(stream)
    # Do not expose event/emotion labels. VAD regions are not word alignment.
    text=re.sub(r'<\|[^|]*\|>', '',stream.result.text).strip()
    return dict(text=text,segments=[],alignment='none')

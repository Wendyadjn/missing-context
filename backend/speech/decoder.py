import io
import wave


def decode(data):
    if not data or len(data)>10*1024*1024:
        raise ValueError('SIZE')
    if data[:4]==b'RIFF' and data[8:12]==b'WAVE':
        with wave.open(io.BytesIO(data),'rb') as w:
            n=w.getnframes()
            if not 0.25 <= n/w.getframerate() <= 30:
                raise ValueError('DURATION')
            if w.getparams()[:3]==(1,2,16000):
                raw=w.readframes(n)
                if len(raw)!=n*2: raise ValueError('TRUNCATED')
                return raw
        fmt='wav'
    elif data[4:8]==b'ftyp': fmt='mov'
    elif data.startswith(b'\x1aE\xdf\xa3'): fmt='matroska'
    elif data.startswith(b'OggS'): fmt='ogg'
    elif data.startswith(b'ID3') or data[:1]==b'\xff': fmt='mp3'
    else: raise ValueError('UNSUPPORTED')
    import av
    out=bytearray()
    def consume(frames):
        for frame in frames:
            if len(out)+frame.samples*2>960000: raise ValueError('DURATION')
            out.extend(bytes(frame.planes[0])[:2*frame.samples])
    with av.open(io.BytesIO(data),format=fmt,options={'protocol_whitelist':'pipe'}) as source:
        converter=av.AudioResampler(format='s16',layout='mono',rate=16000)
        for frame in source.decode(audio=0):
            consume(converter.resample(frame))
        consume(converter.resample(None))
    if len(out)<8000: raise ValueError('DURATION')
    return bytes(out)

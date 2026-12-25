"""语音输入与声学分析（组员 D 的模块）——样例版。

真实能力：读取浏览器上传的 WAV，用能量阈值找出说话区间和句内停顿（真实测量）。
模拟能力：文字转写。样例不带语音识别模型，文字来自演示样例或由用户在字幕框里校对。
D 接入 SenseVoice / faster-whisper 后，只需替换 `_asr()`，返回结构保持不变。
"""
import audioop
import io
import wave

FRAME_S = 0.03          # 每帧 30 毫秒
MIN_PAUSE_S = 0.25      # 句内静音超过 0.25 秒才算“停顿”


def _asr(data, hint):
    """模拟转写。返回 (文字, 是否为模拟)。"""
    return (hint or "").strip(), True


def _split_text(text, segments):
    """把整句文字按时长比例分到各个说话片段上，方便逐段回听。"""
    if not text or not segments:
        return
    tokens = text.split() if " " in text.strip() else list(text)
    sep = " " if " " in text.strip() else ""
    total = sum(s["end_s"] - s["start_s"] for s in segments) or 1.0
    idx, acc = 0, 0.0
    for i, seg in enumerate(segments):
        acc += seg["end_s"] - seg["start_s"]
        upto = len(tokens) if i == len(segments) - 1 else int(round(len(tokens) * acc / total))
        seg["text"] = sep.join(tokens[idx:upto])
        idx = upto


def transcribe(data, hint=""):
    text, is_mock = _asr(data, hint)
    result = {
        "text": text,
        "segments": [],
        "pauses": [],
        "duration_s": None,
        "silent": False,
        "engine": "mock-asr + energy-vad",
        "notes": [],
    }
    if is_mock:
        result["notes"].append("文字为模拟转写（演示用）；停顿和时间点是对你录音的真实测量。")

    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            nch, width, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(n)
    except (wave.Error, EOFError):
        result["notes"].append("无法解码音频（需要 WAV），本句不显示声音证据。")
        return result

    if nch > 1:
        raw = audioop.tomono(raw, width, 0.5, 0.5)
    duration = n / float(rate) if rate else 0.0
    result["duration_s"] = round(duration, 2)

    step = int(rate * FRAME_S) * width
    rms = [audioop.rms(raw[i:i + step], width) for i in range(0, len(raw) - step + 1, step)]
    if not rms:
        result["silent"] = True
        result["notes"].append("录音太短。")
        return result

    peak = max(rms)
    noise = sorted(rms)[int(len(rms) * 0.2)]
    if peak < 300:
        result["silent"] = True
        result["notes"].append("几乎是静音，请靠近麦克风重新录。")
        return result
    if noise > peak * 0.3:
        result["notes"].append("背景噪声较大，停顿检测可能不准。")

    thr = max(noise * 3, peak * 0.1, 80)
    voiced = [r > thr for r in rms]
    first = voiced.index(True)
    last = len(voiced) - 1 - voiced[::-1].index(True)

    seg_start, i = first, first
    while i <= last:
        if not voiced[i]:
            j = i
            while j <= last and not voiced[j]:
                j += 1
            if (j - i) * FRAME_S >= MIN_PAUSE_S:
                result["segments"].append({"start_s": round(seg_start * FRAME_S, 2), "end_s": round(i * FRAME_S, 2)})
                result["pauses"].append({"start_s": round(i * FRAME_S, 2), "end_s": round(j * FRAME_S, 2)})
                seg_start = j
            i = j
        else:
            i += 1
    result["segments"].append({"start_s": round(seg_start * FRAME_S, 2), "end_s": round((last + 1) * FRAME_S, 2)})
    _split_text(text, result["segments"])
    return result

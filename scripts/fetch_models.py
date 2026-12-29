"""下载部署所需的语音识别权重，并按 backend/speech/weights.json 校验 SHA-256（组员 B 负责部署）。

用法（仓库根目录）：
  python scripts/fetch_models.py                       # 默认 SenseVoice，下载到 models/sensevoice
  python scripts/fetch_models.py --engine sensevoice --dest /app/models/sensevoice

只下载、校验权重，不上传任何录音。下载逻辑复用语音模块（D）的 start_speech.download，
保证与 D 本地验收用的是同一份文件。
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.speech.start_speech import download, prepare_vad  # noqa: E402


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def fetch(engine, dest):
    prepare_vad(dest.parent / "silero_vad_v6.onnx")
    spec = json.loads((ROOT / "backend" / "speech" / "weights.json").read_text(encoding="utf-8"))[engine]
    dest.mkdir(parents=True, exist_ok=True)
    for name, expected in spec["files"].items():
        target = dest / name
        if target.is_file() and sha256(target) == expected:
            print("已存在且校验通过：", target, flush=True)
            continue
        url = "https://modelscope.cn/models/" + spec["repo"] + "/resolve/master/" + name
        print("下载", url, flush=True)
        download(url, target, expected)
        print(flush=True)
        if sha256(target) != expected:
            raise SystemExit("校验失败：" + name)
    print("权重就绪：", dest, flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--engine", default="sensevoice", choices=["sensevoice", "whisper"])
    p.add_argument("--dest", default=None)
    a = p.parse_args()
    fetch(a.engine, Path(a.dest) if a.dest else ROOT / "models" / a.engine)


if __name__ == "__main__":
    main()

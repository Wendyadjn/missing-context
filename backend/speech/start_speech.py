"""Start the repository's existing FastAPI application. Python 3.11/3.12 x64."""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NAME = 'vosk-model-small-cn-0.22'
SHA = '3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba'
CACHE = ROOT / '.venv' / 'mc-speech'


def setup():
    if sys.version_info[:2] not in [(3, 11), (3, 12)] or sys.maxsize < 2**32:
        raise RuntimeError('请使用 64 位 Python 3.11 或 3.12。')
    python = CACHE / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.exists():
        print('创建独立环境 .venv/mc-speech，首次安装需要联网。', flush=True)
        subprocess.run([sys.executable, '-m', 'venv', str(CACHE)], check=True)
    requirements = [ROOT / 'requirements.txt', HERE / 'requirements.txt']
    ident = hashlib.sha256(b'httpx>=0.27' + b'\n'.join(p.read_bytes() for p in requirements)).hexdigest()
    stamp = CACHE / 'installed.txt'
    if not stamp.exists() or stamp.read_text().strip() != ident:
        subprocess.run([str(python), '-m', 'pip', 'install', '-r', str(requirements[0]),
                        '-r', str(requirements[1]), 'httpx>=0.27'], check=True)
        stamp.write_text(ident)
    return subprocess.call([str(python), '-X', 'utf8', str(Path(__file__).resolve()), '--run'], cwd=ROOT)


def prepare_model(dest):
    if (dest / 'am/final.mdl').is_file() and (dest / 'graph/HCLr.fst').is_file():
        return
    if dest.exists():
        raise RuntimeError('模型目录不完整，请先移走再重试：' + str(dest))
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = 'https://alphacephei.com/vosk/models/' + NAME + '.zip'
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        archive = ROOT / (NAME + '.zip')
        if not archive.exists():
            print('首次下载 Vosk 中文模型约 44 MB。若网络失败，可手动下载到仓库根目录：', url, flush=True)
            archive = Path(work) / 'download.zip'
            with urllib.request.urlopen(url, timeout=90) as src, archive.open('wb') as dst:
                while True:
                    block = src.read(131072)
                    if not block:
                        break
                    dst.write(block)
                    print(f'\r{dst.tell()/1000000:.1f} MB', end='', flush=True)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA:
            raise RuntimeError('模型压缩包与已测版本不一致，已停止。请核对文件。')
        with zipfile.ZipFile(archive) as z:
            z.extractall(work)
        (Path(work) / NAME).rename(dest)


def run():
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    os.environ.update(MC_SPEECH='vosk', MC_VAD='silero')
    for k in ('MC_LLM_BASE_URL', 'MC_LLM_MODEL', 'MC_LLM_API_KEY'):
        os.environ[k] = ''  # local smoke run never needs a remote text model
    from backend.speech import transcriber, local_asr
    from fastapi.testclient import TestClient
    import uvicorn
    model = ROOT / 'models' / NAME
    if not model.exists():
        model = CACHE / NAME
    prepare_model(model)
    local_asr.MODEL = transcriber.MODEL = model
    print('\n自检：本机中文识别 + 人声定位 + 音高和强度…', flush=True)
    # Use the real route in an isolated, short-lived test session before serving.
    from backend.app import app, SESSIONS
    sid = '_local_speech_startup_probe_'
    with TestClient(app) as client:
        if client.get('/').status_code != 200:
            raise RuntimeError('网页入口不可用，请确认已下载整个仓库。')
        try:
            response = client.post('/transcribe', data={'session_id':sid},
                files={'audio':('check.wav',(HERE/'check.wav').read_bytes(),'audio/wav')})
            response.raise_for_status()
            result = response.json()
        finally:
            SESSIONS.pop(sid, None)
    if (result['status'] != 'ok' or not result['text'] or not result.get('turn_id')
            or result['vad_engine'] != 'silero_v6' or not result['acoustic_features']):
        raise RuntimeError('自检失败：' + ' '.join(result['notes'] + result['quality_flags']))
    print('自检字幕：', result['text'], '（参考：下午三点开会。字幕仍需核对）')
    if '--check' in sys.argv:
        return 0
    print('等 Uvicorn 启动后访问 http://127.0.0.1:8000 ，Ctrl+C 停止。')
    uvicorn.run(app, host='127.0.0.1', port=8000)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(run() if '--run' in sys.argv else setup())
    except Exception as exc:
        print('启动失败：',type(exc).__name__,str(exc), file=sys.stderr)
        sys.exit(1)

"""Start the repository's existing FastAPI application. Python 3.11/3.12 x64."""
from pathlib import Path
import hashlib
import os
import json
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


def extras(argv):
    names = {os.getenv('MC_SPEECH') or 'sensevoice'}
    packages=[]
    if '--benchmark' in argv:
        names = set(argv) & {'whisper','vosk','sensevoice'} if '--engines' in argv else {'sensevoice','whisper'}
        packages.append('opencc-python-reimplemented==0.1.7')
    if 'whisper' in names: packages.append('faster-whisper==1.2.1')
    if 'vosk' in names: packages.append('vosk==0.3.45')
    return packages


def setup():
    if sys.version_info[:2] not in [(3, 11), (3, 12)] or sys.maxsize < 2**32:
        raise RuntimeError('请使用 64 位 Python 3.11 或 3.12。')
    python = CACHE / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.exists():
        print('创建独立环境 .venv/mc-speech，首次安装需要联网。', flush=True)
        subprocess.run([sys.executable, '-m', 'venv', str(CACHE)], check=True)
    requirements = [ROOT / 'requirements.txt', HERE / 'requirements.txt']
    packages = extras(sys.argv)
    ident = hashlib.sha256(repr(packages).encode() + b'\n'.join(p.read_bytes() for p in requirements)).hexdigest()
    stamp = CACHE / 'installed.txt'
    if not stamp.exists() or stamp.read_text().strip() != ident:
        subprocess.run([str(python), '-m', 'pip', 'install', '-r', str(requirements[0]),
                        '-r', str(requirements[1]), *packages], check=True)
        stamp.write_text(ident)
    return subprocess.call([str(python), '-X', 'utf8', str(Path(__file__).resolve()), '--run', *sys.argv[1:]], cwd=ROOT)


def download(url, dest, digest):
    # Keep an incomplete file for retry. Restart if the server ignores Range.
    partial=dest.with_name(dest.name+'.part')
    for attempt in range(3):
        offset=partial.stat().st_size if partial.exists() else 0
        try:
            headers={'Range':f'bytes={offset}-'} if offset else {}
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers),timeout=90) as response:
                if response.status==206 and not response.headers.get('Content-Range','').startswith(f'bytes {offset}-'):
                    raise RuntimeError('下载区间不符，请核对模型地址')
                with partial.open('ab' if response.status==206 else 'wb') as dst:
                    while block:=response.read(1024*1024):
                        dst.write(block)
                        print(f'\r{dst.tell()/1000000:.1f} MB',end='',flush=True)
            with partial.open('rb') as src:
                verified=hashlib.file_digest(src,'sha256').hexdigest()==digest
            if verified:
                partial.replace(dest)
                return
        except OSError as exc:
            if getattr(exc,'code',None)==416:partial.unlink(missing_ok=True)
            if attempt==2:raise
    partial.unlink(missing_ok=True)
    raise RuntimeError('下载不完整或模型版本不同，已停止，未加载该权重。')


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
            archive=dest.parent/(NAME+'.zip')
            download(url, archive, SHA)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA:
            raise RuntimeError('模型压缩包与已测版本不一致，已停止。请核对文件。')
        with zipfile.ZipFile(archive) as z:
            z.extractall(work)
        (Path(work) / NAME).rename(dest)


def prepare_vad(dest):
    # Only read the v6 data file from the verified MIT-licensed distribution.
    digest='4cbf549b8326f60f80f2536d9eefeb450a9abe83365a098031c89719f1be17d2'
    if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest()==digest: return
    dest.parent.mkdir(exist_ok=True,parents=True)
    wheel=dest.parent/'vad-source.whl'
    download('https://files.pythonhosted.org/packages/05/99/49ee85903dee060d9f08297b4a342e5e0bcfca2f027a07b4ee0a38ab13f9/faster_whisper-1.2.1-py3-none-any.whl',wheel,
             '79a66ad50688c0b794dd501dc340a736992a6342f7f95e5811be60b5224a26a7')
    with zipfile.ZipFile(wheel) as src:
        raw=src.read('faster_whisper/assets/silero_vad_v6.onnx')
        if hashlib.sha256(raw).hexdigest()!=digest: raise RuntimeError('VAD 权重校验失败')
        (dest.parent/'faster-whisper-LICENSE.txt').write_bytes(src.read('faster_whisper-1.2.1.dist-info/LICENSE'))
    dest.write_bytes(raw)
    wheel.unlink()


def prepare_asr(engine):
    if engine=='vosk':
        from backend.speech import transcriber, local_asr
        folder=ROOT/'models'/NAME
        if not folder.exists(): folder=CACHE/NAME
        prepare_model(folder)
        local_asr.MODEL=transcriber.MODEL=folder
        return
    env={'sensevoice':'MC_SENSE_DIR','whisper':'MC_WHISPER_MODEL'}[engine]
    if os.getenv(env):
        if not Path(os.environ[env]).is_dir(): raise RuntimeError('本地模型路径无效: '+env)
        return
    spec=json.loads((HERE/'weights.json').read_text(encoding='utf8'))[engine]
    folder=CACHE/engine
    folder.mkdir(parents=True,exist_ok=True)
    for name,expected in spec['files'].items():
        dest=folder/name
        if dest.is_file():
            with dest.open('rb') as src:
                if hashlib.file_digest(src,'sha256').hexdigest()==expected: continue
        url='https://modelscope.cn/models/'+spec['repo']+'/resolve/master/'+name
        print('首次下载模型（不上传录音）',url,flush=True)
        download(url,dest,expected)
    os.environ[env]=str(folder)


def configure_text(team):
    if not team:
        # This runs only in the launcher's child process. dotenv will not override it.
        for key in ('MC_LLM_BASE_URL','MC_LLM_MODEL','MC_LLM_API_KEY'):
            os.environ[key]=''
        print('本地模式：语境分析仅用规则。用 --team 保留团队配置。')
        return
    from backend.ai import llm
    if llm.enabled():
        print('团队模式：分析时将向配置的服务发送文字及前文，可能扣费；不发原声。')
        if input('确认启用团队文本模型？输入 y：').strip().lower()!='y':
            raise SystemExit('未授权，启动已取消。')
    else:
        print('团队模式：未配置文本模型，使用本地规则。')


def run():
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    if '--benchmark' not in sys.argv and set(sys.argv[1:])-{'--run','--check','--team'}:
        raise SystemExit('可用参数：--team、--check 或 --benchmark <目录>')
    engine=os.environ.get('MC_SPEECH') or 'sensevoice'
    os.environ.update(MC_SPEECH=engine, MC_VAD='silero')
    vad=Path(os.getenv('MC_VAD_MODEL') or CACHE/'silero_vad_v6.onnx')
    prepare_vad(vad)
    os.environ['MC_VAD_MODEL']=str(vad)
    if '--benchmark' in sys.argv:
        from backend.speech import benchmark
        if '--team' in sys.argv:raise SystemExit('评测不能启用团队文本模型')
        for key in ('sensevoice','whisper','vosk'):
            if key in sys.argv or ('--engines' not in sys.argv and key!='vosk'): prepare_asr(key)
        sys.argv.remove('--run')
        sys.argv.remove('--benchmark')
        benchmark.main()
        return 0
    if engine not in ('sensevoice','whisper','vosk'):
        raise RuntimeError('请选择 MC_SPEECH=sensevoice、whisper 或 vosk')
    configure_text('--team' in sys.argv)
    from fastapi.testclient import TestClient
    import uvicorn
    prepare_asr(engine)
    print("本地转写：", engine)
    print('\n自检：本机中文识别 + 人声定位 + 音高和强度…', flush=True)
    # Use the real route in an isolated, short-lived test session before serving.
    from backend.app import app, SESSIONS, SPEECH_STATUS
    app.state.speech_prechecked=True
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
    SPEECH_STATUS.update(ready=True,detail=result['text'])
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

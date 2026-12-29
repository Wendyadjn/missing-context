"""Missing Context 跨电脑一键自举启动器（组员 B 负责）。

用途：
  1. 自动创建并维护项目本地 `.venv` 虚拟环境，按指纹增量安装依赖（默认失败时自动回退清华镜像源）。
  2. 若缺少 `.env`，自动从 `.env.example` 生成一份空模板（默认离线规则即可运行，填好密钥即接入大模型）。
  3. 启动前执行 `/health` 与首页静态资源自检，确保服务健康后再自动打开浏览器。

用法：
  python run.py                  # 默认开发预览模式（端口 8000，支持代码修改热重载并自动打开浏览器）
  python run.py --no-browser     # 仅启动服务，不自动弹浏览器
  python run.py --no-reload      # 生产/演示稳定模式（单进程 --workers 1，关闭热重载）
  python run.py --port 7860      # 指定端口
  python run.py --check          # 仅安装依赖并跑通自检后退出（用于部署或新电脑验收）
  python run.py --speech         # 转交语音模块启动器（需 64 位 Python 3.11/3.12，自动准备本地 ASR 模型）
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
REQ_FILE = ROOT / "requirements.txt"
STAMP_FILE = VENV_DIR / ".mc-root-installed.sha256"
TSINGHUA_PYPI = "https://pypi.tuna.tsinghua.edu.cn/simple"


def venv_python() -> Path:
    return VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def in_project_venv() -> bool:
    try:
        return Path(sys.executable).resolve() == venv_python().resolve()
    except OSError:
        return False


def ensure_env_file():
    env_file = ROOT / ".env"
    example_file = ROOT / ".env.example"
    if not env_file.exists() and example_file.exists():
        shutil.copyfile(example_file, env_file)
        print("[初始化] 已从 .env.example 生成本地 .env（默认留空使用本地规则，填入密钥可启用大模型）。")


def bootstrap_and_reexec():
    if sys.version_info < (3, 10):
        raise SystemExit(
            f"[环境错误] 当前 Python 版本为 {sys.version.split()[0]}，项目需要 Python 3.10 及以上版本（推荐 3.11/3.12）。"
        )
    vpy = venv_python()
    if not vpy.exists():
        print("[1/3] 正在创建项目独立虚拟环境 .venv ...", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True)

    req_hash = hashlib.sha256(REQ_FILE.read_bytes()).hexdigest()
    installed_hash = STAMP_FILE.read_text(encoding="utf-8").strip() if STAMP_FILE.exists() else ""
    if installed_hash != req_hash:
        already_ok = (
            not STAMP_FILE.exists()
            and subprocess.run(
                [str(vpy), "-c", "import fastapi, uvicorn, multipart, httpx, pydantic, dotenv"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0
        )
        if not already_ok:
            print("[2/3] 正在安装/更新项目依赖（首次需联网）...", flush=True)
            cmd = [str(vpy), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(REQ_FILE)]
            res = subprocess.run(cmd)
            if res.returncode != 0:
                print("[提示] 默认软件源连接较慢或失败，正在自动切换清华镜像源重试...", flush=True)
                subprocess.run([*cmd, "-i", TSINGHUA_PYPI], check=True)
        STAMP_FILE.write_text(req_hash, encoding="utf-8")

    return subprocess.call([str(vpy), "-X", "utf8", str(Path(__file__).resolve()), "--in-venv", *sys.argv[1:]], cwd=ROOT)


def run_self_check():
    os.chdir(ROOT)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from fastapi.testclient import TestClient
    from backend.app import app

    with TestClient(app) as client:
        r_home = client.get("/")
        r_health = client.get("/health")
        if r_home.status_code != 200 or r_health.status_code != 200:
            raise RuntimeError(f"启动自检未通过: / -> {r_home.status_code}, /health -> {r_health.status_code}")
        info = r_health.json()
        print(
            f"[3/3] 自检通过 ✅ | 语音模式: {info['speech_engine']} | 语境引擎: {info['analysis_engine']}",
            flush=True,
        )
        if info["analysis_engine"] == "misconfigured":
            print("      ⚠️ 注意：检测到 .env 中的 MC_LLM_* 只填了一部分，请补全三项或全部留空。", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Missing Context 一键启动器")
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"), help="监听地址（默认 127.0.0.1）")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")), help="监听端口（默认 8000）")
    parser.add_argument("--no-reload", action="store_true", help="关闭代码热重载（适合正式演示或服务器部署）")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    parser.add_argument("--check", action="store_true", help="仅执行环境安装与自检后退出")
    parser.add_argument("--speech", action="store_true", help="使用本地语音模型启动器（需 64 位 Python 3.11/3.12）")
    parser.add_argument("--in-venv", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.speech:
        speech_script = ROOT / "backend" / "speech" / "start_speech.py"
        if sys.version_info[:2] not in ((3, 11), (3, 12)):
            raise SystemExit(
                f"[语音模块提示] 本地离线语音识别（SenseVoice/Whisper/Vosk）需要 64 位 Python 3.11 或 3.12，"
                f"当前解释器为 Python {sys.version.split()[0]}。\n"
                f"你可以直接不带 --speech 运行 `python run.py`（支持浏览器真实录音、16kHz WAV 停顿检测与手填/样例字幕）。"
            )
        raise SystemExit(subprocess.call([sys.executable, "-X", "utf8", str(speech_script), "--team", *(["--check"] if args.check else [])], cwd=ROOT))

    ensure_env_file()
    if not args.in_venv and not in_project_venv():
        raise SystemExit(bootstrap_and_reexec())

    run_self_check()
    if args.check:
        return 0

    # 强制单 worker，确保内存中的多轮会话与录音时间线不会跨进程丢失
    os.environ["WEB_CONCURRENCY"] = "1"
    browse_host = "localhost" if args.host in ("127.0.0.1", "0.0.0.0") else args.host
    url = f"http://{browse_host}:{args.port}"
    print("======================================================", flush=True)
    print(f"  Missing Context 已就绪：{url}", flush=True)
    print("  修改代码保存后刷新浏览器即可生效；按 Ctrl+C 停止服务。", flush=True)
    print("======================================================", flush=True)

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    import uvicorn
    uvicorn.run(
        "backend.app:app",
        host=args.host,
        port=args.port,
        reload=not args.no_reload,
        workers=1,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# 普通话语音输入与声学分析

## 本地联调（推荐）
下载完整的 feature/speech-context 分支并解压。Windows x64 安装 Python 3.12 或 3.11，双击 `backend/speech/START.cmd`。无需另开后端。其他系统可尝试在仓库根目录运行 `python backend/speech/start_speech.py`，未做跨平台验证。

首次需要联网安装依赖、下载约 44 MB 的 Vosk 中文模型。依赖和模型默认缓存在 `.venv/mc-speech`，不提交。下载过慢可将 https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip 原样放在仓库根目录再运行，或使用已解压的 models/vosk-model-small-cn-0.22/。不要提交该压缩包或模型目录。

启动器使用团队已有的 FastAPI 应用、原网页和本地规则，禁用远程文本模型。用 check.wav（合成普通话“下午三点开会”）检查网页入口和 /transcribe，成功后等待 Uvicorn running，打开 http://127.0.0.1:8000 。若端口被占用，先停掉旧服务。首次浏览器使用需要允许麦克风。按 Ctrl+C 退出。自检只验证返回了真实转写及声学数据，不保证字幕正确。

在网页上传 check.wav，检查字幕、回听与下方声学提示。请先核对字幕再分析，尤其是数字和否定；若失败，原页面可能保留上轮文字，请手动清空或替换。若返回 invalid，silent=true 也用于提示旧前端跳过不可播放的音频，不代表声学静音。

## B 的后端对接（手动配置时先安装根目录依赖）
入口 `transcribe(data, hint="")`。输入短录音，输出 `text`、`segments`、`speech_regions`、`pauses`、`acoustic_features`、`quality_flags` 和 `elapsed_ms`。时间均为相对录音起点的秒数。只描述声音，不推断情绪或意图。

在项目根目录安装 `python -m pip install -r backend/speech/requirements.txt`。将 Vosk 中文模型解压到 `models/vosk-model-small-cn-0.22/`，本地配置 `MC_SPEECH=vosk`、`MC_VAD=silero`。未配置时保持原样例模式。PyAV 统一解码，Silero VAD 定位人声，Parselmouth 估计基频与未校准强度。`pause_available=false` 表示不可测；`alignment=none` 时不得作词级回听。自动字幕需人工核对，特别是数字、否定和改口。

本目录为语音层；调用方负责显示状态和管理每轮数据。SenseVoice 与 faster-whisper 正式对照待验证，未选定最终引擎。SenseVoice 需另装 sherpa-onnx 与相应权重。模型、私人录音、密钥均不随代码提交。

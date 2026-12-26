# 普通话语音输入与声学分析
入口 `transcribe(data, hint="")`。输入短录音，输出 `text`、`segments`、`speech_regions`、`pauses`、`acoustic_features`、`quality_flags` 和 `elapsed_ms`。时间均为相对录音起点的秒数。只描述声音，不推断情绪或意图。

在项目根目录安装 `python -m pip install -r backend/speech/requirements.txt`。将 Vosk 中文模型解压到 `models/vosk-model-small-cn-0.22/`，本地配置 `MC_SPEECH=vosk`、`MC_VAD=silero`。未配置时保持原样例模式。PyAV 统一解码，Silero VAD 定位人声，Parselmouth 估计基频与未校准强度。`pause_available=false` 表示不可测；`alignment=none` 时不得作词级回听。自动字幕需人工核对，特别是数字、否定和改口。

本目录为语音层；调用方负责显示状态和管理每轮数据。SenseVoice 与 faster-whisper 正式对照待验证，未选定最终引擎。SenseVoice 需另装 sherpa-onnx 与相应权重。模型、私人录音、密钥均不随代码提交。

# Missing Context 容器化部署镜像（兼容本地 Docker、Render/Railway 及 Hugging Face Spaces）
#
# 默认打包真实的普通话语音识别（SenseVoiceSmall ONNX INT8，CPU 即可运行，权重约 242 MB，构建时下载并校验 SHA-256）：
#   docker build -t missing-context .
#   docker run --rm -p 7860:7860 missing-context
#   打开 http://localhost:7860 ，/health 中 speech_ready=true 表示识别模型已加载成功。
#
# 只想要不带识别的轻量镜像（录音只测停顿，字幕需手填，界面会明确标注“演示模式”）：
#   docker build --build-arg SPEECH_ENGINE=demo -t missing-context:lite .
#
# 注意：浏览器只允许在 HTTPS 或 localhost 下使用麦克风。公开部署请使用带 HTTPS 的平台（如 Hugging Face Spaces）。

FROM python:3.12-slim

# sensevoice（默认，真实识别）| demo（不识别）
ARG SPEECH_ENGINE=sensevoice

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WEB_CONCURRENCY=1 \
    PORT=7860 \
    MC_DB_PATH=/tmp/mc-data/memory.db \
    MC_SPEECH=${SPEECH_ENGINE} \
    MC_VAD=silero \
    MC_SENSE_DIR=/app/models/sensevoice

# 创建非 root 用户（兼容 Hugging Face Spaces uid=1000 安全策略）
RUN useradd -m -u 1000 appuser && mkdir -p /tmp/mc-data && chown -R appuser:appuser /tmp/mc-data

# onnxruntime / ctranslate2 运行时需要 OpenMP
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./requirements.txt
COPY backend/speech/requirements.txt ./backend/speech/requirements.txt

RUN pip install --no-cache-dir -r requirements.txt && \
    if [ "$SPEECH_ENGINE" != "demo" ]; then \
        pip install --no-cache-dir -r backend/speech/requirements.txt; \
    fi

# 先只拷贝下载权重所需的文件，语音模块不变时可复用缓存层，避免每次构建都重新下载 242 MB
COPY backend/__init__.py ./backend/__init__.py
COPY backend/speech ./backend/speech
COPY scripts ./scripts
RUN if [ "$SPEECH_ENGINE" = "sensevoice" ]; then \
        python scripts/fetch_models.py --engine sensevoice --dest "$MC_SENSE_DIR"; \
    fi

COPY --chown=appuser:appuser backend ./backend
COPY --chown=appuser:appuser frontend ./frontend
COPY --chown=appuser:appuser tests ./tests
COPY --chown=appuser:appuser evaluation ./evaluation
COPY --chown=appuser:appuser run.py .env.example README.md ./

USER appuser

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import os, urllib.request; port = os.getenv('PORT', '7860'); urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)" || exit 1

# 强制单进程 --workers 1，确保内存中的多轮会话与声音证据在同进程内一致
CMD ["sh", "-c", "uvicorn backend.app:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]

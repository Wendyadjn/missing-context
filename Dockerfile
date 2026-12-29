# Missing Context 容器化部署镜像（兼容本地 Docker、Render/Railway 及 Hugging Face Spaces 免安装试玩）
# 本地构建并启动：
#   docker build -t missing-context .
#   docker run --rm -p 7860:7860 missing-context
# 若需在镜像内打包离线语音识别依赖（PyAV / faster-whisper / Vosk / Praat）：
#   docker build --build-arg WITH_SPEECH=1 -t missing-context:speech .

FROM python:3.12-slim

ARG WITH_SPEECH=0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WEB_CONCURRENCY=1 \
    PORT=7860 \
    MC_DB_PATH=/tmp/mc-data/memory.db

# 创建非 root 用户（兼容 Hugging Face Spaces uid=1000 安全策略）
RUN useradd -m -u 1000 appuser && mkdir -p /tmp/mc-data && chown -R appuser:appuser /tmp/mc-data

WORKDIR /app

COPY requirements.txt ./requirements.txt
COPY backend/speech/requirements.txt ./backend/speech/requirements.txt

RUN pip install --no-cache-dir -r requirements.txt && \
    if [ "$WITH_SPEECH" = "1" ]; then \
        pip install --no-cache-dir -r backend/speech/requirements.txt; \
    fi

COPY --chown=appuser:appuser backend ./backend
COPY --chown=appuser:appuser frontend ./frontend
COPY --chown=appuser:appuser tests ./tests
COPY --chown=appuser:appuser evaluation ./evaluation
COPY --chown=appuser:appuser run.py .env.example README.md ./

USER appuser

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os, urllib.request; port = os.getenv('PORT', '7860'); urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)" || exit 1

# 强制单进程 --workers 1，确保内存中的多轮会话与声音证据在同进程内一致
CMD ["sh", "-c", "uvicorn backend.app:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]

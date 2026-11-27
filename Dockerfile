# VideoCraft Studio AI - works on linux/amd64 and linux/arm64 (Oracle Ampere A1) via multi-arch base image.
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    VC_DATA_DIR=/data \
    VC_TMP_DIR=/tmp/videocraft \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none \
    STREAMLIT_SERVER_MAX_UPLOAD_SIZE=500 \
    STREAMLIT_THEME_BASE=dark \
    STREAMLIT_THEME_PRIMARY_COLOR=#3ee0c8 \
    STREAMLIT_THEME_BACKGROUND_COLOR=#0c0e12 \
    STREAMLIT_THEME_SECONDARY_BACKGROUND_COLOR=#151920

# FFmpeg (with libx264, libass, freetype, fontconfig), fonts for text/subtitles, tini for clean shutdown.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core fontconfig tini curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Run as an unprivileged user. /data is the persistent volume, /tmp/videocraft is scratch space.
RUN useradd --create-home --uid 10001 videocraft \
 && mkdir -p /data /tmp/videocraft \
 && chown -R videocraft:videocraft /data /tmp/videocraft /app
USER videocraft

EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD curl -fsS http://localhost:8501/_stcore/health || exit 1

ENTRYPOINT ["tini", "--"]
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501"]

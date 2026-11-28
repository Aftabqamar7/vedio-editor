"""Central configuration for VideoCraft Studio AI. Override values with VC_* environment variables."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


# Persistent session data and temporary FFmpeg render workspace.
DATA_DIR = Path(os.environ.get("VC_DATA_DIR", "./data")).resolve()
TMP_DIR = Path(os.environ.get("VC_TMP_DIR", str(Path(tempfile.gettempdir()) / "videocraft_tmp"))).resolve()

# Upload/session limits. Streamlit Cloud has finite ephemeral storage.
MAX_UPLOAD_MB = _int("VC_MAX_UPLOAD_MB", 300)
SESSION_QUOTA_MB = _int("VC_SESSION_QUOTA_MB", 1200)
MAX_CLIP_SECONDS = _int("VC_MAX_CLIP_SECONDS", 1800)
MAX_REVERSE_SECONDS = _int("VC_MAX_REVERSE_SECONDS", 120)
MAX_TIMELINE_SECONDS = _int("VC_MAX_TIMELINE_SECONDS", 1800)
RETENTION_HOURS = _int("VC_RETENTION_HOURS", 6)

# Rendering. 4K is opt-in through Streamlit Secrets; the UI verifies actual dimensions.
MAX_CONCURRENT_RENDERS = max(1, _int("VC_MAX_RENDERS", 1))
QUEUE_WAIT_SECONDS = _int("VC_QUEUE_WAIT_SECONDS", 900)
RENDER_TIMEOUT_SECONDS = _int("VC_RENDER_TIMEOUT", 7200)
FFMPEG_PRESET = os.environ.get("VC_FFMPEG_PRESET", "slow").strip() or "slow"
FFMPEG_THREADS = _int("VC_FFMPEG_THREADS", 2)
ALLOW_4K = _bool("VC_ALLOW_4K", False)
FFMPEG_BIN = os.environ.get("VC_FFMPEG", "ffmpeg")
FFPROBE_BIN = os.environ.get("VC_FFPROBE", "ffprobe")

# Security: set VC_PASSWORD in Streamlit Secrets before making the app public.
PASSWORD = os.environ.get("VC_PASSWORD", "")

_FONT_CANDIDATES = [
    os.environ.get("VC_FONT", ""),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
FONT_PATH = next((p for p in _FONT_CANDIDATES if p and Path(p).is_file()), "")

VIDEO_EXT = {"mp4", "mov", "mkv", "avi", "webm"}
AUDIO_EXT = {"mp3", "wav", "m4a", "aac", "ogg", "flac"}
IMAGE_EXT = {"png", "jpg", "jpeg", "webp"}
SUBTITLE_EXT = {"srt"}
ALL_UPLOAD_EXT = sorted(VIDEO_EXT | AUDIO_EXT | IMAGE_EXT | SUBTITLE_EXT)

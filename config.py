"""Central configuration. Everything can be overridden with environment variables (VC_*)."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


# --- Storage -----------------------------------------------------------------
# DATA_DIR: persistent (Docker volume mounted at /data). Holds sessions, uploads, projects, exports.
# TMP_DIR : scratch space for render jobs. Wiped after every job and by the stale-file cleaner.
DATA_DIR = Path(os.environ.get("VC_DATA_DIR", "./data")).resolve()
TMP_DIR = Path(os.environ.get("VC_TMP_DIR", str(Path(tempfile.gettempdir()) / "videocraft_tmp"))).resolve()

# --- Limits ------------------------------------------------------------------
MAX_UPLOAD_MB = _int("VC_MAX_UPLOAD_MB", 500)            # per file
SESSION_QUOTA_MB = _int("VC_SESSION_QUOTA_MB", 2000)     # per browser session (uploads + outputs)
MAX_CLIP_SECONDS = _int("VC_MAX_CLIP_SECONDS", 3600)     # longest single source accepted
MAX_REVERSE_SECONDS = _int("VC_MAX_REVERSE_SECONDS", 120)  # reverse buffers frames in RAM
MAX_TIMELINE_SECONDS = _int("VC_MAX_TIMELINE_SECONDS", 3600)
RETENTION_HOURS = _int("VC_RETENTION_HOURS", 12)         # idle sessions older than this are deleted

# --- Rendering ---------------------------------------------------------------
MAX_CONCURRENT_RENDERS = max(1, _int("VC_MAX_RENDERS", 1))
QUEUE_WAIT_SECONDS = _int("VC_QUEUE_WAIT_SECONDS", 900)
RENDER_TIMEOUT_SECONDS = _int("VC_RENDER_TIMEOUT", 7200)  # per FFmpeg process
FFMPEG_PRESET = os.environ.get("VC_FFMPEG_PRESET", "veryfast")
FFMPEG_THREADS = _int("VC_FFMPEG_THREADS", 0)            # 0 = let FFmpeg decide
ALLOW_4K = _bool("VC_ALLOW_4K", (os.cpu_count() or 1) >= 4)
FFMPEG_BIN = os.environ.get("VC_FFMPEG", "ffmpeg")
FFPROBE_BIN = os.environ.get("VC_FFPROBE", "ffprobe")

# --- Security ----------------------------------------------------------------
# If set, the app asks for this password before showing anything. SET THIS before going public.
PASSWORD = os.environ.get("VC_PASSWORD", "")

# --- Fonts (for burned-in text / subtitles) -----------------------------------
_FONT_CANDIDATES = [
    os.environ.get("VC_FONT", ""),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
FONT_PATH = next((p for p in _FONT_CANDIDATES if p and Path(p).is_file()), "")

# --- Allowed uploads -----------------------------------------------------------
VIDEO_EXT = {"mp4", "mov", "mkv", "avi", "webm"}
AUDIO_EXT = {"mp3", "wav", "m4a", "aac", "ogg", "flac"}
IMAGE_EXT = {"png", "jpg", "jpeg", "webp"}
SUBTITLE_EXT = {"srt"}
ALL_UPLOAD_EXT = sorted(VIDEO_EXT | AUDIO_EXT | IMAGE_EXT | SUBTITLE_EXT)

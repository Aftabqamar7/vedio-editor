"""FFmpeg engine for VideoCraft Studio AI. Standard library only; no shell is ever used
(all commands are argument lists), so filenames cannot inject commands."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import config
from models import Clip, ExportSettings, ImageOverlay, MusicTrack, TextOverlay

ProgressCB = Optional[Callable[[float], None]]


class MediaError(Exception):
    """The uploaded/selected media is unusable (message is safe to show to the user)."""


class FFmpegError(Exception):
    """FFmpeg failed. Message holds the last lines of FFmpeg's own error output."""


class BusyError(Exception):
    """All render slots are in use and the wait timed out."""


# ----------------------------------------------------------------------------- helpers
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str, default: str = "file") -> str:
    """Strip directories and anything that is not [A-Za-z0-9._-]."""
    base = os.path.basename(name.replace("\\", "/"))
    base = _SAFE.sub("_", base).strip("._") or default
    stem, dot, ext = base.rpartition(".")
    if not dot:
        return base[:80]
    return f"{stem[:70].strip('._-') or default}.{ext[:8].lower()}"


def ext_of(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def fmt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    m, s = divmod(seconds, 60)
    h, m = divmod(int(m), 60)
    return f"{h:d}:{m:02d}:{s:04.1f}" if h else f"{m:d}:{s:04.1f}"


@dataclass
class MediaInfo:
    duration: float
    width: int
    height: int
    fps: float
    has_video: bool
    has_audio: bool


def probe(path: str | Path) -> MediaInfo:
    cmd = [config.FFPROBE_BIN, "-v", "error", "-print_format", "json",
           "-show_format", "-show_streams", str(path)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        raise MediaError(f"Could not inspect the file ({exc.__class__.__name__}).") from exc
    if r.returncode != 0:
        raise MediaError("This file could not be read as media. It may be corrupted or unsupported.")
    try:
        data = json.loads(r.stdout)
    except json.JSONDecodeError as exc:
        raise MediaError("Unreadable media metadata.") from exc
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    dur = 0.0
    for src in (data.get("format", {}), v or {}, a or {}):
        try:
            dur = float(src.get("duration") or 0)
        except (TypeError, ValueError):
            dur = 0.0
        if dur > 0:
            break
    w = h = 0
    fps = 0.0
    if v:
        w, h = int(v.get("width") or 0), int(v.get("height") or 0)
        for sd in v.get("side_data_list", []) or []:
            rot = sd.get("rotation")
            if rot is not None and abs(int(float(rot))) % 180 == 90:
                w, h = h, w
        try:
            n, d = (v.get("avg_frame_rate") or "0/1").split("/")
            fps = float(n) / float(d) if float(d) else 0.0
        except (ValueError, ZeroDivisionError):
            fps = 0.0
    return MediaInfo(dur, w, h, fps, v is not None, a is not None)


def dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def cleanup_old(root: Path, max_age_hours: float) -> int:
    """Delete direct children of root not modified for max_age_hours. Returns count removed."""
    removed = 0
    if not root.is_dir():
        return 0
    cutoff = time.time() - max_age_hours * 3600
    for child in root.iterdir():
        try:
            if child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink()
                removed += 1
        except OSError:
            pass
    return removed


# ------------------------------------------------------------------------ render slots
_slots = threading.BoundedSemaphore(config.MAX_CONCURRENT_RENDERS)


@contextmanager
def render_slot(timeout: float = config.QUEUE_WAIT_SECONDS):
    """Limit simultaneous renders so the server is never exhausted."""
    if not _slots.acquire(timeout=timeout):
        raise BusyError("The server is busy rendering other projects. Please try again in a few minutes.")
    try:
        yield
    finally:
        _slots.release()


# ----------------------------------------------------------------------------- running
def run_ffmpeg(args: list[str], duration: float = 0.0, on_progress: ProgressCB = None,
               cwd: str | Path | None = None) -> None:
    cmd = [config.FFMPEG_BIN, "-hide_banner", "-nostdin", "-y", "-loglevel", "error",
           "-progress", "pipe:1", "-nostats"] + args
    with tempfile.TemporaryFile("w+") as err:
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True,
                                    cwd=str(cwd) if cwd else None)
        except FileNotFoundError as exc:
            raise FFmpegError("FFmpeg is not installed on this server.") from exc
        timed_out = threading.Event()

        def _kill():
            timed_out.set()
            proc.kill()

        timer = threading.Timer(config.RENDER_TIMEOUT_SECONDS, _kill)
        timer.start()
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                if on_progress and duration > 0 and line.startswith("out_time_us="):
                    try:
                        on_progress(min(1.0, int(line.split("=")[1]) / 1e6 / duration))
                    except ValueError:
                        pass
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
            if proc.stdout:
                proc.stdout.close()
        if timed_out.is_set():
            raise FFmpegError("Rendering took too long and was stopped (VC_RENDER_TIMEOUT).")
        if proc.returncode != 0:
            err.seek(0)
            tail = "\n".join(err.read().strip().splitlines()[-8:])
            raise FFmpegError(tail or f"FFmpeg exited with code {proc.returncode}.")
    if on_progress:
        on_progress(1.0)


def _capture(args: list[str]) -> str:
    """Run FFmpeg at info level and return stderr (used by silence/scene detection)."""
    cmd = [config.FFMPEG_BIN, "-hide_banner", "-nostdin", "-nostats"] + args
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=config.RENDER_TIMEOUT_SECONDS)
    if r.returncode != 0:
        raise FFmpegError("\n".join(r.stderr.strip().splitlines()[-6:]))
    return r.stderr


def encode_args(q: ExportSettings, intermediate: bool = False) -> list[str]:
    a = ["-c:v", "libx264", "-preset", "veryfast" if intermediate else q.preset, "-pix_fmt", "yuv420p"]
    if not intermediate and q.bitrate_kbps:
        k = int(q.bitrate_kbps)
        a += ["-b:v", f"{k}k", "-maxrate", f"{int(k * 1.5)}k", "-bufsize", f"{k * 2}k"]
    else:
        a += ["-crf", "16" if intermediate else str(q.crf)]
    a += ["-c:a", "aac", "-b:a", f"{256 if intermediate else q.audio_kbps}k", "-ar", "44100", "-ac", "2",
          "-movflags", "+faststart"]
    if config.FFMPEG_THREADS:
        a += ["-threads", str(config.FFMPEG_THREADS)]
    return a


# ------------------------------------------------------------------------------ filters
COLOR_FILTERS = {
    "None": "",
    "Black & white": "hue=s=0",
    "Sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131",
    "Vintage": "curves=preset=vintage",
    "Warm": "colorbalance=rs=.15:gs=.02:bs=-.15",
    "Cool": "colorbalance=rs=-.12:bs=.18",
    "Vivid": "eq=saturation=1.5:contrast=1.1",
    "Soft blur": "gblur=sigma=3",
    "Sharpen": "unsharp=5:5:1.0:5:5:0.0",
    "Vignette": "vignette=PI/5",
    "Negative": "negate",
}

TRANSITIONS = {
    "None": "none", "Fade": "fade", "Dissolve": "dissolve", "Fade to black": "fadeblack",
    "Fade to white": "fadewhite", "Wipe left": "wipeleft", "Wipe right": "wiperight",
    "Slide left": "slideleft", "Slide right": "slideright", "Circle open": "circleopen",
    "Circle close": "circleclose", "Pixelize": "pixelize", "Radial": "radial", "Zoom in": "zoomin",
}


def atempo_chain(speed: float) -> list[str]:
    parts, s = [], float(speed)
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.5f}")
    return parts


def clip_video_filters(c: Clip, w: int, h: int, fps: int) -> list[str]:
    vf: list[str] = []
    l, r, t, b = c.crop_l / 100, c.crop_r / 100, c.crop_t / 100, c.crop_b / 100
    if l or r or t or b:
        vf.append(f"crop=trunc(iw*{1 - l - r:.4f}/2)*2:trunc(ih*{1 - t - b:.4f}/2)*2:"
                  f"trunc(iw*{l:.4f}/2)*2:trunc(ih*{t:.4f}/2)*2")
    vf += {0: [], 90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}[c.rotate % 360]
    if c.flip_h:
        vf.append("hflip")
    if c.flip_v:
        vf.append("vflip")
    if c.reverse:
        vf.append("reverse")
    if abs(c.speed - 1.0) > 1e-3:
        vf.append(f"setpts=PTS/{c.speed:.5f}")
    if c.brightness or abs(c.contrast - 1) > 1e-3 or abs(c.saturation - 1) > 1e-3:
        vf.append(f"eq=brightness={c.brightness:.3f}:contrast={c.contrast:.3f}:saturation={c.saturation:.3f}")
    if COLOR_FILTERS.get(c.filter):
        vf.append(COLOR_FILTERS[c.filter])
    vf += [f"scale={w}:{h}:force_original_aspect_ratio=decrease",
           f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black", "setsar=1", f"fps={fps}", "format=yuv420p"]
    return vf


def normalize_clip(c: Clip, out: Path, q: ExportSettings, final: bool, on_progress: ProgressCB = None) -> float:
    """Trim/transform one clip and output it at the project's size, fps and audio format."""
    w, h = q.size()
    seg = c.end - c.start
    if seg <= 0.05:
        raise MediaError(f"Clip '{c.name}' is shorter than 0.05 s after trimming.")
    if c.reverse and seg > config.MAX_REVERSE_SECONDS:
        raise MediaError(f"Reverse is limited to {config.MAX_REVERSE_SECONDS} s per clip "
                         f"(it holds all frames in memory). Trim '{c.name}' first.")
    out_len = seg / c.speed
    args = ["-ss", f"{c.start:.3f}", "-t", f"{seg:.3f}", "-i", c.path]
    use_audio = c.has_audio and not c.mute
    if not use_audio:
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
    af = []
    if use_audio:
        if c.reverse:
            af.append("areverse")
        if abs(c.speed - 1) > 1e-3:
            af += atempo_chain(c.speed)
        if abs(c.volume - 1) > 1e-3:
            af.append(f"volume={c.volume:.3f}")
        af += ["aresample=44100", "aformat=channel_layouts=stereo"]
    args += ["-vf", ",".join(clip_video_filters(c, w, h, q.fps)), "-map", "0:v:0"]
    args += (["-af", ",".join(af), "-map", "0:a:0"] if use_audio else ["-map", "1:a:0", "-shortest"])
    args += ["-sn", "-dn"] + encode_args(q, intermediate=not final) + [str(out)]
    run_ffmpeg(args, out_len, on_progress)
    return out_len


def concat_copy(paths: list[Path], out: Path, workdir: Path, total: float, on_progress: ProgressCB = None) -> None:
    """Join identically-encoded clips without re-encoding."""
    lst = workdir / "concat.txt"
    lst.write_text("".join("file '{}'\n".format(str(p).replace("'", "'\\''")) for p in paths), encoding="utf-8")
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(out)],
               total, on_progress)


def xfade_join(paths: list[Path], durs: list[float], transition: str, td: float, out: Path,
               q: ExportSettings, final: bool, on_progress: ProgressCB = None) -> float:
    if transition not in TRANSITIONS.values() or transition == "none":
        raise MediaError("Unknown transition.")
    td = max(0.1, min(float(td), min(durs) / 2.0))
    args: list[str] = []
    for p in paths:
        args += ["-i", str(p)]
    fc, vcur, acur = [], "[0:v]", "[0:a]"
    for k in range(1, len(paths)):
        off = sum(durs[:k]) - k * td
        fc.append(f"{vcur}[{k}:v]xfade=transition={transition}:duration={td:.3f}:offset={off:.3f}[v{k}]")
        fc.append(f"{acur}[{k}:a]acrossfade=d={td:.3f}[a{k}]")
        vcur, acur = f"[v{k}]", f"[a{k}]"
    total = sum(durs) - (len(paths) - 1) * td
    args += ["-filter_complex", ";".join(fc), "-map", vcur, "-map", acur] + encode_args(q, not final) + [str(out)]
    run_ffmpeg(args, total, on_progress)
    return total


# ----------------------------------------------------------------- overlays / music / subs
_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
_POS_XY = {"top-left": "x=24:y=24", "top-right": "x=main_w-overlay_w-24:y=24",
           "bottom-left": "x=24:y=main_h-overlay_h-24",
           "bottom-right": "x=main_w-overlay_w-24:y=main_h-overlay_h-24",
           "center": "x=(main_w-overlay_w)/2:y=(main_h-overlay_h)/2"}
_TEXT_Y = {"top": "h*0.08", "center": "(h-text_h)/2", "bottom": "h*0.86-text_h"}


def finish(src: Path, out: Path, q: ExportSettings, workdir: Path, *, texts: list[TextOverlay],
           images: list[ImageOverlay], music: Optional[MusicTrack], subtitles: str, subtitle_size: int,
           mute_original: bool, on_progress: ProgressCB = None) -> None:
    """Final pass: image overlays, subtitles, text, background music, mute, final encode."""
    w, h = q.size()
    total = probe(src).duration
    args = ["-i", str(src)]
    fc: list[str] = []
    cur = "[0:v]"
    idx = 1
    for n, im in enumerate(images):
        args += ["-loop", "1", "-i", im.path]
        end = f":enable='between(t,{im.start:.2f},{im.end:.2f})'" if im.end > im.start else ""
        ow = max(16, int(w * im.scale_pct / 100) // 2 * 2)
        fc.append(f"[{idx}:v]format=rgba,scale={ow}:-2,colorchannelmixer=aa={im.opacity:.2f}[img{n}]")
        fc.append(f"{cur}[img{n}]overlay={_POS_XY[im.position]}:shortest=1{end}[ov{n}]")
        cur = f"[ov{n}]"
        idx += 1
    chain: list[str] = []
    if subtitles.strip():
        (workdir / "subs.srt").write_text(subtitles, encoding="utf-8")
        font = "FontName=DejaVu Sans," if config.FONT_PATH else ""
        chain.append(f"subtitles=subs.srt:force_style='{font}FontSize={int(subtitle_size)},"
                     "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Alignment=2'")
    for i, t in enumerate(texts):
        if not t.text.strip():
            continue
        if not _HEX.match(t.color):
            raise MediaError("Text colour must look like #RRGGBB.")
        (workdir / f"text_{i}.txt").write_text(t.text, encoding="utf-8")
        font = f"fontfile={config.FONT_PATH}:" if config.FONT_PATH else ""
        box = ":box=1:boxcolor=black@0.55:boxborderw=14" if t.box else ""
        en = f":enable='between(t,{t.start:.2f},{t.end:.2f})'" if t.end > t.start else ""
        chain.append(f"drawtext={font}textfile=text_{i}.txt:reload=0:fontsize={max(12, int(t.size * h / 1080))}:"
                     f"fontcolor=0x{t.color[1:]}:x=(w-text_w)/2:y={_TEXT_Y[t.position]}{box}{en}")
    fc.append(f"{cur}{','.join(chain) if chain else 'null'}[vout]")

    amap: list[str]
    if music:
        args += (["-stream_loop", "-1"] if music.loop else []) + ["-i", music.path]
        mus = f"[{idx}:a]volume={music.volume:.2f}"
        if music.fade_out > 0 and total > music.fade_out:
            mus += f",afade=t=out:st={total - music.fade_out:.2f}:d={music.fade_out:.2f}"
        if not music.loop:
            mus += ",apad"
        if music.keep_original and not mute_original:
            fc.append(f"{mus}[mu]")
            fc.append("[0:a][mu]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[aout]")
        else:
            fc.append(f"{mus}[aout]")
        amap = ["-map", "[aout]"]
    elif mute_original:
        amap = ["-an"]
    else:
        amap = ["-map", "0:a"]
    args += ["-filter_complex", ";".join(fc), "-map", "[vout]"] + amap + ["-t", f"{total:.3f}"]
    args += encode_args(q) + [str(out)]
    run_ffmpeg(args, total, on_progress, cwd=workdir)


# ------------------------------------------------------------------- audio / detection
AUDIO_FORMATS = {"mp3": ["-c:a", "libmp3lame", "-q:a", "2"], "wav": ["-c:a", "pcm_s16le"],
                 "m4a": ["-c:a", "aac", "-b:a", "192k"]}


def extract_audio(src: str, out: Path, fmt: str = "mp3", start: float = 0.0, end: float = 0.0) -> None:
    if fmt not in AUDIO_FORMATS:
        raise MediaError("Unsupported audio format.")
    if not probe(src).has_audio:
        raise MediaError("This video has no audio track.")
    args = ["-ss", f"{start:.3f}"] + (["-t", f"{end - start:.3f}"] if end > start else []) + ["-i", src, "-vn"]
    run_ffmpeg(args + AUDIO_FORMATS[fmt] + [str(out)])


def detect_silence(src: str, noise_db: float = -35.0, min_len: float = 0.6) -> list[tuple[float, float]]:
    """Return [(start, end)] of silent stretches. Pure FFmpeg, no AI model needed."""
    if not probe(src).has_audio:
        raise MediaError("This video has no audio track to analyse.")
    log = _capture(["-i", src, "-vn", "-af", f"silencedetect=noise={noise_db}dB:d={min_len}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    spans = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else probe(src).duration
        spans.append((max(0.0, s), e))
    return spans


def detect_scenes(src: str, threshold: float = 0.4) -> list[float]:
    """Return timestamps (s) of scene changes using FFmpeg's scene score."""
    log = _capture(["-i", src, "-an", "-vf", f"scale=320:-2,select='gt(scene,{threshold})',showinfo",
                    "-f", "null", "-"])
    return sorted({round(float(x), 2) for x in re.findall(r"pts_time:([\d.]+)", log)})

"""Timeline model (clips, overlays, music) + the render pipeline that turns it into a video."""
from __future__ import annotations

import html
import json
import shutil
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional

import config
import video_processor as vp
from models import Clip, ExportSettings, ImageOverlay, MediaItem, MusicTrack, TextOverlay

ProgressMsg = Optional[Callable[[float, str], None]]


def new_id() -> str:
    return uuid.uuid4().hex[:8]


class RenderError(Exception):
    """The project cannot be rendered as it stands (message is shown to the user)."""


@dataclass
class Timeline:
    media: list[MediaItem] = field(default_factory=list)
    clips: list[Clip] = field(default_factory=list)
    texts: list[TextOverlay] = field(default_factory=list)
    images: list[ImageOverlay] = field(default_factory=list)
    music: Optional[MusicTrack] = None
    transition: str = "none"            # ffmpeg xfade name or "none"
    transition_dur: float = 1.0
    subtitles: str = ""                 # SRT text, times relative to the FINAL video
    subtitle_size: int = 22
    mute_original: bool = False

    # ------------------------------------------------------------------ media / clips
    def media_by_id(self, mid: str) -> Optional[MediaItem]:
        return next((m for m in self.media if m.id == mid), None)

    def add_clip(self, item: MediaItem) -> Clip:
        c = Clip(id=new_id(), media_id=item.id, name=item.name, path=item.path,
                 source_duration=item.duration, has_audio=item.has_audio, start=0.0, end=item.duration)
        self.clips.append(c)
        return c

    def clip(self, cid: str) -> Optional[Clip]:
        return next((c for c in self.clips if c.id == cid), None)

    def index(self, cid: str) -> int:
        return next(i for i, c in enumerate(self.clips) if c.id == cid)

    def remove_clip(self, cid: str) -> None:
        self.clips = [c for c in self.clips if c.id != cid]

    def move_clip(self, cid: str, delta: int) -> None:
        i = self.index(cid)
        j = max(0, min(len(self.clips) - 1, i + delta))
        self.clips.insert(j, self.clips.pop(i))

    def duplicate_clip(self, cid: str) -> Clip:
        i = self.index(cid)
        dup = replace(self.clips[i], id=new_id())
        self.clips.insert(i + 1, dup)
        return dup

    def split_clip(self, cid: str, at: float) -> tuple[Clip, Clip]:
        """Split at `at` (seconds in the SOURCE file, inside the clip's trimmed range)."""
        i = self.index(cid)
        c = self.clips[i]
        if not (c.start + 0.1 < at < c.end - 0.1):
            raise ValueError("Pick a split point at least 0.1 s inside the trimmed clip.")
        a = replace(c, id=new_id(), end=at)
        b = replace(c, id=new_id(), start=at)
        self.clips[i:i + 1] = [a, b]
        return a, b

    def split_at_times(self, cid: str, times: list[float]) -> int:
        """Split one clip at several source times (e.g. detected scene changes)."""
        n = 0
        current = cid
        for t in sorted(times):
            c = self.clip(current)
            if c is None or not (c.start + 0.3 < t < c.end - 0.3):
                continue
            _, b = self.split_clip(current, t)
            current = b.id
            n += 1
        return n

    def keep_only(self, cid: str, silences: list[tuple[float, float]], pad: float = 0.1,
                  min_keep: float = 0.3) -> int:
        """Replace a clip by the non-silent parts only. Returns number of pieces kept."""
        i = self.index(cid)
        c = self.clips[i]
        pieces, pos = [], c.start
        for s, e in sorted(silences):
            s, e = max(s, c.start), min(e, c.end)
            if e <= s:
                continue
            if s - pos >= min_keep:
                pieces.append((pos, min(c.end, s + pad)))
            pos = max(pos, e - pad)
        if c.end - pos >= min_keep:
            pieces.append((pos, c.end))
        if not pieces:
            raise ValueError("Everything in this clip was detected as silence.")
        self.clips[i:i + 1] = [replace(c, id=new_id(), start=a, end=b) for a, b in pieces]
        return len(pieces)

    # ------------------------------------------------------------------------ queries
    def uses_xfade(self) -> bool:
        return self.transition != "none" and len(self.clips) > 1

    def total_duration(self) -> float:
        total = sum(c.length for c in self.clips)
        if self.uses_xfade():
            td = self.effective_td()
            total -= (len(self.clips) - 1) * td
        return max(0.0, total)

    def effective_td(self) -> float:
        if not self.clips:
            return 0.0
        return max(0.1, min(self.transition_dur, min(c.length for c in self.clips) / 2))

    def needs_finish(self) -> bool:
        return bool(self.texts or self.images or self.music or self.subtitles.strip() or self.mute_original)

    def validate(self) -> list[str]:
        problems = []
        if not self.clips:
            problems.append("Add at least one clip to the timeline.")
        for c in self.clips:
            if not Path(c.path).is_file():
                problems.append(f"Source file for '{c.name}' is missing. Re-upload it.")
            if c.end - c.start < 0.1:
                problems.append(f"Clip '{c.name}' is shorter than 0.1 s.")
            if c.crop_l + c.crop_r >= 90 or c.crop_t + c.crop_b >= 90:
                problems.append(f"Crop on '{c.name}' removes too much of the frame.")
        if self.total_duration() > config.MAX_TIMELINE_SECONDS:
            problems.append(f"Timeline is longer than the {config.MAX_TIMELINE_SECONDS} s limit.")
        if self.music and not Path(self.music.path).is_file():
            problems.append("The background music file is missing.")
        for im in self.images:
            if not Path(im.path).is_file():
                problems.append(f"Overlay image '{im.name}' is missing.")
        return problems

    # ---------------------------------------------------------------- persistence
    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=1)

    @staticmethod
    def from_json(text: str) -> "Timeline":
        d = json.loads(text)
        t = Timeline()
        t.media = [MediaItem(**m) for m in d.get("media", [])]
        t.clips = [Clip(**c) for c in d.get("clips", [])]
        t.texts = [TextOverlay(**x) for x in d.get("texts", [])]
        t.images = [ImageOverlay(**x) for x in d.get("images", [])]
        t.music = MusicTrack(**d["music"]) if d.get("music") else None
        for k in ("transition", "transition_dur", "subtitles", "subtitle_size", "mute_original"):
            if k in d:
                setattr(t, k, d[k])
        return t

    def save(self, path: Path) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(self.to_json(), encoding="utf-8")
        tmp.replace(path)

    @staticmethod
    def load(path: Path) -> "Timeline":
        try:
            return Timeline.from_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, KeyError):
            return Timeline()


# ------------------------------------------------------------------------------ render
def render(
    tl: Timeline,
    q: ExportSettings,
    out_path: Path,
    on_progress: ProgressMsg = None
) -> Path:
    """Safely render a complete MP4 and publish it only after validation."""

    problems = tl.validate()
    if problems:
        raise RenderError(" ".join(problems))

    if q.height >= 2160 and not config.ALLOW_4K:
        raise RenderError("4K export is disabled on this server.")

    if q.fps not in (24, 25, 30, 60):
        raise RenderError("Unsupported frame rate.")

    if q.height not in (480, 720, 1080, 1440, 2160):
        raise RenderError("Unsupported export resolution.")

    n = len(tl.clips)
    use_xfade = tl.uses_xfade()
    finish_needed = tl.needs_finish()

    direct = not use_xfade and not finish_needed

    steps = n + (1 if n > 1 else 0) + (1 if finish_needed else 0)
    done = 0

    def cb(msg):
        base = done / max(steps, 1)

        def inner(f):
            if on_progress:
                progress = min(0.999, base + f / max(steps, 1))
                on_progress(progress, msg)

        return inner

    config.TMP_DIR.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Render to a temporary MP4 first.
    temp_out = out_path.with_name(
        out_path.stem + "_rendering.mp4"
    )

    temp_out.unlink(missing_ok=True)

    if shutil.disk_usage(config.TMP_DIR).free < 1 << 30:
        raise RenderError(
            "The server has less than 1 GB of free temporary storage. "
            "Free some space and try again."
        )

    work = None

    try:
        with vp.render_slot():

            work = config.TMP_DIR / f"job_{new_id()}"
            work.mkdir(parents=True, exist_ok=True)

            norm = []
            durs = []

            # Step 1: Process every clip.
            for i, clip in enumerate(tl.clips):

                processed = work / f"n{i}.mp4"

                duration = vp.normalize_clip(
                    clip,
                    processed,
                    q,
                    final=direct,
                    on_progress=cb(
                        f"Processing clip {i + 1}/{n}"
                    )
                )

                if not processed.is_file() or processed.stat().st_size == 0:
                    raise RenderError(
                        f"FFmpeg failed to create processed clip {i + 1}."
                    )

                norm.append(processed)
                durs.append(duration)
                done += 1

            # Step 2: Join the processed clips.
            if n == 1:
                joined = norm[0]

            elif use_xfade:
                joined = work / "joined.mp4"

                vp.xfade_join(
                    norm,
                    durs,
                    tl.transition,
                    tl.effective_td(),
                    joined,
                    q,
                    final=not finish_needed,
                    on_progress=cb("Adding transitions")
                )

                done += 1

            else:
                joined = work / "joined.mp4"

                vp.concat_copy(
                    norm,
                    joined,
                    work,
                    sum(durs),
                    cb("Joining clips")
                )

                done += 1

            if not joined.is_file() or joined.stat().st_size == 0:
                raise RenderError(
                    "FFmpeg did not create the joined video."
                )

            # Step 3: Apply final effects.
            if finish_needed:

                vp.finish(
                    joined,
                    temp_out,
                    q,
                    work,
                    texts=tl.texts,
                    images=tl.images,
                    music=tl.music,
                    subtitles=tl.subtitles,
                    subtitle_size=tl.subtitle_size,
                    mute_original=tl.mute_original,
                    on_progress=cb("Applying final effects")
                )

            else:
                shutil.copy2(joined, temp_out)

        # Step 4: Validate the final MP4.
        if not temp_out.is_file() or temp_out.stat().st_size == 0:
            raise RenderError(
                "Final video was not created successfully."
            )

        info = vp.probe(temp_out)

        if not info.has_video or info.duration <= 0:
            raise RenderError(
                "Final video failed validation. Please render again."
            )

        # Publish only the fully rendered and validated video.
        temp_out.replace(out_path)

        if on_progress:
            on_progress(1.0, "Export completed successfully")

        return out_path

    except Exception:
        temp_out.unlink(missing_ok=True)
        raise

    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)

    def cb(msg: str):
        base = done / steps

        def inner(f: float):
            if on_progress:
                on_progress(min(0.999, base + f / steps), msg)
        return inner

    config.TMP_DIR.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(config.TMP_DIR).free < 1 << 30:
        raise RenderError("The server is almost out of disk space. Try again later.")

    with vp.render_slot():
        work = config.TMP_DIR / f"job_{new_id()}"
        work.mkdir(parents=True)
        try:
            norm: list[Path] = []
            durs: list[float] = []
            for i, c in enumerate(tl.clips):
                p = work / f"n{i}.mp4"
                durs.append(vp.normalize_clip(c, p, q, final=direct, on_progress=cb(f"Processing clip {i + 1}/{n}")))
                norm.append(p)
                done += 1
            if n == 1:
                joined = norm[0]
            elif use_xfade:
                joined = work / "joined.mp4"
                vp.xfade_join(norm, durs, tl.transition, tl.effective_td(), joined, q,
                              final=not finish_needed, on_progress=cb("Adding transitions"))
                done += 1
            else:
                joined = work / "joined.mp4"
                vp.concat_copy(norm, joined, work, sum(durs), cb("Joining clips"))
                done += 1
            if finish_needed:
                vp.finish(joined, out_path, q, work, texts=tl.texts, images=tl.images, music=tl.music,
                          subtitles=tl.subtitles, subtitle_size=tl.subtitle_size,
                          mute_original=tl.mute_original, on_progress=cb("Final render"))
            else:
                shutil.move(str(joined), str(out_path))
        finally:
            shutil.rmtree(work, ignore_errors=True)
    if on_progress:
        on_progress(1.0, "Done")
    return out_path


# ------------------------------------------------------------------------- UI helper
def timeline_html(tl: Timeline, selected: str = "") -> str:
    """Multi-track timeline drawn as HTML/CSS: V1 clips, A1 original audio, A2 music, T text/overlays."""
    total = tl.total_duration()
    if total <= 0:
        return '<div class="vc-tl vc-empty">Timeline is empty. Add a clip from the media panel.</div>'
    td = tl.effective_td() if tl.uses_xfade() else 0.0

    def pct(x: float) -> float:
        return max(0.0, min(100.0, x / total * 100))

    step = max(1, round(total / 8))
    ruler = "".join(f'<span style="left:{pct(t)}%">{vp.fmt_time(t)}</span>' for t in range(0, int(total) + 1, step))
    v, a, pos = [], [], 0.0
    for c in tl.clips:
        left, width = pct(pos), pct(c.length)
        cls = "sel" if c.id == selected else ""
        label = html.escape(c.name[:28])
        v.append(f'<div class="blk v {cls}" style="left:{left}%;width:{width}%" title="{label}">{label}</div>')
        muted = c.mute or not c.has_audio or tl.mute_original
        a.append(f'<div class="blk a {"off" if muted else ""}" style="left:{left}%;width:{width}%">'
                 f'{"muted" if muted else "audio"}</div>')
        pos += c.length - td
    rows = [f'<div class="row"><b>V1</b><div class="lane">{"".join(v)}</div></div>',
            f'<div class="row"><b>A1</b><div class="lane">{"".join(a)}</div></div>']
    if tl.music:
        rows.append(f'<div class="row"><b>A2</b><div class="lane"><div class="blk m" style="left:0;width:100%">'
                    f'{html.escape(tl.music.name[:40])}</div></div></div>')
    ov = []
    for t in tl.texts:
        s, e = (t.start, t.end) if t.end > t.start else (0, total)
        ov.append(f'<div class="blk t" style="left:{pct(s)}%;width:{max(1.5, pct(e - s))}%">{html.escape(t.text[:24])}</div>')
    for im in tl.images:
        s, e = (im.start, im.end) if im.end > im.start else (0, total)
        ov.append(f'<div class="blk i" style="left:{pct(s)}%;width:{max(1.5, pct(e - s))}%">{html.escape(im.name[:20])}</div>')
    if ov:
        rows.append(f'<div class="row"><b>T</b><div class="lane multi">{"".join(ov)}</div></div>')
    return (f'<div class="vc-tl"><div class="ruler"><b></b><div class="lane">{ruler}</div></div>'
            f'{"".join(rows)}<div class="tot">Total {vp.fmt_time(total)}</div></div>')

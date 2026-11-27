"""Plain data classes shared by the FFmpeg engine, the timeline and the UI."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import config


@dataclass
class MediaItem:
    id: str
    name: str            # display name (sanitised)
    path: str            # absolute path inside the session folder
    kind: str            # "video" | "audio" | "image"
    duration: float = 0.0
    width: int = 0
    height: int = 0
    has_audio: bool = False


@dataclass
class Clip:
    id: str
    media_id: str
    name: str
    path: str
    source_duration: float
    has_audio: bool
    start: float = 0.0           # trim in (source seconds)
    end: float = 0.0             # trim out (source seconds)
    speed: float = 1.0
    reverse: bool = False
    rotate: int = 0              # 0 / 90 / 180 / 270 clockwise
    flip_h: bool = False
    flip_v: bool = False
    crop_l: float = 0.0          # percent of frame width/height removed from each side
    crop_r: float = 0.0
    crop_t: float = 0.0
    crop_b: float = 0.0
    brightness: float = 0.0      # -1 .. 1
    contrast: float = 1.0        # 0 .. 2
    saturation: float = 1.0      # 0 .. 3
    filter: str = "None"
    mute: bool = False
    volume: float = 1.0

    @property
    def length(self) -> float:
        """Seconds this clip occupies on the timeline (after trim + speed)."""
        return max(0.0, (self.end - self.start) / max(self.speed, 0.01))


@dataclass
class TextOverlay:
    id: str
    text: str
    start: float = 0.0
    end: float = 3.0             # end <= start means "whole video"
    position: str = "bottom"     # top | center | bottom
    size: int = 56               # px at 1080p height; scaled for other outputs
    color: str = "#FFFFFF"
    box: bool = True


@dataclass
class ImageOverlay:
    id: str
    media_id: str
    name: str
    path: str
    position: str = "top-right"  # top-left | top-right | bottom-left | bottom-right | center
    scale_pct: int = 20          # width as % of the output width
    start: float = 0.0
    end: float = 0.0             # end <= start means "whole video"
    opacity: float = 1.0


@dataclass
class MusicTrack:
    media_id: str
    name: str
    path: str
    volume: float = 0.6
    keep_original: bool = True
    loop: bool = True
    fade_out: float = 2.0


@dataclass
class ExportSettings:
    height: int = 1080                    # 480 (preview) | 720 | 1080 | 1440 | 2160
    orientation: str = "landscape"        # landscape | vertical | square
    fps: int = 30
    crf: int = 20
    bitrate_kbps: Optional[int] = None    # if set, overrides CRF
    preset: str = field(default_factory=lambda: config.FFMPEG_PRESET)
    audio_kbps: int = 160

    def size(self) -> tuple[int, int]:
        h = self.height
        long_side = int(round(h * 16 / 9 / 2)) * 2
        if self.orientation == "vertical":
            return h, long_side
        if self.orientation == "square":
            return h, h
        return long_side, h

    @staticmethod
    def preview(orientation: str = "landscape") -> "ExportSettings":
        return ExportSettings(height=480, orientation=orientation, fps=24, crf=30,
                              preset="ultrafast", audio_kbps=96)

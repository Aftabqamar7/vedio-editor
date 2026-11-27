"""End-to-end tests of the FFmpeg engine and timeline (no Streamlit needed).
Run:  python -m unittest discover -s tests -v
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
TMP = Path(tempfile.mkdtemp(prefix="vc_test_"))
os.environ["VC_TMP_DIR"] = str(TMP / "render_tmp")
os.environ["VC_DATA_DIR"] = str(TMP / "data")

import config  # noqa: E402
import timeline as tlm  # noqa: E402
import video_processor as vp  # noqa: E402
from models import ExportSettings, ImageOverlay, MediaItem, MusicTrack, TextOverlay  # noqa: E402


def ff(*args):
    subprocess.run([config.FFMPEG_BIN, "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def stat(path, key, t=1.0):
    """Average of a signalstats value (e.g. YAVG, SATAVG) for one frame near t."""
    r = subprocess.run([config.FFMPEG_BIN, "-hide_banner", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                        "-vf", "signalstats,metadata=print", "-f", "null", "-"], capture_output=True, text=True)
    return float(re.search(rf"lavfi.signalstats.{key}=([\d.]+)", r.stderr).group(1))


def frame_md5(path, t=1.0):
    r = subprocess.run([config.FFMPEG_BIN, "-hide_banner", "-loglevel", "error", "-ss", str(t), "-i", str(path),
                        "-frames:v", "1", "-f", "md5", "-"], capture_output=True, text=True)
    return r.stdout.strip()


def item(name, path):
    info = vp.probe(path)
    return MediaItem(tlm.new_id(), name, str(path), "video", info.duration, info.width, info.height, info.has_audio)


Q = ExportSettings(height=360, fps=25, crf=26, preset="ultrafast")


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = TMP / "media"
        cls.d.mkdir(parents=True)
        d = cls.d
        ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=6", "-f", "lavfi", "-i", "sine=f=440:d=6",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(d / "a.mp4"))
        ff("-f", "lavfi", "-i", "smptebars=s=480x270:r=24:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(d / "b_noaudio.mp4"))
        ff("-f", "lavfi", "-i", "sine=f=330:d=2", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
           "-filter_complex", "[1:a]atrim=0:2[s];[0:a][s][0:a]concat=n=3:v=0:a=1[a]", "-map", "[a]", str(d / "gap.wav"))
        ff("-f", "lavfi", "-i", "sine=f=220:d=3", str(d / "music.wav"))
        ff("-f", "lavfi", "-i", "color=c=red:s=200x100", "-frames:v", "1", str(d / "logo.png"))
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=6", "-i", str(d / "gap.wav"), "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(d / "silence.mp4"))
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=3", "-f", "lavfi", "-i", "smptebars=s=320x180:r=25:d=3",
           "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", str(d / "scenes.mp4"))
        cls.a, cls.b = item("a.mp4", d / "a.mp4"), item("b.mp4", d / "b_noaudio.mp4")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TMP, ignore_errors=True)

    def render(self, tl, name="out.mp4", q=Q):
        out = TMP / name
        tlm.render(tl, q, out)
        self.assertTrue(out.is_file() and out.stat().st_size > 1000)
        return out, vp.probe(out)

    def tl1(self, **kw):
        t = tlm.Timeline(media=[self.a])
        c = t.add_clip(self.a)
        for k, v in kw.items():
            setattr(c, k, v)
        return t, c

    # --- helpers / security
    def test_safe_filename(self):
        self.assertEqual(vp.safe_filename("../../etc/passwd"), "passwd")
        self.assertEqual(vp.safe_filename("my video (1).MP4"), "my_video_1.mp4")
        self.assertEqual(vp.safe_filename("$(rm -rf).mov"), "rm_-rf.mov")

    def test_probe_rejects_garbage(self):
        bad = TMP / "bad.mp4"
        bad.write_bytes(b"this is not a video" * 100)
        with self.assertRaises(vp.MediaError):
            vp.probe(bad)

    # --- clip operations
    def test_trim_and_size(self):
        t, c = self.tl1(start=1.0, end=3.5)
        _, i = self.render(t)
        self.assertAlmostEqual(i.duration, 2.5, delta=0.25)
        self.assertEqual((i.width, i.height), (640, 360))
        self.assertTrue(i.has_audio)

    def test_speed(self):
        t, c = self.tl1(start=0, end=4, speed=2.0)
        _, i = self.render(t)
        self.assertAlmostEqual(i.duration, 2.0, delta=0.25)
        t, c = self.tl1(start=0, end=2, speed=0.5)
        _, i = self.render(t)
        self.assertAlmostEqual(i.duration, 4.0, delta=0.3)

    def test_reverse_changes_frames(self):
        t, c = self.tl1(start=0, end=3)
        o1, _ = self.render(t, "fwd.mp4")
        t, c = self.tl1(start=0, end=3, reverse=True)
        o2, i2 = self.render(t, "rev.mp4")
        self.assertAlmostEqual(i2.duration, 3.0, delta=0.25)
        self.assertNotEqual(frame_md5(o1, 0.2), frame_md5(o2, 0.2))

    def test_rotate_swaps_dimensions_and_pads(self):
        t, c = self.tl1(start=0, end=2, rotate=90)
        o, i = self.render(t, "rot.mp4", ExportSettings(height=360, orientation="vertical", fps=25, crf=28, preset="ultrafast"))
        self.assertEqual((i.width, i.height), (360, 640))

    def test_crop_changes_picture(self):
        t, c = self.tl1(start=0, end=2)
        o1, _ = self.render(t, "nocrop.mp4")
        t, c = self.tl1(start=0, end=2, crop_l=25, crop_r=25)
        o2, _ = self.render(t, "crop.mp4")
        self.assertNotEqual(frame_md5(o1), frame_md5(o2))

    def test_color_adjust_actually_applies(self):
        t, c = self.tl1(start=0, end=2)
        base, _ = self.render(t, "base.mp4")
        t, c = self.tl1(start=0, end=2, brightness=0.25)
        bright, _ = self.render(t, "bright.mp4")
        self.assertGreater(stat(bright, "YAVG"), stat(base, "YAVG") + 10)
        t, c = self.tl1(start=0, end=2, saturation=0.0)
        grey, _ = self.render(t, "grey.mp4")
        self.assertLess(stat(grey, "SATAVG"), 3)
        self.assertGreater(stat(base, "SATAVG"), 10)

    def test_all_filters_render(self):
        for name in vp.COLOR_FILTERS:
            with self.subTest(filter=name):
                t, c = self.tl1(start=0, end=1, filter=name)
                self.render(t, "f.mp4")

    def test_mute_clip(self):
        t, c = self.tl1(start=0, end=2, mute=True)
        _, i = self.render(t)
        self.assertTrue(i.has_audio)  # silent track keeps all clips joinable
        self.assertLess(self._volume(TMP / "out.mp4"), -60)

    def _volume(self, path):
        r = subprocess.run([config.FFMPEG_BIN, "-hide_banner", "-i", str(path), "-af", "volumedetect", "-vn",
                            "-f", "null", "-"], capture_output=True, text=True)
        m = re.search(r"mean_volume: (-?[\d.]+|-inf)", r.stderr)
        return -999.0 if (not m or m.group(1) == "-inf") else float(m.group(1))

    # --- merge / transitions
    def test_merge_mixed_audio_no_transition(self):
        t = tlm.Timeline(media=[self.a, self.b])
        t.add_clip(self.a).end = 3
        t.add_clip(self.b)
        _, i = self.render(t)
        self.assertAlmostEqual(i.duration, 7.0, delta=0.4)
        self.assertTrue(i.has_audio)

    def test_every_transition(self):
        for label, name in vp.TRANSITIONS.items():
            if name == "none":
                continue
            with self.subTest(transition=label):
                t = tlm.Timeline(media=[self.a, self.b], transition=name, transition_dur=1.0)
                t.add_clip(self.a).end = 3
                t.add_clip(self.b).end = 3
                _, i = self.render(t)
                self.assertAlmostEqual(i.duration, 5.0, delta=0.4)
                self.assertAlmostEqual(i.duration, t.total_duration(), delta=0.4)

    # --- split / detection
    def test_split_and_render(self):
        t, c = self.tl1(start=0, end=6)
        a, b = t.split_clip(c.id, 2.0)
        self.assertEqual((len(t.clips), a.end, b.start), (2, 2.0, 2.0))
        with self.assertRaises(ValueError):
            t.split_clip(a.id, 5.0)
        t.move_clip(b.id, -1)
        t.clips[1].mute = True
        _, i = self.render(t)
        self.assertAlmostEqual(i.duration, 6.0, delta=0.4)

    def test_silence_and_scene_detection(self):
        spans = vp.detect_silence(str(self.d / "silence.mp4"))
        self.assertTrue(any(abs(s - 2.0) < 0.3 and abs(e - 4.0) < 0.3 for s, e in spans), spans)
        scenes = vp.detect_scenes(str(self.d / "scenes.mp4"))
        self.assertTrue(any(abs(s - 3.0) < 0.2 for s in scenes), scenes)
        sil = item("silence.mp4", self.d / "silence.mp4")
        t = tlm.Timeline(media=[sil])
        c = t.add_clip(sil)
        self.assertEqual(t.keep_only(c.id, spans), 2)
        _, i = self.render(t)
        self.assertLess(i.duration, 4.6)

    # --- overlays / music / subtitles
    def test_text_overlay_visible(self):
        t, c = self.tl1(start=0, end=3)
        o1, _ = self.render(t, "plain.mp4")
        t.texts.append(TextOverlay("t1", "Hello VideoCraft\nline two", 0, 0, "center", 64, "#FFFF00", True))
        o2, _ = self.render(t, "text.mp4")
        self.assertNotEqual(frame_md5(o1, 1.0), frame_md5(o2, 1.0))

    def test_timed_text_only_in_window(self):
        t, c = self.tl1(start=0, end=4)
        t.texts.append(TextOverlay("t1", "Window", 2, 3, "top", 60, "#FFFFFF", True))
        o, _ = self.render(t, "timed.mp4")
        t.texts[0].start, t.texts[0].end = 3.2, 3.9          # same pipeline, text shown at another time
        b, _ = self.render(t, "timed_other.mp4")
        self.assertEqual(frame_md5(o, 0.5), frame_md5(b, 0.5))   # text absent in both
        self.assertNotEqual(frame_md5(o, 2.5), frame_md5(b, 2.5))  # text only in the first

    def test_subtitles_burned(self):
        t, c = self.tl1(start=0, end=4)
        b, _ = self.render(t, "nosub.mp4")
        t.subtitles = "1\n00:00:00,500 --> 00:00:03,000\nSubtitle test line\n"
        o, _ = self.render(t, "sub.mp4")
        self.assertNotEqual(frame_md5(o, 1.5), frame_md5(b, 1.5))

    def test_image_overlay(self):
        t, c = self.tl1(start=0, end=3)
        b, _ = self.render(t, "noimg.mp4")
        t.images.append(ImageOverlay("i1", "m", "logo.png", str(self.d / "logo.png"), "bottom-right", 25, 0, 0, 0.9))
        o, i = self.render(t, "img.mp4")
        self.assertNotEqual(frame_md5(o, 1.0), frame_md5(b, 1.0))
        self.assertAlmostEqual(i.duration, 3.0, delta=0.3)

    def test_music_mix_and_replace_and_mute(self):
        t, c = self.tl1(start=0, end=5)
        t.music = MusicTrack("m", "music.wav", str(self.d / "music.wav"), 0.5, True, True, 1.0)
        _, i = self.render(t, "mix.mp4")
        self.assertTrue(i.has_audio)
        self.assertAlmostEqual(i.duration, 5.0, delta=0.3)  # looped 3 s music covers 5 s
        t.music.keep_original = False
        _, i = self.render(t, "replace.mp4")
        self.assertAlmostEqual(i.duration, 5.0, delta=0.3)
        t.music = None
        t.mute_original = True
        _, i = self.render(t, "muted.mp4")
        self.assertFalse(i.has_audio)

    def test_extract_audio(self):
        for fmt in vp.AUDIO_FORMATS:
            with self.subTest(fmt=fmt):
                out = TMP / f"x.{fmt}"
                vp.extract_audio(str(self.d / "a.mp4"), out, fmt, 1, 3)
                info = vp.probe(out)
                self.assertTrue(info.has_audio and not info.has_video)
                self.assertAlmostEqual(info.duration, 2.0, delta=0.2)
        with self.assertRaises(vp.MediaError):
            vp.extract_audio(str(self.d / "b_noaudio.mp4"), TMP / "no.mp3")

    # --- export presets
    def test_export_sizes(self):
        self.assertEqual(ExportSettings(height=1080).size(), (1920, 1080))
        self.assertEqual(ExportSettings(height=2160).size(), (3840, 2160))
        self.assertEqual(ExportSettings(height=1080, orientation="vertical").size(), (1080, 1920))
        self.assertEqual(ExportSettings(height=720, orientation="square").size(), (720, 720))

    def test_real_720p_bitrate_export(self):
        t, c = self.tl1(start=0, end=2)
        q = ExportSettings(height=720, fps=30, bitrate_kbps=1500, preset="ultrafast")
        o, i = self.render(t, "hd.mp4", q)
        self.assertEqual((i.width, i.height), (1280, 720))
        kbps = o.stat().st_size * 8 / i.duration / 1000
        self.assertLess(kbps, 2500)

    # --- persistence / limits
    def test_json_roundtrip(self):
        t, c = self.tl1(start=1, end=2, filter="Sepia")
        t.texts.append(TextOverlay("t", "hi"))
        t.music = MusicTrack("m", "m.wav", "/x/m.wav")
        t2 = tlm.Timeline.from_json(t.to_json())
        self.assertEqual(t2.clips[0].filter, "Sepia")
        self.assertEqual(t2.music.name, "m.wav")

    def test_validation_errors(self):
        with self.assertRaises(tlm.RenderError):
            tlm.render(tlm.Timeline(), Q, TMP / "e.mp4")

    def test_reverse_limit(self):
        t, c = self.tl1(start=0, end=6, reverse=True)
        old = config.MAX_REVERSE_SECONDS
        config.MAX_REVERSE_SECONDS = 2
        try:
            with self.assertRaises(vp.MediaError):
                self.render(t)
        finally:
            config.MAX_REVERSE_SECONDS = old

    def test_temp_dirs_cleaned(self):
        t, c = self.tl1(start=0, end=1)
        self.render(t)
        self.assertEqual([p for p in config.TMP_DIR.iterdir() if p.name.startswith("job_")], [])

    def test_timeline_html(self):
        t, c = self.tl1(start=0, end=3, name="<script>x</script>.mp4")
        c.name = "<script>x</script>.mp4"
        h = tlm.timeline_html(t, c.id)
        self.assertNotIn("<script>", h)


if __name__ == "__main__":
    unittest.main()

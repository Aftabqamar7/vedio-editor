"""VideoCraft Studio AI - Streamlit front end. All editing is done by video_processor / timeline (FFmpeg)."""
from __future__ import annotations

import hmac
import os
import re
import shutil
import time
import uuid
from pathlib import Path

import streamlit as st

# Streamlit Cloud secrets are TOML values, not automatically environment variables.
# Copy supported VC_* settings into the environment before importing config.py.
try:
    for _key in ("VC_ALLOW_4K", "VC_FFMPEG_PRESET", "VC_FFMPEG_THREADS",
                 "VC_RENDER_TIMEOUT", "VC_MAX_RENDERS"):
        if _key in st.secrets and _key not in os.environ:
            os.environ[_key] = str(st.secrets[_key])
except Exception:
    # Local development without a secrets.toml file is supported.
    pass

import config
import timeline as tlm
import video_processor as vp
from models import ExportSettings, ImageOverlay, MediaItem, MusicTrack, TextOverlay

st.set_page_config(page_title="VideoCraft Studio AI", page_icon="🎬", layout="wide")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;600;700&family=JetBrains+Mono:wght@500&display=swap');
:root{--bg:#0c0e12;--panel:#151920;--line:#262c36;--ink:#e8ebf0;--mute:#8b94a3;--acc:#3ee0c8;--vid:#3b6fd4;--aud:#2f9e6b;--txt:#d49a2a;--img:#8a5bd6}
html,body,[class*="css"]{font-family:'Instrument Sans',system-ui,sans-serif}
.stApp{background:var(--bg);color:var(--ink)}
header[data-testid="stHeader"]{background:transparent}
.block-container{padding-top:1.2rem;max-width:1500px}
h1,h2,h3{letter-spacing:-.01em}
.vc-brand{font-size:1.5rem;font-weight:700}.vc-brand i{font-style:normal;color:var(--acc)}
.vc-card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:10px}
.vc-hero{font-size:2.4rem;font-weight:700;line-height:1.1;margin:.2rem 0 .6rem}
.vc-sub{color:var(--mute);max-width:60ch}
.vc-tag{display:inline-block;font-size:.72rem;padding:1px 8px;border-radius:99px;border:1px solid var(--line);color:var(--mute);margin-left:6px}
.vc-tag.ok{color:var(--acc);border-color:#1f6e63}
.vc-tl{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:8px 10px;font-size:.78rem}
.vc-tl .row,.vc-tl .ruler{display:flex;align-items:center;margin:3px 0}
.vc-tl b{width:30px;color:var(--mute);font-family:'JetBrains Mono',monospace;font-weight:500}
.vc-tl .lane{position:relative;flex:1;height:30px;background:#0f1217;border-radius:6px;overflow:hidden}
.vc-tl .lane.multi{height:30px}
.vc-tl .ruler .lane{height:18px;background:none}
.vc-tl .ruler span{position:absolute;color:var(--mute);font-family:'JetBrains Mono',monospace;font-size:.68rem}
.vc-tl .blk{position:absolute;top:2px;bottom:2px;border-radius:5px;padding:4px 7px;color:#fff;overflow:hidden;white-space:nowrap;text-overflow:ellipsis;border:1px solid rgba(255,255,255,.12)}
.vc-tl .blk.v{background:var(--vid)}.vc-tl .blk.v.sel{outline:2px solid var(--acc);background:#4a82f0}
.vc-tl .blk.a{background:var(--aud)}.vc-tl .blk.a.off{background:repeating-linear-gradient(45deg,#26302b,#26302b 6px,#1c2420 6px,#1c2420 12px);color:var(--mute)}
.vc-tl .blk.m{background:#1f7a8c}.vc-tl .blk.t{background:var(--txt);color:#1a1200;opacity:.92}.vc-tl .blk.i{background:var(--img);opacity:.92}
.vc-tl .tot{text-align:right;color:var(--mute);font-family:'JetBrains Mono',monospace;margin-top:4px}
.vc-empty{color:var(--mute);text-align:center;padding:28px}
.stButton>button,.stDownloadButton>button{border-radius:8px;border:1px solid var(--line);background:#1b2029;color:var(--ink)}
.stButton>button:hover{border-color:var(--acc);color:var(--acc)}
.stButton>button[kind="primary"]{background:var(--acc);color:#04201c;border:0;font-weight:700}
.stTabs [data-baseweb="tab"]{color:var(--mute)}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# ------------------------------------------------------------------ housekeeping / auth
@st.cache_resource
def _housekeeping_state() -> dict:
    return {"last": 0.0}


def housekeeping() -> None:
    state = _housekeeping_state()
    if time.time() - state["last"] < 600:
        return
    state["last"] = time.time()
    vp.cleanup_old(config.DATA_DIR / "sessions", config.RETENTION_HOURS)
    vp.cleanup_old(config.TMP_DIR, 2)          # stale render dirs from crashed jobs


def require_password() -> None:
    if not config.PASSWORD or st.session_state.get("authed"):
        return
    st.markdown('<div class="vc-brand">Video<i>Craft</i> Studio AI</div>', unsafe_allow_html=True)
    pw = st.text_input("Password", type="password")
    if st.button("Sign in", type="primary"):
        if hmac.compare_digest(pw.encode(), config.PASSWORD.encode()):
            st.session_state.authed = True
            st.rerun()
        else:
            st.error("Wrong password.")
    st.stop()


require_password()
housekeeping()

# ------------------------------------------------------------------------ session setup
SID_RE = re.compile(r"^[0-9a-f]{24}$")
sid = st.query_params.get("sid", "")
if not SID_RE.match(sid or ""):
    sid = uuid.uuid4().hex[:24]
    st.query_params["sid"] = sid
SESSION = config.DATA_DIR / "sessions" / sid
UPLOADS, OUTPUTS = SESSION / "uploads", SESSION / "outputs"
for d in (UPLOADS, OUTPUTS):
    d.mkdir(parents=True, exist_ok=True)
PROJECT = SESSION / "project.json"
SESSION.touch()

if "tl" not in st.session_state:
    st.session_state.tl = tlm.Timeline.load(PROJECT) if PROJECT.is_file() else tlm.Timeline()
    st.session_state.setdefault("up_n", 0)
tl: tlm.Timeline = st.session_state.tl
ss = st.session_state
ss.setdefault("up_n", 0)
ss.setdefault("sel", "")
ss.setdefault("preview", "")


def save() -> None:
    tl.save(PROJECT)


# --------------------------------------------------------------------------- ingestion
def flash(kind: str, msg: str) -> None:
    """Messages that survive the st.rerun() after an upload (a plain st.error would vanish instantly)."""
    ss.setdefault("flash", []).append((kind, msg))


def show_flash() -> None:
    msgs, ss["flash"] = ss.get("flash", []), []
    for kind, msg in msgs:
        getattr(st, kind)(msg)


def ingest(f) -> None:
    ext = vp.ext_of(f.name)
    name = vp.safe_filename(f.name)
    if ext not in config.ALL_UPLOAD_EXT:
        flash("error", f"'{f.name}': .{ext} is not supported. Allowed: {', '.join(config.ALL_UPLOAD_EXT)}.")
        return
    if f.size > config.MAX_UPLOAD_MB * 1024 * 1024:
        flash("error", f"'{f.name}' is {f.size / 1e6:.0f} MB; the limit is {config.MAX_UPLOAD_MB} MB per file.")
        return
    if (vp.dir_size(SESSION) + f.size) > config.SESSION_QUOTA_MB * 1024 * 1024:
        flash("error", f"Storage for this session is full ({config.SESSION_QUOTA_MB} MB). Remove media or export and download first.")
        return
    if ext in config.SUBTITLE_EXT:
        text = f.getvalue().decode("utf-8", errors="replace")
        if "-->" not in text:
            flash("error", "That .srt file has no timing lines (00:00:01,000 --> 00:00:03,000).")
            return
        tl.subtitles = text.replace("\r\n", "\n")
        flash("success", "Subtitles loaded. Open Editor → Text & subtitles to style them.")
        return
    dest = UPLOADS / f"{uuid.uuid4().hex[:8]}_{name}"
    with open(dest, "wb") as out:
        shutil.copyfileobj(f, out, 1 << 20)
    try:
        info = vp.probe(dest)
        if ext in config.VIDEO_EXT:
            if not info.has_video or info.duration <= 0.2:
                raise vp.MediaError("No playable video stream found.")
            if info.duration > config.MAX_CLIP_SECONDS:
                raise vp.MediaError(f"Longer than the {config.MAX_CLIP_SECONDS} s limit for one clip.")
            kind = "video"
        elif ext in config.AUDIO_EXT:
            if not info.has_audio:
                raise vp.MediaError("No audio stream found.")
            kind = "audio"
        else:
            if not info.has_video:
                raise vp.MediaError("Not a valid image.")
            kind = "image"
    except vp.MediaError as exc:
        dest.unlink(missing_ok=True)
        flash("error", f"'{f.name}': {exc}")
        return
    item = MediaItem(tlm.new_id(), name, str(dest), kind, info.duration, info.width, info.height, info.has_audio)
    tl.media.append(item)
    if kind == "video":
        ss.sel = tl.add_clip(item).id


def uploader(label: str = "Drop videos, audio, images or .srt here") -> None:
    files = st.file_uploader(label, type=config.ALL_UPLOAD_EXT, accept_multiple_files=True,
                             key=f"up_{ss.up_n}", help=f"Up to {config.MAX_UPLOAD_MB} MB per file")
    if files:
        with st.spinner("Checking and saving files…"):
            for f in files:
                ingest(f)
        ss.up_n += 1
        save()
        st.rerun()

# ----------------------------------------------------------------------------- render
def do_render(q: ExportSettings, filename: str, label: str):
    """Render and verify the actual output dimensions before offering a download."""
    out = OUTPUTS / filename
    expected_w, expected_h = q.size()
    bar = None
    try:
        OUTPUTS.mkdir(parents=True, exist_ok=True)
        out.unlink(missing_ok=True)
        bar = st.progress(0.0, text=f"{label}: starting…")

        with st.spinner(f"{label}: FFmpeg is rendering {expected_w}×{expected_h}. Please wait…"):
            tlm.render(
                tl, q, out,
                lambda f, m: bar.progress(
                    min(1.0, max(0.0, f)),
                    text=f"{label}: {m} ({f * 100:.0f}%)"
                )
            )

        if not out.is_file() or out.stat().st_size <= 0:
            raise RuntimeError("FFmpeg did not create a non-empty output file.")

        info = vp.probe(out)
        if not info.has_video or info.duration <= 0:
            raise RuntimeError("The exported file does not contain a valid video stream.")
        if (info.width, info.height) != (expected_w, expected_h):
            out.unlink(missing_ok=True)
            raise RuntimeError(
                f"Resolution verification failed. Requested {expected_w}×{expected_h}, "
                f"but FFprobe measured {info.width}×{info.height}. The file was not offered for download."
            )

        bar.progress(1.0, text=f"{label}: verified {info.width}×{info.height}")
        st.success(
            f"Verified export: {info.width}×{info.height} · {info.fps:.2f} fps · "
            f"{out.stat().st_size / (1024 * 1024):.1f} MB"
        )
        return out

    except Exception as exc:
        if bar is not None:
            bar.empty()
        st.error(f"{label} failed: {type(exc).__name__}: {exc}")
        with st.expander("Technical error details"):
            import traceback
            st.code(traceback.format_exc())
        return None


# ------------------------------------------------------------------------------ pages
st.markdown('<div class="vc-brand">Video<i>Craft</i> Studio AI</div>', unsafe_allow_html=True)
if not (shutil.which(config.FFMPEG_BIN) and shutil.which(config.FFPROBE_BIN)):
    st.error("FFmpeg/ffprobe is not installed on this server, so no video can be read or rendered. "
             "On Streamlit Cloud add a file named packages.txt (containing the lines `ffmpeg` and `fonts-dejavu-core`) "
             "to the root of your GitHub repository, then reboot the app.")
    st.stop()
page = st.radio("Page", ["Home", "Editor", "Export"], horizontal=True, label_visibility="collapsed",
                key="page")


show_flash()



def page_home() -> None:
    st.markdown('<div class="vc-hero">Edit video in your browser.<br>Rendered on your own server.</div>'
                '<div class="vc-sub">Upload clips, arrange them on the timeline, then export real MP4 files. '
                'Everything runs through FFmpeg on this machine; no external API or subscription is used.</div>',
                unsafe_allow_html=True)
    st.write("")
    uploader()
    c1, c2, c3 = st.columns(3)
    c1.metric("Clips on timeline", len(tl.clips))
    c2.metric("Media files", len(tl.media))
    c3.metric("Timeline length", vp.fmt_time(tl.total_duration()))
    st.markdown("#### What works today")
    st.markdown(
        "**Implemented (FFmpeg, tested):** trim, split, merge, crop, rotate/flip, speed, reverse, brightness/contrast/saturation, "
        "11 colour filters, 13 transitions, background music (mix or replace), mute, extract audio (MP3/WAV/M4A), text, "
        "SRT subtitles, image overlays, scene detection, silence detection, and FFmpeg MP4 export. Export dimensions are checked after rendering."
        "\n\n**Not implemented yet (needs extra development/hardware):** speech-to-text subtitles, subtitle translation, "
        "AI-assisted editing. See the README roadmap (faster-whisper / Argos Translate are the planned local options)."
    )
    st.caption("You are responsible for having the rights to any media you upload. Editing a video does not remove copyright.")


def clip_label(cid: str) -> str:
    c = tl.clip(cid)
    return f"{tl.index(cid) + 1}. {c.name} ({vp.fmt_time(c.length)})" if c else "-"


def media_panel() -> None:
    st.markdown("##### Media")
    uploader("Add media")
    for m in list(tl.media):
        with st.container(border=True):
            st.caption(f"{m.kind} · {m.name} · {vp.fmt_time(m.duration)}" if m.kind != "image" else f"image · {m.name}")
            cols = st.columns(3)
            if m.kind == "video" and cols[0].button("Add", key=f"add_{m.id}", help="Append to timeline"):
                ss.sel = tl.add_clip(m).id
                save()
                st.rerun()
            if m.kind == "video" and m.has_audio:
                fmt = cols[1].selectbox("fmt", list(vp.AUDIO_FORMATS), key=f"fmt_{m.id}", label_visibility="collapsed")
                if cols[2].button("Extract", key=f"ex_{m.id}", help="Extract the audio track"):
                    out = OUTPUTS / f"audio_{m.id}.{fmt}"
                    try:
                        vp.extract_audio(m.path, out, fmt)
                        ss[f"dl_{m.id}"] = str(out)
                    except (vp.MediaError, vp.FFmpegError) as exc:
                        st.error(str(exc))
                if ss.get(f"dl_{m.id}") and Path(ss[f"dl_{m.id}"]).is_file():
                    p = Path(ss[f"dl_{m.id}"])
                    with open(p, "rb") as fh:
                        st.download_button(f"Download {p.suffix[1:].upper()}", fh.read(), file_name=f"{Path(m.name).stem}{p.suffix}",
                                           key=f"dlb_{m.id}")
            used = any(c.media_id == m.id for c in tl.clips) or (tl.music and tl.music.media_id == m.id) \
                or any(i.media_id == m.id for i in tl.images)
            if st.button("Remove", key=f"rm_{m.id}", disabled=bool(used), help="Only unused media can be removed"):
                Path(m.path).unlink(missing_ok=True)
                tl.media.remove(m)
                save()
                st.rerun()


def properties_panel() -> None:
    st.markdown("##### Properties")
    if not tl.clips:
        st.info("Select or add a clip.")
        return
    ids = [c.id for c in tl.clips]
    if ss.sel not in ids:
        ss.sel = ids[0]
    ss.sel = st.selectbox("Clip", ids, index=ids.index(ss.sel), format_func=clip_label)
    c = tl.clip(ss.sel)
    k = c.id
    r = st.columns(4)
    if r[0].button("◀", key=f"l{k}", help="Move earlier"):
        tl.move_clip(k, -1); save(); st.rerun()
    if r[1].button("▶", key=f"r{k}", help="Move later"):
        tl.move_clip(k, 1); save(); st.rerun()
    if r[2].button("⧉", key=f"d{k}", help="Duplicate"):
        ss.sel = tl.duplicate_clip(k).id; save(); st.rerun()
    if r[3].button("🗑", key=f"x{k}", help="Delete clip"):
        tl.remove_clip(k); save(); st.rerun()

    t1, t2, t3, t4 = st.tabs(["Trim & split", "Transform", "Colour", "Audio"])
    with t1:
        lo, hi = st.slider("Trim (source seconds)", 0.0, float(c.source_duration), (float(c.start), float(c.end)),
                           step=0.1, key=f"trim{k}")
        c.start, c.end = lo, max(hi, lo + 0.1)
        c.speed = st.select_slider("Speed", [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0], c.speed, key=f"sp{k}")
        c.reverse = st.checkbox(f"Reverse (max {config.MAX_REVERSE_SECONDS} s)", c.reverse, key=f"rv{k}")
        at = st.number_input("Split at (source seconds)", 0.0, float(c.source_duration),
                             round((c.start + c.end) / 2, 1), 0.1, key=f"at{k}")
        if st.button("Split clip", key=f"sc{k}"):
            try:
                ss.sel = tl.split_clip(k, float(at))[0].id; save(); st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    with t2:
        c.rotate = st.select_slider("Rotate (clockwise °)", [0, 90, 180, 270], c.rotate, key=f"ro{k}")
        a, b = st.columns(2)
        c.flip_h = a.checkbox("Flip horizontal", c.flip_h, key=f"fh{k}")
        c.flip_v = b.checkbox("Flip vertical", c.flip_v, key=f"fv{k}")
        st.caption("Crop (% removed from each side)")
        a, b = st.columns(2)
        c.crop_l = a.slider("Left", 0, 45, int(c.crop_l), key=f"cl{k}")
        c.crop_r = b.slider("Right", 0, 45, int(c.crop_r), key=f"cr{k}")
        c.crop_t = a.slider("Top", 0, 45, int(c.crop_t), key=f"ct{k}")
        c.crop_b = b.slider("Bottom", 0, 45, int(c.crop_b), key=f"cb{k}")
    with t3:
        c.brightness = st.slider("Brightness", -0.5, 0.5, float(c.brightness), 0.05, key=f"br{k}")
        c.contrast = st.slider("Contrast", 0.5, 1.8, float(c.contrast), 0.05, key=f"co{k}")
        c.saturation = st.slider("Saturation", 0.0, 2.5, float(c.saturation), 0.05, key=f"sa{k}")
        names = list(vp.COLOR_FILTERS)
        c.filter = st.selectbox("Filter", names, names.index(c.filter) if c.filter in names else 0, key=f"fi{k}")
    with t4:
        if c.has_audio:
            c.mute = st.checkbox("Mute this clip", c.mute, key=f"mu{k}")
            c.volume = st.slider("Clip volume", 0.0, 2.0, float(c.volume), 0.05, key=f"vo{k}")
        else:
            st.caption("This clip has no audio track (silence is added automatically).")
        with st.expander("Detect silence / scenes (FFmpeg analysis)"):
            if st.button("Remove silent parts", key=f"sil{k}", disabled=not c.has_audio):
                try:
                    with st.spinner("Analysing audio…"):
                        spans = vp.detect_silence(c.path)
                    n = tl.keep_only(k, spans); ss.sel = tl.clips[min(tl.index(k), len(tl.clips) - 1)].id
                    save(); st.rerun()
                except (vp.MediaError, vp.FFmpegError, ValueError) as exc:
                    st.error(str(exc))
            if st.button("Split at scene changes", key=f"scn{k}"):
                try:
                    with st.spinner("Analysing video…"):
                        times = vp.detect_scenes(c.path)
                    n = tl.split_at_times(k, times)
                    st.toast(f"Split into {n + 1} clips") if n else st.info("No scene changes found at this sensitivity.")
                    if n:
                        save(); st.rerun()
                except (vp.MediaError, vp.FFmpegError) as exc:
                    st.error(str(exc))


def project_tabs() -> None:
    tt, tx, im, mu = st.tabs(["Transitions", "Text & subtitles", "Image overlays", "Music & audio"])
    with tt:
        names = list(vp.TRANSITIONS)
        cur = next((n for n, v in vp.TRANSITIONS.items() if v == tl.transition), "None")
        pick = st.selectbox("Transition between clips", names, names.index(cur))
        tl.transition = vp.TRANSITIONS[pick]
        tl.transition_dur = st.slider("Duration (s)", 0.2, 3.0, float(tl.transition_dur), 0.1)
        if tl.transition != "none":
            st.caption("Transitions overlap neighbouring clips, so the total length shrinks accordingly.")
    with tx:
        st.caption("Times are on the final video's timeline. Start = End = 0 shows the text for the whole video.")
        for t in list(tl.texts):
            with st.container(border=True):
                t.text = st.text_area("Text", t.text, key=f"tt{t.id}", height=70)
                a, b, c_, d = st.columns(4)
                t.start = a.number_input("Start", 0.0, 3600.0, float(t.start), 0.5, key=f"ts{t.id}")
                t.end = b.number_input("End", 0.0, 3600.0, float(t.end), 0.5, key=f"te{t.id}")
                t.position = c_.selectbox("Position", ["top", "center", "bottom"], ["top", "center", "bottom"].index(t.position), key=f"tp{t.id}")
                t.size = d.slider("Size", 20, 140, int(t.size), key=f"tz{t.id}")
                a, b, c_ = st.columns([1, 1, 2])
                t.color = a.color_picker("Colour", t.color, key=f"tc{t.id}")
                t.box = b.checkbox("Background box", t.box, key=f"tb{t.id}")
                if c_.button("Delete text", key=f"td{t.id}"):
                    tl.texts.remove(t); save(); st.rerun()
        if st.button("Add text"):
            tl.texts.append(TextOverlay(tlm.new_id(), "Your text", 0.0, min(3.0, max(1.0, tl.total_duration()))))
            save(); st.rerun()
        st.markdown("**Subtitles (SRT)**")
        tl.subtitles = st.text_area("Paste or edit SRT (you can also upload a .srt file in the media panel)", tl.subtitles,
                                    height=140, placeholder="1\n00:00:01,000 --> 00:00:03,000\nHello world")
        tl.subtitle_size = st.slider("Subtitle size", 12, 40, int(tl.subtitle_size))
        st.caption("Automatic speech-to-text is not implemented yet; write or import an .srt file.")
    with im:
        images = [m for m in tl.media if m.kind == "image"]
        if not images:
            st.info("Upload a PNG/JPG/WEBP in the media panel to use it as a logo or sticker.")
        else:
            pick = st.selectbox("Image", images, format_func=lambda m: m.name)
            if st.button("Add overlay"):
                tl.images.append(ImageOverlay(tlm.new_id(), pick.id, pick.name, pick.path)); save(); st.rerun()
        for o in list(tl.images):
            with st.container(border=True):
                st.caption(o.name)
                a, b, c_, d = st.columns(4)
                pos = ["top-left", "top-right", "bottom-left", "bottom-right", "center"]
                o.position = a.selectbox("Position", pos, pos.index(o.position), key=f"op{o.id}")
                o.scale_pct = b.slider("Width %", 5, 100, int(o.scale_pct), key=f"osz{o.id}")
                o.opacity = c_.slider("Opacity", 0.1, 1.0, float(o.opacity), 0.1, key=f"oa{o.id}")
                o.start = d.number_input("Start", 0.0, 3600.0, float(o.start), 0.5, key=f"os{o.id}")
                o.end = d.number_input("End (0 = all)", 0.0, 3600.0, float(o.end), 0.5, key=f"oe{o.id}")
                if st.button("Remove overlay", key=f"od{o.id}"):
                    tl.images.remove(o); save(); st.rerun()
    with mu:
        tl.mute_original = st.checkbox("Mute original audio of the whole project", tl.mute_original)
        audios = [m for m in tl.media if m.kind == "audio"]
        if not audios:
            st.info("Upload an MP3/WAV/M4A in the media panel for background music.")
        else:
            cur = next((i for i, m in enumerate(audios) if tl.music and m.id == tl.music.media_id), None)
            choice = st.selectbox("Background music", [None] + audios, 0 if cur is None else cur + 1,
                                  format_func=lambda m: "None" if m is None else m.name)
            if choice is None:
                tl.music = None
            else:
                if not tl.music or tl.music.media_id != choice.id:
                    tl.music = MusicTrack(choice.id, choice.name, choice.path)
                tl.music.volume = st.slider("Music volume", 0.0, 1.5, float(tl.music.volume), 0.05)
                tl.music.keep_original = st.checkbox("Keep original audio under the music", tl.music.keep_original,
                                                     disabled=tl.mute_original)
                tl.music.loop = st.checkbox("Loop music to fill the video", tl.music.loop)
                tl.music.fade_out = st.slider("Fade out (s)", 0.0, 10.0, float(tl.music.fade_out), 0.5)


def page_editor() -> None:
    left, mid, right = st.columns([1.1, 2.6, 1.4], gap="medium")
    with left:
        media_panel()
    with right:
        properties_panel()
    with mid:
        st.markdown("##### Preview")
        pv = Path(ss.preview) if ss.preview else None
        if pv and pv.is_file():
            st.video(str(pv))
        elif tl.clips and Path(tl.clips[0].path).is_file() and not tl.needs_finish() and len(tl.clips) == 1:
            st.video(tl.clips[0].path)
            st.caption("Original source. Use “Render preview” to see your edits.")
        else:
            st.markdown('<div class="vc-card vc-empty">Render a preview to see your edits here.</div>', unsafe_allow_html=True)
        if st.button("Render preview (480p, fast)", type="primary", disabled=not tl.clips):
            save()
            out = do_render(ExportSettings.preview(), "preview.mp4", "Preview")
            if out:
                ss.preview = str(out)
                st.rerun()
        st.markdown(tlm.timeline_html(tl, ss.sel), unsafe_allow_html=True)
        project_tabs()
    save()


def page_export() -> None:
    st.markdown("### Export")
    if not tl.clips:
        st.info("Add clips in the Editor first.")
        return
    a, b, c_ = st.columns(3)
    heights = {"720p HD": 720, "1080p Full HD": 1080, "1440p 2K": 1440}
    if config.ALLOW_4K:
        heights["2160p 4K"] = 2160
    label = a.selectbox("Resolution", list(heights), 1)
    orient = b.selectbox("Shape", ["landscape", "vertical", "square"], help="Vertical = 9:16 for Reels/TikTok/Shorts")
    fps = c_.selectbox("Frame rate", [24, 25, 30, 60], 2)
    if not config.ALLOW_4K:
        st.warning("4K export is disabled. Add VC_ALLOW_4K = \"true\" to Streamlit Cloud → App → Settings → Secrets, then reboot.")
    else:
        st.warning("4K is best-effort on Streamlit Cloud. Long/high-motion projects may exceed available RAM, CPU time, or temporary disk. Use a short test clip first.")
    quality = st.radio("Quality", ["High (CRF 18)", "Balanced (CRF 22)", "Small file (CRF 27)", "Fixed bitrate"],
                       index=0, horizontal=True)
    kbps = None
    if quality == "Fixed bitrate":
        kbps = st.number_input("Video bitrate (kbps)", 500, 80000, 8000, 500)
    presets = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow"]
    preset = st.selectbox("Encoder speed", presets, presets.index(config.FFMPEG_PRESET) if config.FFMPEG_PRESET in presets else 6,
                          help="Slow is recommended for your quality-first export. It takes longer; CRF controls visual quality.")
    q = ExportSettings(height=heights[label], orientation=orient, fps=fps, preset=preset, bitrate_kbps=kbps,
                       crf={"High": 18, "Balanced": 22, "Small": 27}.get(quality.split()[0], 22))
    w, h = q.size()
    st.caption(f"Target output: {w}×{h} · {fps} fps · MP4 / H.264 / AAC · about {vp.fmt_time(tl.total_duration())}. The app checks the actual rendered dimensions before download.")
    if st.button("Render final video", type="primary"):
        save()
        for old in OUTPUTS.glob("export_*.mp4"):
            old.unlink(missing_ok=True)
        ss.export = ""
        out = do_render(q, f"export_{q.height}p.mp4", "Export")
        if out:
            ss.export = str(out)
    ex = Path(ss.get("export", "") or "")
    if ex.is_file():
        st.success(f"Ready: {ex.stat().st_size / 1e6:.1f} MB")
        st.video(str(ex))
        with open(ex, "rb") as fh:
            st.download_button("Download MP4", fh, file_name=f"videocraft_{ex.stem}.mp4", mime="video/mp4")
        st.caption("Large files are read into server memory while downloading. For very large exports, copy the file from the Docker volume instead (see README).")


{"Home": page_home, "Editor": page_editor, "Export": page_export}[page]()

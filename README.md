# VideoCraft Studio AI

A browser-based video editor (Streamlit + FFmpeg) that you host yourself.
Deployment path: **GitHub repository → Oracle Cloud Ubuntu VM → Docker → public website**.
No API keys, subscriptions or paid services are needed.

> You are responsible for owning or having permission to use every video, song and image you upload.
> Editing a video does not remove its copyright.

## Features

**Implemented (FFmpeg, covered by automated tests):**
upload MP4/MOV/MKV/AVI/WEBM · trim · split · merge · reorder/duplicate/delete clips · crop · rotate/flip · speed 0.25×–4× ·
reverse · brightness/contrast/saturation · 11 colour filters · 13 transitions · background music (mix or replace, loop, fade out) ·
mute (per clip or whole project) · extract audio (MP3/WAV/M4A) · text overlays · SRT subtitles (burned in) · image overlays ·
scene detection · silence detection · 480p preview · export 720p/1080p/1440p/4K, landscape/vertical/square, MP4 H.264+AAC,
CRF or fixed bitrate · progress bar · download.

**Not implemented (needs more development and/or hardware):** speech-to-text subtitles, subtitle translation, AI-assisted editing.
Planned local, open-source options: [faster-whisper](https://github.com/SYSTRAN/faster-whisper) for transcription and
[Argos Translate](https://github.com/argosopentech/argos-translate) for translation. Whisper needs several GB of extra RAM/disk
and is slow on small CPU-only VMs, so it is deliberately not bundled. Until then, write or import `.srt` files.

**Known limits:** the timeline is a clip-sequence editor with a visual multi-track display (video, audio, music, text/overlays);
you edit through the properties panel and buttons, not by dragging clips. Text/subtitle/overlay times are on the *final* video's timeline.
Streamlit holds an uploaded file in server memory while it is received, so keep `VC_MAX_UPLOAD_MB` modest on small servers.
Downloads of very large exports are also read into memory.

## Project structure

```
videocraft-studio-ai/
├── app.py               Streamlit interface
├── video_processor.py   FFmpeg engine (filters, joins, overlays, music, detection)
├── timeline.py          Timeline model, render pipeline, timeline HTML
├── models.py            Data classes
├── config.py            Settings (environment variables)
├── requirements.txt     Python dependencies
├── Dockerfile           Installs FFmpeg + fonts + Streamlit, runs on 0.0.0.0:8501
├── docker-compose.yml   Restart policy, persistent volume, scratch volume
├── .env.example         Settings template
├── .gitignore  .dockerignore
├── tests/test_engine.py End-to-end FFmpeg tests
└── README.md
```
`packages.txt` is not needed: it is a Streamlit Community Cloud mechanism, and this project installs system packages in the Dockerfile.

## What was tested (and what was not)

Tested in the build sandbox with real FFmpeg 6.1 (`python -m unittest discover -s tests -v`, 27 tests, all passing): trim, speed, reverse,
rotate, crop, colour adjustments (checked by measuring pixel statistics), all 11 filters, merging clips with and without audio, all 13 transitions,
split, silence/scene detection, text, timed text, subtitles, image overlay, music mix/replace, mute, audio extraction, 720p bitrate export,
temp-folder cleanup, filename sanitising, JSON save/load. `app.py` was executed on all three pages against a stand-in for the Streamlit API
(catches Python errors only).

**Not tested in the sandbox:** the real Streamlit UI in a browser, the Docker build, ARM64, and the Oracle deployment steps (no network, no Docker there).
Expect to do a first-run check yourself (see "First-run checklist"). If something fails, copy the error text and ask for a fix.

## 1. Upload to GitHub (website only)

1. Unzip the project on your computer.
2. Go to github.com → **New repository** → name it `videocraft-studio-ai` → choose **Private** (recommended) → **Create repository**.
3. On the empty repository page click **uploading an existing file**.
4. Drag the *contents* of the unzipped folder (all files, plus the `tests` folder) into the browser. GitHub accepts folders by drag and drop (max 100 files per upload, 25 MB per file).
5. Scroll down → **Commit changes**.
6. Hidden files (names starting with a dot) are often skipped by file pickers. Check the repo shows `.gitignore` and `.dockerignore`; if not, use **Add file → Create new file**, type the name, paste the contents from the zip, commit. The app works without them, but `.gitignore` stops `.env` (your password) from ever being uploaded.
7. Never upload a file named `.env`.

## 2. Oracle Cloud account and VM

1. Sign up at oracle.com/cloud/free. A credit card is required for identity verification. Check Oracle's current Always Free page for what is included; limits and regional availability change.
2. In the console: **Compute → Instances → Create instance**.
3. Image: **Canonical Ubuntu 22.04 or 24.04**.
4. Shape: choose **Ampere A1 Flex (ARM)** if available (e.g. 2 OCPU / 12 GB RAM, if your free allowance covers it). Avoid the 1 GB AMD "Micro" shape: it is too small for video rendering. "Out of capacity" errors on A1 are common; retry later or try another availability domain.
5. Networking: keep the default VCN, assign a **public IPv4 address**.
6. SSH keys: let Oracle generate a key pair and **download the private key** (you cannot get it again).
7. Boot volume: increase to 50-100 GB (free allowance is shared across volumes).
8. Create, wait for **Running**, copy the **Public IP address**.

### Open the port (two places)

**a) Oracle network rule:** Instance page → click the **Subnet** → **Security Lists** → default list → **Add Ingress Rules**:
Source CIDR `0.0.0.0/0`, IP protocol TCP, Destination port `8501`. (To restrict access to yourself, use `YOUR.IP.ADDRESS/32`.)

**b) Ubuntu firewall on the VM** (Oracle's Ubuntu images block extra ports by default):
```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 8501 -j ACCEPT
sudo apt-get install -y iptables-persistent   # answer Yes to save current rules
sudo netfilter-persistent save
```

## 3. Connect and install Docker

Connect with the Oracle console's **Cloud Shell** / instance **Console connection**, or from any terminal:
```bash
ssh -i /path/to/private.key ubuntu@YOUR_PUBLIC_IP
```
Install Docker (official repository; works on ARM64 and AMD64):
```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
exit
```
Reconnect over SSH so the group change applies, then check: `docker run --rm hello-world`.

## 4. Clone, configure, run

```bash
git clone https://github.com/YOUR_USER/videocraft-studio-ai.git
cd videocraft-studio-ai
cp .env.example .env
nano .env          # set VC_PASSWORD to a long password; save with Ctrl+O, Enter, Ctrl+X
docker compose up -d --build
docker compose ps
docker compose logs -f      # Ctrl+C to stop watching
```
For a **private** repository, `git clone` asks for credentials: use your GitHub username and a **personal access token** (GitHub → Settings → Developer settings → Fine-grained tokens, read-only access to this repo) as the password.

Open `http://YOUR_PUBLIC_IP:8501` in a browser and sign in with your password.

### First-run checklist
1. Home page loads and asks for the password.
2. Upload a short MP4; it appears in Media and on the timeline.
3. Editor → **Render preview**; the video plays.
4. Export → 720p → **Render final video** → download and play the MP4.
5. Optional self-test inside the container: `docker compose exec videocraft python -m unittest discover -s tests`.

## 5. Update after changing files on GitHub

```bash
cd ~/videocraft-studio-ai
git pull
docker compose up -d --build
docker image prune -f
```
Projects live in the `videocraft_data` volume and survive updates.

## Settings (in `.env`)

| Variable | Default | Meaning |
|---|---|---|
| `VC_PASSWORD` | empty | Login password. **Set it before sharing the address.** |
| `VC_MAX_UPLOAD_MB` | 500 | Max size of one upload |
| `VC_SESSION_QUOTA_MB` | 2000 | Storage per browser session |
| `VC_MAX_RENDERS` | 1 | Simultaneous renders (others wait up to 15 min) |
| `VC_FFMPEG_PRESET` | veryfast | Encoder speed/size trade-off |
| `VC_FFMPEG_THREADS` | 0 | 0 = automatic; lower it to leave CPU for other things |
| `VC_ALLOW_4K` | auto | On automatically with 4+ CPU cores |
| `VC_RETENTION_HOURS` | 12 | Idle sessions and their files are deleted after this |

For small servers (1-2 GB RAM): `VC_MAX_UPLOAD_MB=100`, `VC_FFMPEG_PRESET=ultrafast`, `VC_ALLOW_4K=false`.

## Security notes

* Uploads are limited by extension and size, then verified with `ffprobe`; filenames are sanitised and prefixed with a random ID; FFmpeg is never run through a shell.
* Each browser session gets its own folder, named by a random 96-bit ID kept in the page address. Anyone with that exact URL can open that session, so treat it like a private link.
* Temporary render folders are deleted after every job; stale ones and old sessions are cleaned automatically.
* The built-in login is a single shared password over plain HTTP. For a real public launch, put a reverse proxy with HTTPS (e.g. Caddy or Nginx + Let's Encrypt on a domain name) in front and add per-user accounts. Passwords sent over plain HTTP can be intercepted.
* Streamlit warns about its own limits for untrusted public traffic; this app is built for you and people you trust.

## Troubleshooting

* **Page does not load:** both the Oracle ingress rule and the Ubuntu `iptables` rule are required. `docker compose ps` should show `healthy`.
* **"FFmpeg could not render"** with a message: the message shows FFmpeg's own error; copy it when asking for help.
* **Disk full:** `docker system df`, then `docker image prune -f`. Increase the boot/block volume in Oracle if needed.
* **Out of memory:** lower `VC_MAX_UPLOAD_MB`, avoid Reverse on long clips, keep `VC_MAX_RENDERS=1`.
* **Get a big export without the browser:** `docker cp videocraft:/data/sessions/<id>/outputs/export_1080p.mp4 .` then `scp` it.

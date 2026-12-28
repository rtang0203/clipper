# clipper

CLI tool for pulling and normalizing video clips from YouTube, TikTok, Instagram, X/Twitter, or local files into editor-ready footage.

## Setup

Requires `ffmpeg` (`brew install ffmpeg`) and Python 3.11+.

```bash
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

## Usage

```bash
# Single range (MM:SS-MM:SS)
./clip https://youtu.be/dQw4w9WgXcQ 0:42-0:55

# Multiple ranges and duration shorthand (START+DUR)
./clip https://youtu.be/dQw4w9WgXcQ 0:10-0:18 1:05+7

# Full clip (handy for short TikToks / Reels)
./clip https://www.tiktok.com/@user/video/123456

# Login-gated or rate-limited posts (e.g. Instagram)
./clip https://www.instagram.com/reel/... --cookies chrome

# Local file trim with custom output name and folder
./clip ./recording.mov 0:05-0:12 -o ./broll --name intro

# Audio-only (48kHz WAV) or stream-copied original (--raw)
./clip https://youtu.be/... 0:30-0:45 --audio-only
./clip https://youtu.be/... 0:30-0:45 --raw
```

`--raw` can only cut at keyframes, so the clip may start early and run several seconds longer than the range you asked for. Leave it off when you need exact cuts.

By default, clips are saved into `./clips/` as constant-frame-rate H.264 + 48kHz AAC `.mp4` files so they edit smoothly without variable-frame-rate audio drift.

## Verification

```bash
./scripts/check.sh
```

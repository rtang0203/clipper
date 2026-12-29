# clipper

CLI tool for pulling and normalizing video clips from YouTube, TikTok, Instagram, X/Twitter, or local files into editor-ready footage.

## Setup

Requires `ffmpeg` (`brew install ffmpeg`), Python 3.11+, and Node (`brew install node`), which `yt-dlp` uses to download from YouTube.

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

### Finding videos

`clip find` searches YouTube, has Gemini look through the most promising videos, and lists the shots it suggests. Type the numbers you want and they are saved at full quality. Each suggestion links to that moment on YouTube so you can check it first. Videos over 20 minutes are left out.

It needs a [Gemini API key](https://aistudio.google.com/api-keys) in `.env`:

```bash
GEMINI_API_KEY=your-key
```

```bash
# Suggest up to 5 shots, 3-8 seconds long
./clip find "high fashion runway"

# More, shorter shots, saved to another folder
./clip find "syringe medical close up" --count 10 --duration 2-5 -o ./broll

# Search 40 videos and look through the best 8
./clip find "rain on window stock footage" --limit 40 --top 8

# Only list the videos it would look through
./clip find "high fashion runway" --dry-run

# Plain YouTube results, no API key needed
./clip find "high fashion runway" --no-rank
```

Copy a URL from the results into `./clip <url> <range>` to pull a clip.

## Verification

```bash
./scripts/check.sh
```

# v2 Plan: Prompt-Driven Clip Search & LLM Selection

## Goal

Extend `clipper` so you can describe the footage you want and pull clean, editor-ready clips without manually hunting through videos:

```bash
./clip find "high fashion runway" --count 5 --duration 3-8
./clip find "syringe medical close up" --sources youtube,pexels --dry-run
```

v2 reuses v1's `download.py`, `media.py`, and `timestamps.py` for the final extraction and CFR H.264/AAC normalization.

---

**Status:** all five stages work for YouTube and Pexels via `clip find "query"`. Differences from the plan below:

- Ranking uses search metadata only, not chapters or transcripts.
- Previews are 240p HLS, and videos over 20 minutes are left out.
- Frames go to Gemini individually with an index (at most 90 per search) instead of as stitched contact sheets.
- The suggested shots are listed and pictured on one numbered board, and you choose which to save.
- `--source` takes one source at a time. Saved Pexels clips are credited in `SOURCES.md`.

Other sources and `clips.json` are not built yet.

---

## Pipeline Architecture (Cost-Controlled Funnel)

Sending raw multi-minute videos straight to a vision model is slow and expensive. Instead, narrow candidates in four cheap stages:

```
Prompt ("syringe medical")
  │
  ├─ 1. Search (0 tokens)
  │     Query adapters -> 15–20 candidate videos (metadata only)
  │
  ├─ 2. Text pre-filter (~1k–3k tokens)
  │     LLM ranks titles, descriptions, durations, chapters/transcripts
  │     -> top 3–5 candidate videos (and rough time windows if transcripts exist)
  │
  ├─ 3. Local shot sampling (0 tokens)
  │     Download low-res proxy (360p) -> detect scene cuts via ffmpeg/PySceneDetect
  │     -> extract 1 representative frame per shot -> tile into 3x3 timestamped contact sheets
  │
  ├─ 4. Visual judgment (~2k–15k tokens)
  │     Multimodal LLM inspects contact sheets, filters out watermarks / text overlays /
  │     talking heads, and returns ranked shot ranges (start, end, reason, score)
  │
  └─ 5. Final pull (v1 pipeline)
        Download ONLY the chosen timestamp ranges at full quality -> normalize to CFR MP4
```

### Why 360p proxies + contact sheets?
- Downloading 360p proxies for inspection is fast and tiny (a few MB).
- Scene-cut detection snaps timestamps to real camera cuts so clips don't start or end mid-transition.
- Tiling 9 timestamp-labeled frames into one ~1024×1024 contact sheet cuts image token count by ~5–9× compared to sending individual frames, while still giving the model enough detail to judge framing, lighting, and overlaid text.

---

## Source Adapters

| Source | Feasibility | Notes |
| --- | --- | --- |
| **YouTube** (`yt-dlp ytsearchN:` or Data API) | High (start here) | Broadest real-world footage; chapters and auto-captions help narrow long videos before touching pixels. |
| **Pexels / Pixabay / Internet Archive** | High (start here) | Free API keys, clean B-roll, zero watermarks, predictable licensing. Great for generic visual queries ("syringe medical", "rain on window"). |
| **TikTok / Instagram / X** | Low (defer) | Aggressive anti-bot and login walls break automated keyword search. Better handled in v1 via manual URL paste (`--cookies`), or a future browser-bookmark/playlist collector. |

---

## Token & Cost Budget

Typical single `find` query inspecting ~3 minutes of footage across 4 shortlisted videos (~60 sampled frames → ~7 contact sheets):

| Stage | Est. Input Tokens | Est. Output Tokens |
| --- | --- | --- |
| Metadata & transcript ranking | 1,000 – 3,000 | 300 |
| Visual judgment (7 contact sheets) | 2,000 – 10,000 | 500 |
| *(Alternative: native video @ 1 FPS)* | *(18,000 – 55,000)* | *(500)* |
| **Total (contact-sheet path)** | **~3k – 13k** | **~800** |

Estimated cost per search:
- **Flash-tier multimodal model** (e.g. Gemini Flash / Flash-Lite, GPT-4o-mini): **~$0.002 – $0.03**
- **Frontier multimodal model** (e.g. Gemini Pro, Claude Sonnet, GPT-4o): **~$0.05 – $0.25**

### Cost guardrails to build in
- Hard caps per run: `--top` (default `5`), 90 frames per search, and a `--dry-run` mode that prints shortlisted videos before calling the vision model (built).
- Optional local pre-filter (Phase 2b): run SigLIP / OpenCLIP locally on Apple Silicon to score sampled frames for free and only send the top 18–27 frames to the LLM for final taste/framing judgment.

---

## Proposed Code Layout

Keep v1 untouched (`./clip <url> ...` continues working directly) and add a `find` subcommand or separate entrypoint:

- `clipper/search.py` — `SearchResult` + YouTube search (built). Pexels is in `clipper/pexels.py` (built).
- `clipper/scenes.py` — `ffmpeg` scene-cut detection and frame extraction (built).
- `clipper/judge.py` — Thin Gemini client (structured JSON output) for video ranking and shot picking (built).
- `clipper/find.py` — Orchestrates the funnel and hands chosen shots to v1's extraction pipeline (built).

---

## Decisions to Make Before Building v2

1. **LLM provider:** Decided: Gemini Flash (`gemini-3.8-flash`), called directly with no provider wrapper.
2. **Stock APIs:** Decided: Pexels, through its official API.
3. **Selection UX:** Decided: list ranked shots and let you pick (`1,3,5`) before downloading full-res clips.
4. **Clip metadata:** Whether to save a small `clips.json` log with source URL + timestamps for attribution and re-pulling later.

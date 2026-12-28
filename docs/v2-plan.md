# v2 Plan: Prompt-Driven Clip Search & LLM Selection

## Goal

Extend `clipper` so you can describe the footage you want and pull clean, editor-ready clips without manually hunting through videos:

```bash
./clip find "high fashion runway" --count 5 --duration 3-8
./clip find "syringe medical close up" --sources youtube,pexels --dry-run
```

v2 reuses v1's `download.py`, `media.py`, and `timestamps.py` for the final extraction and CFR H.264/AAC normalization.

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
- Hard caps per run: `--max-videos` (default `4`), `--max-sheets` (default `8`), and a `--dry-run` mode that prints shortlisted videos + estimated token count before calling the vision model.
- Optional local pre-filter (Phase 2b): run SigLIP / OpenCLIP locally on Apple Silicon to score sampled frames for free and only send the top 18–27 frames to the LLM for final taste/framing judgment.

---

## Proposed Code Layout

Keep v1 untouched (`./clip <url> ...` continues working directly) and add a `find` subcommand or separate entrypoint:

- `clipper/search.py` — Source adapter protocol (`SearchResult`) + YouTube (`ytsearch`) and Pexels adapters.
- `clipper/scenes.py` — `ffmpeg` scene-cut detection (`select='gt(scene,0.3)'`), frame extraction, and 3×3 contact-sheet stitching with burned-in `MM:SS` labels.
- `clipper/judge.py` — Thin LLM client (structured JSON output) for stage-2 text ranking and stage-4 contact-sheet scoring.
- `clipper/find.py` — Orchestrates the funnel, interactive review or auto-download, then hands chosen `(url, TimeRange)` pairs to v1's extraction pipeline.

---

## Decisions to Make Before Building v2

1. **LLM provider:** Gemini API (cheap native video + vision via Flash) vs. OpenAI / Anthropic, or a provider-agnostic wrapper.
2. **Stock APIs:** Whether to wire in free Pexels/Pixabay API keys alongside YouTube search.
3. **Selection UX:** Auto-download top N clips directly, or print contact sheets / ranked candidates and let you pick (`1,3,5`) before downloading full-res clips.
4. **Clip metadata:** Whether to save a small `clips.json` log with source URL + timestamps for attribution and re-pulling later.

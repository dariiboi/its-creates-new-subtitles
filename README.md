# its creates new subtitles

Karaoke-style word-highlighted captions for music videos, including distorted or AI-generated audio. Uses the [Audioshake](https://www.audioshake.ai/) alignment API for precise word-level timestamps, then burns animated captions into the video with ffmpeg.

Active word highlights in yellow; the rest of the line stays white. Designed for vertical (9:16) music video content but configurable for any resolution.

## How it works

1. Extract audio from the video (ffmpeg → mp3)
2. Upload to Audioshake's alignment API
3. Poll until word-level timestamps come back
4. Render an ASS subtitle file with per-word color events
5. Burn the captions into the output video (ffmpeg)

## Requirements

- Python 3.10+
- ffmpeg (`brew install ffmpeg` on macOS)
- An [Audioshake API key](https://www.audioshake.ai/)

```bash
pip install -r requirements.txt
```

## Setup

```bash
cp .env.example .env
# edit .env and add your AUDIOSHAKE_API_KEY
```

Or export it directly:

```bash
export AUDIOSHAKE_API_KEY=your_key_here
```

## Usage

**Single file:**
```bash
python caption_video.py input.mp4
python caption_video.py input.mp4 output.mp4
```

**Batch:**
```bash
python caption_video.py "*.mp4"
python caption_video.py "*.mp4" -o /path/to/output/
```

Output is saved as `<input_stem>_captioned.mp4` next to the input by default.

## Test the API connection

Before a full run, verify your key and API connectivity:

```bash
python audioshake_test.py input.mp4
```

This uploads the audio, creates an alignment task, and prints the raw word-timestamp JSON — useful for debugging timing issues.

## Customization

All style constants are at the top of `caption_video.py`:

| Constant | Default | What it controls |
|---|---|---|
| `STYLE["fontsize"]` | `95` | Caption font size |
| `STYLE["font"]` | `"Bebas Neue"` | Font family (must be installed) |
| `STYLE["play_res_x/y"]` | `576 × 1024` | Reference resolution (set to your video dimensions) |
| `STYLE["margin_v"]` | `60` | Pixels from bottom |
| `COLOR_ACTIVE` | yellow | Active word color (ASS `&HBBGGRR` format) |
| `COLOR_INACTIVE` | white | Inactive word color |
| `GAP_THRESHOLD` | `0.3s` | Silence gap that splits a new caption line |
| `MIN_WORD_DURATION` | `0.0s` | Minimum time each word stays on screen |

## Notes

- Audioshake performs best on audio with clear vocal content. For heavily mixed tracks the alignment is still significantly better than generic ASR.
- The `.env` file is gitignored — never commit your API key.

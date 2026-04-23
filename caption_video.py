#!/usr/bin/env python3
"""
caption_video.py — Karaoke-style word-highlighted captions via Audioshake.
Purpose-built for music (incl. distorted/AI-generated vocals).

Pipeline:
  1. Extract audio from video (ffmpeg → mp3)
  2. Upload to Audioshake alignment API
  3. Poll until word timestamps are ready
  4. Render ASS karaoke subtitles (yellow active word, white inactive)
  5. Burn captions into output video (ffmpeg)

Usage:
    python caption_video.py input.mp4
    python caption_video.py input.mp4 output.mp4
    python caption_video.py "*.mp4"              # batch
    python caption_video.py "*.mp4" -o /out/dir/

Requires:
    pip install -r requirements.txt
    brew install ffmpeg                          # macOS
    AUDIOSHAKE_API_KEY in .env or environment
"""

import os, re, sys, time, json, glob, argparse, subprocess, tempfile
from pathlib import Path
from dotenv import load_dotenv
import requests

load_dotenv()

API_KEY = os.environ.get("AUDIOSHAKE_API_KEY")
if not API_KEY:
    raise RuntimeError(
        "AUDIOSHAKE_API_KEY not set. "
        "Add it to a .env file or export it in your shell."
    )

BASE    = "https://api.audioshake.ai"
HEADERS = {"x-api-key": API_KEY}

# ── Caption style ─────────────────────────────────────────────────────────────
# Tune these for different video dimensions or font preferences.

STYLE = dict(
    font       = "Bebas Neue",
    fontsize   = 95,
    primary    = "&H00FFFFFF",   # white (overridden inline per word)
    secondary  = "&H00FFFFFF",
    outline    = "&H00000000",   # black outline
    back       = "&H80000000",
    bold       = 0,
    outline_px = 4,
    shadow_px  = 0,
    alignment  = 2,              # 2 = bottom-center
    margin_v   = 60,
    margin_lr  = 20,
    play_res_x = 576,            # match your video width
    play_res_y = 1024,           # match your video height
)

COLOR_ACTIVE   = "&H0000FFFF"   # yellow — current word
COLOR_INACTIVE = "&H00FFFFFF"   # white  — rest of line

GAP_THRESHOLD     = 0.3   # seconds; gap >= this forces a new caption line
MIN_WORD_DURATION = 0.0   # minimum seconds a word stays on screen

ASS_HEADER = """\
[Script Info]
ScriptType: v4.00+
PlayResX: {play_res_x}
PlayResY: {play_res_y}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{fontsize},{primary},{secondary},{outline},{back},{bold},0,0,0,100,100,1,0,1,{outline_px},{shadow_px},{alignment},{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""".format(**STYLE)


# ── Audioshake API ─────────────────────────────────────────────────────────────

def extract_audio(video: str, out_path: str) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-i", video, "-vn", "-acodec", "libmp3lame", "-b:a", "192k", out_path],
        check=True, capture_output=True,
    )


def upload_asset(path: str) -> dict:
    with open(path, "rb") as f:
        r = requests.post(f"{BASE}/assets", headers=HEADERS, files={"file": f})
    r.raise_for_status()
    return r.json()


def create_alignment_task(asset_id: str) -> dict:
    r = requests.post(
        f"{BASE}/tasks",
        headers={**HEADERS, "Content-Type": "application/json"},
        json={"assetId": asset_id, "targets": [{"model": "alignment", "formats": ["json"]}]},
    )
    r.raise_for_status()
    return r.json()


def poll_task(task_id: str, timeout: int = 600) -> dict:
    start = time.time()
    last  = None
    while time.time() - start < timeout:
        r = requests.get(f"{BASE}/tasks/{task_id}", headers=HEADERS)
        r.raise_for_status()
        data     = r.json()
        targets  = data.get("targets") or []
        statuses = [t.get("status") for t in targets]
        summary  = ",".join(s or "?" for s in statuses)
        if summary != last:
            print(f"    status: {summary}  ({int(time.time() - start)}s)")
            last = summary
        if statuses and all(s in ("completed", "succeeded") for s in statuses):
            return data
        if any(s in ("failed", "error", "cancelled") for s in statuses):
            raise RuntimeError(f"Audioshake task failed: {json.dumps(data, indent=2)}")
        time.sleep(3)
    raise TimeoutError(f"Task {task_id} timed out after {timeout}s")


def fetch_alignment(task_result: dict) -> dict:
    for t in task_result.get("targets", []):
        for o in t.get("output", []):
            url = o.get("link") or o.get("url")
            fmt = (o.get("format") or "").lower()
            if url and fmt == "json":
                r = requests.get(url)
                r.raise_for_status()
                return r.json()
    raise RuntimeError("No alignment JSON in task output")


def alignment_to_words(alignment: dict) -> list[dict]:
    """Flatten Audioshake {lines:[{words:[{start,end,text}]}]} → word list."""
    words = []
    for line in alignment.get("lines", []):
        for w in line.get("words", []):
            text = re.sub(r"[^\w']+", "", (w.get("text") or "").upper())
            if not text:
                continue
            words.append({
                "word":  text,
                "start": round(float(w["start"]), 2),
                "end":   round(float(w["end"]),   2),
            })
    return words


# ── ASS rendering ──────────────────────────────────────────────────────────────

def ts(seconds: float) -> str:
    """Seconds → ASS timestamp H:MM:SS.cc"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def group_lines(words: list[dict], max_words: int = 4, max_secs: float = 2.5) -> list[list[dict]]:
    """Split word list into caption lines by gap, word count, or duration."""
    lines, cur = [], []
    for w in words:
        if cur and (w["start"] - cur[-1]["end"]) >= GAP_THRESHOLD:
            lines.append(cur)
            cur = []
        cur.append(w)
        if len(cur) >= max_words or (cur[-1]["end"] - cur[0]["start"]) >= max_secs:
            lines.append(cur)
            cur = []
    if cur:
        lines.append(cur)
    return lines


def build_ass(words: list[dict], ass_path: str) -> None:
    """One dialogue event per word; active word is yellow, rest are white."""
    lines  = group_lines(words)
    events = []
    for li, line in enumerate(lines):
        next_line_start = lines[li + 1][0]["start"] if li + 1 < len(lines) else float("inf")
        for i, active in enumerate(line):
            ev_start = max(0.0, active["start"])
            ev_end   = line[i + 1]["start"] if i + 1 < len(line) else active["end"]
            if i == len(line) - 1:
                ev_end = min(max(ev_start + MIN_WORD_DURATION, ev_end), next_line_start)
            parts = [
                f"{{\\1c{COLOR_ACTIVE if j == i else COLOR_INACTIVE}}}{w['word']}"
                for j, w in enumerate(line)
            ]
            events.append(f"Dialogue: 0,{ts(ev_start)},{ts(ev_end)},Default,,0,0,0,,{' '.join(parts)}")
    with open(ass_path, "w") as f:
        f.write(ASS_HEADER + "\n".join(events) + "\n")


def burn(video: str, ass: str, output: str) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-i", video, "-vf", f"ass={ass}", "-c:a", "copy", output],
        check=True,
    )


# ── Main ───────────────────────────────────────────────────────────────────────

def process(input_path: str, output_path: str | None = None, out_dir: str | None = None) -> Path:
    inp = Path(input_path)
    if out_dir:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{inp.stem}_captioned{inp.suffix}"
    elif output_path:
        out = Path(output_path)
    else:
        out = inp.parent / f"{inp.stem}_captioned{inp.suffix}"

    print(f"\n▶  {inp.name}")
    with tempfile.TemporaryDirectory() as tmp:
        audio = f"{tmp}/audio.mp3"
        ass   = f"{tmp}/captions.ass"

        print("  Extracting audio...")
        extract_audio(str(inp), audio)

        print("  Uploading to Audioshake...")
        asset    = upload_asset(audio)
        asset_id = asset.get("id") or asset.get("assetId")
        if not asset_id:
            raise RuntimeError(f"No asset id in upload response: {asset}")

        print(f"  Creating alignment task (asset {asset_id})...")
        task    = create_alignment_task(asset_id)
        task_id = task.get("id") or task.get("taskId")
        if not task_id:
            raise RuntimeError(f"No task id in task response: {task}")

        print(f"  Polling task {task_id}...")
        result    = poll_task(task_id)

        print("  Fetching alignment JSON...")
        alignment = fetch_alignment(result)
        words     = alignment_to_words(alignment)

        preview = "  ".join(f"{w['word']}@{w['start']:.2f}" for w in words[:6])
        print(f"  Got {len(words)} words: {preview}...")

        print("  Generating ASS captions...")
        build_ass(words, ass)

        print("  Burning captions...")
        burn(str(inp), ass, str(out))

    print(f"  ✓  {out}")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("input",  help="Input file or glob pattern (quote globs)")
    parser.add_argument("output", nargs="?", help="Output file (single-file mode only)")
    parser.add_argument("--out-dir", "-o", default=None, help="Output directory")
    args = parser.parse_args()

    expanded = sorted(glob.glob(args.input))
    if not expanded:
        expanded = [args.input]

    if len(expanded) > 1:
        out_dir = args.out_dir or str(Path(expanded[0]).parent / "captioned")
        for f in expanded:
            try:
                process(f, out_dir=out_dir)
            except Exception as e:
                print(f"  ✗  {f}: {e}")
    else:
        process(expanded[0], output_path=args.output, out_dir=args.out_dir)

#!/usr/bin/env python3
"""
audioshake_test.py — Smoke-test the Audioshake alignment API on one file.
Uploads audio, creates an alignment task, polls to completion, and prints the
raw word-timestamp JSON so you can verify the API is working before a full run.

Usage:
    python audioshake_test.py <video_or_audio>
"""

import os, sys, time, json, subprocess, tempfile, requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.environ.get("AUDIOSHAKE_API_KEY")
if not API_KEY:
    raise RuntimeError(
        "AUDIOSHAKE_API_KEY not set. "
        "Add it to a .env file or export it in your shell."
    )

BASE    = "https://api.audioshake.ai"
HEADERS = {"x-api-key": API_KEY}


def extract_audio(video: str, out_path: str) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-i", video, "-vn", "-acodec", "libmp3lame", "-b:a", "192k", out_path],
        check=True, capture_output=True,
    )


def upload_asset(path: str) -> dict:
    print(f"  Uploading {Path(path).name}...")
    with open(path, "rb") as f:
        r = requests.post(f"{BASE}/assets", headers=HEADERS, files={"file": f})
    if not r.ok:
        print(f"  Upload failed {r.status_code}: {r.text[:500]}")
        r.raise_for_status()
    return r.json()


def create_alignment_task(asset_id: str) -> dict:
    print(f"  Creating alignment task for asset {asset_id}...")
    r = requests.post(
        f"{BASE}/tasks",
        headers={**HEADERS, "Content-Type": "application/json"},
        json={"assetId": asset_id, "targets": [{"model": "alignment", "formats": ["json"]}]},
    )
    if not r.ok:
        print(f"  Create failed {r.status_code}: {r.text[:500]}")
        r.raise_for_status()
    return r.json()


def poll(task_id: str, timeout: int = 600) -> dict:
    print(f"  Polling task {task_id}...")
    start       = time.time()
    last_status = None
    while time.time() - start < timeout:
        r = requests.get(f"{BASE}/tasks/{task_id}", headers=HEADERS)
        r.raise_for_status()
        data     = r.json()
        targets  = data.get("targets") or []
        statuses = [t.get("status") for t in targets] or [data.get("status")]
        summary  = ",".join(s or "?" for s in statuses)
        if summary != last_status:
            print(f"    status: {summary}  ({int(time.time() - start)}s)")
            last_status = summary
        if all(s in ("completed", "succeeded") for s in statuses) and statuses:
            return data
        if any(s in ("failed", "error", "cancelled") for s in statuses):
            raise RuntimeError(f"Task failed: {json.dumps(data, indent=2)}")
        time.sleep(3)
    raise TimeoutError(f"Task {task_id} did not complete in {timeout}s")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python audioshake_test.py <video_or_audio>")
        sys.exit(1)

    inp = Path(sys.argv[1])
    print(f"\n▶  {inp.name}")

    with tempfile.TemporaryDirectory() as tmp:
        if inp.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}:
            audio = f"{tmp}/audio.mp3"
            print("  Extracting audio...")
            extract_audio(str(inp), audio)
        else:
            audio = str(inp)

        asset = upload_asset(audio)
        print(f"\n=== UPLOAD RESPONSE ===\n{json.dumps(asset, indent=2)}\n")

        asset_id = asset.get("id") or asset.get("assetId")
        if not asset_id:
            print("No asset id — check the response above.")
            sys.exit(1)

        task = create_alignment_task(asset_id)
        print(f"\n=== TASK CREATE RESPONSE ===\n{json.dumps(task, indent=2)}\n")

        task_id = task.get("id") or task.get("taskId")
        if not task_id:
            print("No task id — check the response above.")
            sys.exit(1)

        result = poll(task_id)
        print(f"\n=== FINAL TASK RESPONSE ===\n{json.dumps(result, indent=2)}\n")

        for t in result.get("targets", []):
            for o in t.get("output", []):
                url = o.get("link") or o.get("url")
                fmt = (o.get("format") or "").lower()
                if url and fmt == "json":
                    print(f"\n  Fetching output JSON: {url[:120]}...")
                    r = requests.get(url)
                    r.raise_for_status()
                    payload = r.json()
                    print(f"\n=== ALIGNMENT JSON ({len(json.dumps(payload))} bytes) ===")
                    print(json.dumps(payload, indent=2)[:3000])

#!/usr/bin/env python3
"""Step 3: download free stock clips from Pexels for each scene.

One clip per scene, named media/scene_01.mp4 and so on. A manifest keeps the
source page and the photographer so the credit is never lost. Free Pexels API
key, 200 requests an hour on the free tier, and the pipeline uses about one
request per scene.

Usage:
    python fetch_media.py                       # needs PEXELS_API_KEY
    python fetch_media.py --offline             # generated test clips, no key
    python fetch_media.py --orientation portrait
"""
from __future__ import annotations

import argparse
import json
import time

import requests

import common

SEARCH_URL = "https://api.pexels.com/videos/search"
FALLBACK_QUERY = "home workout bodyweight"
MAX_BYTES = 60 * 1024 * 1024


def pick_best_file(files: list[dict], want_portrait: bool, min_w: int = 1080, min_h: int = 1080) -> dict | None:
    """Pick the smallest file that still covers the canvas, else the largest one."""
    usable = []
    for item in files or []:
        link = item.get("link")
        width, height = int(item.get("width") or 0), int(item.get("height") or 0)
        if not link or width <= 0 or height <= 0:
            continue
        if want_portrait and height < width:
            continue
        if not want_portrait and width < height:
            continue
        usable.append(item)
    if not usable:
        usable = [f for f in (files or []) if f.get("link")]
    if not usable:
        return None

    def score(item: dict) -> tuple:
        width, height = int(item.get("width") or 0), int(item.get("height") or 0)
        pixels = width * height
        big_enough = width >= min_w and height >= min_h
        # big enough first, smallest of those; otherwise the largest available
        return (0 if big_enough else 1, pixels if big_enough else -pixels)

    return sorted(usable, key=score)[0]


def search(query: str, api_key: str, orientation: str, per_page: int = 8) -> list[dict]:
    response = requests.get(
        SEARCH_URL,
        headers={"Authorization": api_key},
        params={"query": query, "orientation": orientation, "size": "medium", "per_page": per_page},
        timeout=60,
    )
    if response.status_code == 401:
        raise SystemExit("Pexels rejected the key (401). Check PEXELS_API_KEY.")
    if response.status_code != 200:
        raise RuntimeError(f"Pexels HTTP {response.status_code}: {response.text[:300]}")
    return response.json().get("videos", [])


def download(url: str, path, max_bytes: int = MAX_BYTES) -> None:
    with requests.get(url, stream=True, timeout=180) as response:
        response.raise_for_status()
        written = 0
        with open(path, "wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                written += len(chunk)
                if written > max_bytes:
                    raise RuntimeError(f"file larger than {max_bytes // (1024 * 1024)} MB, skipping")
                handle.write(chunk)
    if written < 20_000:
        raise RuntimeError("downloaded file looks too small to be a video")


def offline_clip(path, seconds: float, width: int, height: int, index: int) -> None:
    """Colour bars clip with a moving element, so timing can be checked visually."""
    colors = ["0x101014", "0x1a1016", "0x141018", "0x101a14", "0x1a1a10"]
    color = colors[index % len(colors)]
    common.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c={color}:s={width}x{height}:r=30:d={max(seconds, 1):.2f}",
            "-f", "lavfi", "-i", f"testsrc2=s={width // 6}x{height // 6}:r=30:d={max(seconds, 1):.2f}",
            "-filter_complex", "[0:v][1:v]overlay=x=(W-w)/2:y=(H-h)/2",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
            "-t", f"{max(seconds, 1):.2f}", str(path),
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch stock clips for each scene.")
    parser.add_argument("--script", default=str(common.SCRIPT_PATH))
    parser.add_argument("--orientation", default=common.get_env("MEDIA_ORIENTATION", "portrait"),
                        choices=["portrait", "landscape"])
    parser.add_argument("--offline", action="store_true", help="generate test clips instead of downloading")
    parser.add_argument("--per-scene", type=int, default=1, help="clips per scene (default 1)")
    parser.add_argument("--width", type=int, default=1080)
    parser.add_argument("--height", type=int, default=1920)
    args = parser.parse_args()

    script = common.load_json(args.script)
    if not script:
        raise SystemExit(f"{args.script} not found. Run generate_script.py first.")
    scenes = script.get("scenes") or []
    if not scenes:
        raise SystemExit("script has no scenes")

    common.ensure_dirs()
    api_key = None if args.offline else common.get_env("PEXELS_API_KEY", required=True)

    manifest = {"orientation": args.orientation, "source": "pexels", "clips": []}
    total_words = sum(common.word_count(s.get("narration", "")) for s in scenes) or 1

    for index, scene in enumerate(scenes, start=1):
        share = common.word_count(scene.get("narration", "")) / total_words
        seconds = max(3.0, round(share * 62, 1))
        target = common.MEDIA_DIR / f"scene_{index:02d}.mp4"
        query = (scene.get("visual") or FALLBACK_QUERY).strip()[:80]

        if args.offline:
            common.log(f"scene {index}: offline clip ({seconds}s)")
            offline_clip(target, seconds, args.width, args.height, index)
            manifest["clips"].append({"scene": index, "path": target.name, "query": query, "source": "offline"})
            continue

        if target.exists() and target.stat().st_size > 20_000:
            common.log(f"scene {index}: already downloaded, keeping {target.name}")
            manifest["clips"].append({"scene": index, "path": target.name, "query": query, "source": "cache"})
            continue

        entry = None
        for attempt_query in (query, FALLBACK_QUERY):
            try:
                videos = search(attempt_query, api_key, args.orientation)
            except RuntimeError as exc:
                common.warn(f"scene {index}: search failed ({exc})")
                videos = []
            for video in videos:
                file_info = pick_best_file(video.get("video_files", []), args.orientation == "portrait")
                if not file_info:
                    continue
                try:
                    download(file_info["link"], target)
                except Exception as exc:  # noqa: BLE001 - try the next clip
                    common.warn(f"scene {index}: download failed ({exc})")
                    continue
                entry = {
                    "scene": index,
                    "path": target.name,
                    "query": attempt_query,
                    "source": "pexels",
                    "pexels_id": video.get("id"),
                    "page": video.get("url"),
                    "photographer": (video.get("user") or {}).get("name"),
                    "width": file_info.get("width"),
                    "height": file_info.get("height"),
                }
                break
            if entry:
                break
            common.log(f"scene {index}: nothing usable for {attempt_query!r}, trying fallback")

        if not entry:
            common.warn(f"scene {index}: no stock clip found, using a dark placeholder")
            offline_clip(target, seconds, args.width, args.height, index)
            entry = {"scene": index, "path": target.name, "query": query, "source": "placeholder"}

        common.log(f"scene {index}: {entry.get('source')} clip for {query!r}")
        manifest["clips"].append(entry)
        time.sleep(1.2)

    common.save_json(common.MEDIA_MANIFEST, manifest)
    missing = [c["scene"] for c in manifest["clips"] if c.get("source") == "placeholder"]
    common.log(f"media ready: {len(manifest['clips'])} clips, placeholders: {missing or 'none'}")
    print(json.dumps({"clips": len(manifest["clips"]), "placeholders": missing}))


if __name__ == "__main__":
    main()

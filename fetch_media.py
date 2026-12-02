#!/usr/bin/env python3
"""Step 3: download free stock clips from Pixabay for each scene.

One clip per scene, named media/scene_01.mp4 and so on. A manifest keeps the
source page, the author and the licence trail, and media/credits.txt is a
plain-text list you can copy into a description if you want to credit Pixabay.

Pixabay allows 100 requests per minute on the free key and asks that results
show where the footage comes from, so the manifest and the credits file are
written on every run.

Usage:
    python fetch_media.py                        # needs PIXABAY_API_KEY
    python fetch_media.py --offline              # generated test clips, no key
    python fetch_media.py --orientation portrait
"""
from __future__ import annotations

import argparse
import json
import re
import time

import requests

import common

SEARCH_URL = "https://pixabay.com/api/videos/"
FALLBACK_QUERY = "home workout"
MAX_BYTES = 60 * 1024 * 1024
PER_PAGE = 15
CREDITS_PATH = common.MEDIA_DIR / "credits.txt"
QUALITIES = ("large", "medium", "small", "tiny")
DEFAULT_MIN_RELEVANCE = 0.5

# Words that carry no search value in a stock library, and fitness words mapped
# to the plain term a stock library actually indexes.
NOISE_WORDS = {
    "a", "an", "the", "of", "in", "on", "at", "with", "and", "or", "to", "for",
    "man", "woman", "men", "women", "person", "people", "someone", "his", "her",
    "their", "some", "very", "doing", "using", "sitting", "standing", "slow",
    "slowly", "calm", "calmly", "controlled", "single", "two", "three", "one",
    "after", "before", "while", "during", "then", "into", "from", "over", "again",
    "next", "to", "up", "out", "down", "off", "about", "that", "this",
}
TERM_MAP = {
    "exercise": "workout",
    "exercising": "workout",
    "training": "workout",
    "mat": "exercise mat",
    "squats": "squat",
    "pushups": "push up",
    "pushup": "push up",
    "stretch": "stretching",
    "walk": "walking",
    "run": "running",
    "weights": "dumbbell",
    "dumbbells": "dumbbell",
    "tape": "measuring tape",
    "notebook": "notebook",
    "journal": "notebook",
    "bottle": "water bottle",
    "scale": "weight scale",
    "food": "healthy food",
    "meal": "healthy food",
    "protein": "protein food",
    "sleep": "sleeping",
    "calendar": "calendar",
    "phone": "phone",
}


def keywords(visual: str) -> list[str]:
    """Turn a descriptive visual line into plain search words."""
    words = re.findall(r"[a-z0-9]+", (visual or "").lower())
    out: list[str] = []
    for word in words:
        if word in NOISE_WORDS:
            continue
        mapped = TERM_MAP.get(word, word)
        if mapped not in out:
            out.append(mapped)
    return out


def build_queries(visual: str, limit: int = 3) -> list[str]:
    """Short, specific queries first, then a broad fallback.

    Stock libraries match tags, not sentences: "tired person sitting on an
    exercise mat" finds nothing, "tired workout" finds a gym.
    """
    words = keywords(visual)
    candidates: list[str] = []
    if words:
        candidates.append(" ".join(words[:2]))
        if len(words) > 2:
            candidates.append(" ".join(words[:3]))
        candidates.append(words[0])
    candidates.append(FALLBACK_QUERY)
    ordered: list[str] = []
    for query in candidates:
        query = query.strip()
        if query and query not in ordered:
            ordered.append(query)
    return ordered[:limit]


def relevance(hit: dict, query: str) -> float:
    """Share of the query words that appear in the clip's tags or title.

    Pixabay happily returns popular clips that have nothing to do with the
    query, so a clip is only used when its own tags support the scene.
    """
    terms = [t for t in re.findall(r"[a-z0-9]+", (query or "").lower()) if t]
    if not terms:
        return 0.0
    text = f"{hit.get('tags', '')} {hit.get('pageURL', '')} {hit.get('type', '')}".lower()
    matched = sum(1 for term in terms if term in text)
    return matched / len(terms)


def hit_files(hit: dict) -> list[dict]:
    """Flatten the videos dict of one Pixabay hit into a list of files."""
    files = []
    for quality in QUALITIES:
        item = (hit.get("videos") or {}).get(quality) or {}
        url = item.get("url")
        if not url:
            continue
        files.append(
            {
                "link": url,
                "width": int(item.get("width") or 0),
                "height": int(item.get("height") or 0),
                "size": int(item.get("size") or 0),
                "quality": quality,
            }
        )
    return files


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
        return (0 if big_enough else 1, pixels if big_enough else -pixels)

    return sorted(usable, key=score)[0]


def is_portrait(hit: dict) -> bool:
    best = pick_best_file(hit_files(hit), want_portrait=False)
    if not best:
        return False
    return int(best["height"]) > int(best["width"])


def rank_hits(hits: list[dict], want_portrait: bool) -> list[dict]:
    """Vertical clips first when we are building a 9:16 video.

    Pixabay has no orientation filter on the video endpoint, so the preference
    is applied here and any clip is still allowed as a fallback, because the
    builder crops to the canvas anyway.
    """
    if not want_portrait:
        return list(hits)
    vertical = [hit for hit in hits if is_portrait(hit)]
    landscape = [hit for hit in hits if not is_portrait(hit)]
    return vertical + landscape


def search(query: str, api_key: str, per_page: int = PER_PAGE) -> list[dict]:
    response = requests.get(
        SEARCH_URL,
        params={
            "key": api_key,
            "q": query[:100],
            "video_type": "all",
            "safesearch": "true",
            "order": "popular",
            "per_page": max(3, min(int(per_page), 200)),
            "page": 1,
        },
        timeout=60,
    )
    if response.status_code == 400 and "key" in response.text.lower():
        raise SystemExit(
            "Pixabay rejected the key. Check PIXABAY_API_KEY (get one free at https://pixabay.com/api/docs/)."
        )
    if response.status_code == 429:
        raise RuntimeError("Pixabay rate limit hit (100 requests per minute). Wait a minute and retry.")
    if response.status_code != 200:
        raise RuntimeError(f"Pixabay HTTP {response.status_code}: {response.text[:300]}")
    return response.json().get("hits", [])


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


def write_credits(clips: list[dict]) -> None:
    lines = ["Stock footage from Pixabay (https://pixabay.com) — free for commercial use under the Pixabay Content License.", ""]
    for clip in clips:
        if clip.get("source") != "pixabay":
            continue
        lines.append(
            f"Scene {clip['scene']:02d}: {clip.get('author') or 'Pixabay contributor'} — {clip.get('page') or 'https://pixabay.com/videos/'}"
        )
    CREDITS_PATH.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch stock clips for each scene from Pixabay.")
    parser.add_argument("--script", default=str(common.SCRIPT_PATH))
    parser.add_argument("--orientation", default=common.get_env("MEDIA_ORIENTATION", "portrait"),
                        choices=["portrait", "landscape"])
    parser.add_argument("--offline", action="store_true", help="generate test clips instead of downloading")
    parser.add_argument("--min-relevance", type=float, default=DEFAULT_MIN_RELEVANCE,
                        help="share of the query words that must appear in the clip tags (0-1)")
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
    api_key = None if args.offline else common.get_env("PIXABAY_API_KEY", required=True)
    want_portrait = args.orientation == "portrait"

    manifest = {"orientation": args.orientation, "source": "pixabay", "clips": []}
    total_words = sum(common.word_count(s.get("narration", "")) for s in scenes) or 1

    for index, scene in enumerate(scenes, start=1):
        share = common.word_count(scene.get("narration", "")) / total_words
        seconds = max(3.0, round(share * 62, 1))
        target = common.MEDIA_DIR / f"scene_{index:02d}.mp4"
        visual = (scene.get("visual") or FALLBACK_QUERY).strip()[:100]

        if args.offline:
            common.log(f"scene {index}: offline clip ({seconds}s)")
            offline_clip(target, seconds, args.width, args.height, index)
            manifest["clips"].append({"scene": index, "path": target.name, "query": visual, "source": "offline"})
            continue

        if target.exists() and target.stat().st_size > 20_000:
            common.log(f"scene {index}: already downloaded, keeping {target.name}")
            manifest["clips"].append({"scene": index, "path": target.name, "query": visual, "source": "cache"})
            continue

        entry = None
        for attempt_query in build_queries(visual):
            try:
                hits = rank_hits(search(attempt_query, api_key), want_portrait)
            except RuntimeError as exc:
                common.warn(f"scene {index}: search failed ({exc})")
                hits = []
            relevant = [hit for hit in hits if relevance(hit, attempt_query) >= args.min_relevance]
            common.log(
                f"scene {index}: {len(hits)} hits for {attempt_query!r}, {len(relevant)} relevant"
            )
            for hit in relevant[:4]:
                file_info = pick_best_file(hit_files(hit), want_portrait)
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
                    "relevance": round(relevance(hit, attempt_query), 2),
                    "source": "pixabay",
                    "pixabay_id": hit.get("id"),
                    "page": hit.get("pageURL"),
                    "author": hit.get("user"),
                    "duration": hit.get("duration"),
                    "width": file_info.get("width"),
                    "height": file_info.get("height"),
                    "quality": file_info.get("quality"),
                }
                break
            if entry:
                break
            common.log(f"scene {index}: nothing relevant for {attempt_query!r}, trying the next query")

        if not entry:
            common.warn(f"scene {index}: no stock clip found, using a dark placeholder")
            offline_clip(target, seconds, args.width, args.height, index)
            entry = {"scene": index, "path": target.name, "query": visual, "source": "placeholder"}

        common.log(f"scene {index}: {entry.get('source')} clip for {entry.get('query')!r}")
        manifest["clips"].append(entry)
        time.sleep(1.2)

    common.save_json(common.MEDIA_MANIFEST, manifest)
    write_credits(manifest["clips"])
    missing = [c["scene"] for c in manifest["clips"] if c.get("source") == "placeholder"]
    common.log(f"media ready: {len(manifest['clips'])} clips, placeholders: {missing or 'none'}")
    print(json.dumps({"clips": len(manifest["clips"]), "placeholders": missing}))


if __name__ == "__main__":
    main()

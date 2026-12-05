#!/usr/bin/env python3
"""Vet free Pixabay clips once, so every later episode can use them straight away.

The channel builds every scene from real footage. Searching and frame-checking
from scratch on every run costs a minute or two and, worse, the check is not
stable: the same walking clip can pass one day and be rejected the next, which
decides whether a scene gets footage or falls back to a text card.

This job does that work once. It searches a fixed list of themes the channel
needs, downloads the best hits, checks each clip with the Gemini frame check and
writes the ones that passed to assets/clip_library.json: the Pixabay id, the
page, the author, the theme, what the footage shows and the file link. Only that
small JSON file goes into the repo, never the footage itself.

Usage:
    python vet_library.py                    # top up the library
    python vet_library.py --per-theme 2      # clips to keep for each theme
    python vet_library.py --themes walking   # only themes containing this word
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

import common
import fetch_media

# What the channel actually shows: everyday movement, simple food and drink,
# sleep and planning. Each theme is a plain stock search, the way a stock library
# indexes it.
THEMES = [
    "walking outdoors",
    "walking street",
    "walking park",
    "walking stairs",
    "walking dog",
    "home workout",
    "push up",
    "squat",
    "dumbbell home",
    "stretching home",
    "jumping rope",
    "exercise mat",
    "eggs breakfast",
    "healthy breakfast",
    "cutting fruit",
    "healthy food",
    "protein food",
    "meal prep",
    "opening fridge",
    "fruit bowl",
    "kitchen cooking",
    "eating fast food",
    "yogurt",
    "drinking water",
    "pouring water",
    "water bottle",
    "pouring juice",
    "drinking soda",
    "alarm clock",
    "waking up morning",
    "sleeping bed",
    "calendar planning",
    "family cooking",
    "eating table family",
]

VET_DIR = common.OUTPUT_DIR / "vet"


def existing_ids(library: list[dict]) -> set:
    return {item.get("id") for item in library}


def vet_theme(theme: str, api_key: str, vision_key: str, per_theme: int,
              max_checks: int, used_ids: set) -> list[dict]:
    """Search one theme and keep the clips the frame check accepts."""
    kept: list[dict] = []
    checks = 0
    narration = f"a calm channel about losing fat at home: {theme}"
    hits = fetch_media.rank_hits(fetch_media.search(theme, api_key), want_portrait=True)
    scored = sorted(
        ((fetch_media.relevance(hit, theme), hit) for hit in hits),
        key=lambda pair: -pair[0],
    )
    relevant = [pair for pair in scored if pair[0] >= fetch_media.DEFAULT_MIN_RELEVANCE]
    common.log(f"{theme!r}: {len(hits)} hits, {len(relevant)} relevant")
    for score, hit in relevant:
        if len(kept) >= per_theme or checks >= max_checks:
            break
        if hit.get("id") in used_ids:
            continue
        file_info = fetch_media.pick_best_file(fetch_media.hit_files(hit), want_portrait=True)
        if not file_info:
            continue
        target = VET_DIR / f"{hit.get('id')}.mp4"
        try:
            fetch_media.download(file_info["link"], target)
        except Exception as exc:  # noqa: BLE001 - try the next clip
            common.warn(f"{theme!r}: download failed for {hit.get('id')} ({exc})")
            continue
        checks += 1
        frame = fetch_media.save_review_frame(target, 0)
        verdict = fetch_media.check_clip(target, frame, theme, narration, vision_key)
        if not verdict.get("match"):
            common.warn(f"{theme!r}: rejected {hit.get('id')} - {verdict.get('shows') or '?'} ({verdict.get('why')})")
            target.unlink(missing_ok=True)
            continue
        used_ids.add(hit.get("id"))
        kept.append({
            "id": hit.get("id"),
            "page": hit.get("pageURL"),
            "author": hit.get("user"),
            "query": theme,
            "shows": verdict.get("shows", ""),
            "tags": [t.strip() for t in str(hit.get("tags") or "").split(",") if t.strip()],
            "url": file_info["link"],
            "width": file_info.get("width"),
            "height": file_info.get("height"),
            "quality": file_info.get("quality"),
            "duration": hit.get("duration"),
            "relevance": round(score, 2),
        })
        target.unlink(missing_ok=True)
        common.log(f"{theme!r}: kept {hit.get('id')} - {verdict.get('shows')}")
    if not kept:
        common.warn(f"{theme!r}: nothing passed the frame check")
    return kept


def main() -> None:
    parser = argparse.ArgumentParser(description="Vet Pixabay clips into the channel library.")
    parser.add_argument("--per-theme", type=int, default=2)
    parser.add_argument("--max-checks", type=int, default=3,
                        help="how many clips to download and check for one theme")
    parser.add_argument("--themes", default=None, help="only themes containing this word")
    args = parser.parse_args()

    api_key = common.get_env("PIXABAY_API_KEY", required=True)
    vision_key = common.get_env("GEMINI_API_KEY", required=True)
    VET_DIR.mkdir(parents=True, exist_ok=True)

    data = common.load_json(fetch_media.LIBRARY_PATH, default=None) or {}
    library = [c for c in (data.get("clips") or []) if isinstance(c, dict)]
    used_ids = existing_ids(library)
    common.log(f"library has {len(library)} clips before this run")

    themes = [t for t in THEMES if not args.themes or args.themes.lower() in t.lower()]
    added = 0
    for theme in themes:
        new = vet_theme(theme, api_key, vision_key, args.per_theme, args.max_checks, used_ids)
        library.extend(new)
        added += len(new)
        if new:
            common.save_json(fetch_media.LIBRARY_PATH, {
                "version": 1,
                "source": "pixabay",
                "license": "Pixabay Content License - free for commercial use, no attribution required",
                "clips": sorted(library, key=lambda c: (str(c.get("query")), c.get("id") or 0)),
            })
        time.sleep(1.2)

    common.save_json(fetch_media.LIBRARY_PATH, {
        "version": 1,
        "source": "pixabay",
        "license": "Pixabay Content License - free for commercial use, no attribution required",
        "clips": sorted(library, key=lambda c: (str(c.get("query")), c.get("id") or 0)),
    })
    by_theme: dict[str, int] = {}
    for clip in library:
        by_theme[clip.get("query", "")] = by_theme.get(clip.get("query", ""), 0) + 1
    common.log(f"library now has {len(library)} clips (+{added} this run), "
               f"{len(by_theme)} themes")
    for theme in sorted(by_theme):
        common.log(f"  {theme}: {by_theme[theme]}")


if __name__ == "__main__":
    main()

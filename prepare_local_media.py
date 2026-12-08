#!/usr/bin/env python3
"""Hand purffle-shorts the clips fetch_media.py already vetted, by name.

purffle-shorts only looks at a local file's name when it picks footage for a
scene, so every clip in media/manifest.json is copied to media/named/ as
<scene>_<query words>.mp4. The scene that asks for "fruit bowl" then gets the
clip that was chosen and checked for "fruit bowl" instead of a fresh search.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import common

MEDIA_DIR = common.ROOT / "media"
NAMED_DIR = MEDIA_DIR / "named"


def main() -> None:
    manifest = common.load_json(MEDIA_DIR / "manifest.json") or {}
    clips = manifest.get("clips") or []
    NAMED_DIR.mkdir(parents=True, exist_ok=True)
    for old in NAMED_DIR.glob("*.mp4"):
        old.unlink()
    copied = 0
    for clip in clips:
        source = MEDIA_DIR / str(clip.get("path") or "")
        if not source.is_file():
            continue
        query = re.sub(r"[^a-z0-9]+", "-", str(clip.get("query") or "").lower()).strip("-")
        scene = int(clip.get("scene") or 0)
        shutil.copyfile(source, NAMED_DIR / f"{scene:02d}_{query or 'clip'}.mp4")
        copied += 1
    common.log(f"named {copied} vetted clips in media/named")
    if not copied:
        raise SystemExit("no vetted clips to name: fetch_media.py produced no manifest entries")


if __name__ == "__main__":
    main()

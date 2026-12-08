#!/usr/bin/env python3
"""Step 4 (replacement for build_video.py): render the 9:16 video with purffle-shorts.

The script queue stays ours (output/script.json, same format generate_script.py writes),
and the upload stays upload.py. Only the assembly and caption layer comes from
purffle-shorts, so we get word-by-word captions, the fixed hook, -14 LUFS audio,
sound effects and the end CTA.

Usage:
    python purffle_render.py                                  # output/script.json -> output/final_9x16.mp4
    python purffle_render.py --script output/script.json --out output/final_9x16.mp4
    python purffle_render.py --visuals local --media-dir media # no stock keys, own clips

Environment it sets for purffle-shorts (override any of them from the outside):
    WATERMARK=none            no third-party watermark
    FILL=blur                 the whole clip stays visible, a blurred copy fills the sides
    CAPTION_POSITION=lower    captions sit in the lower band, clear of the picture
    TTS_ENGINE=edge           free Microsoft voices, word-level timings
    VISUAL_SOURCES=pexels,pixabay
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR") or (ROOT / "output"))
SCRIPT_PATH = OUTPUT_DIR / "script.json"
VIDEO_9X16 = OUTPUT_DIR / "final_9x16.mp4"
SUBS_PATH = OUTPUT_DIR / "subtitles.srt"

# Only used when a scene carries no emoji of its own. A queue script can (and should)
# set "emoji" per scene; this table keeps older scripts looking the same.
EMOJI_BY_WORD = {
    "kitchen": "🍎", "fruit": "🍌", "food": "🥗", "meal": "🍽️", "protein": "🥛",
    "egg": "🥚", "breakfast": "🍳", "walk": "🚶", "walking": "🚶", "park": "🌳",
    "sleep": "😴", "clock": "⏰", "water": "💧", "coffee": "☕", "scale": "⚖️",
    "calendar": "📅", "habit": "🔁", "family": "👨‍👩‍👧", "table": "🍽️", "cupboard": "🚪",
    "fridge": "🧊", "shelf": "🧺", "shop": "🛒", "gym": "🏋️", "step": "👟",
}
STOPWORDS = {
    "the", "and", "that", "this", "with", "your", "you", "for", "not", "but", "just",
    "they", "them", "then", "than", "from", "have", "has", "was", "were", "are", "its",
    "it's", "one", "two", "can", "will", "what", "when", "where", "how", "why", "all",
    "into", "over", "more", "most", "some", "any", "our", "out", "off", "does", "did",
}


def log(message: str) -> None:
    print(f"[purffle_render] {message}", flush=True)


def load_script(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def pick_emphasis(narration: str) -> list[str]:
    """The word the caption should colour: the longest content word in the line."""
    words = [w.strip(".,!?:;\"'").lower() for w in narration.split()]
    candidates = [w for w in words if len(w) >= 5 and w not in STOPWORDS]
    if not candidates:
        return []
    return [max(candidates, key=len)]


def pick_emoji(scene: dict) -> str:
    if scene.get("emoji"):
        return str(scene["emoji"])
    words = {w.lower().strip(".,!?:;") for w in str(scene.get("visual", "")).split()}
    words |= {w.lower().strip(".,!?:;") for w in str(scene.get("narration", "")).split()}
    for word in words:
        if word in EMOJI_BY_WORD:
            return EMOJI_BY_WORD[word]
    return ""


def hook_text(script: dict) -> str:
    """The line that sits on screen for the first two seconds."""
    scenes = script.get("scenes") or []
    for scene in scenes[:2]:
        headline = (scene.get("overlay") or {}).get("headline")
        if headline:
            return str(headline).replace("|", " ").strip().upper()
    title = str(script.get("title") or script.get("topic") or "").strip()
    return title.upper()[:34]


def to_purffle_script(script: dict) -> dict:
    """Our queue format -> the script.json purffle-shorts renders with --script."""
    scenes = []
    for scene in script.get("scenes") or []:
        narration = str(scene.get("narration") or "").strip()
        if not narration:
            continue
        scenes.append({
            "narration": narration,
            "search_query": str(scene.get("visual") or scene.get("search_query") or "").strip(),
            "image_prompt": str(scene.get("image_prompt") or "").strip(),
            "emphasis": scene.get("emphasis") or pick_emphasis(narration),
            "emoji": pick_emoji(scene),
        })
    if not scenes:
        raise SystemExit(f"no scenes with narration in {SCRIPT_PATH}")
    return {
        "topic": str(script.get("topic") or script.get("title") or "").strip(),
        "title": str(script.get("title") or "").strip(),
        "hook_text": hook_text(script),
        "style": str(script.get("style") or "explainer"),
        "category": str(script.get("category") or "howto"),
        "scenes": scenes,
        "description": str(script.get("description") or ""),
        "hashtags": list(script.get("hashtags") or []),
        "tags": list(script.get("tags") or []),
    }


def render(script: dict, out: Path, visuals: str, media_dir: str | None,
           caption_style: str, voice: str | None) -> None:
    env = dict(os.environ)
    env.setdefault("WATERMARK", "none")
    env.setdefault("FILL", "blur")
    env.setdefault("CAPTION_POSITION", "lower")
    env.setdefault("TTS_ENGINE", "edge")
    env.setdefault("VISUAL_SOURCES", visuals)
    env.setdefault("CAPTION_STYLE", caption_style)
    if media_dir:
        env["MEDIA_DIR"] = str(media_dir)

    work = Path(tempfile.mkdtemp(prefix="purffle-script-"))
    script_file = work / "script.json"
    script_file.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")

    command = [sys.executable, "-m", "purffle_shorts", "make",
               "--script", str(script_file), "--no-upload", "--tts", "edge"]
    if voice:
        command += ["--voice", voice]
    log("rendering " + " ".join(command))
    result = subprocess.run(command, env=env, cwd=str(ROOT))
    if result.returncode != 0:
        raise SystemExit(f"purffle-shorts failed with exit code {result.returncode}")

    produced = newest_short(ROOT)
    if produced is None:
        raise SystemExit("purffle-shorts finished but no short.mp4 was found")
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(produced, out)
    log(f"video -> {out} ({out.stat().st_size / 1_000_000:.1f} MB)")

    captions = produced.parent / "captions.srt"
    if captions.is_file():
        shutil.copyfile(captions, SUBS_PATH)
        log(f"captions -> {SUBS_PATH}")
    shutil.rmtree(work, ignore_errors=True)


def newest_short(root: Path) -> Path | None:
    candidates = sorted(root.glob("output_videos/*/short.mp4"), key=lambda p: p.stat().st_mtime)
    return candidates[-1] if candidates else None


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the 9:16 video with purffle-shorts.")
    parser.add_argument("--script", default=str(SCRIPT_PATH))
    parser.add_argument("--out", default=str(VIDEO_9X16))
    parser.add_argument("--visuals", default=os.environ.get("VISUAL_SOURCES", "pexels,pixabay"))
    parser.add_argument("--media-dir", default=os.environ.get("MEDIA_DIR"))
    parser.add_argument("--caption-style", default=os.environ.get("CAPTION_STYLE", "karaoke"))
    parser.add_argument("--voice", default=os.environ.get("TTS_VOICE"))
    args = parser.parse_args()

    script = load_script(Path(args.script))
    purffle_script = to_purffle_script(script)
    log(f"{len(purffle_script['scenes'])} scenes, hook '{purffle_script['hook_text']}'")
    render(purffle_script, Path(args.out), args.visuals, args.media_dir,
           args.caption_style, args.voice)


if __name__ == "__main__":
    main()

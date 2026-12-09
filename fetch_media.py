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
import base64
import json
import re
import time
from pathlib import Path

import requests

import brand_frames
import common

SEARCH_URL = "https://pixabay.com/api/videos/"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# the same free Gemini key as the script step; used here to look at the footage
# the lite model first: it has the most generous free quota, and this check is
# a small yes/no on one image
VERIFY_MODELS = ("gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash")
VERIFY_PROMPT = """You are checking stock footage for a calm YouTube channel about losing fat at home.

The scene line, which is what the voice says: {narration}
A hint about the footage (a suggestion only, often too specific): {visual}

Decide whether this image honestly illustrates the scene line.
- Judge the line, not the hint. If the hint says "bathroom scale" and the image is
  someone training at home, that still illustrates "your training is consistent".
- Accept everyday, calm, real footage that fits the line's subject.
- When the line is abstract (a statement about plateaus, effort, measuring, habits),
  accept footage from the channel's everyday world: someone walking, training at
  home, preparing food, or writing notes. That is honest footage for such a line.
- Reject only when the image has nothing to do with the line, or when it is a
  cartoon, animation, 3D render, screenshot, slideshow, or graphic.
- When you are unsure, reject.

Answer with JSON only, no markdown:
{{"match": true or false, "shows": "at most 6 words on what the image shows", "why": "at most 12 words"}}"""
FALLBACK_QUERY = "home workout"
MAX_BYTES = 60 * 1024 * 1024
PER_PAGE = 15
CREDITS_PATH = common.MEDIA_DIR / "credits.txt"
QUALITIES = ("large", "medium", "small", "tiny")
DEFAULT_MIN_RELEVANCE = 0.5
MAX_CHECKS_PER_SCENE = 3
# The free Gemini tier allows a few calls a minute; the lite model has the most
# room, so the gap between frame checks is short but still polite.
VISION_MIN_INTERVAL = float(common.get_env("VISION_MIN_INTERVAL", "8"))
_last_vision_call = 0.0
# Every scene is real footage now. These searches are the last resort when a
# scene's own words find nothing: the frame check still decides, so a clip is
# only used when it honestly illustrates the line, and the narration is never cut.
GENERIC_QUERIES = ("home workout", "walking outdoors", "healthy food", "stretching", "drinking water")
BRAND_VISUALS = {"brand frame", "brand", "brand-frame", "text card", "card", "headline"}
OVERLAY_DIR = common.OUTPUT_DIR / "overlay"
LIBRARY_PATH = common.ASSETS_DIR / "clip_library.json"

# Words that carry no search value in a stock library, and fitness words mapped
# to the plain term a stock library actually indexes.
NOISE_WORDS = {
    "a", "an", "the", "of", "in", "on", "at", "with", "and", "or", "to", "for",
    "man", "woman", "men", "women", "person", "people", "someone", "his", "her",
    "their", "some", "very", "doing", "using", "sitting", "standing", "slow",
    "slowly", "calm", "calmly", "controlled", "single", "two", "three", "one",
    "after", "before", "while", "during", "then", "into", "from", "over", "again",
    "next", "to", "up", "out", "down", "off", "about", "that", "this",
    # plain grammar: without these a narration becomes a search like "fix is"
    "is", "are", "was", "were", "be", "been", "being", "am", "it", "its", "it's",
    "i", "you", "your", "yours", "we", "our", "us", "me", "my", "he", "she",
    "him", "them", "they", "who", "what", "which", "when", "where", "why", "how",
    "do", "does", "did", "done", "have", "has", "had", "will", "would", "can",
    "could", "should", "may", "might", "must", "not", "no", "but", "if", "than",
    "so", "just", "only", "even", "still", "too", "also", "all", "any", "more",
    "most", "much", "many", "get", "got", "make", "makes", "made", "take", "takes",
    "need", "needs", "want", "wants", "keep", "keeps", "go", "goes", "going",
    "here", "there", "now", "every", "each", "same", "other", "another", "something",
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


# A clip whose own title or tags say this is not real footage of the scene.
BLOCKED_WORDS = {
    "cartoon", "animation", "animated", "anime", "cgi", "3d", "mascot",
    "illustration", "drawing", "render", "toy", "character", "emoji", "sticker",
}


STOP_WORDS = {
    "the", "and", "that", "this", "with", "your", "you", "for", "not", "but", "just",
    "they", "them", "then", "than", "from", "have", "has", "was", "were", "are", "its",
    "one", "two", "can", "will", "what", "when", "where", "how", "why", "all", "into",
    "over", "more", "most", "some", "any", "our", "out", "off", "does", "did", "there",
    "after", "before", "every", "same", "only", "also", "make", "makes", "made", "get",
}


def narration_queries(narration: str, limit: int = 3) -> list[str]:
    """Search words taken from the line itself, so the footage can describe it."""
    words = [w for w in re.findall(r"[a-z]+", (narration or "").lower())
             if w not in STOP_WORDS and len(w) > 2]
    pairs = [f"{words[i]} {words[i + 1]}" for i in range(len(words) - 1)]
    ordered: list[str] = []
    for query in pairs + words:
        if query not in ordered:
            ordered.append(query)
    return ordered[:limit]


def build_queries(visual: str, narration: str = "", limit: int = 4) -> list[str]:
    """Short, specific queries first, then a broad fallback.

    Stock libraries match tags, not sentences: "tired person sitting on an
    exercise mat" finds nothing, "tired workout" finds a gym.
    """
    words = keywords(visual)
    candidates: list[str] = []
    if words:
        # the subject is usually the last word ("kitchen food scale" -> scale)
        candidates.append(words[-1])
        candidates.append(" ".join(words[:2]))
        if len(words) > 2:
            candidates.append(" ".join(words[:3]))
        candidates.append(words[0])
    else:
        candidates.append(FALLBACK_QUERY)
    ordered: list[str] = []
    for query in narration_queries(narration) + candidates:
        # a mapped word can repeat ("measuring" + "measuring tape")
        query = " ".join(dict.fromkeys(query.split())).strip()
        if query and query not in ordered:
            ordered.append(query)
    return ordered[:limit]


def slug_words(hit: dict) -> list[str]:
    """The words in the clip's own title, taken from its page address.

    Pixabay titles a clip by its subject ("mushroom-forest-nature-12345"), so
    the title says what the footage actually shows, while the tags often carry
    every word the uploader wanted to be found under.
    """
    page = str(hit.get("pageURL") or "")
    path = page.rstrip("/").rsplit("/", 1)[-1]
    words = [w for w in re.findall(r"[a-z]+", path.lower()) if w not in ("id", "video", "videos")]
    return words


def is_blocked(hit: dict) -> bool:
    """Reject animated and graphic clips: this channel uses real footage only."""
    if str(hit.get("type") or "").lower() == "animation":
        return True
    text = f"{hit.get('tags', '')} {' '.join(slug_words(hit))}".lower()
    words = set(re.findall(r"[a-z0-9]+", text))
    return bool(words & BLOCKED_WORDS)


def relevance(hit: dict, query: str) -> float:
    """Share of the query words that appear in the clip's tags or title.

    Pixabay happily returns popular clips that have nothing to do with the
    query, so a clip is only used when its own tags support the scene.
    """
    terms = [t for t in re.findall(r"[a-z0-9]+", (query or "").lower()) if t]
    if not terms or is_blocked(hit):
        return 0.0
    title = slug_words(hit)
    tags = [t for t in re.findall(r"[a-z0-9]+", str(hit.get("tags", "")).lower()) if t]
    tag_score = sum(1 for term in terms if term in tags) / len(terms)
    if not title:
        # some pages carry no readable title; the tags are all we have
        return tag_score
    title_score = sum(1 for term in terms if term in title) / len(terms)
    if title_score == 0:
        return 0.0
    return round(0.65 * title_score + 0.35 * tag_score, 3)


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
            "video_type": "film",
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


def still_clip(frame, path, seconds: float, width: int, height: int) -> None:
    """Turn a brand frame into a scene clip with a slow push-in, so it is not a frozen slide."""
    fps = 30
    frames = max(int(round(max(seconds, 1) * fps)), fps)
    zoom = (
        f"zoompan=z='min(1+0.00055*on,1.07)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={width}x{height}:fps={fps}"
    )
    common.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(frame),
            "-vf", f"scale={width * 2}:{height * 2},{zoom},format=yuv420p",
            "-frames:v", str(frames),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            str(path),
        ]
    )


def write_credits(clips: list[dict]) -> None:
    lines = ["Stock footage from Pixabay (https://pixabay.com) — free for commercial use under the Pixabay Content License.", ""]
    for clip in clips:
        if clip.get("source") not in ("pixabay", "library"):
            continue
        lines.append(
            f"Scene {clip['scene']:02d}: {clip.get('author') or 'Pixabay contributor'} — {clip.get('page') or 'https://pixabay.com/videos/'}"
        )
    CREDITS_PATH.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def verify_frame(image_path, visual: str, narration: str, api_key: str,
                 model: str = VERIFY_MODELS[0], timeout: int = 60) -> dict:
    """Ask Gemini to look at one still and say whether it shows the scene.

    The tags on a stock clip are unreliable, so this is the check that keeps a
    lake out of a video about squats. Only stock footage stills are sent.
    """
    payload = {
        "contents": [{
            "parts": [
                {"text": VERIFY_PROMPT.format(narration=narration[:300], visual=visual)},
                {
                    "inline_data": {
                        "mime_type": "image/jpeg",
                        "data": base64.b64encode(open(image_path, "rb").read()).decode(),
                    }
                },
            ]
        }],
        "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
    }
    global _last_vision_call
    wait = VISION_MIN_INTERVAL - (time.time() - _last_vision_call)
    if wait > 0:
        time.sleep(wait)  # the free tier has a small per-minute quota
    response = requests.post(
        GEMINI_URL.format(model=model), params={"key": api_key}, json=payload, timeout=timeout
    )
    _last_vision_call = time.time()
    if response.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {response.status_code}: {response.text[:160]}")
    text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise RuntimeError(f"Gemini returned no JSON: {text[:120]}")
    data = json.loads(match.group(0))
    return {
        "match": bool(data.get("match")),
        "shows": str(data.get("shows", ""))[:80],
        "why": str(data.get("why", ""))[:120],
    }


def check_clip(clip, frame, visual: str, narration: str, api_key: str,
               attempts: int = 2) -> dict:
    """Verify one clip, trying the fallback models when one is busy."""
    last_error = None
    for attempt in range(attempts):
        model = VERIFY_MODELS[min(attempt, len(VERIFY_MODELS) - 1)]
        try:
            verdict = verify_frame(frame, visual, narration, api_key, model)
            verdict["model"] = model
            return verdict
        except Exception as exc:  # noqa: BLE001 - a busy model is not a verdict
            last_error = exc
            common.warn(f"vision check with {model} failed: {exc}")
            time.sleep(15 if "429" in str(exc) else 4)
    return {"match": False, "shows": "", "why": f"unverified: {last_error}", "unverified": True}


def save_review_frame(clip, index: int):
    """One still from each clip, so the footage can be checked without watching it."""
    review = common.OUTPUT_DIR / "review"
    review.mkdir(parents=True, exist_ok=True)
    try:
        common.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-ss", "1", "-i", str(clip), "-frames:v", "1", "-vf", "scale=480:-2",
                str(review / f"scene_{index:02d}.jpg"),
            ]
        )
        return review / f"scene_{index:02d}.jpg"
    except Exception as exc:  # noqa: BLE001 - a missing still must not fail the run
        common.warn(f"scene {index}: could not save a review frame ({exc})")
        return clip


def scene_overlay(scene: dict) -> dict | None:
    """The text that belongs on top of this scene's footage, if any.

    A reviewed script can ask for a headline with "overlay". Older scripts used
    "brand" for a full-frame text card; that is read as an overlay now, so the
    same script plays over real footage instead of a still.
    """
    for key in ("overlay", "brand"):
        block = scene.get(key)
        if isinstance(block, dict) and str(block.get("cta") or "").strip():
            return {"cta": " ".join(str(block.get("cta")).split())}
        if isinstance(block, dict) and str(block.get("number") or "").strip():
            return {"number": str(block.get("number")).strip()}
        if isinstance(block, dict) and str(block.get("headline") or "").strip():
            return {
                "headline": " ".join(str(block.get("headline")).split()),
                "kicker": " ".join(str(block.get("kicker") or "").split()),
            }
    return None


def footage_query(scene: dict) -> str:
    """The words to search a stock library with for this scene.

    A scene that used to ask for a text card has no useful search words of its
    own, so its spoken line supplies them instead of the words "brand frame".
    """
    visual = " ".join(str(scene.get("visual") or "").split())
    if visual and visual.lower() not in BRAND_VISUALS:
        return visual[:100]
    words = keywords(str(scene.get("narration") or ""))
    return " ".join(words[:2]) if words else FALLBACK_QUERY


def load_library() -> list[dict]:
    """Clips that were downloaded and frame-checked once, ready to reuse."""
    data = common.load_json(LIBRARY_PATH, default=None) or {}
    clips = data.get("clips") if isinstance(data, dict) else None
    return [c for c in (clips or []) if isinstance(c, dict) and c.get("url")]


def fits_canvas(item: dict, want_portrait: bool) -> bool:
    """Same-shape clips are preferred for the canvas.

    A 1920x1080 clip cut to 9:16 loses most of its width, and the blur-fill box
    still reads sharp, so a landscape clip is allowed but ranked after a portrait one.
    """
    width, height = int(item.get("width") or 0), int(item.get("height") or 0)
    if width <= 0 or height <= 0:
        return False
    if want_portrait:
        return height > width and height >= 1280
    return width >= height and width >= 1280


def library_candidates(library: list[dict], query: str, used_ids: set,
                       limit: int = 3, min_score: float = 0.67,
                       want_portrait: bool = True) -> list[dict]:
    """Vetted clips whose own labels overlap the scene's words, best first."""
    terms = set(keywords(query))
    if not terms:
        return []
    scored = []
    for item in library:
        if item.get("id") in used_ids:
            continue
        if int(item.get("width") or 0) <= 0 or int(item.get("height") or 0) <= 0:
            continue
        labels: set[str] = set()
        for field in ("query", "shows", "tags"):
            value = item.get(field)
            if isinstance(value, list):
                labels |= {str(v).lower() for v in value}
            elif value:
                labels |= set(keywords(str(value)))
        score = len(terms & labels) / len(terms)
        if score < min_score:
            continue
        shape = 0 if fits_canvas(item, want_portrait) else 1
        scored.append((shape, -score, item))
    scored.sort(key=lambda row: (row[0], row[1]))
    return [item for _, _, item in scored[:limit]]


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch stock clips for each scene from Pixabay.")
    parser.add_argument("--script", default=str(common.SCRIPT_PATH))
    parser.add_argument("--orientation", default=common.get_env("MEDIA_ORIENTATION", "portrait"),
                        choices=["portrait", "landscape"])
    parser.add_argument("--offline", action="store_true", help="generate test clips instead of downloading")
    parser.add_argument("--min-relevance", type=float, default=DEFAULT_MIN_RELEVANCE,
                        help="share of the query words that must appear in the clip tags (0-1)")
    parser.add_argument("--no-verify", action="store_true",
                        help="skip the Gemini frame check (it is on when GEMINI_API_KEY is set)")
    parser.add_argument("--keep-missing", action="store_true",
                        help="keep a scene with a dark placeholder instead of dropping it")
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
    vision_key = "" if (args.offline or args.no_verify) else common.get_env("GEMINI_API_KEY", "")
    verify = bool(vision_key)
    want_portrait = args.orientation == "portrait"

    manifest = {"orientation": args.orientation, "source": "pixabay", "clips": [],
                "dropped": [], "cards": []}
    kept: list[tuple[int, dict, dict]] = []
    used_ids: set = set()
    library = load_library()
    total_words = sum(common.word_count(s.get("narration", "")) for s in scenes) or 1

    seen_headlines: set = set()
    for index, scene in enumerate(scenes, start=1):
        share = common.word_count(scene.get("narration", "")) / total_words
        seconds = max(3.0, round(share * 62, 1))
        target = common.MEDIA_DIR / f"scene_{index:02d}.mp4"
        visual = footage_query(scene)

        overlay = scene_overlay(scene)
        if overlay and overlay.get("headline"):
            key = " ".join(str(overlay["headline"]).lower().replace("|", " ").split())
            if key in seen_headlines:
                common.log(f"scene {index}: headline {overlay['headline']!r} already on screen, skipped")
                overlay = None
            else:
                seen_headlines.add(key)
        if overlay and overlay.get("number"):
            for frame_w, frame_h in ((1080, 1920), (1920, 1080)):
                brand_frames.render_number(
                    OVERLAY_DIR / f"frame_{index:02d}_{frame_w}x{frame_h}.png",
                    overlay["number"], frame_w, frame_h,
                )
            common.log(f"scene {index}: step number {overlay['number']}")
            overlay = None
        if overlay and overlay.get("cta"):
            for frame_w, frame_h in ((1080, 1920), (1920, 1080)):
                brand_frames.render_cta(
                    OVERLAY_DIR / f"frame_{index:02d}_{frame_w}x{frame_h}.png",
                    overlay["cta"], frame_w, frame_h,
                )
            common.log(f"scene {index}: cta bar {overlay['cta']!r} sits at the end")
            overlay = None
        if overlay:
            for frame_w, frame_h in ((1080, 1920), (1920, 1080)):
                brand_frames.render_overlay(
                    OVERLAY_DIR / f"frame_{index:02d}_{frame_w}x{frame_h}.png",
                    overlay["headline"], overlay["kicker"], frame_w, frame_h,
                )
            common.log(f"scene {index}: headline {overlay['headline']!r} sits on top of the footage")

        if args.offline:
            common.log(f"scene {index}: offline clip ({seconds}s)")
            offline_clip(target, seconds, args.width, args.height, index)
            entry = {"scene": index, "path": target.name, "query": visual, "source": "offline"}
            manifest["clips"].append(entry)
            kept.append((index, scene, entry))
            continue

        if target.exists() and target.stat().st_size > 20_000:
            common.log(f"scene {index}: already downloaded, keeping {target.name}")
            entry = {"scene": index, "path": target.name, "query": visual, "source": "cache"}
            manifest["clips"].append(entry)
            kept.append((index, scene, entry))
            continue

        entry = None
        # 0) a scene can name the exact vetted clip it wants, so a shot that was
        #    reviewed by eye is the one that renders instead of the best keyword guess
        pinned = scene.get("clip") or scene.get("clip_id")
        if pinned not in (None, ""):
            item = next((c for c in library if str(c.get("id")) == str(pinned)), None)
            if item is None:
                raise SystemExit(
                    f"scene {index}: clip {pinned} is not in the vetted library {LIBRARY_PATH.name}"
                )
            download(item["url"], target)
            used_ids.add(item.get("id"))
            entry = {
                "scene": index,
                "path": target.name,
                "query": item.get("query") or visual,
                "source": "pinned",
                "pixabay_id": item.get("id"),
                "page": item.get("page"),
                "author": item.get("author"),
                "verified": True,
                "shows": item.get("shows", ""),
            }
            common.log(f"scene {index}: pinned clip {pinned} ({item.get('shows', '')})")

        # 1) a clip that was vetted for the library needs no search and no frame check
        for item in ([] if entry else library_candidates(library, visual, used_ids, want_portrait=want_portrait)):
            try:
                download(item["url"], target)
            except Exception as exc:  # noqa: BLE001 - try the next one
                common.warn(f"scene {index}: library clip {item.get('id')} download failed ({exc})")
                continue
            used_ids.add(item.get("id"))
            entry = {
                "scene": index,
                "path": target.name,
                "query": item.get("query") or visual,
                "source": "library",
                "pixabay_id": item.get("id"),
                "page": item.get("page"),
                "author": item.get("author"),
                "verified": True,
                "shows": item.get("shows", ""),
            }
            # a second clip vetted for the same line, so a scene can change shot
            # without showing the same footage twice. Never take the last clip a
            # later scene still needs for its own line.
            later = {footage_query(other_scene) for other_scene in scenes[index:]}
            for other in ([] if visual in later else library_candidates(library, visual, used_ids, want_portrait=want_portrait)):
                spare_path = target.with_name(f"{target.stem}_b{target.suffix}")
                try:
                    download(other["url"], spare_path)
                except Exception as exc:  # noqa: BLE001
                    common.warn(f"scene {index}: spare clip failed ({exc})")
                    continue
                used_ids.add(other.get("id"))
                entry["extra"] = spare_path.name
                entry["extra_pixabay_id"] = other.get("id")
                break
            break

        vision_checks = 0
        vision_down = False
        queries = build_queries(visual, str(scene.get("narration") or ""))
        for fallback_query in GENERIC_QUERIES:
            if fallback_query not in queries:
                queries.append(fallback_query)
        for attempt_query in ([] if entry else queries):
            try:
                hits = rank_hits(search(attempt_query, api_key), want_portrait)
            except RuntimeError as exc:
                common.warn(f"scene {index}: search failed ({exc})")
                hits = []
            scored = [(relevance(hit, attempt_query), hit) for hit in hits]
            relevant = [pair for pair in scored if pair[0] >= args.min_relevance]
            relevant.sort(key=lambda pair: (-pair[0], not is_portrait(pair[1])))
            common.log(
                f"scene {index}: {len(hits)} hits for {attempt_query!r}, {len(relevant)} relevant"
            )
            for score, hit in relevant[:4]:
                if hit.get("id") in used_ids:
                    continue  # the same clip twice in one video looks like a mistake
                file_info = pick_best_file(hit_files(hit), want_portrait)
                if not file_info:
                    continue
                try:
                    download(file_info["link"], target)
                except Exception as exc:  # noqa: BLE001 - try the next clip
                    common.warn(f"scene {index}: download failed ({exc})")
                    continue
                used_ids.add(hit.get("id"))
                entry = {
                    "scene": index,
                    "path": target.name,
                    "query": attempt_query,
                    "relevance": round(score, 2),
                    "source": "pixabay",
                    "pixabay_id": hit.get("id"),
                    "page": hit.get("pageURL"),
                    "author": hit.get("user"),
                    "duration": hit.get("duration"),
                    "width": file_info.get("width"),
                    "height": file_info.get("height"),
                    "quality": file_info.get("quality"),
                }
                if verify and vision_checks >= MAX_CHECKS_PER_SCENE:
                    common.warn(
                        f"scene {index}: out of frame-check budget; dropping the scene "
                        "rather than using an unchecked clip"
                    )
                    target.unlink(missing_ok=True)
                    entry = None
                    vision_down = True
                    break
                if verify:
                    vision_checks += 1
                    frame = save_review_frame(target, index)
                    verdict = check_clip(target, frame, visual, scene.get("narration", ""), vision_key)
                    entry["verified"] = bool(verdict.get("match"))
                    entry["shows"] = verdict.get("shows", "")
                    entry["verdict"] = verdict.get("why", "")
                    if not verdict.get("match"):
                        common.warn(
                            f"scene {index}: rejected clip {hit.get('id')} - "
                            f"{verdict.get('shows') or 'no match'} ({verdict.get('why')})"
                        )
                        target.unlink(missing_ok=True)
                        entry = None
                        if verdict.get("unverified"):
                            # the checker is down: more clips will not help
                            vision_down = True
                            break
                        continue
                break
            if entry:
                break
            if vision_down:
                break
            common.log(f"scene {index}: nothing relevant for {attempt_query!r}, trying the next query")

        if not entry:
            # the narration is fixed, so a scene is never cut for missing footage:
            # it falls back to a text card and the run says so loudly
            frame = common.OUTPUT_DIR / "brand" / f"frame_{index:02d}.png"
            if overlay:
                brand_frames.render(
                    frame, overlay["headline"], overlay["kicker"],
                    brand_frames.BRAND_LINE, args.width, args.height,
                )
            else:
                brand_frames.render(
                    frame, " ".join(str(scene.get("narration") or "").split()[:6]).upper(),
                    "No matching footage", brand_frames.BRAND_LINE, args.width, args.height,
                )
            still_clip(frame, target, seconds, args.width, args.height)
            common.warn(
                f"scene {index}: no real footage for {visual!r}; using a text card so the "
                "narration stays intact"
            )
            entry = {
                "scene": index,
                "path": target.name,
                "query": visual,
                "source": "card",
                "frame": str(frame),
                "verified": False,
            }
            manifest["cards"].append({"scene": index, "visual": visual})

        common.log(f"scene {index}: {entry.get('source')} clip for {entry.get('query')!r}")
        if entry.get("source") in ("pixabay", "library") and not verify:
            save_review_frame(target, index)
        manifest["clips"].append(entry)
        kept.append((index, scene, entry))
        time.sleep(1.2)

    if manifest["dropped"]:
        # nothing is dropped any more: the narration is fixed, so a scene without
        # footage becomes a text card instead of disappearing from the script
        common.warn(f"scenes without footage: {[d['visual'] for d in manifest['dropped']]}")

    footage = [c for c in manifest["clips"] if c.get("source") in ("pixabay", "library", "cache")]
    if not args.offline and len(footage) < 2:
        raise SystemExit(
            f"only {len(footage)} scene(s) got real footage; refusing to build a slideshow. "
            "Check the Pixabay key, the quota and the scene visuals in the script."
        )

    common.save_json(common.MEDIA_MANIFEST, manifest)
    write_credits(manifest["clips"])
    missing = [c["scene"] for c in manifest["clips"] if c.get("source") == "placeholder"]
    common.log(f"media ready: {len(manifest['clips'])} clips, placeholders: {missing or 'none'}")
    for clip in manifest["clips"]:
        if clip.get("source") == "card":
            common.log(f"text card: scene {clip['scene']} {clip.get('query')!r} - no footage matched")
            continue
        if "verified" in clip:
            state = "pass" if clip["verified"] else "fail"
            common.log(
                f"vision {state}: scene {clip['scene']} {clip.get('page')} "
                f"shows {clip.get('shows') or '?'!r} - {clip.get('verdict', '')}"
            )
    for drop in manifest["dropped"]:
        common.log(f"vision: dropped scene {drop['scene']} ({drop['visual']!r})")
    print(json.dumps({
        "clips": len(manifest["clips"]),
        "placeholders": missing,
        "cards": [c["scene"] for c in manifest["cards"]],
        "dropped": [d["visual"] for d in manifest["dropped"]],
    }))


if __name__ == "__main__":
    main()

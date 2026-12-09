#!/usr/bin/env python3
"""Step 1: write the video script with the free Gemini API.

Output: output/script.json with the narration, the stock-footage search words for
each scene, the YouTube metadata and the thumbnail text.

The channel is faceless, English, home fat-loss workouts. The prompt forbids
medical promises and every answer is checked against common.MEDICAL_PATTERNS
before it is accepted. Topics already in history.json are rejected so the
channel never repeats itself.

Usage:
    python generate_script.py                 # normal run (needs GEMINI_API_KEY)
    python generate_script.py --offline       # built-in sample, no key, for testing
    python generate_script.py --topic "walking for fat loss" --template myths
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time

import requests

from pathlib import Path

import common

API_ROOT = "https://generativelanguage.googleapis.com/v1beta/models"
# gemini-3.8-flash is on the free tier (ai.google.dev/gemini-api/docs/pricing, checked Dec 2026);
# the others are fallbacks in case the newest model is busy or renamed.
DEFAULT_MODELS = ("gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite")

# Change one env var to switch the whole script language (voice and subtitles
# follow TTS_VOICE, see tts.py).
LANGUAGE_NAMES = {"en": "English", "ar": "Egyptian Arabic (Cairo)"}
MIN_SCENES, MAX_SCENES = 4, 6
TARGET_WORDS = (120, 175)

# Different angles so the channel does not publish the same video shape twice.
TEMPLATES = [
    {
        "id": "mistakes",
        "name": "Common mistakes",
        "hook": "name the three mistakes people make at home",
        "beats": [
            "empathy: it is not laziness, it is the method",
            "mistake 1 with the fix",
            "mistake 2 with the fix",
            "mistake 3 with the fix",
            "one small action for this week + subscribe",
        ],
    },
    {
        "id": "beginner",
        "name": "Beginner starting point",
        "hook": "start here if you are brand new",
        "beats": [
            "why most beginners quit in week two",
            "the two sessions to start with",
            "how long and how often",
            "what to track instead of the scale",
            "one action this week + subscribe",
        ],
    },
    {
        "id": "myths",
        "name": "Myth check",
        "hook": "a popular home-fitness belief that is wrong",
        "beats": [
            "state the myth the way people repeat it",
            "why it does not hold up",
            "what actually drives fat loss at home",
            "what to do instead",
            "one action this week + subscribe",
        ],
    },
    {
        "id": "plateau",
        "name": "Scale stuck",
        "hook": "the scale has not moved for weeks",
        "beats": [
            "normalise the plateau",
            "the three things that usually stall progress at home",
            "how to check each one this week",
            "what not to do (crash diet, double cardio)",
            "one action this week + subscribe",
        ],
    },
    {
        "id": "routine",
        "name": "Short home routine",
        "hook": "a short no-equipment circuit",
        "beats": [
            "what the circuit is",
            "the four movements, in order",
            "how to scale it for a beginner",
            "how often to repeat it",
            "one action this week + subscribe",
        ],
    },
    {
        "id": "habit",
        "name": "One habit swap",
        "hook": "one habit change with a big effect",
        "beats": [
            "the habit most people have",
            "why it quietly blocks fat loss",
            "the swap that costs nothing",
            "how to make it stick for two weeks",
            "one action this week + subscribe",
        ],
    },
    {
        "id": "recovery",
        "name": "Rest and recovery",
        "hook": "rest is part of the plan",
        "beats": [
            "why rest days are not lost days",
            "signs you are under-recovered at home",
            "how to place rest days in a week",
            "what to do on a rest day",
            "one action this week + subscribe",
        ],
    },
    {
        "id": "protein",
        "name": "Eating simple",
        "hook": "protein made simple for a home budget",
        "beats": [
            "why protein matters when training at home",
            "three cheap sources",
            "how to spread it across the day",
            "the common mistake (skipping breakfast protein)",
            "one action this week + subscribe",
        ],
    },
]

SYSTEM_RULES = """You write short vertical-video scripts for a faceless YouTube channel
about losing fat with home workouts. The voice is a calm, experienced personal trainer
talking to one person, second person, short sentences, no hype.

Hard rules:
- Simple words a beginner understands.
- No medical claims: no cure, treat, detox, miracle, guarantee, "clinically proven".
- No promised numbers: never say how many kilos or how many weeks to lose.
- No before/after claims and no spot-reduction claims ("belly fat" as a target is banned).
- Mention once that the viewer should stop if something hurts.
- 4 to 6 scenes, 120 to 175 spoken words in total (about 55 to 70 seconds).
- Each scene has ONE idea. The first scene is the hook and must name the problem in one sentence.
- End with a small action for this week and a subscribe line.
- Never invent studies, doctors, or statistics.
- "visual" is 2 to 4 plain stock-footage search words naming real video
  footage a free stock library actually has: an exercise (squat, plank,
  stretching, dumbbell, walking, jumping rope), home or gym equipment, simple
  food and drink (eggs, oats, salad, water, juice), or an everyday action the
  camera can show (cutting fruit, opening fridge, pouring water, waking up).
  No people words, no camera directions, no sentences, and never the words
  "brand frame".
"""


def build_prompt(template: dict, recent_topics: list[str], topic_hint: str | None,
                 language: str = "English") -> str:
    beats = "\n".join(f"  {i + 1}. {b}" for i, b in enumerate(template["beats"]))
    avoid = ", ".join(recent_topics[-12:]) if recent_topics else "(nothing yet)"
    hint = f"\nTopic to use: {topic_hint}" if topic_hint else ""
    return f"""{SYSTEM_RULES}

Language: write every field in {language}.
Template: {template['name']} (id: {template['id']})
Hook direction: {template['hook']}
Beat order:
{beats}

Do not repeat these already-published topics: {avoid}{hint}

Return ONLY this JSON object, no markdown, no commentary:
{{
  "topic": "3-6 word topic label, used to avoid repeats",
  "title": "YouTube title, max 70 characters, no clickbait, no numbers promises",
  "hook": "the first spoken sentence",
  "scenes": [
    {{
      "narration": "spoken words for this scene, 20-40 words, plain English",
      "visual": "2-4 stock footage search words, e.g. 'squat mat'",
      "on_screen_text": "2-5 uppercase words shown on screen",
      "overlay": {"headline": "OPTIONAL 2-6 word uppercase headline drawn over the footage; use it on at most one scene", "kicker": "optional 2-4 word label above the headline"}
    }}
  ],
  "description": "2 short paragraphs for YouTube, plus one line that this is general fitness information and not medical advice",
  "tags": ["10 to 14 short search tags"],
  "thumbnail_text": "3 to 5 uppercase words, no punctuation",
  "hashtags": ["3 to 5 hashtags starting with #"]
}}
"""


def call_gemini(prompt: str, api_key: str, model: str, temperature: float = 0.9) -> dict:
    url = f"{API_ROOT}/{model}:generateContent?key={api_key}"
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "topP": 0.95,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
        },
    }
    response = requests.post(url, json=body, timeout=180)
    if response.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {response.status_code}: {response.text[:400]}")
    payload = response.json()
    try:
        parts = payload["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError) as exc:
        raise RuntimeError(f"Gemini returned no content: {json.dumps(payload)[:400]}") from exc
    text = "".join(part.get("text", "") for part in parts).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    return json.loads(text)


def normalize_script(raw: dict) -> dict:
    """Validate the model output and fill anything that is missing."""
    if not isinstance(raw, dict):
        raise ValueError("script must be a JSON object")

    scenes_raw = raw.get("scenes") or []
    if not isinstance(scenes_raw, list):
        raise ValueError("scenes must be a list")

    scenes = []
    for item in scenes_raw:
        if isinstance(item, str):
            item = {"narration": item}
        if not isinstance(item, dict):
            continue
        narration = str(item.get("narration") or item.get("text") or "").strip()
        if not narration:
            continue
        scene = {
            "narration": narration,
            "visual": " ".join(str(item.get("visual") or item.get("search") or "").split()[:4])
            or "home workout bodyweight",
            "on_screen_text": str(item.get("on_screen_text") or "").strip().upper()[:40],
        }
        brand = item.get("brand")
        if isinstance(brand, dict):
            headline = " ".join(str(brand.get("headline") or "").split())
            if headline:
                scene["brand"] = {
                    "headline": headline,
                    "kicker": " ".join(str(brand.get("kicker") or "").split()),
                    "footer": " ".join(str(brand.get("footer") or "").split()),
                }
        # a hand-written script can name the exact vetted clip for a scene; the
        # normaliser must carry that choice through instead of dropping it
        pinned = item.get("clip")
        if isinstance(pinned, int) or (isinstance(pinned, str) and pinned.isdigit()):
            scene["clip"] = int(pinned)
        overlay = item.get("overlay")
        if isinstance(overlay, dict):
            headline = " ".join(str(overlay.get("headline") or "").split())
            cta = " ".join(str(overlay.get("cta") or "").split())
            number = str(overlay.get("number") or "").strip()
            if cta and not headline:
                scene["overlay"] = {"cta": cta}
            elif number and not headline:
                scene["overlay"] = {"number": number}
            if headline:
                scene["overlay"] = {
                    "headline": headline,
                    "kicker": " ".join(str(overlay.get("kicker") or "").split()),
                }
        scenes.append(scene)
    if len(scenes) < MIN_SCENES:
        raise ValueError(f"need at least {MIN_SCENES} scenes, got {len(scenes)}")

    title = str(raw.get("title") or "").strip()
    if not title:
        raise ValueError("missing title")
    if len(title) > 95:
        title = title[:95].rsplit(" ", 1)[0]

    description = str(raw.get("description") or "").strip()
    if "not medical advice" not in description.lower():
        description = (description + "\n\n" + common.DISCLAIMER).strip()

    tags = [str(t).strip() for t in (raw.get("tags") or []) if str(t).strip()][:15]
    hashtags = [str(t).strip() for t in (raw.get("hashtags") or []) if str(t).strip().startswith("#")][:5]
    if not hashtags:
        hashtags = ["#homeworkout", "#fatloss", "#fitness"]

    topic = str(raw.get("topic") or title).strip()

    return {
        "topic": topic,
        "title": title,
        "hook": str(raw.get("hook") or scenes[0]["narration"]).strip(),
        "template": str(raw.get("template") or "").strip(),
        "scenes": scenes,
        "description": description,
        "tags": tags,
        "hashtags": hashtags,
        "thumbnail_text": str(raw.get("thumbnail_text") or topic).strip().upper()[:45],
        "narration": " ".join(s["narration"] for s in scenes),
        # the reviewed queue id travels with the script so history.json can record
        # exactly which script was published
        **({"id": script_id} if (script_id := str(raw.get("id") or "").strip()) else {}),
    }


def content_flags(script: dict) -> list[str]:
    texts = (
        script.get("title", ""),
        script.get("narration", ""),
        script.get("description", ""),
        script.get("thumbnail_text", ""),
    )
    return common.medical_flags(*texts) + [
        label for label in common.marketing_flags(*texts)
        if label not in common.medical_flags(*texts)
    ]


def pick_template(history: dict, wanted: str | None) -> dict:
    if wanted:
        for template in TEMPLATES:
            if template["id"] == wanted.lower() or template["name"].lower() == wanted.lower():
                return template
        raise SystemExit(f"unknown template {wanted!r}. Options: " + ", ".join(t["id"] for t in TEMPLATES))
    used = history.get("templates", [])
    unused = [t for t in TEMPLATES if t["id"] not in used[-len(TEMPLATES):]]
    return random.choice(unused or TEMPLATES)


SAMPLE_SCRIPTS = {
    "mistakes": {
        "topic": "home workout mistakes",
        "title": "3 Home Workout Mistakes That Keep You Stuck",
        "hook": "If you train at home and nothing is changing, it is probably not your effort.",
        "template": "mistakes",
        "scenes": [
            {
                "narration": "If you train at home and nothing is changing, it is probably not your effort. It is usually one of three small things.",
                "visual": "person exercising at home living room",
                "on_screen_text": "NOT LAZINESS",
            },
            {
                "narration": "Mistake one: no plan. If your workout changes every week, you cannot tell what is working, so you cannot fix what is not.",
                "visual": "writing workout plan notebook",
                "on_screen_text": "MISTAKE 1: NO PLAN",
            },
            {
                "narration": "Mistake two: only cardio. Muscle is what keeps your body working while you lose fat, and bodyweight strength is enough to build it.",
                "visual": "bodyweight squat home workout",
                "on_screen_text": "MISTAKE 2: CARDIO ONLY",
            },
            {
                "narration": "Mistake three: no way to measure. One photo a week and a waist measurement say more than the scale on a bad day.",
                "visual": "measuring tape waist fitness",
                "on_screen_text": "MISTAKE 3: NO MEASURING",
            },
            {
                "narration": "This week, write down two strength sessions and two walks, and repeat them. That is a plan you can actually follow. Subscribe for one simple home plan every week, and stop if anything hurts.",
                "visual": "walking outdoors morning",
                "on_screen_text": "START SMALL",
            },
        ],
        "description": "Three reasons home training stops working, and the small fix for each one.\n\nThis week: two strength sessions, two walks, written down and repeated.\n\nSubscribe for one simple home plan every week.",
        "tags": ["home workout", "fat loss", "beginner workout", "workout mistakes", "home fat loss", "no gym workout", "strength training at home"],
        "thumbnail_text": "3 MISTAKES AT HOME",
        "hashtags": ["#homeworkout", "#fatloss", "#beginnerworkout"],
    },
    "beginner": {
        "topic": "starting home workouts",
        "title": "Start Home Training With Two Sessions A Week",
        "hook": "Most beginners quit in week two, and it is not because they are weak.",
        "template": "beginner",
        "scenes": [
            {
                "narration": "Most beginners quit in week two. Not because they are weak, but because they started with a plan made for someone else.",
                "visual": "beginner stretching living room",
                "on_screen_text": "WEEK TWO",
            },
            {
                "narration": "Start with two sessions a week. Twenty minutes each. Squat, push, hinge, and a short walk at the end.",
                "visual": "bodyweight squat home",
                "on_screen_text": "2 SESSIONS",
            },
            {
                "narration": "Keep the same two sessions for four weeks before you add anything. Repetition is how you learn the movement and see progress.",
                "visual": "plank exercise home floor",
                "on_screen_text": "SAME PLAN, 4 WEEKS",
            },
            {
                "narration": "Track a weekly photo and how your clothes fit, not the scale every morning. Water and food change that number daily.",
                "visual": "fitness progress photo phone",
                "on_screen_text": "TRACK WEEKLY",
            },
            {
                "narration": "Write your two days on the calendar now, and treat them like an appointment. Subscribe for one simple home plan every week, and stop if anything hurts.",
                "visual": "calendar planning desk",
                "on_screen_text": "BOOK THE DAYS",
            },
        ],
        "description": "A starting point that survives week two: two 20-minute sessions, the same plan for four weeks, and a way to measure that is not the scale.\n\nSubscribe for one simple home plan every week.",
        "tags": ["beginner home workout", "start working out at home", "fat loss beginner", "20 minute workout", "no equipment workout", "home training plan"],
        "thumbnail_text": "START HERE",
        "hashtags": ["#homeworkout", "#beginnerfitness", "#fatloss"],
    },
}


def sample_script(template: dict) -> dict:
    key = template["id"] if template["id"] in SAMPLE_SCRIPTS else "mistakes"
    script = json.loads(json.dumps(SAMPLE_SCRIPTS[key]))
    script["template"] = template["id"]
    script["generated_by"] = "offline-sample"
    return normalize_script(script)


def parse_script_text(text: str) -> dict:
    """Read a hand-written script: a Title line, then Scene N: lines and Visual: hints.

    The narration is kept word for word; only the visual hint is turned into
    stock search words later.
    """
    title = ""
    scenes: list[dict] = []
    current = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith("title:"):
            title = line.split(":", 1)[1].strip()
            continue
        found = re.match(r"scene\s+\d+\s*[:\-]\s*(.*)", line, re.I)
        if found:
            current = {"narration": found.group(1).strip(), "visual": ""}
            scenes.append(current)
            continue
        if low.startswith("visual"):
            hint = line.split(":", 1)[1].strip() if ":" in line else ""
            if current is not None:
                current["visual"] = hint
            continue
        if current is not None and not current["visual"]:
            current["narration"] = f"{current['narration']} {line}".strip()
    return {"title": title, "scenes": scenes}


QUEUE_DIR = common.ROOT / "scripts" / "queue"
# exit code that tells pipeline.py "nothing reviewed to publish" - a skip, not a crash
QUEUE_EMPTY = 3


def pick_queued_script(directory, history: dict):
    """The oldest queued script that was never published, or None.

    A script counts as published when its id, its title or its title slug is in
    history.json, so an uploaded script is never built twice.
    """
    used_ids = {v.get("script_id") for v in history.get("videos", [])}
    used_slugs = {v.get("slug") for v in history.get("videos", [])}
    used_titles = {v.get("title") for v in history.get("videos", [])}
    for path in sorted(Path(directory).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(data, dict) or not data.get("scenes"):
            continue
        if data.get("id") and data["id"] in used_ids:
            continue
        title = str(data.get("title") or "").strip()
        if title and title in used_titles:
            continue
        if title and common.slugify(title) in used_slugs:
            continue
        return path
    return None


def load_script_file(path: str) -> dict:
    """A script written by hand, as JSON or as plain text."""
    file_path = Path(path)
    if not file_path.exists():
        raise SystemExit(f"script file {path} not found")
    text = file_path.read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = parse_script_text(text)
    if not data.get("scenes"):
        raise SystemExit(f"script file {path} has no scenes")
    return data


def generate(args) -> dict:
    history = common.load_history()
    template = pick_template(history, args.template)

    if args.offline:
        script = sample_script(template)
        common.log("offline mode: using the built-in sample script")
    elif args.script_file:
        queue_dir = None
        if args.script_file == "queue":
            queue_dir = QUEUE_DIR
        elif Path(args.script_file).is_dir():
            queue_dir = Path(args.script_file)
        if queue_dir is not None:
            picked = pick_queued_script(queue_dir, history)
            if not picked:
                common.log(
                    f"script queue is empty: no unpublished script in {queue_dir}. "
                    "Skipping this run - the channel never improvises without a reviewed script."
                )
                raise SystemExit(QUEUE_EMPTY)
            args.script_file = str(picked)
            common.log(f"queue: next script is {picked}")
        raw = load_script_file(args.script_file)
        script = normalize_script(raw)
        flags = content_flags(script)
        if flags:
            raise SystemExit(
                f"script file {args.script_file} breaks the channel rules: {', '.join(flags)}"
            )
        common.log(
            f"script from file {args.script_file}: {len(script['scenes'])} scenes, "
            f"{common.word_count(' '.join(sc['narration'] for sc in script['scenes']))} words"
        )
    else:
        api_key = common.get_env("GEMINI_API_KEY", required=True)
        models = [args.model] if args.model else list(DEFAULT_MODELS)
        recent = list(history.get("topics", []))
        language = LANGUAGE_NAMES.get(args.language.lower(), args.language)
        prompt = build_prompt(template, recent, args.topic, language)
        last_error = None
        script = None
        for attempt in range(1, 4):
            model = models[min(attempt - 1, len(models) - 1)]
            try:
                common.log(f"Gemini call {attempt}/3 with {model}")
                raw = call_gemini(prompt, api_key, model, temperature=0.85 + 0.05 * attempt)
                candidate = normalize_script(raw)
            except Exception as exc:  # noqa: BLE001 - retry any model or JSON failure
                last_error = exc
                common.warn(f"attempt {attempt} failed: {exc}")
                time.sleep(3 * attempt)
                continue

            flags = content_flags(candidate)
            repeats = [
                t for t in recent
                if common.similarity(t, candidate["topic"]) >= 0.65
            ]
            if repeats:
                common.warn(f"topic too close to {repeats[0]!r}, asking again")
                prompt += (
                    f"\n\nThe topic {candidate['topic']!r} is too close to a published video. "
                    "Choose a clearly different angle."
                )
                continue
            if flags:
                common.warn(f"blocked claims {flags}, asking for a rewrite")
                prompt += (
                    "\n\nYour previous answer contained a claim that is not allowed: "
                    + ", ".join(flags)
                    + ". Rewrite it without any medical or guaranteed-result claim."
                )
                continue
            script = candidate
            break

        if script is None:
            raise SystemExit(f"script generation failed after 3 attempts: {last_error}")

    script["template"] = template["id"]
    script["template_name"] = template["name"]
    script["language"] = getattr(args, "language", None) or common.get_env("SCRIPT_LANGUAGE", "en")
    script["created_at"] = common.utc_now_iso()
    script["word_count"] = common.word_count(script["narration"])
    script["estimated_seconds"] = round(script["word_count"] / 2.6, 1)

    flags = content_flags(script)
    if flags:
        raise SystemExit(f"refusing to save a script with blocked claims: {flags}")

    common.ensure_dirs()
    common.save_json(common.SCRIPT_PATH, script)
    common.log(
        f"saved {common.SCRIPT_PATH.name}: {len(script['scenes'])} scenes, "
        f"{script['word_count']} words, ~{script['estimated_seconds']}s"
    )
    print(f"title: {script['title']}")
    return script


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the video script with Gemini.")
    parser.add_argument("--script-file", default=common.get_env("SCRIPT_FILE", ""),
                        help="use this hand-written script (JSON or text) instead of Gemini")
    parser.add_argument("--offline", action="store_true", help="use the built-in sample script, no API key")
    parser.add_argument("--template", help="force a template id: " + ", ".join(t["id"] for t in TEMPLATES))
    parser.add_argument("--topic", help="topic hint for the model")
    parser.add_argument("--model", help="Gemini model id (default: gemini-3.8-flash, free tier)")
    parser.add_argument("--language", default=common.get_env("SCRIPT_LANGUAGE", "en"),
                        help="script language code: en (default) or ar")
    args = parser.parse_args()
    generate(args)


if __name__ == "__main__":
    main()

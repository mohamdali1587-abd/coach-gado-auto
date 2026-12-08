#!/usr/bin/env python3
"""Step 2: turn the script into an English voice track and subtitles.

edge-tts is free and needs no key. It also reports a word boundary for every
spoken word, which is what the subtitles are built from, so the captions match
the voice without any manual timing.

Output: output/voice.mp3 and output/subtitles.srt

The voice follows the script language (en or ar). Arabic narration is spoken in
Egyptian Arabic; Arabic captions are right-to-left, so the burned-in style uses a
font with Arabic glyphs (DejaVu Sans ships with the workflow image).

Usage:
    python tts.py                      # reads output/script.json
    python tts.py --offline            # silent track + estimated timings, no network
    python tts.py --voice en-US-GuyNeural --rate +5%
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re

import common

# edge-tts voices are free. The script language and the voice have to match, or
# the captions read one language while the voice speaks another.
LANGUAGE_VOICES = {
    "en": "en-US-ChristopherNeural",
    "ar": "ar-EG-ShakirNeural",
}
DEFAULT_VOICE = LANGUAGE_VOICES["en"]
DEFAULT_RATE = "+8%"
MAX_CHARS = 26
MAX_WORDS = 3
MAX_CUE_SECONDS = 3.6


def script_text(script: dict) -> str:
    scenes = script.get("scenes") or []
    parts = []
    for scene in scenes:
        line = re.sub(r"\s+", " ", str(scene.get("narration", ""))).strip()
        if line:
            parts.append(line if line.endswith((".", "!", "?")) else line + ".")
    if not parts:
        raise SystemExit("script.json has no narration to speak")
    return " ".join(parts)


def realign_to_text(text: str, words: list[dict]) -> list[dict]:
    """Use the original wording for the captions when the timings line up.

    edge-tts returns bare words without punctuation or capitals, so a caption
    reads "two only cardio Muscle is". When the number of spoken words matches
    the script exactly, the script's own wording is used with the same timings.
    """
    tokens = [t for t in re.findall(r"\S+", text) if t]
    if len(tokens) != len(words):
        return words
    stripped = [re.sub(r"[^\w'-]", "", t).lower() for t in tokens]
    spoken = [re.sub(r"[^\w'-]", "", str(w.get("text", ""))).lower() for w in words]
    if stripped != spoken:
        return words
    return [{"start": w["start"], "dur": w["dur"], "text": t} for t, w in zip(tokens, words)]



def trim_gaps(mp3_path, words: list[dict], max_gap: float = 0.15) -> list[dict]:
    """Squeeze every pause longer than max_gap and move the word timings with it.

    A pause between two lines is dead air on a Short, so the spoken spans are
    joined with a fixed short gap and every word keeps its place in the new file.
    """
    spans: list[list[float]] = []
    for word in words:
        start = float(word["start"])
        end = start + float(word.get("dur", 0.2))
        if spans and start - spans[-1][1] <= max_gap:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    if len(spans) < 2:
        return words
    parts, labels = [], []
    for i, (start, end) in enumerate(spans):
        parts.append(f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[a{i}]")
        if i < len(spans) - 1:
            parts.append(f"anullsrc=r=24000:cl=mono:d={max_gap:.3f},asetpts=PTS-STARTPTS[g{i}]")
            labels.append(f"[g{i}]")
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(labels)}:v=0:a=1[out]"
    trimmed = mp3_path.with_name("voice_trimmed.mp3")
    common.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(mp3_path),
        "-filter_complex", graph, "-map", "[out]", "-q:a", "2", str(trimmed),
    ])
    placed, clock = [], 0.0
    for i, (start, end) in enumerate(spans):
        placed.append((start, end, clock))
        clock += (end - start) + (max_gap if i < len(spans) - 1 else 0.0)
    moved = []
    for word in words:
        begin = float(word["start"])
        for start, end, offset in placed:
            if start - 1e-6 <= begin <= end + 1e-6:
                moved.append({**word, "start": round(offset + (begin - start), 3)})
                break
        else:
            moved.append(word)
    trimmed.replace(mp3_path)
    common.log(f"pauses squeezed to {max_gap:.2f}s: {clock:.2f}s of voice")
    return moved

def build_srt(words: list[dict], max_words: int = MAX_WORDS, max_chars: int = MAX_CHARS,
              max_seconds: float = MAX_CUE_SECONDS) -> str:
    """Group word timings into short readable subtitle cues."""
    if not words:
        return ""
    cues: list[list[dict]] = []
    current: list[dict] = []

    def length(chunk: list[dict]) -> int:
        return len(" ".join(w["text"] for w in chunk))

    def span(chunk: list[dict]) -> float:
        return chunk[-1]["start"] + chunk[-1].get("dur", 0) - chunk[0]["start"]

    for word in words:
        text = str(word.get("text", "")).strip()
        if not text:
            continue
        word = {"start": float(word["start"]), "dur": float(word.get("dur", 0.2)), "text": text}
        if current and (
            len(current) >= max_words
            or length(current + [word]) > max_chars
            or span(current + [word]) > max_seconds
        ):
            cues.append(current)
            current = []
        current.append(word)
        if text.endswith((".", "!", "?", ",")) and len(current) >= 3:
            cues.append(current)
            current = []
    if current:
        cues.append(current)

    def stamp(seconds: float) -> str:
        seconds = max(0.0, seconds)
        hours, rest = divmod(seconds, 3600)
        minutes, secs = divmod(rest, 60)
        millis = int(round((secs - int(secs)) * 1000))
        if millis == 1000:
            millis = 0
            secs += 1
        return f"{int(hours):02d}:{int(minutes):02d}:{int(secs):02d},{millis:03d}"

    lines = []
    for index, cue in enumerate(cues, start=1):
        start = cue[0]["start"]
        end = max(cue[-1]["start"] + cue[-1].get("dur", 0.2), start + 0.6)
        if index < len(cues):
            end = min(end, max(cues[index][0]["start"] - 0.02, start + 0.3))
        lines.append(str(index))
        lines.append(f"{stamp(start)} --> {stamp(end)}")
        lines.append(colour_keyword(cue))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


# One word per caption carries the eye: the longest word that is not a filler.
# libass reads ASS colour tags inside an SRT line, so the captions keep the plain
# .srt format the rest of the pipeline uses.
KEYWORD_SKIP = {
    "the", "and", "that", "this", "with", "your", "you", "for", "not", "but", "just",
    "then", "than", "from", "have", "has", "was", "were", "are", "its", "one", "two",
    "can", "will", "what", "when", "where", "how", "why", "all", "into", "over",
    "more", "most", "some", "any", "our", "out", "off", "does", "did", "there",
}


def colour_keyword(cue: list[dict]) -> str:
    words = [w["text"] for w in cue]
    clean = [re.sub(r"[^A-Za-z']", "", w).lower() for w in words]
    candidates = [(len(c), i) for i, c in enumerate(clean) if len(c) >= 4 and c not in KEYWORD_SKIP]
    if not candidates:
        return " ".join(words)
    pick = max(candidates)[1]
    out = []
    for i, word in enumerate(words):
        out.append(f"{{\\c&H00FFFF&}}{word}{{\\c&HFFFFFF&}}" if i == pick else word)
    return " ".join(out)


async def _edge_synthesize(text: str, voice: str, rate: str, mp3_path, attempts: int = 3) -> list[dict]:
    import edge_tts

    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        words: list[dict] = []
        try:
            communicate = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
            with open(mp3_path, "wb") as handle:
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        handle.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        words.append(
                            {
                                "start": chunk["offset"] / 1e7,
                                "dur": chunk["duration"] / 1e7,
                                "text": chunk["text"],
                            }
                        )
            if words and mp3_path.stat().st_size > 2000:
                return words
            last_error = RuntimeError("edge-tts returned no audio or no word timings")
        except Exception as exc:  # noqa: BLE001 - network and service errors are retried
            last_error = exc
        common.warn(f"edge-tts attempt {attempt}/{attempts} failed: {last_error}")
        await asyncio.sleep(3 * attempt)
    raise SystemExit(f"edge-tts failed after {attempts} attempts: {last_error}")


def offline_synthesize(text: str, mp3_path) -> list[dict]:
    """Silent track with evenly spread word timings, for testing the pipeline."""
    words = [w for w in re.findall(r"[\w'’-]+", text) if w]
    seconds_per_word = 1 / 2.6
    lead = 0.4
    timings = []
    for index, word in enumerate(words):
        timings.append(
            {"start": round(lead + index * seconds_per_word, 3), "dur": seconds_per_word, "text": word}
        )
    total = lead + len(words) * seconds_per_word + 0.6
    common.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"anullsrc=r=24000:cl=mono",
            "-t", f"{total:.2f}", "-q:a", "9", "-acodec", "libmp3lame", str(mp3_path),
        ]
    )
    return timings


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the voice track and the subtitles.")
    parser.add_argument("--script", default=str(common.SCRIPT_PATH), help="input script.json")
    parser.add_argument("--voice", default=common.get_env("TTS_VOICE", ""))
    parser.add_argument("--language", default=common.get_env("TTS_LANGUAGE", ""),
                        help="en or ar; picks the voice when --voice is not set")
    parser.add_argument("--rate", default=common.get_env("TTS_RATE", DEFAULT_RATE))
    parser.add_argument("--text-file", help="speak this text file instead of the script")
    parser.add_argument("--offline", action="store_true", help="silent track, no network (testing)")
    args = parser.parse_args()

    common.ensure_dirs()

    script = None
    if args.text_file:
        with open(args.text_file, "r", encoding="utf-8") as handle:
            text = handle.read()
    else:
        script = common.load_json(args.script)
        if not script:
            raise SystemExit(f"{args.script} not found. Run generate_script.py first.")
        text = script_text(script)

    language = (args.language or (script or {}).get("language") or "en").strip().lower()[:2]
    voice = args.voice or LANGUAGE_VOICES.get(language, DEFAULT_VOICE)
    args.voice = voice
    if language not in LANGUAGE_VOICES:
        common.warn(f"no voice preset for language {language!r}, using {voice}")

    common.log(
        f"voice: {args.voice} at {args.rate}, language {language}, "
        f"{common.word_count(text)} words"
    )

    if args.offline:
        words = offline_synthesize(text, common.VOICE_PATH)
    else:
        words = asyncio.run(_edge_synthesize(text, args.voice, args.rate, common.VOICE_PATH))
    words = trim_gaps(common.VOICE_PATH, words)

    srt = build_srt(realign_to_text(text, words))
    common.SUBS_PATH.write_text(srt, encoding="utf-8")
    duration = common.media_duration(common.VOICE_PATH)
    common.log(
        f"wrote {common.VOICE_PATH.name} ({duration:.1f}s) and {common.SUBS_PATH.name} "
        f"({srt.count('-->')} cues)"
    )
    print(json.dumps({
        "duration": round(duration, 2),
        "cues": srt.count("-->"),
        "words": len(words),
        "language": language,
        "voice": args.voice,
    }))


if __name__ == "__main__":
    main()

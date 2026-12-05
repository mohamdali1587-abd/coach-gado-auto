"""Shared helpers for the Coach Gado faceless YouTube pipeline.

Every script in this repo is a small CLI that reads and writes files in
output/ and media/. This module keeps the paths, the history file and the
content safety checks in one place so the steps stay consistent.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = Path(os.environ.get("OUTPUT_DIR") or (ROOT / "output"))
MEDIA_DIR = Path(os.environ.get("MEDIA_DIR") or (ROOT / "media"))
ASSETS_DIR = ROOT / "assets"
HISTORY_PATH = Path(os.environ.get("HISTORY_PATH") or (ROOT / "history.json"))

SCRIPT_PATH = OUTPUT_DIR / "script.json"
VOICE_PATH = OUTPUT_DIR / "voice.mp3"
SUBS_PATH = OUTPUT_DIR / "subtitles.srt"
THUMB_PATH = OUTPUT_DIR / "thumb.jpg"
OVERLAY_DIR = OUTPUT_DIR / "overlay"
VIDEO_16X9 = OUTPUT_DIR / "final_16x9.mp4"
VIDEO_9X16 = OUTPUT_DIR / "final_9x16.mp4"
MEDIA_MANIFEST = MEDIA_DIR / "manifest.json"

BRAND_NAME = "Coach Gado"
BRAND_TAGLINE = "Home fat loss. No gym needed."
DISCLAIMER = (
    "General fitness information, not medical advice. "
    "Stop if you feel pain and check with a doctor if you have an injury or a health condition."
)

# Phrases that promise a medical outcome or a guaranteed result. The channel
# must never make those claims, so every generated script is checked against
# this list before anything is rendered.
MEDICAL_PATTERNS = [
    (r"\bcures?\b|\bcuring\b", "claims a cure"),
    (r"\bmiracle\b", "miracle claim"),
    (r"\bdetox\w*\b", "detox claim"),
    (r"\bguarantee[ds]?\b|\bguaranteed results?\b", "guarantee"),
    (r"\bclinically proven\b|\bmedically proven\b|\bscientifically proven\b", "proof claim"),
    (r"\bdoctor[- ]approved\b|\bdoctor[- ]recommended\b", "medical endorsement claim"),
    (
        r"\blose\s+\d+\s*(?:kg|kgs|kilos?|pounds?|lbs?)\b"
        r"(?:\s+in\s+\d+\s*(?:days?|weeks?))?",
        "specific weight-loss promise",
    ),
    (
        r"\b(?:treats?|treating|diagnos\w*)\s+(?:diabetes|thyroid|disease|depression|pcos|hormones?)\b",
        "medical treatment claim",
    ),
    (r"\bspot[- ]reduc\w*\b", "spot reduction claim"),
    (r"\btarget(?:s|ing)? belly fat\b|\bburn belly fat fast\b", "spot reduction claim"),
    (r"\bfix(?:es)? your hormones\b", "hormone claim"),
    (r"\b100%\s*(?:safe|effective)\b", "absolute safety claim"),
    (r"\bno effort\b|\bwithout any effort\b", "no-effort claim"),
    (r"\bnever (?:gain|put on) (?:the )?weight again\b", "permanent result claim"),
]

_STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "at", "is", "are",
    "your", "you", "with", "this", "that", "it", "be", "as", "by", "from", "not",
    "how", "why", "what", "when", "do", "does", "if", "so", "but", "no",
}


def log(message: str) -> None:
    """Print a timestamped progress line (visible in GitHub Actions logs)."""
    stamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)


def warn(message: str) -> None:
    print(f"[warn] {message}", file=sys.stderr, flush=True)


def get_env(name: str, default: str | None = None, required: bool = False) -> str | None:
    value = os.environ.get(name)
    if value is None or value == "":
        value = default
    if required and not value:
        raise SystemExit(
            f"Missing environment variable {name}. "
            "Set it locally or add it as a GitHub secret."
        )
    return value


def ensure_dirs() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def load_json(path: Path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def save_json(path: Path, data) -> None:
    """Write JSON atomically so an interrupted run never leaves a half file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_history() -> dict:
    data = load_json(HISTORY_PATH, default=None)
    if not isinstance(data, dict):
        data = {}
    data.setdefault("version", 1)
    data.setdefault("videos", [])
    data.setdefault("topics", [])
    data.setdefault("templates", [])
    return data


def save_history(history: dict) -> None:
    save_json(HISTORY_PATH, history)


def slugify(text: str, max_len: int = 60) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:max_len].strip("-") or "video"


def word_count(text: str) -> int:
    return len(re.findall(r"[\w'-]+", text or ""))


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if w not in _STOPWORDS and len(w) > 2}


def similarity(a: str, b: str) -> float:
    """Jaccard overlap of two topic strings, 0..1."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


# Marketing claims the brand never makes: discounts, scarcity plays and prices.
# Reviewed scripts are checked against these exactly like medical claims.
MARKETING_PATTERNS = [
    (r"\b\d{1,2}\s*%\s*off\b|\bdiscount\b", "discount claim"),
    (r"\bonly\s+\d+\s+(?:clients?|spots?|seats?|places)\b", "scarcity claim"),
    (r"\$\s?\d|\b\d+(?:\.\d+)?\s*(?:usd|egp|dollars?)\b", "price claim"),
]


def medical_flags(*texts: str) -> list[str]:
    """Return human-readable labels for every risky claim found in the text."""
    blob = " ".join(t for t in texts if t)
    found: list[str] = []
    for pattern, label in MEDICAL_PATTERNS:
        if re.search(pattern, blob, flags=re.IGNORECASE):
            if label not in found:
                found.append(label)
    return found


def marketing_flags(*texts: str) -> list[str]:
    """Return human-readable labels for every banned marketing claim found."""
    blob = " ".join(t for t in texts if t)
    found: list[str] = []
    for pattern, label in MARKETING_PATTERNS:
        if re.search(pattern, blob, flags=re.IGNORECASE):
            if label not in found:
                found.append(label)
    return found


def media_duration(path: Path) -> float:
    """Duration in seconds via ffprobe (raises if the file is unreadable)."""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        capture_output=True, text=True, check=True,
    )
    return float(result.stdout.strip())


def run(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a subprocess, raising with the tail of stderr on failure."""
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    if result.returncode != 0:
        tail = (result.stderr or "").strip().splitlines()[-8:]
        raise RuntimeError(f"command failed ({cmd[0]}): " + " | ".join(tail))
    return result


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

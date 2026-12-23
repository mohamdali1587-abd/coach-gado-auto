#!/usr/bin/env python3
"""Run the whole pipeline in order: script, voice, media, video, thumbnail, upload.

Each step is its own script, so a failure stops the run and points at the step
that broke instead of leaving a half-built video.

Usage:
    python pipeline.py                      # full run, uploads as private
    python pipeline.py --no-upload          # everything except the upload
    python pipeline.py --offline            # no keys at all, sample video, no upload
    python pipeline.py --privacy unlisted --ratio 9x16
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import common
import generate_script


def step(name: str, command: list[str], allow_codes: tuple = ()) -> int:
    common.log(f"=== {name} ===")
    started = time.time()
    result = subprocess.run(command)
    if result.returncode != 0 and result.returncode not in allow_codes:
        raise SystemExit(f"step '{name}' failed with exit code {result.returncode}")
    common.log(f"=== {name} done in {time.time() - started:.1f}s ===")
    return result.returncode


# Two scheduled attempts plus a manual fallback must never add up to two videos
# in one day, and a late scheduled run must not publish after the fallback did.
# The rule is the Cairo calendar day rather than a fixed number of hours: a run
# that lands hours late still counts as that day's video, and the next morning's
# 08:00 attempt is never blocked by yesterday's late publish.
CHANNEL_TZ = ZoneInfo("Africa/Cairo")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cairo_day(when: datetime) -> date:
    return when.astimezone(CHANNEL_TZ).date()


def _stamp_day(stamp: str) -> date | None:
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return _cairo_day(when)


def published_today(now: datetime | None = None) -> dict | None:
    """The video already published today in Cairo, if history.json has one.

    A video scheduled with publishAt counts on the day YouTube releases it, not
    only on the day it was uploaded: a queue script must never land on top of a
    release that was scheduled weeks earlier. The upload day still counts too,
    because blocking a run is recoverable and a second video in one day is not.
    """
    history = common.load_history()
    today = _cairo_day(now or _now())
    for video in reversed(history.get("videos", [])):
        days = {_stamp_day(video.get(key) or "") for key in ("date", "publish_at")}
        if today in days:
            return video
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Full video pipeline.")
    parser.add_argument("--offline", action="store_true", help="no API keys: sample script, silent voice, test clips")
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--privacy", default=common.get_env("PRIVACY_STATUS", "private"),
                        choices=["private", "unlisted", "public"])
    parser.add_argument("--ratio", default="both", choices=["both", "16x9", "9x16"])
    parser.add_argument("--topic", default=None)
    parser.add_argument("--template", default=None)
    parser.add_argument("--voice", default=None)
    parser.add_argument("--language", default=common.get_env("SCRIPT_LANGUAGE", ""),
                        help="en or ar; used for the script, the voice and the captions")
    parser.add_argument("--fill", default=common.get_env("FILL_MODE", "blur"), choices=["blur", "crop"])
    parser.add_argument("--scenes", type=int, default=int(common.get_env("SCENES", "0") or 0),
                        help="trim the script to this many scenes (keeps the hook and the ending)")
    parser.add_argument("--script-file", default=common.get_env("SCRIPT_FILE", ""),
                        help="hand-written script to build instead of calling Gemini")
    parser.add_argument("--sample-script", action="store_true",
                        help="use the built-in sample script instead of Gemini (real voice, real footage)")
    parser.add_argument("--orientation", default=None, choices=["portrait", "landscape"])
    parser.add_argument("--publish-at", default=None,
                        help="RFC3339 time: upload private and let YouTube release it then")
    parser.add_argument("--force", action="store_true",
                        help="publish even when a video already went out today in Cairo")
    args = parser.parse_args()

    if not args.no_upload and not args.force:
        recent = published_today()
        if recent:
            common.log(
                f"already published {recent.get('title')!r} at {recent.get('date')} "
                f"({recent.get('url')}); skipping so the channel stays at one video a day"
            )
            return

    python = sys.executable
    offline = ["--offline"] if args.offline else []

    generate = [python, "generate_script.py", *offline]
    if args.script_file:
        generate += ["--script-file", args.script_file]
    if args.sample_script and "--offline" not in generate:
        generate += ["--offline"]
    if args.language:
        generate += ["--language", args.language]
    if args.topic:
        generate += ["--topic", args.topic]
    if args.template:
        generate += ["--template", args.template]
    script_code = step("1/6 script", generate, allow_codes=(generate_script.QUEUE_EMPTY,))
    if script_code == generate_script.QUEUE_EMPTY:
        common.log("queue empty: nothing reviewed to publish; run skipped, nothing uploaded")
        return

    if args.scenes and 2 <= args.scenes < 12:
        script = common.load_json(common.SCRIPT_PATH) or {}
        scenes = script.get("scenes") or []
        if len(scenes) > args.scenes:
            keep = scenes[: args.scenes - 1] + [scenes[-1]]
            script["scenes"] = keep
            common.save_json(common.SCRIPT_PATH, script)
            common.log(f"trimmed the script to {len(keep)} scenes for a shorter build")

    fetch = [python, "fetch_media.py", *offline]
    if args.orientation:
        fetch += ["--orientation", args.orientation]
    step("2/6 media", fetch)

    # the voice comes after the media so a scene dropped for missing footage
    # is dropped from the narration and the subtitles too
    tts = [python, "tts.py", *offline]
    if args.language:
        tts += ["--language", args.language]
    if args.voice:
        tts += ["--voice", args.voice]
    step("3/6 voice", tts)

    step("4/6 video", [python, "build_video.py", *offline, "--ratio", args.ratio, "--fill", args.fill])
    step("5/6 thumbnail", [python, "thumbnail.py"])

    if args.no_upload or args.offline:
        common.log("upload skipped")
    else:
        video = common.VIDEO_9X16 if args.ratio in ("both", "9x16") else common.VIDEO_16X9
        upload_args = [python, "upload.py", "--video", str(video), "--privacy", args.privacy]
        if args.publish_at:
            upload_args += ["--publish-at", args.publish_at]
        step("6/6 upload", upload_args)

    common.log("pipeline finished")
    for path in (common.VIDEO_16X9, common.VIDEO_9X16, common.THUMB_PATH):
        if path.exists():
            print(f"{path}  {path.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()

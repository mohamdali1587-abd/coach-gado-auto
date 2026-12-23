#!/usr/bin/env python3
"""Step 6: upload to YouTube with the official Data API v3.

Privacy is private by default, so nothing reaches the public before the owner
watches it and changes the visibility in YouTube Studio.

Credentials:
  - client_secret.json (OAuth client, created once in Google Cloud Console)
  - token.json (created once by get_token.py)
  In GitHub Actions both come from secrets as base64:
  YOUTUBE_CLIENT_SECRET_B64 and YOUTUBE_TOKEN_B64.

Usage:
    python upload.py --dry-run
    python upload.py --video output/final_9x16.mp4 --privacy private
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import time
from pathlib import Path

import common

SCOPES = ["https://www.googleapis.com/auth/youtube"]
DEFAULT_CATEGORY = "26"  # Howto & Style
RETRYABLE = {500, 502, 503, 504}


def _b64_to_file(env_name: str, path: Path) -> bool:
    value = os.environ.get(env_name, "").strip()
    if not value:
        return False
    path.write_bytes(base64.b64decode(value))
    common.log(f"wrote {path.name} from {env_name}")
    return True


def ensure_credentials(client_secret: Path, token: Path) -> None:
    _b64_to_file("YOUTUBE_CLIENT_SECRET_B64", client_secret)
    _b64_to_file("YOUTUBE_TOKEN_B64", token)
    if not token.exists():
        raise SystemExit(
            "token.json not found. Run get_token.py on your own machine once, "
            "then add its base64 as the YOUTUBE_TOKEN_B64 secret."
        )
    if not client_secret.exists():
        raise SystemExit(
            "client_secret.json not found. Download it from Google Cloud Console "
            "and add its base64 as the YOUTUBE_CLIENT_SECRET_B64 secret."
        )


def load_credentials(client_secret: Path, token: Path):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    credentials = Credentials.from_authorized_user_file(str(token), SCOPES)
    if credentials.expired and credentials.refresh_token:
        common.log("refreshing the YouTube token")
        credentials.refresh(Request())
        token.write_text(credentials.to_json(), encoding="utf-8")
    if not credentials.valid:
        raise SystemExit("YouTube credentials are not valid. Re-run get_token.py and update the secret.")
    return credentials


def build_body(script: dict, privacy: str, category: str, publish_at: str | None) -> dict:
    title = script["title"][:100]
    description = script["description"].strip()
    hashtags = " ".join(script.get("hashtags") or [])
    if hashtags and hashtags not in description:
        description = f"{description}\n\n{hashtags}"

    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
    if publish_at:
        status["privacyStatus"] = "private"
        status["publishAt"] = publish_at

    return {
        "snippet": {
            "title": title,
            "description": description[:4900],
            "tags": (script.get("tags") or [])[:15],
            "categoryId": category,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": status,
    }


def upload(video: Path, body: dict, thumbnail: Path | None) -> dict:
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    client_secret = common.ROOT / "client_secret.json"
    token = common.ROOT / "token.json"
    ensure_credentials(client_secret, token)
    credentials = load_credentials(client_secret, token)
    youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)

    media = MediaFileUpload(str(video), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    attempt = 0
    while response is None:
        attempt += 1
        try:
            status, response = request.next_chunk()
            if status:
                common.log(f"upload {int(status.progress() * 100)}%")
        except HttpError as exc:
            if exc.resp.status in RETRYABLE and attempt < 6:
                wait = 2 ** attempt
                common.warn(f"upload error {exc.resp.status}, retrying in {wait}s")
                time.sleep(wait)
                continue
            raise
        except (OSError, ConnectionError) as exc:
            if attempt < 6:
                wait = 2 ** attempt
                common.warn(f"network error ({exc}), retrying in {wait}s")
                time.sleep(wait)
                continue
            raise

    video_id = response["id"]
    common.log(f"uploaded: https://youtu.be/{video_id} ({body['status']['privacyStatus']})")

    if thumbnail and thumbnail.exists():
        try:
            youtube.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(thumbnail))).execute()
            common.log("thumbnail set")
        except Exception as exc:  # noqa: BLE001 - the video is already up
            common.warn(f"thumbnail upload failed: {exc}")
    return response


def record_history(script: dict, video_id: str, privacy: str, publish_at: str | None = None) -> None:
    history = common.load_history()
    history["videos"].append(
        {
            "date": common.utc_now_iso(),
            # the release time, when the upload is scheduled: pipeline.py counts a
            # scheduled video on the day YouTube releases it, not the day it was uploaded
            "publish_at": publish_at,
            "script_id": script.get("id"),
            "slug": common.slugify(script["title"]),
            "title": script["title"],
            "topic": script.get("topic"),
            "template": script.get("template"),
            "youtube_id": video_id,
            "url": f"https://youtu.be/{video_id}",
            "privacy": privacy,
        }
    )
    history["topics"].append(script.get("topic") or script["title"])
    if script.get("template"):
        history["templates"].append(script["template"])
    common.save_history(history)
    common.log(f"history.json updated ({len(history['videos'])} videos)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload the video to YouTube.")
    parser.add_argument("--script", default=str(common.SCRIPT_PATH))
    parser.add_argument("--video", default=str(common.VIDEO_9X16))
    parser.add_argument("--thumbnail", default=str(common.THUMB_PATH))
    parser.add_argument("--privacy", default=common.get_env("PRIVACY_STATUS", "private"),
                        choices=["private", "unlisted", "public"])
    parser.add_argument("--category", default=common.get_env("YT_CATEGORY", DEFAULT_CATEGORY))
    parser.add_argument("--publish-at", default=None, help="RFC3339 time, uploads private and schedules")
    parser.add_argument("--dry-run", action="store_true", help="print the request and stop")
    args = parser.parse_args()

    script = common.load_json(args.script)
    if not script:
        raise SystemExit(f"{args.script} not found.")
    video = Path(args.video)
    if not video.exists():
        raise SystemExit(f"video not found: {video}. Run build_video.py first.")

    body = build_body(script, args.privacy, args.category, args.publish_at)

    if args.dry_run:
        common.log("dry run: nothing uploaded")
        print(json.dumps({"video": str(video), "body": body}, indent=2, ensure_ascii=False))
        return

    response = upload(video, body, Path(args.thumbnail) if args.thumbnail else None)
    record_history(script, response["id"], body["status"]["privacyStatus"], body["status"].get("publishAt"))
    print(json.dumps({"id": response["id"], "url": f"https://youtu.be/{response['id']}"}))


if __name__ == "__main__":
    main()

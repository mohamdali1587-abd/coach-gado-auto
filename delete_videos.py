#!/usr/bin/env python3
"""Delete videos from the channel and drop them from history.json.

Used to repair a batch that uploaded the wrong footage: the private uploads are
deleted, their history entries are removed, and the batch runs again so the same
script ids are built and uploaded fresh.

Credentials come from the same secrets as upload.py. Deleting needs a wider
OAuth scope than uploading (youtube.upload only covers inserts), so this fails
loudly with the API's own message when the stored token cannot delete.

Usage:
    python delete_videos.py --ids VID1,VID2 --forget
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import common
import upload


def main() -> None:
    parser = argparse.ArgumentParser(description="Delete videos and forget them.")
    parser.add_argument("--ids", required=True, help="comma separated YouTube video ids")
    parser.add_argument("--forget", action="store_true",
                        help="drop the deleted ids from history.json so the batch rebuilds them")
    parser.add_argument("--forget-only", action="store_true",
                        help="no API call: the videos are already gone, just drop the history entries")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    ids = [value.strip() for value in args.ids.split(",") if value.strip()]
    if not ids:
        raise SystemExit("no video ids given")

    if args.dry_run:
        print(f"would delete {len(ids)}: {', '.join(ids)}")
        return

    if args.forget_only:
        history = common.load_json(common.HISTORY_PATH, default=None) or {"version": 1, "videos": []}
        gone = set(ids)
        before = len(history.get("videos") or [])
        history["videos"] = [v for v in (history.get("videos") or []) if v.get("youtube_id") not in gone]
        common.save_history(history)
        common.log(f"forgot {before - len(history['videos'])} entries: {before} -> {len(history['videos'])} videos")
        print(f"forgot {before - len(history['videos'])}")
        return

    client_secret = common.ROOT / "client_secret.json"
    token = common.ROOT / "token.json"
    upload.ensure_credentials(client_secret, token)
    upload.SCOPES = ["https://www.googleapis.com/auth/youtube"]
    credentials = upload.load_credentials(client_secret, token)

    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    youtube = build("youtube", "v3", credentials=credentials)

    deleted: list[str] = []
    failed: list[str] = []
    for video_id in ids:
        try:
            youtube.videos().delete(id=video_id).execute()
            common.log(f"deleted {video_id}")
            deleted.append(video_id)
        except HttpError as error:
            status = getattr(error, "status_code", None) or getattr(error.resp, "status", "?")
            common.log(f"could not delete {video_id}: {status} {error.reason}")
            failed.append(video_id)

    if args.forget and deleted:
        history = common.load_json(common.HISTORY_PATH, default=None) or {"version": 1, "videos": []}
        gone = set(deleted)
        before = len(history.get("videos") or [])
        history["videos"] = [v for v in (history.get("videos") or []) if v.get("youtube_id") not in gone]
        common.save_history(history)
        common.log(f"history.json: {before} -> {len(history['videos'])} videos")

    print(f"deleted {len(deleted)}, failed {len(failed)}")
    if failed:
        # a failed delete must stop the run: re-uploading would leave two copies
        sys.exit(1)


if __name__ == "__main__":
    main()

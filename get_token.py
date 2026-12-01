#!/usr/bin/env python3
"""Run this once on your own computer to authorise the YouTube upload.

It opens a browser, you sign in with the channel's Google account, and it
saves token.json next to this file. Then paste the printed base64 into the
GitHub secret YOUTUBE_TOKEN_B64. Never commit token.json.

Usage:
    python get_token.py
    python get_token.py --client-secret ~/Downloads/client_secret_xxx.json
"""
from __future__ import annotations

import argparse
import base64
from pathlib import Path

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Create token.json for the YouTube upload.")
    parser.add_argument("--client-secret", default="client_secret.json")
    parser.add_argument("--token", default="token.json")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    from google_auth_oauthlib.flow import InstalledAppFlow

    secret_path = Path(args.client_secret)
    if not secret_path.exists():
        raise SystemExit(
            f"{secret_path} not found.\n"
            "1. console.cloud.google.com -> new project\n"
            "2. enable 'YouTube Data API v3'\n"
            "3. OAuth consent screen -> External -> add your Google account as a test user\n"
            "4. Credentials -> Create credentials -> OAuth client ID -> Desktop app -> download JSON\n"
            "5. save it as client_secret.json next to this script and run again"
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
    credentials = flow.run_local_server(port=args.port, prompt="consent")

    token_path = Path(args.token)
    token_path.write_text(credentials.to_json(), encoding="utf-8")
    encoded = base64.b64encode(token_path.read_bytes()).decode()

    print("\nSaved", token_path.resolve())
    print("Add this value as the GitHub secret YOUTUBE_TOKEN_B64:\n")
    print(encoded)
    print("\nKeep it private. If it leaks, delete the token in your Google account and run this again.")


if __name__ == "__main__":
    main()

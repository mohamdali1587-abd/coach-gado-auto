#!/usr/bin/env python3
"""Fail fast when the YouTube token cannot refresh.

A dead refresh token used to surface only after a full render, five minutes and
one wasted run later. This runs before the build so a run never spends time on a
video it cannot upload.
"""
from __future__ import annotations

import common
import upload


def main() -> None:
    client_secret = common.ROOT / "client_secret.json"
    token = common.ROOT / "token.json"
    upload.ensure_credentials(client_secret, token)
    upload.load_credentials(client_secret, token)
    print("YouTube token refreshes fine")


if __name__ == "__main__":
    main()

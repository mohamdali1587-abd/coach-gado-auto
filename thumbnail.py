#!/usr/bin/env python3
"""Step 5: build the YouTube thumbnail with Pillow.

1280x720, dark background, red brand bar, the big promise from the script and
a small brand line. No faces, so the channel stays faceless.

Output: output/thumb.jpg

Usage:
    python thumbnail.py
    python thumbnail.py --text "3 MISTAKES AT HOME" --episode "EP 04"
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import common

WIDTH, HEIGHT = 1280, 720
BACKGROUND = (11, 11, 15)
RED = (225, 29, 46)
WHITE = (245, 245, 248)
MUTED = (150, 152, 160)

FONT_CANDIDATES = [
    common.ASSETS_DIR / "font.ttf",
    common.ASSETS_DIR / "font-bold.ttf",
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf"),
    Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("C:/Windows/Fonts/arialbd.ttf"),
]


def find_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        try:
            if Path(path).exists():
                return ImageFont.truetype(str(path), size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    words = text.split()
    lines, current = [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def fit_text(draw: ImageDraw.ImageDraw, text: str, max_width: int, max_height: int,
             start: int = 132, floor: int = 54) -> tuple[object, list[str]]:
    size = start
    while size > floor:
        font = find_font(size)
        lines = wrap_text(draw, text, font, max_width)
        line_height = int(size * 1.12)
        if len(lines) <= 3 and len(lines) * line_height <= max_height:
            return font, lines
        size -= 6
    font = find_font(floor)
    return font, wrap_text(draw, text, font, max_width)[:3]


def make_thumbnail(text: str, episode: str, out_path: Path) -> Path:
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)

    # soft vertical gradient so the flat colour does not look printed
    for y in range(HEIGHT):
        shade = int(6 + 18 * (y / HEIGHT))
        draw.line([(0, y), (WIDTH, y)], fill=(BACKGROUND[0] + shade // 3, BACKGROUND[1], BACKGROUND[2] + shade))

    # red diagonal block on the right
    draw.polygon([(WIDTH - 300, 0), (WIDTH, 0), (WIDTH, HEIGHT), (WIDTH - 430, HEIGHT)], fill=RED)
    draw.polygon([(WIDTH - 360, 0), (WIDTH - 320, 0), (WIDTH - 450, HEIGHT), (WIDTH - 490, HEIGHT)], fill=(255, 255, 255))

    # left red bar
    draw.rectangle([0, 0, 18, HEIGHT], fill=RED)

    margin_x = 78
    text_area_width = WIDTH - 560

    # small kicker
    kicker_font = find_font(34)
    draw.text((margin_x, 78), "HOME FAT LOSS", font=kicker_font, fill=MUTED)

    # main text
    font, lines = fit_text(draw, text.upper(), text_area_width, 340, start=138, floor=56)
    y = 132
    line_height = int(getattr(font, "size", 100) * 1.12)
    for index, line in enumerate(lines):
        draw.text((margin_x, y), line, font=font, fill=WHITE if index else WHITE)
        y += line_height

    # underline
    draw.rectangle([margin_x, y + 18, margin_x + min(text_area_width, 380), y + 28], fill=RED)

    # footer
    footer_font = find_font(38)
    draw.text((margin_x, HEIGHT - 118), common.BRAND_NAME.upper(), font=footer_font, fill=WHITE)
    small_font = find_font(30)
    draw.text((margin_x, HEIGHT - 72), common.BRAND_TAGLINE, font=small_font, fill=MUTED)
    if episode:
        label_width = draw.textlength(episode, font=small_font)
        draw.text((WIDTH - 70 - label_width, HEIGHT - 72), episode, font=small_font, fill=WHITE)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path, "JPEG", quality=92, optimize=True)
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the thumbnail.")
    parser.add_argument("--script", default=str(common.SCRIPT_PATH))
    parser.add_argument("--text", help="override the thumbnail text")
    parser.add_argument("--episode", default="", help="small label, e.g. EP 04")
    parser.add_argument("--out", default=str(common.THUMB_PATH))
    args = parser.parse_args()

    text = args.text
    if not text:
        script = common.load_json(args.script)
        if not script:
            raise SystemExit(f"{args.script} not found. Run generate_script.py first.")
        text = script.get("thumbnail_text") or script.get("title", "HOME FAT LOSS")

    path = make_thumbnail(text, args.episode, Path(args.out))
    common.log(f"thumbnail: {path} ({path.stat().st_size // 1024} KB) for {text!r}")
    print(str(path))


if __name__ == "__main__":
    main()

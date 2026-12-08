#!/usr/bin/env python3
"""Step 3b: draw a brand frame when a scene should carry the brand, not stock footage.

Black canvas (#1A1A1B), a red brush stroke (#DB2126) behind the line, bold white
type, the G badge and the handle. Rendered to a still PNG and looped into a
scene clip, so a text scene needs no stock footage at all.

Usage:
    python brand_frames.py --headline "IT'S NOT A PLATEAU" --out output/frame.png
    python brand_frames.py --headline "FIX THE GAP" --kicker "MEASUREMENT" --out f.png

A scene in the script file can ask for one:

    {"narration": "...", "brand": {"headline": "NOT A PLATEAU", "kicker": "MEASUREMENT"}}
"""
from __future__ import annotations

import argparse
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

import common

WIDTH, HEIGHT = 1080, 1920
BACKGROUND = (26, 26, 27)      # brand black #1A1A1B
RED = (219, 33, 38)            # brand red #DB2126
RED_DARK = (150, 22, 27)
WHITE = (245, 245, 247)
MUTED = (150, 150, 155)

MARGIN = 96
HANDLE = "@mohamed_gadoo0"
BRAND_LINE = "COACH GADO  /  HOME FAT LOSS"

FONT_CANDIDATES = [
    common.ASSETS_DIR / "font-bold.ttf",
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/ubuntu/Ubuntu-B.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("C:/Windows/Fonts/arialbd.ttf"),
]
LOGO_CANDIDATES = [
    common.ASSETS_DIR / "logo.png",
    common.ASSETS_DIR / "logo.jpg",
]


def find_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size)
    return ImageFont.load_default(size)


def tracked_width(draw: ImageDraw.ImageDraw, text: str, font, tracking: int) -> int:
    return int(sum(draw.textlength(ch, font=font) for ch in text) + tracking * max(len(text) - 1, 0))


def draw_tracked(draw: ImageDraw.ImageDraw, xy, text: str, font, fill, tracking: int) -> None:
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + tracking


def wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def fit_headline(draw: ImageDraw.ImageDraw, text: str, max_width: int, max_lines: int = 4,
                 start: int = 132, floor: int = 56) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
    """Shrink until the line fits the width in at most max_lines rows.

    A pipe in the headline ("NOT A PLATEAU | IT'S MEASUREMENT") forces the break.
    """
    forced = [part.strip() for part in text.split("|") if part.strip()]
    size = start
    while size >= floor:
        font = find_font(size)
        if forced:
            lines = [row for part in forced for row in wrap(draw, part, font, max_width)]
        else:
            lines = wrap(draw, text, font, max_width)
        fits = len(lines) <= max_lines and all(draw.textlength(l, font=font) <= max_width for l in lines)
        if fits:
            return font, lines, int(size * 1.14)
        size -= 4
    font = find_font(floor)
    lines = ([row for part in forced for row in wrap(draw, part, font, max_width)]
             if forced else wrap(draw, text, font, max_width))
    return font, lines, int(floor * 1.14)


def brush_stroke(width: int, height: int, seed: int) -> Image.Image:
    """A solid red swipe with wobbling edges and pointed, curved ends, as an RGBA tile."""
    pad = 120
    canvas_w, canvas_h = width + pad * 2, height + pad * 2
    layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    rnd = random.Random(seed)

    left, right = pad + 10, canvas_w - pad - 10
    mid = canvas_h / 2
    top_y, bottom_y = mid - height / 2, mid + height / 2
    steps = 46

    def wobble(y_base: float, amp: float, phase: float) -> list[tuple[float, float]]:
        return [
            (left + (right - left) * i / steps,
             y_base + math.sin(i / 3.4 + phase) * amp + rnd.uniform(-amp, amp) * 0.6)
            for i in range(steps + 1)
        ]

    def curve(p0, control, p1, count: int = 14) -> list[tuple[float, float]]:
        points = []
        for i in range(count + 1):
            t = i / count
            x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * control[0] + t ** 2 * p1[0]
            y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * control[1] + t ** 2 * p1[1]
            points.append((x, y))
        return points

    top = wobble(top_y, 7, 0.0)
    bottom = wobble(bottom_y, 8, 1.9)
    right_end = curve((right, top_y), (right + 52, mid), (right, bottom_y))
    left_end = curve((left, bottom_y), (left - 46, mid), (left, top_y))
    draw.polygon(top + right_end + bottom[::-1] + left_end, fill=RED)

    # dry-brush streaks, clipped to the body so nothing spills onto the black
    texture = layer.copy()
    tdraw = ImageDraw.Draw(texture)
    for i in range(5):
        y = top_y + rnd.uniform(height * 0.12, height * 0.26) if i < 3 else bottom_y - rnd.uniform(height * 0.12, height * 0.26)
        x0 = left + rnd.uniform(60, width * 0.3)
        x1 = right - rnd.uniform(60, width * 0.35)
        tdraw.line([(x0, y), (x1, y + rnd.uniform(-3, 3))], fill=(*RED_DARK, 45),
                   width=int(rnd.uniform(2, 4)))
    layer = Image.composite(texture, layer, layer.split()[3])

    return layer.rotate(-3.0, resample=Image.BICUBIC, expand=False)


def logo_badge(size: int) -> Image.Image:
    """His real logo if assets/logo.png exists, otherwise a typographic G badge."""
    for candidate in LOGO_CANDIDATES:
        if candidate.exists():
            mark = Image.open(candidate).convert("RGBA")
            mark.thumbnail((size, size), Image.LANCZOS)
            return mark
    badge = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(badge)
    draw.rounded_rectangle([(0, 0), (size - 1, size - 1)], radius=int(size * 0.22), fill=RED)
    font = find_font(int(size * 0.74))
    g = "G"
    box = draw.textbbox((0, 0), g, font=font)
    draw.text(
        ((size - (box[2] - box[0])) / 2 - box[0], (size - (box[3] - box[1])) / 2 - box[1] - int(size * 0.02)),
        g,
        font=font,
        fill=WHITE,
    )
    return badge


def render(out_path, headline: str, kicker: str = "", footer: str = BRAND_LINE,
           width: int = WIDTH, height: int = HEIGHT) -> Path:
    headline = (headline or "").strip().upper()
    if not headline:
        raise SystemExit("brand frame needs a headline")

    canvas = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(canvas)

    # a soft red wash low in the frame keeps the flat black from looking empty
    glow = Image.new("RGBA", (width // 4, height // 4), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.ellipse(
        [(-width * 0.06, height * 0.16), (width * 0.20, height * 0.31)],
        fill=(*RED, 70),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(60)).resize((width, height), Image.BICUBIC)
    canvas = Image.alpha_composite(canvas.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    max_text = width - MARGIN * 2
    font, lines, line_height = fit_headline(draw, headline, max_text)

    block_h = line_height * len(lines)
    top = int(height * 0.42 - block_h / 2)

    # the stroke sits behind the text block, sized to the widest line
    widest = int(max(draw.textlength(line, font=font) for line in lines))
    band_h = block_h + 16
    band_w = min(widest + 46, max_text + 40)
    stroke = brush_stroke(band_w, band_h, seed=abs(hash(headline)) % 10_000)
    band_center_y = top + block_h / 2 - 6
    paste_x = MARGIN - 130
    paste_y = int(band_center_y - stroke.height / 2)
    canvas.paste(stroke, (paste_x, paste_y), stroke)
    draw = ImageDraw.Draw(canvas)

    y = top
    for line in lines:
        draw.text((MARGIN, y), line, font=font, fill=WHITE)
        y += line_height

    # kicker above the block, in a small tracked caps label
    if kicker:
        kick_font = find_font(40)
        label = kicker.strip().upper()
        draw.rectangle([(MARGIN, top - 108), (MARGIN + 44, top - 102)], fill=WHITE)
        draw_tracked(draw, (MARGIN, top - 156), label, kick_font, WHITE, 6)

    # header: G badge + wordmark
    badge = logo_badge(104)
    canvas.paste(badge, (MARGIN, 128), badge)
    draw = ImageDraw.Draw(canvas)
    word_font = find_font(42)
    draw_tracked(draw, (MARGIN + 132, 156), "COACH GADO", word_font, WHITE, 7)

    # footer: red rule, handle, brand line
    rule_y = int(height * 0.80)
    draw.rectangle([(MARGIN, rule_y), (MARGIN + 128, rule_y + 8)], fill=RED)
    handle_font = find_font(46)
    draw_tracked(draw, (MARGIN, rule_y + 46), HANDLE, handle_font, WHITE, 2)
    if footer:
        foot_font = find_font(30)
        draw_tracked(draw, (MARGIN, rule_y + 116), footer.upper(), foot_font, MUTED, 5)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "PNG")
    return out_path


def render_overlay(out_path, headline: str, kicker: str = "", width: int = 1080,
                   height: int = 1920) -> Path:
    """Draw the brand headline as transparent text, to sit on top of real footage.

    The video is built from footage now, so the words go over the clip instead of
    replacing it with a still card. A soft dark scrim keeps the type readable on a
    bright shot, and the block sits in the upper part of the frame so it never
    fights the burned subtitles at the bottom.
    """
    headline = (headline or "").strip().upper()
    if not headline:
        raise SystemExit("brand overlay needs a headline")

    portrait = height > width
    margin = 72 if portrait else 112
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    max_text = width - margin * 2
    font, lines, line_height = fit_headline(draw, headline, max_text, max_lines=3)
    block_h = line_height * len(lines)
    pad_y = 22

    # the kicker sits inside the same scrim as the headline: over a bright shot a
    # small white label above the scrim simply disappears
    kicker = kicker.strip().upper()
    kicker_h = 74 if kicker else 0
    top = int(height * 0.09) if portrait else int(height * 0.10)
    top += kicker_h
    if top - kicker_h - pad_y < 24:
        top = 24 + kicker_h + pad_y

    # a dark pill behind the words, centred at the top: the hook reads as one
    # block and the clip underneath stays visible on both sides
    widest = int(max(draw.textlength(line, font=font) for line in lines))
    pill_w = min(widest + 110, width - margin)
    pill_x = (width - pill_w) // 2
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(scrim).rounded_rectangle(
        [(pill_x, top - kicker_h - pad_y), (pill_x + pill_w, top + block_h + pad_y)],
        radius=40, fill=(0, 0, 0, 190),
    )
    canvas = Image.alpha_composite(canvas, scrim)
    draw = ImageDraw.Draw(canvas)

    y = top
    for line in lines:
        line_w = draw.textlength(line, font=font)
        draw.text(((width - line_w) / 2, y), line, font=font, fill=(*WHITE, 255))
        y += line_height

    if kicker:
        kick_font = find_font(34 if portrait else 38)
        kick_w = tracked_width(draw, kicker, kick_font, 5)
        draw_tracked(draw, ((width - kick_w) / 2, top - 84), kicker, kick_font, (*WHITE, 255), 5)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "PNG")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render a Coach Gado brand frame.")
    parser.add_argument("--headline", required=True)
    parser.add_argument("--kicker", default="")
    parser.add_argument("--footer", default=BRAND_LINE)
    parser.add_argument("--out", default=str(common.OUTPUT_DIR / "brand_frame.png"))
    args = parser.parse_args()
    path = render(args.out, args.headline, args.kicker, args.footer)
    common.log(f"brand frame: {path}")


if __name__ == "__main__":
    main()

def render_cta(out_path, text: str, width: int = 1080, height: int = 1920) -> Path:
    """The end call to action: a red bar, centred, with the line in white caps."""
    text = (text or "").strip().upper()
    if not text:
        raise SystemExit("brand cta needs a line")

    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    font, lines, line_height = fit_headline(draw, text, width - 240, max_lines=2)
    block_h = line_height * len(lines)
    widest = int(max(draw.textlength(line, font=font) for line in lines))
    pad_x, pad_y = 58, 26
    box_w = min(widest + pad_x * 2, width - 80)
    box_h = block_h + pad_y * 2
    left = (width - box_w) // 2
    top = int(height * 0.55)
    draw.rounded_rectangle([(left, top), (left + box_w, top + box_h)], radius=26,
                           fill=(*RED, 240))
    y = top + pad_y
    for line in lines:
        line_w = draw.textlength(line, font=font)
        draw.text(((width - line_w) / 2, y), line, font=font, fill=(*WHITE, 255))
        y += line_height

    # the channel and the handle sit under the bar, so the end card is the whole
    # call to action rather than one line of text
    plate = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(plate).rounded_rectangle(
        [(int(width * 0.14), top + box_h + 24), (int(width * 0.86), top + box_h + 198)],
        radius=24, fill=(0, 0, 0, 205),
    )
    canvas = Image.alpha_composite(canvas, plate)
    draw = ImageDraw.Draw(canvas)

    name_font = find_font(58)
    name = "COACH GADO"
    name_w = tracked_width(draw, name, name_font, 6)
    draw_tracked(draw, ((width - name_w) / 2, top + box_h + 46), name, name_font, (*WHITE, 255), 6)
    handle_font = find_font(44)
    handle_w = tracked_width(draw, HANDLE, handle_font, 4)
    draw_tracked(draw, ((width - handle_w) / 2, top + box_h + 132), HANDLE, handle_font, (*WHITE, 255), 4)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "PNG")
    return out_path

def render_number(out_path, number: str, width: int = 1080, height: int = 1920) -> Path:
    """A red 01/02/03 badge, so a list reads as a list on screen."""
    number = (number or "").strip()
    if not number:
        raise SystemExit("number overlay needs a number")

    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    font = find_font(84)
    box = draw.textbbox((0, 0), number, font=font)
    text_w, text_h = box[2] - box[0], box[3] - box[1]
    pad_x, pad_y = 46, 26
    box_w, box_h = text_w + pad_x * 2, text_h + pad_y * 2
    left = (width - box_w) // 2
    top = int(height * 0.50)
    draw.rounded_rectangle([(left, top), (left + box_w, top + box_h)], radius=22, fill=(*RED, 245))
    draw.text((left + pad_x - box[0], top + pad_y - box[1]), number, font=font, fill=(*WHITE, 255))

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, "PNG")
    return out_path

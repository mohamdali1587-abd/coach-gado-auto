#!/usr/bin/env python3
"""Step 4: cut the clips together and burn in the subtitles.

MoviePy joins the scene clips and adds the voice track; ffmpeg prepares each
clip at the exact canvas size and burns the subtitle file, which gives clean
captions without needing ImageMagick.

Outputs: output/final_16x9.mp4 (1920x1080) and output/final_9x16.mp4 (1080x1920)

Usage:
    python build_video.py                 # both aspect ratios
    python build_video.py --ratio 9x16
    python build_video.py --offline       # placeholder clips if media is missing
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import shutil
import subprocess
from pathlib import Path

import common

CANVAS = {"16x9": (1920, 1080), "9x16": (1080, 1920)}
OUTPUTS = {"16x9": common.VIDEO_16X9, "9x16": common.VIDEO_9X16}
SHOT_SECONDS = float(common.get_env("MAX_SHOT_SECONDS", "1.5"))
FPS = 30
MIN_SCENE_SECONDS = 1.8


@contextlib.contextmanager
def quiet():
    """MoviePy 2.x prints every ffmpeg command and probe result; keep the log readable."""
    with contextlib.redirect_stdout(io.StringIO()):
        yield


def allocate(word_counts: list[int], total_seconds: float, min_seconds: float = MIN_SCENE_SECONDS) -> list[float]:
    """Split the voice duration across scenes by how much each scene says."""
    count = len(word_counts)
    if count == 0:
        return []
    weights = [max(int(c), 1) for c in word_counts]
    total_weight = sum(weights)
    durations = [total_seconds * w / total_weight for w in weights]

    if total_seconds >= count * min_seconds:
        for index, value in enumerate(durations):
            if value < min_seconds:
                deficit = min_seconds - value
                donor = max(range(count), key=lambda k: durations[k])
                if donor != index and durations[donor] - deficit >= min_seconds:
                    durations[donor] -= deficit
                    durations[index] = min_seconds

    difference = total_seconds - sum(durations)
    durations[-1] = max(min_seconds / 2, durations[-1] + difference)
    return [round(value, 3) for value in durations]


def probe_size(path) -> tuple[int, int]:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path),
        ],
        capture_output=True, text=True,
    )
    parts = [p for p in result.stdout.strip().replace(",", "\n").split() if p.isdigit()]
    if len(parts) >= 2:
        return int(parts[0]), int(parts[1])
    return 0, 0


def foreground_box(source_w: int, source_h: int, width: int, height: int,
                   cover: float) -> tuple[int, int]:
    """How much of the canvas the sharp clip should take.

    A landscape clip in a 9:16 frame only fills about a third of the height if it
    is fitted whole, which reads as a small picture floating in a blur. Zooming
    until the clip covers `cover` of the frame height keeps the subject readable
    and still leaves a blurred border instead of a hard crop.
    """
    if not source_w or not source_h:
        return width, height
    fit = min(width / source_w, height / source_h)
    box_w, box_h = source_w * fit, source_h * fit
    if box_h < cover * height:
        box_h = cover * height
        box_w = box_h * source_w / source_h
    if box_w < cover * width:
        box_w = cover * width
        box_h = box_w * source_h / source_w
    box_w = min(width, max(2, int(box_w) // 2 * 2))
    box_h = min(height, max(2, int(box_h) // 2 * 2))
    return box_w, box_h


def normalize_clip(source, target, width: int, height: int, seconds: float,
                   fps: int = FPS, fill: str = "blur", cover: float = 0.5,
                   overlay=None) -> None:
    """Fit the whole frame into the canvas and fill the gaps with a blurred copy.

    Most stock footage is landscape, and cropping it to 9:16 cuts the subject
    out of the shot. Filling keeps the full picture and looks deliberate.
    `fill="crop"` keeps the old cover-and-crop behaviour.
    `overlay` is a transparent PNG drawn on top of the footage, so the brand
    headline sits on the real clip instead of replacing it with a still.
    """
    if fill == "crop":
        graph = (
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
            f"crop={width}:{height},setsar=1,fps={fps}[base]"
        )
    else:
        source_w, source_h = probe_size(source)
        box_w, box_h = foreground_box(source_w, source_h, width, height, cover)
        graph = (
            "[0:v]split=2[bg][fg];"
            f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
            f"crop={width}:{height},gblur=sigma=32,eq=brightness=-0.10[back];"
            f"[fg]scale={box_w}:{box_h}:force_original_aspect_ratio=increase:force_divisible_by=2,"
            f"crop={box_w}:{box_h}[front];"
            f"[back][front]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={fps}[base]"
        )
    if overlay:
        # the hook arrives at 0.2s and slides the last 40px, so the first second
        # is not one frozen frame
        graph += (";[base][1:v]overlay=x=0:y='if(lt(t,0.2),-60,if(lt(t,0.45),-60+60*(t-0.2)/0.25,0))'"
                  ":enable='gte(t,0.2)'[out]")
    else:
        graph = graph.replace("[base]", "[out]")
    common.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", "-1", "-i", str(source),
            *(["-i", str(overlay)] if overlay else []),
            "-t", f"{max(seconds, 0.5):.3f}",
            "-filter_complex", graph, "-map", "[out]",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", str(target),
        ]
    )


CAPTION_FONT = 60          # pixels, in the subtitle script's own pixel space
# bottom edge of the caption block, as a share of the height. Portrait keeps the
# captions under the CTA bar, which owns the middle of the frame; landscape puts
# them above the end card, which owns the bottom half there.
CAPTION_BOTTOM = {"portrait": 0.885, "landscape": 0.53}
CAPTION_LINE_HEIGHT = 1.28  # line spacing, in multiples of the font size


def caption_geometry(width: int, height: int, cta_top: int | None = None,
                     top_limit: int | None = None, lines: int = 2) -> dict:
    """Where the burned captions sit, in real pixels.

    The numbers live in the subtitle script's own pixel space, so the script is
    written with PlayResX/PlayResY set to the canvas and no force_style: what the
    style says is what lands on screen. The band is placed against the brand
    overlays that are actually on this canvas: under the end card in portrait,
    above it in landscape, and never on top of a headline.
    """
    portrait = height > width
    if portrait:
        bottom = int(round(height * CAPTION_BOTTOM["portrait"]))
        sizes = (CAPTION_FONT,)
    else:
        bottom = (cta_top - 6) if cta_top else (height - 40)
        sizes = (46, 42, 38, 34, 30)
    font, top = sizes[-1], bottom
    for size in sizes:
        candidate = bottom - int(size * CAPTION_LINE_HEIGHT * lines)
        if top_limit is None or candidate >= top_limit + 6:
            font, top = size, candidate
            break
    return {"font": font, "margin_v": height - bottom, "top": top, "bottom": bottom,
            "outline": 14 if portrait else 11, "margin_x": 60}


def overlay_limits(overlay_dir, scenes: list, width: int, height: int) -> tuple[int | None, int]:
    """The end card's top edge and the lowest edge of every other brand overlay."""
    cta_top, lowest = None, 0
    for index, scene in enumerate(scenes, start=1):
        png = Path(overlay_dir) / f"frame_{index:02d}_{width}x{height}.png"
        if not png.exists():
            continue
        extent = overlay_extent(png)
        if not extent:
            continue
        top, bottom = extent
        overlay = scene.get("overlay") if isinstance(scene.get("overlay"), dict) else {}
        if overlay.get("cta"):
            cta_top = top if cta_top is None else min(cta_top, top)
        else:
            lowest = max(lowest, bottom)
    return cta_top, lowest


def _ass_time(stamp: str) -> str:
    stamp = stamp.strip().replace(",", ".")
    hours, minutes, seconds = stamp.split(":")
    return f"{int(hours)}:{int(minutes):02d}:{float(seconds):05.2f}"


def write_ass(srt_path, ass_path, width: int, height: int, geo: dict) -> int:
    """Turn the voice-track SRT into an ASS script pinned to the canvas pixels."""
    text = Path(srt_path).read_text(encoding="utf-8")
    events = []
    for block in text.split("\n\n"):
        lines = [line for line in block.strip().splitlines() if line.strip()]
        times = next((line for line in lines if "-->" in line), None)
        if not times:
            continue
        body = [line for line in lines if "-->" not in line and not line.strip().isdigit()]
        if not body:
            continue
        start, _, finish = times.partition("-->")
        events.append((_ass_time(start), _ass_time(finish), "\\N".join(body)))
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,DejaVu Sans,{geo['font']},&H00FFFFFF,&H000000FF,&H00000000,"
        f"&H99000000,-1,0,0,0,100,100,0,0,3,{geo['outline']},0,2,"
        f"{geo['margin_x']},{geo['margin_x']},{geo['margin_v']},1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    rows = "".join(
        f"Dialogue: 0,{start},{finish},Default,,0,0,0,,{body}\n" for start, finish, body in events
    )
    Path(ass_path).write_text(header + rows, encoding="utf-8")
    return len(events)


def overlay_extent(png_path) -> tuple[int, int] | None:
    """The rows an overlay actually paints, so a caption band can be checked against it."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(png_path) as image:
            width, height = image.size
            alpha = list(image.convert("RGBA").split()[-1].getdata())
    except OSError:
        return None
    rows = [y for y in range(height) if max(alpha[y * width:(y + 1) * width]) > 10]
    if not rows:
        return None
    return rows[0], rows[-1]


def check_captions_clear(overlay_dir, width: int, height: int, geo: dict) -> None:
    """Fail the build if any brand overlay sits on top of the caption band."""
    for png in sorted(Path(overlay_dir).glob(f"frame_*_{width}x{height}.png")):
        extent = overlay_extent(png)
        if not extent:
            continue
        top, bottom = extent
        if bottom > geo["top"] and top < geo["bottom"]:
            raise SystemExit(
                f"{png.name} covers the caption band (overlay rows {top}-{bottom}, "
                f"captions {geo['top']}-{geo['bottom']}): move one of them before rendering"
            )


def check_no_repeat_clips(manifest_path) -> None:
    """The same stock clip must never appear twice in one video."""
    data = common.load_json(manifest_path, default=None) or {}
    seen: dict = {}
    for clip in data.get("clips") or []:
        for key in ("pixabay_id", "extra_pixabay_id"):
            clip_id = clip.get(key)
            if clip_id in (None, ""):
                continue
            if clip_id in seen:
                raise SystemExit(
                    f"clip {clip_id} is used twice (scenes {seen[clip_id]} and {clip['scene']})"
                )
            seen[clip_id] = clip["scene"]


def check_single_cta(script: dict) -> None:
    """The end card appears once, or not at all."""
    cta_scenes = [
        index for index, scene in enumerate(script.get("scenes") or [], start=1)
        if isinstance(scene.get("overlay"), dict) and scene["overlay"].get("cta")
    ]
    if len(cta_scenes) > 1:
        raise SystemExit(f"the CTA bar is drawn in scenes {cta_scenes}; it may appear only once")


def burn_subtitles(source, srt, target, width: int, height: int, crf: int = 21, geo: dict | None = None) -> None:
    geo = geo or caption_geometry(width, height)
    ass_path = srt.with_suffix(".ass")
    cues = write_ass(srt, ass_path, width, height, geo)
    common.log(f"captions: {cues} cues in {ass_path.name}, rows {geo['top']}-{geo['bottom']}")
    subtitle_filter = f"ass={ass_path.name}"
    watermark = common.ASSETS_DIR / "watermark.png"
    if watermark.exists():
        graph = f"[0:v]{subtitle_filter}[base];[base][1:v]overlay=W-w-40:H-h-40[out]"
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(source.name), "-i", str(watermark.resolve()),
            "-filter_complex", graph,
            "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(target.name),
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(source.name), "-vf", subtitle_filter,
            "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(target.name),
        ]
    common.run(cmd, cwd=str(source.parent))


def _srt_seconds(stamp: str) -> float:
    stamp = stamp.strip().replace(",", ".")
    hours, minutes, seconds = stamp.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def durations_from_srt(srt_path, word_counts: list[int], total_seconds: float):
    """Cut each scene where its own words start in the voice track.

    The word counts only decide how many words belong to each scene; the times
    come from the subtitles, so a clip changes on the line it illustrates
    instead of a moment before or after it.
    """
    try:
        text = Path(srt_path).read_text(encoding="utf-8")
    except OSError:
        return None
    cues = []
    for block in text.split("\n\n"):
        lines = [line for line in block.strip().splitlines() if line.strip()]
        times = next((line for line in lines if "-->" in line), None)
        if not times:
            continue
        body = " ".join(line for line in lines if "-->" not in line and not line.strip().isdigit())
        body = re.sub(r"\{\\[^}]*\}", "", body)
        start, _, end = times.partition(" --> ")
        cues.append((_srt_seconds(start), _srt_seconds(end), len(body.split())))
    if not cues:
        return None
    # spread each cue's words evenly across its own span, so a scene can start on
    # the exact word it speaks instead of at the end of a three-word caption
    words: list[tuple[float, float]] = []
    for cue_start, cue_end, count in cues:
        if count <= 0:
            continue
        step = (cue_end - cue_start) / count
        for n in range(count):
            words.append((cue_start + n * step, cue_start + (n + 1) * step))
    durations, cursor = [], 0
    for budget in word_counts:
        if cursor >= len(words):
            durations.append(0.6)
            continue
        start = words[cursor][0]
        cursor = min(cursor + budget, len(words))
        end = words[cursor - 1][1] if cursor else start
        durations.append(max(0.6, end - start))
    total = sum(durations)
    if total > 0:
        durations = [d * (total_seconds / total) for d in durations]
    if durations:
        durations[-1] = max(0.6, total_seconds - sum(durations[:-1]))
    return durations


def build_ratio(script: dict, ratio: str, args) -> dict:
    from moviepy import AudioFileClip, VideoFileClip, concatenate_videoclips

    width, height = CANVAS[ratio]
    if not common.VOICE_PATH.exists():
        raise SystemExit("output/voice.mp3 is missing. Run tts.py first.")
    audio_seconds = common.media_duration(common.VOICE_PATH)
    scenes = script["scenes"]
    word_counts = [common.word_count(s["narration"]) for s in scenes]
    durations = durations_from_srt(common.SUBS_PATH, word_counts, audio_seconds)
    if durations is None:
        durations = allocate(word_counts, audio_seconds)
    else:
        common.log("scene cuts taken from the voice track, not from word counts")

    check_single_cta(script)
    manifest_path = common.MEDIA_DIR / "manifest.json"
    if manifest_path.exists():
        check_no_repeat_clips(manifest_path)
    cta_top, top_limit = overlay_limits(common.OVERLAY_DIR, script.get("scenes") or [], width, height)
    geo = caption_geometry(width, height, cta_top=cta_top, top_limit=top_limit)
    check_captions_clear(common.OVERLAY_DIR, width, height, geo)

    work = common.OUTPUT_DIR / f"work_{ratio}"
    work.mkdir(parents=True, exist_ok=True)
    # the subtitle filter resolves paths from the working directory, so keep a copy beside the clips
    local_srt = work / common.SUBS_PATH.name
    shutil.copyfile(common.SUBS_PATH, local_srt)
    clips_paths = []
    headline_drawn = False
    for index, (scene, seconds) in enumerate(zip(scenes, durations), start=1):
        source = common.MEDIA_DIR / f"scene_{index:02d}.mp4"
        if not source.exists():
            if not args.offline:
                raise SystemExit(f"missing media clip {source.name}. Run fetch_media.py first.")
            common.log(f"scene {index}: no clip, writing a placeholder")
            source.parent.mkdir(parents=True, exist_ok=True)
            common.run(
                [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"color=c=0x101014:s={width}x{height}:r={FPS}:d={seconds:.2f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(source),
                ]
            )
        overlay = common.OVERLAY_DIR / f"frame_{index:02d}_{width}x{height}.png"
        kind = ""
        scene_overlay = scene.get("overlay") if isinstance(scene.get("overlay"), dict) else {}
        if scene_overlay.get("cta"):
            kind = "cta"
        elif scene_overlay.get("number"):
            kind = "number"
        elif overlay.exists():
            kind = "headline"
        if not overlay.exists() or (kind == "headline" and headline_drawn):
            # one headline pill per video: a second one reads as the same hook twice
            overlay = None
        # a new shot every ~1.5s: the same vetted clip, read from a different part
        # of itself, so the scene changes on screen without new footage
        # one shot per clip: the spare clip of the same line carries the second
        # shot, so no footage is ever shown twice in the video
        pieces = [source]
        spare = source.with_name(f"{source.stem}_b{source.suffix}")
        if spare.exists() and spare.stat().st_size > 20_000 and seconds >= 3.0:
            pieces.append(spare)
        shot_len = seconds / len(pieces)
        for shot, piece in enumerate(pieces):
            target = work / f"norm_{index:02d}_{shot}.mp4"
            normalize_clip(piece, target, width, height, shot_len, args.fps, args.fill,
                           args.fill_cover, overlay=overlay if shot == 0 else None)
            if overlay and shot == 0 and kind == "headline":
                headline_drawn = True
            clips_paths.append(target)
        common.log(f"scene {index}: {seconds:.2f}s in {len(pieces)} shot(s) from {source.name}"
                   + (" with headline overlay" if overlay else ""))

    with quiet():
        movie_clips = [VideoFileClip(str(path)) for path in clips_paths]
        joined = concatenate_videoclips(movie_clips, method="chain")
        audio = AudioFileClip(str(common.VOICE_PATH))
        joined = joined.with_duration(min(audio.duration, joined.duration))
        joined = joined.with_audio(audio.subclipped(0, joined.duration))

        silent = work / "joined.mp4"
        joined.write_videofile(
            str(silent), fps=args.fps, codec="libx264", audio_codec="aac",
            preset="veryfast", threads=4, logger=None,
        )
        for clip in movie_clips:
            clip.close()
        audio.close()
        joined.close()

    final = OUTPUTS[ratio]
    burned = work / final.name
    burn_subtitles(silent, local_srt, burned, width, height, args.crf, geo=geo)
    shutil.move(str(burned), str(final))
    shutil.rmtree(work, ignore_errors=True)
    size_mb = final.stat().st_size / (1024 * 1024)
    common.log(f"{ratio}: {final.name} ({size_mb:.1f} MB, {common.media_duration(final):.1f}s)")
    result = {
        "ratio": ratio,
        "file": str(final),
        "seconds": round(common.media_duration(final), 2),
        "size_mb": round(size_mb, 2),
        "resolution": f"{width}x{height}",
    }
    if size_mb > args.share_max_mb:
        share = make_share_copy(final, args.share_max_mb)
        if share:
            result["share_file"] = str(share)
            result["share_mb"] = round(share.stat().st_size / (1024 * 1024), 2)
    return result


def make_share_copy(video, max_mb: float):
    """Smaller copy for messaging apps, made only when the main file is too big."""
    target = video.with_name(f"{video.stem}_share{video.suffix}")
    crf = 30
    for _ in range(4):
        common.run(
            [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(video), "-vf", "scale=-2:1280",
                "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
                "-movflags", "+faststart", str(target),
            ]
        )
        size_mb = target.stat().st_size / (1024 * 1024)
        if size_mb <= max_mb:
            common.log(f"share copy: {target.name} ({size_mb:.1f} MB, crf {crf})")
            return target
        crf += 3
    common.warn(f"share copy still {size_mb:.1f} MB at crf {crf - 3}")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the final videos.")
    parser.add_argument("--script", default=str(common.SCRIPT_PATH))
    parser.add_argument("--ratio", default="both", choices=["both", "16x9", "9x16"])
    parser.add_argument("--fps", type=int, default=FPS)
    parser.add_argument("--crf", type=int, default=21)
    parser.add_argument("--fill", default=common.get_env("FILL_MODE", "blur"),
                        choices=["blur", "crop"],
                        help="blur keeps the whole frame and fills the edges; crop cuts to the canvas")
    parser.add_argument("--fill-cover", type=float, default=float(common.get_env("FILL_COVER", "0.8")),
                        help="how much of the frame height the sharp clip covers in blur mode (0-1)")
    parser.add_argument("--share-max-mb", type=float, default=float(common.get_env("SHARE_MAX_MB", "15")),
                        help="also write a compressed copy when the video is bigger than this")
    parser.add_argument("--offline", action="store_true", help="placeholders allowed, no media needed")
    args = parser.parse_args()

    script = common.load_json(args.script)
    if not script:
        raise SystemExit(f"{args.script} not found. Run generate_script.py first.")

    ratios = ["16x9", "9x16"] if args.ratio == "both" else [args.ratio]
    results = [build_ratio(script, ratio, args) for ratio in ratios]
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()

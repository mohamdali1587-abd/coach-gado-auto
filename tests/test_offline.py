"""Fast tests that need no API keys and no network.

Run with:  python -m unittest discover -s tests -t . -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build_video
import common
import generate_script
import thumbnail
import tts
import upload


class CommonTests(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(common.slugify("3 Home Workout Mistakes!"), "3-home-workout-mistakes")
        self.assertEqual(common.slugify("   "), "video")
        self.assertLessEqual(len(common.slugify("a " * 100)), 60)

    def test_medical_flags_catches_claims(self):
        self.assertTrue(common.medical_flags("This routine cures belly fat"))
        self.assertTrue(common.medical_flags("Lose 5 kg in 7 days"))
        self.assertTrue(common.medical_flags("A guaranteed result"))
        self.assertTrue(common.medical_flags("detox your body"))

    def test_medical_flags_allows_normal_copy(self):
        self.assertEqual(
            common.medical_flags(
                "Two strength sessions a week. Track your waist and a weekly photo.",
                "Stop if anything hurts and check with a doctor if you have an injury.",
            ),
            [],
        )

    def test_similarity(self):
        self.assertGreater(common.similarity("home workout mistakes", "mistakes at home workout"), 0.5)
        self.assertLess(common.similarity("home workout mistakes", "protein on a budget"), 0.2)

    def test_word_count(self):
        self.assertEqual(common.word_count("one two three"), 3)
        self.assertEqual(common.word_count(""), 0)


class ScriptTests(unittest.TestCase):
    def test_sample_script_is_valid_and_clean(self):
        template = generate_script.pick_template({"templates": []}, "mistakes")
        script = generate_script.sample_script(template)
        self.assertGreaterEqual(len(script["scenes"]), generate_script.MIN_SCENES)
        self.assertIn("not medical advice", script["description"].lower())
        self.assertEqual(generate_script.content_flags(script), [])
        self.assertLessEqual(len(script["title"]), 95)
        self.assertGreaterEqual(common.word_count(script["narration"]), 100)

    def test_normalize_rejects_short_script(self):
        with self.assertRaises(ValueError):
            generate_script.normalize_script({"title": "x", "scenes": [{"narration": "one"}]})

    def test_normalize_adds_disclaimer_and_defaults(self):
        raw = {
            "title": "A" * 120,
            "scenes": [
                {"narration": f"Line {i} about training at home with no equipment at all."}
                for i in range(4)
            ],
        }
        script = generate_script.normalize_script(raw)
        self.assertLessEqual(len(script["title"]), 95)
        self.assertIn("not medical advice", script["description"].lower())
        self.assertTrue(script["hashtags"][0].startswith("#"))
        self.assertEqual(script["scenes"][0]["visual"], "home workout bodyweight")

    def test_pick_template_unknown(self):
        with self.assertRaises(SystemExit):
            generate_script.pick_template({"templates": []}, "does-not-exist")


class SubtitleTests(unittest.TestCase):
    def test_build_srt(self):
        words = [{"start": i * 0.4, "dur": 0.35, "text": f"word{i}"} for i in range(20)]
        srt = tts.build_srt(words)
        self.assertIn("-->", srt)
        self.assertTrue(srt.startswith("1\n00:00:00,000"))
        for cue in srt.strip().split("\n\n"):
            self.assertLessEqual(len(cue.splitlines()[2].split()), tts.MAX_WORDS)

    def test_build_srt_empty(self):
        self.assertEqual(tts.build_srt([]), "")

    def test_script_text_joins_scenes(self):
        text = tts.script_text({"scenes": [{"narration": "First line"}, {"narration": "Second line."}]})
        self.assertEqual(text, "First line. Second line.")


class VideoTests(unittest.TestCase):
    def test_allocate_sums_to_total(self):
        durations = build_video.allocate([20, 30, 25, 40], 60.0)
        self.assertEqual(len(durations), 4)
        self.assertAlmostEqual(sum(durations), 60.0, places=1)
        self.assertTrue(all(d >= build_video.MIN_SCENE_SECONDS for d in durations))

    def test_allocate_handles_short_audio(self):
        durations = build_video.allocate([10, 10, 10], 3.0)
        self.assertAlmostEqual(sum(durations), 3.0, places=1)

    def test_allocate_empty(self):
        self.assertEqual(build_video.allocate([], 30.0), [])

    def test_subtitle_style_scales_with_the_canvas(self):
        def pixel_size(style: str, height: int) -> float:
            # libass measures text against a 288-unit reference height
            return int(style.split("FontSize=")[1].split(",")[0]) * height / 288

        portrait = pixel_size(build_video.subtitle_style(1080, 1920), 1920)
        landscape = pixel_size(build_video.subtitle_style(1920, 1080), 1080)
        self.assertGreater(portrait, landscape)
        self.assertGreater(portrait, 40)
        self.assertLess(portrait, 90)


class MediaTests(unittest.TestCase):
    def test_pick_best_file_prefers_big_enough(self):
        import fetch_media

        files = [
            {"link": "small", "width": 640, "height": 360},
            {"link": "hd", "width": 1920, "height": 1080},
            {"link": "4k", "width": 3840, "height": 2160},
        ]
        self.assertEqual(fetch_media.pick_best_file(files, want_portrait=False)["link"], "hd")

    def test_pick_best_file_portrait(self):
        import fetch_media

        files = [
            {"link": "land", "width": 1920, "height": 1080},
            {"link": "port", "width": 1080, "height": 1920},
        ]
        self.assertEqual(fetch_media.pick_best_file(files, want_portrait=True)["link"], "port")

    def test_pick_best_file_empty(self):
        import fetch_media

        self.assertIsNone(fetch_media.pick_best_file([], want_portrait=True))


class ThumbnailTests(unittest.TestCase):
    def test_wrap_text_respects_width(self):
        from PIL import Image, ImageDraw

        draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        font = thumbnail.find_font(60)
        lines = thumbnail.wrap_text(draw, "THREE HOME WORKOUT MISTAKES THAT KEEP YOU STUCK", font, 600)
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertLessEqual(draw.textlength(line, font=font), 620)

    def test_fit_text_shrinks_for_long_text(self):
        from PIL import Image, ImageDraw

        draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        font, lines = thumbnail.fit_text(draw, "A " * 60, 800, 340)
        self.assertLessEqual(len(lines), 3)


class UploadTests(unittest.TestCase):
    def test_body_defaults_to_private_and_adds_hashtags(self):
        script = {
            "title": "T" * 140,
            "description": "Body text without a disclaimer.",
            "tags": [f"tag{i}" for i in range(20)],
            "hashtags": ["#homeworkout", "#fatloss"],
        }
        body = upload.build_body(script, "private", "26", None)
        self.assertEqual(body["status"]["privacyStatus"], "private")
        self.assertLessEqual(len(body["snippet"]["title"]), 100)
        self.assertIn("#homeworkout", body["snippet"]["description"])
        self.assertEqual(len(body["snippet"]["tags"]), 15)

    def test_publish_at_forces_private(self):
        script = {"title": "x", "description": "y", "tags": [], "hashtags": []}
        body = upload.build_body(script, "public", "26", "2027-01-01T10:00:00Z")
        self.assertEqual(body["status"]["privacyStatus"], "private")
        self.assertEqual(body["status"]["publishAt"], "2027-01-01T10:00:00Z")


if __name__ == "__main__":
    unittest.main()

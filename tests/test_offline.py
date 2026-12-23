"""Fast tests that need no API keys and no network.

Run with:  python -m unittest discover -s tests -t . -v
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import brand_frames
import build_video
import common
import fetch_media
import generate_script
import pipeline
import thumbnail
import tts
import upload
import vet_library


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

    def test_script_file_keeps_the_wording(self):
        script = generate_script.load_script_file("scripts/queue/coach-gado-001.json")
        clean = generate_script.normalize_script(script)
        self.assertEqual(len(clean["scenes"]), 5)
        self.assertEqual(
            clean["scenes"][0]["narration"],
            "Your training is consistent, your food is clean, and the scale hasn't moved in three weeks.",
        )
        self.assertIn("not medical advice", clean["description"].lower())
        self.assertFalse(generate_script.content_flags(clean))

    def test_plain_text_script_is_parsed(self):
        text = """Title: Why your fat loss stalls at home
Scene 1: Your training is consistent.
Visual: bathroom scale
Scene 2: That is a measurement problem.
Visual: walking outdoors
"""
        parsed = generate_script.parse_script_text(text)
        self.assertEqual(parsed["title"], "Why your fat loss stalls at home")
        self.assertEqual(len(parsed["scenes"]), 2)
        self.assertEqual(parsed["scenes"][0]["narration"], "Your training is consistent.")
        self.assertEqual(parsed["scenes"][1]["visual"], "walking outdoors")

    def test_missing_script_file_is_a_clear_error(self):
        with self.assertRaises(SystemExit):
            generate_script.load_script_file("scripts/does-not-exist.json")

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


class FillModeTests(unittest.TestCase):
    def test_normalize_clip_builds_a_blurred_fill_graph(self):
        from unittest import mock

        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)

        with mock.patch.object(build_video.common, "run", side_effect=fake_run), \
                mock.patch.object(build_video, "probe_size", return_value=(1920, 1080)):
            build_video.normalize_clip("in.mp4", "out.mp4", 1080, 1920, 4.0, 30, "blur", 0.5)
        graph = calls[0][calls[0].index("-filter_complex") + 1]
        self.assertIn("gblur", graph)
        self.assertIn("overlay=(W-w)/2:(H-h)/2", graph)
        # a landscape clip covers half the frame height instead of a third
        self.assertIn("crop=1080:960", graph)

    def test_foreground_box_keeps_a_landscape_clip_big(self):
        box_w, box_h = build_video.foreground_box(1920, 1080, 1080, 1920, 0.5)
        self.assertEqual(box_w, 1080)
        self.assertEqual(box_h, 960)

    def test_foreground_box_leaves_a_matching_clip_full_bleed(self):
        self.assertEqual(build_video.foreground_box(1080, 1920, 1080, 1920, 0.5), (1080, 1920))
        self.assertEqual(build_video.foreground_box(1920, 1080, 1920, 1080, 0.5), (1920, 1080))

    def test_normalize_clip_crop_mode_still_available(self):
        from unittest import mock

        calls = []
        with mock.patch.object(build_video.common, "run", side_effect=lambda c, **k: calls.append(c)):
            build_video.normalize_clip("in.mp4", "out.mp4", 1080, 1920, 4.0, 30, "crop")
        graph = calls[0][calls[0].index("-filter_complex") + 1]
        self.assertNotIn("gblur", graph)
        self.assertIn("crop=1080:1920", graph)


class LanguageTests(unittest.TestCase):
    def test_every_voice_preset_matches_a_language(self):
        self.assertIn("en", tts.LANGUAGE_VOICES)
        self.assertIn("ar", tts.LANGUAGE_VOICES)
        self.assertTrue(tts.LANGUAGE_VOICES["ar"].startswith("ar-EG"))

    def test_generate_script_has_a_name_for_every_language(self):
        for code in tts.LANGUAGE_VOICES:
            self.assertIn(code, generate_script.LANGUAGE_NAMES)


class MediaTests(unittest.TestCase):
    SAMPLE_HIT = {
        "id": 125,
        "pageURL": "https://pixabay.com/videos/id-125/",
        "tags": "flowers, yellow",
        "duration": 12,
        "user": "Coverr-Free-Footage",
        "videos": {
            "large": {"url": "https://cdn.pixabay.com/video/large.mp4", "width": 1920, "height": 1080, "size": 6615235},
            "medium": {"url": "https://cdn.pixabay.com/video/medium.mp4", "width": 1280, "height": 720, "size": 3562083},
            "small": {"url": "https://cdn.pixabay.com/video/small.mp4", "width": 640, "height": 360, "size": 1030736},
            "tiny": {"url": "https://cdn.pixabay.com/video/tiny.mp4", "width": 480, "height": 270, "size": 426799},
        },
    }
    PORTRAIT_HIT = {
        "id": 999,
        "pageURL": "https://pixabay.com/videos/id-999/",
        "user": "someone",
        "videos": {
            "large": {"url": "https://cdn.pixabay.com/video/portrait.mp4", "width": 1080, "height": 1920, "size": 5000000},
        },
    }

    def test_hit_files_flattens_every_quality(self):
        files = fetch_media.hit_files(self.SAMPLE_HIT)
        self.assertEqual([f["quality"] for f in files], ["large", "medium", "small", "tiny"])
        self.assertEqual(files[0]["width"], 1920)

    def test_hit_files_handles_missing_videos(self):
        self.assertEqual(fetch_media.hit_files({"id": 1}), [])

    def test_pick_best_file_takes_smallest_big_enough(self):
        best = fetch_media.pick_best_file(fetch_media.hit_files(self.SAMPLE_HIT), want_portrait=False)
        self.assertEqual(best["quality"], "large")

    def test_pick_best_file_portrait(self):
        best = fetch_media.pick_best_file(fetch_media.hit_files(self.PORTRAIT_HIT), want_portrait=True)
        self.assertEqual(best["height"], 1920)
        # a landscape clip is still usable as a fallback for a 9:16 build
        self.assertIsNotNone(fetch_media.pick_best_file(fetch_media.hit_files(self.SAMPLE_HIT), want_portrait=True))

    def test_pick_best_file_empty(self):
        self.assertIsNone(fetch_media.pick_best_file([], want_portrait=True))

    def test_rank_hits_prefers_vertical_for_portrait(self):
        ranked = fetch_media.rank_hits([self.SAMPLE_HIT, self.PORTRAIT_HIT], want_portrait=True)
        self.assertEqual(ranked[0]["id"], self.PORTRAIT_HIT["id"])
        self.assertEqual(len(ranked), 2)

    def test_keywords_drop_filler_and_people_words(self):
        words = fetch_media.keywords("tired person sitting on an exercise mat")
        self.assertNotIn("person", words)
        self.assertNotIn("sitting", words)
        self.assertIn("tired", words)
        self.assertIn("workout", words)

    def test_build_queries_prefers_short_terms(self):
        queries = fetch_media.build_queries("woman stretching after calm workout")
        # the subject word comes first, then the two-word phrase
        self.assertEqual(queries[0], "workout")
        self.assertIn("stretching workout", queries)
        self.assertTrue(all(len(q.split()) <= 3 for q in queries))
        # a scene never falls back to a generic query: that is how a lake ends up
        # in a video about squats
        self.assertNotIn(fetch_media.FALLBACK_QUERY, queries)

    def test_build_queries_falls_back_when_visual_is_empty(self):
        self.assertEqual(fetch_media.build_queries(""), [fetch_media.FALLBACK_QUERY])
        self.assertEqual(fetch_media.build_queries("a person"), [fetch_media.FALLBACK_QUERY])

    def test_animated_clips_are_rejected(self):
        skeleton = {"type": "animation", "tags": "plank, workout", "pageURL": "https://pixabay.com/videos/id-9/"}
        self.assertTrue(fetch_media.is_blocked(skeleton))
        self.assertEqual(fetch_media.relevance(skeleton, "plank workout"), 0.0)
        film = {"type": "film", "tags": "plank, workout", "pageURL": "https://pixabay.com/videos/id-10/"}
        self.assertFalse(fetch_media.is_blocked(film))
        self.assertGreaterEqual(fetch_media.relevance(film, "plank workout"), fetch_media.DEFAULT_MIN_RELEVANCE)

    def test_verify_frame_reads_the_verdict(self):
        from unittest import mock
        from pathlib import Path as _Path
        import tempfile

        captured = {}

        class FakeResponse:
            status_code = 200
            text = ""

            def json(self_inner):
                return {"candidates": [{"content": {"parts": [{"text":
                        '{"match": true, "shows": "woman squatting", "why": "a squat"}'}]}}]}

        def fake_post(url, params=None, json=None, timeout=None, **kwargs):
            captured["url"] = url
            captured["json"] = json
            return FakeResponse()

        with tempfile.TemporaryDirectory() as folder:
            image = _Path(folder) / "frame.jpg"
            image.write_bytes(b"\xff\xd8\xff")
            with mock.patch.object(fetch_media.requests, "post", side_effect=fake_post):
                verdict = fetch_media.verify_frame(image, "bodyweight squat", "do squats", "KEY")
        self.assertTrue(verdict["match"])
        self.assertEqual(verdict["shows"], "woman squatting")
        self.assertIn(fetch_media.VERIFY_MODELS[0], captured["url"])
        # only the stock frame goes out, never anything of the user's
        self.assertEqual(captured["json"]["contents"][0]["parts"][1]["inline_data"]["mime_type"], "image/jpeg")

    def test_fetch_media_writes_the_script_it_drops_scenes_from(self):
        # dropping a scene rewrites script.json, which needs pathlib.Path
        source = (Path(__file__).resolve().parents[1] / "fetch_media.py").read_text()
        self.assertIn("from pathlib import Path", source)

    def test_check_clip_treats_a_busy_model_as_unverified(self):
        from unittest import mock

        with mock.patch.object(fetch_media, "verify_frame", side_effect=RuntimeError("Gemini HTTP 503")), \
                mock.patch.object(fetch_media.time, "sleep"):
            verdict = fetch_media.check_clip("clip.mp4", "frame.jpg", "squat", "line", "KEY")
        self.assertFalse(verdict["match"])
        self.assertTrue(verdict.get("unverified"))
        self.assertIn("503", verdict["why"])

    def test_search_asks_for_real_footage_only(self):
        from unittest import mock

        captured = {}

        class FakeResponse:
            status_code = 200
            text = ""

            def json(self_inner):
                return {"totalHits": 0, "hits": []}

        def fake_get(url, params=None, timeout=None, **kwargs):
            captured["params"] = params
            return FakeResponse()

        with mock.patch.object(fetch_media.requests, "get", side_effect=fake_get):
            fetch_media.search("squat", "KEY123")
        self.assertEqual(captured["params"]["video_type"], "film")

    def test_relevance_needs_the_clip_title_to_match(self):
        mushroom = {
            "tags": "walking, outdoors, forest, nature",
            "pageURL": "https://pixabay.com/videos/mushroom-forest-nature-777/",
        }
        self.assertEqual(fetch_media.relevance(mushroom, "walking outdoors"), 0.0)
        walker = {
            "tags": "walking, outdoors, park",
            "pageURL": "https://pixabay.com/videos/woman-walking-outdoors-778/",
        }
        self.assertGreaterEqual(fetch_media.relevance(walker, "walking outdoors"),
                                fetch_media.DEFAULT_MIN_RELEVANCE)

    def test_cartoon_clips_are_rejected(self):
        rabbit = {
            "tags": "workout, gym, dumbbell",
            "pageURL": "https://pixabay.com/videos/cartoon-rabbit-gym-555/",
        }
        self.assertEqual(fetch_media.relevance(rabbit, "workout home"), 0.0)

    def test_relevance_uses_the_clip_tags(self):
        workout = {"tags": "gym, workout, squat, fitness", "pageURL": "https://pixabay.com/videos/id-1/"}
        lake = {"tags": "lake, mountains, nature", "pageURL": "https://pixabay.com/videos/id-2/"}
        self.assertEqual(fetch_media.relevance(workout, "squat workout"), 1.0)
        self.assertEqual(fetch_media.relevance(lake, "squat workout"), 0.0)
        self.assertLess(fetch_media.relevance(lake, "squat workout"), fetch_media.DEFAULT_MIN_RELEVANCE)

    def test_rank_hits_keeps_order_for_landscape(self):
        ranked = fetch_media.rank_hits([self.SAMPLE_HIT, self.PORTRAIT_HIT], want_portrait=False)
        self.assertEqual(ranked[0]["id"], self.SAMPLE_HIT["id"])

    def test_search_sends_key_and_parses_hits(self):
        from unittest import mock

        captured = {}

        class FakeResponse:
            status_code = 200
            text = ""

            def json(self_inner):
                return {"totalHits": 1, "hits": [MediaTests.SAMPLE_HIT]}

        def fake_get(url, params=None, timeout=None, **kwargs):
            captured["url"] = url
            captured["params"] = params
            return FakeResponse()

        with mock.patch.object(fetch_media.requests, "get", side_effect=fake_get):
            hits = fetch_media.search("home workout", "KEY123")

        self.assertEqual(captured["url"], "https://pixabay.com/api/videos/")
        self.assertEqual(captured["params"]["key"], "KEY123")
        self.assertEqual(captured["params"]["q"], "home workout")
        self.assertEqual(captured["params"]["safesearch"], "true")
        self.assertEqual(captured["params"]["per_page"], fetch_media.PER_PAGE)
        self.assertEqual(len(hits), 1)

    def test_search_rejects_bad_key(self):
        from unittest import mock

        class FakeResponse:
            status_code = 400
            text = "Invalid or missing API key"

            def json(self_inner):
                return {}

        with mock.patch.object(fetch_media.requests, "get", return_value=FakeResponse()):
            with self.assertRaises(SystemExit):
                fetch_media.search("x", "bad")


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


class BrandFrameTests(unittest.TestCase):
    def test_render_writes_a_portrait_frame(self):
        import tempfile

        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "frame.png"
            brand_frames.render(out, "FIX THE GAP | NOT YOUR EFFORT", "Step two")
            self.assertTrue(out.exists())
            with Image.open(out) as image:
                self.assertEqual(image.size, (1080, 1920))

    def test_a_pipe_forces_the_line_break(self):
        from PIL import Image, ImageDraw

        draw = ImageDraw.Draw(Image.new("RGB", (1080, 1920)))
        _, lines, _ = brand_frames.fit_headline(draw, "MOVE LESS | EAT MORE", 880)
        self.assertEqual(lines, ["MOVE LESS", "EAT MORE"])

    def test_a_long_headline_shrinks_instead_of_overflowing(self):
        from PIL import Image, ImageDraw

        draw = ImageDraw.Draw(Image.new("RGB", (1080, 1920)))
        font, lines, _ = brand_frames.fit_headline(
            draw, "AT HOME YOU MOVE LESS THAN YOU THINK AND YOU EAT MORE THAN YOU COUNT", 880)
        self.assertTrue(all(draw.textlength(line, font=font) <= 880 for line in lines))
        self.assertLessEqual(len(lines), 4)

    def test_the_script_file_can_ask_for_a_brand_scene(self):
        script = common.load_json(Path(__file__).resolve().parents[1] / "scripts" / "queue" / "coach-gado-001.json")
        scenes = script["scenes"]
        brand = [s for s in scenes if isinstance(s.get("brand"), dict) and s["brand"].get("headline")]
        stock = [s for s in scenes if not s.get("brand")]
        self.assertEqual(len(brand) + len(stock), len(scenes))
        self.assertGreaterEqual(len(brand), 2)
        self.assertGreaterEqual(len(stock), 1)
        for scene in brand:
            self.assertTrue(scene["brand"]["headline"].strip())

    def test_normalizing_keeps_the_brand_block(self):
        raw = generate_script.load_script_file(
            Path(__file__).resolve().parents[1] / "scripts" / "queue" / "coach-gado-001.json")
        normalized = generate_script.normalize_script(raw)
        kept = [s for s in normalized["scenes"] if s.get("brand")]
        self.assertEqual(len(kept), sum(1 for s in raw["scenes"] if s.get("brand")))
        self.assertEqual(kept[0]["brand"]["headline"], "IT'S NOT A PLATEAU | IT'S MEASUREMENT")
        self.assertEqual(kept[0]["brand"]["kicker"], "The real reason")
        self.assertEqual(kept[0]["narration"], raw["scenes"][1]["narration"])

    def test_still_clip_gives_the_frame_a_slow_push_in(self):
        from unittest import mock

        calls = []
        with mock.patch.object(fetch_media.common, "run", side_effect=lambda c, **k: calls.append(c)):
            fetch_media.still_clip("frame.png", "scene.mp4", 6.0, 1080, 1920)
        graph = calls[0][calls[0].index("-vf") + 1]
        self.assertIn("zoompan", graph)
        self.assertIn("s=1080x1920", graph)


class ScriptQueueTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        from unittest import mock

        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        self.queue = folder / "queue"
        self.queue.mkdir()
        self.history_path = folder / "history.json"
        self.patches = [
            mock.patch.object(generate_script, "QUEUE_DIR", self.queue),
            mock.patch.object(common, "HISTORY_PATH", self.history_path),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()
        self.tmp.cleanup()

    def write(self, name, script_id, title):
        (self.queue / name).write_text(
            '{"id": "%s", "title": "%s", "scenes": [{"narration": "one two three", "visual": "mat"}]}'
            % (script_id, title),
            encoding="utf-8",
        )

    def history(self, videos):
        self.history_path.write_text('{"version": 1, "videos": %s, "topics": [], "templates": []}'
                                     % __import__("json").dumps(videos), encoding="utf-8")

    def test_picks_the_first_unpublished_script_in_order(self):
        self.write("a.json", "ep-1", "First episode")
        self.write("b.json", "ep-2", "Second episode")
        self.history([{"script_id": "ep-1", "slug": "first-episode", "title": "First episode"}])
        picked = generate_script.pick_queued_script(self.queue, common.load_history())
        self.assertEqual(picked.name, "b.json")

    def test_a_published_title_or_slug_is_never_reused(self):
        self.write("a.json", "ep-9", "Why your fat loss stalls at home")
        self.history([{"script_id": None, "slug": "why-your-fat-loss-stalls-at-home",
                       "title": "Why your fat loss stalls at home"}])
        self.assertIsNone(generate_script.pick_queued_script(self.queue, common.load_history()))

    def test_an_empty_queue_returns_none(self):
        self.history([])
        self.assertIsNone(generate_script.pick_queued_script(self.queue, common.load_history()))

    def test_queue_mode_exits_with_the_skip_code(self):
        self.write("a.json", "ep-1", "Done episode")
        self.history([{"script_id": "ep-1", "slug": "done-episode", "title": "Done episode"}])
        import argparse
        args = argparse.Namespace(offline=False, script_file="queue", template=None)
        with self.assertRaises(SystemExit) as caught:
            generate_script.generate(args)
        self.assertEqual(caught.exception.code, generate_script.QUEUE_EMPTY)


class MarketingFlagTests(unittest.TestCase):
    def test_removed_claims_are_flagged(self):
        self.assertIn("discount claim", common.marketing_flags("get 30% discount today"))
        self.assertIn("discount claim", common.marketing_flags("save 20% OFF this week"))
        self.assertIn("scarcity claim", common.marketing_flags("only 10 clients can join"))
        self.assertIn("price claim", common.marketing_flags("the package is $50"))
        self.assertIn("price claim", common.marketing_flags("it costs 1200 EGP"))

    def test_normal_fitness_copy_stays_clean(self):
        text = ("Walk eight thousand steps a day and keep 3 sessions a week. "
                "Give it 4 weeks and compare your notes, 100 percent honestly.")
        self.assertEqual(common.marketing_flags(text), [])


class RealFootageTests(unittest.TestCase):
    """The channel is built from real footage: the words sit on top of the clip."""

    def test_overlay_is_transparent_and_matches_the_canvas(self):
        import tempfile

        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            for width, height in ((1080, 1920), (1920, 1080)):
                out = Path(folder) / f"overlay_{width}.png"
                brand_frames.render_overlay(out, "TEN MINUTES | AFTER YOUR BIGGEST MEAL",
                                            "The habit", width, height)
                with Image.open(out) as image:
                    self.assertEqual(image.size, (width, height))
                    self.assertEqual(image.mode, "RGBA")
                    # the corners stay clear, so the footage shows through
                    self.assertEqual(image.getpixel((4, 4))[3], 0)
                    # the text block itself is opaque somewhere in the upper half
                    alpha = image.crop((0, 0, width, height // 2)).getchannel("A")
                    self.assertGreater(alpha.getextrema()[1], 200)

    def test_a_scene_overlay_can_come_from_overlay_or_legacy_brand(self):
        self.assertEqual(
            fetch_media.scene_overlay({"overlay": {"headline": "slow counts", "kicker": "No gym"}}),
            {"headline": "slow counts", "kicker": "No gym"},
        )
        self.assertEqual(
            fetch_media.scene_overlay({"brand": {"headline": "HABITS BEAT | WILLPOWER"}}),
            {"headline": "HABITS BEAT | WILLPOWER", "kicker": ""},
        )
        self.assertIsNone(fetch_media.scene_overlay({"narration": "no text here"}))

    def test_a_brand_scene_still_searches_for_footage(self):
        # the old card scenes had no usable search words of their own
        scene = {"narration": "Walk ten minutes, right after your biggest meal.",
                 "visual": "brand frame"}
        query = fetch_media.footage_query(scene)
        self.assertNotIn("brand", query.lower())
        self.assertTrue(query)
        self.assertEqual(fetch_media.footage_query({"visual": "walking stairs"}), "walking stairs")

    def test_library_clips_are_picked_by_their_own_labels(self):
        library = [
            {"id": 1, "url": "u1", "query": "walking outdoors", "shows": "woman walking in a park"},
            {"id": 2, "url": "u2", "query": "eggs breakfast", "shows": "frying eggs"},
            {"id": 3, "url": "u3", "query": "walking dog", "shows": "walking a dog"},
        ]
        picks = fetch_media.library_candidates(library, "walking park", used_ids=set())
        self.assertEqual([item["id"] for item in picks][0], 1)
        self.assertNotIn(2, [item["id"] for item in picks])
        self.assertEqual(fetch_media.library_candidates(library, "walking park", used_ids={1})[0]["id"], 3)
        self.assertEqual(fetch_media.library_candidates(library, "squat rack", used_ids=set()), [])

    def test_normalizing_draws_the_overlay_over_the_clip(self):
        from unittest import mock

        calls = []
        with mock.patch.object(build_video.common, "run", side_effect=lambda c, **k: calls.append(c)), \
                mock.patch.object(build_video, "probe_size", return_value=(1920, 1080)):
            build_video.normalize_clip("scene.mp4", "norm.mp4", 1080, 1920, 4.0,
                                       overlay=Path("overlay.png"))
            build_video.normalize_clip("scene.mp4", "norm.mp4", 1080, 1920, 4.0)
        with_overlay, without = calls
        self.assertEqual(with_overlay.count("-i"), 2)
        self.assertIn("overlay.png", with_overlay)
        graph = with_overlay[with_overlay.index("-filter_complex") + 1]
        self.assertIn("[base][1:v]overlay=0:0[out]", graph)
        self.assertEqual(without.count("-i"), 1)
        self.assertNotIn("[base]", without[without.index("-filter_complex") + 1])

    def test_the_queue_scripts_ask_for_footage_not_cards(self):
        queue = Path(__file__).resolve().parents[1] / "scripts" / "queue"
        for name in ("coach-gado-003", "coach-gado-004", "coach-gado-005",
                     "coach-gado-006", "coach-gado-007", "coach-gado-008"):
            script = common.load_json(queue / f"{name}.json")
            overlays = 0
            for scene in script["scenes"]:
                self.assertNotIn("brand", scene, f"{name} still has a text-card scene")
                visual = scene["visual"].strip().lower()
                self.assertTrue(visual, f"{name} has a scene with no footage words")
                self.assertNotEqual(visual, "brand frame", f"{name} searches for a brand frame")
                self.assertLessEqual(len(visual.split()), 4)
                if scene.get("overlay"):
                    overlays += 1
                    self.assertTrue(scene["overlay"]["headline"].strip())
            self.assertLessEqual(overlays, 2, f"{name} leans on overlay text too much")


class ClipLibraryTests(unittest.TestCase):
    """The vetted library has to cover the words the queued scripts ask for."""

    def test_every_queued_visual_matches_a_library_theme(self):
        queue = Path(__file__).resolve().parents[1] / "scripts" / "queue"
        themes = vet_library.THEMES
        for name in ("coach-gado-003", "coach-gado-004", "coach-gado-005",
                     "coach-gado-006", "coach-gado-007", "coach-gado-008"):
            for scene in common.load_json(queue / f"{name}.json")["scenes"]:
                words = set(fetch_media.keywords(scene["visual"]))
                best = max(
                    (len(words & set(fetch_media.keywords(theme))) / len(words) for theme in themes),
                    default=0.0,
                )
                self.assertGreaterEqual(best, 0.5, f"{name}: no library theme for {scene['visual']!r}")

    def test_a_library_entry_is_downloadable_and_credited(self):
        entry = {"id": 7, "url": "https://cdn.pixabay.com/video/x.mp4", "page": "https://pixabay.com/videos/id-7/",
                 "author": "someone", "query": "walking park", "shows": "a park path", "tags": ["walking"]}
        self.assertTrue(entry["url"].startswith("https://"))
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as handle:
            handle.write("")
        try:
            with mock.patch.object(fetch_media, "CREDITS_PATH", Path(handle.name)):
                fetch_media.write_credits([{"scene": 1, "source": "library", "page": entry["page"],
                                            "author": entry["author"]}])
            text = Path(handle.name).read_text()
        finally:
            Path(handle.name).unlink(missing_ok=True)
        self.assertIn("someone", text)
        self.assertIn("pixabay.com/videos/id-7", text)


class OneVideoPerDayTests(unittest.TestCase):
    """Two scheduled attempts and a manual fallback must still mean one video."""

    @staticmethod
    def _history(stamp: str) -> dict:
        return {"version": 1, "videos": [{"date": stamp, "title": "Done", "url": "https://youtu.be/x"}],
                "topics": [], "templates": []}

    @staticmethod
    def _now(stamp: str):
        moment = datetime.fromisoformat(stamp)
        return mock.patch.object(pipeline, "_now", return_value=moment)

    def test_a_video_from_an_hour_ago_counts_as_published_today(self):
        with mock.patch.object(pipeline.common, "load_history",
                               return_value=self._history("2026-12-05T15:30:10+00:00")):
            self.assertIsNotNone(pipeline.published_today(datetime(2026, 12, 5, 18, 0, tzinfo=timezone.utc)))

    def test_yesterdays_late_publish_does_not_block_tomorrow_morning(self):
        # 003 went out at 17:30 Cairo on Dec 5; the 08:35 Cairo fallback on Dec 6 must still run.
        with mock.patch.object(pipeline.common, "load_history",
                               return_value=self._history("2026-12-05T15:30:10+00:00")):
            self.assertIsNone(pipeline.published_today(datetime(2026, 12, 6, 6, 35, tzinfo=timezone.utc)))

    @staticmethod
    def _scheduled(uploaded: str, publish_at: str) -> dict:
        return {"version": 1,
                "videos": [{"date": uploaded, "publish_at": publish_at,
                            "title": "Scheduled", "url": "https://youtu.be/y"}],
                "topics": [], "templates": []}

    def test_a_scheduled_release_counts_on_the_day_it_goes_live(self):
        # uploaded on 19 Dec, released by YouTube at 08:00 Cairo on 24 Dec: the
        # 08:02 run that morning must skip instead of adding a second video.
        with mock.patch.object(pipeline.common, "load_history",
                               return_value=self._scheduled("2026-12-19T17:21:00+00:00",
                                                            "2026-12-24T06:00:00Z")):
            self.assertIsNotNone(pipeline.published_today(datetime(2026, 12, 24, 6, 2, tzinfo=timezone.utc)))

    def test_a_scheduled_release_does_not_block_an_earlier_day(self):
        with mock.patch.object(pipeline.common, "load_history",
                               return_value=self._scheduled("2026-12-19T17:21:00+00:00",
                                                            "2027-01-03T06:00:00Z")):
            self.assertIsNone(pipeline.published_today(datetime(2026, 12, 25, 6, 2, tzinfo=timezone.utc)))

    def test_uploading_today_a_video_that_releases_later_still_blocks_today(self):
        # blocking a run is recoverable; a second video in one day is not
        with mock.patch.object(pipeline.common, "load_history",
                               return_value=self._scheduled("2026-12-24T10:00:00+00:00",
                                                            "2027-01-09T06:00:00Z")):
            self.assertIsNotNone(pipeline.published_today(datetime(2026, 12, 24, 11, 0, tzinfo=timezone.utc)))

    def test_a_publish_after_midnight_cairo_blocks_that_same_cairo_day(self):
        # 00:30 Cairo on Dec 6 counts as Dec 6, so the 08:02 run that morning must skip.
        with mock.patch.object(pipeline.common, "load_history",
                               return_value=self._history("2026-12-05T22:30:00+00:00")):
            self.assertIsNotNone(pipeline.published_today(datetime(2026, 12, 6, 6, 2, tzinfo=timezone.utc)))

    def test_the_run_stops_before_building_anything(self):
        calls = []
        with mock.patch.object(pipeline.common, "load_history",
                               return_value=self._history("2026-12-05T15:30:10+00:00")), \
                self._now("2026-12-05T18:00:00+00:00"), \
                mock.patch.object(pipeline.subprocess, "run", side_effect=lambda *a, **k: calls.append(a)), \
                mock.patch.object(sys, "argv", ["pipeline.py"]):
            pipeline.main()
        self.assertEqual(calls, [], "a second run the same day must not build or upload")

    def test_a_build_without_upload_is_never_blocked(self):
        calls = []
        with mock.patch.object(pipeline.common, "load_history",
                               return_value=self._history("2026-12-05T15:30:10+00:00")), \
                self._now("2026-12-05T18:00:00+00:00"), \
                mock.patch.object(pipeline.subprocess, "run",
                                  side_effect=lambda *a, **k: calls.append(a) or mock.Mock(returncode=3)), \
                mock.patch.object(sys, "argv", ["pipeline.py", "--no-upload"]):
            try:
                pipeline.main()
            except SystemExit:
                pass
        self.assertTrue(calls, "--no-upload is a review build and must always run")

    def test_the_workflow_has_two_attempts(self):
        text = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "weekly.yml").read_text()
        self.assertEqual(text.count("- cron:"), 2)
        self.assertNotIn('cron: "0 6 * * *"', text, "the top of the hour is the busiest minute for GitHub's scheduler")

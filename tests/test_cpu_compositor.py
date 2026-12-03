import unittest

import numpy as np
from moviepy import CompositeVideoClip, ImageClip, VideoClip

from utils.CpuCompositor import cache_game_scene, cache_info_scene, opaque_export
from utils.VideoUtils import add_clip_with_transition


class CpuCompositorTests(unittest.TestCase):
    def test_static_cache_handles_translucency_clipping_and_short_video(self):
        rng = np.random.default_rng(7)
        def pixels(h, w):
            return rng.integers(0, 256, (h, w, 4), dtype=np.uint8)

        black = ImageClip(np.zeros((12, 16, 3), np.uint8)).with_duration(3)
        bg = ImageClip(pixels(12, 16)).with_duration(3)
        score = ImageClip(pixels(12, 16)).with_duration(3)
        text = ImageClip(pixels(5, 5)).with_duration(3)
        game = VideoClip(lambda t: np.full((8, 8, 3), int(t*90), np.uint8), duration=1.5)
        pos, label = (10, 6), (8, 8)
        scene = CompositeVideoClip([black, bg, game.with_position(pos), score,
                                    text.with_position(label)], size=black.size, use_bgclip=True)
        times = [0, 0.91, 2.5]
        expected = [scene.get_frame(t) for t in times]
        cache_game_scene(scene, bg, game, pos, score, text, label)
        frames = [scene.get_frame(t) for t in times]
        for actual, reference in zip(frames, expected):
            np.testing.assert_allclose(actual, reference, rtol=0, atol=2)

    def test_info_overlay_preserves_animated_background(self):
        video = VideoClip(lambda t: np.full((10, 12, 3), int(100 * t), np.uint8), duration=2)
        panel = ImageClip(np.full((10, 12, 4), (25, 66, 140, 72), np.uint8)).with_duration(2)
        text = ImageClip(np.full((3, 4, 4), (253, 255, 255, 170), np.uint8)).with_duration(2)
        scene = CompositeVideoClip([video, panel, text.with_position((1, 2))], size=video.size, use_bgclip=True)
        times = (0, 0.5, 1.75)
        expected = [scene.get_frame(t) for t in times]
        cache_info_scene(scene, video, panel, text, (1, 2))
        for t, original in zip(times, expected):
            np.testing.assert_allclose(scene.get_frame(t), original, rtol=0, atol=2)

    def test_missing_game_video_keeps_background_visible(self):
        bg = ImageClip(np.full((6, 8, 3), 101, np.uint8)).with_duration(1)
        empty = ImageClip(np.zeros((6, 8, 4), np.uint8)).with_duration(1)
        scene = CompositeVideoClip([bg, empty], size=bg.size, use_bgclip=True)
        expected = scene.get_frame(0)
        cache_game_scene(scene, bg, empty, (0, 0), empty, empty, (0, 0))
        np.testing.assert_array_equal(scene.get_frame(0.5), expected)

    def test_export_preserves_moviepy_fade_over_transparent_background(self):
        clips = []
        for color in [(255, 2, 11), (1, 202, 80), (9, 33, 188)]:
            image = np.full((16, 16, 3), color, np.uint8)
            clip = ImageClip(image).with_duration(3)
            clip.cached_opaque_canvas = True
            add_clip_with_transition(clips, clip, set_start=True, trans_time=1)
        timeline = CompositeVideoClip(clips)
        export = opaque_export(timeline, 1)
        self.assertIsNone(export.mask)
        for t in [0, 1.9, 2, 2.1, 2.5, 2.95, 3, 4.5, 6.99]:
            np.testing.assert_allclose(export.get_frame(t), timeline.get_frame(t), rtol=0, atol=1)
        self.assertIs(opaque_export(timeline, 2), timeline)


if __name__ == "__main__":
    unittest.main()

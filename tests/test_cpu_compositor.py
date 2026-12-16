from contextlib import ExitStack
from pathlib import Path
import subprocess
import tempfile
import unittest

import numpy as np
from moviepy import AudioFileClip, CompositeVideoClip, ImageClip, VideoClip, VideoFileClip
from moviepy.config import FFMPEG_BINARY

from utils.CpuCompositor import CpuReaderStack, cache_game_scene, cache_info_scene, compact_scene, opaque_export
from utils.VideoUtils import add_clip_with_transition


class CpuCompositorTests(unittest.TestCase):
    def test_reader_eviction_preserves_audio_and_video_across_transitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'source.mp4')
            subprocess.run([FFMPEG_BINARY, '-loglevel', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=64x48:rate=12', '-f', 'lavfi', '-i',
                            'sine=frequency=523:sample_rate=44100', '-t', '15',
                            '-c:v', 'libx264', '-c:a', 'aac', path], check=True)

            def render(stack):
                with stack:
                    clips, readers = [], []
                    for start in (0, 1, 2, 3):
                        source = stack.enter_context(VideoFileClip(path))
                        readers.extend([source.reader, source.audio.reader])
                        clip = source.subclipped(start, start + 3)
                        add_clip_with_transition(clips, clip, set_start=True, trans_time=1)
                    timeline = stack.enter_context(CompositeVideoClip(clips))
                    if isinstance(stack, CpuReaderStack):
                        self.assertIsNone(readers[0].proc)
                        self.assertIsNone(readers[1].proc)
                    frames = []
                    times = (0, 2.5, 4.5, 6.5, 8.8, 0.5)
                    for t in times:
                        frames.append(timeline.audio.get_frame(t + np.arange(128) / 44100))
                    for t in times:
                        frames.append(timeline.get_frame(t))
                        if isinstance(stack, CpuReaderStack):
                            self.assertLessEqual(sum(r.proc is not None for r in readers), 4)
                self.assertTrue(all(r.proc is None for r in readers))
                return frames

            for actual, expected in zip(render(CpuReaderStack()), render(ExitStack())):
                np.testing.assert_array_equal(actual, expected)

            with self.assertRaisesRegex(RuntimeError, 'cancel export'):
                with CpuReaderStack() as stack:
                    music = stack.enter_context(AudioFileClip(path))
                    background = stack.enter_context(VideoFileClip(path, audio=False))
                    readers = [music.reader, background.reader]
                    for _ in range(2):
                        stack.enter_context(VideoFileClip(path))
                    self.assertTrue(all(r.proc is None for r in readers))
                    music.get_frame(1)
                    background.get_frame(1)
                    self.assertTrue(all(r.proc is not None for r in readers))
                    raise RuntimeError('cancel export')
            self.assertTrue(all(r.proc is None for r in readers))

    def test_compact_scene_keeps_uncached_and_masked_scenes(self):
        scene = ImageClip(np.zeros((4, 4, 3), np.uint8)).with_duration(1)
        self.assertIs(compact_scene(scene), scene)
        masked = scene.with_mask()
        masked.cached_opaque_canvas = True
        self.assertIs(compact_scene(masked), masked)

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
        compact = compact_scene(scene)
        self.assertFalse(hasattr(compact, 'clips'))
        self.assertEqual(compact.size, scene.size)
        self.assertIs(compact.audio, scene.audio)
        frames = [compact.get_frame(t) for t in times]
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

"""Regression tests for the optional Windows CUDA export path."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch


class NativeFullExportTests(unittest.TestCase):
    def test_info_sections_use_their_own_bgm_and_support_older_styles(self):
        from copy import deepcopy
        from PIL import Image
        from utils.CudaExport import prepare
        from utils.themes import DEFAULT_STYLES

        style = deepcopy(DEFAULT_STYLES["maimai"][0])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("opening.mp3", "ending.mp3"):
                (root / name).touch()
            Image.new("RGBA", (16, 16)).save(root / "art.png")
            paths = style["asset_paths"]
            paths.update(intro_text_bg="art.png", intro_video_bg="intro.mp4",
                         intro_bgm="opening.mp3", ending_bgm="ending.mp3")
            info = [{"duration": 1}]
            job = dict(style=style, intro=info, ending=info)
            streams = [{"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p"},
                       {"codec_type": "audio"}]
            with patch("utils.CudaExport.probe", return_value=streams):
                scenes = prepare(job, root, root, (16, 16), 30, "ffprobe")
                self.assertEqual([Path(s.audio).name for s in scenes], ["opening.mp3", "ending.mp3"])
                del paths["ending_bgm"]
                scenes = prepare(job, root, root, (16, 16), 30, "ffprobe")
                self.assertEqual(scenes[0].audio, scenes[1].audio)

    def test_dispatch_preserves_explicit_backend_and_cached_clips(self):
        from utils.VideoUtils import render_complete_full_video
        from contextlib import ExitStack
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            stack.enter_context(patch('utils.CudaExport.available', return_value=True))
            native = stack.enter_context(patch('utils.CudaExport.render',
                return_value=dict(frames=30, elapsed_s=1., export_fps=30., prepare_s=.1,
                                  native_s=.7, audio_mux_verify_s=.2)))
            stack.enter_context(patch('utils.VideoUtils.get_ffmpeg_binary', side_effect=lambda name: name))
            stack.enter_context(patch('utils.TaichiAccel.init_taichi'))
            stack.enter_context(patch('utils.TaichiAccel.is_available', return_value=True))
            legacy = stack.enter_context(patch('utils.AccelRenderer.render_all_clips_accel'))
            stack.enter_context(patch('utils.AccelRenderer.detect_hw_encoder', return_value=('codec', 'codec')))
            stack.enter_context(patch('utils.VideoUtils.combine_full_video_direct'))
            stack.enter_context(patch('utils.VideoUtils._normalize_video_audio'))
            args = ('player', 'maimai', {'options': {}}, [], directory)
            options = dict(use_gpu_accel=True, video_trans_enable=False, allow_native_cuda=True)
            render_complete_full_video(*args, taichi_backend='cuda', nvenc_preset='p1', **options)
            self.assertEqual(native.call_count, 1)
            self.assertEqual(native.call_args.kwargs['preset'], 'p1')
            legacy.assert_not_called()
            render_complete_full_video(*args, taichi_backend='vulkan', **options)
            # Existing callers that only select GPU keep the conventional route.
            render_complete_full_video(*args, taichi_backend='cuda', use_gpu_accel=True, video_trans_enable=False)
            (Path(directory) / '0_INTRO.mp4').touch()
            render_complete_full_video(*args, taichi_backend='auto', **options)
            self.assertEqual(native.call_count, 1)
            self.assertEqual(legacy.call_count, 3)
            native.side_effect = RuntimeError('unsupported NVDEC surface')
            notify = Mock()
            cpu = stack.enter_context(patch('utils.VideoUtils.create_full_video', return_value=MagicMock()))
            stack.enter_context(patch('utils.media_probe.probe_media'))
            stack.enter_context(patch('utils.VideoUtils.os.replace'))
            result = render_complete_full_video(*args, taichi_backend='cuda', force_render=True,
                                                fallback_callback=notify, **options)
            self.assertEqual(legacy.call_count, 3)
            cpu.assert_called_once()
            notify.assert_called_once_with(result['fallback_reason'])
            self.assertIn('NVDEC', result['fallback_reason'])
            self.assertEqual((result['status'],result['renderer']), ('success','moviepy_cpu'))

    def test_unsupported_late_input_is_rejected_before_texture_preparation(self):
        from utils.CudaExport import prepare, Unsupported
        from utils.themes import DEFAULT_STYLES
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            job = dict(style=DEFAULT_STYLES['maimai'][0], main=[{'video': 'a.mp4'}, {'video': 'b.mp4'}])
            probes = [[{'codec_type': 'video', 'codec_name': 'av1', 'pix_fmt': fmt}]
                      for fmt in ('yuv420p', 'yuv420p10le')]
            with patch('utils.CudaExport.probe', side_effect=probes), self.assertRaisesRegex(Unsupported, 'b.mp4'):
                prepare(job, root, root, (1920, 1080), 30, 'ffprobe')
            self.assertEqual(list(root.iterdir()), [])

    def test_native_failure_preserves_previous_movie_and_cleans_staging(self):
        from utils import CudaExport
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            movie = root / 'player_FULL_VIDEO.mp4'
            movie.write_bytes(b'previous export')
            scene = CudaExport.Scene(30, 0, False, '', '', 'art.rgba', (0, 0, 8, 8))
            with patch.object(CudaExport, 'prepare', return_value=[scene]), self.assertRaises(OSError):
                CudaExport.render({}, root, movie, (8, 8), 30, 0, '4000k', 'ffmpeg', 'ffprobe',
                                  renderer=root / 'missing-renderer')
            self.assertEqual(movie.read_bytes(), b'previous export')
            self.assertEqual(list(root.iterdir()), [movie])


if __name__ == '__main__':
    unittest.main()

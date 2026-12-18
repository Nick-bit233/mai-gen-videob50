"""CPU fast paths for the fixed layer layouts produced by VideoUtils."""
from collections import OrderedDict
from contextlib import ExitStack

import cv2
import numpy as np
from moviepy import AudioFileClip, ImageClip, VideoClip, VideoFileClip
from PIL import Image


class CpuReaderStack(ExitStack):
    """Keep MoviePy's sources alive, but only run decoders for active layers."""

    def __init__(self):
        super().__init__()
        self._active = OrderedDict()
        self.callback(self._active.clear)

    def enter_context(self, clip):
        super().enter_context(clip)
        # Register before subclipping: MoviePy copies the source frame function.
        if isinstance(clip, VideoFileClip):
            self._track(clip)
            if clip.audio is not None:
                self._track(clip.audio)
        elif isinstance(clip, AudioFileClip):
            self._track(clip)
        return clip

    def _activate(self, reader):
        if reader in self._active:
            self._active.move_to_end(reader)
            return
        # Two overlapping scenes, each with gameplay and an optional video background.
        if len(self._active) >= 4:
            old, _ = self._active.popitem(last=False)
            self._release(old)
        self._active[reader] = None

    @staticmethod
    def _close_pipes(proc):
        # MoviePy 2.2.1 skips closing pipes when FFmpeg already reached EOF.
        if proc is not None:
            proc.stdout.close()
            proc.stderr.close()

    def _release(self, reader):
        proc = reader.proc
        reader.close()
        self._close_pipes(proc)

    def _track(self, clip):
        self._activate(clip.reader)
        self.callback(self._release, clip.reader)

        def frame(t):
            reader = clip.reader
            self._activate(reader)
            if reader.proc is None:
                if isinstance(clip, AudioFileClip):
                    # MoviePy retains its PCM buffer. Resume at the next unread sample.
                    reader.initialize(reader.pos / reader.fps)
                else:
                    reader.initialize(t)
            proc = reader.proc
            try:
                return reader.get_frame(t)
            finally:
                # A seek may replace the decoder inside MoviePy.
                if reader.proc is not proc:
                    self._close_pipes(proc)

        clip.frame_function = frame


def compact_scene(scene):
    """A cached frame function already owns the flattened image and gameplay tile."""
    if not getattr(scene, 'cached_opaque_canvas', False) or scene.mask is not None:
        return scene
    clip = VideoClip(duration=scene.duration)
    clip.size = scene.size
    clip.fps = scene.fps
    clip.frame_function = scene.frame_function
    clip.audio = scene.audio
    clip.cached_opaque_canvas = True
    return clip


def _rgba(clip):
    image = Image.fromarray(clip.get_frame(0)).convert("RGBA")
    if clip.mask is not None:
        image.putalpha(Image.fromarray((clip.mask.get_frame(0) * 255).astype(np.uint8)))
    return image


def _foreground(size, layers):
    """Collapse static score artwork and text once, in their original draw order."""
    canvas = Image.new("RGBA", size)
    for clip, pos in layers:
        canvas.alpha_composite(_rgba(clip), dest=pos)
    return canvas


def cache_game_scene(scene, background, video, pos, score, text, text_pos):
    size = tuple(scene.size)
    x, y = pos
    if x < 0 or y < 0:
        return
    base = Image.new("RGBA", size, (0, 0, 0, 255))
    base.alpha_composite(_rgba(background))
    top = _foreground(size, [(score, (0, 0)), (text, text_pos)])
    template = np.asarray(Image.alpha_composite(base, top).convert("RGB"))
    width = min(video.w, size[0] - x)
    height = min(video.h, size[1] - y)
    # The original transparent placeholder leaves the score canvas visible.
    if width <= 0 or height <= 0 or (isinstance(video.mask, ImageClip) and not video.mask.get_frame(0).any()):
        scene.frame_function = lambda t: template
        scene.cached_opaque_canvas = True
        return
    if video.mask is not None:
        return  # retain MoviePy semantics for a custom animated gameplay mask
    tile = top.crop((x, y, x + width, y + height))
    overlay, mask = tile.convert("RGB"), tile.getchannel("A")

    def frame(t):
        if t >= video.duration:
            return template
        game = Image.fromarray(video.get_frame(t)[:height, :width])
        patch = Image.composite(overlay, game, mask)
        result = template.copy()
        result[y:y + height, x:x + width] = np.asarray(patch)
        return result

    scene.frame_function = frame
    scene.cached_opaque_canvas = True


def cache_info_scene(scene, video, panel, text, text_pos):
    if tuple(video.size) != tuple(scene.size):
        return
    top = _foreground(tuple(scene.size), [(panel, (0, 0)), (text, text_pos)])
    overlay, mask = top.convert("RGB"), top.getchannel("A")

    def frame(t):
        return np.asarray(Image.composite(overlay, Image.fromarray(video.get_frame(t)), mask))

    scene.frame_function = frame
    scene.cached_opaque_canvas = True


def opaque_export(timeline, fade):
    """Flatten a known full-screen timeline for an opaque H.264 export.

    MoviePy fades both clips over a transparent canvas. The RGB result uses
    straight alpha, so a plain linear crossfade would change the pictures.
    Keep the original timeline for audio and for nonstandard overlap layouts.
    """
    clips = timeline.clips
    if fade <= 0 or any(clip.duration < 2 * fade or not getattr(clip, "cached_opaque_canvas", False)
                        for clip in clips):
        return timeline
    export = timeline.copy()
    export.mask = None

    def frame(t):
        playing = timeline.playing_clips(t)
        if len(playing) == 1:
            clip = playing[0]
            return clip.get_frame(t - clip.start)
        if len(playing) != 2:
            return timeline.get_frame(t)
        left, right = playing
        left_alpha = min(255, max(0, int(255 * (left.end - t) / fade)))
        right_alpha = min(255, max(0, int(255 * (t - right.start) / fade)))
        total = left_alpha * (255 - right_alpha) + 255 * right_alpha
        if total == 0:
            return timeline.get_frame(t)
        weight = 255 * right_alpha / total
        return cv2.addWeighted(left.get_frame(t - left.start), 1 - weight,
                               right.get_frame(t - right.start), weight, 0)

    export.frame_function = frame
    return export

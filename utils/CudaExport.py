"""Full-video NVDEC/CUDA/NVENC export. Static art is prepared once per scene."""
from dataclasses import dataclass
import json
import math
import os
import platform
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from time import perf_counter

from PIL import Image, ImageEnhance
from utils.PathUtils import resolve_game_video
from utils.TextRenderer import LayoutConfig, TextRenderer, TextStyle
from utils.style_config import resolve_bgm
from utils.theme_artifacts import validate_image_style


RENDERER = Path(__file__).resolve().parents[1] / "native/cuda/windows-x64/render.exe"


def available():
    return (sys.platform == "win32" and sys.maxsize > 2**32 and platform.machine().lower() in ("amd64", "x86_64")
            and RENDERER.is_file()
            and (Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/nvcuda.dll").is_file())


class Unsupported(ValueError):
    """The existing renderer handles this input or option."""


@dataclass
class Scene:
    frames: int
    start: float
    info: bool
    video: str
    audio: str
    texture: str
    rect: tuple
    center_x: float = -1.0


def wide_video_center(video, midpoint, height, title):
    from moviepy import VideoFileClip
    from utils.VisionUtils import find_circle_center

    with VideoFileClip(video, audio=False, target_resolution=(None, height), resize_algorithm="lanczos") as clip:
        center = find_circle_center(clip.get_frame(midpoint), debug=False, name=title)
        return center[0] / clip.w if center is not None else 0.5


def probe(tool, path):
    return json.loads(subprocess.check_output(
        [tool, "-v", "error", "-show_streams", "-of", "json", path]))["streams"]


def prepare(job, assets, folder, size, fps, ffprobe):
    style = job["style"]
    if style.get("type") != "maimai" or style["options"].get("content_use_video_bg"):
        raise Unsupported("该模板需要原 GPU 渲染器")
    w, h = size
    paths = style["asset_paths"]
    sources = {}

    def path(name):
        return str((assets / name).resolve()) if name else ""

    def image(name):
        with Image.open(path(name)) as source:
            return source.convert("RGBA")

    def streams(file):
        if file not in sources:
            sources[file] = probe(ffprobe, file) if file else []
        return sources[file]

    def video_stream(file):
        source = next((s for s in streams(file) if s["codec_type"] == "video"), None)
        if not source:
            raise Unsupported(f"素材缺少视频流：{file}")
        if (source.get("codec_name") not in ("h264", "hevc", "vp9", "av1")
                or source.get("pix_fmt") not in ("yuv420p", "yuvj420p", "nv12")):
            raise Unsupported(f"{Path(file).name} 需要其他解码格式：{source.get('codec_name')} / {source.get('pix_fmt')}")
        if any(side.get("rotation", 0) for side in source.get("side_data_list", [])):
            raise Unsupported(f"{Path(file).name} 需要旋转显示")
        return source

    # Check the entire timeline before creating full-resolution textures. Probes are reused below.
    if job.get("intro") or job.get("ending"):
        video_stream(path(paths["intro_video_bg"]))
    for cfg in job.get("main") or []:
        video = path(resolve_game_video(cfg.get("video"), assets))
        if video:
            video_stream(video)

    audio_style = {"asset_paths": {key: path(paths[key]) for key in ("intro_bgm", "ending_bgm") if key in paths}}
    scenes = []
    for key in ("intro", "main", "ending"):
        info = key != "main"
        configs = job.get(key) or []
        if not configs:
            continue
        bgm = resolve_bgm(audio_style, key) if info else None
        ts = style["intro_text_style" if info else "content_text_style"]
        text = TextRenderer(
            TextStyle(font_path=path(paths["comment_font"]), font_size=ts["font_size"],
                      color=ts["font_color"], stroke_color=ts.get("stroke_color") if ts["enable_stroke"] else None,
                      stroke_width=ts.get("stroke_width", 0) if ts["enable_stroke"] else 0),
            LayoutConfig(width=max(400, ts["inline_max_chara"] * ts["font_size"]), auto_height=True,
                         padding=(10, 10, 10, 10), line_spacing=ts["interline"] * 1.2,
                         horizontal_align=ts["horizontal_align"], vertical_align="top"))
        for cfg in configs:
            center_x = -1.0
            frames = int(float(cfg.get("duration", 5 if info else 10)) * fps)
            start = 0 if info else float(cfg.get("start", 0))
            if frames < 1 or not math.isfinite(start) or start < 0:
                raise Unsupported("片段时长或起点无效")
            if info:
                video = path(paths["intro_video_bg"])
                video_stream(video)
                audio = bgm
                layer = image(paths["intro_text_bg"]).resize(size, Image.Resampling.LANCZOS)
                rect = (0, 0, w, h)
                pos = (int(.16*w), int(.18*h))
            else:
                validate_image_style(path(cfg.get("main_image")), style["type"], style)
                video = path(resolve_game_video(cfg.get("video"), assets))
                audio = video
                bg = paths["content_bg"]
                if not style["options"].get("override_content_default_bg") and cfg.get("bg_image"):
                    if Path(path(cfg["bg_image"])).is_file():
                        bg = cfg["bg_image"]
                background = image(bg).convert("RGB").resize(size, Image.Resampling.LANCZOS)
                layer = ImageEnhance.Brightness(background).enhance(.8).convert("RGBA")
                x, y, side = int(.092*w), int(.328*h), int(.5*h)
                if video:
                    source = video_stream(video)
                    scaled_width = int(side * source["width"] / source["height"])
                    if scaled_width > side + 2 and cfg.get("auto_center_align", True):
                        center_x = wide_video_center(video, start + frames / (2*fps), side,
                                                     cfg.get("clip_title_name", "clip"))
                    side = min(side, scaled_width)
                    layer.paste((0, 0, 0, 0), (x, y, x+side, y+side))
                    if float(source.get("duration", math.inf)) + 1e-5 < start + frames/fps:
                        raise Unsupported("游戏片段超出了源视频时长")
                rect = (x, y, side, side)
                if cfg.get("main_image") and Path(path(cfg["main_image"])).is_file():
                    card = image(cfg["main_image"])
                    if card.width != w:
                        card = card.resize((w, int(card.height*w/card.width)), Image.Resampling.LANCZOS)
                    layer.alpha_composite(card)
                pos = (int(.54*w), int(.54*h))
            if cfg.get("text"):
                layer.alpha_composite(text.render(cfg["text"]).convert("RGBA"), dest=pos)
            texture = f"layer-{len(scenes)}.rgba"
            (folder / texture).write_bytes(layer.tobytes())
            has_audio = any(s["codec_type"] == "audio" for s in streams(audio))
            scenes.append(Scene(frames, start, info, video, audio if has_audio else "", texture, rect, center_x))
    return scenes


def mux_audio(ffmpeg, scenes, fps, fade, folder):
    args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", "video.mp4"]
    graph = []
    levels = {}
    has_signal = False
    first = 0

    def sample(frame):
        return round(frame * 48000 / fps)

    for i, scene in enumerate(scenes):
        length = scene.frames / fps
        gain = 0.
        if scene.audio:
            flags = (["-stream_loop", "-1"] if scene.info else []) + ["-ss", str(scene.start), "-t", str(length)]
            args += [*flags, "-i", scene.audio]
            key = (scene.audio, scene.start, scene.frames, scene.info)
            if key not in levels:
                scan = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-nostats", *flags, "-i", scene.audio,
                                       "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
                                      capture_output=True, check=True)
                mean = re.search(rb"mean_volume:\s+(-?[\d.]+) dB", scan.stderr)
                peak = re.search(rb"max_volume:\s+(-?[\d.]+) dB", scan.stderr)
                has_signal |= bool(peak and float(peak[1]) > -90)
                levels[key] = max(-20., min(9.5, -20.-float(mean[1]))) if mean else 0.
            gain = levels[key] if abs(levels[key]) > .5 else 0.
        else:
            args += ["-f", "lavfi", "-t", str(length), "-i", "anullsrc=r=48000:cl=stereo"]
        samples = sample(first + scene.frames) - sample(first)
        graph.append(f"[{i+1}:a:0]aresample=48000,aformat=channel_layouts=stereo,volume={gain}dB,"
                     f"apad,atrim=end_sample={samples},asetpts=PTS-STARTPTS[a{i}]")
        if i:
            overlap = sample(first + fade) - sample(first)
            join = f"acrossfade=ns={overlap}:c1=tri:c2=tri" if overlap else "concat=n=2:v=0:a=1"
            graph.append(f"[{tail}][a{i}]{join}[mix{i}]")
        tail = f"mix{i}" if i else "a0"
        end = first + scene.frames
        first = end - fade
    normalize = "loudnorm=I=-20:TP=-1.5:LRA=11," if has_signal and end >= 3*fps else ""
    graph.append(f"[{tail}]{normalize}aresample=48000[audio]")
    (folder / "audio.txt").write_text(";".join(graph), encoding="ascii")
    subprocess.run([*args, "-filter_complex_script", "audio.txt", "-map", "0:v:0", "-map", "[audio]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "muxed.mp4"],
                   cwd=folder, check=True)


def render(job, assets, output, size, fps, fade_seconds, bitrate, ffmpeg, ffprobe, *,
           progress=None, renderer=RENDERER, preset="p4"):
    if preset not in ("p1", "p4"):
        raise Unsupported(f"未知的 NVENC 预设 {preset}")
    if min(size) < 2 or any(v % 2 for v in size) or int(fps) != fps or fps <= 0:
        raise Unsupported("NV12 输出需要偶数宽高和正整数帧率")
    if fade_seconds < 0 or not math.isfinite(fade_seconds):
        raise Unsupported("无效的转场时间")
    rate = re.fullmatch(r"(\d+)([kKmM]?)", str(bitrate))
    if not rate:
        raise Unsupported(f"无法解析码率 {bitrate}")
    bps = int(rate[1]) * {"": 1, "k": 1000, "m": 1000000}[rate[2].lower()]
    fps = int(fps)
    size = tuple(size)
    fade = round(fade_seconds * fps)
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    def report(stage, current, total, name):
        if progress:
            progress(stage, 3, current, total, name)

    start = perf_counter()
    with tempfile.TemporaryDirectory(prefix="cuda-", dir=output.parent) as tmp:
        folder = Path(tmp)
        # Exercise the shipped kernel and hardware encoder before preparing every score card.
        report(0, 0, 1, "测试 NVIDIA 驱动、CUDA 内核及编码器")
        width, height = size
        (folder / "probe.rgba").write_bytes(bytes((0, 0, 0, 255)) * (width*height))
        (folder / "probe.txt").write_text(f'{width} {height} {fps} 0 {bps} {preset} 1\n'
                                          f'1 0 0 0 0 {width} {height} 1 "" "probe.rgba"\n', encoding="ascii")
        check = subprocess.run([renderer, "probe.txt", "probe.mp4"], cwd=folder, capture_output=True, timeout=30)
        if check.returncode:
            detail = check.stderr.decode("utf-8", errors="replace").strip()[-500:]
            raise Unsupported(f"NVIDIA 驱动、CUDA 内核或 NVENC 自检失败（{detail or check.returncode}）")
        report(0, 0, 1, "准备静态图层")
        scenes = prepare(job, Path(assets), folder, size, fps, ffprobe)
        if not scenes:
            raise Unsupported("没有视频片段")
        if len(scenes) > 1 and fade and (fade <= 1 or any(s.frames / 2 - 1 < fade for s in scenes)):
            raise Unsupported("短片段需要逐段调整转场长度")
        frames = sum(s.frames for s in scenes) - (len(scenes)-1)*fade
        rows = [f"{size[0]} {size[1]} {fps} {fade} {bps} {preset} {len(scenes)}"]
        for s in scenes:
            video = Path(s.video).as_posix() if s.video else ""
            rect = " ".join(map(str, s.rect))
            rows.append(f'{s.frames} {s.start} {int(s.info)} {rect} {0.75 if s.info else 1} "{video}" "{s.texture}" {s.center_x}')
        (folder / "plan.txt").write_text("\n".join(rows)+"\n", encoding="utf-8")
        prepared = perf_counter()
        # ASCII relative arguments also work when the user's output directory contains Unicode.
        command = [renderer, "plan.txt", "video.mp4"]
        report(1, 0, frames, "CUDA 视频合成")
        with (folder / "native.log").open("w+b") as log:
            with subprocess.Popen(command, cwd=folder, stdout=subprocess.PIPE, stderr=log) as child:
                for line in child.stdout:
                    if line.startswith(b"progress "):
                        _, current, total = line.split()
                        report(1, int(current), int(total), "CUDA 视频合成")
                if child.wait():
                    log.seek(0)
                    raise RuntimeError(log.read().decode("utf-8", errors="replace")[-1500:] or
                                       f"CUDA 合成器退出码 {child.returncode:#x}")
        rendered = perf_counter()
        report(2, 0, 1, "音频处理与封装")
        mux_audio(ffmpeg, scenes, fps, fade, folder)
        streams = probe(ffprobe, folder / "muxed.mp4")
        video = next((s for s in streams if s["codec_type"] == "video"), {})
        audio = next((s for s in streams if s["codec_type"] == "audio"), {})
        if int(video.get("nb_frames", 0)) != frames or abs(float(audio.get("duration", 0)) - frames/fps) > .05:
            raise RuntimeError("成片帧数或音轨时长与时间线不一致")
        os.replace(folder / "muxed.mp4", output)
    report(2, 1, 1, "已完成")
    end = perf_counter()
    return dict(frames=frames, fps=fps, preset=preset, prepare_s=prepared-start, native_s=rendered-prepared,
                audio_mux_verify_s=end-rendered, elapsed_s=end-start, native_fps=frames/(rendered-prepared),
                export_fps=frames/(end-start))

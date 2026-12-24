import os
from contextlib import ExitStack
from pathlib import Path
import time
import cv2
import numpy as np
import subprocess
import traceback
import shutil
from PIL import Image, ImageFilter
from moviepy import VideoFileClip, ImageClip, TextClip, AudioFileClip, CompositeVideoClip, CompositeAudioClip, concatenate_videoclips
from moviepy import vfx, afx
from utils.VisionUtils import find_circle_center, draw_center_marker
from utils.PageUtils import remove_invalid_chars
from utils.TextRenderer import TextRenderer, TextStyle, LayoutConfig
from utils.AccelRenderer import get_ffmpeg_binary
from utils.process_errors import user_error
from utils.CpuCompositor import cache_game_scene, cache_info_scene, opaque_export
from typing import Union, Tuple
from utils.style_config import resolve_bgm
from utils.theme_artifacts import clip_recipe, clip_is_current, record_clip_recipe, validate_image_style, record_clip_order, ordered_clip_files
from uuid import uuid4
from utils.moviepy_diagnostics import install_moviepy_diagnostics
install_moviepy_diagnostics()


def get_splited_text(text, text_max_bytes=60):
    """
    将说明文本按照最大字节数限制切割成多行 #TODO：使用更智能的分词算法
    
    Args:
        text (str): 输入文本
        text_max_bytes (int): 每行最大字节数限制（utf-8编码）
        
    Returns:
        str: 按规则切割并用换行符连接的文本
    """
    lines = []
    current_line = ""
    
    # 按现有换行符先分割
    for line in text.split('\n'):
        current_length = 0
        current_line = ""
        
        for char in line:
            # 计算字符长度：中日文为2，其他为1
            if '\u4e00' <= char <= '\u9fff' or '\u3040' <= char <= '\u30ff':
                char_length = 2
            else:
                char_length = 1
            
            # 如果添加这个字符会超出限制，保存当前行并重新开始
            if current_length + char_length > text_max_bytes:
                lines.append(current_line)
                current_line = char
                current_length = char_length
            else:
                current_line += char
                current_length += char_length
        
        # 处理剩余的字符
        if current_line:
            lines.append(current_line)
    
    return lines


def blur_image(pil_image, blur_radius=5):
    """
    对图片进行高斯模糊处理
    
    Args:
        pil_image (obj): PIL.Image对象
        blur_radius (int): 模糊半径，默认为10
        
    Returns:
        numpy.ndarray: 模糊处理后的图片数组
    """
    try:
        blurred_image = pil_image.filter(ImageFilter.GaussianBlur(radius=blur_radius))
        # 将模糊后的图片转换为 numpy 数组
        return np.array(blurred_image)
    except Exception as e:
        print(f"Warning: 图片模糊处理失败 - {str(e)}")
        return pil_image


def create_blank_image(width, height, color=(0, 0, 0, 0)):
    """
    创建一个透明的图片
    """
    # 创建一个RGBA模式的空白图片
    image = Image.new('RGBA', (width, height), color)
    # 转换为numpy数组，moviepy需要这种格式
    return np.array(image)


def save_jacket_background_image(img_data: Image.Image, save_path: str):
    try:
        # 高斯模糊处理图片
        jacket_array = blur_image(img_data, blur_radius=5)

        # Ensure we have a PIL Image
        if isinstance(jacket_array, np.ndarray):
            jacket_image = Image.fromarray(jacket_array)
        elif isinstance(jacket_array, Image.Image):
            jacket_image = jacket_array
        else:
            # Fallback: try to coerce to array then to image
            jacket_image = Image.fromarray(np.array(jacket_array))

        # 直接从原图中裁出最大的 16:9 区域（居中），然后等比缩放到 1920x1080（不拉伸）
        target_w, target_h = 1920, 1080
        target_ar = target_w / target_h

        orig_w, orig_h = jacket_image.size
        if orig_w == 0 or orig_h == 0:
            raise ValueError("Invalid jacket image size")

        orig_ar = orig_w / orig_h

        if abs(orig_ar - target_ar) < 1e-6:
            # 已经是 16:9，直接缩放到目标分辨率
            crop_box = (0, 0, orig_w, orig_h)
        elif orig_ar > target_ar:
            # 图片比 16:9 更宽：保留高度，裁剪宽度
            crop_h = orig_h
            crop_w = int(round(crop_h * target_ar))
            left = int(round((orig_w - crop_w) / 2))
            top = 0
            crop_box = (left, top, left + crop_w, top + crop_h)
        else:
            # 图片比 16:9 更高（更窄）：保留宽度，裁剪高度
            crop_w = orig_w
            crop_h = int(round(crop_w / target_ar))
            left = 0
            top = int(round((orig_h - crop_h) / 2))
            crop_box = (left, top, left + crop_w, top + crop_h)

        jacket_image = jacket_image.crop(crop_box)  # 执行裁剪
        jacket_image = jacket_image.resize((target_w, target_h), resample=Image.LANCZOS)  # 等比缩放到目标 1920x1080（使用高质量重采样）
        jacket_image.save(save_path)  # 保存图片
    except Exception as e:
        print(f"Warning: 保存曲绘背景图片{save_path}失败 - {str(e)}")



def normalize_audio_volume(clip, target_dbfs=-20):
    """均衡化音频响度到指定的分贝值"""
    if clip.audio is None:
        return clip
    
    try:
        # 获取音频数据
        audio = clip.audio
        
        # 采样音频的多个点来计算平均音量
        sample_times = np.linspace(0, clip.duration, num=100)
        samples = []
        
        for t in sample_times:
            frame = audio.get_frame(t)
            if isinstance(frame, (list, tuple, np.ndarray)):
                samples.append(np.array(frame))
        
        if not samples:
            return clip
            
        # 将样本堆叠成数组
        audio_array = np.stack(samples)
        
        # 计算当前音频的均方根值
        current_rms = np.sqrt(np.mean(audio_array**2))
        
        # 计算需要的增益
        target_rms = 10**(target_dbfs/20)
        gain = target_rms / (current_rms + 1e-8)  # 添加小值避免除零
        
        # 限制增益范围，避免过度放大或减弱
        gain = np.clip(gain, 0.1, 3.0)
        
        # print(f"Applying volume gain: {gain:.2f}")
        
        # 应用音量调整
        return clip.with_volume_scaled(gain)
    except Exception as e:
        print(f"Warning: Audio normalization failed - {str(e)}")
        return clip


def create_info_segment(clip_config, style_config, resolution, section="intro", resources=None):
    """ 合成一个信息介绍的Moviepy Clip，用于开场或结尾 """

    clip_name = clip_config.get('clip_title_name', '开场/结尾片段')
    print(f"正在合成视频片段: {clip_name}")
    
    # 检查必需的字段并提供默认值
    if 'duration' not in clip_config:
        raise ValueError(f"片段 {clip_name} 缺少 'duration' 字段")
    if 'text' not in clip_config:
        print(f"Warning: 片段 {clip_name} 缺少 'text' 字段，使用默认文本")
        clip_config['text'] = "欢迎观看"

    font_path = style_config['asset_paths']['comment_font']
    intro_video_bg_path = style_config['asset_paths']['intro_video_bg']
    intro_text_bg_path = style_config['asset_paths']['intro_text_bg']
    intro_bgm_path = resolve_bgm(style_config, section)

    bg_image = ImageClip(intro_text_bg_path).with_duration(clip_config['duration'])
    bg_image = bg_image.with_effects([vfx.Resize(width=resolution[0])])

    bg_video = VideoFileClip(intro_video_bg_path, audio=False)
    if resources is not None:
        resources.enter_context(bg_video)
    bg_video = bg_video.with_effects([vfx.Loop(duration=clip_config['duration'])])
    brightness = (np.arange(256) * 0.75).astype(np.uint8)
    bg_video = bg_video.image_transform(lambda frame: cv2.LUT(frame, brightness))
    if bg_video.w != resolution[0]:
        bg_video = bg_video.with_effects([vfx.Resize(width=resolution[0])])

    # 创建文字图层
    text_clip, text_pos = edit_info_text_clip(clip_config, resolution, style_config)
    
    # 水印（已移除）
    # addtional_text = "【本视频由mai-genVb50视频生成器生成】"
    # addtional_txt_clip = TextClip(font=font_path, text=addtional_text,
    #                     method = "label",
    #                     font_size=18,
    #                     vertical_align="bottom",
    #                     color="white",
    #                     duration=clip_config['duration']
    # )
    # addtional_text_pos = (int(0.2 * resolution[0]), int(0.88 * resolution[1]))

    composite_clip = CompositeVideoClip([
            bg_video.with_position((0, 0)),
            bg_image.with_position((0, 0)),
            text_clip.with_position((text_pos[0], text_pos[1])),
            # addtional_txt_clip.with_position((addtional_text_pos[0], addtional_text_pos[1]))  # 水印已移除
        ],
        size=resolution,
        use_bgclip=True
    )

    cache_info_scene(composite_clip, bg_video, bg_image, text_clip, text_pos)
    # 为整个composite_clip添加bgm
    bg_audio = AudioFileClip(intro_bgm_path)
    if resources is not None:
        resources.enter_context(bg_audio)
    bg_audio = bg_audio.with_effects([afx.AudioLoop(duration=clip_config['duration'])])
    composite_clip = composite_clip.with_audio(bg_audio)

    return composite_clip.with_duration(clip_config['duration'])


def edit_game_video_clip(game_type, clip_config, resolution, auto_center_align=False, resources=None) -> Union[VideoFileClip, tuple]:
    if 'video' in clip_config and clip_config['video'] is not None and os.path.exists(clip_config['video']):
        # Resize at decode time so Python only receives the game window.
        height_ratio = 0.5 if game_type == "maimai" else 0.667
        video_clip = VideoFileClip(clip_config['video'],
                                   target_resolution=(None, height_ratio * resolution[1]),
                                   resize_algorithm="lanczos")
        if resources is not None:
            resources.enter_context(video_clip)
        # 添加调试信息
        print(f"Start time: {clip_config['start']}, Clip duration: {video_clip.duration}, End time: {clip_config['end']}")
        # height and width after init resize
        video_height = video_clip.h
        video_width = video_clip.w

        # 检查并自动调整 start_time 和 end_time，确保不超出视频长度
        video_duration = video_clip.duration
        
        # 调整开始时间
        if clip_config['start'] < 0:
            print(f"警告: 片段开始时间 {clip_config['start']} 为负数，自动调整为 0")
            clip_config['start'] = 0
        elif clip_config['start'] >= video_duration:
            print(f"警告: 片段开始时间 {clip_config['start']} 超出视频长度 {video_duration:.2f}，自动调整为视频开始")
            clip_config['start'] = 0
        
        # 调整结束时间
        if clip_config['end'] <= clip_config['start']:
            print(f"警告: 片段结束时间 {clip_config['end']} 小于等于开始时间 {clip_config['start']}，自动调整为开始时间 + 1秒")
            clip_config['end'] = min(clip_config['start'] + 1, video_duration)
        elif clip_config['end'] > video_duration:
            print(f"警告: 片段结束时间 {clip_config['end']} 超出视频长度 {video_duration:.2f}，自动调整为视频实际长度")
            clip_config['end'] = video_duration
        
        # 确保结束时间不超过视频长度（双重检查）
        clip_config['end'] = min(clip_config['end'], video_duration)
        
        # 裁剪目标视频片段
        video_clip = video_clip.subclipped(start_time=clip_config['start'],
                                            end_time=clip_config['end'])

        if game_type == "maimai":
            visual_center = None
            if auto_center_align and video_width > video_height + 2:
                # 从未剪裁的视频中提取中间一帧用于分析
                analysis_frame = video_clip.get_frame(t=(video_clip.duration / 2))
                # 检测传入谱面确认视频的视觉中心，此操作的目的是为了识别原始视频存在中心偏移的情况
                visual_center = find_circle_center(analysis_frame, debug=False, name=clip_config['clip_title_name'])
    
            # 改进的裁剪逻辑：避免过度裁剪
            # 如果视频不是正方形，优先保留更多内容
            if abs(video_height - video_width) > 2:  # 允许2像素的误差，避免浮点数精度问题
                # 确定裁剪中心（优先使用视觉中心，未识别到时使用几何中心）
                center_x = visual_center[0] if visual_center else video_width / 2
                
                # 根据宽高比决定裁剪策略
                if video_width > video_height:
                    # 视频更宽：裁剪左右两侧，保留中间部分
                    # 计算方形宽度范围（以高度为基准）
                    x1 = center_x - (video_height / 2)
                    x2 = center_x + (video_height / 2)
                    
                    # 处理边界：如果裁剪框超出边界，调整到边界
                    if x1 < 0:
                        x1 = 0
                        x2 = video_height
                    elif x2 > video_width:
                        x2 = video_width
                        x1 = video_width - video_height
                    
                    # 裁剪成正方形（保留完整高度）
                    video_clip = video_clip.cropped(x1=x1, y1=0, x2=x2, y2=video_height)
                else:
                    # 视频更高：裁剪上下两侧，保留中间部分
                    # 计算方形高度范围（以宽度为基准）
                    center_y = video_height / 2
                    y1 = center_y - (video_width / 2)
                    y2 = center_y + (video_width / 2)
                    
                    # 处理边界
                    if y1 < 0:
                        y1 = 0
                        y2 = video_width
                    elif y2 > video_height:
                        y2 = video_height
                        y1 = video_height - video_width
                    
                    # 裁剪成正方形（保留完整宽度）
                    video_clip = video_clip.cropped(x1=0, y1=y1, x2=video_width, y2=y2)
        elif game_type == "chunithm":
            # 检查视频宽高比，若非近似16:9则使用填充或裁剪，避免拉伸变形
            target_ar = 16.0 / 9.0
            # 使用当前裁剪/缩放后的尺寸判断
            current_ar = video_width / video_height if video_height > 0 else target_ar
            tolerance = 0.03  # 允许约3%的误差视为近似16:9
            if abs(current_ar - target_ar) / target_ar > tolerance:
                print(f"Video Generator Info: chunithm 视频宽高比 {current_ar:.3f} 与 16:9 差异超出容差，执行适配处理")
                
                # 改进策略：使用填充或裁剪，而不是拉伸变形
                if current_ar > target_ar:
                    # 视频更宽：裁剪左右两侧，保留中间部分
                    target_w = int(round(video_height * target_ar))
                    crop_x1 = int(round((video_width - target_w) / 2))
                    crop_x2 = crop_x1 + target_w
                    video_clip = video_clip.cropped(x1=crop_x1, y1=0, x2=crop_x2, y2=video_height)
                    print(f"  裁剪左右两侧，从宽度 {video_width} 裁剪到 {target_w}")
                else:
                    # 视频更高：裁剪上下两侧，保留中间部分
                    target_h = int(round(video_width / target_ar))
                    crop_y1 = int(round((video_height - target_h) / 2))
                    crop_y2 = crop_y1 + target_h
                    video_clip = video_clip.cropped(x1=0, y1=crop_y1, x2=video_width, y2=crop_y2)
                    print(f"  裁剪上下两侧，从高度 {video_height} 裁剪到 {target_h}")
                
                video_width = video_clip.w
                video_height = video_clip.h

    else:
        print(f"Video Generator Warning:{clip_config['clip_title_name']} 没有对应的视频, 请检查本地资源")
        default_size_map = {
            "maimai": (540/1080, 540/1080),
            "chunithm": (1280/1920, 720/1920)
        }
        size_mul_x, size_mul_y = default_size_map.get(game_type, (540/1080, 540/1080))
        # 创建一个透明的视频片段
        blank_frame = create_blank_image(
            int(size_mul_x * resolution[0]),
            int(size_mul_y * resolution[1])
        )
        video_clip = ImageClip(blank_frame).with_duration(clip_config['duration'])

    # if 'video_position' in clip_config:
    #     pos = clip_config['video_position']
    #     if isinstance(pos, (list, tuple)) and len(pos) == 2:
    #         # 若为相对值（0<val<=1），按分辨率计算；否则视为像素值
    #         if 0 < pos[0] <= 1 and 0 < pos[1] <= 1:
    #             video_pos = (int(pos[0] * resolution[0]), int(pos[1] * resolution[1]))
    #         else:
    #             video_pos = (int(pos[0]), int(pos[1]))

    rel_v_pos_map = {
        "maimai": (0.092, 0.328),
        "chunithm": (0.0422, 0.0583)
    }
    mul_x, mul_y = rel_v_pos_map.get(game_type, rel_v_pos_map["maimai"])
    video_pos = (int(mul_x * resolution[0]), int(mul_y * resolution[1]))

    return video_clip, video_pos


def edit_game_text_clip(game_type, clip_config, resolution, style_config) -> Union[ImageClip, tuple]:
    """
    抽象出的文字处理函数，返回 (ImageClip, position)
    
    使用 TextRenderer 将文字渲染为透明 PNG 图片，然后转换为 MoviePy ImageClip。
    这比直接使用 MoviePy TextClip 提供更好的排版控制和多语言支持。
    """
    # 读取样式配置
    font_path = style_config['asset_paths']['comment_font']
    text_size = style_config['content_text_style']['font_size']
    # 计算文本区域的最大宽度（基于字符数限制）
    inline_max_chara = style_config['content_text_style']['inline_max_chara']
    # 估算：每个中文字符约等于 text_size 像素宽度，乘以字符数得到大概宽度
    # 然后加上边距，确保不会太窄
    text_area_width = max(200, inline_max_chara * text_size)
    
    interline_size = style_config['content_text_style']['interline']
    horizontal_align = style_config['content_text_style']['horizontal_align']
    text_color = style_config['content_text_style']['font_color']
    enable_stroke = style_config['content_text_style']['enable_stroke']
    stroke_color = style_config['content_text_style'].get('stroke_color', None) if enable_stroke else None
    stroke_width = style_config['content_text_style'].get('stroke_width', 0) if enable_stroke else 0

    # 使用 TextRenderer 渲染文字为图片
    style = TextStyle(
        font_path=font_path,
        font_size=text_size,
        color=text_color,
        stroke_color=stroke_color,
        stroke_width=stroke_width
    )
    
    layout = LayoutConfig(
        width=text_area_width,
        auto_height=True,
        padding=(10, 10, 10, 10),
        line_spacing=interline_size,
        horizontal_align=horizontal_align,
        vertical_align="top"
    )
    
    renderer = TextRenderer(style, layout)
    
    # 渲染文字为图片
    text = clip_config.get('text', '')
    text_image = renderer.render(text)
    
    # 转换为 numpy 数组，然后创建 MoviePy ImageClip
    text_array = np.array(text_image)
    txt_clip = ImageClip(text_array).with_duration(clip_config.get('duration', 5))
    
    # 计算文字位置
    rel_t_pos_map = {
        "maimai": (0.54, 0.54),
        "chunithm": (0.76, 0.227)
    }
    mul_x, mul_y = rel_t_pos_map.get(game_type, rel_t_pos_map["maimai"])
    text_pos = (int(mul_x * resolution[0]), int(mul_y * resolution[1]))

    return txt_clip, text_pos


def edit_info_text_clip(clip_config, resolution, style_config) -> Union[ImageClip, tuple]:
    """
    专用于开场/结尾信息介绍片段的文字处理函数，返回 (ImageClip, position)
    
    该函数与 edit_game_text_clip 类似，但使用开场/结尾特定的样式配置。
    """
    # 读取样式配置
    font_path = style_config['asset_paths']['comment_font']
    text_size = style_config['intro_text_style']['font_size']
    inline_max_chara = style_config['intro_text_style']['inline_max_chara']
    text_area_width = max(400, inline_max_chara * text_size)
    
    interline_size = style_config['intro_text_style']['interline']
    horizontal_align = style_config['intro_text_style']['horizontal_align']
    text_color = style_config['intro_text_style']['font_color']
    enable_stroke = style_config['intro_text_style']['enable_stroke']
    stroke_color = style_config['intro_text_style'].get('stroke_color', None) if enable_stroke else None
    stroke_width = style_config['intro_text_style'].get('stroke_width', 0) if enable_stroke else 0

    # 使用 TextRenderer 渲染文字为图片
    style = TextStyle(
        font_path=font_path,
        font_size=text_size,
        color=text_color,
        stroke_color=stroke_color,
        stroke_width=stroke_width
    )
    
    layout = LayoutConfig(
        width=text_area_width,
        auto_height=True,
        padding=(10, 10, 10, 10),
        line_spacing=interline_size * 1.2,
        horizontal_align=horizontal_align,
        vertical_align="top"
    )
    
    renderer = TextRenderer(style, layout)
    
    # 渲染文字为图片
    text = clip_config.get('text', '')
    text_image = renderer.render(text)
    
    # 转换为 numpy 数组，然后创建 MoviePy ImageClip
    text_array = np.array(text_image)
    txt_clip = ImageClip(text_array).with_duration(clip_config.get('duration', 5))
    txt_pos = (int(0.16 * resolution[0]), int(0.18 * resolution[1]))

    return txt_clip, txt_pos


def create_video_segment(
        game_type: str,
        clip_config: dict, 
        style_config: dict, 
        resolution: tuple,
        resources=None
    ):
    print(f"正在合成视频片段: {clip_config['clip_title_name']}")
    
    # 配置底部背景选项
    validate_image_style(clip_config.get('main_image'), game_type, style_config)
    default_bg_path = style_config['asset_paths']['content_bg']
    override_content_bg = style_config['options'].get('override_content_default_bg', False)
    using_video_content_bg = style_config['options'].get('content_use_video_bg', False)

    # 这里仅需要一个纯黑底，直接生成静态帧可绕开 MoviePy 偶发的首帧读取失败。
    black_frame = np.zeros((resolution[1], resolution[0], 3), dtype=np.uint8)
    black_clip = ImageClip(black_frame).with_duration(clip_config['duration'])
    
    # 检查图片资源是否存在
    # 'main_image' == achievement_image
    if 'main_image' in clip_config and clip_config['main_image'] is not None and os.path.exists(clip_config['main_image']):
        main_image_clip = ImageClip(clip_config['main_image']).with_duration(clip_config['duration'])
        main_image_clip = main_image_clip.with_effects([vfx.Resize(width=resolution[0])])
    else:
        print(f"Video Generator Warning: {clip_config['clip_title_name']} 没有对应的成绩图, 请检查成绩图资源是否已生成")
        main_image_clip = ImageClip(create_blank_image(resolution[0], resolution[1])).with_duration(clip_config['duration'])

    if override_content_bg:
        bg_image_path = default_bg_path
    elif 'bg_image' in clip_config and clip_config['bg_image'] is not None and os.path.exists(clip_config['bg_image']):
        bg_image_path = clip_config['bg_image']
    else:
        print(f"Video Generator Warning: {clip_config['clip_title_name']} 没有对应的背景图, 请检查背景图资源是否成功获取，将使用默认背景替代")
        bg_image_path = default_bg_path

    bg_image_clip = ImageClip(bg_image_path).with_duration(clip_config['duration'])
    bg_image_clip = bg_image_clip.with_effects([vfx.Resize(width=resolution[0]), vfx.MultiplyColor(0.8)])  # apply 80% brightness on bg image

    if using_video_content_bg:
        bg_video_path = style_config['asset_paths'].get('content_bg_video', None)
        if bg_video_path and os.path.exists(bg_video_path):
            bg_clip = VideoFileClip(bg_video_path, audio=False)
            if resources is not None:
                resources.enter_context(bg_clip)
            bg_clip = bg_clip.with_effects([vfx.Loop(duration=clip_config['duration']), 
                                              vfx.Resize(width=resolution[0]),
                                              vfx.MultiplyColor(0.8)])  # apply 80% brightness on bg video
        else:
            print(f"Video Generator Warning: 无法加载背景视频，将使用背景图片代替")
            bg_clip = bg_image_clip
    else:
        bg_clip = bg_image_clip

    # 是否自动对齐
    if 'auto_center_align' in clip_config:
        auto_align = clip_config['auto_center_align']
    else:
        auto_align = True
    # 拆分clip处理逻辑到单独的函数
    video_clip, video_pos = edit_game_video_clip(game_type, clip_config, resolution, auto_center_align=auto_align, resources=resources)
    text_clip, text_pos = edit_game_text_clip(game_type, clip_config, resolution, style_config)

    # 叠放剪辑，以生成完整片段
    composite_clip = CompositeVideoClip([
            black_clip.with_position((0, 0)),  # 使用一个pure black的视频作为背景（此背景用于避免透明素材的通道的bug问题）
            bg_clip.with_position((0, 0)),  # 背景图片或视频
            video_clip.with_position((video_pos[0], video_pos[1])),  # 谱面确认视频
            main_image_clip.with_position((0, 0)),  # 成绩图片
            text_clip.with_position((text_pos[0], text_pos[1]))  # 评论文字
        ],
        size=resolution,
        use_bgclip=True  # 必须设置为true，否则其上透明素材的通道会失效（疑似为moviepy2.0的bug）
    )

    if bg_clip is bg_image_clip:
        cache_game_scene(composite_clip, bg_clip, video_clip, video_pos,
                         main_image_clip, text_clip, text_pos)
    return composite_clip.with_duration(clip_config['duration'])


def get_video_preview_frame(game_type, clip_config, style_config, resolution, part="intro") -> Image.Image:
    """ 获取视频片段的预览帧，返回PIL.Image对象 """
    if part in ("intro", "ending"):
        preview_clip = create_info_segment(clip_config, style_config, resolution, section=part)
    elif part == "content":
        preview_clip = create_video_segment(game_type, clip_config, style_config, resolution)
    else:
        raise ValueError(f"不支持的预览片段类型: {part}")

    try:
        # 预览时取 1 秒帧；若片段更短，则钳制到片段末尾前，避免触发 MoviePy 的误导性首帧错误。
        preview_time = max(0, min(1, preview_clip.duration - (1 / 30)))
        frame = preview_clip.get_frame(t=preview_time)
        pil_img = Image.fromarray(frame.astype("uint8"))
        return pil_img
    finally:
        preview_clip.close()



def add_clip_with_transition(clips, new_clip, set_start=False, trans_time=1):
    """
    添加新片段到片段列表中，并处理转场效果
    
    Args:
        clips (list): 现有片段列表
        new_clip: 要添加的新片段
        trans_time (float): 转场时长
        set_start (bool): 是否设置开始时间（用于主要视频片段）
    """
    if len(clips) == 0:
        clips.append(new_clip)
        return
    
    # 对主要视频片段设置开始时间
    if set_start:
        new_clip = new_clip.with_start(clips[-1].end - trans_time)

    # 为前一个片段添加渐出效果
    clips[-1] = clips[-1].with_effects([
            vfx.CrossFadeOut(duration=trans_time),
            afx.AudioFadeOut(duration=trans_time)
        ])

    # 为新片段添加渐入效果
    new_clip = new_clip.with_effects([
            vfx.CrossFadeIn(duration=trans_time),
            afx.AudioFadeIn(duration=trans_time)
        ])
    
    clips.append(new_clip)


def create_full_video(game_type: str, style_config: dict, resolution: tuple,
                      main_configs: list, 
                      intro_configs: list = None, ending_configs: list = None,
                      auto_add_transition=True, trans_time=1, full_last_clip=False, resources=None):
    """ 创建完整视频的 Moviepy Clip，包含开场、主要视频片段和结尾片段 """
    clips = []
    ending_clips = []

    # 处理开场片段
    if intro_configs:
        print(f"处理开场片段，共 {len(intro_configs)} 个")
        for idx, clip_config in enumerate(intro_configs):
            print(f"开场片段 {idx + 1}: 配置键 = {list(clip_config.keys())}")
            clip = create_info_segment(clip_config, style_config, resolution, resources=resources)
            clip = normalize_audio_volume(clip)
            add_clip_with_transition(clips, clip, 
                                    set_start=True, 
                                    trans_time=trans_time)

    combined_start_time = 0

    # 处理主要视频片段
    for clip_config in main_configs:
        # 判断是否是最后一个片段
        if main_configs.index(clip_config) == len(main_configs) - 1 and full_last_clip:
            start_time = clip_config['start']
            # 获取原始视频的长度（不是配置文件中配置的duration）
            with VideoFileClip(clip_config['video']) as source_clip:
                full_clip_duration = source_clip.duration - 5
            # 修改配置文件中的duration，因此下面创建视频片段时，会使用加长版duration
            clip_config['duration'] = full_clip_duration - start_time
            clip_config['end'] = full_clip_duration

            clip = create_video_segment(game_type, clip_config, style_config, resolution, resources)
            clip = normalize_audio_volume(clip)

            combined_start_time = clips[-1].end - trans_time
            ending_clips.append(clip)     
        else:
            clip = create_video_segment(game_type, clip_config, style_config, resolution, resources)
            clip = normalize_audio_volume(clip)

            add_clip_with_transition(clips, clip, 
                                    set_start=True, 
                                    trans_time=trans_time)

    # 处理结尾片段
    if ending_configs:
        for clip_config in ending_configs:
            clip = create_info_segment(clip_config, style_config, resolution, section="ending", resources=resources)
            clip = normalize_audio_volume(clip)
            if full_last_clip:
                ending_clips.append(clip)
            else:
                add_clip_with_transition(clips, clip, 
                                        set_start=True, 
                                        trans_time=trans_time)

    if full_last_clip and len(ending_clips) > 0:
        clips.append(get_combined_ending_clip(ending_clips, combined_start_time, trans_time))

    print(f"视频片段总数: {len(clips)}")
    for idx, clip in enumerate(clips):
        start_time = getattr(clip, 'start', 0)
        print(f"  片段 {idx + 1}: 时长 {clip.duration:.2f}秒, 开始时间 {start_time:.2f}秒")

    if auto_add_transition:
        # 使用 CompositeVideoClip 处理带转场效果的片段
        # 注意：所有片段必须正确设置 start 时间
        final_clip = CompositeVideoClip(clips)
        print(f"最终视频时长: {final_clip.duration:.2f}秒")
        return final_clip
    else:
        return concatenate_videoclips(clips)  # 该方法不会添加转场效果，即使设置了trans_time


def sort_video_files(files):
    """
    对视频文件按照文件名开头的数字索引进行排序
    例如: "0_xxx.mp4", "1_xxx.mp4", "2_xxx.mp4" 等
    """
    def get_sort_key(filename):
        try:
            # 获取文件名（不含扩展名）中第一个下划线前的数字
            number = int(os.path.splitext(filename)[0].split('_')[0])
            return number
        except (ValueError, IndexError):
            print(f"Error: 无法从文件名解析索引: {filename}")
            return float('inf')  # 将无效文件排到最后
    
    # 直接按照数字索引排序
    return sorted(files, key=get_sort_key)


def combine_full_video_from_existing_clips(video_clips: list, resolution, trans_time=1):
    """ 从已有的视频片段中合成完整视频，需要按照列表顺序传入每个视频片段的路径，添加moviepy转场效果  """
    clips = []

    for video_clip in video_clips:
        clip = VideoFileClip(video_clip)
        clip = normalize_audio_volume(clip)
        if len(clips) == 0:
            clips.append(clip)
        else:
            # 为前一个片段添加音频渐出效果
            clips[-1] = clips[-1].with_audio_fadeout(trans_time)
            # 为当前片段添加音频渐入效果和视频渐入效果
            current_clip = clip.with_audio_fadein(trans_time).with_crossfadein(trans_time)
            # 设置片段开始时间
            clips.append(current_clip.with_start(clips[-1].end - trans_time))

    final_video = CompositeVideoClip(clips, size=resolution)
    return final_video


def gene_pure_black_video(output_path, duration, resolution):
    """
    生成一个纯黑色的视频，输出保存到output_path
    """
    black_frame = create_blank_image(resolution[0], resolution[1], color=(0, 0, 0, 1))
    clip = ImageClip(black_frame).with_duration(duration)
    clip.write_videofile(output_path, fps=30)


def get_combined_ending_clip(ending_clips, combined_start_time, trans_time):
    """合并最后一个主要视频的片段与结尾，使用统一音频（实验性功能）"""

    if len(ending_clips) < 2:
        print("Warning: 没有足够的结尾片段，将只保留最终片段")
        return ending_clips[0].with_start(combined_start_time).with_effects([
            vfx.CrossFadeIn(duration=trans_time),
            afx.AudioFadeIn(duration=trans_time),
            vfx.CrossFadeOut(duration=trans_time),
            afx.AudioFadeOut(duration=trans_time)
        ])
    
    # 获得最终片段
    b1_clip = ending_clips[0]
    # 获得结尾片段组
    ending_comment_clips = ending_clips[1:]

    # 取出最终片段的音频
    combined_clip_audio = b1_clip.audio
    b1_clip = b1_clip.without_audio()

    # 计算需要从最终片段结尾截取的时间
    ending_full_duration = sum([clip.duration for clip in ending_comment_clips])

    if ending_full_duration > b1_clip.duration:
        print(f"Warning: 最终片段的长度不足，FULL_LAST_CLIP选项将无效化！")
        return CompositeVideoClip(ending_clips).with_start(combined_start_time).with_effects([
            vfx.CrossFadeIn(duration=trans_time),
            afx.AudioFadeIn(duration=trans_time),
            vfx.CrossFadeOut(duration=trans_time),
            afx.AudioFadeOut(duration=trans_time)
        ])

    # 将ending_clip的时间提前到b1片段的结尾，并裁剪最终片段
    b1_clip = b1_clip.subclipped(start_time=b1_clip.start, end_time=b1_clip.end - ending_full_duration)
    # 裁剪ending_comment_clips
    for i in range(len(ending_comment_clips)):
        if i == 0:
            ending_comment_clips[i] = ending_comment_clips[i].with_start(b1_clip.end)
        else:
            ending_comment_clips[i] = ending_comment_clips[i].with_start(ending_comment_clips[i-1].end)

    full_list = [b1_clip] + ending_comment_clips
    # for clip in full_list:
    #     print(f"Combined Ending Clip: clip的开始时间：{clip.start}, 结束时间：{clip.end}")

    # 将最终片段与ending_clip合并
    combined_clip = CompositeVideoClip(full_list)
    print(f"Video Generator: b1_clip_audio_len: {combined_clip_audio.duration}, combined_clip_len: {combined_clip.duration}")
    # 设置combined_clip的音频为原最终片段的音频（二者长度应该相同）
    combined_clip = combined_clip.with_audio(combined_clip_audio)
    # 设置combined_clip的开始时间
    combined_clip = combined_clip.with_start(combined_start_time)
    # 设置结尾淡出到黑屏
    combined_clip = combined_clip.with_effects([
        vfx.CrossFadeIn(duration=trans_time),
        afx.AudioFadeIn(duration=trans_time),
        vfx.CrossFadeOut(duration=trans_time),
        afx.AudioFadeOut(duration=trans_time)
    ])
    
    return combined_clip


def render_all_video_clips(game_type: str, style_config: dict, main_configs: list,
                           video_output_path: str, video_res: tuple, video_bitrate: str,
                           video_fps: int = 60,
                           intro_configs: list = None, ending_configs: list = None,
                           auto_add_transition=True, trans_time=1, force_render=False,
                           use_gpu_accel: bool = None, progress_callback=None, taichi_backend=None):
    """ 渲染所有视频片段，并按照clip_title_name输出到指定路径文件。
        当 use_gpu_accel=True 时使用 Taichi GPU + FFmpeg 硬件编码加速。
        当 use_gpu_accel=None 时从 global_config 读取配置。
    """
    # 检查是否启用 GPU 加速
    if use_gpu_accel is None:
        from utils.PageUtils import read_global_config
        use_gpu_accel = read_global_config().get('USE_GPU_ACCEL', False)

    if use_gpu_accel:
        try:
            from utils.TaichiAccel import init_taichi, is_available
            if taichi_backend is None:
                from utils.PageUtils import read_global_config
                taichi_backend = read_global_config().get('TAICHI_BACKEND', 'auto')
            init_taichi(taichi_backend)
            if is_available():
                from utils.AccelRenderer import render_all_clips_accel
                print("=" * 60)
                print("🚀 使用 GPU 加速渲染模式 (Taichi + FFmpeg 硬件编码)")
                print("=" * 60)
                render_all_clips_accel(
                    game_type=game_type,
                    style_config=style_config,
                    main_configs=main_configs,
                    video_output_path=video_output_path,
                    video_res=video_res,
                    video_bitrate=video_bitrate,
                    intro_configs=intro_configs,
                    ending_configs=ending_configs,
                    auto_add_transition=auto_add_transition,
                    trans_time=trans_time,
                    force_render=force_render,
                    fps=video_fps,
                    progress_callback=progress_callback
                )
                return
            else:
                print("[VideoUtils] Taichi 初始化失败，回退到 CPU 渲染")
        except ImportError:
            print("[VideoUtils] Taichi 未安装，回退到 CPU 渲染")

    vfile_prefix = 0
    rendered_names = []

    def modify_and_rend_clip(clip, config, prefix, auto_add_transition, trans_time, override_clip_name=None, section="content"):
        if override_clip_name:
            clip_title_name = override_clip_name
        else:
            clip_title_name = config.get('clip_title_name', "clip")
        clip_title_name = remove_invalid_chars(clip_title_name)  # clip_title_name作为输出文件名的一部分，需要进行清洗，去除不合法字符
        output_file = os.path.join(video_output_path, f"{prefix}_{clip_title_name}.mp4")
        rendered_names.append(os.path.basename(output_file))

        recipe = clip_recipe(game_type, style_config, config, section, video_res,
                             video_fps, video_bitrate, [auto_add_transition, trans_time], "cpu")
        if not force_render and clip_is_current(output_file, recipe):
            print(f"视频片段配置未变化，跳过：{output_file}")
            clip.close()
            return
        temporary = os.path.join(video_output_path, f".render-{uuid4().hex}.mp4")
        try:
            clip = normalize_audio_volume(clip)
            if auto_add_transition:
                clip = clip.with_effects([
                    vfx.FadeIn(duration=trans_time), vfx.FadeOut(duration=trans_time),
                    afx.AudioFadeIn(duration=trans_time), afx.AudioFadeOut(duration=trans_time)])
            clip.write_videofile(temporary, fps=video_fps, threads=4, preset='ultrafast',
                                 bitrate=video_bitrate, audio_codec='aac')
            clip.close()
            os.replace(temporary, output_file)
            record_clip_recipe(output_file, recipe)
        finally:
            clip.close()
            if os.path.exists(temporary):
                os.unlink(temporary)


    if intro_configs:
        for clip_config in intro_configs:
            clip = create_info_segment(clip_config, style_config, video_res)
            modify_and_rend_clip(clip, clip_config, vfile_prefix, auto_add_transition, trans_time, override_clip_name="INTRO", section="intro")
            vfile_prefix += 1

    for clip_config in main_configs:
        clip = create_video_segment(game_type, clip_config, style_config, video_res)
        modify_and_rend_clip(clip, clip_config, vfile_prefix, auto_add_transition, trans_time)

        vfile_prefix += 1

    if ending_configs:
        for clip_config in ending_configs:
            clip = create_info_segment(clip_config, style_config, video_res, section="ending")
            modify_and_rend_clip(clip, clip_config, vfile_prefix, auto_add_transition, trans_time, override_clip_name="ENDING", section="ending")
            vfile_prefix += 1

    record_clip_order(video_output_path, rendered_names)


def render_one_video_clip(
        game_type: str,
        config: dict, 
        style_config: dict, 
        video_output_path: str, video_res: tuple, video_bitrate: str,
        video_file_name: str=None,
        video_fps: int = 60
    ):
    """ 根据一条配置合成单个视频片段，并保存到指定路径的文件 """
    if not video_file_name:
        video_file_name = f"{remove_invalid_chars(config['clip_title_name'])}.mp4"
    print(f"正在合成视频片段: {video_file_name}")
    try:
        clip = create_video_segment(game_type, config, style_config, video_res)
        clip.write_videofile(os.path.join(video_output_path, video_file_name), 
                             fps=video_fps, threads=4, preset='ultrafast', bitrate=video_bitrate)
        clip.close()
        return {"status": "success", "info": f"合成视频片段{video_file_name}成功"}
    except Exception as e:
        from utils.diagnostics import capture_exception
        capture_exception(e, '合成视频片段')
        return {"status": "error", "info": f"合成视频片段 {video_file_name} 失败。{user_error(e)}"}


def render_complete_full_video(
        username: str,
        game_type: str,
        style_config: dict, 
        main_configs: list, 
        video_output_path: str, 
        intro_configs: list=None, ending_configs: list=None,
        video_res: tuple = (1920, 1080), video_bitrate: str = "4000k",
        video_fps: int = 60,
        video_trans_enable: bool = True, video_trans_time: float = 1.0, full_last_clip: bool = False,
        use_gpu_accel: bool = None, use_baked_fade: bool = None, progress_callback=None,
        force_render: bool = False, taichi_backend=None, allow_native_cuda=False, nvenc_preset="p4",
        fallback_callback=None):
    """ 根据完整配置合成完整视频，并保存到指定路径的文件。
        allow_native_cuda: 显式尝试实验性 NVIDIA 完整导出。已有编号片段优先复用。
        fallback_callback: 切换到常规路线前，告知界面原因和即将使用的模式。
        nvenc_preset: 零拷贝导出的 NVENC 预设，p4 为均衡，p1 为速度优先。
        use_baked_fade: 已废弃，仅为兼容旧调用保留。
        force_render: 是否覆盖已存在的 GPU 渲染片段，默认保留并跳过同名片段。
    """
    # 检查是否启用 GPU 加速
    if use_gpu_accel is None:
        from utils.PageUtils import read_global_config
        use_gpu_accel = read_global_config().get('USE_GPU_ACCEL', False)

    fallback_reason = None

    def notify_fallback(message):
        nonlocal fallback_reason
        fallback_reason = message
        print(message)
        if fallback_callback is not None:
            fallback_callback(message)

    if use_gpu_accel:
        from utils.PathUtils import resolve_game_video
        assets = Path.cwd()
        main_configs = [dict(cfg, video=resolve_game_video(cfg.get('video'), assets)) for cfg in main_configs or []]
        if taichi_backend is None:
            from utils.PageUtils import read_global_config
            taichi_backend = read_global_config().get('TAICHI_BACKEND', 'auto')
        if allow_native_cuda and taichi_backend in ('auto', 'cuda'):
            from utils import CudaExport
            directory = Path(video_output_path)
            reuse = not force_render and any(p.name.partition('_')[0].isdigit() for p in directory.glob('*_*.mp4'))
            if reuse:
                notify_fallback("检测到已有编号片段，使用常规逐段渲染与拼接来复用缓存。")
            else:
                try:
                    if game_type != "maimai" or full_last_clip or style_config.get('options', {}).get('content_use_video_bg'):
                        raise CudaExport.Unsupported("当前游戏、动态曲目背景或完整末曲设置需要常规合成")
                    if not CudaExport.available():
                        raise CudaExport.Unsupported("未找到 Windows x64 NVIDIA 驱动或随包合成器")
                    job = dict(style=style_config, main=main_configs, intro=intro_configs, ending=ending_configs)
                    stats = CudaExport.render(
                        job, assets, directory / f"{username}_FULL_VIDEO.mp4", video_res, video_fps,
                        video_trans_time if video_trans_enable else 0, video_bitrate,
                        get_ffmpeg_binary("ffmpeg"), get_ffmpeg_binary("ffprobe"),
                        progress=progress_callback, preset=nvenc_preset)
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    from utils.diagnostics import capture_exception
                    capture_exception(exc, 'NVIDIA 导出回退')
                    notify_fallback(f"实验性 NVIDIA 导出未完成：{user_error(exc)} 正在改用常规 CPU 导出，预计耗时更长。")
                    use_gpu_accel = False
                else:
                    info = (f"NVIDIA 零拷贝导出完成（{nvenc_preset.upper()}），{stats['frames']} 帧，"
                            f"总耗时 {stats['elapsed_s']:.2f} 秒（{stats['export_fps']:.1f} fps）")
                    print(f"[GPU] {info}")
                    return {"status": "success", "renderer": "native_cuda", "info": info}

    if use_gpu_accel:
        try:
            from utils.TaichiAccel import init_taichi, is_available
            try:
                init_taichi(taichi_backend)
                taichi_ready = is_available()
            except RuntimeError as exc:
                if not fallback_reason:
                    raise
                notify_fallback(f"常规 Taichi 无法初始化：{exc}。正在改用 CPU 导出，预计耗时更长。")
                taichi_ready = False
            else:
                if not taichi_ready:
                    notify_fallback("常规 Taichi 后端不可用，正在改用 CPU 导出，预计耗时更长。")
            if taichi_ready:
                from utils.AccelRenderer import render_all_clips_accel, detect_hw_encoder
                print("=" * 60)
                print("🚀 使用 GPU 加速完整视频生成模式")
                print("=" * 60)
                t_total_start = time.perf_counter()

                # 检测硬件编码器
                hw_codec, hw_codec_name = detect_hw_encoder()

                # 第一步：渲染未烘焙转场的标准片段。转场由后续 FFmpeg island 管线完成。
                t_step = time.perf_counter()
                render_all_clips_accel(
                    game_type=game_type,
                    style_config=style_config,
                    main_configs=main_configs,
                    video_output_path=video_output_path,
                    video_res=video_res,
                    video_bitrate=video_bitrate,
                    intro_configs=intro_configs,
                    ending_configs=ending_configs,
                    auto_add_transition=False,
                    trans_time=video_trans_time,
                    force_render=force_render,
                    fps=video_fps,
                    progress_callback=progress_callback
                )
                print(f"[Timer] 步骤1 - 渲染所有片段耗时: {time.perf_counter() - t_step:.2f}s")

                # 第二步：低内存拼接
                t_step = time.perf_counter()
                if video_trans_enable:
                    print(f"[GPU] 转场模式: transition island xfade + concat + {hw_codec_name}")
                    output_file = combine_full_video_xfade_islands(
                        video_output_path,
                        trans_time=video_trans_time,
                        codec=hw_codec,
                        bitrate=video_bitrate,
                        video_fps=video_fps, video_res=video_res
                    )
                    print(f"[Timer] 步骤2 - 视频拼接(transition island)耗时: {time.perf_counter() - t_step:.2f}s")
                else:
                    print("[GPU] 无转场模式: 直接流拷贝拼接")
                    output_file = combine_full_video_direct(
                        video_output_path,
                        auto_add_transition=False,
                        trans_time=video_trans_time,
                        video_fps=video_fps
                    )
                    print(f"[Timer] 步骤2 - 视频拼接(流拷贝)耗时: {time.perf_counter() - t_step:.2f}s")

                # 第三步：音频均衡化 + 重命名
                t_step = time.perf_counter()
                final_path = os.path.join(video_output_path, f"{username}_FULL_VIDEO.mp4")
                _normalize_video_audio(output_file, final_path)
                print(f"[Timer] 步骤3 - 音频均衡化耗时: {time.perf_counter() - t_step:.2f}s")

                t_total = time.perf_counter() - t_total_start
                print(f"[Timer] ============================================")
                print(f"[Timer] 完整视频生成总耗时: {t_total:.2f}s")
                print(f"[Timer] ============================================")
                print(f"[AccelRenderer] ✓ 完整视频生成完成: {final_path}")
                return {"status": "success", "renderer": "taichi", "fallback_reason": fallback_reason,
                        "info": f"已使用常规 Taichi 逐段渲染与拼接完成导出（编码器：{hw_codec_name}）"}
        except ImportError:
            notify_fallback("常规 Taichi 组件不可用，正在改用 CPU 导出，预计耗时更长。")

    # CPU 渲染回退路径
    print(f"正在合成完整视频...")
    temporary_output = os.path.join(video_output_path, f'.render-full-{uuid4().hex}.mp4')
    resources = ExitStack()
    try:
        final_video = create_full_video(
            game_type=game_type,
            style_config=style_config,
            main_configs=main_configs,
            intro_configs=intro_configs,
            ending_configs=ending_configs,
            resolution=video_res,
            auto_add_transition=video_trans_enable,
            trans_time=video_trans_time,
            full_last_clip=full_last_clip,
            resources=resources
        )
        resources.enter_context(final_video)
        # 使用 CPU 渲染，质量设为 balanced (medium preset)
        output_file = os.path.join(video_output_path, f"{username}_FULL_VIDEO.mp4")
        
        print("=" * 60)
        print("使用 CPU 渲染模式 (balanced 质量)")
        print("=" * 60)
        print(f"输出文件: {output_file}")
        print(f"视频比特率: {video_bitrate}")
        print("=" * 60)
        
        if video_trans_enable and not full_last_clip:
            final_video = opaque_export(final_video, video_trans_time)
        final_video.write_videofile(
            temporary_output,
            fps=video_fps,
            threads=12,  # CPU模式使用多线程
            codec='libx264',
            preset='medium',  # balanced 质量：medium preset
            bitrate=video_bitrate,
            audio_codec='aac',
            audio_bitrate='192k',
            logger='bar'
        )
        print("✓ CPU 渲染完成")
        from utils.media_probe import probe_media
        probe_media(temporary_output)
        os.replace(temporary_output, output_file)
        return {"status": "success", "renderer": "moviepy_cpu", "fallback_reason": fallback_reason,
                "info": "已使用常规 CPU 模式完成完整视频导出。"}
    except Exception as e:
        from utils.diagnostics import capture_exception
        capture_exception(e, 'CPU完整视频')
        print(f"Error: 合成完整视频时发生异常: {traceback.format_exc()}")
        return {"status": "error", "info": user_error(e)}
    finally:
        resources.close()
        if os.path.exists(temporary_output):
            os.remove(temporary_output)



def combine_full_video_direct(video_clip_path, auto_add_transition=False, trans_time=1,
                              codec=None, bitrate="5000k", video_fps=60):
    """ 
        拼接指定文件夹下的所有视频片段，生成最终视频文件
        片段需要具有正确的命名格式(0_xxx, 1_xxx, ...)以确保正确排序
        当 auto_add_transition=True 时使用 FFmpeg xfade 添加转场效果
        codec/bitrate: 可选硬件编码器参数，传递给 xfade 拼接
    """
    print("[Info] --------------------开始拼接视频-------------------")
    t_concat_start = time.perf_counter()
    # 仅匹配编号前缀的片段文件，排除 final_output.mp4 / *_FULL_VIDEO.mp4 等
    import re
    sorted_files = ordered_clip_files(video_clip_path)
    
    if not sorted_files:
        raise ValueError("Error: 没有有效的视频片段文件！")
    print(f"[Timer] 拼接: 找到 {len(sorted_files)} 个片段")

    output_path = os.path.join(video_clip_path, "final_output.mp4")

    if auto_add_transition and len(sorted_files) > 1 and trans_time > 0:
        return combine_full_video_xfade_islands(video_clip_path, trans_time=trans_time,
                                               codec=codec, bitrate=bitrate, video_fps=video_fps)
    from utils.media_probe import probe_media
    from utils.diagnostics import capture_exception
    folder = Path(video_clip_path).resolve()
    pending = folder / f'.concat-{uuid4().hex}.mp4'
    listing = folder / f'.concat-{uuid4().hex}.txt'
    try:
        inputs = [str(folder / name) for name in sorted_files]
        for path in inputs:
            probe_media(path)
        _concat_island_segments(inputs, str(listing), str(pending), video_fps,
                                trim_audio_to_video=True)
        probe_media(pending)
        os.replace(pending, output_path)
        print(f"[Timer] 拼接(concat)总耗时: {time.perf_counter() - t_concat_start:.2f}s")
        return output_path
    except Exception as exc:
        capture_exception(exc, '无转场拼接')
        raise
    finally:
        pending.unlink(missing_ok=True)
        listing.unlink(missing_ok=True)


def _normalize_video_audio(input_path: str, output_path: str):
    """对完整视频进行音频均衡化（单次 FFmpeg loudnorm，与 CPU 路径的 RMS 归一化效果近似）"""
    from utils.media_probe import probe_media
    from utils.diagnostics import current_report
    from uuid import uuid4
    temporary_output = os.path.join(os.path.dirname(os.path.abspath(output_path)), f'.normalize-{uuid4().hex}.mp4')
    try:
        t_norm = time.perf_counter()
        cmd = [
            get_ffmpeg_binary('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'warning',
            '-i', input_path,
            '-c:v', 'copy',
            '-af', 'loudnorm=I=-20:TP=-1.5:LRA=11,aresample=48000:first_pts=0,asetpts=N/SR/TB',
            '-c:a', 'aac', '-b:a', '192k',
            '-ar', '48000',
            temporary_output
        ]
        try:
            _run_subprocess_checked(cmd, '最终音频均衡化')
            probe_media(temporary_output)
        except Exception as exc:
            current_report().exception(exc, '最终音频均衡化回退')
            # Validate and copy the original before publishing; never accept a partial encode.
            probe_media(input_path)
            shutil.copy2(input_path, temporary_output)
        os.replace(temporary_output, output_path)
        if os.path.exists(input_path) and input_path != output_path:
            os.remove(input_path)
        print(f"[AccelRenderer] ✓ 音频均衡化完成 (耗时 {time.perf_counter() - t_norm:.2f}s)")
    finally:
        if os.path.exists(temporary_output):
            os.remove(temporary_output)


def _get_video_duration(filepath: str) -> float:
    """使用 ffprobe 获取视频时长"""
    cmd = [
        get_ffmpeg_binary('ffprobe'), '-v', 'error',
        '-show_entries', 'format=duration',
        '-of', 'default=noprint_wrappers=1:nokey=1',
        filepath
    ]
    result = _run_subprocess_checked(cmd, "读取视频时长")
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0


def _format_seconds(value: float) -> str:
    return f"{max(0.0, float(value)):.6f}"


def _run_subprocess_checked(cmd: list, stage: str):
    from utils.diagnostics import execute
    return execute(cmd, stage)


def _get_libx264_encoder_args():
    return ['-c:v', 'libx264', '-preset', 'fast', '-crf', '18']


def _get_encoder_args_with_fallback(codec: str, bitrate: str, force_software: bool = False) -> list:
    if force_software or not codec or codec == 'libx264':
        return _get_libx264_encoder_args()
    try:
        from utils.AccelRenderer import get_ffmpeg_encoder_args
        return get_ffmpeg_encoder_args(codec, bitrate)
    except ImportError:
        return _get_libx264_encoder_args()


def _run_ffmpeg_encode_with_fallback(cmd_prefix: list, output_path: str,
                                     codec: str, bitrate: str, stage: str,
                                     audio_args: list = None):
    from utils.diagnostics import current_report
    report = current_report()
    disabled = report.manifest.setdefault('disabled_encoders', [])
    attempts = []
    if codec and codec != 'libx264' and codec not in disabled:
        attempts.append((codec, _get_encoder_args_with_fallback(codec, bitrate)))
    attempts.append(('libx264', _get_libx264_encoder_args()))

    last_error = None
    used_codecs = set()
    for codec_name, encoder_args in attempts:
        if codec_name in used_codecs:
            continue
        used_codecs.add(codec_name)
        if os.path.exists(output_path):
            os.remove(output_path)
        cmd = cmd_prefix + encoder_args + (audio_args or [
            '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
        ]) + [
            output_path
        ]
        try:
            _run_subprocess_checked(cmd, f"{stage} ({codec_name})")
            if codec_name != codec and codec and codec != 'libx264':
                print(f"[Info] {stage}: 硬件编码失败后已回退 libx264")
            return
        except RuntimeError as e:
            last_error = e
            if codec_name != 'libx264':
                last_attempt = report.manifest['attempts'][-1] if report.manifest['attempts'] else {}
                if last_attempt.get('category') in {'driver', 'unsupported_device', 'encoder_missing'}:
                    if codec_name not in disabled:
                        disabled.append(codec_name)
                        report.note('task_encoder_disabled', {'codec': codec_name, 'reason': last_attempt.get('category')})
                print(f"[Warning] {stage}: {codec_name} 编码失败，尝试回退 libx264")
                continue
            raise
    if last_error:
        raise last_error


def _render_xfade_body_segment(input_path: str, start: float, duration: float,
                               output_path: str, codec: str, bitrate: str,
                               video_fps: int, stage: str, resolution=None):
    from utils.media_probe import probe_media, normalized_video, normalized_audio
    info = probe_media(input_path)
    resolution = resolution or (info['video']['width'], info['video']['height'])
    filter_complex = (normalized_video(0, start, duration, video_fps, resolution, 'v') + ';' +
                      normalized_audio(0, start, duration, bool(info['audio']), 'a'))
    cmd_prefix = [
        get_ffmpeg_binary('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'warning',
        '-i', input_path,
        '-filter_complex', filter_complex,
        '-map', '[v]', '-map', '[a]'
    ]
    _run_ffmpeg_encode_with_fallback(cmd_prefix, output_path, codec, bitrate, stage,
                                    ['-c:a', 'pcm_s16le', '-ar', '48000'])


def _render_xfade_transition_segment(left_path: str, right_path: str,
                                     left_start: float, duration: float,
                                     output_path: str, codec: str, bitrate: str,
                                     video_fps: int, stage: str, resolution=None):
    from utils.media_probe import probe_media, normalized_video, normalized_audio
    left, right = probe_media(left_path), probe_media(right_path)
    resolution = resolution or (left['video']['width'], left['video']['height'])
    duration_s = _format_seconds(duration)
    filter_complex = (
        normalized_video(0, left_start, duration, video_fps, resolution, 'v0') + ';' +
        normalized_video(1, 0, duration, video_fps, resolution, 'v1') + ';' +
        f"[v0][v1]xfade=transition=fade:duration={duration_s}:offset=0,"
        f"format=yuv420p,settb=AVTB[vout];"
        + normalized_audio(0, left_start, duration, bool(left['audio']), 'a0') + ';'
        + normalized_audio(1, 0, duration, bool(right['audio']), 'a1') + ';' +
        f"[a0][a1]acrossfade=d={duration_s}:c1=tri:c2=tri,"
        f"aresample=48000:async=1:first_pts=0,asetpts=N/SR/TB[aout]"
    )
    cmd_prefix = [
        get_ffmpeg_binary('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'warning',
        '-i', left_path, '-i', right_path,
        '-filter_complex', filter_complex,
        '-map', '[vout]', '-map', '[aout]'
    ]
    _run_ffmpeg_encode_with_fallback(cmd_prefix, output_path, codec, bitrate, stage,
                                    ['-c:a', 'pcm_s16le', '-ar', '48000'])


def _concat_island_segments(segment_paths: list, list_file: str, output_path: str,
                            video_fps: int, trim_audio_to_video: bool = False):
    with open(list_file, 'w', encoding='utf-8') as f:
        for path in segment_paths:
            safe_path = os.path.abspath(path).replace('\\', '/').replace("'", "'\\''")
            f.write(f"file '{safe_path}'\n")

    # 视频可流拷贝，音频必须整体重编码一次。island 中间产物使用 PCM 音轨（MKV），
    # 避免各段独立 AAC 编码的 priming/padding 在拼接边界产生静音卡顿。
    audio_dir = None
    try:
        if trim_audio_to_video:
            # 普通 MP4 片段仍是独立 AAC 编码，解码时尾部 padding 会超出视频时长；
            # 先逐段把音频裁到视频时长并转成 PCM，再由 concat 统一编码一次。
            from utils.media_probe import probe_media
            audio_dir = os.path.join(os.path.dirname(os.path.abspath(output_path)),
                                     f'.concat-audio-{uuid4().hex}')
            os.makedirs(audio_dir, exist_ok=True)
            audio_list_file = os.path.join(audio_dir, 'audio_list.txt')
            with open(audio_list_file, 'w', encoding='utf-8') as audio_list:
                for index, path in enumerate(segment_paths):
                    info = probe_media(path)
                    duration = float(info['duration'])
                    wav_path = os.path.join(audio_dir, f'{index:04d}.wav')
                    if info.get('audio'):
                        trim_cmd = [
                            get_ffmpeg_binary('ffmpeg'), '-y', '-nostdin', '-hide_banner',
                            '-loglevel', 'warning', '-i', path, '-vn',
                            '-af', f'aresample=48000,apad,atrim=duration={duration:.6f},asetpts=N/SR/TB',
                            '-ac', '2', '-ar', '48000', '-c:a', 'pcm_s16le', wav_path
                        ]
                    else:
                        trim_cmd = [
                            get_ffmpeg_binary('ffmpeg'), '-y', '-nostdin', '-hide_banner',
                            '-loglevel', 'warning', '-f', 'lavfi',
                            '-i', 'anullsrc=r=48000:cl=stereo', '-t', f'{duration:.6f}',
                            '-c:a', 'pcm_s16le', wav_path
                        ]
                    _run_subprocess_checked(trim_cmd, "拼接前裁剪片段音频")
                    safe_wav = os.path.abspath(wav_path).replace('\\', '/').replace("'", "'\\''")
                    audio_list.write(f"file '{safe_wav}'\n")
            copy_cmd = [
                get_ffmpeg_binary('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'warning',
                '-f', 'concat', '-safe', '0', '-i', list_file,
                '-f', 'concat', '-safe', '0', '-i', audio_list_file,
                '-map', '0:v:0', '-map', '1:a:0',
                '-c:v', 'copy',
                '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
                output_path
            ]
        else:
            copy_cmd = [
                get_ffmpeg_binary('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'warning',
                '-f', 'concat', '-safe', '0',
                '-i', list_file,
                '-c:v', 'copy',
                '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
                output_path
            ]
        try:
            _run_subprocess_checked(copy_cmd, "transition island 最终 concat")
            return
        except RuntimeError as e:
            print(f"[Warning] 最终 concat 音轨重编码失败，将回退全量重编码: {e}")
    finally:
        if audio_dir and os.path.isdir(audio_dir):
            shutil.rmtree(audio_dir, ignore_errors=True)

    reencode_cmd = [
        get_ffmpeg_binary('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'warning',
        '-f', 'concat', '-safe', '0',
        '-i', list_file,
        '-vf', f'fps={video_fps},format=yuv420p',
        '-c:v', 'libx264', '-preset', 'fast', '-crf', '18',
        '-c:a', 'aac', '-b:a', '192k', '-ar', '48000',
        output_path
    ]
    _run_subprocess_checked(reencode_cmd, "transition island 最终 concat 重编码")


def combine_full_video_xfade_islands(video_clip_path: str, trans_time: float = 1,
                                     codec: str = None, bitrate: str = "5000k",
                                     video_fps: int = 60,
                                     temp_dir_name: str = "xfade_islands_tmp", video_res=None):
    """低内存 xfade 拼接：每次只处理相邻两个片段的转场窗口，再 concat。

    此函数服务于 GPU 渲染路线，内部仅调用 FFmpeg/FFprobe，不依赖 MoviePy。
    """
    print("[Info] --------------------开始 transition island 低内存拼接-------------------")
    t_concat_start = time.perf_counter()
    import re

    sorted_files = ordered_clip_files(video_clip_path)
    if not sorted_files:
        raise ValueError("Error: 没有有效的视频片段文件！")
    if len(sorted_files) == 1 or trans_time <= 0:
        return combine_full_video_direct(video_clip_path, auto_add_transition=False,
                                         trans_time=trans_time, video_fps=video_fps)

    file_paths = [os.path.join(video_clip_path, f) for f in sorted_files]
    from utils.media_probe import probe_media
    from utils.diagnostics import current_report, capture_exception
    probes = [probe_media(fp) for fp in file_paths]
    durations = [p['duration'] for p in probes]
    video_res = video_res or (probes[0]['video']['width'], probes[0]['video']['height'])
    if video_fps <= 0 or len(video_res) != 2 or any(int(v) != v or v < 2 or v % 2 for v in video_res):
        raise ValueError('转场输出分辨率必须为正偶数，帧率必须为正数。')
    current_report().note('transition_settings', {'resolution': list(video_res), 'fps': video_fps,
                                                 'codec': codec, 'transition': trans_time})

    frame_epsilon = 1 / max(video_fps, 1)
    transition_times = []
    for i in range(len(file_paths) - 1):
        max_duration = min(
            float(trans_time),
            durations[i] / 2 - frame_epsilon,
            durations[i + 1] / 2 - frame_epsilon
        )
        transition_times.append(max_duration if max_duration > frame_epsilon else 0.0)

    output_path = os.path.join(video_clip_path, "final_output.mp4")
    from uuid import uuid4
    pending_output = os.path.join(video_clip_path, f".concat-{uuid4().hex}.mp4")
    temp_dir = os.path.join(video_clip_path, temp_dir_name)
    if (Path(temp_dir_name).name != temp_dir_name or temp_dir_name in {'.', '..'}
            or Path(temp_dir).resolve().parent != Path(video_clip_path).resolve()):
        raise ValueError('转场临时目录必须位于片段目录内。')
    if os.path.exists(temp_dir):
        shutil.rmtree(temp_dir)
    os.makedirs(temp_dir, exist_ok=True)

    generated_segments = []
    success = False
    try:
        segment_index = 0
        for i, file_path in enumerate(file_paths):
            left_transition = transition_times[i - 1] if i > 0 else 0.0
            right_transition = transition_times[i] if i < len(transition_times) else 0.0
            body_start = left_transition
            body_end = durations[i] - right_transition
            body_duration = body_end - body_start

            if body_duration > frame_epsilon:
                body_path = os.path.join(temp_dir, f"{segment_index:04d}_body_{i:04d}.mkv")
                print(f"[Island] 生成主体片段 {i + 1}/{len(file_paths)}: "
                      f"start={body_start:.3f}, duration={body_duration:.3f}")
                _render_xfade_body_segment(
                    file_path,
                    body_start,
                    body_duration,
                    body_path,
                    codec,
                    bitrate,
                    video_fps,
                    f"主体片段 {i + 1}", video_res
                )
                generated_segments.append(body_path)
                segment_index += 1
            else:
                print(f"[Island] 跳过过短主体片段 {i + 1}: duration={body_duration:.3f}")

            if i < len(file_paths) - 1:
                transition_duration = transition_times[i]
                if transition_duration > frame_epsilon:
                    transition_path = os.path.join(temp_dir, f"{segment_index:04d}_transition_{i:04d}_{i + 1:04d}.mkv")
                    left_start = durations[i] - transition_duration
                    print(f"[Island] 生成转场 {i + 1}->{i + 2}: duration={transition_duration:.3f}")
                    _render_xfade_transition_segment(
                        file_path,
                        file_paths[i + 1],
                        left_start,
                        transition_duration,
                        transition_path,
                        codec,
                        bitrate,
                        video_fps,
                        f"转场 {i + 1}->{i + 2}", video_res
                    )
                    generated_segments.append(transition_path)
                    segment_index += 1
                else:
                    print(f"[Island] 片段 {i + 1}->{i + 2} 太短，退化为无转场拼接")

        if not generated_segments:
            raise RuntimeError("transition island 未生成任何有效临时片段")

        list_file = os.path.join(temp_dir, "concat_list.txt")
        _concat_island_segments(generated_segments, list_file, pending_output, video_fps)
        final_probe = probe_media(pending_output)
        if not final_probe['audio'] or (final_probe['video']['width'], final_probe['video']['height']) != tuple(video_res):
            raise RuntimeError('最终转场视频的尺寸或音轨无效。')
        os.replace(pending_output, output_path)
        success = True
        print(f"[Timer] transition island 拼接总耗时: {time.perf_counter() - t_concat_start:.2f}s")
        return output_path
    except Exception as e:
        capture_exception(e, 'transition island')
        print(f"[Error] transition island 拼接失败，临时文件保留在: {temp_dir}")
        raise RuntimeError(f"transition island 拼接失败: {e}。临时文件保留在: {temp_dir}") from e
    finally:
        if os.path.exists(pending_output):
            os.remove(pending_output)
        if success and os.path.exists(temp_dir):
            shutil.rmtree(temp_dir)


def _combine_with_xfade(video_clip_path: str, sorted_files: list,
                         output_path: str, trans_time: float,
                         codec: str = None, bitrate: str = "5000k",
                         video_fps: int = 60):
    """使用 FFmpeg xfade 滤镜拼接视频片段（带淡入淡出转场）
    
    Args:
        codec: 硬件编码器名称（如 'h264_nvenc'），为 None 时使用 libx264 软编码
        bitrate: 硬件编码使用的目标码率
    """
    print(f"[Info] 使用 xfade 转场拼接 ({trans_time}s)")
    file_paths = [os.path.join(video_clip_path, f) for f in sorted_files]

    # 获取每个片段的时长
    durations = []
    for fp in file_paths:
        d = _get_video_duration(fp)
        if d <= 0:
            raise ValueError(f"无法获取视频时长: {fp}")
        durations.append(d)

    n = len(file_paths)

    # 构建 FFmpeg 输入参数
    cmd = [get_ffmpeg_binary('ffmpeg'), '-y', '-hide_banner', '-loglevel', 'warning']
    for fp in file_paths:
        cmd += ['-i', fp]

    # 构建 xfade + acrossfade 滤镜链
    filter_parts = []

    # 先统一格式和时长：音频必须裁到与视频 offset 使用的 duration 一致，
    # 避免 AAC priming/padding 在多次 acrossfade 后累积成可感知延迟。
    for i, duration in enumerate(durations):
        filter_parts.append(
            f"[{i}:v]setpts=PTS-STARTPTS,trim=duration={duration:.6f},"
            f"setpts=PTS-STARTPTS,fps={video_fps},format=yuv420p,settb=AVTB[v{i}]"
        )
        filter_parts.append(
            f"[{i}:a]asetpts=PTS-STARTPTS,aresample=48000:async=1:first_pts=0,"
            f"atrim=duration={duration:.6f},asetpts=N/SR/TB,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]"
        )

    # 逐对构建 xfade 和 acrossfade
    # 累计输出时长用于计算下一个 offset
    accumulated_duration = durations[0]
    for i in range(n - 1):
        offset = accumulated_duration - trans_time
        if offset < 0:
            offset = 0.01

        if i == 0:
            v_in_a, a_in_a = f"[v0]", f"[a0]"
        else:
            v_in_a, a_in_a = f"[vfade{i-1}]", f"[afade{i-1}]"

        v_in_b, a_in_b = f"[v{i+1}]", f"[a{i+1}]"

        if i < n - 2:
            v_out, a_out = f"[vfade{i}]", f"[afade{i}]"
        else:
            v_out, a_out = "[vout_raw]", "[aout_raw]"

        filter_parts.append(
            f"{v_in_a}{v_in_b}xfade=transition=fade:duration={trans_time}:offset={offset:.3f}{v_out}"
        )
        filter_parts.append(
            f"{a_in_a}{a_in_b}acrossfade=d={trans_time}:c1=tri:c2=tri{a_out}"
        )

        # 每次 xfade 后输出时长 = offset + duration[i+1]
        accumulated_duration = offset + durations[i + 1]

    filter_parts.append("[vout_raw]setpts=PTS-STARTPTS[vout]")
    filter_parts.append("[aout_raw]aresample=48000:async=1:first_pts=0,asetpts=N/SR/TB[aout]")

    filter_complex = ";".join(filter_parts)
    cmd += ['-filter_complex', filter_complex]
    cmd += ['-map', '[vout]', '-map', '[aout]']
    # 使用硬件编码器（如 NVENC）或回退到 libx264 软编码
    if codec and codec != 'libx264':
        try:
            from utils.AccelRenderer import get_ffmpeg_encoder_args
            encoder_args = get_ffmpeg_encoder_args(codec, bitrate)
            print(f"[Info] xfade 使用硬件编码器: {codec} (bitrate={bitrate})")
        except ImportError:
            encoder_args = ['-c:v', 'libx264', '-preset', 'fast', '-crf', '18']
            print("[Info] xfade 硬件编码器不可用，回退到 libx264")
    else:
        encoder_args = ['-c:v', 'libx264', '-preset', 'fast', '-crf', '18']
    cmd += encoder_args
    cmd += ['-c:a', 'aac', '-b:a', '192k']
    cmd += [output_path]

    _run_subprocess_checked(cmd, "FFmpeg 转场拼接")
    print("视频拼接完成（含转场效果）")
    return output_path


def combine_full_video_ffmpeg_concat_gl(video_clip_path, trans_name="fade", trans_time=1):
    """ 
        使用ffmpeg的concat_gl脚本，以指定的转场效果拼接指定文件夹下的所有视频片段，生成最终视频文件
        片段需要具有正确的命名格式(0_xxx, 1_xxx, ...)以确保正确排序
    """
    video_clip_path = os.path.abspath(video_clip_path)
    sorted_files = ordered_clip_files(video_clip_path)
    
    if not sorted_files:
        raise ValueError("Error: 没有有效的视频片段文件！")
    
    output_path = os.path.join(video_clip_path, "final_output.mp4")
    
    # 创建MP4文件列表
    mp4_list_file = os.path.join(video_clip_path, "mp4_files.txt")
    with open(mp4_list_file, 'w', encoding='utf-8') as f:
        for file in sorted_files:
            # 使用绝对路径，避免子进程 cwd 变化导致 ffmpeg-concat 找不到输入文件
            full_path = os.path.join(video_clip_path, file).replace('\\', '/')
            f.write(f"file '{full_path}'\n")


    # 使用 nodejs 脚本拼接视频
    node_binary = shutil.which("node")
    if not node_binary:
        raise FileNotFoundError("未找到 node，请先在 macOS 上安装 Node.js 后再使用 ffmpeg-concat 模式。")

    project_root = os.path.dirname(os.path.dirname(__file__))
    node_script_path = os.path.join(project_root, "external_scripts", "concat_videos_ffmpeg.js")
    if not os.path.exists(node_script_path):
        raise FileNotFoundError(f"未找到 ffmpeg-concat 脚本: {node_script_path}")

    cmd = [
        node_binary,
        node_script_path,
        "-o", output_path,
        "-v", mp4_list_file,
        "-t", trans_name,
        "-d", str(int(trans_time * 1000)),
    ]
    print(f"执行命令: {' '.join(cmd)}")

    from utils.diagnostics import execute
    execute(cmd, "Node 视频拼接", cwd=project_root)

    return output_path

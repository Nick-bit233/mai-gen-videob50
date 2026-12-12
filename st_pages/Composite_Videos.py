from utils.theme_artifacts import validate_image_style
import streamlit as st
from utils.process_errors import user_error
import os
import platform

from datetime import datetime
from utils.PageUtils import load_style_config, open_file_explorer, read_global_config, write_global_config, get_game_type_text
from utils.PathUtils import get_user_media_dir
from utils.CudaExport import available as native_cuda_available
from utils.VideoUtils import render_all_video_clips, combine_full_video_direct, combine_full_video_ffmpeg_concat_gl, render_complete_full_video
from db_utils.DatabaseDataHandler import get_database_handler
from utils.diagnostics import begin_report, capture_exception


def show_render_error(exc, message):
    report = capture_exception(exc, '视频生成')
    st.session_state['last_diagnostic_report'] = report.report_id
    st.error(f"{message}。{user_error(exc)}")
    st.info(f"诊断编号：{report.report_id}。可在“错误报告与硬件检查”下载或手动提交完整日志。")

G_config = read_global_config()
G_type = st.session_state.get('game_type', 'maimai')
style_config = load_style_config(game_type=G_type)
db_handler = get_database_handler()

# =============================================================================
# Page layout starts here
# ==============================================================================
st.header("🎥 视频生成")

st.markdown(f"> 您正在使用 **{get_game_type_text(G_type)}** 视频生成模式。")

st.info("在执行视频生成前，请确保已经完成了4-1和4-2步骤，并且检查所有填写的配置无误。")

# 检查Taichi依赖是否安装
if 'taichi_accel_installed' not in st.session_state:
    st.session_state.taichi_accel_installed = False
    try:
        from utils.TaichiAccel import TAICHI_AVAILABLE
        st.session_state.taichi_accel_installed = TAICHI_AVAILABLE
    except ImportError:
        st.session_state.taichi_accel_installed = False

### Savefile Management - Start ###
username = st.session_state.get("username", None)
archive_name = st.session_state.get("archive_name", None)
archive_id = st.session_state.get("archive_id", None)

if not username:
    st.warning("请先在存档管理页面指定用户名。")
    st.stop()
st.write(f"当前用户名: **{username}**")
archives = db_handler.get_user_save_list(username, game_type=G_type)

with st.expander(f"更换分表存档"):
    if not archives:
        st.warning("未找到任何存档。请先新建或加载存档。")
        st.stop()
    else:
        archive_names = [a['archive_name'] for a in archives]
        try:
            current_archive_index = archive_names.index(st.session_state.get('archive_name'))
        except (ValueError, TypeError):
            current_archive_index = 0
        
        st.markdown("##### 加载本地存档")
        selected_archive_name = st.selectbox(
            "选择存档进行加载",
            archive_names,
            index=current_archive_index
        )
        if st.button("加载此存档（只需要点击一次！）"):

            archive_id = db_handler.load_save_archive(username, selected_archive_name)
            st.session_state.archive_id = archive_id
        
            archive_data = db_handler.load_archive_metadata(username, selected_archive_name)
            if archive_data:
                st.session_state.archive_name = selected_archive_name
                st.success(f"已加载存档 **{selected_archive_name}**")
                st.rerun()
            else:
                st.error("加载存档数据失败。")
if not archive_id:
    st.warning("未找到有效的存档！")
    st.stop()
### Savefile Management - End ###

st.markdown("#### 视频生成设置")

_mode_index = 0 if G_config['ONLY_GENERATE_CLIPS'] else 1
_video_res = G_config['VIDEO_RES']
_video_bitrate = G_config.get('VIDEO_BITRATE', 5000)
_video_fps = G_config.get('VIDEO_FPS', 60)
_trans_enable = G_config['VIDEO_TRANS_ENABLE']
_trans_time = G_config['VIDEO_TRANS_TIME']

options = ["仅生成每个视频片段", "生成完整视频"]
with st.container(border=True):
    mode_str = st.radio("选择视频生成模式", 
            horizontal=True,
            options=options, 
            index=_mode_index)
    
    no_main_clip = st.checkbox("生成视频片段时，跳过全部曲目片段（仅生成开场、结尾）", value=False)
    force_render_clip = st.checkbox("生成视频片段时，强制重新生成全部片段（默认自动更新设置已变化的片段）", value=False)

trans_config_placeholder = st.empty()
with trans_config_placeholder.container(border=True):
    st.write("片段过渡设置（仅对生成完整视频模式有效）")
    trans_enable = st.checkbox("启用片段过渡", value=_trans_enable)
    trans_time = st.number_input("过渡时间", min_value=0.5, max_value=10.0, value=_trans_time, step=0.5,
                                 disabled=not trans_enable)
vcof_col1, vcof_col2 = st.columns(2)
with vcof_col1:
    with st.container(border=True):
        st.write("视频分辨率")
        col1, col2 = st.columns(2)
        v_res_width = col1.number_input("视频宽度", min_value=360, max_value=4096, value=_video_res[0])
        v_res_height = col2.number_input("视频高度", min_value=360, max_value=4096, value=_video_res[1])
with vcof_col2:
    with st.container(border=True):
        st.write("视频比特率(kbps)")  
        v_bitrate = st.number_input("视频比特率", min_value=1000, max_value=10000, value=_video_bitrate)

with st.container(border=True):
    st.write("视频帧率")
    v_fps = st.number_input("输出帧率 (fps)", min_value=24, max_value=120, value=_video_fps, step=1)

_gpu_accel = G_config.get('USE_GPU_ACCEL', False)
nvenc_preset = G_config.get('NVENC_PRESET', 'p4')
native_full = (mode_str == "生成完整视频" and G_type == "maimai" and native_cuda_available()
               and not style_config.get("options", {}).get("content_use_video_bg"))
has_taichi = st.session_state.taichi_accel_installed
native_enabled = False
saved_backend = G_config.get('TAICHI_BACKEND', 'auto')
taichi_backend = saved_backend
with st.container(border=True):
    if mode_str == "生成完整视频":
        names = {"cpu": "CPU（常规）", "taichi": "Taichi GPU（逐段合成）", "native": "NVIDIA 零拷贝（实验性）"}
        modes = ["cpu"] + (["taichi"] if has_taichi else []) + (["native"] if native_full else [])
        default = "taichi" if _gpu_accel and has_taichi else "cpu"
        if _gpu_accel and native_full and G_config.get('USE_EXPERIMENTAL_NATIVE_CUDA', False):
            default = "native"
        mode = st.radio("完整视频渲染方式", modes, index=modes.index(default), format_func=names.get)
        gpu_accel = mode != "cpu"
        native_enabled = mode == "native"
        if not native_full:
            st.caption("实验性 NVIDIA 模式适用于 Windows x64、NVIDIA 驱动和 maimai 静态曲目背景。")
    else:
        gpu_accel = st.checkbox("启用 Taichi GPU 片段渲染", value=_gpu_accel and has_taichi, disabled=not has_taichi)
    if native_enabled:
        taichi_backend = "auto"
        st.warning("实验性导出可能失败。显卡和驱动须支持素材硬解及 H.264 硬编。驱动、显存或素材不兼容时，"
                   "会自动重新用 CPU 导出，耗时可能明显增加。使用预编译程序无需安装 CUDA Toolkit。")
        nvenc_preset = st.selectbox("零拷贝导出的 NVENC 编码预设", ["p4", "p1"],
            index=1 if nvenc_preset == "p1" else 0,
            format_func=lambda preset: "P4（均衡）" if preset == "p4" else "P1（速度优先）")
        st.caption("支持 8 位 4:2:0 的 H.264、HEVC、VP9 和 AV1，实际硬解能力取决于显卡。已有编号片段时优先复用；勾选强制重新生成可直接从素材导出。")
    elif gpu_accel:
        backend_options = ['auto', 'metal', 'vulkan'] if platform.system() == 'Darwin' else ['auto', 'cuda', 'vulkan']
        taichi_backend = st.selectbox('GPU 后端', backend_options,
            index=backend_options.index(saved_backend) if saved_backend in backend_options else 0,
            format_func=lambda name: '自动选择（推荐）' if name == 'auto' else name.upper(),
            help='切换已启用的 Taichi 后端需要重新启动应用。')
        from utils.TaichiAccel import get_backend_name
        active_backend = get_backend_name()
        if active_backend:
            st.caption(f'Taichi 已初始化：{active_backend.upper()}')
            if taichi_backend not in ('auto', active_backend):
                st.warning('更换 GPU 后端后，请重新启动应用再生成视频。')

v_mode_index = options.index(mode_str)
v_bitrate_kbps = f"{v_bitrate}k"

user_media_paths = get_user_media_dir(username, game_type=G_type)
video_output_path = user_media_paths['output_video_dir']
if not os.path.exists(video_output_path):
    os.makedirs(video_output_path)

# 读取存档的 video_config，只读，用于生成视频
try:
    main_configs, intro_configs, ending_configs = db_handler.load_full_config_for_composite_video(
                                                                username=username,
                                                                archive_name=archive_name
                                                            )
except Exception as e:
    show_render_error(e, '读取存档配置失败')
    st.stop()

if not main_configs:
    st.error("❌ 未找到主视频配置，请检查4-1步骤是否正常保存！")

if not intro_configs or not ending_configs:
    st.error("❌ 未找到片头或片尾配置，请检查4-2步骤是否正常保存！")

def save_video_render_config(include_main=True):
    if include_main:
        try:
            for config in main_configs:
                validate_image_style(config.get('main_image'), G_type, style_config, require_snapshot=True)
        except ValueError as exc:
            st.error(str(exc))
            st.stop()
    # 保存配置
    G_config['ONLY_GENERATE_CLIPS'] = v_mode_index == 0
    G_config['VIDEO_RES'] = (v_res_width, v_res_height)
    G_config['VIDEO_BITRATE'] = v_bitrate
    G_config['VIDEO_FPS'] = v_fps
    G_config['VIDEO_TRANS_ENABLE'] = trans_enable
    G_config['VIDEO_TRANS_TIME'] = trans_time
    G_config['USE_GPU_ACCEL'] = gpu_accel
    if not native_enabled:
        G_config['TAICHI_BACKEND'] = taichi_backend
    if v_mode_index == 1:
        G_config['USE_EXPERIMENTAL_NATIVE_CUDA'] = native_enabled
    if native_enabled:
        G_config['NVENC_PRESET'] = nvenc_preset
    write_global_config(G_config)
    st.toast("配置已保存！")

def _make_st_progress(container):
    bar = container.progress(0, text="准备渲染...")

    def callback(index, count, frame, frames, name):
        overall = (index + frame / max(1, frames)) / max(1, count)
        bar.progress(min(overall, 1.0), text=f"{overall:.0%} | {index+1}/{count} {name} ({frame}/{frames})")

    return callback


if st.button("开始生成视频", use_container_width=True, type="primary"):
    report = begin_report('视频生成', settings={'game_type': G_type, 'resolution': [v_res_width, v_res_height],
                          'fps': v_fps, 'gpu': gpu_accel, 'taichi_backend': taichi_backend, 'experimental_native_cuda': native_enabled})
    st.session_state['last_diagnostic_report'] = report.report_id
    save_video_render_config(include_main=not (v_mode_index == 0 and no_main_clip))
    video_res = (v_res_width, v_res_height)

    # 前置检查 FFmpeg 版本
    try:
        from utils.AccelRenderer import check_ffmpeg_version
        check_ffmpeg_version()
    except Exception as e:
        show_render_error(e, 'FFmpeg 版本检查失败')
        st.stop()

    placeholder = st.empty()

    if v_mode_index == 0:
        try:
            with placeholder.container(border=True, height=560):
                st.warning("生成过程中请不要手动跳转到其他页面，或刷新本页面，否则可能导致生成失败！")
                progress_cb = _make_st_progress(st.container()) if gpu_accel else None
                with st.spinner("正在生成所有视频片段……"):
                    render_all_video_clips(
                        game_type=G_type,
                        style_config=style_config,
                        main_configs=main_configs if not no_main_clip else [],
                        video_output_path=video_output_path,
                        video_res=video_res,
                        video_bitrate=v_bitrate_kbps,
                        video_fps=v_fps,
                        intro_configs=intro_configs,
                        ending_configs=ending_configs,
                        trans_time=trans_time,
                        force_render=force_render_clip,
                        use_gpu_accel=gpu_accel,
                        taichi_backend=taichi_backend,
                        progress_callback=progress_cb
                    )
                    if not gpu_accel:
                        st.info("已启动批量视频片段生成，请在控制台窗口查看进度……")
            st.success("视频片段生成结束！点击下方按钮打开视频所在文件夹")
        except Exception as e:
            show_render_error(e, '视频片段生成失败')

    else:
        try:
            with placeholder.container(border=True, height=560):
                st.warning("生成过程中请不要手动跳转到其他页面，或刷新本页面，否则可能导致生成失败！")
                progress_cb = _make_st_progress(st.container()) if gpu_accel else None
                with st.spinner("正在生成完整视频……"):
                    output_info = render_complete_full_video(
                        username=username,
                        game_type=G_type,
                        main_configs=main_configs,
                        intro_configs=intro_configs,
                        ending_configs=ending_configs,
                        style_config=style_config,
                        video_output_path=video_output_path,
                        video_res=video_res,
                        video_bitrate=v_bitrate_kbps,
                        video_fps=v_fps,
                        video_trans_enable=trans_enable,
                        video_trans_time=trans_time,
                        full_last_clip=False,
                        use_gpu_accel=gpu_accel,
                        allow_native_cuda=native_enabled,
                        fallback_callback=st.warning,
                        nvenc_preset=nvenc_preset,
                        taichi_backend=taichi_backend,
                        progress_callback=progress_cb,
                        force_render=force_render_clip
                    )
                    if output_info['status'] != 'success':
                        raise RuntimeError(output_info['info'])
                    report.note('complete_export', {'renderer': output_info['renderer'],
                                                    'fallback_reason': output_info.get('fallback_reason')})
                    st.write(output_info['info'])
            st.success("完整视频生成结束！点击下方按钮打开视频所在文件夹")
        except Exception as e:
            show_render_error(e, '完整视频生成失败')

abs_path = os.path.abspath(video_output_path)
if st.button("打开视频输出文件夹"):
    open_file_explorer(abs_path)
st.markdown(f">💡 如果打开文件夹失败，请在此路径中寻找生成的视频：{abs_path}")

# 添加分割线
st.divider()

with st.expander("展开其他视频生成方案"):
    st.warning("⚠️ 请注意，此区域的功能未经充分测试，不保证生成视频的效果或稳定性，请谨慎使用。")
    with st.container(border=True):
        st.write("【低内存模式】生成完整视频")
        st.info("GPU 加速时将使用低内存 xfade 转场拼接；CPU 路线仍使用直接拼接视频片段的简单模式。")
        if st.button("直接拼接方式生成完整视频"):
            report = begin_report('低内存视频生成')
            st.session_state['last_diagnostic_report'] = report.report_id
            save_video_render_config()
            video_res = (v_res_width, v_res_height)
            try:
                from utils.AccelRenderer import check_ffmpeg_version
                check_ffmpeg_version()
            except Exception as e:
                show_render_error(e, 'FFmpeg 版本检查失败')
                st.stop()
            if gpu_accel and st.session_state.taichi_accel_installed:
                # GPU 低内存模式：未烘焙片段 + transition island xfade/concat
                try:
                    progress_cb = _make_st_progress(st.container())
                    with st.spinner("正在使用GPU低内存模式生成完整视频……"):
                        output_info = render_complete_full_video(
                            username=username,
                            game_type=G_type,
                            main_configs=main_configs,
                            intro_configs=intro_configs,
                            ending_configs=ending_configs,
                            style_config=style_config,
                            video_output_path=video_output_path,
                            video_res=video_res,
                            video_bitrate=v_bitrate_kbps,
                            video_fps=v_fps,
                            video_trans_enable=trans_enable,
                            video_trans_time=trans_time,
                            full_last_clip=False,
                            use_gpu_accel=True,
                            allow_native_cuda=False,
                            taichi_backend=taichi_backend,
                            progress_callback=progress_cb,
                            force_render=force_render_clip
                        )
                        if output_info['status'] != 'success':
                            raise RuntimeError(output_info['info'])
                        st.write(output_info['info'])
                    st.success("GPU低内存模式生成完成！点击上方按钮打开文件夹查看视频")
                except Exception as e:
                    show_render_error(e, 'GPU低内存模式生成失败')
            else:
                # CPU快速模式：原有逻辑
                try:
                    with st.spinner("正在生成所有视频片段……"):
                        render_all_video_clips(
                            game_type=G_type,
                            style_config=style_config,
                            main_configs=main_configs,
                            video_output_path=video_output_path,
                            video_res=video_res,
                            video_bitrate=v_bitrate_kbps,
                            video_fps=v_fps,
                            intro_configs=intro_configs,
                            ending_configs=ending_configs,
                            auto_add_transition=trans_enable,
                            trans_time=trans_time,
                            use_gpu_accel=False,
                            force_render=force_render_clip
                        )
                        st.info("已启动批量视频片段生成，请在控制台窗口查看进度……")
                    with st.spinner("正在拼接视频……"):
                        combine_full_video_direct(video_output_path, video_fps=v_fps)
                    st.success("视频拼接完成，请打开输出文件夹查看结果。")
                except Exception as exc:
                    show_render_error(exc, "CPU 片段拼接失败")

    with st.container(border=True):
        st.write("【更多过渡效果】使用ffmpeg concat生成视频，允许自定义片段过渡效果")
        st.warning("此模式要求先在本地环境中安装ffmpeg concat插件，请务必查看使用说明后进行！此模式不支持GPU加速！")
        @st.dialog("ffmpeg-concat使用说明")
        def delete_video_config_dialog(file):
            ### 展示markdown文本
            # read markdown file
            with open(file, "r", encoding="utf-8") as f:
                doc = f.read()
            st.markdown(doc)

        if st.button("查看ffmpeg concat使用说明", key=f"open_ffmpeg_concat_doc"):
            delete_video_config_dialog("./docs/ffmpeg_concat_Guide.md")

        with st.container(border=True):
            st.write("片段过渡效果")
            trans_name = st.selectbox("选择过渡效果", options=["fade", "circleOpen", "crossWarp", "directionalWarp", "directionalWipe", "crossZoom", "dreamy", "squaresWire"], index=0)
            if st.button("使用ffmpeg concat生成视频"):
                save_video_render_config()
                video_res = (v_res_width, v_res_height)
                try:
                    with st.spinner("正在生成所有视频片段……"):
                        render_all_video_clips(
                            game_type=G_type,
                            style_config=style_config,
                            main_configs=main_configs,
                            video_output_path=video_output_path,
                            video_res=video_res,
                            video_bitrate=v_bitrate_kbps,
                            video_fps=v_fps,
                            intro_configs=intro_configs,
                            ending_configs=ending_configs,
                            auto_add_transition=trans_enable,
                            trans_time=trans_time,
                            force_render=force_render_clip
                        )
                        st.info("已启动批量视频片段生成，请在控制台窗口查看进度……")
                    with st.spinner("正在拼接视频……"):
                        combine_full_video_ffmpeg_concat_gl(video_output_path, trans_name, trans_time)
                        st.info("已启动视频拼接任务，请在控制台窗口查看进度……")
                    st.success("视频拼接完成，请打开输出文件夹查看结果。")
                except Exception as exc:
                    show_render_error(exc, "视频转场拼接失败")

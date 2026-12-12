"""Translate media process failures without displaying argv, paths or raw logs."""
import errno
import re
import subprocess


class ProcessFailure(RuntimeError):
    """Concise public reason. The diagnostic attempt retains the original output."""

    def __init__(self, stage, reason, code=None):
        self.stage = stage
        self.returncode = code
        super().__init__(f"{stage}失败。{reason}")


def _reason(stderr, code=None):
    if isinstance(stderr, bytes):
        stderr = stderr.decode("utf-8", errors="replace")
    text = (stderr or "").lower()
    # Prefer a specific cause to the generic error printed at the end by FFmpeg.
    for markers, reason in (
        (("no space left", "disk full"), "磁盘空间不足，请清理临时目录或输出盘。"),
        (("permission denied", "access is denied", "sharing violation"),
         "文件访问被拒绝，请关闭占用文件的程序并检查目录权限。"),
        (("no such file or directory", "file not found"), "找不到输入文件或输出目录，请检查素材路径。"),
        (("minimum required nvidia driver", "driver does not support", "required nvenc api",
          "cannot load libcuda", "cannot load nvcuda"), "显卡驱动不可用或版本不兼容，请更新驱动或使用 CPU 模式。"),
        (("no capable devices", "no nvenc capable", "unsupported device", "no device available"),
         "没有可用的硬件编码设备，请改用 CPU 模式。"),
        (("too many concurrent sessions", "openencodesessionex failed"),
         "无法创建硬件编码会话，请关闭其他编码任务或使用 CPU 模式。"),
        (("out of memory", "cannot allocate memory", "failed to allocate memory"),
         "内存或显存分配失败，请关闭其他任务或降低分辨率。"),
        (("unknown encoder", "encoder not found", "unknown decoder", "decoder not found",
          "decoder unavailable", "h264_nvenc is unavailable"),
         "当前运行库缺少所需的编解码器，请检查配套运行库。"),
        (("matches no streams", "does not contain any stream", "cannot find a matching stream"),
         "素材缺少所需的音轨或视频轨，请检查或重新下载素材。"),
        (("moov atom not found", "partial file", "invalid data found", "error reading header",
          "corrupt input packet"), "输入媒体无法解析，可能已损坏或下载不完整。请检查素材或重新下载。"),
        (("do not match", "error initializing complex filters", "failed to configure",
          "error reinitializing filters"), "滤镜无法处理输入，请检查各片段的尺寸、帧率和音视频参数。"),
        (("width not divisible", "height not divisible"), "编码器要求宽高为偶数，请调整分辨率。"),
        (("invalid argument", "unsupported pixel format", "invalid preset"),
         "编码参数不受支持，请检查分辨率、编码器和输出格式。"),
        (("no frame at requested", "decoder did not finish"), "无法读取指定时间的视频帧，请检查素材和截取区间。"),
        (("unsupported input color", "nv12 cuda surface"), "该素材的色彩格式不支持当前 GPU 导出。"),
        (("bad_alloc", "cuda_error_out_of_memory"), "无法分配内存或显存，请降低分辨率。"),
        (("broken pipe",), "编码进程提前关闭了输入管道，请查看诊断报告中的编码日志。"),
    ):
        if any(marker in text for marker in markers):
            return reason
    if code is None:
        return "未取得具体的进程错误信息，请查看诊断报告。"
    # Windows may expose an unsigned process status, while FFmpeg uses signed AVERROR values.
    status = code & 0xffffffff
    known = {
        (-1094995529 & 0xffffffff): "输入媒体数据无效，请检查或重新下载音视频素材。",
        0xC0000005: "进程因内存访问冲突崩溃，请查看诊断报告并检查运行库或驱动。",
        0xC0000017: "进程无法分配所需内存，请关闭其他程序或降低分辨率。",
        0xC0000135: "进程启动时找不到依赖的动态链接库，请检查运行库是否完整。",
        0xC000013A: "进程收到了中断信号，任务已停止。",
        0xC0000409: "进程触发快速失败并异常终止，请保留诊断报告。",
    }
    if status in known:
        return known[status]
    if -128 < code < 0:
        return f"进程被信号 {-code} 终止，请查看诊断报告。"
    return f"进程异常退出（退出码 {code}）。未识别到具体原因，请查看诊断报告。"


def process_failure(stage, code=None, stderr=None, error=None):
    if isinstance(error, subprocess.TimeoutExpired):
        reason = f"进程运行超过 {error.timeout} 秒，等待超时。"
    elif isinstance(error, FileNotFoundError):
        reason = "未找到可执行程序或工作目录，请确认配套运行库已完整解压。"
    elif isinstance(error, PermissionError):
        reason = "系统拒绝运行或访问文件，请检查文件权限和占用情况。"
    elif isinstance(error, OSError) and error.errno == errno.ENOSPC:
        reason = "磁盘空间不足，请检查临时目录和输出盘。"
    elif getattr(error, "winerror", None) == 206:
        reason = "启动参数或路径过长，请缩短存放路径或减少一次合并的片段。"
    elif error is not None and not code and not stderr:
        reason = f"无法启动或完成进程（{type(error).__name__}），请检查运行库和目录权限。"
    else:
        reason = _reason(stderr, code)
    if stage == "音视频合并" and isinstance(stderr, str):
        failing = re.search(r"(?im)^\[in#([01])[^]]*\].*(?:error opening input|invalid data)", stderr)
        if failing:
            which = f"第 {int(failing[1]) + 1} 个输入文件"
            if reason.startswith("输入媒体"):
                reason = which + reason[len("输入媒体"):]
            else:
                reason = f"无法打开{which}。{reason}"
    return ProcessFailure(stage, reason, code)


_TECHNICAL_OUTPUT = re.compile(
    r"command\s+['\[\"]|non-zero exit status|traceback \(most recent|ffmpeg version |"
    r"moviepy error|(?:ffmpeg|ffprobe|node)(?:\.exe)?['\"]?[, ]+-|"
    r"-filter_complex|broken pipe|subprocess\.(?:calledprocesserror|timeoutexpired)",
    re.IGNORECASE,
)


def is_technical_output(text):
    return isinstance(text, str) and bool(_TECHNICAL_OUTPUT.search(text))


def user_error(exc):
    """Handle chained worker exceptions, including third-party subprocess wrappers."""
    from utils.diagnostics import redact_text

    current = exc
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ProcessFailure):
            return str(current)
        if isinstance(current, subprocess.CalledProcessError):
            return str(process_failure("外部程序执行", current.returncode, current.stderr))
        if isinstance(current, subprocess.TimeoutExpired) or hasattr(current, 'media_stage'):
            return str(process_failure(getattr(current, 'media_stage', '外部程序执行'), error=current))
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    if isinstance(exc, FileNotFoundError) and exc.filename:
        return "找不到文件或程序，请检查素材路径及配套运行库。"
    if isinstance(exc, MemoryError):
        return "内存不足，请关闭其他程序或降低分辨率。"
    if isinstance(exc, PermissionError):
        return "无法访问文件，请检查目录权限并关闭占用文件的程序。"
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return "磁盘空间不足，请检查下载目录和临时目录所在的磁盘。"
    text = str(exc).strip()
    if is_technical_output(text):
        match = re.search(r"exit status (-?\d+)", text)
        return _reason(text, int(match[1]) if match else None)
    if not text or len(text) > 450 or "\n" in text:
        return f"操作未完成（{type(exc).__name__}），请查看诊断报告。"
    return re.sub(r"https?://\S+", "远程地址", redact_text(text))

from __future__ import annotations

import os
import tempfile

from utils.diagnostics import current_report, redact_text
from utils.process_errors import user_error
from typing import Any, Mapping


def download_one_video(
    downloader,
    db_handler,
    song: Mapping[str, Any],
    video_download_path: str,
    high_res: bool = False,
    force_redownload: bool = False,
) -> dict[str, str]:
    chart_id = song.get("chart_id")
    if not chart_id:
        return {
            "status": "error",
            "info": "Error: 错误的谱面数据，未找到chart_id，Skipping………",
        }

    clip_file_name = (
        f"{song['game_type']}-{song['chart_id']}-"
        f"{song['level_index']}-{song['chart_type']}"
    )
    clip_tag = (
        f"{song['song_name']}[{song['game_type']}-{song['chart_id']}-"
        f"{song['level_index']}-{song['chart_type']}]"
    )
    video_path = os.path.join(video_download_path, f"{clip_file_name}.mp4")
    abs_video_path = os.path.abspath(video_path)
    video_info = song.get("video_info_match")
    stage = "检查缓存"
    try:
        validate = getattr(downloader, "valid_cache", None)
        if (not force_redownload and os.path.isfile(video_path)
                and os.path.getsize(video_path) and (not validate or validate(abs_video_path))):
            db_handler.update_chart_video_path(chart_id=chart_id, video_path=abs_video_path)
            return {"status": "skip", "info": f"已找到谱面视频的缓存: {clip_tag}，跳过下载"}
        if not video_info:
            return {"status": "error", "info": f"{clip_tag} 缺少匹配的视频信息，请重新匹配。"}

        stage = "准备下载目录"
        os.makedirs(video_download_path, exist_ok=True)
        # Keep the original file intact even if a replacement download or merge fails.
        with tempfile.TemporaryDirectory(dir=video_download_path, prefix="download-") as staging:
            stage = "下载谱面视频"
            downloader.download_video(
                video_info["id"], clip_file_name, staging,
                high_res=high_res, p_index=video_info.get("p_index", 0),
            )
            pending = os.path.join(staging, f"{clip_file_name}.mp4")
            if not os.path.isfile(pending) or not os.path.getsize(pending):
                raise RuntimeError("下载器没有生成有效的视频文件，请检查视频来源。")
            stage = "保存视频"
            os.replace(pending, abs_video_path)
        stage = "更新视频记录"
        db_handler.update_chart_video_path(chart_id=chart_id, video_path=abs_video_path)
        return {"status": "success", "info": f"下载{clip_tag}完成"}
    except Exception as exc:
        reason = user_error(exc)
        message = f"{clip_tag} {reason}" if stage == "下载谱面视频" else f"{clip_tag} {stage}失败。{reason}"
        try:
            report = current_report()
            source = video_info or {}
            report.note("download_failed", {
                "clip": clip_tag, "stage": stage, "reason": reason,
                "source": redact_text(str(source.get("id", ""))),
                "page_index": source.get("p_index", 0), "high_res": high_res,
            })
            report.exception(exc, stage)
        except OSError:
            pass
        print(message)
        return {"status": "error", "info": message}

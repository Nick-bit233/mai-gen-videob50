"""Shared score-import controls and file preview for a single catalog snapshot."""
import streamlit as st

from utils.user_gamedata_handlers import prepare_file_archive

REGION_LABELS = {"cn": "国服", "jp": "日服", "intl": "国际服", "provider": "查分器原值"}


def select_region(key, default, *, provider=False):
    choices = list(REGION_LABELS) if provider else ["cn", "jp", "intl"]
    return st.selectbox("定数来源", choices, index=choices.index(default), format_func=REGION_LABELS.get,
                        key=key, help="按所选服的谱面定数重新计算 Rating，并按该服版本划分新旧曲。")


def render_archive_preview(archive):
    records = archive["initial_records"]
    game = archive["game_type"]
    st.caption(f"匹配结果：{len(records)} 条 · {archive['game_version']}" +
               (f" · 曲库版本 {archive['catalog_revision']}" if archive.get("catalog_revision") else ""))
    st.dataframe([{"抬头": row["clip_title_name"], "曲名": row["chart_data"]["song_name"],
                   "难度": row["chart_data"]["level_index"], "定数": row["imported_constant"],
                   "定数来源": row["constant_source"], "成绩": row["achievement"], "AP/FC": row["fc_status"],
                   "Rating": row["dx_rating" if game == "maimai" else "chuni_rating"]}
                  for row in records], hide_index=True)
    if missed := archive.get("unmatched"):
        with st.expander(f"{len(missed)} 条成绩未参与排名，查看原因"):
            st.dataframe(missed, hide_index=True)


def render_file_import(game, username, save):
    formats = ({"mgbl": "Mai-gen Booklet JSON", "dxjs": "DXRating 旧版 JSON",
                "dxcsv": "DXRating 成绩 CSV", "mujs": "MuNET B50 JSON", "html": "官网 B50 HTML"}
               if game == "maimai" else {"chuni": "CHUNITHM Player Data Downloader JSON"})
    prefix = "regional_file_" + game
    region = select_region(prefix+"_region", "intl")
    source = st.selectbox("成绩文件格式", list(formats), format_func=formats.get, key=prefix+"_source")
    if game == "chunithm":
        st.caption("请从工具导出含 score 全谱面成绩列表的 JSON。")
        st.link_button("打开 CHUNITHM Player Data Downloader 说明", "https://reiwa.f5.si/newmyconstants/chunithm-int/")
    mode = st.radio("分表范围", ["b50", "all", "ap", "fc"] if game == "maimai" else ["b50", "all"],
                    format_func={"b50":"按所选服划分新旧曲", "all":"全版本最高 50 条", "ap":"AP/AP+ 最高 50 条",
                                 "fc":"FC 及以上最高 50 条"}.get, key=prefix+"_group", horizontal=True)
    if source in ("mujs", "html", "dxjs"):
        st.caption("如果输入只含原有 B50，只能在文件现有记录内重排。完整重建所选服分表需要全量成绩。")
    floor = st.checkbox("保留与分表最后一名同 Rating 的成绩", key=prefix+"_floor")
    uploaded = st.file_uploader("上传成绩文件", type={"html":["html","txt"],"dxcsv":["csv","txt"]}.get(source, ["json","txt"]),
                                key=f"{prefix}_{source}_upload")
    pasted = st.text_area("或粘贴原始文件内容", key=prefix+"_text")
    try:
        text = uploaded.getvalue().decode("utf-8-sig") if uploaded is not None else pasted
    except UnicodeDecodeError:
        st.error("请使用 UTF-8 编码的成绩文件。")
        return
    if uploaded is not None and pasted:
        st.caption("正在使用已上传文件。清除文件后可使用粘贴内容。")
    query = "best" if source in ("html","mujs") else "all"
    params = {"type": game, "region": region, "query": query, "data_input": text,
              "filter": {"tag": mode if mode in ("ap","fc") else "", "split": mode == "b50", "keep_floor": floor}}
    signature = (username, game, region, source, mode, floor, text)
    key = prefix+"_preview"
    if st.button("解析并预览分表", disabled=not text.strip(), key=prefix+"_parse"):
        st.session_state.pop(key, None)
        try:
            st.session_state[key] = (signature, prepare_file_archive(username, params, source))
        except (ValueError, OSError) as exc:
            st.error(str(exc))
    cached = st.session_state.get(key)
    if cached is not None and cached[0] == signature:
        archive = cached[1]
        render_archive_preview(archive)
        if st.button("将预览分表保存为新存档", key=prefix+"_save", type="primary"):
            save(username, source, {**params, "prepared_archive": archive})


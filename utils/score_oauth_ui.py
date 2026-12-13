"""Streamlit authorization and snapshot selection; no tokens in widget state."""
import streamlit as st

from utils.score_oauth import OAuthError, load_public_config, start_oauth
from utils.score_selection import build_oauth_archive
from utils.score_import_ui import render_archive_preview, select_region
from utils import regional_catalog


@st.fragment(run_every=1)
def _await_authorization(flow, key):
    if flow.status not in ("awaiting_authorization", "fetching"):
        st.rerun()
    if flow.status == "awaiting_authorization":
        st.link_button("打开查分器授权页面", flow.authorization_url, type="primary")
        st.info("请在运行视频生成器的这台电脑上完成授权。完成后返回本页，成绩会自动加载。")
    else:
        st.info("授权已收到，正在读取全部成绩和谱面版本信息……")
    if st.button("取消本次授权", key=f"{key}_cancel"):
        flow.cancel()
        st.session_state.pop(key, None)
        st.rerun()


def render_score_oauth(provider, game_type, username, save_archive):
    key = f"score_oauth_{provider}"
    flow = st.session_state.get(key)
    if flow and (flow.owner != username or flow.game_type != game_type):
        flow.cancel()
        st.session_state.pop(key, None)
        st.session_state.pop(key+"_preview", None)
        st.session_state.pop(f"{key}_selection", None)
        flow = None
    st.caption("先授权读取全部成绩，再选择分表。用户名仅用于本地存档管理。")
    try:
        catalog = regional_catalog.load_catalog(game_type)
    except regional_catalog.CatalogError:
        catalog = None
    region = select_region(f"{key}_{game_type}_region", "cn" if catalog else "provider", provider=True)
    if region == "provider":
        st.caption("保存查分器给出的定数和单曲 Rating，沿用查分器分组。")
    else:
        if catalog is None:
            st.warning("尚无可用的三服曲库，请从首页更新后再进行区域换算。")
        else:
            st.caption(f"目标版本：{catalog.versions[region]}。换算使用本次授权取得的成绩。")
    try:
        default_id, default_port = load_public_config(provider)
    except OAuthError as exc:
        st.error(str(exc))
        return
    with st.popover("OAuth 应用配置"):
        client_id = st.text_input("公开客户端 client_id", value=default_id, key=f"{key}_client_id",
                                  help="由开源版维护者登记的 OAuth 应用 ID，可公开分发。")
        port = st.number_input("本机回调端口", min_value=1024, max_value=65535,
                               value=default_port, step=1, key=f"{key}_port")
        st.code(f"http://127.0.0.1:{port}/callback", language=None)
        st.caption("此回调地址须在查分器应用后台登记。配置方法见 docs/OAuthGuide.md。")
    if not client_id.strip():
        st.info("此安装包尚未配置查分器应用 ID，请在“OAuth 应用配置”中填写维护者提供的公开客户端 ID。")
    if flow is None or flow.status in ("failed", "cancelled"):
        if flow and flow.error:
            st.error(flow.error)
        if st.button("授权并获取全部成绩", key=f"{key}_start", type="primary", disabled=not client_id.strip()):
            try:
                if flow:
                    flow.cancel()
                with st.spinner("准备授权……"):
                    st.session_state[key] = start_oauth(provider, game_type, username, client_id, port)
                st.rerun()
            except OAuthError as exc:
                st.error(str(exc))
        return
    if flow.status in ("awaiting_authorization", "fetching"):
        _await_authorization(flow, key)
        return
    if flow.status != "ready" or flow.snapshot is None:
        return
    snapshot = flow.snapshot
    st.success(f"已获取全部成绩，共 {len(snapshot.payload['records'])} 条。")
    modes = ["b50", "apb50"] if game_type == "maimai" else ["b50"]
    mode = st.radio("筛选分表", modes, index=0, horizontal=True, key=f"{key}_selection",
                    format_func=lambda value: "AP B50（AP/AP+，最多 50 谱）" if value == "apb50" else "B50（默认）")
    st.caption("B50：旧曲 35 + 新曲 15。AP B50：跨版本选取 AP/AP+，按单曲 Rating 排序，最多 50 谱。"
               if game_type == "maimai" else "中二节奏：旧曲 B30 + 新曲 N20。")
    preview_key = key + "_preview"
    signature = (id(snapshot), username, game_type, mode, region)
    try:
        cached = st.session_state.get(preview_key)
        if cached is None or cached[0] != signature:
            archive = build_oauth_archive(snapshot, username, mode, region=region, catalog=catalog)
            st.session_state[preview_key] = (signature, archive)
        else:
            archive = cached[1]
        render_archive_preview(archive)
        if st.button("将所选分表保存为新存档", key=f"{key}_save", type="primary"):
            save_archive(username, source=provider, params={"type": game_type, "selection": mode,
                         "region": region, "oauth_snapshot": snapshot, "prepared_archive": archive})
    except (ValueError, OSError) as exc:
        st.warning(str(exc))
    if st.button("重新授权 / 切换查分器账号", key=f"{key}_reset"):
        flow.cancel()
        st.session_state.pop(key, None)
        st.session_state.pop(key+"_preview", None)
        st.session_state.pop(f"{key}_selection", None)
        st.rerun()

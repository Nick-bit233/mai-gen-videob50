"""Resolve and rank full score lists against a single regional catalog revision."""
import csv
import io
import json
import math

from utils.DataUtils import (
    chunithm_fc_status_to_label, chunithm_fs_status_to_label, compute_regional_rating,
    dxjs_to_unified, level_label_to_index, mgbl_to_unified, mujs_to_unified, read_maimai_html,
)


def archive_from_scores(entries, game, username, catalog, region, *, split=True,
                        tag="", keep_floor=False):
    """Match before ranking. A missing regional chart cannot borrow another region's rating."""
    version = catalog.versions[region]
    candidates = {}
    missed = []
    rating_field = "dx_rating" if game == "maimai" else "chuni_rating"
    for entry in entries:
        query = entry["query"]
        difficulty = query["level_index"]
        chart_type = query["chart_type"]
        if difficulty not in range(5) or chart_type not in ("normal", "standard", "dx"):
            continue
        score = float(entry["achievement"])
        maximum = 101 if game == "maimai" else 1010000
        if not math.isfinite(score) or not 0 <= score <= maximum or (game == "chunithm" and not score.is_integer()):
            raise ValueError(f"无效的谱面成绩：{entry['achievement']}")
        if score == 0:
            continue
        fc = str(entry.get("fc_status") or "none").lower()
        fc = {"ap+": "app", "fc+": "fcp"}.get(fc, fc)
        if (tag == "ap" and fc not in ("ap", "app")) or (tag == "fc" and fc not in ("ap", "app", "fc", "fcp")):
            continue
        matched = catalog.match(query.get("title"), query.get("artist"), chart_type, difficulty, region,
                                provider=query.get("provider"), provider_id=query.get("provider_id"))
        if not matched or matched["constant"] is None or (split and matched["new"] is None):
            if not matched:
                reason = "未匹配、存在歧义或所选服未实装"
            elif matched["constant"] is None:
                reason = "该服暂无已确认定数"
            else:
                reason = "该服尚未确定新旧曲分组"
            missed.append({"曲名或ID": query.get("title") or query.get("provider_id"), "谱面": chart_type,
                           "难度": difficulty, "原因": reason})
            continue

        constant = matched["constant"]
        rating = compute_regional_rating(game, constant, score, fc, version)
        song_id = matched["song_id"]
        key = (song_id, chart_type, difficulty)
        rank = (rating, constant, score)
        if key in candidates and candidates[key][0] >= rank:
            continue
        record = {
            "chart_data": {"game_type": game, "song_id": song_id, "song_name": matched["title"],
                           "artist": matched["artist"], "chart_type": int(chart_type == "dx"),
                           "level_index": difficulty, "difficulty": str(constant),
                           "max_dx_score": entry.get("max_dx_score") or matched.get("max_dx_score") or 0},
            "stable_song_id": song_id, "constant_region": region, "constant_version": version,
            "catalog_revision": catalog.revision, "constant_source": matched["source"], "imported_constant": constant,
            "achievement": score if game == "maimai" else int(score), "fc_status": fc,
            "fs_status": entry.get("fs_status") or "none", "dx_score": entry.get("dx_score") or 0,
            "play_count": entry.get("play_count") or 0, "raw_data": entry.get("raw_data", {}),
            "dx_rating": 0, "chuni_rating": 0,
        }
        record[rating_field] = rating
        candidates[key] = (rank, matched["new"], record)

    if not candidates:
        why = "；".join(f"{item['曲名或ID']}（{item['原因']}）" for item in missed[:3])
        raise ValueError(f"没有符合筛选条件的可排名谱面。{why}")
    ranked = sorted(candidates.values(), key=lambda item: item[0], reverse=True)
    prefix = {"ap": "APBest", "fc": "FCBest"}.get(tag, "Best")
    old_n, new_n = (35, 15) if game == "maimai" else (30, 20)
    groups = [(None, 50, prefix)] if not split else [(False, old_n, "Past"+prefix), (True, new_n, "New"+prefix)]
    records = []
    total = 0
    for new, limit, label in groups:
        group = [r for _, is_new, r in ranked if new is None or is_new == new]
        total += sum(record[rating_field] for record in group[:limit])
        cutoff = group[limit-1][rating_field] if len(group) >= limit else None
        for i, record in enumerate(group, 1):
            if i > limit and not (keep_floor and record[rating_field] == cutoff):
                break
            record["clip_title_name"] = f"{label}_{i}"
            if game == "chunithm":
                chart = record["chart_data"]
                for side in ("cn", "jp"):
                    related = catalog.match(chart["song_name"], chart["artist"], "normal", chart["level_index"], side,
                                            provider="stable", provider_id=record["stable_song_id"])
                    record[f"constant_{side}"] = related["constant"] if related else None
                    record[f"constant_{side}_version"] = catalog.versions[side]
            records.append(record)
    for i, record in enumerate(records):
        record["order_in_archive"] = len(records) - i
    return {"game_type": game, "username": username, "game_version": f"{region.upper()} · {version}",
            "sub_type": tag or "best", "rating_mai": total if game == "maimai" else 0,
            "rating_chu": round(total / 50, 4) if game == "chunithm" else 0,
            "initial_records": records, "unmatched": missed, "catalog_revision": catalog.revision}


def oauth_entries(snapshot):
    from utils.score_selection import _identity
    provider, game = snapshot.provider, snapshot.game_type
    for row in snapshot.payload["records"]:
        key = _identity(row, provider, game)
        if key is None:
            continue
        music_id, typ, level = key
        fc = row.get("fc", row.get("full_combo"))
        fs = row.get("fs", row.get("full_chain"))
        if game == "chunithm":
            fc = chunithm_fc_status_to_label(fc)
            fs = chunithm_fs_status_to_label(provider, fs)
        yield {
            "query": {"title": row.get("title") or row.get("song_name"), "artist": row.get("artist"),
                      "chart_type": typ, "level_index": level, "provider": provider, "provider_id": music_id},
            "achievement": row.get("achievements") if game == "maimai" else row.get("score"),
            "fc_status": fc, "fs_status": fs, "play_count": row.get("play_count"),
            "dx_score": row.get("dxScore", row.get("dx_score")), "raw_data": row,
        }


def file_entries(source, text, query_type="all"):
    """Read official-site exports, community score backups, and the reiwa CHUNITHM export."""
    if source == "html":
        entries = read_maimai_html(text)["raw_records"]
    elif source == "dxcsv":
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
        if not {"title", "type", "difficulty", "achievementRate"} <= set(reader.fieldnames or ()):
            raise ValueError("请选择 DXRating 导出的成绩 CSV（需包含 title、type、difficulty、achievementRate）。")
        for row in reader:
            yield {"query": {"title": row["title"], "chart_type": {"std": "standard"}.get(row["type"], row["type"]),
                             "level_index": level_label_to_index("maimai", row["difficulty"]),
                             "provider": "dxrating", "provider_id": row.get("songId")},
                   "achievement": row["achievementRate"], "fc_status": row.get("comboFlag"), "fs_status": row.get("syncFlag"),
                   "dx_score": row.get("dxScore") or 0, "raw_data": row}
        return
    else:
        payload = json.loads(text.lstrip("\ufeff"))
        if source == "chuni":
            if not isinstance(payload, dict) or not isinstance(payload.get("score"), list):
                raise ValueError("请选择 CHUNITHM Player Data Downloader 导出的 JSON，需要包含 score 成绩列表。")
            for row in payload["score"]:
                level = level_label_to_index("chunithm", row["difficulty"])
                fc = "ajc" if row["score"] == 1010000 else "aj" if row.get("isAllJustice") else "fc" if row.get("isFullCombo") else "none"
                yield {"query": {"title": row["title"], "artist": row.get("artist"), "chart_type": "normal",
                                 "level_index": level}, "achievement": row["score"], "fc_status": fc, "raw_data": row}
            return
        if source == "mgbl":
            entries = mgbl_to_unified(payload["scores"])
        elif source == "dxjs":
            if not payload or not isinstance(payload, list) or "__dxrt__" not in str(payload[0].get("sheetId")):
                raise ValueError("此 JSON 不含旧版 DXRating 谱面标识，请改用 DXRating 成绩 CSV 导入。")
            entries = dxjs_to_unified(payload, {"query": query_type})
        elif source == "mujs":
            entries = mujs_to_unified(payload, {"query": query_type, "regional": True})
        else:
            raise ValueError("不支持的成绩文件格式。")
    for entry in entries:
        query = entry["query"]
        query["chart_type"] = {0: "standard", 1: "dx"}.get(query["chart_type"], "other")
        if query.get("id") is not None:
            query.update(provider="fish", provider_id=query["id"])
        yield entry


"""Search one regional release and freeze the selected chart into a custom archive."""
from unicodedata import normalize

from utils.archive_edit import recalculate_record_rating
from utils.regional_catalog import CHART_TYPES, REGIONS


def archive_region(version, records):
    region = str(version or "").partition(" · ")[0].lower()
    if region in REGIONS:
        return region
    current = {record.get("constant_region") for record in records} & REGIONS.keys()
    return next(iter(current)) if len(current) == 1 else "cn"


def chart_choices(catalog, query, region, level_index):
    text = normalize("NFKC", query).casefold().strip()
    if not text:
        return []
    results = []
    for song in catalog.by_id.values():
        terms = [normalize("NFKC", term).casefold() for term in
                 [song["title"], song.get("artist") or "", *song.get("aliases", [])]]
        if not any(text in term for term in terms):
            continue
        for chart in song["charts"]:
            if chart["difficulty"] != level_index or region not in chart["regions"]:
                continue
            results.append((text not in terms, song["title"], song.get("artist") or "", song["id"], chart["type"]))
    results.sort()
    return [(sid, kind, title, artist) for _, title, artist, sid, kind in results]


def custom_chart_record(catalog, choice, level_index, region, *, order, title, perfect):
    sid, kind, song_name, artist = choice
    match = catalog.match(song_name, artist, kind, level_index, region, provider="stable", provider_id=sid)
    if match is None:
        raise ValueError("所选区服中未找到该谱面，请重新搜索。")
    game = catalog.game
    max_dx_score = match.get("max_dx_score") or 0
    record = {
        "chart_data": {"game_type": game, "song_id": sid, "song_name": song_name, "artist": artist,
                       "chart_type": CHART_TYPES[game].index(kind), "level_index": level_index,
                       "difficulty": match["constant"], "max_dx_score": max_dx_score},
        "stable_song_id": sid, "constant_region": region, "constant_version": match["version"],
        "imported_constant": match["constant"], "constant_source": match.get("source") or "未知",
        "catalog_revision": match["revision"], "order_in_archive": order, "clip_title_name": title, "play_count": 0,
        "achievement": 0, "dx_score": 0, "fc_status": "none", "fs_status": "none",
    }
    if game == "chunithm":
        for side in ("cn", "jp"):
            related = catalog.match(song_name, artist, kind, level_index, side, provider="stable", provider_id=sid)
            record[f"constant_{side}"] = related["constant"] if related else None
            record[f"constant_{side}_version"] = catalog.versions[side]
        if perfect:
            record.update(achievement=1010000, fc_status="ajc", fs_status="fcr")
    elif perfect:
        record.update(achievement=101.0, dx_score=max_dx_score, fc_status="app", fs_status="fsdp")
    recalculate_record_rating(record, game)
    return record

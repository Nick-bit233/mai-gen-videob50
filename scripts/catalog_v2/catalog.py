"""Normalize public regional chart sources for the desktop app."""

from collections import Counter, defaultdict
from datetime import date
import math
import re
import unicodedata
from urllib.parse import urlsplit

REGIONS = ("cn", "jp", "intl")
BASE = "https://nickbit-maigen-images.oss-cn-shanghai.aliyuncs.com/metadata_json/v2"
IMAGE_HOSTS = {
    "dp4p6x0xfi5o9.cloudfront.net",
    "otoge-db.net",
    "shama.dxrating.net",
    "chunimaru.fuwamofu.net",
    "assets2.lxns.net",
    "new.chunithm-net.com",
}
CHU = ("BAS", "ADV", "EXP", "MAS", "ULT", "WE")
MAI = ("basic", "advanced", "expert", "master", "remaster")


def norm(text):
    return unicodedata.normalize("NFKC", str(text or "")).strip().casefold()


def number(v):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) and 0 < n < 30 else None


def region(s, kind, i, area, value, source, new):
    chart = s["charts"].setdefault((kind, i), dict(type=kind, difficulty=i, regions={}))
    chart["regions"][area] = dict(constant=number(value), source=source, new=new)


def song(key, title, artist):
    return dict(
        id=key, title=title, artist=artist or "", aliases=[], provider_ids={}, jackets=[], charts={}
    )


def alias(s, name):
    if name and name != s["title"] and name not in s["aliases"]:
        s["aliases"].append(name)


def cover(s, url):
    if url:
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.hostname in IMAGE_HOSTS
            and not parts.username
            and not parts.password
            and parts.port in (443, None)
            and url not in s["jackets"]
        ):
            s["jackets"].append(url)


def otoge(s, game, file):
    if file and re.fullmatch(r"[A-Za-z0-9._-]+", file):
        cover(s, f"https://otoge-db.net/{game}/jacket/{file}")


def unique(rows, key):
    result = {}
    for row in rows:
        k = key(row)
        if k:
            result[k] = None if k in result else row
    return result


def latest_cn(data):
    # The version dictionary also contains not-yet-served mainland versions.
    chart_versions = []
    for item in data["songs"]:
        groups = item["difficulties"]
        for charts in groups.values() if isinstance(groups, dict) else (groups,):
            chart_versions.extend(
                int(c["version"])
                for c in charts
                if c.get("version") and not c.get("disabled") and not item.get("disabled")
            )
    upper = max(chart_versions)
    latest = max(
        (v for v in data["versions"] if int(v["version"]) <= upper), key=lambda v: int(v["version"])
    )
    return latest["title"], int(latest["version"])


def title_artist(s):
    return (norm(s["title"]), norm(s.get("artist")))


def make_maimai(feed):
    dx = feed["dx"]
    versions = [v["version"] for v in dx["versions"]]
    enum = {re.sub("[^A-Z0-9]", "", v.upper()): v for v in versions}
    current = {}
    new_versions = {}
    for area in ("jp", "intl"):
        m = re.search(r"\b" + area + r"\s*:\s*VersionEnum\.([A-Za-z0-9_]+)", feed["dx_versions"])
        if not m:
            raise ValueError(f"Missing DXRating version for {area}")
        v = current[area] = enum[re.sub("[^A-Z0-9]", "", m[1].upper())]
        new_versions[area] = {v}
        if versions.index(v) >= versions.index("CiRCLE"):
            new_versions[area].add(versions[versions.index(v) - 1])
    current["cn"], cn_number = latest_cn(feed["lxm"])
    rows = {}
    ids = defaultdict(set)
    ot = unique(feed["otm"], title_artist)
    for raw in dx["songs"]:
        s = song(raw["id"], raw["title"], raw["artist"])
        rows[s["id"]] = s
        s["provider_ids"]["dxrating"] = s["id"]
        art = ot.get(title_artist(raw))
        if art:
            otoge(s, "maimai", art.get("image_url"))
        if re.fullmatch(r"[A-Za-z0-9_-]+", raw.get("imageName") or ""):
            cover(s, f"https://shama.dxrating.net/images/cover/v2/{raw['imageName']}.jpg")
        for c in raw["sheets"]:
            kind = {"std": "standard", "dx": "dx", "utage": "utage", "utage2p": "buddy"}[c["type"]]
            special = kind in ("utage", "buddy")
            if c.get("internalId"):
                ids[kind, int(c["internalId"])].add(s["id"])
            i = 5 if special else MAI.index(c["difficulty"])
            for area in c["serverIds"]:
                if area not in REGIONS:
                    continue
                if area == "cn":
                    region(s, kind, i, area, None, "dxrating-availability", None)
                    continue
                override = c.get("serverOverrides", {}).get(area, {})
                v = c.get("multiverInternalLevelValue", {}).get(current[area])
                if v is None:
                    v = override.get("levelValue", c["internalLevelValue"])
                region(
                    s,
                    kind,
                    i,
                    area,
                    None if special else v,
                    "dxrating",
                    override.get("version", c["version"]) in new_versions[area],
                )
            built = s["charts"].get((kind, i))
            total = c.get("noteCounts", {}).get("total")
            if built is not None and isinstance(total, int) and total > 0:
                built["max_dx_score"] = total * 3
    for a in dx.get("aliases", []):
        if a["song_id"] in rows:
            alias(rows[a["song_id"]], a.get("name"))
    names = unique(rows.values(), title_artist)
    fish = {int(s["id"]): s for s in feed["fishm"]}

    def locate(kind, num, lx, title, artist):
        keys = ids.get((kind, num), set())
        if len(keys) == 1:
            return rows[next(iter(keys))]
        matched = names.get((norm(title), norm(artist)))
        if matched is not None:
            return matched
        key = f"lx-mai-{lx}"
        return rows.setdefault(key, song(key, title, artist))

    for raw in feed["lxm"]["songs"]:
        if raw.get("disabled"):
            continue
        lx = int(raw["id"])
        for group, charts in raw["difficulties"].items():
            for c in charts:
                if c.get("disabled"):
                    continue
                kind = "buddy" if c.get("is_buddy") else group
                if kind not in ("standard", "dx", "utage", "buddy"):
                    continue
                num = lx + 10000 if kind == "dx" and lx < 10000 else lx
                s = locate(kind, num, lx, raw["title"], raw["artist"])
                s["provider_ids"]["lxns"] = str(lx)
                alias(s, raw["title"])
                cover(s, f"https://assets2.lxns.net/maimai/jacket/{lx}.png")
                f = fish.get(num)
                if f and norm(f["title"]) == norm(raw["title"]):
                    s["provider_ids"]["fish_" + kind] = str(num)
                else:
                    f = None
                new = f["basic_info"].get("is_new") if f else None
                if new is None and c.get("version"):
                    new = int(c["version"]) >= cn_number
                special = kind in ("utage", "buddy")
                i = 5 if special else int(c["difficulty"])
                v, source = number(c.get("level_value")), "lxns"
                if v is None and not special and f and i < len(f["ds"]):
                    v, source = f["ds"][i], "diving-fish"
                region(s, kind, i, "cn", None if special else v, source, new)
    for num, f in fish.items():
        kind = {"SD": "standard", "DX": "dx"}.get(f.get("type"))
        if not kind or num >= 100000:
            continue
        lx = num - 10000 if kind == "dx" and num >= 10000 else num
        s = locate(kind, num, lx, f["title"], f["basic_info"].get("artist"))
        s["provider_ids"]["fish_" + kind] = str(num)
        alias(s, f["title"])
        for i, v in enumerate(f["ds"][:5]):
            prior = s["charts"].get((kind, i), {}).get("regions", {}).get("cn", {})
            if prior.get("constant") is None and number(v) is not None:
                region(s, kind, i, "cn", v, "diving-fish", f["basic_info"].get("is_new"))
            built = s["charts"].get((kind, i))
            if built is not None and not built.get("max_dx_score") and i < len(f["charts"]):
                notes = f["charts"][i].get("notes", [])
                if notes and all(isinstance(n, int) and n >= 0 for n in notes):
                    built["max_dx_score"] = sum(notes) * 3
    return current, rows


def make_chunithm(feed):
    cn, threshold = latest_cn(feed["lxc"])
    version = max(
        (v for v in feed["chu_versions"] if v["release"] <= date.today().isoformat()),
        key=lambda v: v["release"],
    )
    if feed["support_as_of"] < version["release"]:
        raise ValueError("CHUNITHM JP prober snapshot predates current release")
    current = {"jp": version["version"], "intl": feed["chumar"]["gameVersion"], "cn": cn}
    rows = {}

    def entry(idx, raw):
        key = f"chuni-{int(idx)}"
        s = rows.setdefault(key, song(key, raw["title"], raw.get("artist")))
        alias(s, raw["title"])
        return s

    by_id = unique(feed["support"], lambda row: str(row["meta"].get("idx") or ""))
    by_img = unique(feed["support"], lambda row: (row["meta"].get("img"), norm(row["meta"]["title"])))
    ot = {str(v["id"]): v for v in feed["otc"]}
    for raw in feed["chu_jp"]:
        idx = str(raw["id"])
        s = entry(idx, raw)
        s["provider_ids"]["otoge"] = idx
        otoge(s, "chunithm", raw.get("image"))
        filename = raw.get("image")
        if re.fullmatch(r"[A-Za-z0-9_-]+\.(?:jpg|png)", filename or ""):
            cover(s, "https://new.chunithm-net.com/chuni-mobile/html/mobile/img/" + filename)
        matched = by_id.get(idx) or by_img.get((raw["image"].rsplit(".", 1)[0], norm(raw["title"])))
        if matched and norm(matched["meta"]["title"]) != norm(raw["title"]):
            matched = None
        for i, label in enumerate(CHU):
            if not raw.get("we_star" if i == 5 else "lev_" + label.lower()):
                continue
            c = matched["data"].get(label, {}) if matched else {}
            v = None if c.get("is_const_unknown", 1) else c.get("const")
            when = (matched or {}).get("meta", {}).get("release")
            if i == 4 and idx in ot:
                when = ot[idx].get("date_ult_added") or when
            when = str(when).replace("-", "") if when else ""
            new = when >= version["release"].replace("-", "") if re.fullmatch(r"\d{8}", when) else None
            region(
                s,
                "worldsend" if i == 5 else "normal",
                i,
                "jp",
                v,
                "chunisupport" if c else "sega-availability",
                new,
            )
    for raw in feed["chumar"]["songs"]:
        s = entry(raw["idx"], raw)
        s["provider_ids"].update(chunimaru=str(raw["idx"]), chunimaru_native=raw["id"])
        cover(s, raw["jacket"])
        for label, c in raw["charts"].items():
            i = CHU.index(label)
            region(
                s,
                "worldsend" if i == 5 else "normal",
                i,
                "intl",
                None if c.get("isConstUnknown") else c.get("const"),
                "chunimaru",
                raw.get("isNew"),
            )
    for raw in feed["lxc"]["songs"]:
        if raw.get("disabled"):
            continue
        s = entry(raw["id"], raw)
        s["provider_ids"]["lxns"] = str(raw["id"])
        cover(s, f"https://assets2.lxns.net/chunithm/jacket/{int(raw['id'])}.png")
        for c in raw["difficulties"]:
            if not c.get("disabled"):
                i = int(c["difficulty"])
                if i == 5 and c.get("origin_id"):
                    cover(s, f"https://assets2.lxns.net/chunithm/jacket/{int(c['origin_id'])}.png")
                region(
                    s,
                    "worldsend" if i == 5 else "normal",
                    i,
                    "cn",
                    c.get("level_value"),
                    "lxns",
                    int(c["version"]) >= threshold if c.get("version") else None,
                )
    historical_art = unique(feed.get("chuni_art", {}).get("songs", []), title_artist)
    fish_new_versions = set(feed["fishc_versions"]["version"])
    for raw in feed["fishc"]:
        idx = int(raw["id"])
        s = entry(idx, dict(title=raw["title"], artist=raw["basic_info"].get("artist", "")))
        s["provider_ids"]["fish"] = str(idx)
        cover(s, f"https://assets2.lxns.net/chunithm/jacket/{idx}.png")
        historical = historical_art.get(title_artist(s))
        if historical and re.fullmatch(r"[A-Za-z0-9_-]+\.(png|jpg)", historical.get("imageName") or ""):
            cover(
                s, "https://dp4p6x0xfi5o9.cloudfront.net/chunithm/img/cover/" + historical["imageName"]
            )
        if idx >= 8000:
            continue
        for i, v in enumerate(raw["ds"][:5]):
            prior = s["charts"].get(("normal", i), {}).get("regions", {}).get("cn", {})
            if prior.get("constant") is None and number(v) is not None:
                region(
                    s,
                    "normal",
                    i,
                    "cn",
                    v,
                    "diving-fish",
                    (
                        raw["basic_info"]["from"] in fish_new_versions
                        if raw["basic_info"].get("from")
                        else None
                    ),
                )
    return current, rows


def build(game, feed, revision):
    versions, rows = (make_maimai if game == "maimai" else make_chunithm)(feed)
    songs = []
    counts = Counter()
    for s in rows.values():
        if not s["charts"]:
            continue
        s["charts"] = [c for _, c in sorted(s["charts"].items())]
        for c in s["charts"]:
            for area, v in c["regions"].items():
                if v["constant"] is not None:
                    counts[area] += 1
        songs.append(s)
    if len(songs) < 1000 or min(counts[a] for a in REGIONS) < 2000:
        raise ValueError(f"Incomplete {game} catalog: {dict(counts)} ({len(songs)} songs)")
    return dict(
        schema_version=2,
        revision=revision,
        game=game,
        versions=versions,
        songs=sorted(songs, key=lambda s: s["id"]),
    )

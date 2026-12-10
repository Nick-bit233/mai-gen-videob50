"""Read and atomically install the public, per-region chart catalog."""
from collections import defaultdict
from contextlib import contextmanager
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
import unicodedata
from urllib.parse import urlsplit

import requests


BASE_URL = "https://nickbit-maigen-images.oss-cn-shanghai.aliyuncs.com/metadata_json/v2"
REGIONS = {"cn": "国服", "jp": "日服", "intl": "国际服"}
GAMES = ("maimai", "chunithm")
CHART_TYPES = {"maimai": ("standard", "dx", "utage", "buddy"),
               "chunithm": ("normal", "worldsend")}
JACKET_HOSTS = frozenset({"nickbit-maigen-images.oss-cn-shanghai.aliyuncs.com",
                          "otoge-db.net", "shama.dxrating.net", "chunimaru.fuwamofu.net",
                          "assets2.lxns.net", "new.chunithm-net.com", "dp4p6x0xfi5o9.cloudfront.net"})
_update_lock = threading.Lock()


class CatalogError(ValueError):
    pass


def _revision(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}", value):
        raise CatalogError("三服曲库版本号无效")
    return value


def jacket_url_allowed(url):
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return (parts.scheme == "https" and parts.netloc.lower() in JACKET_HOSTS
            and not parts.fragment and parts.path.startswith("/"))


def _name(value):
    if value == "\u3000":  # A song is literally titled IDEOGRAPHIC SPACE.
        return value
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def _type(game, value):
    if type(value) is int and 0 <= value < len(CHART_TYPES[game]):
        return CHART_TYPES[game][value]
    value = _name(value)
    return {"std": "standard", "sd": "standard", "we": "worldsend",
            "world's end": "worldsend", "world’s end": "worldsend"}.get(value, value)


class RegionalCatalog:
    def __init__(self, game, data):
        if (game not in GAMES or not isinstance(data, dict) or data.get("game") != game
                or data.get("schema_version") != 2):
            raise CatalogError("三服曲库格式或游戏类型无效")
        self.game = game
        self.revision = _revision(data.get("revision"))
        self.versions = data.get("versions")
        if not isinstance(self.versions, dict) or not all(
                isinstance(self.versions.get(r), str) and self.versions[r].strip() for r in REGIONS):
            raise CatalogError("三服曲库缺少区服版本")
        self.by_id = {}
        self._providers = defaultdict(set)
        self._names = defaultdict(set)
        self._charts = {}
        known = set()
        if not isinstance(data.get("songs"), list):
            raise CatalogError("三服曲库缺少歌曲列表")
        for song in data["songs"]:
            if not isinstance(song, dict):
                raise CatalogError("歌曲条目无效")
            sid = song.get("id")
            if not isinstance(sid, str) or not sid or sid in self.by_id or not _name(song.get("title")):
                raise CatalogError(f"歌曲标识缺失或重复：{sid}")
            aliases, ids = song.get("aliases", []), song.get("provider_ids", {})
            if (not isinstance(aliases, list) or not all(isinstance(x, str) for x in aliases)
                    or not isinstance(ids, dict) or not isinstance(song.get("charts"), list)):
                raise CatalogError(f"歌曲匹配字段无效：{sid}")
            jackets = song.get("jackets", [])
            if not isinstance(jackets, list):
                raise CatalogError(f"曲绘列表无效：{sid}")
            song = dict(song, jackets=[url for url in jackets if jacket_url_allowed(url)])
            self.by_id[sid] = song
            for name in [song["title"], *aliases]:
                if _name(name):
                    self._names[_name(name)].add(sid)
            for provider, identifier in ids.items():
                if identifier is not None and str(identifier):
                    self._providers[provider, str(identifier)].add(sid)
            for chart in song["charts"]:
                if not isinstance(chart, dict):
                    raise CatalogError(f"谱面数据无效：{sid}")
                kind, level = chart["type"], chart["difficulty"]
                key = (sid, kind, level)
                if (kind not in CHART_TYPES[game] or type(level) is not int or not 0 <= level <= 5
                        or key in self._charts or not isinstance(chart.get("regions"), dict)):
                    raise CatalogError(f"谱面标识缺失或重复：{key}")
                for region, row in chart["regions"].items():
                    if region not in REGIONS or not isinstance(row, dict):
                        raise CatalogError(f"谱面区服无效：{key}")
                    val = row.get("constant")
                    if val is not None:
                        if (type(val) not in (int, float) or not math.isfinite(val)
                                or not 0 < val < 30 or not row.get("source")):
                            raise CatalogError(f"谱面定数或来源无效：{key}")
                        known.add(region)
                    if row.get("new") is not None and type(row["new"]) is not bool:
                        raise CatalogError(f"新谱标记无效：{key}")
                self._charts[key] = chart
        if known != set(REGIONS):
            raise CatalogError("新曲库缺少一个或多个区服的有效定数")

    def _candidates(self, title, artist, provider=None, provider_id=None):
        candidates = self._names.get(_name(title), set())
        if provider_id is not None:
            key = str(provider_id)
            proved = ({key} if key in self.by_id else set()) if provider == "stable" else self._providers.get((provider, key), set())
            if proved:
                candidates = proved & candidates if candidates else proved
                if len(candidates) <= 1:
                    return candidates
        if artist and candidates:
            exact = {sid for sid in candidates if _name(self.by_id[sid].get("artist")) == _name(artist)}
            if exact or any(self.by_id[sid].get("artist") for sid in candidates):
                return exact
        return candidates

    def song(self, title, artist=None, *, stable_song_id=None):
        candidates = self._candidates(title, artist, "stable", stable_song_id)
        if len(candidates) == 1:
            return self.by_id[next(iter(candidates))]
        return None

    def match(self, title, artist, chart_type, level_index, region, *, provider=None, provider_id=None):
        if region not in REGIONS:
            raise CatalogError("未知定数区服")
        kind = _type(self.game, chart_type)
        if self.game == "maimai" and provider == "fish":
            provider = "fish_dx" if kind == "dx" else "fish_standard"
        try:
            level = int(level_index)
        except (TypeError, ValueError):
            return None
        candidates = self._candidates(title, artist, provider, provider_id)
        rows = [(sid, self._charts[sid, kind, level]) for sid in candidates if (sid, kind, level) in self._charts]
        if len(rows) != 1:
            return None
        sid, chart = rows[0]
        item = chart["regions"].get(region)
        if item is None:
            return None
        return dict(item, song_id=sid, title=self.by_id[sid]["title"], artist=self.by_id[sid].get("artist") or "",
                    max_dx_score=chart.get("max_dx_score"),
                    region=region, revision=self.revision, version=self.versions[region])


def _directory(root):
    return Path(root or Path.cwd()) / "music_metadata" / "regional"


def _pointer(directory):
    try:
        data = json.loads((directory / "current.json").read_text(encoding="utf-8"))
        _revision(data["revision"])
        _revision(data["directory"])
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return {}


@lru_cache(maxsize=8)
def _read_file(path, mtime_ns, size, game):
    return RegionalCatalog(game, json.loads(path.read_text(encoding="utf-8")))


def _read_game(folder, game, expected=None):
    path = folder / (game + ".json")
    stat = path.stat()
    catalog = _read_file(path, stat.st_mtime_ns, stat.st_size, game)
    if expected and catalog.revision != expected:
        raise CatalogError("文件与索引的曲库版本不一致")
    return catalog


def bundle_files(root=None):
    """Pick a complete, single revision for an offline distribution."""
    directory = _directory(root)
    pointer = _pointer(directory)
    folders = [(directory / "bundled", None)]
    if pointer:
        folders.insert(0, (directory / "releases" / pointer["directory"], pointer["revision"]))
    for folder, revision in folders:
        try:
            for game in GAMES:
                revision = _read_game(folder, game, revision).revision
        except (OSError, KeyError, TypeError, ValueError):
            continue
        return {f"music_metadata/regional/bundled/{game}.json": folder / (game + ".json") for game in GAMES}
    raise CatalogError("打包需要两款游戏同版本的三服曲库，请先在首页检查更新。")


def load_catalog(game, *, root=None):
    if game not in GAMES:
        raise CatalogError("未知游戏")
    directory = _directory(root)
    pointer = _pointer(directory)
    locations = [(directory / "bundled", None)]
    if pointer:
        locations.insert(0, (directory / "releases" / pointer["directory"], pointer["revision"]))
    for folder, revision in locations:
        try:
            return _read_game(folder, game, revision)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    raise CatalogError("三服曲库尚不可用，请在首页下载曲库。")


def check_due(root=None):
    checked = _pointer(_directory(root)).get("checked_at")
    return type(checked) not in (int, float) or not 0 <= time.time() - checked < 86400


@contextmanager
def _exclusive(directory):
    directory.mkdir(exist_ok=True, parents=True)
    with _update_lock, (directory / "update.lock").open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            if not stream.read(1):
                stream.write(b"0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # Closing the descriptor releases the lock on both platforms.


def _download(session, url, limit):
    with session.get(url, stream=True, timeout=(6, 30), allow_redirects=False) as reply:
        if reply.status_code != 200:
            raise CatalogError(f"三服曲库服务返回 HTTP {reply.status_code}")
        payload = bytearray()
        for chunk in reply.iter_content(65536):
            payload.extend(chunk)
            if len(payload) > limit:
                raise CatalogError("曲库文件超过大小上限")
        return payload


def sync_catalog(*, root=None, session=None, base_url=BASE_URL):
    """Validate both games before replacing the installed pointer."""
    from utils.style_config import write_json_atomic

    directory = _directory(root)
    with _exclusive(directory):
        own = session is None
        http = requests.Session() if own else session
        stage = None
        try:
            pointer = json.loads(_download(http, base_url + "/active.json", 65536))
            if pointer.get("schema_version") != 2:
                raise CatalogError("线上三服曲库版本不受支持")
            rev = _revision(pointer["revision"])
            previous = _pointer(directory)
            valid = False
            if previous.get("revision") == rev:
                try:
                    for game in GAMES:
                        _read_game(directory / "releases" / previous["directory"], game, rev)
                    valid = True
                except (ValueError, OSError, TypeError, KeyError):
                    pass
            if valid:
                installed = previous["directory"]
            else:
                releases = directory / "releases"
                releases.mkdir(exist_ok=True)
                stage = Path(tempfile.mkdtemp(prefix="v2-", dir=releases))
                for game in GAMES:
                    payload = _download(http, f"{base_url}/releases/{rev}/{game}.json", 48 * 1024 * 1024)
                    (stage / (game + ".json")).write_bytes(payload)
                    _read_game(stage, game, rev)
                installed = stage.name
            write_json_atomic(directory / "current.json", {"schema_version": 2, "revision": rev,
                              "directory": installed, "checked_at": time.time()})
            stage = None
            return rev
        finally:
            if stage is not None:
                shutil.rmtree(stage, ignore_errors=True)
            if own:
                http.close()

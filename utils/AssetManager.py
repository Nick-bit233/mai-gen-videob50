"""Resolve user artwork, local cache, the OSS mirror and original jacket sources."""
from concurrent.futures import ThreadPoolExecutor
from base64 import urlsafe_b64encode
from io import BytesIO
from pathlib import Path
import os
import threading
import time
from urllib.parse import quote, urlsplit
from uuid import uuid4

from PIL import Image
import requests
import yaml

from utils.DataUtils import query_songs_metadata, get_dxrating_api_endpoint, get_otoge_db_api_endpoint
from utils.regional_catalog import CatalogError, GAMES, jacket_url_allowed, load_catalog


def _safe_component(text):
    return bool(text and len(text) <= 160 and text not in (".", "..")
                and all(c.isalnum() or c in "-_." for c in text))


def _read_image(path):
    with Image.open(path) as image:
        if image.width * image.height > 16000000:
            raise ValueError("曲绘尺寸过大")
        return image.convert("RGBA")


def _proxies():
    path = Path("global_config.yaml")
    if path.is_file():
        with path.open(encoding="utf-8") as stream:
            config = yaml.load(stream, Loader=yaml.FullLoader) or {}
        address = config.get("PROXY_ADDRESS")
        if config.get("USE_PROXY") and address:
            address = address if "://" in address else "http://" + address
            return {"http": address, "https": address}
    return None


def _fetch_image(url, proxies):
    if not jacket_url_allowed(url):
        raise ValueError("曲绘地址不受支持")
    with requests.get(url, stream=True, timeout=(4, 9), proxies=proxies, allow_redirects=False) as reply:
        if reply.status_code != 200:
            raise ValueError(f"HTTP {reply.status_code}")
        data = bytearray()
        for chunk in reply.iter_content(65536):
            data.extend(chunk)
            if len(data) > 12 * 1024 * 1024:
                raise ValueError("曲绘文件过大")
    with _read_image(BytesIO(data)) as image:
        return image.resize((400, 400), Image.Resampling.LANCZOS)


class AssetManager:
    _executor = ThreadPoolExecutor(max_workers=4)
    _db = None
    _guard = threading.RLock()
    _pending = {}
    _failed_until = {}

    @classmethod
    def _get_db(cls):
        if cls._db is None:
            from db_utils.DatabaseDataHandler import get_database_handler
            cls._db = get_database_handler().db
        return cls._db

    @staticmethod
    def get_storage_path(game_type, image_code):
        if game_type not in GAMES or not _safe_component(image_code):
            raise ValueError("无效的曲绘缓存标识")
        return str((Path("static/assets/jackets") / game_type / (image_code + ".png")).resolve())

    @classmethod
    def _sources(cls, game, title, artist, stable_song_id):
        if game not in GAMES:
            return None, [], []
        try:
            song = load_catalog(game).song(title, artist, stable_song_id=stable_song_id)
        except CatalogError:
            song = None
        urls = list(song.get("jackets", [])) if song else []
        paths = []
        if urls:
            primary = urlsplit(urls[0])
            # The release may replace a song's cover. Cache the named artwork so
            # a later release with a new OSS object immediately gets the new art.
            token = "v2-" + primary.hostname.split(".")[0] + "-" + Path(primary.path).name
            if not _safe_component(token):
                token = "v2-" + urlsafe_b64encode(song["id"].encode("utf-8")).decode("ascii").rstrip("=")
            if _safe_component(token):
                paths.append(Path(cls.get_storage_path(game, token)))
        try:
            legacy = query_songs_metadata(game, title, artist) or {}
        except (ValueError, OSError):
            legacy = {}
        code = legacy.get("image_code_otoge")
        if isinstance(code, str) and _safe_component(code):
            otoge_url = f"{get_otoge_db_api_endpoint(game)}/{quote(code)}"
            if not urls or otoge_url in urls:
                paths.append(Path(cls.get_storage_path(game, code)))
            if not song or not song.get("jackets"):
                urls.append(otoge_url)
        dx_code = legacy.get("image_code_dxrating")
        if game == "maimai" and not (song and song.get("jackets")) and isinstance(dx_code, str) and _safe_component(dx_code):
            urls.append(f"{get_dxrating_api_endpoint(game)}/{quote(dx_code)}.jpg")
            if not paths:
                paths.append(Path(cls.get_storage_path(game, "dx-" + dx_code)))
        return paths[0] if paths else None, paths, list(dict.fromkeys(urls))

    @classmethod
    def _download(cls, path, urls):
        proxies = _proxies()
        failures = []
        for url in urls:
            try:
                image = _fetch_image(url, proxies)
            except (requests.RequestException, ValueError, OSError, Image.DecompressionBombError) as exc:
                failures.append(f"{urlsplit(url).hostname} ({exc.__class__.__name__}: {exc})")
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f".jacket-{uuid4().hex}.tmp")
            try:
                with image:
                    image.save(temporary, "PNG")
                os.replace(temporary, path)
                return path
            finally:
                temporary.unlink(missing_ok=True)
        raise OSError("曲绘各来源均不可用：" + "、".join(failures))

    @classmethod
    def _schedule(cls, path, urls):
        with cls._guard:
            if path in cls._pending:
                return cls._pending[path]
            if cls._failed_until.get(path, 0) > time.monotonic():
                return None
            def finished(future):
                with cls._guard:
                    cls._pending.pop(path, None)
                    if exc := future.exception():
                        cls._failed_until[path] = time.monotonic() + 60
                        print(f"[曲绘] {path.name}: {exc}")
                    else:
                        cls._failed_until.pop(path, None)
            future = cls._executor.submit(cls._download, path, urls)
            cls._pending[path] = future
            future.add_done_callback(finished)
            return future

    @classmethod
    def _resolve(cls, game, title, artist, stable_song_id=None, *, wait=False):
        path, cached, urls = cls._sources(game, title, artist, stable_song_id)
        for candidate in cached:
            try:
                return _read_image(candidate)
            except (ValueError, OSError, Image.DecompressionBombError):
                continue
        if path and urls:
            future = cls._schedule(path, urls)
            if wait and future is not None:
                try:
                    return _read_image(future.result())
                except (OSError, ValueError, Image.DecompressionBombError):
                    pass
        return None

    @classmethod
    def download_jacket(cls, game_type, title, artist):
        return cls._resolve(game_type, title, artist, wait=True)

    @classmethod
    def start_background_download(cls, chart_info_list):
        for item in chart_info_list:
            image = cls._resolve(item.get("game_type", "maimai"), item.get("title"), item.get("artist"),
                                 item.get("stable_song_id"))
            if image is not None:
                image.close()

    @classmethod
    def get_custom_jacket_path(cls, archive_id, chart_id):
        for asset in cls._get_db().get_assets(archive_id=archive_id, asset_type="custom_jacket"):
            if (asset.get("metadata") or {}).get("chart_id") == chart_id:
                path = asset.get("file_path")
                if path and Path(path).is_file():
                    return path
        return None

    @classmethod
    def get_jacket_image(cls, game_type, title, artist, archive_id=None, chart_id=None, *,
                         required=False, stable_song_id=None):
        if archive_id is not None and chart_id is not None:
            path = cls.get_custom_jacket_path(archive_id, chart_id)
            if path:
                try:
                    return _read_image(path)
                except (ValueError, OSError, Image.DecompressionBombError):
                    pass
        return cls._resolve(game_type, title, artist, stable_song_id, wait=required)

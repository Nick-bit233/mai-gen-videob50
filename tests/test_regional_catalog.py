import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from io import BytesIO

from PIL import Image
from requests import ConnectionError

from utils.regional_catalog import CatalogError, RegionalCatalog, bundle_files, load_catalog, sync_catalog
from utils.AssetManager import AssetManager


OSS = "https://nickbit-maigen-images.oss-cn-shanghai.aliyuncs.com/metadata_json/v2/jackets/sample.png"
ORIGIN = "https://otoge-db.net/maimai/jacket/sample.png"


def catalog(game, revision, value=13.6):
    kind = "dx" if game == "maimai" else "normal"
    return {"schema_version": 2, "revision": revision, "game": game,
            "versions": {"cn": "CN", "jp": "JP", "intl": "INTL"},
            "songs": [{"id": "song1", "title": "Example", "aliases": ["旧名"], "artist": "Artist",
                       "jackets": [OSS, ORIGIN], "provider_ids": {"fish_dx": "10123", "fish": "123"},
                       "charts": [{"type": kind, "difficulty": 3, "regions": {
                           "jp": {"constant": value, "source": "source-jp", "new": False},
                           "intl": {"constant": None, "source": "source-intl", "new": None},
                           "cn": {"constant": 13.3, "source": "source-cn", "new": True}}},
                                  {"type": kind, "difficulty": 2, "regions": {
                                      "intl": {"constant": 9.2, "source": "source-intl", "new": False}}}]}]}


class Reply:
    def __init__(self, data):
        self.data = data
        self.status_code = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, size):
        yield self.data


class Session:
    def __init__(self, revision, broken=None):
        self.rev = revision
        self.broken = broken

    def get(self, url, **kwargs):
        name = url.rsplit("/", 1)[1]
        if name == self.broken:
            return Reply(b"{")
        if name == "active.json":
            return Reply(json.dumps({"schema_version": 2, "revision": self.rev}).encode())
        return Reply(json.dumps(catalog(name[:-5], self.rev)).encode())


class RegionalCatalogTests(unittest.TestCase):
    def test_selection_never_guesses_a_region_or_an_ambiguous_title(self):
        data = catalog("maimai", "v1")
        clone = dict(data["songs"][0], id="another", artist="Other", provider_ids={})
        data["songs"].append(clone)
        source = RegionalCatalog("maimai", data)
        self.assertIsNone(source.match("Example", "", "DX", 3, "cn"))
        self.assertEqual(source.match("旧名", "Other", 1, 3, "cn")["song_id"], "another")
        self.assertEqual(source.match(None, None, 1, 3, "jp", provider="fish", provider_id=10123)["constant"], 13.6)
        self.assertIsNone(source.match("Example", "Artist", "dx", 3, "intl")["constant"])
        self.assertIsNone(source.match("Example", "Artist", "sd", 3, "cn"))

    def test_two_game_switch_and_failed_update(self):
        with tempfile.TemporaryDirectory() as root:
            sync_catalog(root=root, session=Session("first"))
            with self.assertRaises(ValueError):
                sync_catalog(root=root, session=Session("second", broken="chunithm.json"))
            for game in ("chunithm", "maimai"):
                self.assertEqual(load_catalog(game, root=root).revision, "first")
            sync_catalog(root=root, session=Session("second"))
            self.assertEqual(load_catalog("chunithm", root=root).revision, "second")
            self.assertEqual(len(bundle_files(root)), 2)
            current = json.loads((Path(root)/"music_metadata/regional/current.json").read_text())
            folder = Path(root)/"music_metadata/regional/releases"/current["directory"]
            (folder/"maimai.json").write_bytes(b"bad")
            sync_catalog(root=root, session=Session("second"))
            self.assertEqual(load_catalog("maimai", root=root).revision, "second")

    def test_only_complete_local_release_can_be_bundled(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)/"music_metadata/regional/bundled"
            folder.mkdir(parents=True)
            for game in ("maimai", "chunithm"):
                (folder/(game+".json")).write_text(json.dumps(catalog(game, game)))
            with self.assertRaises(CatalogError):
                bundle_files(root)

    def test_duplicate_charts_rejected_and_unrecognized_art_origin_skipped(self):
        data = catalog("maimai", "safe")
        data["songs"][0]["charts"] *= 2
        with self.assertRaises(CatalogError):
            RegionalCatalog("maimai", data)
        data = catalog("maimai", "safe")
        data["songs"][0]["jackets"] = ["https://example.org/a.png", OSS]
        source = RegionalCatalog("maimai", data)
        self.assertEqual(source.song("Example")["jackets"], [OSS])


class JacketTests(unittest.TestCase):
    def test_replacing_a_cover_does_not_reuse_the_old_song_cache(self):
        with patch("utils.AssetManager.load_catalog") as loader, patch(
                "utils.AssetManager.query_songs_metadata", return_value={"image_code_otoge": "old.png"}):
            lookup = loader.return_value.song
            lookup.return_value = {"id": "song1", "jackets": [OSS]}
            before, _, _ = AssetManager._sources("maimai", "Example", None, "song1")
            new_url = OSS.replace("sample.png", "new.png")
            lookup.return_value = {"id": "song1", "jackets": [new_url]}
            after, local, urls = AssetManager._sources("maimai", "Example", None, "song1")
            self.assertNotEqual(before, after)
            self.assertEqual(local, [after])
            self.assertEqual(urls, [new_url])

    def test_mirror_outage_or_bad_image_falls_back_then_reads_offline(self):
        buffer = BytesIO()
        Image.new("RGB", (17,17), "teal").save(buffer, "PNG")
        for failed in (ConnectionError("offline"), Reply(b"not an image")):
            with self.subTest(failed=type(failed).__name__), tempfile.TemporaryDirectory() as root:
                path = Path(root)/"cache.png"
                sources = (path, [path], [OSS, ORIGIN])
                with patch.object(AssetManager, "_sources", return_value=sources), patch(
                        "utils.AssetManager.requests.get", side_effect=[failed, Reply(buffer.getvalue())]) as get:
                    with AssetManager.get_jacket_image("maimai", "song", "artist", required=True) as image:
                        self.assertEqual(image.size, (400,400))
                    self.assertEqual([c.args[0] for c in get.call_args_list], [OSS, ORIGIN])
                with patch.object(AssetManager, "_sources", return_value=sources), patch(
                        "utils.AssetManager.requests.get", side_effect=AssertionError("network access")):
                    with AssetManager.get_jacket_image("maimai", "song", "artist", required=True) as image:
                        self.assertEqual(image.getpixel((0,0)), (0,128,128,255))

    def test_saved_custom_jacket_wins(self):
        with tempfile.TemporaryDirectory() as root:
            custom = Path(root)/"user.png"
            Image.new("RGB", (7,7), "red").save(custom)
            with patch.object(AssetManager, "get_custom_jacket_path", return_value=custom), patch.object(
                    AssetManager, "_sources", side_effect=AssertionError("unnecessary lookup")):
                with AssetManager.get_jacket_image("maimai", "song", "", 1, 3, required=True) as image:
                    self.assertEqual(image.size, (7,7))

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from db_utils.DatabaseDataHandler import DatabaseDataHandler
from db_utils.record_constants import CONSTANT_COLUMNS
from utils.chunithm_display import display_constants, saved_constants
from utils.chunithm_logos import LOGO_DIR, LOGOS, logo_path
from utils.ImageUtils import ChuniImageGenerater
from utils.style_config import normalize_style, preset_style


class LogoTests(unittest.TestCase):
    def test_catalog_names_and_unknown_versions(self):
        for region, version, filename in (
            ("cn", "CHUNITHM X-VERSE", "logo_cn_2027.png"),
            ("cn", "中二节奏2027", "logo_cn_2027.png"),
            ("jp", "CHUNITHM Mate PLUS", "logo_mate_plus.png"),
            ("jp", "Mate＋", "logo_mate_plus.png"),
            ("intl", "Mate", "logo_mate.png"),
            ("jp", "CHUNITHM Mate", "logo_mate.png"),
            ("intl", "X-VERSE-X", "logo_xversex.png"),
            ("jp", "X-VERSE", "logo_xverse.png"),
            ("jp", "VERSE", "logo_verse.png"),
        ):
            self.assertEqual(logo_path(region, version, {}), LOGO_DIR / filename)
        self.assertIsNone(logo_path("jp", "Future", {}))
        self.assertIsNone(logo_path("provider", "Mate", {}))
        for filename in LOGOS.values():
            with Image.open(LOGO_DIR / filename) as image:
                self.assertEqual(image.convert("RGBA").getextrema()[3], (0, 255))

    def test_saved_builtin_upgrades_but_custom_paths_survive(self):
        paths = {"constant_logo_latest": str(LOGO_DIR / "logo_latest_mate.png"),
                 "constant_logo_cn": "static/user/my-cn.png"}
        style = normalize_style({"style_name": "MATE", "asset_paths": paths}, "chunithm")
        assets = style["asset_paths"]
        self.assertEqual(Path(assets["constant_logo_latest"]).name, "logo_mate_plus.png")
        self.assertEqual(logo_path("intl", None, assets).name, "logo_mate.png")
        self.assertEqual(logo_path("cn", "2027", assets), Path(paths["constant_logo_cn"]))
        self.assertTrue(paths["constant_logo_latest"].endswith("logo_latest_mate.png"))

    def test_saved_versions_follow_the_values_in_each_column(self):
        style = preset_style("chunithm", "MATE")
        row = dict(difficulty="14.5", constant_cn=14.3, constant_jp=14.7,
                   constant_region="intl", constant_version="Mate",
                   constant_cn_version="X-VERSE", constant_jp_version="Mate PLUS")
        record = dict(saved_constants(row), title="Test", artist="Artist", level_index=3,
                      score=1009500, combo_type="aj", chain_type="none", ra=16.4)
        for mode, expected in (
            ("compare", [("logo_mate.png", "14.5"), ("logo_mate_plus.png", "14.7↑")]),
            ("cn", [("logo_cn_2027.png", "14.3")]),
            ("latest", [("logo_mate_plus.png", "14.7")]),
            ("archive", [("logo_mate.png", "14.5")]),
        ):
            with self.subTest(mode=mode), patch("PIL.Image.open", wraps=Image.open) as opened:
                style["options"]["chunithm_constant_display"] = mode
                with ChuniImageGenerater(style).GenerateOneAchievement(record) as image:
                    self.assertEqual(image.size, (1920, 1080))
                logos = [Path(c.args[0]).name for c in opened.call_args_list
                         if Path(c.args[0]).name.startswith("logo_")]
                values = [col[1] for col in display_constants(record, style)["columns"]]
                self.assertEqual(logos, [name for name, _ in expected])
                self.assertEqual(values, [value for _, value in expected])

    def test_old_database_reopens_and_preserves_original_chart_and_video_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            database = Path(folder) / "legacy.db"
            # Start with the records table as it was before the regional columns.
            with closing(sqlite3.connect(database)) as conn, conn:
                conn.execute("""CREATE TABLE records (
                    id INTEGER PRIMARY KEY, archive_id INTEGER, chart_id INTEGER, order_in_archive INTEGER,
                    achievement REAL, fc_status TEXT, fs_status TEXT, dx_score INTEGER, dx_rating INTEGER,
                    chuni_rating REAL, play_count INTEGER, clip_title_name TEXT, raw_data TEXT,
                    created_at TIMESTAMP, updated_at TIMESTAMP)""")
                conn.executescript(Path("db_utils/schema.sql").read_text(encoding="utf-8"))
                conn.execute("INSERT INTO users (id, username) VALUES (1, 'player')")
                conn.execute("INSERT INTO archives (id,user_id,archive_name,game_type) VALUES (1,1,'old','chunithm')")
                conn.execute("""INSERT INTO charts (id,game_type,song_id,chart_type,level_index,difficulty,song_name)
                                VALUES (1,'chunithm','test',0,3,'14.1','Example')""")
                conn.execute("""INSERT INTO records (archive_id,chart_id,order_in_archive,achievement,chuni_rating)
                                VALUES (1,1,0,1009000,16.1)""")
                conn.execute("""INSERT INTO configurations (archive_id,chart_id,comment_text,video_slice_start)
                                VALUES (1,1,'keep',3.5)""")
            for _ in range(2):
                handler = DatabaseDataHandler(str(database))
                self.assertEqual(handler.load_save_archive("player", "old"), 1)
                row, = handler.db.get_records_with_extented_data(1)
                self.assertTrue(all(row[k] is None for k in CONSTANT_COLUMNS))
                self.assertEqual((row["difficulty"], row["chuni_rating"]), ("14.1", 16.1))
                self.assertEqual((row["comment_text"], row["video_slice_start"]), ("keep", 3.5))

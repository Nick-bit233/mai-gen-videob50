"""Local regressions for the weekly public catalog producer."""

import copy
import unittest

from catalog import cover, make_chunithm, make_maimai, song


class RegionalDataTests(unittest.TestCase):
    def test_maimai_versions_are_independent_and_old_charts_can_enter_b15(self):
        raw = {
            "id": "dsng_1",
            "title": "Song",
            "artist": "Artist",
            "sheets": [
                {
                    "internalId": 20,
                    "type": "std",
                    "difficulty": "master",
                    "version": "CiRCLE PLUS",
                    "internalLevelValue": 14.5,
                    "multiverInternalLevelValue": {"CiRCLE PLUS": 14.2},
                    "serverOverrides": {"intl": {"levelValue": 14.0}},
                    "serverIds": ["jp", "intl", "cn"],
                    "noteCounts": {"total": 500},
                }
            ],
        }
        feed = {
            "dx_versions": "jp: VersionEnum.MAGiCAL, intl: VersionEnum.CiRCLEPLUS",
            "dx": {
                "versions": [{"version": v} for v in ("CiRCLE", "CiRCLE PLUS", "MAGiCAL")],
                "songs": [raw],
            },
            "otm": [],
            "fishm": [],
            "lxm": {
                "versions": [{"title": "CN", "version": 24000}],
                "songs": [
                    {
                        "title": "Song",
                        "artist": "Artist",
                        "id": 20,
                        "difficulties": {
                            "standard": [{"difficulty": 3, "version": 24000, "level_value": 13.8}]
                        },
                    }
                ],
            },
        }
        _, songs = make_maimai(feed)
        chart = songs["dsng_1"]["charts"][("standard", 3)]
        regs = chart["regions"]
        self.assertEqual([regs[k]["constant"] for k in ("cn", "jp", "intl")], [13.8, 14.5, 14.2])
        self.assertTrue(regs["jp"]["new"])
        self.assertEqual(chart["max_dx_score"], 1500)
        self.assertEqual(songs["dsng_1"]["provider_ids"]["lxns"], "20")

    def test_chunithm_mainland_version_tracks_the_served_catalog_and_jp_epoch(self):
        feed = {
            "support_as_of": "2025-01-02",
            "chu_versions": [{"version": "New JP", "release": "2025-01-01"}],
            "chumar": {"gameVersion": "Old INTL", "songs": []},
            "otc": [],
            "fishc": [],
            "fishc_versions": {"version": ["CN"]},
            "support": [
                {
                    "meta": {"idx": "8", "title": "Song", "release": "2025-01-01"},
                    "data": {"MAS": {"const": 14.7, "is_const_unknown": 1}},
                }
            ],
            "chu_jp": [
                {"id": "8", "title": "Song", "artist": "Artist", "lev_mas": "14+", "image": "abc.jpg"}
            ],
            "lxc": {
                "versions": [{"title": "CN", "version": 24000}, {"title": "Future", "version": 24500}],
                "songs": [
                    {
                        "title": "Song",
                        "artist": "Artist",
                        "id": 8,
                        "difficulties": [{"difficulty": 3, "version": 24000, "level_value": 14.2}],
                    }
                ],
            },
        }
        versions, songs = make_chunithm(feed)
        self.assertEqual(versions["cn"], "CN")
        regs = songs["chuni-8"]["charts"][("normal", 3)]["regions"]
        self.assertTrue(regs["cn"]["new"])
        self.assertIsNone(regs["jp"]["constant"])
        self.assertNotIn("intl", regs)
        stale = copy.deepcopy(feed)
        stale["support_as_of"] = "2024-12-18"
        with self.assertRaisesRegex(ValueError, "predates"):
            make_chunithm(stale)

    def test_remote_jacket_allowlist(self):
        s = song("id", "Song", "")
        cover(s, "https://unrelated.invalid/a.png")
        cover(s, "https://assets2.lxns.net/chunithm/jacket/8.png")
        self.assertEqual(s["jackets"], ["https://assets2.lxns.net/chunithm/jacket/8.png"])


if __name__ == "__main__":
    unittest.main()

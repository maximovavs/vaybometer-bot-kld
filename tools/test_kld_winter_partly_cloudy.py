"""Offline selector and cover checks: one qualified archive background."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import curated_fallback_kld as cf
from kld_informative_cover import (
    extract_kld_cover_facts, render_kld_informative_cover, validate_kld_cover_semantics,
)

FIXTURE = """<b>🌅 Калининградская область сегодня (19.12.2026)</b>
🏙 Калининград — 6/3 °C • 🌤 переменная облачность • 💨 3 м/с • порывы до 7 м/с
"""
SCENARIO = "winter_partly_cloudy"
ASSET = "kld_kant_cathedral_winter_mixed_01"


class WinterPartlyCloudy(unittest.TestCase):
    def setUp(self):
        self.md = extract_kld_cover_facts(FIXTURE, post_type="morning")

    def scenario(self, md, mode="morning", text=FIXTURE):
        return cf.scenario_for_metadata(md, post_type=mode, source_text=text)

    def test_allowed_months(self):
        for month in (12, 1, 2, 3):
            with self.subTest(month=month):
                md = dict(self.md, date=f"19.{month:02}.2026")
                self.assertEqual(self.scenario(md), SCENARIO)

    def test_bad_wrong_date_or_time_never_new_asset(self):
        for edits, mode in [
            ({"date": "19.04.2026"}, "morning"),
            ({"date": "31.02.2026"}, "morning"),
            ({"date": ""}, "morning"),
            ({"visual_period": "night"}, "morning"),
            ({"visual_period": "twilight"}, "morning"),
            ({}, "evening"),
            ({}, "fx"),
        ]:
            with self.subTest(edits=edits, mode=mode):
                try:
                    self.assertNotEqual(self.scenario(dict(self.md, **edits), mode), SCENARIO)
                except RuntimeError as err:
                    self.assertIn("no compatible scenario", str(err))

    def test_missing_or_unqualified_evidence_refused(self):
        for edits in (
                {"weather_main": "unknown"}, {"precipitation_display": None},
                {"actual_precipitation": True}, {"storm_gust": True}, {"dust_haze": True},
                {"hazard_reasons": ["ледяной дождь"]}):
            with self.subTest(edits=edits):
                md = copy.deepcopy(self.md)
                md["weather"].update(edits)
                with self.assertRaises(RuntimeError):
                    self.scenario(md)
        with self.assertRaises(RuntimeError):
            self.scenario(self.md, text=FIXTURE + "Погодные данные неполные")

    def test_temperatures(self):
        for temp in (None, float("nan"), float("inf"), True, "4"):
            with self.subTest(temp=temp):
                md = copy.deepcopy(self.md)
                md["actual_values"]["temp_min_c"] = temp
                with self.assertRaises(RuntimeError):
                    self.scenario(md)
        for temp in (-2, 0):
            md = copy.deepcopy(self.md)
            md["actual_values"]["temp_min_c"] = temp
            self.assertEqual(self.scenario(md), "frost")

    def test_existing_special_routes_keep_priority(self):
        for flags, scenario in [
            ({"precipitation_display": "rain"}, "rain_day"),
            ({"precipitation_display": "snow"}, "snow"),
            ({"precipitation_display": "snow", "strong_wind": True}, "heavy_snow"),
            ({"precipitation_display": "mixed_snow_rain"}, "slush"),
            ({"fog": True}, "fog"), ({"reduced_visibility": True}, "fog"),
            ({"strong_wind": True}, "strong_wind"),
            ({"thunderstorm": True}, "strong_wind"),
            ({"weather_main": "clear"}, "winter_clear"),
            ({"weather_main": "cloudy"}, "winter_overcast"),
        ]:
            with self.subTest(flags=flags):
                md = copy.deepcopy(self.md)
                md["weather"].update(flags)
                self.assertEqual(self.scenario(md), scenario)

    def test_native_renderer_and_semantics(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "preview.png"
            result = render_kld_informative_cover(FIXTURE, post_type="morning", output_path=dst)
            self.assertEqual((result["curated_scenario"], result["curated_asset_id"]), (SCENARIO, ASSET))
            self.assertEqual(validate_kld_cover_semantics(FIXTURE, result, post_type="morning")["errors"], [])
            with Image.open(dst) as im:
                self.assertEqual(im.size, (1080, 1350))
                attr = json.loads(im.info["archive_attribution"])
                self.assertEqual(attr["sha256"], hashlib.sha256((cf.ASSET_ROOT / attr["file"]).read_bytes()).hexdigest())
            x0,y0,x1,y1 = result["facts_safe_bbox"]
            for block in result["fact_layout"]:
                self.assertEqual(" ".join(block["lines"]), block["source_fact"])
                for x,y,r,b in block["bboxes"]:
                    self.assertTrue(x0 <= x < r <= x1 and y0 <= y < b <= y1)
            bad = dict(result, curated_asset_id="kld_winter_clear_01")
            self.assertIn("winter partly cloudy asset mismatch",
                          validate_kld_cover_semantics(FIXTURE, bad, post_type="morning")["errors"])
            with self.assertRaisesRegex(RuntimeError, "not eligible"):
                render_kld_informative_cover(FIXTURE, post_type="morning",
                                             output_path=dst, curated_asset_id="kld_winter_clear_01")

    def test_tampered_asset_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / cf._MANIFEST["archive_assets"][ASSET]["file"]).write_bytes(b"not original")
            with patch.object(cf, "ASSET_ROOT", folder):
                with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
                    cf.render_curated_cover(self.md, post_type="morning", source_text=FIXTURE,
                                           output_path=folder / "should-not-render.png")
                self.assertFalse((folder / "should-not-render.png").exists())


if __name__ == "__main__":
    unittest.main()

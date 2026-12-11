#!/usr/bin/env python3
"""Offline selection/abort regression: no provider calls, atlas reads or PNG writes."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import curated_fallback_kld as curated


def metadata(weather=None, *, day="12.12.2026", temps=(6, 1), period=""):
    return {
        "date": day,
        "weather": {"precipitation_display": "none", **(weather or {})},
        "actual_values": {"temp_max_c": temps[0], "temp_min_c": temps[1]},
        "visual_period": period,
        "facts": [],
    }


class CuratedWeatherTruth(unittest.TestCase):
    def assert_aborts_before_atlas(self, meta, text="", mode="morning", **kwargs):
        before = deepcopy(meta)
        with TemporaryDirectory() as temp, patch.object(
            curated, "_load_atlas", side_effect=AssertionError("atlas must not be loaded")
        ) as atlas:
            output = Path(temp) / "cover.png"
            with self.assertRaisesRegex(RuntimeError, "KLD curated background unavailable"):
                curated.render_curated_cover(
                    meta, post_type=mode, source_text=text, output_path=output, **kwargs
                )
            atlas.assert_not_called()
            self.assertFalse(output.exists())
            self.assertFalse(output.with_name(output.name + ".tmp").exists())
        self.assertEqual(meta, before)

    def test_unknown_missing_and_unsupported(self):
        for value in (None, "unknown", "", "unexpected", "rain", "drizzle", "snow", "fog", "storm"):
            for mode in ("morning", "evening"):
                with self.subTest(value=value, mode=mode):
                    self.assert_aborts_before_atlas(metadata({"weather_main": value}), mode=mode)
        for raw in ({}, {"weather": None}, {"weather": []}, metadata()):
            with self.subTest(raw=raw):
                self.assert_aborts_before_atlas(raw)

    def test_unknown_with_other_context_and_explicit_asset_override(self):
        cases = (
            (metadata({"weather_main": "unknown"}, temps=(None, None)), "погодные данные неполные"),
            (metadata({"weather_main": "unknown"}, temps=(-2, -5)), "мороз"),
            (metadata({"weather_main": "unknown"}, period="night"), "ночь"),
            (metadata({"weather_main": "unknown"}), "Закат: 16:16"),
            (metadata({"weather_main": "unknown"}), "Закат; сумерки"),
            (metadata({"weather_main": "unknown"}), "🧭 Главный сценарий: мягко, облачно."),
            (metadata({"weather_main": "unknown"}), "☀️ ясно"),
        )
        for meta, text in cases:
            for mode in ("morning", "evening"):
                with self.subTest(text=text, mode=mode):
                    self.assert_aborts_before_atlas(meta, text, mode, asset_id="kld_clear_01")

    def test_known_but_incompatible(self):
        for weather in (
            {"weather_main": "clear", "dust_haze": True},
            {"weather_main": "clear", "actual_precipitation": True},
            {"weather_main": "clear", "precipitation_display": "unrecognized"},
            {"weather_main": "partly_cloudy"},
        ):
            with self.subTest(weather=weather):
                self.assert_aborts_before_atlas(metadata(weather))

    def test_confirmed_cloudy_without_editorial_text(self):
        self.assertEqual(curated.select_asset(metadata({"weather_main": "cloudy"}), post_type="morning")[0], "winter_overcast")

    def test_empty_or_missing_qualified_pool(self):
        meta = metadata({"weather_main": "clear"}, day="12.07.2026")
        for pools in ({}, {"clear": ()}):
            with self.subTest(pools=pools), patch.object(curated, "_SCENARIO_POOLS", pools):
                self.assert_aborts_before_atlas(meta)

    def test_all_existing_weather_scenarios_preserve_selection(self):
        cases = (
            ("clear", {"weather_main": "clear"}, "12.07.2026", (20, 12), "morning", "ясно", ""),
            ("winter_clear", {"weather_main": "clear"}, "12.12.2026", (6, 1), "morning", "ясно", ""),
            ("sunset", {"weather_main": "clear"}, "12.07.2026", (20, 12), "evening", "ясно; закат", ""),
            ("overcast", {"weather_main": "cloudy"}, "12.07.2026", (20, 12), "morning", "облачно", ""),
            ("winter_overcast", {"weather_main": "cloudy"}, "12.12.2026", (6, 1), "morning", "пасмурно", ""),
            ("rain_day", {"precipitation_display": "rain"}, "12.12.2026", (None, None), "morning", "дождь", ""),
            ("rain_evening", {"precipitation_display": "drizzle"}, "12.12.2026", (None, None), "evening", "морось", ""),
            ("fog", {"fog": True}, "12.12.2026", (None, None), "morning", "туман", ""),
            ("snow", {"precipitation_display": "snow"}, "12.12.2026", (-2, -5), "morning", "снег", ""),
            ("heavy_snow", {"precipitation_display": "snow", "strong_wind": True}, "12.12.2026", (-2, -5), "morning", "снег", ""),
            ("frost", {"weather_main": "clear"}, "12.12.2026", (-2, -5), "morning", "мороз", ""),
            ("frost_evening", {"weather_main": "clear"}, "12.12.2026", (-2, -5), "evening", "мороз; закат", ""),
            ("slush", {"precipitation_display": "mixed_snow_rain"}, "12.12.2026", (2, 0), "morning", "снег и дождь", ""),
            ("strong_wind", {"strong_wind": True}, "12.12.2026", (None, None), "morning", "ветер", ""),
            ("windy_autumn", {"strong_wind": True}, "12.10.2026", (None, None), "morning", "ветер", ""),
            ("night", {"weather_main": "clear"}, "12.07.2026", (20, 12), "evening", "ясно", "night"),
        )
        covered = set()
        for expected, weather, day, temps, mode, text, period in cases:
            with self.subTest(scenario=expected):
                meta = metadata({"weather_main": "unknown", **weather}, day=day, temps=temps, period=period)
                before = deepcopy(meta)
                scenario, ordered, pool = curated.ordered_asset_candidates(meta, post_type=mode, source_text=text)
                self.assertEqual(scenario, expected)
                self.assertEqual(set(ordered), set(pool))
                self.assertEqual(len(ordered), len(pool))
                self.assertEqual(curated.select_asset(meta, post_type=mode, source_text=text), (scenario, ordered[0], pool))
                self.assertEqual(meta, before)
                covered.add(scenario)
        self.assertEqual(covered, set(curated._SCENARIO_POOLS))

    def test_typed_hazards_and_fog_still_precede_unknown(self):
        cases = (
            ({"hazard_reasons": ["гроза"]}, "winter_overcast"),
            ({"hazard_reasons": ["сильный снег"]}, "snow"),
            ({"hazard_reasons": ["ледяной дождь"]}, "rain_evening"),
            ({"hazard_reasons": ["сильный снег"], "wind_hazard": True}, "heavy_snow"),
            ({"hazard_reasons": ["порывы до 22 м/с"], "wind_hazard": True}, "strong_wind"),
            ({"mixed_visibility": True}, "fog"),
            ({"reduced_visibility": True}, "fog"),
            ({"thunderstorm": True}, "strong_wind"),
        )
        for flags, scenario in cases:
            with self.subTest(flags=flags):
                meta = metadata({"weather_main": "unknown", **flags}, temps=(None, None))
                before = deepcopy(meta)
                self.assertEqual(curated.select_asset(meta, post_type="evening")[0], scenario)
                self.assertEqual(meta, before)

    def test_incomplete_payload_and_moved_editorial_rows_do_not_supply_weather(self):
        title = "<b>🌅 Калининград сегодня (12.12.2026)</b>"
        city = "🏙 Калининград — погодные данные неполные"
        plan = "✅ План: уточнить прогноз."
        scenario = "🧭 Главный сценарий: облачно."
        for rows in ((title, city, scenario, plan), (title, scenario, plan, city)):
            meta = metadata({"weather_main": "unknown"}, temps=(None, None))
            self.assert_aborts_before_atlas(meta, "\n".join(rows))


class ImageFirstWeatherTruth(unittest.TestCase):
    """Exercise the unchanged orchestration with actual selector aborts and no I/O delivery."""

    def _exercise(self, mode, *, wrong_date=False, preview_failed=False, expire=False, repeat=False):
        import json
        import os
        import subprocess
        from datetime import date, datetime, time
        from types import SimpleNamespace
        from contextlib import ExitStack
        import kld_image_first as publisher
        import kld_morning_cycle as morning
        import kld_evening_cycle as evening

        slot = date(2026, 12, 11)
        target = "2026-12-11" if mode == "morning" else "2026-12-12"
        header = ("Калининград сегодня" if mode == "morning" else "Калининградская область завтра")
        day = "10.12.2026" if wrong_date else ("11.12.2026" if mode == "morning" else "12.12.2026")
        body = f"<b>🌅 {header} ({day})</b>\n⚠️ Погодные данные неполные.\n#Калининград"
        schedule = "50 4 * * *" if mode == "morning" else "50 13 * * *"
        env = {"GITHUB_EVENT_NAME": "schedule", "GITHUB_EVENT_SCHEDULE": schedule, "GITHUB_RUN_ATTEMPT": "1"}
        if mode == "morning":
            env.update(KLD_MORNING_SLOT_DATE=slot.isoformat(), KLD_MORNING_SLOT_SCHEDULE=schedule)
        else:
            env.update(KLD_EVENING_SLOT_DATE=slot.isoformat())
        clock = [datetime.combine(slot, time(5 if mode == "morning" else 14), morning.TZ)]
        sent = []
        events = []
        with TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            result_path = root / "image.json"
            stack.enter_context(patch.dict(os.environ, env, clear=True))
            stack.enter_context(patch.object(morning, "local_now", side_effect=lambda *a, **k: clock[0]))
            stack.enter_context(patch.object(evening, "local_now", side_effect=lambda *a, **k: clock[0]))
            atlas = stack.enter_context(patch.object(curated, "_load_atlas", side_effect=AssertionError("atlas forbidden")))

            def process(cmd, **_kwargs):
                events.append(cmd[0])
                if cmd[0] == "preview":
                    return SimpleNamespace(returncode=1 if preview_failed else 0, stdout=f"{publisher.FORMAT_V2_BEGIN}\n{body}\n{publisher.FORMAT_V2_END}\n")
                self.assertEqual(cmd, ["image"])
                self.assertEqual((root / "message.txt").read_text().strip(), body)
                try:
                    curated.render_curated_cover(
                        metadata({"weather_main": "unknown"}, temps=(None, None)),
                        post_type=mode, source_text=body, output_path=root / "cover.png",
                    )
                except RuntimeError as exc:
                    self.assertIn("KLD curated background unavailable", str(exc))
                    result_path.write_text(json.dumps({
                        "result": "failed_nonfatal", "backend": "none",
                        "error_type": type(exc).__name__, "error_message": str(exc),
                        "telegram_image_sent": False, "history_recorded": False,
                    }))
                else:
                    self.fail("unknown image must not be produced")
                if expire:
                    clock[0] = datetime(2026, 12, 12, 0, tzinfo=morning.TZ)
                return SimpleNamespace(returncode=0)

            def deliver(path):
                events.append("send_text")
                sent.append(Path(path).read_text().strip())
                return [101]

            def run():
                return publisher.run_image_first_publication(
                    mode=mode, preview_cmd=["preview"], image_cmd=["image"], send_text=deliver,
                    message_path=root / "message.txt", preview_log_path=root / "preview.log",
                    result_path=result_path, prompt_metadata_path=root / "prompt.json",
                    run_process=process, production=True, production_chat_id="offline-fixture",
                    target_date=target, delivery_dir=root / "delivery",
                )

            if preview_failed or wrong_date or expire:
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    run()
                self.assertEqual(sent, [])
                self.assertNotIn("send_text", events)
                self.assertFalse((root / "delivery").exists())
                if not expire:
                    self.assertNotIn("image", events)
            else:
                first = run()
                self.assertEqual(events, ["preview", "image", "send_text"])
                self.assertEqual(sent, [body])
                self.assertEqual(first["result"], "failed_nonfatal")
                self.assertFalse(first["telegram_image_sent"])
                self.assertFalse(first["history_recorded"])
                receipt = publisher.load_kld_delivery_receipt(target_date=target, post_type=mode, production_chat_id="offline-fixture", delivery_dir=root / "delivery")
                self.assertTrue(receipt["text_delivered"])
                self.assertFalse(receipt["image_delivered"])
                if repeat:
                    second = run()
                    self.assertTrue(second["text_send_skipped_receipt"])
                    self.assertEqual(sent, [body])
                    self.assertEqual(events, ["preview", "image", "send_text", "preview", "image"])
            self.assertFalse((root / "cover.png").exists())
            atlas.assert_not_called()

    def test_text_once_and_receipt_recovery(self):
        for mode in ("morning", "evening"):
            with self.subTest(mode=mode):
                self._exercise(mode, repeat=True)

    def test_wrong_date_or_failed_preview_never_delivers(self):
        for mode in ("morning", "evening"):
            for opts in ({"wrong_date": True}, {"preview_failed": True}):
                with self.subTest(mode=mode, opts=opts):
                    self._exercise(mode, **opts)

    def test_expired_slot_after_image_abort_never_delivers(self):
        for mode in ("morning", "evening"):
            with self.subTest(mode=mode):
                self._exercise(mode, expire=True)


def run_suite():
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(cls) for cls in (
        CuratedWeatherTruth, ImageFirstWeatherTruth,
    ))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise AssertionError("KLD curated weather truth regressions failed")


if __name__ == "__main__":
    run_suite()

#!/usr/bin/env python3
"""Deterministic Night Minimum R1 and consumer text contracts. No live I/O."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kld_night_minimum import META, SOURCE, forecast_line, night_minimum, record_forecast
from kld_weather_payload import KLD_TZ, DayPayload

DAY = date(2026, 12, 31)
NEXT = DAY + timedelta(days=1)
ZONE = ZoneInfo(KLD_TZ)
START = datetime(2026, 12, 31, 4, tzinfo=timezone.utc)
RECEIVED = START + timedelta(seconds=2)
NOW = START + timedelta(seconds=3)
COORDS = (54.710426, 20.452214)


def raw_fixture():
    # Distinct values outside/inside interval, including both fractional
    # boundary hours. The daily low must never be substituted for night.
    start = datetime.combine(DAY, datetime.min.time(), ZONE)
    stamps = [(start + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(48)]
    temperatures = [4.0] * 48
    temperatures[3] = -9.0  # Previous morning, not the requested night.
    temperatures[16] = -5.0  # Before 16:15 sunset, coverage only.
    temperatures[25] = 0.0
    temperatures[31] = -2.0
    temperatures[33] = -6.0  # After 08:40 sunrise, coverage only.
    return {
        "timezone": KLD_TZ, "utc_offset_seconds": 7200,
        "hourly": {"time": stamps, "temperature_2m": temperatures, "weathercode": [3] * 48},
        "daily": {"time": [DAY.isoformat(), NEXT.isoformat()],
                  "sunset": [f"{DAY}T16:15", f"{NEXT}T16:16"],
                  "sunrise": [f"{DAY}T08:40", f"{NEXT}T08:40"],
                  "temperature_2m_max": [6, 6], "temperature_2m_min": [-10, -7],
                  "weathercode": [3, 3]},
        "hourly_units": {"temperature_2m": "°C", "weathercode": "wmo code"},
        "daily_units": {"temperature_2m_max": "°C", "temperature_2m_min": "°C",
                        "sunset": "iso8601", "sunrise": "iso8601"},
    }


def annotate(payload, *, received=RECEIVED, coords=COORDS, start=DAY, end=NEXT):
    record_forecast(payload, received_at=received, start_date=start.isoformat(),
                    end_date=end.isoformat(), latitude=coords[0], longitude=coords[1])
    return payload


def qualified(payload, *, day=DAY, run=START, now=NOW, coords=COORDS):
    return night_minimum(payload, day, run_started_at=run, as_of=now, coordinates=coords)


class NightMinimumContract(unittest.TestCase):
    def test_fractional_boundaries_year_crossing_not_daily_min(self):
        p = annotate(raw_fixture())
        result = qualified(p)
        self.assertIsNotNone(result)
        self.assertEqual((result.sunset.hour, result.sunset.minute, result.sunrise.hour, result.sunrise.minute), (16, 15, 8, 40))
        self.assertEqual(result.hourly_points, 16)
        self.assertEqual(result.temperature_c, -2.0)
        self.assertEqual(result.line(), "🌡 Ночной минимум 31.12.2026–01.01.2027: -2 °C (воздух, по часовому прогнозу)")
        self.assertEqual(p[META]["source"], SOURCE)

    def test_date_subclass_and_datetime_rejection(self):
        class LocalDate(date):
            pass
        p = annotate(raw_fixture())
        self.assertEqual(qualified(p, day=LocalDate(2026, 12, 31)).temperature_c, -2.0)
        self.assertIsNone(qualified(p, day=START))

    def test_exact_boundaries_included(self):
        p = raw_fixture()
        p["daily"]["sunset"][0] = f"{DAY}T16:00"
        p["daily"]["sunrise"][1] = f"{NEXT}T09:00"
        result = qualified(annotate(p))
        self.assertEqual((result.temperature_c, result.hourly_points), (-6.0, 18))

    def test_positive_zero_and_small_negative_preserved(self):
        for value in (1.0, 0.0, -0.01):
            with self.subTest(value=value):
                p = raw_fixture()
                p["hourly"]["temperature_2m"][17:33] = [value] * 16
                result = qualified(annotate(p))
                self.assertEqual(result.temperature_c, value)
                self.assertIn(f": {str(value).removesuffix('.0')} °C", result.line())
                self.assertNotIn("голол", result.line())
                self.assertNotIn("замороз", result.line())

    def test_every_required_hour_including_brackets(self):
        for index in range(16, 34):
            with self.subTest(index=index):
                p = raw_fixture()
                p["hourly"]["temperature_2m"][index] = None
                self.assertIsNone(qualified(annotate(p)))
                p = raw_fixture()
                p["hourly"]["time"][index] = "broken"
                self.assertIsNone(qualified(annotate(p)))

    def test_duplicate_offset_and_missing_alignment(self):
        p = raw_fixture()
        for key in p["hourly"]:
            p["hourly"][key].append(p["hourly"][key][24])
        p["hourly"]["time"][-1] = f"{DAY}T22:00+00:00"
        self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); p["hourly"]["temperature_2m"].pop()
        self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); p["hourly"]["time"][24] = f"{NEXT}T00:30"
        self.assertIsNone(qualified(annotate(p)))

    def test_valid_offset_aware_axis_and_original_indexes(self):
        p = raw_fixture()
        p["hourly"]["time"] = [datetime.fromisoformat(x).replace(tzinfo=ZONE).astimezone(timezone.utc).isoformat() for x in p["hourly"]["time"]]
        for key in p["hourly"]:
            p["hourly"][key].reverse()
        self.assertEqual(qualified(annotate(p)).temperature_c, -2.0)

    def test_units_numbers_and_daily_bounds(self):
        for bad in (True, "-2", float("inf"), -274):
            p = raw_fixture(); p["hourly"]["temperature_2m"][25] = bad
            self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); p["hourly_units"]["temperature_2m"] = "°F"
        self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); p["daily_units"]["temperature_2m_min"] = "°F"
        self.assertIsNone(qualified(annotate(p)))
        for field, values in (("temperature_2m_min", [-10, 0]), ("temperature_2m_max", [2, 6]), ("temperature_2m_min", [-10, None])):
            p = raw_fixture(); p["daily"][field] = values
            self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); del p["hourly_units"]; del p["daily_units"]
        self.assertEqual(qualified(annotate(p)).temperature_c, -2.0)

    def test_sun_and_both_dates_qualification(self):
        for field, values in (("sunset", [None, None]), ("sunrise", [f"{DAY}T08:40"]),
                              ("sunrise", [f"{DAY}T08:40", f"{DAY}T08:40"]),
                              ("time", [DAY.isoformat(), DAY.isoformat()])):
            p = raw_fixture(); p["daily"][field] = values
            self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); p["daily_units"]["sunrise"] = "minutes"
        self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); p["hourly"] = {key: values[:24] for key, values in p["hourly"].items()}
        self.assertIsNone(qualified(annotate(p)))
        self.assertIsNone(qualified(annotate(raw_fixture()), day=NEXT))

    def test_source_time_geo_and_integrity_guards(self):
        self.assertIsNone(qualified(raw_fixture()))
        for received in (START - timedelta(seconds=1), NOW + timedelta(seconds=1), START - timedelta(days=1), START.replace(tzinfo=None)):
            self.assertIsNone(qualified(annotate(raw_fixture(), received=received)))
        for key, value in (("source", "current"), ("timezone", "UTC"), ("temperature_unit", "fahrenheit"), ("requested_end", DAY.isoformat()), ("retrieved_at_utc", "bad")):
            p = annotate(raw_fixture()); p[META][key] = value
            self.assertIsNone(qualified(p))
        self.assertIsNone(qualified(annotate(raw_fixture(), coords=(1, 1))))
        p = annotate(raw_fixture()); p["hourly"]["temperature_2m"][25] = -3
        self.assertIsNone(qualified(p))
        p = raw_fixture(); p["timezone"] = "UTC"
        self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); p["utc_offset_seconds"] = 0
        self.assertIsNone(qualified(annotate(p)))
        p = raw_fixture(); p["_kld_current_only"] = True
        self.assertIsNone(qualified(annotate(p)))
        self.assertIsNone(qualified(annotate(raw_fixture()), now=NOW + timedelta(days=1)))

    def test_missing_night_does_not_remove_qualified_wmo(self):
        for code in (56, 57, 66, 67):
            p = raw_fixture(); p["hourly"]["temperature_2m"][24] = None
            p["hourly"]["weathercode"][24] = code
            p = annotate(p)
            self.assertIsNone(qualified(p))
            self.assertEqual(forecast_line(p, DAY, run_started_at=START, as_of=NOW, coordinates=COORDS), "")
            self.assertIn(code, DayPayload(p, NEXT).samples("code"))


class ConsumerTextContract(unittest.TestCase):
    def setUp(self):
        self.line = qualified(annotate(raw_fixture())).line()
        self.city = "🏙 Калининград — 6/1 °C • ☁️ облачно • 💨 3 м/с • макс/мин за сутки"

    def test_morning_evening_preserve_exact_row(self):
        from format_v2 import build_morning_format_v2, build_evening_format_v2
        for fn, day in ((build_morning_format_v2, DAY), (build_evening_format_v2, NEXT)):
            title = f"<b>🌅 Калининград ({day:%d.%m.%Y})</b>"
            source = "\n".join((title, self.city, self.line, "#Калининград"))
            text = fn("Калининград", source)
            self.assertEqual(text.splitlines().count(self.line), 1)
            self.assertIn("макс/мин за сутки", text)
            for bad in (self.line + " н/д", self.line.replace("01.01.2027", "02.01.2027"), self.line + "\n" + self.line):
                self.assertNotIn("🌡 Ночной минимум", fn("Калининград", source.replace(self.line, bad)))
            self.assertNotIn("🌡 Ночной минимум", fn("Калининград", source.replace(self.line, "")))
            self.assertNotIn("🌡 Ночной минимум", fn("Калининград", source.replace(title, "<b>Калининград (02.01.2027)</b>")))

    def test_incomplete_core_keeps_independent_night_and_warning(self):
        from format_v2 import build_morning_format_v2, build_evening_format_v2, _KLD_MISSING_CORE_LINE
        warning = "⚠️ Штормовое: ледяной дождь"
        for fn, day in ((build_morning_format_v2, DAY), (build_evening_format_v2, NEXT)):
            source = "\n".join((f"<b>🌅 Калининград ({day:%d.%m.%Y})</b>",
                                "🏙 Калининград — н/д • погодные данные неполные", self.line, warning, "#Калининград"))
            text = fn("Калининград", source)
            self.assertIn(self.line, text)
            self.assertIn("ледяной дождь", text)
            self.assertIn(_KLD_MISSING_CORE_LINE, text)
            self.assertIn("ледяной дождь", fn("Калининград", source.replace(self.line, "")))

    def test_visual_pair_and_curated_cloud_recovery(self):
        from visual_context_kld import build_visual_context, extract_temperatures
        from kld_informative_cover import extract_kld_cover_facts, validate_kld_cover_semantics
        import curated_fallback_kld as curated
        base = "\n".join(("Калининград (31.12.2026)", self.city,
                         "🌊 Балтийск: 6/2 °C • 🌊 4°C • волна 0.4 м", "#Калининград"))
        with_night = base.replace("#Калининград", self.line + "\n#Калининград")
        for text in (base, with_night):
            self.assertEqual(extract_temperatures(text)[:2], (6.0, 1.0))
            self.assertEqual(build_visual_context(text, post_type="morning").weather_main, "unknown")
            facts = extract_kld_cover_facts(text, post_type="morning")
            self.assertEqual((facts["actual_values"]["temp_max_c"], facts["actual_values"]["temp_min_c"]), (6.0, 1.0))
            scenario, asset, _ = curated.select_asset(facts, post_type="morning", source_text=text)
            self.assertEqual(scenario, "winter_overcast")
            self.assertTrue(validate_kld_cover_semantics(text, dict(facts, curated_scenario=scenario, curated_asset_id=asset), post_type="morning")["valid"])
        self.assertEqual(extract_temperatures(self.line)[:2], (None, None))

    def test_daily_only_weekly_never_becomes_night(self):
        p = raw_fixture(); del p["hourly"]
        self.assertIsNone(qualified(annotate(p)))


def run_suite():
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise AssertionError("KLD Night Minimum R1 regressions failed")


if __name__ == "__main__":
    run_suite()

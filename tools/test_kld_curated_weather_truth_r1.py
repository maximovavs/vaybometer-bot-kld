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
        ):
            with self.subTest(weather=weather):
                self.assert_aborts_before_atlas(metadata(weather))

        mixed = {"weather_main": "partly_cloudy"}
        incompatible = (
            ("summer", metadata(mixed, day="12.07.2026"), "", "morning"),
            ("evening", metadata(mixed), "", "evening"),
            ("twilight", metadata(mixed, period="twilight"), "", "morning"),
            ("unconfirmed sky", metadata({"weather_main": "unknown"}), "переменная облачность возможна", "morning"),
            ("missing date", metadata(mixed, day=""), "", "morning"),
            ("missing day temperature", metadata(mixed, temps=(None, 1)), "", "morning"),
            ("missing night temperature", metadata(mixed, temps=(6, None)), "", "morning"),
            ("incomplete forecast", metadata(mixed), "Погодные данные неполные.", "morning"),
            ("missing precipitation evidence", metadata({**mixed, "precipitation_display": None}), "", "morning"),
            ("unclassified precipitation", metadata({**mixed, "actual_precipitation": True}), "", "morning"),
            ("hazard warning", metadata({**mixed, "hazard_reasons": ["гроза"]}), "", "morning"),
        )
        for label, meta, text, mode in incompatible:
            with self.subTest(case=label):
                self.assert_aborts_before_atlas(meta, text, mode)

    def test_winter_partly_cloudy_preserves_special_weather_priority(self):
        for weather, period, expected in (
            ({"precipitation_display": "rain"}, "", "rain_day"),
            ({"precipitation_display": "snow"}, "", "snow"),
            ({"precipitation_display": "snow", "strong_wind": True}, "", "heavy_snow"),
            ({"precipitation_display": "mixed_snow_rain"}, "", "slush"),
            ({"fog": True}, "", "fog"),
            ({"thunderstorm": True}, "", "strong_wind"),
            ({}, "night", "night"),
        ):
            with self.subTest(expected=expected):
                meta = metadata({"weather_main": "partly_cloudy", **weather}, period=period)
                scenario, asset_id, pool = curated.select_asset(meta, post_type="morning")
                self.assertEqual(scenario, expected)
                self.assertIn(asset_id, pool)
                self.assertNotIn("kld_kant_cathedral_winter_mixed_01", pool)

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
            ("winter_partly_cloudy", {"weather_main": "partly_cloudy"}, "19.12.2026", (6, 3), "morning", "переменная облачность", ""),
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
        # The additional archive route requires real extracted wind and gusts
        # rather than the deliberately incomplete scenario metadata above.
        from kld_informative_cover import extract_kld_cover_facts
        from tools.test_kld_winter_landmark import CLOUDY
        meta = extract_kld_cover_facts(CLOUDY, post_type="morning")
        scenario, candidates, pool = curated.ordered_asset_candidates(
            meta, post_type="morning", source_text=CLOUDY)
        self.assertEqual((scenario, candidates, pool),
                         ("winter_overcast_landmark", ("kld_dona_tower_winter_cloudy_01",),
                          ("kld_dona_tower_winter_cloudy_01",)))
        covered.add(scenario)
        from tools.test_kld_winter_drizzle_landmark import DRIZZLE
        meta = extract_kld_cover_facts(DRIZZLE, post_type="evening")
        scenario, candidates, pool = curated.ordered_asset_candidates(
            meta, post_type="evening", source_text=DRIZZLE)
        self.assertEqual((scenario, candidates, pool),
                         ("winter_drizzle_landmark", ("kld_kant_island_winter_evening_01",),
                          ("kld_kant_island_winter_evening_01",)))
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


class RecoveredCoastalWeatherTruth(unittest.TestCase):
    """The real source parser, not a pre-classified metadata fixture."""

    assert_aborts_before_atlas = CuratedWeatherTruth.assert_aborts_before_atlas

    def parsed(self, main, coast="🌊 Балтийск: 17/13 °C • 🌊 20°C • волна 0.4 м", *,
               extra="", day="20.07.2026", mode="evening"):
        from kld_informative_cover import extract_kld_cover_facts
        from visual_context_kld import build_visual_context

        message = "\n".join((f"Калининград ({day})", main, coast, extra, "#Калининград"))
        context = build_visual_context(message, post_type=mode)
        facts = extract_kld_cover_facts(message, post_type=mode)
        return message, context, facts

    def assert_selected(self, message, facts, expected, mode="evening"):
        from kld_informative_cover import validate_kld_cover_semantics

        before = deepcopy(facts)
        scenario, asset, pool = curated.select_asset(facts, post_type=mode, source_text=message)
        self.assertEqual(scenario, expected)
        self.assertIn(asset, pool)
        candidate = dict(facts, curated_scenario=scenario, curated_asset_id=asset)
        self.assertTrue(validate_kld_cover_semantics(message, candidate, post_type=mode)["valid"])
        self.assertEqual(facts, before)

    def test_real_parser_recovers_only_qualified_cloudiness(self):
        for mode in ("morning", "evening"):
            for day, expected in (("20.07.2026", "overcast"), ("20.12.2026", "winter_overcast")):
                for condition in ("☁️ облачно", "пасмурно"):
                    with self.subTest(mode=mode, day=day, condition=condition):
                        message, context, facts = self.parsed(
                            f"🏙 Калининград — 18/12 °C • {condition} • 💨 3 м/с",
                            day=day, mode=mode,
                        )
                        self.assertEqual(context.weather_main, "unknown")
                        self.assertEqual(context.evidence["weather_source_used"], "coastal")
                        self.assertEqual(facts["weather"]["weather_main"], "unknown")
                        self.assert_selected(message, facts, expected, mode)
                        self.assertIsNone(facts["actual_values"]["gust_mps"])
                        self.assertIsNone(facts["actual_values"]["visibility_m"])

    def test_real_parser_coastal_priority_and_editorial_contamination(self):
        cases = (
            ("☁️ облачно", "☀️ ясно", "clear", "clear"),
            ("☀️ ясно", "☁️ облачно", "cloudy", "overcast"),
        )
        for inland, coast, known, expected in cases:
            with self.subTest(inland=inland, coast=coast):
                message, context, facts = self.parsed(
                    f"🏙 Калининград — 18/12 °C • {inland} • 💨 3 м/с",
                    f"🌊 Балтийск: 17/13 °C • {coast} • 🌊 20°C",
                    extra="🧭 Главный сценарий: облачно.",
                )
                self.assertEqual(context.weather_main, known)
                self.assert_selected(message, facts, expected)

    def test_real_parser_unknown_incomplete_ambiguous_never_renders(self):
        cases = (
            ("", ""),
            ("🏙 Калининград — 18/12 °C • — • 💨 н/д", ""),
            ("🏙 Калининград — н/д • — • 💨 н/д", "☁️ облачно"),
            ("🏙 Калининград — 18/12 °C • —", "🧭 Главный сценарий: облачно."),
            ("🏙 Калининград — 18/12 °C • —", "✅ План: 18/12 °C • облачно"),
            ("🏙 Калининград — 18/12 °C • ☀️ ясно", ""),
            ("🏙 Калининград — 18/12 °C • облачно возможно", ""),
            ("🏙 Калининград — 18/12 °C • не облачно", ""),
            ("🏙 Калининград — 18/12 °C • облачно • погодные данные неполные", ""),
            ("🏙 Калининград — 18/12 °C • облачно", "⚠️ Погодные данные неполные."),
            ("🏙 Калининград — 18/12 °C • облачно", "Гурьевск: 18/12 °C • ясно"),
            ("🏙 Калининград — 18/12 °C • облачно", "Калининград: 18/12 °C • ясно"),
            ("", "📻 <b>Астрособытия</b>\n🏙 Калининград — 18/12 °C • облачно"),
        )
        for main, extra in cases:
            with self.subTest(main=main, extra=extra):
                message, context, facts = self.parsed(main, extra=extra)
                self.assertEqual(context.weather_main, "unknown")
                self.assert_aborts_before_atlas(facts, message, "evening")

    def test_real_parser_missing_numeric_values_not_invented(self):
        message, context, facts = self.parsed("🏙 Калининград — н/д • — • 💨 н/д", coast="")
        self.assertEqual(context.weather_main, "unknown")
        self.assertTrue(all(value is None for value in facts["actual_values"].values()), facts)
        self.assertEqual(facts["facts"], [])
        self.assert_aborts_before_atlas(facts, message, "evening")

    def test_real_parser_confirmed_hazards_precede_recovery(self):
        cases = (
            ("🌧 дождь", "", "rain_evening"),
            ("❄ снег", "", "snow"),
            ("туман", "", "fog"),
            ("сильный ветер", "", "strong_wind"),
            ("☁️ облачно", "⚠️ Штормовое предупреждение: гроза.", "winter_overcast"),
            ("☁️ облачно", "⚠️ Штормовое предупреждение: сильный снег.", "snow"),
        )
        for condition, extra, expected in cases:
            with self.subTest(condition=condition, extra=extra):
                message, _, facts = self.parsed(
                    f"🏙 Калининград — 2/1 °C • {condition} • 💨 3 м/с",
                    extra=extra, day="20.12.2026",
                )
                self.assert_selected(message, facts, expected)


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
                    from kld_informative_cover import extract_kld_cover_facts
                    facts = extract_kld_cover_facts(body, post_type=mode)
                    self.assertEqual(facts["weather"]["weather_main"], "unknown")
                    curated.render_curated_cover(
                        facts,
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


class AIPresentationWeatherTruth(unittest.TestCase):
    """Real factual validator and delivery function; injected external boundaries."""

    @staticmethod
    def message(condition="⛅ переменная облачность", *, day="20.07.2026", extra="", temps="22/15"):
        return (f"<b>Калининградская область ({day})</b>\n"
                f"🏙 Калининград — {temps} °C • {condition} • 💨 3 м/с\n"
                f"{extra}\n#Калининград")

    @staticmethod
    def facts(message, mode="evening"):
        from kld_informative_cover import extract_kld_cover_facts
        return extract_kld_cover_facts(message, post_type=mode)

    @staticmethod
    def validate(message, facts, *, kind="ai", mode="evening"):
        from kld_informative_cover import validate_kld_cover_semantics
        return validate_kld_cover_semantics(message, facts, post_type=mode, presentation_kind=kind)

    def delivery(self, message, *, mode="evening", accepted=True, verdict="ACCEPT",
                 provider_failure=False, presentation_failure=False, tamper=False):
        import argparse
        from types import SimpleNamespace
        from PIL import Image
        import daily_ai_presentation as presentation
        import kld_informative_cover as cover
        from tools import kld_visual_fixture_image as delivery

        events = []
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw.png"
            Image.new("RGB", (64, 64), (70, 110, 140)).save(raw)
            date = self.facts(message, mode)["date"]
            target = "-".join(reversed(date.split(".")))
            args = argparse.Namespace(post_type=mode, send_to_test=True, chat_id="test",
                                      caption="test caption", cover_path=str(root / "cover.png"))
            candidate = dict(
                variation_attempt=1, cache_key="fixture", style_name="fixture", image_prompt="fixture",
                metadata=dict(forecast_date=target, target_date=target, scene_family="lagoon",
                              composition="open horizon", prompt_version="fixture"),
            )

            def generate(**_kwargs):
                events.append("provider")
                if provider_failure:
                    raise RuntimeError("fixture provider failure")
                return str(raw)

            def evaluate(path, **_kwargs):
                events.append("dedup")
                return SimpleNamespace(accepted=accepted, reason="accepted" if accepted else "exact_duplicate",
                                       sha256="a" * 64, perceptual_hash="0" * 16,
                                       min_distance=23, matched_entry=None)

            def semantic_gate(*_args, **_kwargs):
                events.append("semantic:" + verdict)
                return SimpleNamespace(accepted=verdict == "ACCEPT", decision=verdict, reason="fixture verdict",
                                       as_payload=lambda: {"decision": verdict, "reason": "fixture verdict"})

            def brand(*args, **kwargs):
                events.append("brand")
                if presentation_failure:
                    raise RuntimeError("fixture presentation failure")
                return presentation.render_branded_ai_presentation(*args, **kwargs)

            def fallback(*args, **kwargs):
                events.append("curated")
                return cover.render_kld_informative_cover(*args, **kwargs)

            def send(path, *_args, **_kwargs):
                events.append("send")
                with Image.open(path) as image:
                    self.assertEqual(image.size, (1080, 1350))
                    if path != args.cover_path:
                        self.assertEqual(image.info["presentation_version"], presentation.PRESENTATION_VERSION)
                return 501

            def record(**kwargs):
                events.append("history")
                if "brand" in events and not presentation_failure:
                    self.assertEqual(kwargs["image_path"], str(raw))
                return {"sha256": "b" * 64, "scene_family": kwargs["scene_family"]}

            def validate(message, facts, **kwargs):
                # Never replace the validator by valid=True. Only inject a deliberate tamper.
                if tamper and kwargs.get("presentation_kind") == "ai":
                    facts = deepcopy(facts)
                    facts["actual_values"]["temp_max_c"] = 999
                return cover.validate_kld_cover_semantics(message, facts, **kwargs)

            with patch.object(delivery, "_candidate_payloads", return_value=([candidate], [], [])), \
                    patch.object(delivery, "evaluate_semantic_qa", side_effect=semantic_gate):
                outcome = delivery.execute_image_delivery(
                    args=args, message=message, initial_payload=candidate, visibility_context=None,
                    history_path=root / "history.json", generate_image=generate, evaluate_candidate=evaluate,
                    cover_renderer=fallback, validate_cover=validate, send_photo=send, record_publication=record,
                    presentation_renderer=brand, semantic_qa=lambda *_a, **_kw: None, semantic_qa_facts={},
                )
            if outcome["result"] == "sent":
                self.assertNotEqual(outcome["source_sha256"], outcome["published_sha256"])
                self.assertTrue(outcome["presentation_validation"]["valid"])
            return outcome, events

    def test_partly_cloudy_ai_does_not_depend_on_catalog(self):
        import kld_informative_cover as cover
        for mode in ("morning", "evening"):
            with self.subTest(mode=mode):
                message = self.message()
                facts = self.facts(message, mode)
                self.assertEqual(facts["weather"]["weather_main"], "partly_cloudy")
                with patch.object(cover, "select_asset", side_effect=AssertionError("AI must not consult atlas")) as selector:
                    self.assertTrue(self.validate(message, facts, mode=mode)["valid"])
                    outcome, events = self.delivery(message, mode=mode)
                    selector.assert_not_called()
                self.assertEqual(outcome["result"], "sent", outcome)
                self.assertEqual(events, ["provider", "dedup", "semantic:ACCEPT", "brand", "send", "history"])
                self.assertFalse(outcome["cover_attempted"])
                self.assertEqual(outcome["telegram_image_message_id"], 501)

    def test_partly_cloudy_curated_stays_fail_closed(self):
        message = self.message()
        facts = self.facts(message)
        with self.assertRaisesRegex(RuntimeError, "no compatible scenario"):
            self.validate(message, facts, kind="curated")
        CuratedWeatherTruth.assert_aborts_before_atlas(self, facts, message, "evening")
        outcome, events = self.delivery(message, provider_failure=True)
        self.assertEqual(outcome["result"], "failed_nonfatal")
        self.assertEqual(events, ["provider", "curated"])
        self.assertFalse(outcome["telegram_image_sent"])
        self.assertFalse(outcome["history_recorded"])

    def test_unknown_incomplete_unsupported_do_not_qualify_ai(self):
        for message in (self.message("—"), self.message("—", temps="н/д"),
                        self.message(extra="Погодные данные неполные."),
                        self.message("гроза не ожидается"), self.message("дождь не ожидается")):
            with self.subTest(message=message):
                facts = self.facts(message)
                self.assertFalse(self.validate(message, facts)["valid"])
                outcome, events = self.delivery(message)
                self.assertFalse(outcome["telegram_image_sent"])
                self.assertNotIn("brand", events)
                self.assertNotIn("history", events)
        message = self.message()
        facts = self.facts(message)
        facts["weather"]["weather_main"] = "unsupported"
        self.assertFalse(self.validate(message, facts)["valid"])
        with self.assertRaises(ValueError):
            self.validate(message, facts, kind="invalid")

    def test_tampering_and_missing_numbers_are_rejected(self):
        message = self.message(extra="⚠️ Штормовое предупреждение: гроза.")
        facts = self.facts(message)
        self.assertTrue(self.validate(message, facts)["valid"])
        self.assertIsNone(facts["actual_values"]["gust_mps"])
        mutations = (
            ("facts", None, ["СНЕГ"]), ("weather", "weather_main", "clear"),
            ("weather", "thunderstorm", False), ("weather", "hazard_reasons", []),
            ("weather", "evidence", {}), ("actual_values", "gust_mps", 10),
            ("actual_values", "temp_max_c", 999), ("actual_values", "temp_max_c", float("nan")),
            ("actual_values", "temp_max_c", True), ("actual_values", "temp_max_c", "22"),
        )
        for group, key, value in mutations:
            with self.subTest(group=group, key=key, value=value):
                changed = deepcopy(facts)
                if key is None:
                    changed[group] = value
                else:
                    changed[group][key] = value
                self.assertFalse(self.validate(message, changed)["valid"])
        outcome, events = self.delivery(self.message(), tamper=True)
        self.assertFalse(outcome["telegram_image_sent"])
        self.assertNotIn("brand", events)

    def test_typed_hazard_and_winter_clear_curated_contract_is_strict(self):
        for message, scenario in ((self.message(extra="⚠️ Штормовое предупреждение: гроза."), "overcast"),
                                  (self.message("☀️ ясно", day="20.12.2026", temps="6/1"), "winter_clear")):
            with self.subTest(scenario=scenario):
                facts = self.facts(message)
                self.assertTrue(self.validate(message, facts)["valid"])
                selected, asset, _ = curated.select_asset(facts, post_type="evening", source_text=message)
                self.assertEqual(selected, scenario)
                curated_facts = dict(facts, curated_scenario=selected, curated_asset_id=asset)
                self.assertTrue(self.validate(message, curated_facts, kind="curated")["valid"])
                self.assertFalse(self.validate(message, curated_facts)["valid"])
                for field, value in (("curated_scenario", "wrong"), ("curated_asset_id", "wrong")):
                    changed = dict(curated_facts, **{field: value})
                    self.assertFalse(self.validate(message, changed, kind="curated")["valid"])

    def test_catalog_inconsistency_cannot_authorize_curated(self):
        message = self.message("☁️ облачно")
        facts = self.facts(message)
        for pools in ({}, {"overcast": ()}, {"overcast": ("not_in_manifest",)}):
            with self.subTest(pools=pools), patch.object(curated, "_SCENARIO_POOLS", pools):
                self.assertTrue(self.validate(message, facts)["valid"])
                with self.assertRaises(RuntimeError):
                    self.validate(message, facts, kind="curated")
        with TemporaryDirectory() as tmp, patch.object(curated, "_load_atlas", side_effect=AssertionError("invalid asset must not render")) as atlas:
            with self.assertRaisesRegex(RuntimeError, "not eligible for scenario"):
                curated.render_curated_cover(facts, post_type="evening", source_text=message,
                                             output_path=Path(tmp) / "cover.png", asset_id="not_in_manifest")
            atlas.assert_not_called()

    def test_semantic_veto_and_dedup_never_reach_branding(self):
        message = self.message()
        for options in ({"verdict": "REJECT"}, {"verdict": "UNKNOWN"}, {"accepted": False}):
            with self.subTest(options=options):
                outcome, events = self.delivery(message, **options)
                self.assertFalse(outcome["telegram_image_sent"])
                self.assertFalse(outcome["history_recorded"])
                self.assertNotIn("brand", events)
                self.assertNotIn("send", events)
                self.assertEqual(events[-1], "curated")

    def test_genuine_presentation_failure_keeps_curated_fallback(self):
        from PIL import Image
        message = self.message("☁️ облачно")
        atlas = Image.new("RGB", tuple(curated._MANIFEST["atlas_size"]), (91, 109, 128))
        with patch.object(curated, "_load_atlas", return_value=atlas):
            outcome, events = self.delivery(message, presentation_failure=True)
        self.assertEqual(outcome["backend"], "local_informative_cover", outcome)
        self.assertTrue(outcome["cover_validation"]["valid"])
        self.assertEqual(outcome["fallback_reason"], "presentation_failure")
        self.assertEqual(events, ["provider", "dedup", "semantic:ACCEPT", "brand", "curated", "dedup", "send", "history"])


def run_suite():
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(loader.loadTestsFromTestCase(cls) for cls in (
        CuratedWeatherTruth, RecoveredCoastalWeatherTruth, ImageFirstWeatherTruth,
    ))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise AssertionError("KLD curated weather truth regressions failed")
    ai_suite = loader.loadTestsFromTestCase(AIPresentationWeatherTruth)
    ai_result = unittest.TextTestRunner(verbosity=2).run(ai_suite)
    if not ai_result.wasSuccessful():
        raise AssertionError("KLD AI presentation weather truth regressions failed")


if __name__ == "__main__":
    run_suite()

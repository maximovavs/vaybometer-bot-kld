#!/usr/bin/env python3
"""Offline winter weekly photo route; archive fixture is not a production asset."""
import asyncio
import contextlib
import hashlib
import io
import os
import sys
import json
from datetime import date
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageDraw
import send_weekly_forecast as publisher
import weekly_cover as wrapper
import weekly_photo_cover as cover


TEXT = ("✨ Главный фон недели\nвлажная и ветреная неделя; побережье уточнять.\n\n"
        "🌦 Погода\nТемпература 3–7°C; в прогнозе есть осадки.\n\n"
        "🌊 Балтика\nВода 4–7°C; текущая оценка.\n\n"
        "🏄 Вода и спорт\nSUP: безопасность по спотам и времени не подтверждена.")
WEEK = date(2026, 12, 14)


class WinterArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.pool = self.root / "assets" / "weekly" / "kld"
        self.pool.mkdir(parents=True)
        self.out = self.root / "cover.png"
        self.photo = self.pool / "kld_winter_test.jpg"
        Image.new("RGB", (1700, 1400), (76, 97, 103)).save(self.photo)
        self.cfg = dict(file=self.photo.name, weather="neutral_no_snow_ice_storm",
                        kind="landmark", credit="Fixture only",
                        source_url="https://commons.wikimedia.org/wiki/File:Fixture.jpg",
                        license_url="https://creativecommons.org/licenses/by/3.0/",
                        sha256=hashlib.sha256(self.photo.read_bytes()).hexdigest())

    def render(self, text=TEXT, start=WEEK):
        with patch.object(cover, "__file__", str(self.root / "weekly_photo_cover.py")):
            return cover.render_photo_cover(text, start=start, output_path=self.out, region="kld")

    def manifest(self, *items):
        (self.pool / "winter_manifest.json").write_text(json.dumps(items), encoding="utf-8")

    def test_calendar_boundaries(self):
        for start in [WEEK, date(2026, 12, 28), date(2027, 2, 22)]:
            self.assertTrue(cover._kld_winter_photo_week(start))
        for start in [date(2026, 11, 30), date(2024, 2, 26), date(2027, 3, 1)]:
            self.assertFalse(cover._kld_winter_photo_week(start))
        self.assertTrue(cover._kld_autumn_photo_week(date(2026, 10, 26)))

    def test_archive_preview_with_credit_and_hash(self):
        self.manifest(self.cfg)
        result = self.render()
        self.assertTrue(result["archive_photo"])
        self.assertEqual(result["archive_kind"], "landmark")
        self.assertEqual(result["asset_sha256"], self.cfg["sha256"])
        with Image.open(self.out) as img:
            self.assertEqual(img.size, (1080, 1350))
            self.assertEqual(img.info["archive_license_url"], self.cfg["license_url"])
            self.assertEqual(img.info["archive_source_url"], self.cfg["source_url"])

    def test_legacy_fallback_when_no_manifest(self):
        with self.assertRaisesRegex(ValueError, "No approved KLD winter"):
            self.render()
        self.assertFalse(self.out.exists())

    def test_reject_photo_with_snow_hash_mismatch_or_missing_license(self):
        for change in (dict(weather="snow"), dict(sha256="0" * 64), dict(license_url="")):
            self.manifest(dict(self.cfg, **change))
            with self.assertRaisesRegex(ValueError, "No approved KLD winter"):
                self.render()
            self.assertFalse(self.out.exists())

    def test_never_hides_marine_or_later_weather_warning(self):
        self.manifest(self.cfg)
        for text in (TEXT.replace("текущая оценка.", "опасные волны."),
                     TEXT.replace("есть осадки.", "есть осадки.\nВозможна гроза.")):
            with self.assertRaisesRegex(ValueError, "alert"):
                self.render(text)
            self.assertFalse(self.out.exists())

    def render_entry(self, text=TEXT, enabled="1"):
        with patch.object(cover, "__file__", str(self.root / "weekly_photo_cover.py")), \
                patch.dict(os.environ, {"WEEKLY_PHOTO_COVER_ENABLED": enabled}):
            return wrapper._render_legacy_preview(text, start=WEEK, output_path=self.out)

    def test_legacy_fallback_keeps_complete_fitting_fact(self):
        meta = self.render_entry()  # No optional archive asset.
        self.assertEqual(meta["renderer_version"], wrapper.RENDERER_VERSION)
        self.assertEqual(meta["weather_fact"], "Температура 3–7°C; в прогнозе есть осадки.")
        self.assertTrue(self.out.is_file())

    def test_legacy_reflows_instead_of_truncating(self):
        draw = ImageDraw.Draw(Image.new("RGB", (1080, 1350)))
        fact = " ".join(["порывы"] * 9)
        with self.assertRaisesRegex(ValueError, "without truncation"):
            wrapper._wrap(draw, fact, wrapper._font(34, bold=True), 815, 2)
        _, rendered, _ = wrapper._fit_card(draw, fact)
        self.assertEqual(" ".join(rendered), fact)

    def test_legacy_retains_later_warning(self):
        text = TEXT.replace("есть осадки.", "есть осадки.\nВозможна гроза.")
        result = self.render_entry(text)
        self.assertEqual(result["renderer_version"], wrapper.RENDERER_VERSION)
        self.assertEqual(result["weather_fact"],
                         "Температура 3–7°C; в прогнозе есть осадки.\nВозможна гроза.")

    def test_legacy_refuses_unrepresented_sport_warning_or_overlong_fact(self):
        for text in (TEXT.replace("не подтверждена.", "не подтверждена. Не выходить из-за опасных волн."),
                     TEXT.replace("есть осадки.", "есть осадки. " + "ж" * 600)):
            for enabled in ("0", "1"):
                with self.subTest(enabled=enabled, text=text[:180]):
                    with self.assertRaisesRegex(ValueError, "warning|truncation"):
                        self.render_entry(text, enabled)
                    self.assertFalse(self.out.exists())

    def test_partial_weather_alert_is_not_lost_before_fallback(self):
        self.manifest(self.cfg)
        text = TEXT.replace("Температура 3–7°C; в прогнозе есть осадки.",
                            "Прогноз не подтверждён; возможны опасные порывы.")
        with self.assertRaisesRegex(ValueError, "weather alert"):
            self.render(text)
        result = self.render_entry(text)
        self.assertEqual(result["renderer_version"], wrapper.RENDERER_VERSION)
        self.assertEqual(result["weather_fact"], "Прогноз не подтверждён; возможны опасные порывы.")

    def test_publisher_keeps_exact_text_when_cover_is_omitted(self):
        self.manifest(self.cfg)
        text = TEXT.replace("есть осадки.", "есть осадки.\nВозможна гроза. " + "ж" * 600)
        send_message = AsyncMock(return_value=SimpleNamespace(message_id=471))
        send_photo = AsyncMock()
        fake_bot = SimpleNamespace(send_message=send_message, send_photo=send_photo)
        fake_telegram = SimpleNamespace(
            Bot=lambda **kwargs: fake_bot,
            constants=SimpleNamespace(ParseMode=SimpleNamespace(HTML="HTML")),
        )
        with patch.dict(sys.modules, {"telegram": fake_telegram}), \
                patch.dict(os.environ, {"TELEGRAM_TOKEN_KLG": "fixture",
                                       "WEEKLY_PHOTO_COVER_ENABLED": "1"}), \
                patch.object(publisher, "active_weekly_cycle", return_value=None), \
                patch.object(cover, "__file__", str(self.root / "weekly_photo_cover.py")), \
                contextlib.redirect_stderr(io.StringIO()) as log:
            result = asyncio.run(publisher._send(text, "-123", WEEK))
        self.assertEqual(result, 471)
        self.assertEqual(send_message.await_args.kwargs["text"], text)
        self.assertIn("Weekly weather alert", log.getvalue())
        send_photo.assert_not_awaited()

    def test_overflow_refuses_whole_cover(self):
        self.manifest(self.cfg)
        with self.assertRaisesRegex(ValueError, "overwide word|safe zone|too long|cannot fit"):
            self.render(TEXT.replace("в прогнозе есть осадки", "ж" * 600))
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()

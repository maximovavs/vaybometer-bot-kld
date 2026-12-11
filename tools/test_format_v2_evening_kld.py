#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression checks for compact KLD FORMAT_V2 evening posts."""
from __future__ import annotations

import importlib
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import format_v2  # noqa: E402
from format_v2 import build_evening_format_v2  # noqa: E402

pendulum_stub = types.ModuleType("pendulum")
pendulum_stub.DateTime = object
sys.modules.setdefault("pendulum", pendulum_stub)

telegram_stub = types.ModuleType("telegram")
telegram_stub.Bot = object
telegram_stub.constants = types.SimpleNamespace(ParseMode=types.SimpleNamespace(HTML="HTML"))
sys.modules.setdefault("telegram", telegram_stub)

os.environ.setdefault("TELEGRAM_TOKEN_KLG", "test-token")
os.environ.setdefault("CHANNEL_ID_KLG", "test-channel")

import safe_test_post  # noqa: E402
from safe_test_post import (  # noqa: E402
    _apply_format_v2_safe_postprocess,
    _has_confirmed_storm_word,
)
import post_kld  # noqa: E402
from post_kld import _extract_storm_warning  # noqa: E402
import weather_text  # noqa: E402
import kld_informative_cover  # noqa: E402


NORMAL_EVENING = """<b>🌅 Калининградская область: погода на завтра (20.06.2026)</b>
✨ VayboMeter завтра: 8.1/10 — хороший день; берег свежее, восток теплее.
Погода: 🏙️ Калининград — 21/13 °C • облачно • 💨 4.0 м/с • 🔹 1014 гПа.
🌊 <b>Морские города</b>
Светлогорск: 18/13 °C • облачно • 🌊 6 м/с
Зеленоградск: 19/13 °C • облачно • 🌊 5 м/с
Балтийск: 17/12 °C • облачно • 🌊 7 м/с • 0.3 м
———
🌡 <b>Тёплые города</b>
• Черняховск: 24/12 °C • облачно
• Гусев: 23/11 °C • облачно
• Советск: 22/11 °C • облачно
• Полесск: 21/10 °C • облачно
❄️ <b>Холодные города</b>
• Балтийск: 17/12 °C • облачно
• Светлогорск: 18/13 °C • облачно
• Зеленоградск: 19/13 °C • облачно
• Янтарный: 19/12 °C • облачно
🌅 Рассвет завтра: 04:08
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 🌒 Растущий серп (34%) • ♎ Весы
💚 В плюсе: баланс, прогулки, договорённости.
🌙 В этот период лучше не перегружать вечер.
⚫️ VoC 12:00–13:20 — без новых стартов.
🌍 Сейсмика 24ч: M2.3, 5 км от Калининграда, глубина 8 км, 12:30.
#Калининград #погода #здоровье #море
"""


RAIN_EVENING = """<b>🌅 Калининградская область: погода на завтра (20.06.2026)</b>
✨ VayboMeter завтра: 5.8/10 — с оговорками; дождь, порывы у моря.
⚠️ <b>Штормовое предупреждение</b>: местами дождь и порывы до 16 м/с.
Погода: 🏙️ Калининград — 20/17 °C • 🌧 дождь • 💨 8 м/с • порывы до 16 м/с.
🌊 <b>Морские города</b>
Балтийск: 20/17 °C • 🌧 дождь • 💨 9 м/с • порывы до 16 м/с • 🌊 12 • 0.9 м
🧜‍♂️ Отлично: SUP (W/None) • гидрокостюм 5/4 мм
Зеленоградск: 14/9 °C • 🌧 дождь • 💨 8 м/с • порывы до 15 м/с • 🌊 12 • 0.8 м
🧜‍♂️ Отлично: SUP (W/None) • гидрокостюм шорти 2 мм
———
🌡 <b>Тёплые города</b>
• Черняховск: 17/10 °C • 🌧 дождь
❄️ <b>Холодные города</b>
• Светлогорск: 13/9 °C • 🌧 дождь
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 🌒 Растущий серп (34%) • ♎ Весы
💚 В плюсе: спокойный темп.
#Калининград #погода #здоровье #море
"""


WARM_UNCERTAIN_EVENING = """<b>🌅 Калининградская область: погода на завтра (20.06.2026)</b>
✨ VayboMeter завтра: 6.6/10 — рабочий день; местами осадки.
Погода: 🏙️ Калининград — 26/18 °C • 🌦 местами дождь • 💨 5 м/с.
🌊 <b>Морские города</b>
Зеленоградск: 24/18 °C • 🌦 местами дождь
———
🌡 <b>Тёплые города</b>
• Черняховск: 26/17 °C • 🌦 местами дождь
🌅 Рассвет завтра: 04:08
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 🌒 Растущий серп (34%) • ♎ Весы
💚 В плюсе: спокойный темп.
#Калининград #погода #здоровье #море
"""


STORM_REAL_EVENING = """<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>
✨ VayboMeter завтра: 5.7/10 — с оговорками; предупреждение, осадки, сильные порывы.
⚠️ Предупреждение
⚠️ Штормовое: порывы до 19 м/с
Погода: 🏙️ Калининград — 21/16 °C • облачно • 💨 6.9 м/с • порывы до 19 м/с • давл. 1014 гПа.
🌊 <b>Морские города</b>
Балтийск: 21/16 °C • облачно • 💨 6.9 м/с • порывы до 19 м/с • 🌊 21 • волна 1.3 м
🏄 Отлично: Сёрф (западный ветер, вдоль берега)
🧜‍♂️ Отлично: SUP (W/None) • короткий гидрокостюм 2 мм
Зеленоградск: 21/16 °C • облачно • 💨 6.9 м/с • порывы до 19 м/с • 🌊 23 • волна 2.0 м
———
🌡 <b>Тёплые города</b>
• Черняховск: 22/16 °C • местами дождь
❄️ <b>Холодные города</b>
• Балтийск: 21/16 °C • облачно
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 Убывающая Луна, ♐ (92%)
✨ 92% освещённости — эмоции ярче обычного.
⚠️ Общий фон: неблагоприятный день.
💚 В плюсе: планы, обучение.
⚫ VoC: 17:15–00:00.
#Калининград #погода #здоровье #море
"""


MODERATE_SURF_EVENING = """<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>
✨ VayboMeter завтра: 7.2/10 — рабочий день; волна у моря.
Погода: 🏙️ Калининград — 22/16 °C • облачно • 💨 4 м/с • порывы до 7 м/с.
🌊 <b>Морские города</b>
Балтийск: 21/16 °C • облачно • 💨 5 м/с • порывы до 7 м/с • 🌊 21 • волна 1.1 м
🏄 Отлично: Сёрф (волна 1.1 м)
———
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 Растущая Луна, ♐ (72%)
💚 В плюсе: планы.
#Калининград #погода #здоровье #море
"""


NONSTORM_WARNING_EVENING = """<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>
✨ VayboMeter завтра: 6.8/10 — с оговорками; ветер у моря.
⚠️ Предупреждение: высокий УФ.
Погода: 🏙️ Калининград — 24/16 °C • ясно • 💨 6 м/с • порывы до 10 м/с.
🌊 <b>Морские города</b>
Балтийск: 22/16 °C • ясно • 💨 6 м/с • порывы до 10 м/с • 🌊 21 • волна 0.4 м
———
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 Растущая Луна, ♐ (72%)
⚠️ Общий фон: неблагоприятный день.
💚 В плюсе: планы.
#Калининград #погода #здоровье #море
"""


RAIN_WARNING_NO_STORM_EVENING = """<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>
✨ VayboMeter завтра: 6.4/10 — с оговорками; местами дождь.
⚠️ Предупреждение: местами дождь.
Погода: 🏙️ Калининград — 22/16 °C • 🌦 местами дождь • 💨 5 м/с • порывы до 9 м/с.
🌊 <b>Морские города</b>
Балтийск: 21/16 °C • облачно • 💨 5 м/с • порывы до 9 м/с • 🌊 21 • волна 0.5 м
———
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 Растущая Луна, ♐ (72%)
💚 В плюсе: планы.
#Калининград #погода #здоровье #море
"""


GUST19_NO_STORM_WORD_EVENING = """<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>
✨ VayboMeter завтра: 5.9/10 — с оговорками; сильные порывы.
⚠️ Предупреждение: порывы до 19 м/с.
Погода: 🏙️ Калининград — 21/16 °C • облачно • 💨 6.9 м/с • порывы до 19 м/с.
🌊 <b>Морские города</b>
Балтийск: 21/16 °C • облачно • 💨 6.9 м/с • порывы до 19 м/с • 🌊 21 • волна 1.3 м
🏄 Отлично: Сёрф (волна 1.3 м)
———
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 Убывающая Луна, ♐ (92%)
💚 В плюсе: планы.
#Калининград #погода #здоровье #море
"""


LOW_GUST_STORM_WORD_EVENING = """<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>
✨ VayboMeter завтра: 7.0/10 — рабочий день; риск шторма невысок.
⚠️ Предупреждение: риск шторма невысок, порывы до 9 м/с.
Погода: 🏙️ Калининград — 22/16 °C • облачно • 💨 5 м/с • порывы до 9 м/с.
🌊 <b>Морские города</b>
Балтийск: 21/16 °C • облачно • 💨 5 м/с • порывы до 9 м/с • 🌊 21 • волна 0.4 м
———
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 Растущая Луна, ♐ (72%)
💚 В плюсе: планы.
#Калининград #погода #здоровье #море
"""


GUST14_NO_STORM_WORD_EVENING = """<b>🌅 Калининградская область: погода на завтра (22.07.2026)</b>
✨ VayboMeter завтра: 6.9/10 — рабочий день; порывистый ветер у моря.
Погода: 🏙️ Калининград — 23/17 °C • облачно • 💨 8 м/с • порывы до 14 м/с.
🌊 <b>Морские города</b>
Балтийск: 22/17 °C • облачно • 💨 8 м/с • порывы до 14 м/с • 🌊 19 • волна 1.0 м
———
🌇 Закат завтра: 21:20
📻 <b>Астрособытия</b>
🌙 Растущая Луна, ♐ (72%)
💚 В плюсе: планы.
#Калининград #погода #здоровье #море
"""


def _gust_no_storm_word_evening(gust_ms: int) -> str:
    return f"""<b>🌅 Калининградская область: погода на завтра (22.07.2026)</b>
✨ VayboMeter завтра: 6.9/10 — рабочий день; порывистый ветер у моря.
Погода: 🏙️ Калининград — 23/17 °C • облачно • 💨 8 м/с • порывы до {gust_ms} м/с.
🌊 <b>Морские города</b>
Балтийск: 22/17 °C • облачно • 💨 8 м/с • порывы до {gust_ms} м/с • 🌊 19 • волна 1.0 м
———
🌇 Закат завтра: 21:20
📻 <b>Астрособытия</b>
🌙 Растущая Луна, ♐ (72%)
💚 В плюсе: планы.
#Калининград #погода #здоровье #море
"""


FULL_ASTRO_EVENING = """<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>
✨ VayboMeter завтра: 7.1/10 — рабочий день; у моря ветер.
Погода: 🏙️ Калининград — 22/16 °C • облачно • 💨 4 м/с • порывы до 8 м/с.
🌊 <b>Морские города</b>
Балтийск: 21/16 °C • облачно • 💨 4 м/с • порывы до 8 м/с • 🌊 21 • волна 0.4 м
———
🌅 Рассвет завтра: 04:09
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 Убывающая Луна, ♐ (92%)
✨ 92% освещённости — эмоции ярче обычного.
⚠️ Общий фон: неблагоприятный день.
💚 В плюсе: планы, обучение.
⚫ VoC: 17:15–00:00.
🌙 В этот период лучше не перегружать вечер.
#Калининград #погода #здоровье #море
"""


def kld_evening_normal_no_generic_confidence() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    assert "🎯 <b>Уверенность прогноза</b>" not in text
    assert "🎯 Уверенность:" not in text


def kld_evening_normal_no_sea_correction() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    assert "🌊 <b>Морская поправка</b>" not in text


def kld_evening_no_old_conclusion_or_recommendations() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    assert "📌 <b>Вывод</b>" not in text
    assert "✅ <b>Рекомендации</b>" not in text


def kld_evening_has_one_final_plan() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    assert text.count("✅ План завтра:") == 1


def kld_evening_preserves_city_and_marine_lines() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    assert "🏙 Калининград — 21/13 °C" in text
    assert "🌊 <b>Морские города</b>" in text
    assert "Светлогорск: 18/13 °C" in text
    assert "Балтийск: 17/12 °C" in text


def kld_evening_preserves_compact_astro() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    lines = text.splitlines()
    start = lines.index("🌇 <b>Солнце, Луна и ритм завтрашнего дня</b>")
    block = [line for line in lines[start:start + 6] if line.strip()]
    assert "🌅 Рассвет завтра: 04:08" in block
    assert "🌇 Закат завтра: 21:33" in block
    assert "🌒 Растущий серп в ♎ Весы — 34% освещённости." in block
    assert "⚫️ VoC 12:00–13:20 — без новых стартов." in block
    assert len(block) <= 6


def kld_evening_sunrise_only_format_is_preserved() -> None:
    source = NORMAL_EVENING.replace("🌇 Закат завтра: 21:33\n", "")
    text = build_evening_format_v2("Калининградская область", source)
    assert "🌅 Рассвет завтра: 04:08" in text
    assert "🌇 Закат завтра:" not in text


def kld_evening_production_uses_tomorrow_sunrise() -> None:
    post_common = importlib.import_module("post_common")
    original_day_offset = post_common.DAY_OFFSET
    original_astro_offset = post_common.ASTRO_OFFSET
    patched_names = (
        "pendulum",
        "get_sunrise_sunset",
        "get_weather",
        "day_night_stats",
        "pick_tomorrow_header_metrics",
        "storm_flags_for_tomorrow",
        "build_astro_section",
        "get_air",
        "get_schumann_with_fallback",
        "_kld_visibility_for_post",
        "_kld_quake_line_24h",
        "safe_tips",
    )
    originals = {name: getattr(post_common, name) for name in patched_names}
    calls: list[tuple[float, float, str, int]] = []

    class _FakeTZ:
        name = "Europe/Kaliningrad"

    class _FakeDate:
        def add(self, *, days: int = 0):
            return self

        def format(self, _pattern: str) -> str:
            return "20.06.2026"

        def to_date_string(self) -> str:
            return "2026-06-20"

    def _sun(lat: float, lon: float, tz_name: str, day_offset: int = 0):
        calls.append((lat, lon, tz_name, day_offset))
        return "04:08", "21:33"

    try:
        post_common.DAY_OFFSET = 1
        post_common.ASTRO_OFFSET = 1
        post_common.pendulum = types.SimpleNamespace(
            timezone=lambda _tz: _FakeTZ(),
            today=lambda _tz=None: _FakeDate(),
        )
        post_common.get_sunrise_sunset = _sun
        post_common.get_weather = lambda *_args, **_kwargs: {}
        post_common.day_night_stats = lambda *_args, **_kwargs: {}
        post_common.pick_tomorrow_header_metrics = lambda *_args, **_kwargs: (None, None, None, "→")
        post_common.storm_flags_for_tomorrow = lambda *_args, **_kwargs: {"warning": False}
        post_common.build_astro_section = lambda *_args, **_kwargs: "📻 <b>Астрособытия</b>"
        post_common.get_air = lambda *_args, **_kwargs: {}
        post_common.get_schumann_with_fallback = lambda: {}
        post_common._kld_visibility_for_post = lambda *_args, **_kwargs: (None, None)
        post_common._kld_quake_line_24h = lambda: None
        post_common.safe_tips = lambda _theme: []

        text = post_common.build_message_legacy_evening(
            "Калининградская область",
            "Морские города",
            [],
            "Другие города",
            [],
            "Europe/Kaliningrad",
        )
    finally:
        post_common.DAY_OFFSET = original_day_offset
        post_common.ASTRO_OFFSET = original_astro_offset
        for name, value in originals.items():
            setattr(post_common, name, value)

    assert calls == [(post_common.KLD_LAT, post_common.KLD_LON, "Europe/Kaliningrad", 1)]
    assert "🌅 Рассвет завтра: 04:08" in text
    assert "🌇 Закат завтра: 21:33" not in text


def kld_morning_source_contract_keeps_today_sunset() -> None:
    source = (ROOT / "post_common.py").read_text(encoding="utf-8")
    assert 'sunset_line = f"🌇 Закат сегодня: {sunset}"' in source


def kld_evening_preserves_quake_line() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    assert "🌍 Сейсмика 24ч:" in text


def kld_evening_uncertain_has_short_confidence_line() -> None:
    text = build_evening_format_v2("Калининградская область", RAIN_EVENING)
    assert "🎯 Уверенность: по температуре спокойно; осадки и условия у воды лучше проверить утром." in text
    assert "температура высокая" not in text
    assert "🎯 <b>Уверенность прогноза</b>" not in text
    legacy = text.replace(
        "🎯 Уверенность: по температуре спокойно; осадки и условия у воды лучше проверить утром.",
        "🎯 Уверенность: температура высокая; ветер/осадки лучше проверить утром.",
    )
    polished = _apply_format_v2_safe_postprocess(legacy, "", "", "evening")
    # P0-B: the safe postprocess canonicalizes the source wind warning; a confirmed
    # warning withholds the comfort score and generic confidence/editorial lines.
    assert "🎯 Уверенность" not in polished
    assert polished.count("⚠️ Штормовое предупреждение: порывы до 16 м/с.") == 1
    assert "н/д — опасные погодные явления" in polished
    assert "5.8/10" not in polished
    assert "температура высокая" not in polished


def kld_evening_warm_uncertain_confidence_is_not_high() -> None:
    text = build_evening_format_v2("Калининградская область", WARM_UNCERTAIN_EVENING)
    assert "температура высокая" not in text
    assert "🎯 Уверенность: температура тёплая; осадки и условия у воды лучше проверить утром." in text
    assert text.splitlines()[-1] == "#Калининград #погода #здоровье #море"
    assert "🌒 Растущий серп" in text


def kld_evening_sup_guidance_is_common_block() -> None:
    text = build_evening_format_v2("Калининградская область", RAIN_EVENING)
    assert text.count("SUP: на открытой воде не рекомендован") == 1
    assert "🏄 Сёрф: выход не рекомендован" in text
    assert "после фактической проверки условий" in text
    assert "🧜‍♂️ Отлично: SUP" not in text
    assert "Отлично:" not in text
    assert "шорти 2 мм" not in text
    assert "Балтийск: 20/17 °C • 🌧 дождь • 💨 9 м/с • порывы до 16 м/с • 🌊 12°C • волна 0.9 м" in text
    assert "Зеленоградск: 14/9 °C • 🌧 дождь • 💨 8 м/с • порывы до 15 м/с • 🌊 12°C • волна 0.8 м" in text


def kld_evening_title_is_compact() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    assert text.splitlines()[0] == "<b>🌅 Калининградская область завтра (20.06.2026)</b>"


HEAT_GUST_EVENING = """<b>🌅 Калининградская область: погода на завтра (20.06.2026)</b>
✨ VayboMeter завтра: 9.0/10 — отлично для прогулок.
Погода: 🏙️ Калининград — 39/23 °C • ясно • 💨 6 м/с • порывы до 12 м/с • 💧 1014 гПа ↓.
🌊 <b>Морские города</b>
Балтийск: 31/21 °C • ясно • 💨 7 м/с • порывы до 12 м/с • 🌊 18 • 0.5 м
Зеленоградск: 33/22 °C • ясно • 💨 6 м/с • порывы до 11 м/с • 🌊 19 • 0.4 м
———
🌡 <b>Тёплые города</b>
• Черняховск: 39/24 °C • ясно
• Гусев: 38/23 °C • ясно
❄️ <b>Холодные города</b>
• Неман: 35/17 °C • ясно
• Балтийск: 31/21 °C • ясно
🌅 Рассвет завтра: 04:08
🌇 Закат завтра: 21:33
📻 <b>Астрособытия</b>
🌙 🟡 Полнолуние, ♐ (96%)
💚 В плюсе: планы, обучение.
#Калининград #погода #здоровье #море
⚠️ Предупреждение: жара и порывы у моря требуют осторожности.
"""


def kld_evening_heat_gust_polish() -> None:
    text = build_evening_format_v2("Калининградская область", HEAT_GUST_EVENING)
    lines = text.splitlines()
    tag_index = lines.index("#Калининград #погода #здоровье #море")
    assert tag_index == len(lines) - 1
    assert not any(line.startswith("⚠️") for line in lines[tag_index + 1:])
    assert "отлично" not in text.lower()
    assert "жарко; у моря порывы" in text or "днём жара, у воды — ветер" in text
    assert "✅ План завтра: основные дела утром/вечером" in text
    assert "🌙 🟡" not in text
    assert "🌕 Почти полная Луна в ♐ — 96% освещённости." in text
    assert "❄️ <b>Холодные города</b>" not in text
    assert "🌡 <b>Наименьшие суточные минимумы</b>" in text
    assert "Неман: 35/17 °C" in text
    assert "💧 1014 гПа" not in text
    assert "давл. 1014 гПа" in text


def kld_evening_storm_sport_voc_and_background_polish() -> None:
    text = build_evening_format_v2("Калининградская область", STORM_REAL_EVENING)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    score_line = next(line for line in lines if line.startswith("✨ VayboMeter"))
    assert "н/д — опасные погодные явления" in score_line
    assert "5.7/10" not in text
    assert "⚠️ Штормовое предупреждение: порывы до 19 м/с." in text
    assert text.count("Штормовое предупреждение") == 1
    assert "⚠️ <b>Предупреждение</b>" not in text
    assert "⚠️ Предупреждение\n" not in text
    assert "Отлично" not in text
    assert "SUP: выход не рекомендован при опасных явлениях" in text
    assert "Сёрф: выход не рекомендован" in text
    assert "рассматривать только защищённую акваторию" not in text
    assert "короткий гидрокостюм 2 мм" not in text
    assert "⚫️ VoC: 03.07 17:15–04.07 00:00." in text
    assert "⚠️ Общий фон: неблагоприятный день." in text
    assert lines[-1] == "#Калининград #погода #здоровье #море"


def kld_p0b_structured_warning_preserved() -> None:
    from post_safety import sanitize_post_text
    base = NORMAL_EVENING
    for reason in ("гроза", "сильный дождь", "ледяной дождь", "гроза с градом",
                   "сильный снег", "порывы до 19 м/с, гроза"):
        raw = base.replace("🌊 <b>Морские города</b>",
                           f"⚠️ <b>Штормовое</b>: {reason}\n🌊 <b>Морские города</b>")
        safe = sanitize_post_text(raw).text
        formatted = build_evening_format_v2("Калининградская область", safe)
        final = _apply_format_v2_safe_postprocess(formatted, raw, safe, "evening")
        final = format_v2._preserve_kld_evening_warning(sanitize_post_text(final).text, raw)
        assert f"⚠️ Штормовое предупреждение: {reason}." in final, (reason, final)
        assert "н/д — опасные погодные явления" in final
        assert "/10" not in final
        assert "Настрой на завтра:" not in final
        assert "без специальных погодных ограничений" not in final
        assert final.count("Штормовое предупреждение") == 1
        assert final == format_v2._preserve_kld_evening_warning(final, raw)
        assert final.endswith("#Калининград #погода #здоровье #море")
        facts = kld_informative_cover.extract_kld_cover_facts(final, post_type="evening")
        if reason in format_v2._KLD_SEVERE_REASONS:
            assert facts["facts"][0] == reason.upper(), (reason, facts)
        assert facts["actual_values"]["wind_mps"] == 4.0
    for detail in ("гроза не ожидается", "гроза возможна", "гроза, вероятно, не ожидается",
                   "предупреждение отменено", "риск грозы невысок"):
        raw = f"⚠️ Штормовое: {detail}\n{base}"
        assert not format_v2._kld_evening_warning_reasons(raw), detail
    assert not format_v2._kld_evening_warning_reasons(base)
    assert format_v2._preserve_kld_evening_warning(base) == base
    raw = base.replace("облачно • 💨", "⛈ гроза • 💨", 1)
    assert format_v2._kld_evening_warning_reasons(raw) == ["гроза"]
    assert safe_test_post._kld_evening_score_line(raw) == format_v2._KLD_SEVERE_SCORE
    mixed = "⚠️ Штормовое: порывы до 19 м/с, гроза"
    assert safe_test_post._storm_warning_replacement(mixed) == "⚠️ Штормовое предупреждение: порывы до 19 м/с, гроза."
    assert format_v2._kld_evening_warning_reasons(
        base.replace("#Калининград", "📻 <b>Астрособытия</b>\n⚠️ Штормовое: гроза\n#Калининград")
    ) == []


def kld_p0b_wmo_warning_without_hourly_alert() -> None:
    from unittest.mock import patch
    import post_common

    class Day:
        def add(self, *, days=0):
            return self
        def format(self, _pattern):
            return "27.11.2026"
        def to_date_string(self):
            return "2026-11-27"

    fake_tz = types.SimpleNamespace(name="Europe/Kaliningrad")
    fake_pendulum = types.SimpleNamespace(timezone=lambda _tz: fake_tz, today=lambda _tz=None: Day())
    cases = {56: "ледяная морось", 57: "сильная ледяная морось", 65: "сильный дождь",
             66: "ледяной дождь", 67: "сильный ледяной дождь", 75: "сильный снег",
             82: "сильный ливень", 86: "сильный снежный ливень", 95: "гроза",
             96: "гроза с градом", 99: "гроза с градом", 61: None, None: None}
    themes: list[str] = []
    for code, expected in cases.items():
        with patch.multiple(
            post_common, pendulum=fake_pendulum, DAY_OFFSET=1, ASTRO_OFFSET=1,
            get_sunrise_sunset=lambda *_a, **_k: ("08:40", "16:05"),
            get_weather=lambda *_a, **_k: {"timezone": "Europe/Kaliningrad", "daily": {"time": ["2026-11-27"], "weathercode": [code]}},
            _daily_index_for_offset=lambda *_a, **_k: 0,
            day_night_stats=lambda *_a, **_k: {"t_day_max": 6.0, "t_night_min": 1.0},
            pick_tomorrow_header_metrics=lambda *_a, **_k: (3.3, 200, 1012, "→"),
            storm_flags_for_tomorrow=lambda *_a, **_k: {
                "warning": False, "coverage_complete": True, "max_gust_ms": 7.0},
            build_astro_section=lambda *_a, **_k: "", get_air=lambda *_a, **_k: {},
            get_schumann_with_fallback=lambda: {}, _kld_visibility_for_post=lambda *_a, **_k: (None, None),
            _kld_quake_line_24h=lambda: None, safe_tips=lambda theme: themes.append(theme) or [],
        ):
            raw = str(post_common.build_message_legacy_evening(
                "Калининградская область", "Морские города", [], "Другие города", [], "Europe/Kaliningrad",
            ))
        assert format_v2._kld_evening_warning_reasons(raw) == ([expected] if expected else []), (code, raw)
        # Legacy (non-FORMAT_V2) recommendations must not use the healthy-day theme on a hazard code.
        assert themes[-1] == ("плохая погода" if expected else "здоровый день"), (code, themes)


def kld_evening_moderate_surf_keeps_cautious_positive() -> None:
    text = build_evening_format_v2("Калининградская область", MODERATE_SURF_EVENING)
    assert "Отлично: Сёрф" not in text
    assert "рекомендаций к выходу нет" in text
    assert "есть рабочие окна" not in text
    assert "SUP: на открытой воде не рекомендован" not in text
    assert text.splitlines()[-1] == "#Калининград #погода #здоровье #море"




def kld_r2_oct16_marine_timeout_and_removed_sup_stay_neutral() -> None:
    # Actual 2026-10-16 evening: marine fetch timed out; upstream
    # "Отлично: SUP" was removed; FORMAT_V2 reintroduced a short session.
    sea = [
        "Балтийск: 14/9 °C • пасм • 🌊 14°C • волна 0.3 м",
        "Пионерский: 14/12 °C • пасм • 🌊 16°C • волна 0.6 м",
        "Янтарный: 14/10 °C • пасм • 🌊 15°C • волна 0.5 м",
        "Зеленоградск: 13/6 °C • пасм • 🌊 15°C • волна 0.2 м",
        "🧜‍♂️ Отлично: SUP (S/None) • гидрокостюм 4/3 мм",
    ]
    line = format_v2._common_sup_water_line(sea)
    assert "рекомендаций к выходу нет" in line
    assert "короткая сессия" not in line
    assert "Отлично" not in line
    assert "рабочие окна" not in line


def kld_r2_oct17_wave_14_16_missing_wind_removed_surf_kite_stay_neutral() -> None:
    # Actual 2026-10-17 evening: 1.4–1.6 m coastal waves, wind
    # missing from sea rows; upstream surf/kite "Отлично" was rejected.
    sea = [
        "Янтарный: 13/10 °C • морось • 🌊 15°C • волна 1.4 м",
        "Балтийск: 13/4 °C • пасм • 🌊 14°C • волна 0.7 м",
        "Светлогорск: 13/9 °C • морось • 🌊 15°C • волна 1.6 м",
        "Зеленоградск: 12/8 °C • пасм • 🌊 15°C • волна 1.5 м",
        "🧜‍♂️ Отлично: Кайт/Винг/Винд; Сёрф (NE/None)",
    ]
    line = format_v2._common_sup_water_line(sea)
    assert "рекомендаций к выходу нет" in line
    assert "рабочие окна" not in line
    assert "Отлично" not in line
    assert "короткая сессия" not in line


def kld_r2_independent_storm_or_sup_stop_stays_stop() -> None:
    sea = ["Балтийск: волна 1.4 м • порывы до 19 м/с", "🧜‍♂️ Отлично: Сёрф"]
    storm = format_v2._common_sup_water_line(sea, has_storm=True)
    assert "Сёрф: выход не рекомендован" in storm
    assert "SUP: на открытой воде не рекомендован" in storm
    explicit = format_v2._common_sup_water_line(["🛶 SUP: лучше отложить", "Балтийск: волна 0.3 м"])
    assert "SUP: на открытой воде не рекомендован" in explicit
    assert "Сёрф: выход не рекомендован" not in explicit
    assert "рекомендаций к выходу нет" in explicit
    surf_only = format_v2._common_sup_water_line(["🏄 Сёрф: лучше отложить", "Балтийск: волна 0.3 м"])
    assert "Сёрф: выход не рекомендован" in surf_only
    assert "SUP: на открытой воде не рекомендован" not in surf_only
    assert "рекомендаций к выходу нет" in surf_only
    kite_only = format_v2._common_sup_water_line(["🪁 Кайт: опасно", "Балтийск: волна 0.3 м"])
    assert "Кайт: выход не рекомендован" in kite_only
    assert "Винг: выход не рекомендован" not in kite_only
    assert "Винд: выход не рекомендован" not in kite_only
    assert "SUP: на открытой воде не рекомендован" not in kite_only
    assert "Сёрф: выход не рекомендован" not in kite_only
    mixed = format_v2._common_sup_water_line(["🛶 SUP: опасно; Сёрф: условия не подтверждены"])
    assert "SUP: на открытой воде не рекомендован" in mixed
    assert "Сёрф: выход не рекомендован" not in mixed
    all_three = format_v2._common_sup_water_line(["⚠️ Кайт/Винг/Винд: опасно"])
    for sport in ("Кайт", "Винг", "Винд"):
        assert f"{sport}: выход не рекомендован" in all_three


def kld_r23_alias_and_stop_wording_are_preserved() -> None:
    sup_alias = format_v2._common_sup_water_line(["🛶 САП: опасно"])
    assert "SUP: на открытой воде не рекомендован" in sup_alias
    assert "Сёрф: выход не рекомендован" not in sup_alias
    assert "рекомендаций к выходу нет" in sup_alias
    sup_wording = format_v2._common_sup_water_line(["🛶 SUP: не рекомендуется"])
    assert "SUP: на открытой воде не рекомендован" in sup_wording
    assert "Сёрф: выход не рекомендован" not in sup_wording
    surf_wording = format_v2._common_sup_water_line(["🏄 Сёрф: не рекомендуется"])
    assert "Сёрф: выход не рекомендован" in surf_wording
    assert "SUP: на открытой воде не рекомендован" not in surf_wording
    mixed = format_v2._common_sup_water_line(["🛶 САП: не рекомендуется; Сёрф: условия не подтверждены"])
    assert "SUP: на открытой воде не рекомендован" in mixed
    assert "Сёрф: выход не рекомендован" not in mixed
    assert "рабочие окна" not in mixed


def kld_r23_independent_storm_sources_and_empty_sport_gate() -> None:
    sea = ["Балтийск: волна 0.3 м", "🧜‍♂️ Отлично: SUP"]
    from_flag = format_v2._common_sup_water_line(sea, has_storm=True)
    assert "🏄 Сёрф: выход не рекомендован" in from_flag
    assert "🛶 SUP: на открытой воде не рекомендован" in from_flag
    assert "рекомендаций к выходу нет" not in from_flag

    # Gust boundary alone (no has_storm flag) is independently sufficient.
    gust_limit = format_v2._STORM_GUST_MS
    gust_only = format_v2._common_sup_water_line(
        [f"Балтийск: волна 0.3 м • порывы до {gust_limit:g} м/с", "🧜‍♂️ Отлично: SUP"],
        has_storm=False,
    )
    assert "🏄 Сёрф: выход не рекомендован" in gust_only
    assert "🛶 SUP: на открытой воде не рекомендован" in gust_only
    assert "рекомендаций к выходу нет" not in gust_only

    below = format_v2._common_sup_water_line(
        [f"Балтийск: волна 0.3 м • порывы до {gust_limit - 0.1:g} м/с", "🧜‍♂️ Отлично: SUP"],
        has_storm=False,
    )
    assert "рекомендаций к выходу нет" in below
    assert "🏄 Сёрф: выход не рекомендован" not in below
    assert "🛶 SUP: на открытой воде не рекомендован" not in below

    no_sport = [f"Балтийск: волна 0.3 м • порывы до {gust_limit:g} м/с"]
    assert format_v2._common_sup_water_line(no_sport, has_storm=True) == ""
    assert format_v2._common_sup_water_line(no_sport, has_storm=False) == ""


def kld_r24_storm_preserves_explicit_wind_sport_stops() -> None:
    # P2 https://github.com/maximovavs/vaybometer-bot-kld/pull/89#discussion_r4318823364
    # A storm must not discard wind-sport STOPs when sea sport lines are softened.
    # The storm flag alone is enough, even without a numerical gust.
    flag_only = format_v2._common_sup_water_line(["🪁 Кайт: опасно"], has_storm=True)
    assert "Сёрф: выход не рекомендован" in flag_only
    assert "SUP: на открытой воде не рекомендован" in flag_only
    assert "Кайт: выход не рекомендован" in flag_only
    assert "Винг: выход не рекомендован" not in flag_only
    assert "Винд: выход не рекомендован" not in flag_only

    # An observed gust at the threshold triggers the same common storm STOPs,
    # while the individual wing STOP remains visible.
    limit = format_v2._STORM_GUST_MS
    at_threshold = format_v2._common_sup_water_line(
        [f"Балтийск: порывы до {limit:g} м/с", "🪁 Винг: не рекомендуется"],
        has_storm=False,
    )
    assert "Сёрф: выход не рекомендован" in at_threshold
    assert "SUP: на открытой воде не рекомендован" in at_threshold
    assert "Винг: выход не рекомендован" in at_threshold
    assert "Кайт: выход не рекомендован" not in at_threshold

    above_threshold = format_v2._common_sup_water_line(
        [f"Балтийск: порывы до {limit + 2:g} м/с", "🪁 Винд: лучше отложить"],
        has_storm=False,
    )
    assert "Сёрф: выход не рекомендован" in above_threshold
    assert "SUP: на открытой воде не рекомендован" in above_threshold
    assert "Винд: выход не рекомендован" in above_threshold
    assert "Кайт: выход не рекомендован" not in above_threshold

    # Mixed disciplines must retain their own explicit STOP and not invent
    # bans for unmentioned wind sports. Repeated clauses must not duplicate STOPs.
    mixed = format_v2._common_sup_water_line(
        ["⚠️ Кайт/Винг: опасно; Кайт: не рекомендуется; SUP: лучше отложить"],
        has_storm=True,
    )
    assert mixed.count("Кайт: выход не рекомендован") == 1
    assert mixed.count("Винг: выход не рекомендован") == 1
    assert "Винд: выход не рекомендован" not in mixed
    assert mixed.count("Сёрф: выход не рекомендован") == 1
    assert mixed.count("SUP: на открытой воде не рекомендован") == 1
    all_wind = format_v2._common_sup_water_line(
        ["⚠️ Кайт/Винг/Винд: опасно", f"Балтийск: порывы до {limit:g} м/с"],
    )
    for sport in ("Кайт", "Винг", "Винд"):
        assert f"{sport}: выход не рекомендован" in all_wind

    # No common storm evidence: individual STOP remains independent and
    # non-STOP/unknown conditions must never produce positive advice.
    below = format_v2._common_sup_water_line(
        [f"Балтийск: порывы до {limit - 0.1:g} м/с", "🪁 Кайт: опасно"],
        has_storm=False,
    )
    assert "Кайт: выход не рекомендован" in below
    assert "Сёрф: выход не рекомендован" not in below
    assert "SUP: на открытой воде не рекомендован" not in below
    unknown = format_v2._common_sup_water_line(["🪁 Кайт: условия не подтверждены"])
    assert "рекомендаций к выходу нет" in unknown
    assert "Кайт: выход не рекомендован" not in unknown
    assert format_v2._common_sup_water_line([f"Балтийск: порывы до {limit:g} м/с"], has_storm=True) == ""
    for result in (flag_only, at_threshold, above_threshold, mixed, all_wind, below, unknown):
        for positive in ("короткая сессия", "рабочие окна", "только опытным", "Отлично:"):
            assert positive not in result


def kld_evening_generic_warning_is_not_storm() -> None:
    text = build_evening_format_v2("Калининградская область", NONSTORM_WARNING_EVENING)
    assert "штормовые порывы" not in text
    assert "Штормовое предупреждение" not in text
    assert "🧭 Главное завтра: у воды главный фактор — ветер и порывы." in text
    assert _extract_storm_warning(NONSTORM_WARNING_EVENING) is None
    assert _extract_storm_warning("⚠️ Нюанс: у воды ветер ощущается сильнее\nПогода: 22/16 °C • порывы до 10 м/с") is None


def kld_evening_rain_warning_is_not_storm() -> None:
    text = build_evening_format_v2("Калининградская область", RAIN_WARNING_NO_STORM_EVENING)
    assert "штормовые порывы" not in text
    assert "Штормовое предупреждение" not in text
    assert "🧭 Главное завтра: влажный и ветреный день, особенно заметный на побережье." in text
    assert _extract_storm_warning(RAIN_WARNING_NO_STORM_EVENING) is None


def kld_evening_safe_postprocess_does_not_promote_wind_nuance_to_storm() -> None:
    # Regression: safe_test_post._finalize_kld_evening_safe_text promoted any
    # "⚠️"-prefixed line containing the word "порыв" to "⚠️ Штормовое
    # предупреждение: ...", which fired on ordinary wind/rain nuance lines
    # (e.g. "на побережье ощущение меняют порывы") at 7-9 м/с — this was the
    # actual source of the storm badge appearing on weak-wind days in
    # production, upstream of build_evening_format_v2 itself.
    text = build_evening_format_v2("Калининградская область", RAIN_WARNING_NO_STORM_EVENING)
    assert "⚠️ Нюанс: у моря дождь и порывы ощущаются резче, чем в городе." in text
    polished = _apply_format_v2_safe_postprocess(text, "", "", "evening")
    assert "Штормовое предупреждение" not in polished
    assert "⚠️ Нюанс: у моря дождь и порывы ощущаются резче, чем в городе." in polished


def kld_has_confirmed_storm_word_ignores_negation_from_a_different_line() -> None:
    # Regression: _has_confirmed_storm_word used to check the whole text at once
    # (word present AND no negation anywhere), so a negation in one line ("риск
    # шторма в другой части области невысок") could cancel a real confirmation
    # in a different line ("Штормовое предупреждение: порывы до 18 м/с.").
    text = (
        "Штормовое предупреждение: порывы до 18 м/с.\n"
        "Риск шторма в другой части области невысок."
    )
    assert _has_confirmed_storm_word(text) is True


def kld_has_confirmed_storm_word_all_lines_negated_is_false() -> None:
    text = "Риск шторма невысок.\nШторма не будет."
    assert _has_confirmed_storm_word(text) is False


def kld_has_confirmed_storm_word_confirmed_line_order_independent() -> None:
    text = (
        "Шторма не будет.\n"
        "Штормовое предупреждение: порывы до 18 м/с."
    )
    assert _has_confirmed_storm_word(text) is True


def kld_storm_negation_handles_modifiers_and_clauses() -> None:
    # Regression: storm negation required the negation/risk-assessment to sit
    # immediately after "шторм" (no filler words) and only worked at line
    # granularity, so hedged phrasings with modifiers ("Шторма точно не
    # будет.") or a negation and a confirmation sharing one line via ", но"
    # were misclassified. weather_text.has_confirmed_storm_word is the single
    # shared contract used by format_v2.py, safe_test_post.py and post_kld.py.
    cases = [
        ("Риск шторма в другой части области невысок.", False),
        ("Шторма точно не будет.", False),
        ("Шторм, скорее всего, не ожидается.", False),
        ("Шторма не будет утром. Вечером ожидается шторм.", True),
        ("Риск шторма невысок, но штормовое предупреждение действует у моря.", True),
        ("Штормовое предупреждение отменено.", False),
    ]
    for text, expected in cases:
        assert weather_text.has_confirmed_storm_word(text) is expected, (text, expected)


def kld_storm_uncertainty_is_not_confirmation() -> None:
    # A hedged storm mention (possibility/probability/persisting-risk/
    # check-later/not-ruled-out) must not count as a confirmed storm.
    for text in (
        "Шторм возможен.",
        "Возможен шторм.",
        "Вероятность шторма 30%.",
        "Риск шторма сохраняется.",
        "Шторм следует уточнить утром.",
        "Шторм не исключён.",
    ):
        assert weather_text.clause_has_confirmed_storm(text) is False, text


def kld_storm_cancellation_is_scoped_to_the_warning() -> None:
    # Only the *warning* being cancelled denies a storm. The storm being the
    # actor of a cancellation ("Шторм отменил...", "Из-за шторма отменены...")
    # still confirms a storm. Bare "отмен\w*"/"исключ\w*" must not be treated
    # as fact negation.
    negated = (
        "Штормовое предупреждение отменено.",
        "Штормовое предупреждение снято.",
        "Штормовое предупреждение не действует.",
    )
    confirmed = (
        "Шторм отменил паромные рейсы.",
        "Из-за шторма отменены рейсы.",
    )
    for text in negated:
        assert weather_text.clause_has_confirmed_storm(text) is False, text
    for text in confirmed:
        assert weather_text.clause_has_confirmed_storm(text) is True, text


def kld_first_line_contains_is_clause_aware_morning_and_evening() -> None:
    # Regression: format_v2._first_line_contains dropped the whole warning line
    # when a negation matched anywhere in it, so the confirmed second clause of
    # "Риск шторма невысок, но штормовое предупреждение действует у моря." was
    # lost. It must survive into both the morning and evening builds.
    warning = "⚠️ Риск шторма невысок, но штормовое предупреждение действует у моря."
    body = (
        "Погода: 🏙️ Калининград — 22/16 °C • облачно • 💨 6 м/с • порывы до 9 м/с.\n"
        "🌊 <b>Морские города</b>\n"
        "Балтийск: 21/16 °C • облачно • 💨 6 м/с • порывы до 9 м/с • 🌊 21 • волна 0.4 м\n"
        "#Калининград #погода #здоровье #море"
    )
    evening_source = (
        "<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>\n"
        "✨ VayboMeter завтра: 6.0/10 — с оговорками; ветер у моря.\n"
        f"{warning}\n{body}"
    )
    morning_source = (
        "<b>🌅 Калининградская область: погода на сегодня (03.07.2026)</b>\n"
        "✨ VayboMeter: 6.0/10 — с оговорками; ветер у моря.\n"
        f"{warning}\n{body}"
    )
    from format_v2 import _first_line_contains

    assert _first_line_contains(evening_source.splitlines(), "шторм") == warning
    assert _first_line_contains(morning_source.splitlines(), "шторм") == warning


def kld_storm_gust_ms_override_is_consistent_across_layers() -> None:
    # Regression: format_v2.py read STORM_GUST_MS from the environment, but
    # safe_test_post.py and post_kld.py still compared against a literal 15,
    # so overriding the threshold changed the text classification without
    # changing the image-overlay classification. All three now import
    # STORM_GUST_MS from weather_text.py.
    old_value = os.environ.get("STORM_GUST_MS")
    try:
        os.environ["STORM_GUST_MS"] = "16"
        importlib.reload(weather_text)
        importlib.reload(format_v2)
        importlib.reload(safe_test_post)
        importlib.reload(post_kld)
        assert weather_text.STORM_GUST_MS == 16.0

        gust15 = _gust_no_storm_word_evening(15)
        gust16 = _gust_no_storm_word_evening(16)

        text15 = format_v2.build_evening_format_v2("Калининградская область", gust15)
        polished15 = safe_test_post._apply_format_v2_safe_postprocess(text15, "", "", "evening")
        assert "Штормовое предупреждение" not in polished15
        assert post_kld._extract_storm_warning(gust15) is None

        text16 = format_v2.build_evening_format_v2("Калининградская область", gust16)
        assert "⚠️ Главный нюанс: на открытом берегу и пирсах порывы до 16 м/с." in text16
        assert post_kld._extract_storm_warning(gust16) is not None
    finally:
        if old_value is None:
            os.environ.pop("STORM_GUST_MS", None)
        else:
            os.environ["STORM_GUST_MS"] = old_value
        importlib.reload(weather_text)
        importlib.reload(format_v2)
        importlib.reload(safe_test_post)
        importlib.reload(post_kld)
        # After restoration, expect whatever the environment actually had: the
        # caller's own STORM_GUST_MS if one was set, otherwise the 15.0 default.
        expected_restored = float(old_value) if old_value is not None else 15.0
        assert weather_text.STORM_GUST_MS == expected_restored


def _wind_gust_evening(wind_ms, gust_ms=None) -> str:
    gust = f" • порывы до {gust_ms} м/с" if gust_ms is not None else ""
    return (
        "<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>\n"
        "✨ VayboMeter завтра: 6.0/10 — с оговорками; ветер у моря.\n"
        f"Погода: 🏙️ Калининград — 21/16 °C • облачно • 💨 {wind_ms} м/с{gust}.\n"
        "🌊 <b>Морские города</b>\n"
        f"Балтийск: 21/16 °C • облачно • 💨 {wind_ms} м/с{gust} • 🌊 21 • волна 0.4 м\n"
        "#Калининград #погода #здоровье #море\n"
    )


def _four_layer_storm_state(msg: str) -> dict:
    """Storm decision as seen by each of the four layers, for one message."""
    lines = msg.splitlines()
    fv = format_v2._evening_flags(lines, storm="")
    score_line = safe_test_post._kld_evening_score_line(msg)
    cover = kld_informative_cover.extract_kld_cover_facts(msg, post_type="evening")["weather"]
    return {
        "format_v2_storm_gust": fv["storm_gust"],
        "format_v2_storm": fv["storm"],
        "post_kld_overlay": post_kld._extract_storm_warning(msg) is not None,
        "safe_test_post_storm": "штормов" in score_line.lower(),
        "cover_storm_gust": cover["storm_gust"],
        "cover_storm_badge": cover["storm_badge"],
    }


def kld_storm_gust_uses_gust_not_average_wind_across_all_layers() -> None:
    # Cross-layer contract: storm classification keys on the actual gust
    # ("порыв …"), never on average wind. format_v2._max_wind_ms previously
    # matched both, so "ветер 16 м/с, порывы до 14 м/с" was wrongly a storm in
    # format_v2 while the other three layers (real gust 14 < 15) said no.
    def _assert_all(state: dict, storm: bool) -> None:
        assert state["format_v2_storm_gust"] is storm, state
        assert state["post_kld_overlay"] is storm, state
        assert state["safe_test_post_storm"] is storm, state
        assert state["cover_storm_gust"] is storm, state
        assert state["cover_storm_badge"] is storm, state

    # A. Average wind 16, no "порывы": not a storm anywhere.
    _assert_all(_four_layer_storm_state(_wind_gust_evening(16)), storm=False)
    # B. Average wind 16, gust 14 (< default 15): not a storm in any layer,
    #    even though the average wind is high.
    _assert_all(_four_layer_storm_state(_wind_gust_evening(16, 14)), storm=False)
    # C. Average wind 8, gust 15 (== default 15): a storm in every layer.
    _assert_all(_four_layer_storm_state(_wind_gust_evening(8, 15)), storm=True)

    # B also keeps windy/water cues alive: a strong average wind still marks
    # the day windy and can make the water guidance strict — it just isn't a
    # storm. (max_wind comes through even when storm_gust is False.)
    windy_flags = format_v2._evening_flags(_wind_gust_evening(16, 14).splitlines(), storm="")
    assert windy_flags["wind"] is True
    assert windy_flags["max_wind"] == 16.0
    assert windy_flags["max_gust"] == 14.0
    assert windy_flags["storm_gust"] is False


def kld_storm_gust_threshold_override_uses_gust_across_all_layers() -> None:
    # D/E. Raise the threshold to 16 and reload the env-bound layers; the cover
    # reads the threshold live. 15 м/с gust is no longer a storm; 16 м/с is.
    old_value = os.environ.get("STORM_GUST_MS")
    try:
        os.environ["STORM_GUST_MS"] = "16"
        for mod in (weather_text, format_v2, safe_test_post, post_kld):
            importlib.reload(mod)
        assert weather_text.STORM_GUST_MS == 16.0

        # D. gust 15 with a high average wind 16: below the raised threshold,
        #    so no storm in any layer.
        d = _four_layer_storm_state(_wind_gust_evening(16, 15))
        assert d["format_v2_storm_gust"] is False, d
        assert d["post_kld_overlay"] is False, d
        assert d["safe_test_post_storm"] is False, d
        assert d["cover_storm_gust"] is False, d
        assert d["cover_storm_badge"] is False, d

        # E. gust 16, weak average wind 8: at the raised threshold, a storm.
        e = _four_layer_storm_state(_wind_gust_evening(8, 16))
        assert e["format_v2_storm_gust"] is True, e
        assert e["post_kld_overlay"] is True, e
        assert e["safe_test_post_storm"] is True, e
        assert e["cover_storm_gust"] is True, e
        assert e["cover_storm_badge"] is True, e
    finally:
        if old_value is None:
            os.environ.pop("STORM_GUST_MS", None)
        else:
            os.environ["STORM_GUST_MS"] = old_value
        for mod in (weather_text, format_v2, safe_test_post, post_kld):
            importlib.reload(mod)
        assert weather_text.STORM_GUST_MS == (float(old_value) if old_value is not None else 15.0)


def kld_evening_low_gust_hedged_storm_word_is_not_storm() -> None:
    # Regression: "риск шторма невысок" at 9 м/с previously badged the day as
    # storm because _has_explicit_storm_text / _extract_storm_warning only
    # excluded the literal phrase "без шторма".
    text = build_evening_format_v2("Калининградская область", LOW_GUST_STORM_WORD_EVENING)
    assert "Штормовое предупреждение" not in text
    assert "🧭 Главное завтра: неустойчивое погодное окно" not in text
    assert _extract_storm_warning(LOW_GUST_STORM_WORD_EVENING) is None


def kld_evening_gust14_below_threshold_is_not_storm_but_has_wind_nuance() -> None:
    # Regression: 21.07 -> 22.07 case from the production export — 14 м/с is the
    # strongest gust of the week (below STORM_GUST_MS=15) and the source text
    # never says "шторм", so it must not get the storm badge, but it also must
    # not be silently dropped to a plain forecast with no wind callout.
    text = build_evening_format_v2("Калининградская область", GUST14_NO_STORM_WORD_EVENING)
    assert "Штормовое предупреждение" not in text
    assert "🧭 Главное завтра: неустойчивое погодное окно" not in text
    assert "порывы" in text
    assert _extract_storm_warning(GUST14_NO_STORM_WORD_EVENING) is None


def kld_evening_astro_warning_does_not_trigger_image_storm() -> None:
    msg = "\n".join(
        [
            "⚠️ Общий фон: неблагоприятный день.",
            "⚠️ Нюанс: у воды ветер ощущается сильнее.",
            "Погода: Калининград — 22/16 °C • 💨 5 м/с • порывы до 10 м/с.",
        ]
    )
    assert _extract_storm_warning(msg) is None


def kld_evening_gust19_without_storm_word_is_storm() -> None:
    text = build_evening_format_v2("Калининградская область", GUST19_NO_STORM_WORD_EVENING)
    assert "штормовые порывы" in text
    assert "⚠️ Главный нюанс: на открытом берегу и пирсах порывы до 19 м/с." in text
    assert "Штормовое предупреждение" not in text
    assert "Сёрф: выход не рекомендован" in text
    assert _extract_storm_warning(GUST19_NO_STORM_WORD_EVENING) is not None


def kld_evening_fully_populated_astro_preserves_voc() -> None:
    text = build_evening_format_v2("Калининградская область", FULL_ASTRO_EVENING)
    lines = text.splitlines()
    start = lines.index("🌇 <b>Солнце, Луна и ритм завтрашнего дня</b>")
    block = [line for line in lines[start:start + 9] if line.strip()]
    assert "🌅 Рассвет завтра: 04:09" in block
    assert "🌇 Закат завтра: 21:33" in block
    assert "🌖 Убывающая Луна в ♐ — 92% освещённости." in block
    assert "✨ 92% освещённости — эмоции ярче обычного." in block
    assert "⚠️ Общий фон: неблагоприятный день." in block
    assert "💚 В плюсе: планы, обучение." in block
    assert "⚫️ VoC: 03.07 17:15–04.07 00:00." in block
    assert "🌙 В этот период лучше не перегружать вечер." not in block


def kld_evening_safe_postprocess_preserves_storm_astro() -> None:
    text = build_evening_format_v2("Калининградская область", STORM_REAL_EVENING)
    old = os.environ.get("FORMAT_V2_ASTRO_CLEANUP")
    try:
        os.environ["FORMAT_V2_ASTRO_CLEANUP"] = "1"
        polished = _apply_format_v2_safe_postprocess(text, "", "", "evening")
    finally:
        if old is None:
            os.environ.pop("FORMAT_V2_ASTRO_CLEANUP", None)
        else:
            os.environ["FORMAT_V2_ASTRO_CLEANUP"] = old

    assert "⚠️ Общий фон: неблагоприятный день." in polished
    assert "⚫️ VoC: 03.07 17:15–04.07 00:00." in polished
    assert "Отлично" not in polished
    assert "предупреждение, осадки" not in polished
    assert polished.splitlines()[-1] == "#Калининград #погода #здоровье #море"


def kld_evening_safe_postprocess_keeps_hashtags_final_and_dedupes_nuance() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    text += "\n⚠️ Главный нюанс: у воды ветер ощущается сильнее, чем в городе."
    old = os.environ.get("FORMAT_V2_MAIN_NUANCE")
    try:
        os.environ["FORMAT_V2_MAIN_NUANCE"] = "1"
        polished = _apply_format_v2_safe_postprocess(text, "", "", "evening")
    finally:
        if old is None:
            os.environ.pop("FORMAT_V2_MAIN_NUANCE", None)
        else:
            os.environ["FORMAT_V2_MAIN_NUANCE"] = old

    lines = [line.strip() for line in polished.splitlines() if line.strip()]
    tag_index = lines.index("#Калининград #погода #здоровье #море")
    assert tag_index == len(lines) - 1
    assert not lines[tag_index + 1:]
    nuance_lines = [line for line in lines if line.startswith(("⚠️ Нюанс:", "⚠️ Главный нюанс:"))]
    assert len(nuance_lines) <= 1
    assert not any(line.startswith("⚠️ Главный нюанс:") for line in lines[tag_index + 1:])


def kld_evening_score_injection_survives_hashtag_finalizer() -> None:
    source = NORMAL_EVENING.replace(
        "✨ VayboMeter завтра: 8.1/10 — хороший день; берег свежее, восток теплее.\n",
        "",
    )
    text = build_evening_format_v2("Калининградская область", source)
    assert not any("VayboMeter" in line and "/10" in line for line in text.splitlines())

    old = os.environ.get("EVENING_VAYBOMETER_SCORE")
    try:
        os.environ["EVENING_VAYBOMETER_SCORE"] = "1"
        polished = _apply_format_v2_safe_postprocess(text, "", "", "evening")
    finally:
        if old is None:
            os.environ.pop("EVENING_VAYBOMETER_SCORE", None)
        else:
            os.environ["EVENING_VAYBOMETER_SCORE"] = old

    lines = [line.strip() for line in polished.splitlines() if line.strip()]
    scores = [line for line in lines if "VayboMeter" in line and "/10" in line]
    assert len(scores) == 1, scores
    tag_index = lines.index("#Калининград #погода #здоровье #море")
    assert lines.index(scores[0]) < tag_index
    assert tag_index == len(lines) - 1


def kld_evening_injected_score_accounts_for_daytime_extreme_heat_without_uv() -> None:
    source = NORMAL_EVENING.replace(
        "✨ VayboMeter завтра: 8.1/10 — хороший день; берег свежее, восток теплее.\n",
        "",
    ).replace(
        "Погода: 🏙️ Калининград — 21/13 °C",
        "Погода: 🏙️ Калининград — 38/26 °C",
    )
    text = build_evening_format_v2("Калининградская область", source)
    assert not any("VayboMeter" in line and "/10" in line for line in text.splitlines())

    old = os.environ.get("EVENING_VAYBOMETER_SCORE")
    try:
        os.environ["EVENING_VAYBOMETER_SCORE"] = "1"
        polished = _apply_format_v2_safe_postprocess(text, "", "", "evening")
    finally:
        if old is None:
            os.environ.pop("EVENING_VAYBOMETER_SCORE", None)
        else:
            os.environ["EVENING_VAYBOMETER_SCORE"] = old

    lines = [line.strip() for line in polished.splitlines() if line.strip()]
    scores = [line for line in lines if "VayboMeter" in line and "/10" in line]
    assert len(scores) == 1, scores
    score_line = scores[0]
    score_value = float(score_line.split(":", 1)[1].split("/10", 1)[0].strip())
    assert score_value < 8.0, score_line
    assert "очень хороший" not in score_line
    assert "жара" in score_line
    assert "высокий УФ" not in score_line
    tag_index = lines.index("#Калининград #погода #здоровье #море")
    assert lines.index(score_line) < tag_index
    assert tag_index == len(lines) - 1



def kld_evening_astro_weather_words_do_not_change_factual_decision() -> None:
    noisy = NORMAL_EVENING.replace(
        "💚 В плюсе: баланс, прогулки, договорённости.",
        "💚 В плюсе: ветер, порыв, дождь, прохладно и локально — только астроритм.",
    )
    clean_text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    noisy_text = build_evening_format_v2("Калининградская область", noisy)

    def decision(text: str) -> tuple[str, ...]:
        return tuple(
            line.strip()
            for line in text.splitlines()
            if line.strip().startswith(
                (
                    "✨ VayboMeter",
                    "🧭 Главное завтра:",
                    "⚠️ Нюанс:",
                    "⚠️ Главный нюанс:",
                    "✅ План завтра:",
                )
            )
        )

    assert decision(clean_text) == decision(noisy_text)
    assert safe_test_post._kld_evening_score_line(clean_text) == safe_test_post._kld_evening_score_line(noisy_text)
    assert "ветер, порыв, дождь, прохладно и локально — только астроритм" in noisy_text

    rainy = NORMAL_EVENING.replace(
        "Погода: 🏙️ Калининград — 21/13 °C • облачно • 💨 4.0 м/с • 🔹 1014 гПа.",
        "Погода: 🏙️ Калининград — 21/13 °C • 🌧 дождь • 💨 4.0 м/с • 🔹 1014 гПа.",
    )
    rainy_text = build_evening_format_v2("Калининградская область", rainy)
    assert decision(rainy_text) != decision(clean_text)
    assert "дожд" in "\n".join(decision(rainy_text)).lower()


def kld_astro_cleanup_drops_long_synthetic_ellipsis_line() -> None:
    text = build_evening_format_v2("Калининградская область", NORMAL_EVENING)
    long_line = (
        "💚 В плюсе: это намеренно длинная оборванная астрологическая строка "
        "для проверки финального cleanup, которая не должна попасть в публикацию…"
    )
    text = text.replace(
        "🌒 Растущий серп в ♎ Весы — 34% освещённости.",
        "🌒 Растущий серп в ♎ Весы — 34% освещённости.\n" + long_line,
    )
    old = os.environ.get("FORMAT_V2_ASTRO_CLEANUP")
    try:
        os.environ["FORMAT_V2_ASTRO_CLEANUP"] = "1"
        polished = _apply_format_v2_safe_postprocess(text, "", "", "evening")
    finally:
        if old is None:
            os.environ.pop("FORMAT_V2_ASTRO_CLEANUP", None)
        else:
            os.environ["FORMAT_V2_ASTRO_CLEANUP"] = old

    assert long_line not in polished
    assert "🌒 Растущий серп в ♎ Весы — 34% освещённости." in polished


def kld_evening_score_accounts_for_daytime_heat_from_30_c() -> None:
    warm29 = "🏙 Калининград — 29/20 °C • 💨 0 м/с."
    hot32 = "🏙 Калининград — 32/20 °C • 💨 0 м/с."
    score29 = safe_test_post._kld_evening_score_line(warm29)
    score32 = safe_test_post._kld_evening_score_line(hot32)
    value29 = float(score29.split(":", 1)[1].split("/10", 1)[0].strip())
    value32 = float(score32.split(":", 1)[1].split("/10", 1)[0].strip())
    assert round(value29 - value32, 1) == 0.6, (score29, score32)
    assert "жарко" not in score29
    assert "жарко" in score32


def kld_evening_score_preserves_moderate_non_heat_contract() -> None:
    score = safe_test_post._kld_evening_score_line("🏙 Калининград — 21/13 °C • 💨 0 м/с.")
    assert score == "✨ VayboMeter завтра: 9.1/10 — очень хороший; прохладно."


def kld_evening_production_ranks_daily_minima_by_tmin() -> None:
    post_common = importlib.import_module("post_common")
    original_day_offset = post_common.DAY_OFFSET
    original_astro_offset = post_common.ASTRO_OFFSET
    patched_names = (
        "pendulum",
        "get_sunrise_sunset",
        "get_weather",
        "day_night_stats",
        "pick_tomorrow_header_metrics",
        "storm_flags_for_tomorrow",
        "build_astro_section",
        "get_air",
        "get_schumann_with_fallback",
        "_kld_visibility_for_post",
        "_kld_quake_line_24h",
        "safe_tips",
    )
    originals = {name: getattr(post_common, name) for name in patched_names}
    temps_by_lat = {
        1.0: (24.0, 15.0),
        2.0: (23.0, 9.0),
        3.0: (22.0, 12.0),
        4.0: (21.0, 8.0),
    }

    class _FakeTZ:
        name = "Europe/Kaliningrad"

    from datetime import date, timedelta

    class _FakeDate:
        def __init__(self, value=None):
            self.value = date(2026, 6, 19) if value is None else value

        def add(self, *, days: int = 0):
            return _FakeDate(self.value + timedelta(days=days))

        def date(self):
            return self.value

        def format(self, _pattern: str) -> str:
            return self.value.strftime("%d.%m.%Y")

        def to_date_string(self) -> str:
            return self.value.isoformat()

    def _weather(lat, _lon):
        if float(lat) not in temps_by_lat:
            return {}
        high, low = temps_by_lat[float(lat)]
        return {
            "timezone": "Europe/Kaliningrad",
            "daily_units": {"temperature_2m_max": "°C", "temperature_2m_min": "°C",
                            "weathercode": "wmo code"},
            "daily": {"time": ["2026-06-19", "2026-06-20"],
                      "temperature_2m_max": [high + 10, high],
                      "temperature_2m_min": [low + 10, low], "weathercode": [3, 3]},
        }

    try:
        post_common.DAY_OFFSET = 1
        post_common.ASTRO_OFFSET = 1
        post_common.pendulum = types.SimpleNamespace(
            timezone=lambda _tz: _FakeTZ(),
            today=lambda _tz=None: _FakeDate(),
            now=lambda _tz=None: _FakeDate(),
        )
        post_common.get_sunrise_sunset = lambda *_args, **_kwargs: ("04:08", "21:33")
        post_common.get_weather = _weather
        post_common.day_night_stats = lambda *_args, **_kwargs: {}
        post_common.pick_tomorrow_header_metrics = lambda *_args, **_kwargs: (None, None, None, "→")
        post_common.storm_flags_for_tomorrow = lambda *_args, **_kwargs: {"warning": False}
        post_common.build_astro_section = lambda *_args, **_kwargs: "📻 <b>Астрособытия</b>"
        post_common.get_air = lambda *_args, **_kwargs: {}
        post_common.get_schumann_with_fallback = lambda: {}
        post_common._kld_visibility_for_post = lambda *_args, **_kwargs: (None, None)
        post_common._kld_quake_line_24h = lambda: None
        post_common.safe_tips = lambda _theme: []

        text = post_common.build_message_legacy_evening(
            "Калининградская область",
            "Морские города",
            [],
            "Другие города",
            [
                ("A", (1.0, 1.0)),
                ("B", (2.0, 2.0)),
                ("C", (3.0, 3.0)),
                ("D", (4.0, 4.0)),
            ],
            "Europe/Kaliningrad",
        )
    finally:
        post_common.DAY_OFFSET = original_day_offset
        post_common.ASTRO_OFFSET = original_astro_offset
        for name, value in originals.items():
            setattr(post_common, name, value)

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    warm_index = lines.index("🔥 <b>Тёплые города, °C (топ-3)</b>")
    cold_index = lines.index("❄️ <b>Холодные города, °C (топ-3)</b>")
    assert [line.split(":", 1)[0] for line in lines[warm_index + 1:warm_index + 4]] == ["• A", "• B", "• C"]
    assert [line.split(":", 1)[0] for line in lines[cold_index + 1:cold_index + 4]] == ["• D", "• B", "• C"]



def kld_numeric_wind_parser_keeps_average_and_gust_separate() -> None:
    text = "Погода: 🏙️ Калининград — 21/16 °C • 💨 1 м/с • порывы до 5 м/с."
    assert weather_text.extract_max_average_wind_ms(text) == 1
    assert weather_text.extract_max_gust_ms(text) == 5
    assert weather_text.extract_max_wind_ms(text) == 5

    ranged = "💨 Ветер: 3–5 м/с, порывы до 7 м/с"
    assert weather_text.extract_max_average_wind_ms(ranged) == 5
    assert weather_text.extract_max_gust_ms(ranged) == 7


def kld_evening_weak_wind_and_gust_are_not_promoted() -> None:
    source = _wind_gust_evening(1, 5)
    text = build_evening_format_v2("Калининградская область", source)
    low = text.lower()

    flags = format_v2._evening_flags(source.splitlines(), storm="")
    assert flags["wind"] is False
    assert flags["max_wind"] == 1
    assert flags["max_gust"] == 5
    assert "главный фактор — ветер и порывы" not in low
    assert "⚠️ нюанс: на побережье ощущение меняют порывы" not in low
    plan = next(line for line in text.splitlines() if line.startswith("✅ План завтра:"))
    assert "ветр" not in plan.lower()
    assert "порыв" not in plan.lower()



def kld_evening_high_score_wind_only_is_editorially_deduped() -> None:
    source = _wind_gust_evening(4, 10).replace(
        "✨ VayboMeter завтра: 6.0/10 — с оговорками; ветер у моря.",
        "✨ VayboMeter завтра: 8.5/10 — очень хороший день; ветер у моря.",
    ).replace(
        "\n#Калининград #погода #здоровье #море\n",
        "\n———\n#Калининград #погода #здоровье #море\n",
    )
    formatted = build_evening_format_v2("Калининградская область", source)
    final_text = _apply_format_v2_safe_postprocess(formatted, "", "", "evening")
    lines = [line.strip() for line in final_text.splitlines() if line.strip()]
    score_line = next(line for line in lines if line.startswith("✨ VayboMeter"))
    main_line = next(line for line in lines if line.startswith("🧭 Главное завтра:"))
    nuance_line = next(line for line in lines if line.startswith("⚠️ Нюанс:"))
    human_lines = [line for line in lines if line.startswith("💬 Настрой на завтра:")]
    plan_line = next(line for line in lines if line.startswith("✅ План завтра:"))

    assert "8.5/10" in score_line
    assert "ветер" not in score_line.lower() and "порыв" not in score_line.lower()
    assert main_line == "🧭 Главное завтра: хороший день для обычных дел и прогулок."
    assert "ветер" not in nuance_line.lower() and "порыв" not in nuance_line.lower()
    assert len(human_lines) == 1
    assert plan_line == "✅ План завтра: обычные дела и прогулки без специальных погодных ограничений."
    assert "4 м/с" in final_text
    assert "порывы до 10 м/с" in final_text
    editorial = [score_line, main_line, nuance_line, human_lines[0], plan_line]
    wind_mentions = [
        line for line in editorial
        if "ветер" in line.lower() or "порыв" in line.lower()
    ]
    assert len(wind_mentions) <= 1, editorial


def kld_evening_meaningful_gust_remains_actionable() -> None:
    source = _wind_gust_evening(2, 10)
    text = build_evening_format_v2("Калининградская область", source)
    flags = format_v2._evening_flags(source.splitlines(), storm="")
    assert flags["wind"] is True
    assert flags["storm"] is False
    assert "ветер" in text.lower() or "порыв" in text.lower()
    assert "защищён" in next(line for line in text.splitlines() if line.startswith("✅ План завтра:")).lower()



def _regional_spread_evening(kaliningrad_high: float, baltiysk_high: float) -> str:
    return (
        "<b>🌅 Калининградская область: погода на завтра (03.07.2026)</b>\n"
        "✨ VayboMeter завтра: 8.3/10 — хороший день для обычных дел.\n"
        f"Погода: 🏙️ Калининград — {kaliningrad_high:g}/16 °C • ясно • 💨 1 м/с.\n"
        "🌊 <b>Морские города</b>\n"
        f"Балтийск: {baltiysk_high:g}/15 °C • ясно • 💨 1 м/с\n"
        "🌡 <b>Тёплые города</b>\n"
        f"• Гвардейск: {kaliningrad_high:g}/14 °C • ясно\n"
        "#Калининград #погода #здоровье #море\n"
    )


def kld_evening_structural_headings_do_not_create_contrast() -> None:
    source = _regional_spread_evening(21.0, 21.0)
    flags = format_v2._evening_flags(source.splitlines(), storm="")
    text = build_evening_format_v2("Калининградская область", source)
    assert flags["contrast"] is False
    assert "заметен контраст" not in text
    assert "восток области может быть заметно" not in text
    assert "не усреднять область" not in text


def kld_evening_real_regional_spread_owns_only_scenario_role() -> None:
    source = _regional_spread_evening(21.0, 18.0)
    flags = format_v2._evening_flags(source.splitlines(), storm="")
    text = build_evening_format_v2("Калининградская область", source)
    assert flags["contrast"] is True
    assert "🧭 Главное завтра: заметен контраст побережья, Калининграда и востока области." in text
    assert "⚠️ Нюанс: восток области может быть заметно теплее/холоднее берега." not in text
    assert "✅ План завтра: обычные дела и прогулки без специальных погодных ограничений." in text
    assert text.lower().count("контраст") == 1


def kld_evening_calm_scenario_does_not_echo_score_reason() -> None:
    source = _regional_spread_evening(21.0, 21.0).replace(
        "✨ VayboMeter завтра: 8.3/10 — хороший день для обычных дел.",
        "✨ VayboMeter завтра: 8.3/10 — мягкий спокойный день.",
    )
    text = build_evening_format_v2("Калининградская область", source)
    assert "🧭 Главное завтра: мягкий спокойный день." not in text
    assert "🧭 Главное завтра: спокойный областной день без резких погодных акцентов." in text


def kld_moon_phase_emoji_mapping_preserves_waning_subphases() -> None:
    assert (
        format_v2._moon_line("🌙 🌘 Убывающий серп (24%) • ♌ Лев")
        == "🌘 Убывающий серп в ♌ Лев — 24% освещённости."
    )
    assert (
        format_v2._moon_line("🌙 🌖 Убывающая Луна (72%) • ♐ Стрелец")
        == "🌖 Убывающая Луна в ♐ Стрелец — 72% освещённости."
    )
    assert (
        format_v2._moon_line("🌙 🌗 Последняя четверть (50%) • ♋ Рак")
        == "🌗 Последняя четверть в ♋ Рак — 50% освещённости."
    )


def kld_missing_core_scoring_fails_closed() -> None:
    from unittest.mock import patch
    from post_safety import sanitize_post_text

    complete_row = "Погода: 🏙️ Калининград — 21/13 °C • облачно • 💨 4.0 м/с • 🔹 1014 гПа."
    incomplete_rows = (
        "Погода: 🏙️ Калининград — н/д • облачно • 💨 0 м/с.",
        "Погода: 🏙️ Калининград — 21/н/д °C • облачно • 💨 4 м/с.",
        "Погода: 🏙️ Калининград — 21/13 °C • облачно • 💨 н/д • порывы до 19 м/с.",
        "",
    )
    flags = {
        "EVENING_VAYBOMETER_SCORE": "1",
        "MORNING_VAYBOMETER_SCORE": "1",
        "FORMAT_V2_MAIN_NUANCE": "1",
        "FORMAT_V2_SCORE_CONCLUSION": "1",
        "FORMAT_V2_REASON_CONCLUSION": "1",
        "FORMAT_V2_POLISH": "1",
        "FORMAT_V2_WINDSPORT_POLISH": "1",
        "FORMAT_V2_ASTRO_CLEANUP": "1",
        "FORMAT_V2_COMPACT": "1",
    }
    warning = "⚠️ Штормовое предупреждение: порывы до 19 м/с; гроза до 80%."
    for enabled in ("0", "1"):
        with patch.dict(os.environ, flags | {"EVENING_VAYBOMETER_SCORE": enabled}):
            for row in incomplete_rows:
                for inherited in ("", "✨ VayboMeter завтра: 10.0/10 — отлично."):
                    source = NORMAL_EVENING.replace(complete_row, row).replace(
                        "✨ VayboMeter завтра: 8.1/10 — хороший день; берег свежее, восток теплее.",
                        inherited + "\n" + warning,
                    )
                    legacy = sanitize_post_text(source).text
                    built = build_evening_format_v2("Калининградская область", legacy)
                    final = sanitize_post_text(
                        _apply_format_v2_safe_postprocess(built, source, legacy, "evening")
                    ).text
                    for text in (built, final):
                        assert "/10" not in text, text
                        assert "Данные по Калининграду обновились не полностью" in text
                        assert "без специальных погодных ограничений" not in text
                        assert "по температуре спокойно" not in text
                        assert "порывы до 19 м/с" in text and "гроза до 80%" in text
                        assert "Балтийск: 17/12 °C" in text
                        assert "✅ План завтра: перед выходом проверьте" in text
                        assert text.splitlines()[-1] == "#Калининград #погода #здоровье #море"
                    assert safe_test_post._kld_evening_score_line(built) == ""
            unknown = "🏙 Калининград — н/д • 💨 0 м/с."
            assert safe_test_post._kld_evening_score_line(unknown) == ""
            stale = "✨ VayboMeter завтра: 10.0/10 — отлично.\n" + unknown
            assert "/10" not in safe_test_post._inject_evening_score(stale, "evening")
            calm = NORMAL_EVENING.replace(complete_row, unknown).replace(
                "✨ VayboMeter завтра: 8.1/10 — хороший день; берег свежее, восток теплее.", "",
            )
            built_calm = build_evening_format_v2("Калининградская область", calm)
            assert "спокойный областной день" not in built_calm
            assert "без специальных погодных ограничений" not in built_calm
            assert "/10" not in _apply_format_v2_safe_postprocess(built_calm, calm, calm, "evening")
            valid = "🏙 Калининград — 0/0 °C • 💨 0 м/с."
            assert safe_test_post._kld_core_weather_available(valid)
            assert "/10" in safe_test_post._kld_evening_score_line(valid)
            assert "8.1/10" in build_evening_format_v2("Калининградская область", NORMAL_EVENING)

    morning = (
        "<b>🌅 Калининградская область: погода на сегодня (20.06.2026)</b>\n"
        "✨ VayboMeter: 10.0/10 — отлично.\n"
        "Погода: 🏙️ Калининград — н/д • морось • 💨 6 м/с.\n"
        + warning + "\n#Калининград #погода #здоровье #сегодня #море"
    )
    with patch.dict(os.environ, flags):
        built = format_v2.build_morning_format_v2("Калининградская область", morning)
        final = _apply_format_v2_safe_postprocess(built, morning, morning, "morning")
        for text in (built, final):
            assert "/10" not in text
            assert "💨 6 м/с" in text and "морось" in text
            assert warning in text
            assert "✅ План: перед выходом проверьте" in text


def kld_missing_core_plan_does_not_change_normal_day_final_text() -> None:
    from unittest.mock import patch
    from post_safety import sanitize_post_text

    flags = {
        "EVENING_VAYBOMETER_SCORE": "1",
        "FORMAT_V2_MAIN_NUANCE": "1",
        "FORMAT_V2_SCORE_CONCLUSION": "1",
        "FORMAT_V2_REASON_CONCLUSION": "1",
        "FORMAT_V2_POLISH": "1",
        "FORMAT_V2_WINDSPORT_POLISH": "1",
        "FORMAT_V2_ASTRO_CLEANUP": "1",
        "FORMAT_V2_COMPACT": "1",
    }
    with patch.dict(os.environ, flags):
        for source in (NORMAL_EVENING, RAIN_EVENING, STORM_REAL_EVENING, MODERATE_SURF_EVENING):
            legacy = sanitize_post_text(source).text
            built = build_evening_format_v2("Калининградская область", legacy)
            assert "✅ План завтра:" in built
            final = _apply_format_v2_safe_postprocess(built, source, legacy, "evening")
            # The astro cleanup is unchanged for complete data: no ordinary plan is
            # restored. Only a dedicated severe-weather plan may be (re)inserted.
            severe_plan = getattr(format_v2, "_KLD_SEVERE_PLAN", None)
            plans = [line for line in final.splitlines() if line.startswith("✅ План завтра:")]
            assert all(line == severe_plan for line in plans), final
            assert format_v2._KLD_MISSING_EVENING_PLAN not in final


def main() -> None:
    checks = (
        kld_missing_core_scoring_fails_closed,
        kld_missing_core_plan_does_not_change_normal_day_final_text,
        kld_evening_normal_no_generic_confidence,
        kld_evening_normal_no_sea_correction,
        kld_evening_no_old_conclusion_or_recommendations,
        kld_evening_has_one_final_plan,
        kld_evening_preserves_city_and_marine_lines,
        kld_evening_preserves_compact_astro,
        kld_moon_phase_emoji_mapping_preserves_waning_subphases,
        kld_evening_sunrise_only_format_is_preserved,
        kld_evening_production_uses_tomorrow_sunrise,
        kld_morning_source_contract_keeps_today_sunset,
        kld_evening_preserves_quake_line,
        kld_evening_uncertain_has_short_confidence_line,
        kld_evening_warm_uncertain_confidence_is_not_high,
        kld_evening_sup_guidance_is_common_block,
        kld_evening_title_is_compact,
        kld_evening_heat_gust_polish,
        kld_evening_storm_sport_voc_and_background_polish,
        kld_p0b_structured_warning_preserved,
        kld_p0b_wmo_warning_without_hourly_alert,
        kld_evening_moderate_surf_keeps_cautious_positive,
        kld_r2_oct16_marine_timeout_and_removed_sup_stay_neutral,
        kld_r2_oct17_wave_14_16_missing_wind_removed_surf_kite_stay_neutral,
        kld_r2_independent_storm_or_sup_stop_stays_stop,
        kld_r23_alias_and_stop_wording_are_preserved,
        kld_r23_independent_storm_sources_and_empty_sport_gate,
        kld_r24_storm_preserves_explicit_wind_sport_stops,
        kld_evening_generic_warning_is_not_storm,
        kld_evening_rain_warning_is_not_storm,
        kld_evening_safe_postprocess_does_not_promote_wind_nuance_to_storm,
        kld_has_confirmed_storm_word_ignores_negation_from_a_different_line,
        kld_has_confirmed_storm_word_all_lines_negated_is_false,
        kld_has_confirmed_storm_word_confirmed_line_order_independent,
        kld_storm_negation_handles_modifiers_and_clauses,
        kld_storm_uncertainty_is_not_confirmation,
        kld_storm_cancellation_is_scoped_to_the_warning,
        kld_first_line_contains_is_clause_aware_morning_and_evening,
        kld_storm_gust_ms_override_is_consistent_across_layers,
        kld_storm_gust_uses_gust_not_average_wind_across_all_layers,
        kld_storm_gust_threshold_override_uses_gust_across_all_layers,
        kld_evening_low_gust_hedged_storm_word_is_not_storm,
        kld_evening_gust14_below_threshold_is_not_storm_but_has_wind_nuance,
        kld_evening_astro_warning_does_not_trigger_image_storm,
        kld_evening_gust19_without_storm_word_is_storm,
        kld_evening_fully_populated_astro_preserves_voc,
        kld_evening_safe_postprocess_preserves_storm_astro,
        kld_evening_safe_postprocess_keeps_hashtags_final_and_dedupes_nuance,
        kld_evening_score_injection_survives_hashtag_finalizer,
        kld_evening_injected_score_accounts_for_daytime_extreme_heat_without_uv,
        kld_evening_astro_weather_words_do_not_change_factual_decision,
        kld_astro_cleanup_drops_long_synthetic_ellipsis_line,
        kld_evening_score_accounts_for_daytime_heat_from_30_c,
        kld_evening_score_preserves_moderate_non_heat_contract,
        kld_numeric_wind_parser_keeps_average_and_gust_separate,
        kld_evening_weak_wind_and_gust_are_not_promoted,
        kld_evening_high_score_wind_only_is_editorially_deduped,
        kld_evening_meaningful_gust_remains_actionable,
        kld_evening_structural_headings_do_not_create_contrast,
        kld_evening_real_regional_spread_owns_only_scenario_role,
        kld_evening_calm_scenario_does_not_echo_score_reason,
        kld_evening_production_ranks_daily_minima_by_tmin,
    )
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"OK: {len(checks)} KLD evening FORMAT_V2 checks passed")
    # E1-R1 editorial regressions run inside this canonical CI step (workflow YAML unchanged).
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_e1_editorial_kld

    test_e1_editorial_kld.main()
    import test_kld_storm_marine_r1

    test_kld_storm_marine_r1.main()
    import test_kld_storm_marine_r2

    test_kld_storm_marine_r2.main()


if __name__ == "__main__":
    main()

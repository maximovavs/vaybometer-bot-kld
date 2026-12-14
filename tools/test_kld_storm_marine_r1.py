#!/usr/bin/env python3
"""KLD R1: source-bound morning warnings and legacy marine fail-closed."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import format_v2
import post_common
import safe_test_post
from post_safety import sanitize_post_text

MORNING = """<b>🌅 Калининградская область: погода на сегодня (08.12.2026)</b>
Погода: 🏙️ Калининград — 6/2 °C • 🌧 дождь • 💨 7.1 м/с (ССЗ) • порывы — 15 • 🔹 1010 гПа ↓.
🌫 Видимость: утром местами снижена; местами около 3140 м; на дорогах и у побережья обзор короче обычного.
{warning}
📻 <b>Астрособытия</b>
🌙 🌑 Новолуние (1%)
{astro}
🧲 Космопогода: Кр 1.7
🔎 Итого: воздух 🟢 • {storm} • Кр 1.7
✅ Сегодня: сверить прогноз.
#Калининград #погода #сегодня
"""


def _morning(source: str) -> tuple[str, str]:
    legacy = sanitize_post_text(source).text
    built = format_v2.build_morning_format_v2("Калининградская область", legacy)
    polished = safe_test_post._apply_format_v2_safe_postprocess(built, source, legacy, "morning")
    final = safe_test_post._finalize_kld_morning_safe_text(
        sanitize_post_text(polished).text, source, legacy, "morning"
    )
    return built, final


def morning_warning_keeps_all_reasons_and_visibility() -> None:
    raw = "⚠️ Штормовое предупреждение: ветер: порывы до 24 м/с; дождь до 10 мм/ч; гроза до 80%"
    expected = "⚠️ Штормовое предупреждение: порывы до 24 м/с; дождь до 10 мм/ч; гроза до 80%."
    source = MORNING.format(warning=raw, astro="", storm="шторм")
    for result in _morning(source):
        assert result.count(expected) == 1, result
        assert result.count("Штормовое предупреждение:") == 1, result
        assert "3140 м" in result, result


def morning_lower_tier_is_not_an_official_or_higher_alert() -> None:
    source = MORNING.format(warning="", astro="", storm="шторм")
    expected = "⚠️ По прогнозу: штормовые условия; на побережье и открытых участках нужна осторожность."
    for result in _morning(source):
        assert result.count(expected) == 1, result
        assert "Штормовое предупреждение:" not in result, result
    for result in _morning(MORNING.format(warning="", astro="", storm="без шторма")):
        assert expected not in result, result
    fake_astro = "⚠️ Штормовое предупреждение: гроза"
    for result in _morning(MORNING.format(warning="", astro=fake_astro, storm="без шторма")):
        assert expected not in result, result
        assert "Штормовое предупреждение:" not in result, result


def stop_survives_without_marine_measurements() -> None:
    source = """<b>🌅 Калининградская область: погода на завтра (09.12.2026)</b>
🏙️ Калининград: дн/ночь 6/2 °C • облачно • 💨 4 м/с (ССЗ) • порывы до 6 м/с
———
🌊 <b>Морские города</b>
🪁 Кайт: опасно
———
#Калининград #погода #море"""
    result = format_v2.build_evening_format_v2("Калининградская область", source)
    assert "Кайт: выход не рекомендован" in result, result
    assert "Винг: выход не рекомендован" not in result, result
    assert "Винд: выход не рекомендован" not in result, result


class _Stamp:
    def __init__(self, value: datetime):
        self.value = value

    def add(self, *, days: int = 0):
        return _Stamp(self.value + timedelta(days=days))

    def date(self):
        return self.value.date()

    def in_tz(self, tz):
        return _Stamp(self.value.astimezone(ZoneInfo(tz.name)))

    def __sub__(self, other):
        return self.value - other.value


TZ = SimpleNamespace(name="Europe/Kaliningrad")
LOCAL = ZoneInfo(TZ.name)


def _parse_legacy(raw: str):
    value = datetime.fromisoformat(raw)
    return _Stamp(value if value.tzinfo else value.replace(tzinfo=timezone.utc))


CLOCK = SimpleNamespace(
    now=lambda *_: _Stamp(datetime(2026, 12, 8, 15, tzinfo=LOCAL)),
    parse=_parse_legacy,
    datetime=lambda y, m, d, h, minute, tz: _Stamp(datetime(y, m, d, h, minute, tzinfo=ZoneInfo(tz.name))),
)


def wave_slot_is_exact_local_and_preserves_indices() -> None:
    cases = (
        ([None, "2026-12-09T12:00", "2026-12-09T14:00"], (0.4, 5.0)),
        (["2026-12-09T11:00", "2026-12-09T13:00"], (None, None)),
        (["2026-12-09T12:00", "2026-12-09T10:00+00:00"], (None, None)),
        (["2026-12-08T12:00", "2026-12-09T10:00Z"], (0.4, 5.0)),
    )
    for times, expected in cases:
        payload = {"hourly": {"time": times, "wave_height": [9.0, 0.4, 1.8][:len(times)], "wave_period": [9.0, 5.0, 6.0][:len(times)]}}
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)
        with patch.object(post_common, "pendulum", CLOCK), patch.object(
            post_common, "requests", SimpleNamespace(get=lambda *_a, **_kw: response)
        ):
            assert post_common._fetch_wave_for_tomorrow(54.65, 20.05, TZ) == expected, times


def legacy_never_authorizes_unverified_spot_window() -> None:
    # Old code authorizes SUP with no wave, kite with no gust/wave,
    # and surf with no wind; even a complete point sample is not a window.
    for wind, wave in ((3.0, None), (8.0, None), (None, 1.2), (3.0, 0.3)):
        with patch.multiple(
            post_common, pendulum=CLOCK, get_weather=lambda *_: {},
            pick_tomorrow_header_metrics=lambda *_: (wind, 270, None, "→"),
            _fetch_wave_for_tomorrow=lambda *_: (wave, None),
        ):
            line = post_common._water_highlights("Baltiysk", 54.65, 20.05, TZ, 15.0)
        assert line and "рекомендаций к выходу нет" in line, (wind, wave, line)
        assert "Отлично" not in line, line


def main() -> None:
    checks = (
        morning_warning_keeps_all_reasons_and_visibility,
        morning_lower_tier_is_not_an_official_or_higher_alert,
        stop_survives_without_marine_measurements,
        wave_slot_is_exact_local_and_preserves_indices,
        legacy_never_authorizes_unverified_spot_window,
    )
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"OK: {len(checks)} KLD storm/marine R1 checks passed")


if __name__ == "__main__":
    main()

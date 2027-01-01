#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Focused checks for the monthly lunar calendar Telegram renderer."""
from __future__ import annotations

import os
import re
import sys
import types
from collections import OrderedDict
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("CHANNEL_ID", "1")
os.environ.setdefault("TELEGRAM_TOKEN_KLG", "test-token")
os.environ.setdefault("CHANNEL_ID_KLG", "1")

telegram_stub = types.ModuleType("telegram")
telegram_stub.Bot = object
telegram_stub.constants = types.SimpleNamespace(ParseMode=types.SimpleNamespace(HTML="HTML"))
sys.modules.setdefault("telegram", telegram_stub)

import pendulum  # noqa: E402
from send_monthly_calendar import TZ, _phase_kind, build_message, load_calendar  # noqa: E402


def _day(day: int, phase_name: str, phase: str, sign: str) -> dict:
    return {
        "phase_name": phase_name,
        "phase": phase,
        "sign": sign,
        "long_desc": "Очень длинное повторяющееся описание фазы, которое не должно раздувать мобильный пост.",
    }


def _fixture_days() -> OrderedDict[str, dict]:
    signs = ["Козерог", "Водолей", "Рыбы", "Овен", "Телец", "Близнецы", "Рак", "Лев", "Дева"]
    days: OrderedDict[str, dict] = OrderedDict()
    for day in range(1, 26):
        if day <= 2:
            phase_name, phase = "Полнолуние", "🌕 Полнолуние"
        elif day <= 14:
            phase_name, phase = "Убывающая Луна", "🌖 Убывающая Луна"
        elif day <= 16:
            phase_name, phase = "Новолуние", "🌑 Новолуние"
        else:
            phase_name, phase = "Растущий серп", "🌒 Растущий серп"
        days[f"2026-07-{day:02d}"] = _day(day, phase_name, phase, signs[day % len(signs)])
    return days


def _fixture_cats() -> dict:
    return {
        "general": {
            "favorable": [17, 18, 19, 22],
            "unfavorable": [3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 16, 17, 18, 19, 20, 28, 29, 30, 31],
        },
        "haircut": {"favorable": [5, 12]},
        "shopping": {"favorable": [1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 16, 28, 29, 30, 31]},
        "health": {"favorable": [6, 14]},
        "travel": {"favorable": [8, 24]},
    }


def _dt(day: int, hour: int, minute: int):
    return pendulum.datetime(2026, 7, day, hour, minute, tz=TZ)


def _fixture_voc() -> list:
    return [
        (_dt(1, 19, 13), _dt(1, 21, 33)),
        (_dt(3, 16, 15), _dt(4, 8, 30)),
        (_dt(5, 9, 0), _dt(5, 10, 0)),
        (_dt(6, 9, 0), _dt(6, 10, 0)),
        (_dt(7, 9, 0), _dt(7, 10, 0)),
        (_dt(8, 9, 0), _dt(8, 10, 0)),
        (_dt(9, 9, 0), _dt(9, 10, 0)),
        (_dt(10, 9, 0), _dt(10, 10, 0)),
        (_dt(11, 4, 0), _dt(11, 4, 30)),
        (_dt(12, 23, 0), _dt(12, 23, 30)),
    ]


def _monthly_text() -> str:
    return build_message(_fixture_days(), _fixture_voc(), _fixture_cats())


def monthly_calendar_has_new_readable_structure() -> None:
    text = _monthly_text()
    assert text.startswith("🌙 Лунный календарь ИЮЛЯ 2026")
    for heading in (
        "🧭 Главный ритм месяца",
        "🌕 Ключевые точки",
        "✅ Лучшие дни месяца",
        "⚠️ Осторожнее",
        "⚫️ VoC — важные окна",
    ):
        assert heading in text
    assert "🔭 Главный ритм месяца" not in text
    rhythm = text.split("🧭 Главный ритм месяца", 1)[1].split("🌕 Ключевые точки", 1)[0]
    rhythm_lines = [line for line in rhythm.splitlines() if line.strip()]
    assert 3 <= len(rhythm_lines) <= 5
    assert "🌕 Полнолуние:" in text
    assert "🌑 Новолуние:" in text
    assert "🌓 Рост Луны:" in text
    assert "🌘 Убывание Луны:" in text


def monthly_calendar_keeps_useful_best_day_categories() -> None:
    text = _monthly_text()
    assert "• Общие дела: 17–19, 22" in text
    assert "• Стрижка: 5, 12" in text
    assert "• Покупки: 1, 3–12, 14, 16, 28–31" in text
    assert "• Здоровье: 6, 14" in text
    assert "• Путешествия: 8, 24" in text


def monthly_calendar_adds_final_hashtags() -> None:
    text = _monthly_text()
    final_line = [line for line in text.splitlines() if line.strip()][-1]
    assert final_line == "#Калининград #лунный_календарь #астропогода #июль"
    assert "#лунный_календарь" in text
    assert "#астропогода" in text


def monthly_calendar_compresses_long_day_lists() -> None:
    text = _monthly_text()
    assert "1, 3–12, 14, 16, 28–31" in text
    assert "• Не для резких стартов: 3–12, 14, 16, 20, 28–31" in text
    assert "• Дни с двойным фоном: 17–19" in text
    assert "3, 4, 5, 6, 7, 8, 9, 10, 11, 12" not in text


def monthly_calendar_explains_favorable_unfavorable_overlap() -> None:
    text = _monthly_text()
    assert "• Не для резких стартов: 3–12, 14, 16, 20, 28–31" in text
    assert "• Дни с двойным фоном: 17–19" in text
    assert "лучше для завершения, анализа и мягких решений, не для резких стартов" in text
    assert not re.search(r"Не для резких стартов: [^\n]*(17|18|19)", text)
    assert "❌ <b>Неблагоприятные:</b>" not in text


def monthly_calendar_limits_visible_voc_windows() -> None:
    text = _monthly_text()
    voc = text.split("⚫️ VoC — важные окна", 1)[1]
    visible_items = [line for line in voc.splitlines() if re.match(r"^\d{2}\.\d{2}", line)]
    assert len(visible_items) <= 8
    assert "01.07 19:13–21:33" in text
    assert "03.07 16:15–04.07 08:30" in text
    assert "Ещё 2 коротких VoC-окон — используем как паузы, не как запрет." in text
    assert "⚫️ VoC — время “без курса”: лучше завершать, отдыхать, не запускать важное с нуля." in text


def monthly_calendar_output_is_html_parseable() -> None:
    HTMLParser().feed(_monthly_text())


def monthly_calendar_accepts_load_calendar_output_shape() -> None:
    days = _fixture_days()
    first_key = next(iter(days))
    days[first_key]["favorable_days"] = _fixture_cats()
    obj = {
        "days": days,
        "month_voc": [
            {"start": "01.07 19:13", "end": "01.07 21:33"},
            {"start": "03.07 16:15", "end": "04.07 08:30"},
        ],
    }
    days_map, month_voc, cats = load_calendar(obj)
    text = build_message(days_map, month_voc, cats)
    assert "🌙 Лунный календарь ИЮЛЯ 2026" in text
    assert "✅ Лучшие дни месяца" in text
    assert "⚫️ VoC — важные окна" in text


def monthly_calendar_uses_artifact_year_not_runner_year() -> None:
    days = OrderedDict((f"2027-01-{i:02d}", _day(i, "Новолуние", "🌑 Новолуние", "Овен")) for i in range(1, 32))
    source = {"days": days, "month_voc": [
        {"start": "31.12 23:00", "end": "01.01 01:00"},
        {"start": "02.01 08:00", "end": "02.01 09:00"},
        {"start": "31.01 23:00", "end": "01.02 01:00"},
        {"start": "31.10 22:00", "end": "01.11 01:00"},
    ]}
    mapped, voc, cats = load_calendar(source)
    assert len(voc) == 3, voc
    assert all(start.year == 2027 and start.month == 1 for start, end in voc), voc
    assert voc[0][0] == pendulum.datetime(2027, 1, 1, 0, 0, tz=TZ)
    assert voc[0][1] == pendulum.datetime(2027, 1, 1, 1, 0, tz=TZ)
    assert voc[1][0] == pendulum.datetime(2027, 1, 2, 8, 0, tz=TZ)
    assert voc[-1][1].year == 2027 and voc[-1][1].month == 1
    assert build_message(mapped, voc, cats).splitlines()[-1].endswith("#январь")
    # Old/daily fallback format must use the same explicit artifact year.
    days["2027-01-01"]["void_of_course"] = {"start": "31.12 23:00", "end": "01.01 01:00"}
    assert load_calendar(days)[1] == [voc[0]]
    # Ambiguous spring-transition local timestamps must not produce reassuring output.
    from pendulum.tz.exceptions import TimezoneError
    bad = {"days": {"2027-03-28": {}}, "month_voc": [{"start":"28.03 03:30", "end":"28.03 05:00"}]}
    try:
        load_calendar(bad)
    except TimezoneError:
        pass
    else:
        raise AssertionError("nonexistent local DST time must fail closed")


def monthly_calendar_phase_direction_requires_directional_evidence() -> None:
    # The word «серп» alone does not distinguish waxing from waning.
    for name, phase, expected in (
        ("Убывающий серп", "🌘 Убывающий серп , Весы", "waning"),
        ("Убывающий серп", "", "waning"),
        ("", "🌘 серп", "waning"),
        ("Растущий серп", "🌒 Растущий серп Водолей", "waxing"),
        ("Растущий серп", "", "waxing"),
        ("", "🌒 серп", "waxing"),
        ("Серп", "серп", "other"),
        ("", "", "other"),
        ("Последняя четверть", "🌗 Последняя четверть", "waning"),
        ("Первая четверть", "🌓 Первая четверть", "waxing"),
        ("Убывающая Луна", "🌖 Убывающая Луна", "waning"),
        ("Растущая Луна", "🌔 Растущая Луна", "waxing"),
        ("Полнолуние", "🌕 Полнолуние", "full"),
        ("Новолуние", "🌑 Новолуние", "new"),
    ):
        assert _phase_kind({"phase_name": name, "phase": phase}) == expected, (name, phase, expected)


def monthly_calendar_january_waning_crescent_is_not_waxing() -> None:
    # Reproduction from natural January 2027 artifacts: both regions have
    # waning crescent on Jan 2–5; the KLD artifact also has it on Jan 1.
    days = OrderedDict()
    days["2027-01-01"] = _day(1, "Последняя четверть", "🌗 Последняя четверть Весы", "Весы")
    for i, sign in ((2, "Скорпион"), (3, "Скорпион"), (4, "Стрелец"), (5, "Стрелец")):
        days[f"2027-01-{i:02d}"] = _day(i, "Убывающий серп", f"🌘 Убывающий серп {sign}", sign)
    for i in range(6, 10):
        days[f"2027-01-{i:02d}"] = _day(i, "Новолуние", "🌑 Новолуние", "Козерог")
    days["2027-01-10"] = _day(10, "Растущий серп", "🌒 Растущий серп Водолей", "Водолей")
    for first_name, first_phase in (("Последняя четверть", "🌗 Последняя четверть Весы"),
                                     ("Убывающий серп", "🌘 Убывающий серп , Весы")):
        days["2027-01-01"] = _day(1, first_name, first_phase, "Весы")
        text = build_message(days, [], {})
        assert "01–05.01 — убывающая луна" in text, text
        assert "🌘 Убывание Луны: 01–05.01" in text, text
        assert "🌑 Новолуние: 06–09.01" in text, text
        assert "🌓 Рост Луны: 10.01" in text, text
        assert "02–05.01 — растущая луна" not in text
        assert "01–05.01 — растущая луна" not in text


def main() -> None:
    checks = (
        monthly_calendar_has_new_readable_structure,
        monthly_calendar_keeps_useful_best_day_categories,
        monthly_calendar_adds_final_hashtags,
        monthly_calendar_compresses_long_day_lists,
        monthly_calendar_explains_favorable_unfavorable_overlap,
        monthly_calendar_limits_visible_voc_windows,
        monthly_calendar_output_is_html_parseable,
        monthly_calendar_accepts_load_calendar_output_shape,
        monthly_calendar_uses_artifact_year_not_runner_year,
        monthly_calendar_phase_direction_requires_directional_evidence,
        monthly_calendar_january_waning_crescent_is_not_waxing,
    )
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"OK: {len(checks)} monthly lunar calendar checks passed")


if __name__ == "__main__":
    main()

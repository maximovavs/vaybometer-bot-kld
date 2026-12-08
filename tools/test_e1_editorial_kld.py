#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E1-R1 editorial regressions for Kaliningrad (offline, presentation-only).

Covers: unknown/missing signal is not published as calm; no wellbeing promises in the
voice banks; WARM_UV (UV alone) never implies warmth; voice wording keeps the image
pipeline's facts; daily/weekly hashtag taxonomy; weekly plan without time-of-day
windows or Kp/VoC scheduling advice. Run directly or via tools/test_format_v2_evening_kld.py.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "tools"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import editorial_voice as ev  # noqa: E402
import send_weekly_forecast as weekly  # noqa: E402

PROMISES = (
    "свободно", "комфорт", "хороший день", "не тяжёл", "без отдельного погодного ограничения",
    "не отменяет", "не обязательно", "спокойно", "не спорит с планами", "летн", "мягк",
)

MORNING_SEA = """<b>🌅 Калининградская область сегодня (20.06.2026)</b>
✨ VayboMeter: 8.1/10 — хорошо.
🏙 Калининград — 21/13 °C • облачно • 💨 4.0 м/с • давл. 1014 гПа.
🌊 <b>Морские города</b>
Балтийск: 21/16 °C • облачно • 💨 5 м/с • порывы до 7 м/с • 🌊 21°C • волна 0.4 м
Светлогорск: 18/13 °C • облачно • 🌊 6 м/с
#Калининград #погода #здоровье #сегодня #море"""


def _kvi():
    import kld_visual_fixture_image as kvi
    from kld_informative_cover import extract_kld_cover_facts

    def facts(text: str, mode: str) -> str:
        p = kvi.build_payload(text, "e1", post_type=mode)
        keep = {k: p[k] for k in ("diagnostic_prompt", "image_prompt", "style_name", "cache_key")}
        keep["metadata"] = p["metadata"]
        keep["cover"] = extract_kld_cover_facts(text, post_type=mode)
        return json.dumps(keep, sort_keys=True, ensure_ascii=False, default=str)

    return facts


def test_unknown_signal_is_not_calm() -> None:
    assert ev.KLD_VARIANTS["CALM"] == [] and ev.KLD_EVENING_VARIANTS["CALM"] == []
    for conditions in ({}, {"max_temp": 15.0}, {"max_temp": None, "uv": None, "gust": None}):
        assert ev._scenario(conditions) == "CALM"
        assert ev.build_morning_human_line("Калининград", "2026-06-20", conditions) == ""
        assert ev.build_evening_human_line("Калининград", "2026-06-20", conditions) == ""


def test_voice_banks_make_no_wellbeing_promises() -> None:
    for bank in (ev.KLD_VARIANTS, ev.KLD_EVENING_VARIANTS):
        for scenario, phrases in bank.items():
            assert len(phrases) == (0 if scenario == "CALM" else 3), scenario
            for phrase in phrases:
                for word in PROMISES:
                    assert word not in phrase.lower(), (scenario, phrase, word)
    for variant in ev.KLD_WEEKLY_VARIANTS + [ev.KLD_WEEKLY_INCOMPLETE]:
        assert not any(word in variant.lower() for word in PROMISES), variant
    assert ev.build_weekly_meaning("Калининград", date(2026, 7, 1), {}) == ev.KLD_WEEKLY_INCOMPLETE


def test_warm_uv_never_implies_warmth() -> None:
    # A cool day with high UV selects WARM_UV (UV is checked before WARM).
    conditions = {"uv": 7.0, "max_temp": 12.0}
    assert ev._scenario(conditions) == "WARM_UV"
    for bank in (ev.KLD_VARIANTS, ev.KLD_EVENING_VARIANTS):
        for phrase in bank["WARM_UV"]:
            low = phrase.lower()
            assert "уф" in low, phrase
            assert not any(w in low for w in ("тепл", "жар", "летн", "комфорт")), phrase
    for day in range(1, 15):
        line = ev.build_morning_human_line("Калининград", f"2026-06-{day:02d}", conditions)
        assert line.startswith("💬 По-человечески: ") and "тепл" not in line.lower()


def test_voice_lines_do_not_change_image_facts() -> None:
    facts = _kvi()
    lines = MORNING_SEA.splitlines()
    reference = facts(MORNING_SEA, "morning")
    for scenario in ("WARM_UV", "WARM", "RAIN_WINDOWS", "WINDY_BALTIC"):
        for phrase in ev.KLD_VARIANTS[scenario]:
            text = "\n".join(lines[:2] + ["💬 По-человечески: " + phrase] + lines[2:])
            assert facts(text, "morning") == reference, (scenario, phrase)


# E1-R1 closure (F1): the ten WARM_UV / WARM / RAIN_WINDOWS variants that pointed at other lines
# ("строки выше"); exact wording per (bank, scenario, index); bank sizes and order unchanged.
F1_VARIANTS = {
    ("morning", "WARM_UV", 0): "главный ориентир дня — высокий УФ, независимо от температуры.",
    ("morning", "WARM_UV", 1): "высокий УФ — это про солнце, а не про температуру.",
    ("morning", "WARM_UV", 2): "высокий УФ стоит учитывать при любой температуре.",
    ("morning", "WARM", 0): "по температуре день тёплый.",
    ("morning", "WARM", 2): "днём по прогнозу тепло.",
    ("morning", "RAIN_WINDOWS", 0): "погода может изменить маршрут прогулки; перед выходом стоит сверить свежий прогноз.",
    ("evening", "WARM_UV", 0): "завтра главный ориентир — высокий УФ, независимо от температуры.",
    ("evening", "WARM_UV", 1): "высокий УФ завтра — это про солнце, а не про температуру.",
    ("evening", "WARM_UV", 2): "при высоком УФ завтра пригодится защита от солнца при любой температуре.",
    ("evening", "WARM", 0): "завтра по температуре тепло.",
}
LOCATION_REFERENCE = ("выше", "ниже", "строк")


def _bank(mode: str) -> dict:
    return ev.KLD_VARIANTS if mode == "morning" else ev.KLD_EVENING_VARIANTS


def test_f1_all_affected_variants_name_only_their_signal() -> None:
    assert len(F1_VARIANTS) == 10
    for (mode, scenario, index), phrase in F1_VARIANTS.items():
        assert _bank(mode)[scenario][index] == phrase, (mode, scenario, index)
        low = phrase.lower().replace("ё", "е")
        assert not any(ref in low for ref in LOCATION_REFERENCE), phrase
        if scenario == "WARM_UV":   # confirmed signal: UV >= 6; temperature is never claimed
            assert "уф" in low and "тепл" not in low and "жар" not in low, phrase
        if scenario == "WARM":      # confirmed signal: t >= 20
            assert "тепл" in low and "уф" not in low, phrase
        if scenario == "RAIN_WINDOWS":  # confirmed signal: detected precipitation; no parser rain word
            assert "осадк" not in low and "дожд" not in low, phrase
    # No phrase in any bank refers to where other lines are; sizes unchanged.
    for mode in ("morning", "evening"):
        for scenario, phrases in _bank(mode).items():
            assert len(phrases) == (0 if scenario == "CALM" else 3), (mode, scenario)
            for phrase in phrases:
                assert not any(ref in phrase.lower() for ref in LOCATION_REFERENCE), (mode, scenario, phrase)


def test_f1_uv_only_and_partial_data() -> None:
    cases = (
        ({"uv": 7.0, "max_temp": 12.0}, "WARM_UV"),   # UV-only, cool day
        ({"uv": 7.0}, "WARM_UV"),                     # UV present, temperature missing
        ({"uv_high": True, "max_temp": None}, "WARM_UV"),
        ({"max_temp": 22.0}, "WARM"),                 # temperature present, UV missing
        ({"max_temp": 22.0, "uv": 3.0}, "WARM"),
        ({"rain": True}, "RAIN_WINDOWS"),             # precipitation only
        ({"rain": True, "uv": None, "max_temp": None}, "RAIN_WINDOWS"),
        ({"uv": None, "max_temp": None}, "CALM"),     # nothing confirmed -> no line
    )
    for conditions, scenario in cases:
        assert ev._scenario(conditions) == scenario, conditions
        for day in range(1, 15):
            for build in (ev.build_morning_human_line, ev.build_evening_human_line):
                line = build("Калининград", f"2026-06-{day:02d}", conditions)
                if scenario == "CALM":
                    assert line == "", (conditions, line)
                    continue
                low = line.lower().replace("ё", "е")
                assert line and not any(ref in low for ref in LOCATION_REFERENCE), (conditions, line)
                if scenario == "WARM_UV":
                    assert "тепл" not in low and "жар" not in low, (conditions, line)


def test_f1_legacy_fixture_publisher_path() -> None:
    import test_format_v2_morning_kld as M
    from format_v2 import build_format_v2
    from post_safety import sanitize_post_text
    import safe_test_post as safe

    raw = M.LEGACY_FIXTURE
    legacy = sanitize_post_text(raw)
    v2 = build_format_v2("Калининградская область", "morning", legacy.text)
    v2 = safe._apply_format_v2_safe_postprocess(v2, raw, legacy.text, "morning")
    text = safe._finalize_kld_morning_safe_text(sanitize_post_text(v2).text, raw, legacy.text, "morning")
    voice = [l for l in text.splitlines() if l.startswith("💬")]
    assert len(voice) == 1, voice
    assert not any(ref in voice[0].lower() for ref in LOCATION_REFERENCE), voice
    assert voice[0].split(": ", 1)[1] in ev.KLD_VARIANTS["WARM"], voice


def test_f1_evening_voice_does_not_change_image_facts() -> None:
    facts = _kvi()
    lines = MORNING_SEA.splitlines()
    reference = facts(MORNING_SEA, "evening")
    for scenario in ("WARM_UV", "WARM", "RAIN_WINDOWS"):
        for phrase in ev.KLD_EVENING_VARIANTS[scenario]:
            text = "\n".join(lines[:2] + ["💬 Настрой на завтра: " + phrase] + lines[2:])
            assert facts(text, "evening") == reference, (scenario, phrase)


def test_daily_hashtag_taxonomy() -> None:
    import safe_test_post as safe

    assert safe._kld_daily_hashtags(MORNING_SEA, "morning") == "#Калининград #Погода #Сегодня #Балтика"
    no_sea_temp = MORNING_SEA.replace(" • 🌊 21°C", "")
    assert safe._kld_daily_hashtags(no_sea_temp, "evening") == "#Калининград #Погода #Завтра"
    # A previous footer is never evidence; wind-only sea rows (🌊 6 м/с) are not a sea temperature.
    assert safe._kld_daily_hashtags("#Балтика #море\nСветлогорск: 18/13 °C • 🌊 6 м/с", "morning") == "#Калининград #Погода #Сегодня"
    out = safe._kld_apply_hashtag_taxonomy(MORNING_SEA + "\n#лишний #тег", "morning")
    tag_lines = [l for l in out.splitlines() if l.startswith("#")]
    assert tag_lines == ["#Калининград #Погода #Сегодня #Балтика"] and out.splitlines()[-1] == tag_lines[0]
    assert [l for l in out.splitlines() if not l.startswith("#")] == [l for l in MORNING_SEA.splitlines() if not l.startswith("#")]
    for deferred in ("#Дождь", "#Шторм", "#Туман", "#Гроза", "#Снег", "#Ветер"):
        assert deferred not in out
    main_src = (ROOT / "safe_test_post.py").read_text("utf-8")
    main_src = main_src[main_src.index("async def main("):]
    assert "final_text = _kld_apply_hashtag_taxonomy(final_text, mode)" in main_src
    # The footer does not change image facts.
    facts = _kvi()
    assert facts(MORNING_SEA, "morning") == facts(out, "morning")


def test_weekly_plan_and_unchanged_footer_guard() -> None:
    voc = ["⚫️ VoC: 01.07 20:13–22:33 — не перегружать расписание."]
    incomplete = weekly._plan_lines({}, False, True, voc)
    assert incomplete[0].startswith("• ориентироваться на ежедневные прогнозы")
    gusty = weekly._plan_lines({"gust_max": 12.0}, True, True, voc)
    calm = weekly._plan_lines({"gust_max": 5.0}, False, False, [])
    for lines in (incomplete, gusty, calm):
        joined = " ".join(lines).lower()
        assert "на утро" not in joined and "гибкое окно" not in joined, lines
        assert "перегруж" not in joined and "kp" not in joined and "voc" not in joined, lines
        assert lines[-1] == "• Балтику планировать по фактическому ветру и волне."
    assert "• оставлять буфер на дорогу и проверять ветер перед выходом;" in gusty
    assert "• оставлять буфер на дорогу и проверять ветер перед выходом;" not in calm
    # E1-R1 repair: KLD weekly hashtag taxonomy is deferred; the original footer and the
    # prepared-payload publication guard (_read_prepared: "HASHTAGS not in text") are unchanged.
    assert weekly.HASHTAGS == "#Калининград #вайбнедели #погода #Балтика #астропогода"
    assert not hasattr(weekly, "WEEKLY_REQUIRED_TAGS") and not hasattr(weekly, "_weekly_hashtags")
    guard_src = (ROOT / "send_weekly_forecast.py").read_text("utf-8")
    assert 'if HASHTAGS not in text or "SUP: безопасность по спотам и времени не подтверждена" not in text:' in guard_src


def main() -> None:
    checks = (
        test_unknown_signal_is_not_calm,
        test_voice_banks_make_no_wellbeing_promises,
        test_warm_uv_never_implies_warmth,
        test_voice_lines_do_not_change_image_facts,
        test_f1_all_affected_variants_name_only_their_signal,
        test_f1_uv_only_and_partial_data,
        test_f1_legacy_fixture_publisher_path,
        test_f1_evening_voice_does_not_change_image_facts,
        test_daily_hashtag_taxonomy,
        test_weekly_plan_and_unchanged_footer_guard,
    )
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"OK: {len(checks)} KLD E1-R1 editorial checks passed")


if __name__ == "__main__":
    main()

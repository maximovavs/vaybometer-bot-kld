import asyncio
from contextlib import ExitStack, redirect_stdout
from datetime import date, timedelta
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import patch

import send_weekly_forecast as weekly
import weekly_snapshot as snapshot
fixture = runpy.run_path(str(Path(__file__).with_name("test_weekly_marine_safety_r1.py")))
START, payload = fixture["START"], fixture["payload"]

GUST = "wind_gusts_10m_max"
WIND = "wind_speed_10m_max"


def build(p, start=START):
    return weekly._build_snapshot_candidate(start, p, [])


def previous():
    p = payload()
    p["daily_units"]["precipitation_probability_max"] = "%"
    start = START - timedelta(days=7)
    p["daily"]["time"] = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    return snapshot.finalize_snapshot(build(p, start), 123)


def wind_difference(current, old):
    return snapshot.derive_delta(current, old, region="kld").get("wind")


def test_current_wind_evidence():
    old = previous()
    good = payload()
    good["daily"][GUST] = [25.0] * 7
    assert wind_difference(build(good), old)["direction"] == "windier"
    for bad in (-1, "25", float("nan"), float("inf"), True, None, 10**400):
        for field in (GUST, WIND):
            p = payload()
            p["daily"][GUST] = [25.0] * 7
            p["daily"][field] = [bad] * 7
            result = build(p)
            assert result["thermal_midpoint_c"] == 4, (field, bad)
            assert result["max_gust_ms" if field == GUST else "max_wind_ms"] is None, (field, bad)
            assert "wind_evidence_contract" not in result
            assert wind_difference(result, old) is None


def test_units_dates_and_alignment():
    old = previous()
    for case in ("units", "missing_units", "normalized_units", "short", "long", "missing", "ambiguous_date"):
        p = payload()
        p["daily"][GUST] = [25.0] * 7
        if case == "units":
            p["daily_units"][GUST] = "km/h"
        if case == "missing_units":
            del p["daily_units"]
            del p["_weekly_meta"]["normalized_units"]
        if case == "normalized_units":
            p["_weekly_meta"]["normalized_units"]["wind_speed"] = "knots"
        if case == "short":
            p["daily"][GUST].pop()
        if case == "long":
            p["daily"][GUST].append(25)
        if case == "missing":
            del p["daily"][GUST]
        if case == "ambiguous_date":
            p["daily"]["time"][1] = p["daily"]["time"][0] + "T12:00"
            p["daily"][GUST][2:] = [8.0] * 5
        result = build(p)
        assert wind_difference(result, old) is None, case
        facts = weekly._weekly_safety_facts(p, START)
        assert not facts["hazards"], case
        if case == "ambiguous_date":
            assert result is None, case
        else:
            assert result["thermal_midpoint_c"] == 4 and result["max_gust_ms"] is None, case


def test_both_snapshot_sides_and_legacy():
    p = payload()
    p["daily"][GUST] = [25.0] * 7
    p["daily"]["temperature_2m_max"] = [10.0] * 7
    p["daily"]["temperature_2m_min"] = [6.0] * 7
    current = build(p)
    old = previous()
    for updates in (
        {"max_gust_ms": -1},
        {"max_gust_ms": "25"},
        {"max_gust_ms": float("inf")},
        {"max_wind_ms": float("nan")},
        {"max_wind_ms": None},
        {"max_wind_ms": True},
        {"windy_day_count": True},
        {"windy_day_count": 8},
        {"windy_day_count": 0, "max_gust_ms": 25},
        {"wind_evidence_contract": None},
        {"wind_evidence_contract": "unknown"},
    ):
        for now, then in ((dict(current, **updates), old), (current, dict(old, **updates))):
            d = snapshot.derive_delta(now, then, region="kld")
            assert "wind" not in d and d["temperature"]["direction"] == "warmer", updates
    old.pop("wind_evidence_contract", None)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"legacy.json"
        path.write_text(json.dumps(old))
        loaded = snapshot.load_snapshot_file(path, region="kld", expected_week_start=old["week_start"])
        assert loaded == old and "wind_evidence_contract" not in loaded
        assert wind_difference(current, loaded) is None


def test_full_entrypoint_frozen_payload():
    old = previous()
    with tempfile.TemporaryDirectory() as tmp:
        frozen = Path(tmp)/"prepared.json"
        history = Path(tmp)/"history.json"
        snapshot.write_snapshot_atomic(history, old)
        for case in ("negative", "numeric_string", "wrong_units", "partial", "valid", "missing_gust_with_valid_hazard"):
            p = payload(6 if case == "partial" else 7)
            p["daily"][GUST][0] = 25.0
            if case == "negative":
                p["daily"][GUST] = [-1.0] * 7
            if case == "numeric_string":
                p["daily"][GUST] = ["25"] * 7
            if case == "wrong_units":
                p["daily_units"][GUST] = "km/h"
                p["daily"][GUST] = [25.0] * 7
            if case == "missing_gust_with_valid_hazard":
                p["daily"][GUST][1] = None
            stdout = io.StringIO()
            with ExitStack() as stack:
                for name, result in {"_fetch_weather":p, "_fetch_air":{}, "_fetch_sea_temps":[],
                    "_fetch_kp":(None,"",None,"fixture"), "_load_lunar_calendar":{}}.items():
                    stack.enter_context(patch.object(weekly, name, return_value=result))
                stack.enter_context(patch.dict("os.environ", {"WEEKLY_PREVIOUS_SNAPSHOT":str(history)}))
                stack.enter_context(patch.object(sys,"argv",["weekly","--date",str(START),"--prepared-out",str(frozen)]))
                stack.enter_context(redirect_stdout(stdout))
                asyncio.run(weekly.main())
            text = stdout.getvalue()
            _, saved, candidate = weekly._read_prepared(frozen, START)
            assert saved + "\n" == text
            assert "SUP: безопасность по спотам и времени не подтверждена" in saved
            hazard = case in ("partial", "valid", "missing_gust_with_valid_hazard")
            assert ("штормовые порывы до 25 м/с" in saved) == hazard, case
            assert ("при опасных явлениях отложить прогулки и выходы на воду" in saved) == hazard, case
            assert ("Ветер: новая неделя" in saved) == (case == "valid"), case
            if case == "partial":
                assert candidate is None
            elif case != "valid":
                assert candidate["thermal_midpoint_c"] == 4 and candidate["max_gust_ms"] is None


# R3: complete dates and unverified units are different kinds of evidence.
# Exercise both actual CLI entrypoints with the publication boundary mocked;
# never send Telegram or fetch providers in a regression test.
def _r3_roundtrip(p):
    with tempfile.TemporaryDirectory() as tmp:
        frozen = Path(tmp) / "prepared.json"
        history = Path(tmp) / "history.json"
        snapshot.write_snapshot_atomic(history, previous())
        preview = io.StringIO()
        fetches = []

        def fetch_weather(start):
            fetches.append(start)
            return p

        with ExitStack() as stack:
            stack.enter_context(patch.dict("os.environ", {"GITHUB_RUN_ID":"weekly-r3-fixture",
                "WEEKLY_PREVIOUS_SNAPSHOT":str(history)}))
            stack.enter_context(patch.object(weekly, "_fetch_weather", side_effect=fetch_weather))
            for name, result in {"_fetch_air":{}, "_fetch_sea_temps":[],
                "_fetch_kp":(None,"",None,"fixture"), "_load_lunar_calendar":{},
                "_load_astro_events":[]}.items():
                stack.enter_context(patch.object(weekly, name, return_value=result))
            with patch.object(sys, "argv", ["weekly", "--date", str(START),
                    "--prepared-out", str(frozen)]), redirect_stdout(preview):
                asyncio.run(weekly.main())
            assert fetches == [START]
            original = frozen.read_bytes()
            start, saved, candidate = weekly._read_prepared(frozen, START)
            assert start == START and preview.getvalue() == saved + "\n"
            deliveries = []

            async def fake_send(text, chat_id, week_start, **kwargs):
                deliveries.append((text, chat_id, week_start, kwargs["snapshot_candidate"]))
                return 42

            with ExitStack() as consumer:
                for name in ("_fetch_weather", "_fetch_air", "_fetch_sea_temps", "_fetch_kp", "_load_lunar_calendar"):
                    consumer.enter_context(patch.object(weekly, name, side_effect=AssertionError("consumer refetch")))
                consumer.enter_context(patch.object(weekly, "_send", side_effect=fake_send))
                for destination in ("fixture-test", "fixture-production"):
                    output = io.StringIO()
                    with patch.object(sys, "argv", ["weekly", "--date", str(START),
                            "--prepared-in", str(frozen), "--send", "--chat-id", destination]), redirect_stdout(output):
                        asyncio.run(weekly.main())
                    assert output.getvalue() == preview.getvalue()
            assert deliveries == [(saved, dest, START, candidate) for dest in ("fixture-test", "fixture-production")]
            assert frozen.read_bytes() == original
            assert fetches == [START]
        return saved, candidate


def _r3_payload(hazard=True, days=7):
    p = payload(days)
    p["daily"]["temperature_2m_max"] = [10.0] * days
    p["daily"]["temperature_2m_min"] = [6.0] * days
    p["daily"]["precipitation_sum"] = [2.0] * days
    if hazard:
        p["daily"][GUST][0] = 25.0
        p["daily"]["weathercode"][1] = 95
    return p


def _r3_check_degraded(p, *, hazard, wind_valid, precipitation_valid):
    text, candidate = _r3_roundtrip(p)
    assert candidate is not None and candidate["weather_coverage_complete"] is True
    assert candidate["weather_coverage_days"] == 7
    assert candidate["thermal_midpoint_c"] == 8.0
    assert "Температура: новый недельный прогноз заметно теплее." in text
    assert "В прогнозе есть все 7 дат, но единицы отдельных погодных показателей не подтверждены." in text
    assert "Полный прогноз на все 7 дней пока" not in text
    assert ("гроза" in text.split("🌿 Смысл недели")[0] or "гроза" in text.split("🌦 Погода")[1].split("🌊 Балтика")[0]) == hazard
    assert ("при опасных явлениях отложить прогулки и выходы на воду" in text) == hazard
    assert ("штормовые порывы до 25 м/с" in text) == (hazard and wind_valid)
    assert ("Ветер: новая неделя" in text) == (hazard and wind_valid)
    assert (candidate.get("wind_evidence_contract") == snapshot.WIND_EVIDENCE_CONTRACT) == wind_valid
    assert candidate["max_gust_ms"] == ((25.0 if hazard else 8.0) if wind_valid else None)
    assert candidate["max_wind_ms"] == (5.0 if wind_valid else None)
    assert candidate["precipitation_sum_mm"] == (14.0 if precipitation_valid else None)
    for label in ("SUP", "Кайт/винг/винд", "Серф"):
        assert f"{label}: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать." in text
    assert "только опытным" not in text and "спокойная северная неделя" not in text
    assert "Штормовое предупреждение:" not in text


def test_r3_wrong_normalized_wind_units():
    for hazard in (True, False):
        p = _r3_payload(hazard)
        p["_weekly_meta"]["normalized_units"]["wind_speed"] = "km/h"
        _r3_check_degraded(p, hazard=hazard, wind_valid=False, precipitation_valid=True)


def test_r3_missing_normalized_units():
    for hazard in (True, False):
        for explicit in (True, False):
            p = _r3_payload(hazard)
            del p["_weekly_meta"]["normalized_units"]
            if not explicit:
                del p["daily_units"]
            _r3_check_degraded(p, hazard=hazard, wind_valid=explicit, precipitation_valid=False)


def test_r3_wrong_normalized_precipitation_units():
    for hazard in (True, False):
        p = _r3_payload(hazard)
        p["_weekly_meta"]["normalized_units"]["precipitation"] = "inch"
        _r3_check_degraded(p, hazard=hazard, wind_valid=True, precipitation_valid=False)


def test_r3_calendar_incomplete_and_valid_controls():
    p = _r3_payload()
    text, candidate = _r3_roundtrip(p)
    assert candidate["thermal_midpoint_c"] == 8.0 and candidate["precipitation_sum_mm"] == 14.0
    assert candidate["wind_evidence_contract"] == snapshot.WIND_EVIDENCE_CONTRACT
    assert "штормовые порывы до 25 м/с" in text and "гроза" in text
    assert "В прогнозе есть все 7 дат, но" not in text
    for bad_units in (False, True):
        p = _r3_payload(days=6)
        if bad_units:
            del p["_weekly_meta"]["normalized_units"]
        text, candidate = _r3_roundtrip(p)
        assert candidate is None and "Полный прогноз на все 7 дней пока не собран" in text
        assert "гроза" in text and "при опасных явлениях отложить" in text
        assert "В прогнозе есть все 7 дат, но" not in text
    p = _r3_payload()
    p["_weekly_meta"]["weather_code_system"] = "openweather"
    text, candidate = _r3_roundtrip(p)
    assert candidate is None and "Полный прогноз на все 7 дней пока не собран" in text
    assert "гроза" not in text and "В прогнозе есть все 7 дат, но" not in text


# R4: every section of the *same* frozen publication follows the evidence
# contract. Reuse the real CLI preview + two mocked delivery paths from R3.
def _r4_sections(text):
    sections = {}
    current = None
    headings = ("✨ Главный фон недели", "🌿 Смысл недели", "🌦 Погода", "🌊 Балтика",
        "🏄 Вода и спорт", "🏭 Воздух сейчас", "🧲 Космопогода сейчас",
        "🌙 Луна и астроритм (интерпретация)", "↔️ К прошлому недельному прогнозу",
        "✅ Как прожить неделю")
    for line in text.splitlines():
        if line in headings:
            assert line not in sections
            current = line
            sections[current] = []
        elif current and line.strip() and line != weekly.HASHTAGS:
            sections[current].append(line)
    return {key: "\n".join(value) for key, value in sections.items()}


def _r4_check(p, *, state, hazards=(), wind_valid=True, precipitation_valid=True, temperature_valid=True):
    text, candidate = _r3_roundtrip(p)
    parts = _r4_sections(text)
    headline = parts["✨ Главный фон недели"]
    meaning = parts["🌿 Смысл недели"]
    weather = parts["🌦 Погода"]
    marine = parts["🏄 Вода и спорт"]
    plan = parts["✅ Как прожить неделю"]
    delta = parts.get("↔️ К прошлому недельному прогнозу", "")
    assert text.splitlines()[-1] == weekly.HASHTAGS
    incomplete = state == "incomplete"
    assert (candidate is None) == incomplete
    assert ("полный недельный прогноз пока не собран" in meaning.casefold()) == incomplete, meaning
    assert ("полный недельный прогноз пока не собран" in plan.casefold()) == incomplete, plan
    assert ("Полный прогноз на все 7 дней пока не собран" in weather) == incomplete, weather
    if state == "partial":
        assert "все 7 дат" in meaning and "только по подтверждённым показателям" in meaning, meaning
        assert "неподтверждённые показатели" in plan, plan
        assert "не подтвержден" in headline.casefold().replace("ё", "е"), headline
        assert "не подтвержден" in weather.casefold().replace("ё", "е"), weather
        assert "спокойная" not in headline.casefold()
        assert "полный прогноз на все 7 дней пока" not in text.casefold()
    if incomplete:
        assert not delta
    else:
        assert candidate["weather_coverage_complete"] is True and candidate["weather_coverage_days"] == 7
        assert candidate["thermal_midpoint_c"] == (8.0 if temperature_valid else None)
        assert ("Температура: новый недельный прогноз заметно теплее." in delta) == temperature_valid
        assert (candidate.get("wind_evidence_contract") == snapshot.WIND_EVIDENCE_CONTRACT) == wind_valid
        assert (candidate["precipitation_sum_mm"] == 14.0) == precipitation_valid
        if not wind_valid:
            assert "Ветер:" not in delta
        else:
            assert ("Ветер:" in delta) == ("штормовые порывы до 25 м/с" in hazards)
    assert ("при опасных явлениях отложить прогулки и выходы на воду" in plan) == bool(hazards)
    if hazards:
        assert hazards[0] in headline
    for signal in ("штормовые порывы до 25 м/с", "гроза"):
        assert (signal in weather) == (signal in hazards), weather
    for label in ("SUP", "Кайт/винг/винд", "Серф"):
        assert f"{label}: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать." in marine
    assert "только опытным" not in text and "достаточно короткой" not in text
    assert "Штормовое предупреждение:" not in text
    return text, candidate


def test_r4_wrong_normalized_wind_units_calm():
    p = _r3_payload(False)
    p["_weekly_meta"]["normalized_units"]["wind_speed"] = "km/h"
    _r4_check(p, state="partial", wind_valid=False)


def test_r4_missing_normalized_units_calm():
    for explicit in (True, False):
        p = _r3_payload(False)
        del p["_weekly_meta"]["normalized_units"]
        if not explicit:
            del p["daily_units"]
        _r4_check(p, state="partial", wind_valid=explicit, precipitation_valid=False)


def test_r4_wrong_normalized_precipitation_units_calm():
    p = _r3_payload(False)
    p["_weekly_meta"]["normalized_units"]["precipitation"] = "inch"
    _r4_check(p, state="partial", precipitation_valid=False)


def test_r4_partial_with_confirmed_hazard():
    p = _r3_payload(True)
    p["_weekly_meta"]["normalized_units"]["wind_speed"] = "km/h"
    _r4_check(p, state="partial", wind_valid=False, hazards=("гроза",))
    p = _r3_payload(True)
    p["_weekly_meta"]["normalized_units"]["precipitation"] = "inch"
    _r4_check(p, state="partial", precipitation_valid=False,
              hazards=("штормовые порывы до 25 м/с", "гроза"))


def test_r4_missing_gust_field():
    for hazard in (False, True):
        p = _r3_payload(hazard)
        p["daily"][GUST][3] = None
        _r4_check(p, state="partial", wind_valid=False,
                  hazards=("штормовые порывы до 25 м/с", "гроза") if hazard else ())


def test_r4_calendar_incomplete_control():
    for hazard in (False, True):
        p = _r3_payload(hazard, days=6)
        _r4_check(p, state="incomplete", hazards=("штормовые порывы до 25 м/с", "гроза") if hazard else ())


def test_r4_complete_control():
    for hazard in (False, True):
        _r4_check(_r3_payload(hazard), state="complete",
                  hazards=("штормовые порывы до 25 м/с", "гроза") if hazard else ())


def test_r4_missing_temperature_field():
    p = _r3_payload(False)
    p["daily"]["temperature_2m_max"][2] = None
    _r4_check(p, state="partial", temperature_valid=False)



def test_r4_cover_projection():
    # Exercise actual unchanged renderers, including the autumn photo branch.
    # Synthetic local JPEGs isolate projection from production asset quality;
    # the canonical weekly photo suite separately tests the real atlas.
    from PIL import Image, ImageDraw
    import weekly_cover as cover
    import weekly_photo_cover as photo

    start = date(2026, 10, 26)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        assets = root / "assets/weekly/kld"
        assets.mkdir(parents=True)
        for name in set(photo.ASSETS["kld"].values()):
            Image.new("RGB", (1080, 1350), (65, 85, 100)).save(assets / name)
        with patch.dict(_r3_roundtrip.__globals__, {"START": start}), \
             patch.dict(payload.__globals__, {"START": start}), \
             patch.object(photo, "__file__", str(root / "weekly_photo_cover.py")):
            for mode in ("wind_units", "precip_units", "incomplete"):
                for hazard in (False, True):
                    p = _r3_payload(hazard, days=6 if mode == "incomplete" else 7)
                    if mode == "wind_units":
                        p["_weekly_meta"]["normalized_units"]["wind_speed"] = "km/h"
                    elif mode == "precip_units":
                        p["_weekly_meta"]["normalized_units"]["precipitation"] = "inch"
                    text, _ = _r3_roundtrip(p)
                    expected_note = ("Полный прогноз на все 7 дней пока не собран." if mode == "incomplete"
                                     else "Часть погодных данных не подтверждена.")
                    for enabled in ("0", "1"):
                        path = root / f"{mode}-{hazard}-{enabled}.png"
                        with patch.dict("os.environ", {"WEEKLY_PHOTO_COVER_ENABLED": enabled}):
                            meta = cover.render_weekly_cover(text, start=start, output_path=path)
                        assert meta["main_fact"] in text and meta["weather_fact"] in text
                        with Image.open(path) as image:
                            assert image.size == (1080, 1350)
                            image.verify()
                        if meta["renderer_version"] == photo.PHOTO_RENDERER_VERSION:
                            assert enabled == "1" and not hazard
                            assert meta["variant"] == "neutral" and meta["temperature_label"] == "Уточняется"
                            assert photo._weather_summary(meta["weather_fact"], meta["main_fact"]) == "Прогноз на 7 дней\nуточняется"
                        else:
                            assert meta["renderer_version"] == cover.RENDERER_VERSION
                            assert enabled == "0" or hazard, meta
                            draw = ImageDraw.Draw(Image.new("RGB", (1080, 1350)))
                            font = cover._font(34, bold=True)
                            shown = " ".join(" ".join(cover._wrap(draw, meta[key], font, 815, 2))
                                             for key in ("main_fact", "weather_fact"))
                            assert expected_note in shown, shown
                            assert ("гроза" in shown) == hazard, shown
                            assert ("штормовые порывы до 25 м/с" in shown) == (hazard and mode != "wind_units"), shown


# R4.1 F1: missing independent data cannot erase validated sub-storm signals.
_F1_PROB = "precipitation_probability_max"
_F1_WIND_NOTE = "По прогнозу заметны порывы до 12 м/с."
_F1_RAIN_NOTE = "В прогнозе есть сигнал осадков."
_F1_CAUTION = "• оставлять буфер на дорогу и проверять ветер перед выходом;"


def _f1_payload():
    p = _r3_payload(False)
    p["daily"]["temperature_2m_max"][2] = None
    p["daily"][GUST] = [12.0] * 7
    p["daily"][_F1_PROB] = [60.0] * 7
    p["daily_units"][_F1_PROB] = "%"
    return p


def _f1_check(p, *, wind, rain, rain_count, hazard=False, gust_note=_F1_WIND_NOTE):
    text, candidate = _r3_roundtrip(p)
    sections = _r4_sections(text)
    weather = sections["🌦 Погода"]
    plan = sections["✅ Как прожить неделю"]
    assert weather.splitlines()[0] == "Часть погодных данных не подтверждена.", weather
    assert "только по подтверждённым показателям" in sections["🌿 Смысл недели"]
    assert "не собран" not in text
    assert (gust_note in weather) == wind, weather
    assert (_F1_RAIN_NOTE in weather) == rain, weather
    assert (_F1_CAUTION in plan) == (wind or rain or hazard), plan
    assert ("при опасных явлениях отложить" in plan) == hazard, plan
    if hazard:
        assert plan.splitlines()[0].startswith("• при опасных явлениях отложить"), plan
        assert "Балтику планировать" not in plan
    assert candidate is not None and candidate["rainy_day_count"] == rain_count, candidate
    assert ("Осадки:" in sections.get("↔️ К прошлому недельному прогнозу", "")) == (rain_count is not None and rain_count >= 2), text
    for label in ("SUP", "Кайт/винг/винд", "Серф"):
        assert f"{label}: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать." in text
    assert "только опытным" not in text
    return text, candidate


def test_f1_independent_signals_with_missing_temperature():
    text, cand = _f1_check(_f1_payload(), wind=True, rain=True, rain_count=7)
    assert cand["thermal_midpoint_c"] is None and cand["max_gust_ms"] == 12
    assert cand["wind_evidence_contract"] == snapshot.WIND_EVIDENCE_CONTRACT
    assert "Температура держится в диапазоне" not in text
    assert "Ветер: новая неделя" in text


def test_f1_field_and_unit_independence():
    p = _f1_payload()
    p["daily"][GUST][3] = None
    _, cand = _f1_check(p, wind=True, rain=True, rain_count=7)
    assert cand["max_gust_ms"] is None and "wind_evidence_contract" not in cand
    p = _f1_payload()
    p["_weekly_meta"]["normalized_units"]["wind_speed"] = "km/h"
    _f1_check(p, wind=False, rain=True, rain_count=7)
    p = _f1_payload()
    p["_weekly_meta"]["normalized_units"]["precipitation"] = "inch"
    _, cand = _f1_check(p, wind=True, rain=True, rain_count=7)
    assert cand["precipitation_sum_mm"] is None
    p = _f1_payload()
    del p["_weekly_meta"]["normalized_units"]
    _f1_check(p, wind=True, rain=True, rain_count=7)
    # Normalized percent alone is also valid, with no contradictory raw unit.
    p = _f1_payload()
    del p["daily_units"][_F1_PROB]
    p["_weekly_meta"]["normalized_units"]["precipitation_probability"] = "%"
    _f1_check(p, wind=True, rain=True, rain_count=7)


def test_f1_invalid_probability_and_units_do_not_create_rain_or_delta():
    for bad in ("60", True, -1, 101, float("nan"), float("inf"), 10**400):
        p = _f1_payload()
        p["daily"][GUST] = [8.0]*7
        p["daily"][_F1_PROB] = [bad]*7
        _f1_check(p, wind=False, rain=False, rain_count=None)
    for kind in ("raw", "normalized", "source", "missing"):
        p = _f1_payload()
        if kind == "raw":
            p["daily_units"][_F1_PROB] = "fraction"
        elif kind == "normalized":
            p["_weekly_meta"]["normalized_units"]["precipitation_probability"] = "fraction"
        elif kind == "source":
            p["_weekly_meta"]["source_daily_units"] = {_F1_PROB: "fraction"}
        else:
            del p["daily_units"][_F1_PROB]
        _f1_check(p, wind=True, rain=False, rain_count=None)
    # Bad amount or non-WMO code cannot independently create the existing rain signal.
    for bad_code in ("61", 61.5, True, 500, float("nan")):
        p = _f1_payload()
        p["daily"][GUST] = [8.0]*7
        p["daily"][_F1_PROB] = [10.0]*7
        p["daily"]["weathercode"] = [bad_code]*7
        p["daily"]["precipitation_sum"] = [-20]*7
        _, cand = _f1_check(p, wind=False, rain=False, rain_count=None)
        assert cand["precipitation_sum_mm"] is None
    # Invalid amounts never enter the snapshot, and do not erase a valid
    # probability signal; the schema and independent deltas stay unchanged.
    for bad_amount in (-1, "2", True, float("nan"), float("inf"), 10**400):
        p = _f1_payload()
        p["daily"]["precipitation_sum"] = [bad_amount]*7
        _, cand = _f1_check(p, wind=True, rain=True, rain_count=7)
        assert cand["precipitation_sum_mm"] is None
    p = _f1_payload()
    p["daily_units"]["precipitation_sum"] = "inch"
    _, cand = _f1_check(p, wind=True, rain=True, rain_count=7)
    assert cand["precipitation_sum_mm"] is None
    p = _f1_payload()
    p["daily"]["precipitation_sum"] = [2]*6
    _, cand = _f1_check(p, wind=True, rain=True, rain_count=7)
    assert cand["precipitation_sum_mm"] is None


def test_f1_alignment_and_independent_positive_wmo():
    for n in (6, 8):
        p = _f1_payload()
        p["daily"][GUST] = [12.0]*n
        p["daily"][_F1_PROB] = [60.0]*n
        _f1_check(p, wind=False, rain=False, rain_count=None)
    p = _f1_payload()
    p["daily_units"][_F1_PROB] = "fraction"
    p["daily"]["weathercode"] = [61]*7
    _f1_check(p, wind=True, rain=True, rain_count=7)
    p = _f1_payload()
    p["daily"]["weathercode"] = ["61"]*7
    _f1_check(p, wind=True, rain=True, rain_count=7)
    # Both high signals on an ambiguous duplicate date must not become facts.
    p = _f1_payload()
    p["daily"]["time"][1] = p["daily"]["time"][0]
    p["daily"][GUST] = [12,12,8,8,8,8,8]
    p["daily"][_F1_PROB] = [60,60,10,10,10,10,10]
    text, cand = _r3_roundtrip(p)
    assert cand is None and "Полный прогноз на все 7 дней пока не собран" in text
    assert _F1_WIND_NOTE not in text and _F1_RAIN_NOTE not in text and _F1_CAUTION not in text


def test_f1_thresholds_and_hazard_priority():
    p = _f1_payload()
    p["daily"][GUST] = [10.0]*7
    p["daily"][_F1_PROB] = [40.0]*7
    _f1_check(p, wind=True, rain=True, rain_count=7, gust_note="По прогнозу заметны порывы до 10 м/с.")
    p["daily"][GUST] = [9.9]*7
    p["daily"][_F1_PROB] = [39.9]*7
    _f1_check(p, wind=False, rain=False, rain_count=0, gust_note="По прогнозу заметны порывы")
    p = _f1_payload()
    p["daily"]["weathercode"][0] = 95
    text, _ = _f1_check(p, wind=True, rain=True, rain_count=7, hazard=True)
    assert "гроза" in text
    p["daily"][GUST][0] = 25.0
    text, _ = _f1_check(p, wind=False, rain=True, rain_count=7, hazard=True)
    assert "штормовые порывы до 25 м/с" in text


F1_TESTS = (test_f1_independent_signals_with_missing_temperature,
            test_f1_field_and_unit_independence,
            test_f1_invalid_probability_and_units_do_not_create_rain_or_delta,
            test_f1_alignment_and_independent_positive_wmo,
            test_f1_thresholds_and_hazard_priority)


R4_TESTS = (test_r4_wrong_normalized_wind_units_calm, test_r4_missing_normalized_units_calm,
            test_r4_wrong_normalized_precipitation_units_calm, test_r4_partial_with_confirmed_hazard,
            test_r4_missing_gust_field, test_r4_calendar_incomplete_control,
            test_r4_complete_control, test_r4_missing_temperature_field, test_r4_cover_projection)


TESTS = (test_current_wind_evidence, test_units_dates_and_alignment,
         test_both_snapshot_sides_and_legacy, test_full_entrypoint_frozen_payload,
         test_r3_wrong_normalized_wind_units, test_r3_missing_normalized_units,
         test_r3_wrong_normalized_precipitation_units, test_r3_calendar_incomplete_and_valid_controls) + R4_TESTS + F1_TESTS

if __name__ == "__main__":
    for test in TESTS:
        test()
        print("PASS", test.__name__)

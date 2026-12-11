"""Offline weekly R1 checks: independent of live providers and Telegram."""
from datetime import date, timedelta
from pathlib import Path
import ast
import tempfile
import send_weekly_forecast as weekly
import weather_text

START = date(2026, 12, 14)


def payload(days=7):
    return {"daily": {
        "time": [(START + timedelta(days=i)).isoformat() for i in range(days)],
        "temperature_2m_max": [6] * days, "temperature_2m_min": [2] * days,
        "wind_speed_10m_max": [5.0] * days, "wind_gusts_10m_max": [8.0] * days,
        "weathercode": [3] * days, "precipitation_probability_max": [10] * days,
    }, "daily_units": {"wind_speed_10m_max": "m/s", "wind_gusts_10m_max": "m/s"},
        "_weekly_meta": {"coverage_complete": days == 7, "weather_code_system": "wmo",
                         "source_daily_units": {"temperature_2m_max": "°C", "temperature_2m_min": "°C"},
                         "normalized_units": {"wind_speed": "m/s", "precipitation": "mm", "temperature": "celsius"}}}


def render(p):
    return weekly.build_weekly_forecast(START, weather_payload=p, air_data={}, sea_temps=[],
        kp_tuple=(None, "", None, "fixture"), lunar_data={},
        astro_events_paths=[Path("__missing_astro_events.json")])


def test_unverified_sports_never_authorized():
    for p in (payload(), {}, payload(6)):
        text = render(p)
        for label in ("SUP", "Кайт/винг/винд", "Серф"):
            assert f"{label}: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать." in text, text
        assert "только опытным" not in text
        assert "короткие окна" not in text


def test_hazard_before_editorial_and_plan():
    p = payload()
    p["daily"]["wind_gusts_10m_max"][2] = 25.0
    p["daily"]["weathercode"][3] = 95
    text = render(p)
    assert "штормовые порывы до 25 м/с" in text.split("🌿 Смысл недели")[0], text
    assert "Опасные явления по прогнозу для Калининграда: штормовые порывы до 25 м/с, гроза." in text
    assert "при опасных явлениях отложить прогулки и выходы на воду" in text
    assert "только опытным" not in text and "достаточно короткой" not in text
    assert "Штормовое предупреждение:" not in text  # not an official CAP alert


def test_partial_keeps_proven_hazard():
    p = payload(6)
    p["daily"]["wind_gusts_10m_max"][0] = 25.0
    p["daily"]["weathercode"][1] = 66
    text = render(p)
    assert "штормовые порывы до 25 м/с, ледяной дождь" in text
    assert "Полный прогноз на все 7 дней пока не собран" in text
    assert "при опасных явлениях отложить" in text


def test_missing_fields_never_calm():
    p = payload()
    p["daily"]["wind_gusts_10m_max"] = [None] * 7
    p["daily"]["weathercode"] = [None] * 7
    text = render(p)
    assert "данные о ветре и погодных явлениях на все дни не подтверждены" in text.lower()
    assert "спокойная северная неделя" not in text and "достаточно короткой" not in text


def test_gust_boundary_and_no_average_wind_promotion():
    p = payload()
    p["daily"]["wind_speed_10m_max"] = [30.0] * 7
    p["daily"]["wind_gusts_10m_max"] = [weather_text.STORM_GUST_MS - 0.1] * 7
    assert "штормовые порывы" not in render(p)
    p["daily"]["wind_gusts_10m_max"][0] = weather_text.STORM_GUST_MS
    assert "штормовые порывы" in render(p)


def test_invalid_or_unaligned_samples_do_not_create_hazard():
    for value in (float("nan"), float("inf"), -1.0, True, "25"):
        p = payload(); p["daily"]["wind_gusts_10m_max"][0] = value
        text = render(p)
        assert "штормовые порывы" not in text and "не подтверждены" in text, text
    p = payload(); p["daily"]["wind_gusts_10m_max"] = [25.0]
    assert "штормовые порывы" not in render(p)
    p = payload(); p["daily_units"]["wind_gusts_10m_max"] = "km/h"
    p["daily"]["wind_gusts_10m_max"][0] = 25.0
    assert "штормовые порывы" not in render(p)
    p = payload(); p["daily"]["time"][1] = p["daily"]["time"][0]
    p["daily"]["wind_gusts_10m_max"][0] = 25.0
    assert "штормовые порывы" not in render(p)
    p = payload(); p["_weekly_meta"]["weather_code_system"] = "openweather"
    p["daily"]["weathercode"][0] = 95
    assert "гроза" not in render(p)


def test_hazard_taxonomy_matches_daily():
    tree = ast.parse((Path(__file__).resolve().parents[1] / "post_common.py").read_text(encoding="utf-8"))
    assignment = next(n for n in tree.body if isinstance(n, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == "_KLD_EVENING_WMO_HAZARD" for t in n.targets))
    expected = ast.literal_eval(assignment.value)
    for code, reason in expected.items():
        p = payload(); p["daily"]["weathercode"][0] = code
        assert reason in render(p).split("🌿 Смысл недели")[0]


def test_frozen_roundtrip_hazard_text():
    p = payload(); p["daily"]["wind_gusts_10m_max"][0] = 25.0
    text = render(p)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "weekly.json"
        weekly._write_prepared(path, START, text, None)
        assert weekly._read_prepared(path, START) == (START, text, None)
    assert "штормовые порывы до 25 м/с" in text


TESTS = (test_unverified_sports_never_authorized, test_hazard_before_editorial_and_plan,
         test_partial_keeps_proven_hazard, test_missing_fields_never_calm,
         test_gust_boundary_and_no_average_wind_promotion,
         test_invalid_or_unaligned_samples_do_not_create_hazard,
         test_hazard_taxonomy_matches_daily, test_frozen_roundtrip_hazard_text)

if __name__ == "__main__":
    for check in TESTS:
        check()
        print("PASS", check.__name__)

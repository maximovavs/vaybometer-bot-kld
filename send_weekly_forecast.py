#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Weekly Kaliningrad VayboMeter forecast post."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import html
import json
import math
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import weather_text
from kld_weather_payload import number
from editorial_voice import build_weekly_meaning
from weekly_cover import render_weekly_cover
from kld_weekly_cycle import WeeklyCycleError, active_weekly_cycle
from weekly_snapshot import (
    WIND_EVIDENCE_CONTRACT, TEMPERATURE_EVIDENCE_CONTRACT, temperature_c,
    build_snapshot_candidate as _make_weekly_snapshot,
    nonnegative_wind_ms,
    derive_delta_lines,
    finalize_snapshot,
    load_snapshot_file,
    write_snapshot_atomic,
)

REGION_NAME = "Калининград"
SNAPSHOT_REGION = "kld"
TZ_STR = os.getenv("TZ", "Europe/Kaliningrad")
PRIMARY_COORDS = (54.7104, 20.4522)
SEA_POINTS = [
    ("Балтийск", (54.649, 20.055)),
    ("Зеленоградск", (54.959, 20.478)),
    ("Светлогорск", (54.952, 20.160)),
]
HASHTAGS = "#Калининград #вайбнедели #погода #Балтика #астропогода"

MONTHS_RU = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
FORBIDDEN_PHRASES = (
    "аварии",
    "чрезвычайные ситуации",
    "операции лучше отложить",
    "воздушном пространстве",
    "неприятности в воздушном пространстве",
)


def _today() -> date:
    return datetime.now().date()


def _fmt_week_range(start: date) -> str:
    end = start + timedelta(days=6)
    if start.month == end.month:
        return f"{start.day:02d}–{end.day:02d} {MONTHS_RU[end.month]}"
    return f"{start.day:02d} {MONTHS_RU[start.month]}–{end.day:02d} {MONTHS_RU[end.month]}"


def _week_dates(start: date) -> list[date]:
    return [start + timedelta(days=i) for i in range(7)]


def _num(value: Any) -> float | None:
    try:
        if value in (None, "", "н/д"):
            return None
        number = float(str(value).replace(",", "."))
        return number if math.isfinite(number) else None
    except Exception:
        return None


def _fmt_num(value: float, digits: int = 0) -> str:
    return f"{value:.0f}" if digits == 0 else f"{value:.{digits}f}"


def _safe_text(value: Any) -> str:
    text = html.escape(str(value or "").strip(), quote=False)
    if any(phrase in text.lower() for phrase in FORBIDDEN_PHRASES):
        return ""
    return text


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _fetch_weather(start: date | None = None) -> dict[str, Any]:
    try:
        from weather import get_weekly_weather  # type: ignore

        start = start or _today()
        end = start + timedelta(days=6)
        return get_weekly_weather(
            *PRIMARY_COORDS,
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            tz_name=TZ_STR,
        ) or {}
    except Exception:
        return {}


def _fetch_air() -> dict[str, Any]:
    try:
        from air import get_air  # type: ignore

        return get_air(*PRIMARY_COORDS) or {}
    except Exception:
        return {}


def _fetch_sea_temps() -> list[float]:
    temps: list[float] = []
    try:
        from air import get_sst  # type: ignore
    except Exception:
        return temps
    for _name, coords in SEA_POINTS:
        try:
            value = get_sst(*coords)
        except Exception:
            value = None
        if isinstance(value, (int, float)):
            temps.append(float(value))
    return temps


def _fetch_kp() -> tuple[float | None, str, int | None, str]:
    try:
        from air import get_kp  # type: ignore

        return get_kp()
    except Exception:
        return None, "н/д", None, "n/d"


def _daily_rows(weather_payload: dict[str, Any], start: date) -> list[dict[str, Any]]:
    daily = weather_payload.get("daily") if isinstance(weather_payload, dict) else {}
    if not isinstance(daily, dict):
        return []
    times = daily.get("time") or daily.get("date") or []
    dates = _week_dates(start)
    if not isinstance(times, list) or not times:
        return []
    date_keys = [item[:10] if isinstance(item, str) else None for item in times]

    def arr(*names: str) -> list[Any]:
        for name in names:
            value = daily.get(name) or []
            if isinstance(value, list) and value:
                return value if len(value) == len(times) else []
        return []

    arrays = {
        "tmax": arr("temperature_2m_max"),
        "tmin": arr("temperature_2m_min"),
        "wind": arr("wind_speed_10m_max", "windspeed_10m_max"),
        "gust": arr("wind_gusts_10m_max", "windgusts_10m_max"),
        "wave": arr("wave_height_max", "wave_height", "wave_max"),
        "rain_prob": arr("precipitation_probability_max"),
        "precip_sum": arr("precipitation_sum"),
        "code": arr("weathercode", "weather_code"),
        "uv": arr("uv_index_max"),
    }
    rows: list[dict[str, Any]] = []
    for idx in range(7):
        row_date = dates[idx]
        wanted = row_date.isoformat()
        if wanted not in times or date_keys.count(wanted) != 1:
            continue
        src_idx = times.index(wanted)
        row = {"date": row_date}
        for key, values in arrays.items():
            row[key] = values[src_idx] if src_idx < len(values) else None
        rows.append(row)
    return rows


def _weather_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def clean(values: list[float | None]) -> list[float]:
        return [x for x in values if isinstance(x, (int, float))]

    tmax = clean([_num(row.get("tmax")) for row in rows])
    tmin = clean([_num(row.get("tmin")) for row in rows])
    wind = clean([_num(row.get("wind")) for row in rows])
    gust = clean([_num(row.get("gust")) for row in rows])
    wave = clean([_num(row.get("wave")) for row in rows])
    uv = clean([_num(row.get("uv")) for row in rows])
    rain_prob = clean([_num(row.get("rain_prob")) for row in rows])
    precip_sum = clean([_num(row.get("precip_sum")) for row in rows])
    codes = clean([_num(row.get("code")) for row in rows])
    return {
        "tmax_min": min(tmax, default=None),
        "tmax_max": max(tmax, default=None),
        "tmin_min": min(tmin, default=None),
        "wind_max": max(wind, default=None),
        "gust_max": max(gust, default=None),
        "wave_max": max(wave, default=None),
        "uv_max": max(uv, default=None),
        "precipitation_sum_total": sum(precip_sum) if precip_sum else None,
        "rain": any(x >= 40 for x in rain_prob) or any(int(x) in RAIN_CODES for x in codes),
    }


def _payload_weekly_coverage(
    payload: dict[str, Any], start: date, *, require_display_units: bool = True,
) -> tuple[int, bool]:
    expected = [day.isoformat() for day in _week_dates(start)]
    daily = payload.get("daily") if isinstance(payload, dict) else {}
    if not isinstance(daily, dict):
        return 0, False
    raw_dates = daily.get("time") or daily.get("date") or []
    returned = raw_dates if isinstance(raw_dates, list) else []
    date_keys = [item[:10] if isinstance(item, str) else None for item in returned]
    coverage_days = sum(day in returned and date_keys.count(day) == 1 for day in expected)
    exact_dates = returned == expected
    meta = payload.get("_weekly_meta") if isinstance(payload.get("_weekly_meta"), dict) else None
    if meta is not None:
        units = meta.get("normalized_units")
        exact_dates = (
            exact_dates
            and meta.get("coverage_complete") is True
            and meta.get("weather_code_system") == "wmo"
            and (not require_display_units or (
                isinstance(units, dict)
                and units.get("wind_speed") == "m/s"
                and units.get("precipitation") == "mm"
            ))
        )
    return coverage_days, exact_dates


def _snapshot_weather_days(weather_payload: dict[str, Any], start: date) -> list[dict[str, Any]]:
    rows=_daily_rows(weather_payload,start)
    thermal = _weekly_temperature_samples(weather_payload, start)
    winds, gusts = _weekly_wind_samples(weather_payload, start)
    rain = _weekly_rain_samples(weather_payload, start)
    amounts = _weekly_precipitation_amounts(weather_payload, start)
    result=[]
    for row in rows:
        hi, lo = thermal.get(row["date"], (None, None))
        result.append({"date":row["date"].isoformat(),"tmax":hi,"tmin":lo,
            "wind":winds.get(row["date"]),"gust":gusts.get(row["date"]),"rainy":rain.get(row["date"]),"precip_sum":amounts.get(row["date"])})
    return result

def _build_snapshot_candidate(start: date, weather_payload: dict[str, Any], sea_temps: list[float]) -> dict[str, Any] | None:
    # Calendar coverage can support independent snapshot metrics even when wind is unusable.
    coverage_days, coverage_complete = _payload_weekly_coverage(
        weather_payload, start, require_display_units=False,
    )
    weather_days = _snapshot_weather_days(weather_payload, start)
    meta = weather_payload.get("_weekly_meta")
    if isinstance(meta, dict):
        units = meta.get("normalized_units")
        if not isinstance(units, dict) or units.get("precipitation") != "mm":
            for day in weather_days:
                day["precip_sum"] = None
    return _make_weekly_snapshot(region=SNAPSHOT_REGION,week_start=start,weather_days=weather_days,
        weather_coverage_days=coverage_days,weather_coverage_complete=coverage_complete,sea_temps=sea_temps,
        expected_sea_samples=len(SEA_POINTS), wind_evidence_contract=WIND_EVIDENCE_CONTRACT,
        temperature_evidence_contract=TEMPERATURE_EVIDENCE_CONTRACT)


# Same WMO hazard taxonomy as post_common._KLD_EVENING_WMO_HAZARD.
# A weekly daily code is evidence of a forecast hazard, not an official alert.
_WEEKLY_WMO_HAZARD = {
    56: "ледяная морось", 57: "сильная ледяная морось",
    65: "сильный дождь", 66: "ледяной дождь", 67: "сильный ледяной дождь",
    75: "сильный снег", 82: "сильный ливень", 86: "сильный снежный ливень",
    95: "гроза", 96: "гроза с градом", 99: "гроза с градом",
}
_WEEKLY_WMO_CODES = {0, 1, 2, 3, 45, 48, 51, 53, 55, 61, 63, 71, 73, 77, 80, 81, 85} | set(_WEEKLY_WMO_HAZARD)


def _aligned_weekly_samples(payload, start, names, *, wind=False):
    daily = payload.get("daily")
    if not isinstance(daily, dict):
        return {}
    dates = daily.get("time") or daily.get("date")
    if not isinstance(dates, list):
        return {}
    meta = payload.get("_weekly_meta", {})
    if not isinstance(meta, dict):
        return {}
    for name in names:
        values = daily.get(name)
        if values is not None and values != []:
            break
    else:
        return {}
    if not isinstance(values, list) or len(values) != len(dates):
        return {}
    if wind:
        units = payload.get("daily_units", {})
        normalized = meta.get("normalized_units", {})
        if not isinstance(units, dict) or not isinstance(normalized, dict):
            return {}
        if ("wind_speed" in normalized and normalized["wind_speed"] != "m/s"
                or name in units and units[name] != "m/s"):
            return {}
        if units.get(name) != "m/s" and normalized.get("wind_speed") != "m/s":
            return {}
    elif meta and meta.get("weather_code_system") != "wmo":
        return {}
    # A timestamp-looking alias cannot make the corresponding exact date unique.
    date_keys = [value[:10] if isinstance(value, str) else None for value in dates]
    return {day: values[dates.index(key)] for day in _week_dates(start)
            if (key := day.isoformat()) in dates and date_keys.count(key) == 1}


def _weekly_wind_samples(payload, start):
    def series(names):
        return {day: nonnegative_wind_ms(value) for day, value in
                _aligned_weekly_samples(payload, start, names, wind=True).items()}

    return (series(("wind_speed_10m_max", "windspeed_10m_max")),
            series(("wind_gusts_10m_max", "windgusts_10m_max")))


def _weekly_unit_confirmed(payload: dict[str, Any], field: str, normalized_key: str, expected: str) -> bool:
    """Require at least one explicit unit and reject conflicting declarations."""
    meta = payload.get("_weekly_meta", {})
    if not isinstance(meta, dict):
        return False
    unit_sources = ((payload.get("daily_units", {}), field),
                    (meta.get("source_daily_units", {}), field),
                    (meta.get("normalized_units", {}), normalized_key))
    declared = [units[key] for units, key in unit_sources
                if isinstance(units, dict) and key in units]
    return (all(isinstance(units, dict) for units, _ in unit_sources)
            and bool(declared) and all(unit == expected for unit in declared))


def _weekly_temperature_samples(payload: dict[str, Any], start: date) -> dict[date, tuple[float | None, float | None]]:
    """One dated Celsius projection for daily display, summary and snapshots."""
    daily = payload.get("daily")
    meta = payload.get("_weekly_meta", {})
    if not isinstance(daily, dict) or not isinstance(meta, dict):
        return {}
    if "time" in daily and "date" in daily and daily["time"] != daily["date"]:
        return {}
    days = _week_dates(start)
    if any(key in meta and meta[key] != value for key, value in (
        ("requested_start", days[0].isoformat()),
        ("requested_end", days[-1].isoformat()),
    )):
        return {}

    def series(field):
        sources = (payload.get("daily_units", {}), meta.get("source_daily_units", {}))
        normalized = meta.get("normalized_units", {})
        if not all(isinstance(obj, dict) for obj in (*sources, normalized)):
            return {}
        declared = [obj[field] for obj in sources if field in obj]
        # The collector annotates requested normalized units even if the
        # response omits them. Require an actual source declaration.
        if not declared or any(unit not in ("°C", "celsius") for unit in declared):
            return {}
        if "temperature" in normalized and normalized["temperature"] not in ("°C", "celsius"):
            return {}
        return {day: temperature_c(value) for day, value in
                _aligned_weekly_samples(payload, start, (field,)).items()}

    highs, lows = series("temperature_2m_max"), series("temperature_2m_min")
    result = {}
    for day in days:
        hi, lo = highs.get(day), lows.get(day)
        if hi is not None and lo is not None and hi < lo:
            hi = lo = None
        result[day] = (hi, lo)
    return result


def _weekly_precipitation_amounts(payload: dict[str, Any], start: date) -> dict[date, float | None]:
    # Amount is independent of the existing WMO-or-probability rain signal.
    # Validate only the source projection; do not change the snapshot schema.
    field = "precipitation_sum"
    if not _weekly_unit_confirmed(payload, field, "precipitation", "mm"):
        return {}
    result = {}
    for day, raw in _aligned_weekly_samples(payload, start, (field,)).items():
        value = _num(raw) if type(raw) in (int, float) else None
        result[day] = value if value is not None and value >= 0 else None
    return result


def _weekly_rain_samples(payload: dict[str, Any], start: date) -> dict[date, bool | None]:
    """Independent, dated rain evidence; unknown/invalid inputs cannot imply a dry day.

    Preserve the existing WMO-or-40% contract, without coercion. Percent is
    distinct from precipitation amount (mm). A valid positive signal survives
    an unrelated invalid field; a conflicting or unaligned input cannot be
    used to infer a negative. Snapshot schema and delta rules are unchanged.
    """
    daily = payload.get("daily")
    meta = payload.get("_weekly_meta", {})
    if not isinstance(daily, dict) or not isinstance(meta, dict):
        return {}
    prob_key = "precipitation_probability_max"
    code_keys = ("weathercode", "weather_code")
    probabilities = _aligned_weekly_samples(payload, start, (prob_key,))
    codes = _aligned_weekly_samples(payload, start, code_keys)
    percent = _weekly_unit_confirmed(payload, prob_key, "precipitation_probability", "%")
    prob_present = daily.get(prob_key) is not None
    code_present = any(daily.get(key) is not None for key in code_keys)
    out = {}
    for day in _week_dates(start):
        prob, code = probabilities.get(day), codes.get(day)
        valid_prob = percent and type(prob) in (int, float) and 0 <= prob <= 100
        valid_code = type(code) in (int, float) and code in _WEEKLY_WMO_CODES
        if (valid_prob and prob >= 40) or (valid_code and code in RAIN_CODES):
            out[day] = True
        elif ((valid_prob or valid_code)
              and (valid_prob or prob is None and (day in probabilities or not prob_present))
              and (valid_code or code is None and (day in codes or not code_present))):
            out[day] = False
        else:
            out[day] = None
    return out


def _weekly_safety_facts(payload: dict[str, Any], start: date) -> dict[str, Any]:
    """Use only unambiguous in-range daily samples; no local sport window is inferred."""
    winds, gusts = _weekly_wind_samples(payload, start)
    codes = _aligned_weekly_samples(payload, start, ("weathercode", "weather_code"))
    gust_values = []
    reasons = []
    complete_days = 0

    for day in _week_dates(start):
        gust, wind = gusts.get(day), winds.get(day)
        raw_code = codes.get(day)
        code = raw_code if type(raw_code) in (int, float) else None
        if gust is not None:
            gust_values.append(gust)
        if code not in _WEEKLY_WMO_CODES:
            code = None
        if code in _WEEKLY_WMO_HAZARD:
            reasons.append(_WEEKLY_WMO_HAZARD[code])
        if gust is not None and wind is not None and code is not None:
            complete_days += 1
    gust_max = max(gust_values, default=None)
    if gust_max is not None and gust_max >= weather_text.STORM_GUST_MS:
        reasons.insert(0, f"штормовые порывы до {str(gust_max).removesuffix('.0')} м/с")
    return {"gust_max": gust_max, "hazards": list(dict.fromkeys(reasons)),
            "safety_complete": complete_days == 7}


def _hazard_line(metrics: dict[str, Any]) -> str:
    hazards = metrics.get("hazards") or []
    return "Опасные явления по прогнозу для Калининграда: " + ", ".join(hazards) + "." if hazards else ""


_WEEKLY_UNVERIFIED_UNITS_NOTE = (
    "В прогнозе есть все 7 дат, но единицы отдельных погодных показателей не подтверждены."
)


_EVIDENCE_INCOMPLETE = "incomplete_coverage"
_EVIDENCE_PARTIAL = "partial_evidence"
_EVIDENCE_COMPLETE = "complete_evidence"
_WEEKLY_PARTIAL_NOTE = "Часть погодных данных не подтверждена."


def _weekly_evidence_state(metrics: dict[str, Any]) -> str:
    """One decision contract; missing dates are not missing fields.

    Complete evidence here means the core weekly decision fields, not a
    verified local marine window or all optional snapshot metrics.
    The default retains the direct E1 plan-helper contract for plain metrics.
    """
    if not metrics or metrics.get("calendar_coverage_complete", metrics.get("coverage_complete")) is False:
        return _EVIDENCE_INCOMPLETE
    if any(metrics.get(key) is False for key in ("coverage_complete", "safety_complete", "temperature_complete")):
        return _EVIDENCE_PARTIAL
    return _EVIDENCE_COMPLETE


def _weekly_partial_details(metrics: dict[str, Any]) -> str:
    notes = []
    if metrics.get("coverage_complete") is False:
        notes.append(_WEEKLY_UNVERIFIED_UNITS_NOTE)
    if metrics.get("safety_complete") is False:
        notes.append("Данные о ветре и погодных явлениях на все дни не подтверждены.")
    if metrics.get("temperature_complete") is False:
        notes.append("Температура на все дни не подтверждена.")
    return " ".join(notes)


def _weekly_meaning(start: date, metrics: dict[str, Any]) -> str:
    state = _weekly_evidence_state(metrics)
    if state == _EVIDENCE_PARTIAL:
        return ("Прогноз охватывает все 7 дат; выводы только по подтверждённым показателям. "
                "Детали сверять с ежедневными прогнозами.")
    return build_weekly_meaning(REGION_NAME, start, metrics if state == _EVIDENCE_COMPLETE else {})


def _main_background(metrics: dict[str, Any]) -> str:
    state = _weekly_evidence_state(metrics)
    hazards = metrics.get("hazards") or []
    if hazards:
        # Keep the headline's first line compact for the unchanged fallback
        # cover. The Weather section always carries the complete hazard list.
        summary = ", ".join(hazards) if len(hazards) <= 2 else hazards[0] + " и другие"
        line = "Опасные явления по прогнозу: " + summary + "."
        if state == _EVIDENCE_INCOMPLETE:
            line += "\nПолный прогноз на все 7 дней пока не подтверждён."
        elif state == _EVIDENCE_PARTIAL:
            line += "\n" + _WEEKLY_PARTIAL_NOTE
        return line
    if state == _EVIDENCE_INCOMPLETE:
        return "Полный прогноз на все 7 дней пока не подтверждён; погодные ориентиры недели уточнятся ближе к датам."
    if state == _EVIDENCE_PARTIAL:
        return _WEEKLY_PARTIAL_NOTE
    rainy = bool(metrics.get("rain"))
    windy = isinstance(metrics.get("gust_max"), (int, float)) and metrics["gust_max"] >= 10
    warm = isinstance(metrics.get("tmax_max"), (int, float)) and metrics["tmax_max"] >= 25
    if rainy and windy:
        return "влажная и ветреная неделя; условия на побережье уточнять по местному прогнозу."
    if windy:
        return "неделя с заметным ветром; условия на побережье уточнять по местному прогнозу."
    if rainy:
        return "в прогнозе есть осадки; планы лучше держать гибкими."
    if warm:
        return "тёплая неделя по прогнозу; условия на побережье проверять отдельно."
    return "Общий прогноз недели; условия конкретного дня и места проверять отдельно."


def _weather_line(metrics: dict[str, Any]) -> str:
    hazard = _hazard_line(metrics)
    state = _weekly_evidence_state(metrics)
    if state == _EVIDENCE_INCOMPLETE:
        return "\n".join(filter(None, ("Полный прогноз на все 7 дней пока не собран.", hazard,
            "Температуру, осадки и ветер лучше уточнять ближе к датам.")))
    if state == _EVIDENCE_PARTIAL:
        # The two cover cards project distinct facts: the headline carries
        # the hazard, Weather carries the limitation. Full text retains all
        # reasons and independently valid temperatures.
        temperature = ""
        if metrics.get("coverage_complete") is True and metrics.get("temperature_complete") is True:
            temperature = f"Температура держится в диапазоне {_fmt_num(metrics['tmax_min'])}–{_fmt_num(metrics['tmax_max'])}°C."
        # Keep independent dated signals below the compact limitation line.
        # Do not let a missing temperature (or any other field) erase them.
        gust = metrics.get("gust_max")
        wind_note = (f"По прогнозу заметны порывы до {str(gust).removesuffix('.0')} м/с."
                     if isinstance(gust, (int, float)) and 10 <= gust < weather_text.STORM_GUST_MS else "")
        rain_note = "В прогнозе есть сигнал осадков." if metrics.get("rain") else ""
        return "\n".join(filter(None, (_WEEKLY_PARTIAL_NOTE, hazard, temperature,
                                      wind_note, rain_note, _weekly_partial_details(metrics))))
    if isinstance(metrics.get("tmax_min"), (int, float)) and isinstance(metrics.get("tmax_max"), (int, float)):
        line = f"Температура держится в диапазоне {_fmt_num(metrics['tmax_min'])}–{_fmt_num(metrics['tmax_max'])}°C"
    else:
        line = "Погодные данные обновятся ближе к неделе"
    if hazard:
        line += "."
    elif metrics.get("rain"):
        line += "; в прогнозе есть осадки."
    elif isinstance(metrics.get("gust_max"), (int, float)) and metrics["gust_max"] >= 10:
        line += "; по прогнозу заметны порывы."
    else:
        line += "; детали по дням сверять с актуальным прогнозом."
    return " ".join(filter(None, (hazard, line)))


def _sea_line(sea_temps: list[float] | None) -> str:
    values = [v for x in sea_temps or [] if (v := number(x, -273.15)) is not None]
    if values:
        low, high = min(values), max(values)
        if round(low) == round(high):
            return f"Вода около {_fmt_num(sum(values) / len(values))}°C (текущая оценка, не прогноз на неделю); у открытой воды ветер ощущается сильнее."
        return f"Вода {_fmt_num(low)}–{_fmt_num(high)}°C (текущая оценка, не прогноз на неделю); у открытой воды ветер ощущается сильнее."
    return "Данные по воде обновятся ближе к неделе; у моря ориентируйся на фактический ветер."


def _water_sport_lines(metrics: dict[str, Any]) -> list[str]:
    # Aggregate weekly weather cannot authorize any spot/time water sport window.
    return [
        "SUP: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать.",
        "Кайт/винг/винд: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать.",
        "Серф: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать.",
    ]


def _air_line(air_data: dict[str, Any]) -> tuple[str, bool]:
    aqi = _num(air_data.get("aqi"))
    pm25 = _num(air_data.get("pm25"))
    pm10 = _num(air_data.get("pm10"))
    parts: list[str] = []
    if aqi is not None:
        label = "низкий" if aqi <= 50 else "умеренный" if aqi <= 100 else "высокий" if aqi <= 150 else "очень высокий"
        parts.append(f"AQI {_fmt_num(aqi)} ({label})")
    pm: list[str] = []
    if pm25 is not None:
        pm.append(f"PM₂.₅ {_fmt_num(pm25)}")
    if pm10 is not None:
        pm.append(f"PM₁₀ {_fmt_num(pm10)}")
    if pm:
        parts.append(" / ".join(pm))
    poor = (aqi is not None and aqi >= 100) or (pm25 is not None and pm25 >= 20) or (pm10 is not None and pm10 >= 50)
    if not parts:
        return "Текущий снимок воздуха: данных пока нет.", False
    line = "Текущий снимок воздуха: " + " • ".join(parts) + "."
    if poor:
        line += " Воздух неидеален: активность на улице короче, окна лучше закрывать в часы пыли/дымки."
    return line, poor


def _space_line(kp_tuple: tuple[Any, ...] | None) -> tuple[str, bool]:
    kp = _num(kp_tuple[0]) if kp_tuple else None
    if kp is None:
        return "Текущий снимок Kp: данных пока нет; это не прогноз на всю неделю.", False
    if kp >= 5:
        return f"Сейчас Kp {kp:.1f}: фон повышен; это текущий снимок, а не прогноз на всю неделю.", True
    if kp >= 4:
        return f"Сейчас Kp {kp:.1f}: фон умеренно повышен; это текущий снимок, а не прогноз на всю неделю.", True
    return f"Сейчас Kp {kp:.1f}: фон спокойный; это текущий снимок, а не прогноз на всю неделю.", False


def _parse_voc_part(value: Any) -> tuple[str | None, str | None]:
    text = _safe_text(value)
    iso = re.search(r"\b\d{4}-(\d{1,2})-(\d{1,2})[T\s]+(\d{1,2}:\d{2})", text)
    if iso:
        month, day, time = iso.groups()
        return f"{int(day):02d}.{int(month):02d}", time
    match = re.search(r"\b(?:(\d{1,2})[./](\d{1,2})\s+)?(\d{1,2}:\d{2})", text)
    if not match:
        return None, None
    day, month, time = match.groups()
    if day and month:
        return f"{int(day):02d}.{int(month):02d}", time
    return None, time


def _format_voc_interval(day: date, start_raw: Any, end_raw: Any) -> str:
    default_date = f"{day.day:02d}.{day.month:02d}"
    start_date, start_time = _parse_voc_part(start_raw)
    end_date, end_time = _parse_voc_part(end_raw)
    if not start_time or not end_time:
        return ""
    start_date = start_date or default_date
    end_date = end_date or start_date
    start_label = f"{start_date} {start_time}"
    end_label = end_time if end_date == start_date else f"{end_date} {end_time}"
    return f"{start_label}–{end_label}"


def _calendar_days(lunar_data: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(lunar_data, dict):
        return {}
    days = lunar_data.get("days")
    return days if isinstance(days, dict) else lunar_data


def _load_lunar_calendar(path: Path = Path("lunar_calendar.json")) -> dict[str, Any]:
    data = _load_json(path)
    return data if isinstance(data, dict) else {}


def _load_astro_events(start: date, paths: list[Path] | None = None) -> list[dict[str, Any]]:
    if paths is None:
        paths = [
            Path("data") / "astro_events_monthly.json",
            Path("data") / f"astro_events_{start.year}_{start.month:02d}.json",
        ]
    events: list[dict[str, Any]] = []
    week = {d.isoformat() for d in _week_dates(start)}
    for path in paths:
        data = _load_json(path)
        if not isinstance(data, list):
            continue
        for item in data:
            if isinstance(item, dict) and str(item.get("date", ""))[:10] in week:
                title = _safe_text(item.get("title"))
                tone = _safe_text(item.get("tone"))
                advice = _safe_text(item.get("advice"))
                if title:
                    events.append({"date": str(item.get("date"))[:10], "title": title, "tone": tone, "advice": advice})
    return events


def _lunar_lines(start: date, lunar_data: dict[str, Any] | None, astro_events: list[dict[str, Any]]) -> list[str]:
    days = _calendar_days(lunar_data)
    records = [(d, days.get(d.isoformat(), {})) for d in _week_dates(start) if isinstance(days.get(d.isoformat(), {}), dict)]
    out: list[str] = []
    for d, rec in records:
        phase = str(rec.get("phase_name") or rec.get("phase") or "")
        low = phase.lower()
        if "полн" in low:
            out.append(f"🌕 {d.day:02d}.{d.month:02d}: Полнолуние — лучше закрывать хвосты и подводить итоги.")
            break
        if "новол" in low:
            out.append(f"🌑 {d.day:02d}.{d.month:02d}: Новолуние — мягко планировать новое без рывков.")
            break
    percents = [_num(rec.get("percent") or rec.get("illumination")) for _d, rec in records]
    percents = [p for p in percents if p is not None]
    if percents:
        out.append(f"✨ Освещённость Луны: примерно {_fmt_num(percents[0])}→{_fmt_num(percents[-1])}% — темп недели лучше держать ровным.")
    voc = []
    for d, rec in records:
        raw = rec.get("void_of_course") or rec.get("voc")
        if isinstance(raw, dict) and raw.get("start") and raw.get("end"):
            interval = _format_voc_interval(d, raw["start"], raw["end"])
            if interval:
                voc.append(interval)
    if voc:
        out.append("⚫️ VoC: " + "; ".join(voc[:2]) + " — не перегружать расписание.")
    for event in astro_events[:2]:
        tail = "; ".join(x for x in (event.get("tone"), event.get("advice")) if x)
        out.append(f"🪐 {event['date'][8:10]}.{event['date'][5:7]}: {event['title']}" + (f" — {tail}." if tail else "."))
    if not out:
        out.append("Лунный фон недели спокойный: планируй важное без спешки и оставляй буфер.")
    return out[:4]


def _plan_lines(metrics: dict[str, Any], poor_air: bool, elevated_kp: bool, lunar_lines: list[str]) -> list[str]:
    # E1: no unconditional time-of-day windows or favourable defaults, and no scheduling
    # advice derived from Kp or lunar VoC. Use the same evidence state as the
    # forecast text. Hazard overrides are independent of evidence completeness.
    state = _weekly_evidence_state(metrics)
    if state == _EVIDENCE_INCOMPLETE:
        lines = ["• ориентироваться на ежедневные прогнозы: полный недельный прогноз пока не собран;"]
    elif state == _EVIDENCE_PARTIAL:
        lines = ["• неподтверждённые показатели сверять с ежедневными прогнозами;"]
    else:
        lines = ["• решения по конкретным дням сверять с ежедневными прогнозами;"]
    if state != _EVIDENCE_INCOMPLETE and (metrics.get("rain") or isinstance(metrics.get("gust_max"), (int, float)) and metrics["gust_max"] >= 10):
        lines.append("• оставлять буфер на дорогу и проверять ветер перед выходом;")
    if metrics.get("hazards"):
        lines.insert(0, "• при опасных явлениях отложить прогулки и выходы на воду; проверить актуальные предупреждения;")
    if poor_air:
        lines.append("• при пыли/дымке сокращать активность на улице;")
    if not metrics.get("hazards"):
        lines.append("• Балтику планировать по фактическому ветру и волне.")
    return lines[:5]


def _weekly_editorial_days(payload: dict[str, Any], start: date, metrics: dict[str, Any]) -> list[str]:
    """Dated display only; never authorize a local activity or change the snapshot."""
    daily = payload.get("daily")
    meta = payload.get("_weekly_meta", {})
    if not isinstance(daily, dict) or not isinstance(meta, dict):
        return []
    if "time" in daily and "date" in daily and daily["time"] != daily["date"]:
        return []
    expected_days = _week_dates(start)
    if any(key in meta and meta[key] != value for key, value in (
        ("requested_start", expected_days[0].isoformat()),
        ("requested_end", expected_days[-1].isoformat()),
    )):
        return []

    def series(names, unit_key=None, accepted=()):
        present = [name for name in names if name in daily]
        projections = []
        for name in present:
            if unit_key:
                declarations = ((payload.get("daily_units", {}), name),
                                (meta.get("source_daily_units", {}), name),
                                (meta.get("normalized_units", {}), unit_key))
                if not all(isinstance(obj, dict) for obj, _ in declarations):
                    return {}
                units = [obj[key] for obj, key in declarations if key in obj]
                if not units or any(unit not in accepted for unit in units):
                    return {}
            projections.append(_aligned_weekly_samples(
                payload, start, (name,), wind=unit_key == "wind_speed"))
        if not projections:
            return {}
        return {day: _num(value) for day, value in projections[0].items()
                if type(value) in (int, float) and _num(value) is not None
                and all(type(other.get(day)) in (int, float) and other[day] == value
                        for other in projections[1:])}

    thermal = _weekly_temperature_samples(payload, start)
    winds = series(("wind_speed_10m_max", "windspeed_10m_max"), "wind_speed", ("m/s",))
    gusts = series(("wind_gusts_10m_max", "windgusts_10m_max"), "wind_speed", ("m/s",))
    probabilities = series(("precipitation_probability_max",), "precipitation_probability", ("%",))
    codes = (series(("weathercode", "weather_code"))
             if meta.get("weather_code_system") == "wmo" else {})
    rain = _weekly_rain_samples(payload, start)
    rows, difficult, quieter = [], [], []
    complete = True
    any_fact = False

    def fmt(value):
        return str(value).removesuffix(".0")

    for day in _week_dates(start):
        label = day.strftime("%d.%m")
        hi, lo = thermal.get(day, (None, None))
        wind, gust, prob, code = winds.get(day), gusts.get(day), probabilities.get(day), codes.get(day)
        wind, gust = nonnegative_wind_ms(wind), nonnegative_wind_ms(gust)
        if wind is not None and gust is not None and gust < wind:
            wind = gust = None
        if prob is not None and not 0 <= prob <= 100:
            prob = None
        if code not in _WEEKLY_WMO_CODES:
            code = None
        verified = all(value is not None for value in (hi, lo, wind, gust, prob, code))
        complete = complete and verified
        facts = []
        if hi is not None:
            facts.append(f"макс. {fmt(hi)}°C")
        if lo is not None:
            facts.append(f"мин. {fmt(lo)}°C")
        if wind is not None:
            facts.append(f"ветер до {fmt(wind)} м/с")
        if gust is not None:
            facts.append(f"порывы до {fmt(gust)} м/с")
        if prob is not None:
            facts.append(f"вероятность осадков до {fmt(prob)}%")
        hazard = _WEEKLY_WMO_HAZARD.get(code)
        rain_signal = rain.get(day) is True and (
            (prob is not None and prob >= 40) or code in RAIN_CODES)
        notable_wind = gust is not None and gust >= 10
        storm = gust is not None and gust >= weather_text.STORM_GUST_MS
        if storm:
            facts.append("штормовые порывы")
        if hazard:
            facts.append(hazard)
        elif rain_signal and (prob is None or prob < 40):
            facts.append("сигнал осадков")
        if hazard or rain_signal or notable_wind:
            difficult.append(label)
        elif (verified and rain.get(day) is False and code in (0, 1, 2, 3)
              and lo > 0 and prob < 40 and gust < 10):
            quieter.append(label)
        any_fact = any_fact or bool(facts)
        rows.append(label + " — " + ("; ".join(facts) if facts else "нет подтверждённых показателей"))

    if not any_fact:
        return []
    out = ["По дням · Калининград (суточный прогноз):", *rows]
    if difficult:
        out.append("Сложнее по осадкам, ветру и явлениям: " + ", ".join(difficult) + ".")
    if (complete and _weekly_evidence_state(metrics) == _EVIDENCE_COMPLETE
            and difficult and quieter and not metrics.get("hazards")):
        out.append("Относительно благоприятнее по осадкам и ветру: " + ", ".join(quieter)
                   + "; не подтверждение безопасности.")
    return out


def build_weekly_forecast(
    start: date | None = None,
    *,
    weather_payload: dict[str, Any] | None = None,
    air_data: dict[str, Any] | None = None,
    sea_temps: list[float] | None = None,
    kp_tuple: tuple[Any, ...] | None = None,
    lunar_data: dict[str, Any] | None = None,
    astro_events_paths: list[Path] | None = None,
    delta_lines: list[str] | None = None,
) -> str:
    start = start or _today()
    weather_payload = weather_payload if weather_payload is not None else _fetch_weather(start)
    air_data = air_data if air_data is not None else _fetch_air()
    sea_temps = sea_temps if sea_temps is not None else _fetch_sea_temps()
    kp_tuple = kp_tuple if kp_tuple is not None else _fetch_kp()
    lunar_data = lunar_data if lunar_data is not None else _load_lunar_calendar()
    astro_events = _load_astro_events(start, astro_events_paths)

    rows = _daily_rows(weather_payload or {}, start)
    thermal = _weekly_temperature_samples(weather_payload or {}, start)
    for row in rows:
        row["tmax"], row["tmin"] = thermal.get(row["date"], (None, None))
    metrics = _weather_metrics(rows)
    # Use the same calendar coverage contract as _build_snapshot_candidate.
    # Keep the stricter display/decision gate for unverified units unchanged.
    coverage_days, calendar_complete = _payload_weekly_coverage(
        weather_payload or {}, start, require_display_units=False,
    )
    _, coverage_complete = _payload_weekly_coverage(weather_payload or {}, start)
    metrics.update(_weekly_safety_facts(weather_payload or {}, start))
    # The legacy aggregate parses numeric strings and has no unit/date guard
    # for rain. Only the same validated projection used by snapshots may
    # authorize a rain signal in the weekly text or practical plan.
    metrics["rain"] = any(flag is True for flag in _weekly_rain_samples(weather_payload or {}, start).values())
    metrics["coverage_days"] = coverage_days
    metrics["calendar_coverage_complete"] = calendar_complete
    metrics["coverage_complete"] = coverage_complete
    # Do not present a whole-week temperature range from a partial set of days.
    # Only the shared date/unit-qualified projection may supply temperature.
    metrics["temperature_complete"] = len(rows) == 7 and all(
        row[key] is not None for row in rows for key in ("tmax", "tmin")
    )
    air, poor_air = _air_line(air_data or {})
    space, elevated_kp = _space_line(kp_tuple)
    lunar = _lunar_lines(start, lunar_data, astro_events)
    # Never erase evidence by substituting {} for partial fields. All
    # sections receive the same facts, and snapshot deltas remain independent
    # of display completeness but require verified calendar coverage.
    plan = _plan_lines(metrics, poor_air, elevated_kp, lunar)
    water_sport = _water_sport_lines(metrics)
    weekly_meaning = _weekly_meaning(start, metrics)
    if _weekly_evidence_state(metrics) == _EVIDENCE_COMPLETE:
        weekly_meaning = "Прогноз погоды — для Калининграда; условия других районов уточнять отдельно."
    day_lines = _weekly_editorial_days(weather_payload or {}, start, metrics)
    delta_section = ["", "↔️ К прошлому недельному прогнозу", *delta_lines] if delta_lines and calendar_complete else []

    lines = [
        f"🗓 Вайб недели: {_fmt_week_range(start)}",
        "",
        "✨ Главный фон недели",
        _main_background(metrics),
        "",
        "🌿 Смысл недели",
        weekly_meaning,
        "",
        "🌦 Погода",
        _weather_line(metrics),
        "",
        "🌊 Балтика",
        _sea_line(sea_temps),
        "",
        "🏄 Вода и спорт",
        *water_sport,
        "",
        "🏭 Воздух сейчас",
        air,
        "",
        "✅ Как прожить неделю",
        *plan,
        "",
        "🧲 Космопогода сейчас",
        space,
        "",
        "🌙 Луна и астроритм (интерпретация)",
        *lunar,
        *delta_section,
        "",
        HASHTAGS,
    ]
    def render(parts):
        text = "\n".join(parts).strip()
        for phrase in FORBIDDEN_PHRASES:
            text = re.sub(re.escape(phrase), "", text, flags=re.I)
        return re.sub(r"\n{3,}", "\n\n", text)

    if day_lines:
        at = lines.index("🧲 Космопогода сейчас") - 1
        expanded = render(lines[:at] + ["", *day_lines] + lines[at:])
        if len(expanded.encode("utf-16-le")) // 2 <= 4096:
            return expanded
    return render(lines)


PREPARED_SCHEMA = "kld-weekly-payload-v1"
PREPARED_MAX_AGE_SECONDS = 30 * 60


def _prepared_digest(document: dict[str, Any]) -> str:
    canonical = json.dumps(document, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _write_prepared(path: Path, start: date, text: str, candidate: dict[str, Any] | None) -> None:
    """Freeze all published facts and the snapshot candidate in one atomic file."""
    payload = {
        "schema": PREPARED_SCHEMA,
        "region": SNAPSHOT_REGION,
        "week_start": start.isoformat(),
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "github_run_id": os.getenv("GITHUB_RUN_ID", ""),
        "text": text,
        "snapshot_candidate": candidate,
    }
    payload["sha256"] = _prepared_digest(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _read_prepared(path: Path, expected_start: date | None = None) -> tuple[date, str, dict[str, Any] | None]:
    """Fail closed before any Telegram call; consumer must not fetch weather."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("not an object")
        checksum = document.get("sha256")
        unsigned = {key: value for key, value in document.items() if key != "sha256"}
        if not isinstance(checksum, str) or not hmac.compare_digest(checksum, _prepared_digest(unsigned)):
            raise ValueError("checksum mismatch")
        if document.get("schema") != PREPARED_SCHEMA or document.get("region") != SNAPSHOT_REGION:
            raise ValueError("schema/region mismatch")
        start = date.fromisoformat(document["week_start"])
        if expected_start is not None and start != expected_start:
            raise ValueError("week_start mismatch")
        timestamp = datetime.fromisoformat(document["created_at_utc"])
        if timestamp.tzinfo is None:
            raise ValueError("missing timezone")
        age = (datetime.now(timezone.utc) - timestamp).total_seconds()
        if age < -60 or age > PREPARED_MAX_AGE_SECONDS:
            raise ValueError("prepared payload expired or from future")
        current_run = os.getenv("GITHUB_RUN_ID", "")
        if current_run and document.get("github_run_id") != current_run:
            raise ValueError("GitHub run mismatch")
        text = document["text"]
        candidate = document["snapshot_candidate"]
        if not isinstance(text, str) or text.splitlines()[:1] != [f"🗓 Вайб недели: {_fmt_week_range(start)}"]:
            raise ValueError("text/week mismatch")
        if HASHTAGS not in text or "SUP: безопасность по спотам и времени не подтверждена" not in text:
            raise ValueError("missing required KLD sections")
        if candidate is not None and (not isinstance(candidate, dict) or
            candidate.get("region") != SNAPSHOT_REGION or candidate.get("week_start") != start.isoformat()
            or candidate.get("week_end") != (start + timedelta(days=6)).isoformat()):
            raise ValueError("snapshot/week mismatch")
        if candidate is not None and "Полный прогноз на все 7 дней пока" in text:
            raise ValueError("complete snapshot paired with incomplete weather text")
        return start, text, candidate
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        raise SystemExit(f"KLD_WEEKLY_PREPARED_REJECTED: {type(exc).__name__}: {exc}") from exc


def _build_prepared(start: date) -> tuple[str, dict[str, Any] | None]:
    weather_payload = _fetch_weather(start)
    air_data = _fetch_air()
    sea_temps = _fetch_sea_temps()
    kp_tuple = _fetch_kp()
    lunar_data = _load_lunar_calendar()
    candidate = _build_snapshot_candidate(start, weather_payload, sea_temps)
    previous = load_snapshot_file(Path(os.getenv("WEEKLY_PREVIOUS_SNAPSHOT", "weekly_snapshot_state/previous.json")),
        region=SNAPSHOT_REGION, expected_week_start=(start-timedelta(days=7)).isoformat())
    delta_lines = derive_delta_lines(candidate, previous, region=SNAPSHOT_REGION) if candidate else []
    text = build_weekly_forecast(start, weather_payload=weather_payload, air_data=air_data,
        sea_temps=sea_temps, kp_tuple=kp_tuple, lunar_data=lunar_data, delta_lines=delta_lines)
    return text, candidate

async def _send(
    text: str, chat_id: str, start: date, *, snapshot_candidate: dict[str, Any] | None = None,
    production_snapshot_out: Path | None = None, production_chat_id: str = "",
) -> int | None:
    cycle = active_weekly_cycle()
    if cycle is not None:
        cycle.require_target(start)
        cycle.require_claim()
        if not str(production_chat_id).strip() or str(chat_id) != str(production_chat_id):
            raise WeeklyCycleError("scheduled_destination_mismatch")
        if text.splitlines()[:1] != [f"🗓 Вайб недели: {_fmt_week_range(start)}"]:
            raise WeeklyCycleError("text_week_mismatch")
    from telegram import Bot, constants  # type: ignore
    token=os.getenv("TELEGRAM_TOKEN_KLG","").strip()
    if not token: raise SystemExit("TELEGRAM_TOKEN_KLG is not set")
    destination=int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id
    bot=Bot(token=token)
    # Full text (with every warning) goes first. A failed or ambiguous text
    # send raises without any retry, so no cover is ever published alone.
    if cycle is not None:
        cycle.begin_send()
        cycle.require_open()
    message=await bot.send_message(chat_id=destination,text=text,parse_mode=constants.ParseMode.HTML,disable_web_page_preview=True)
    message_id=getattr(message,"message_id",None)
    if cycle is not None and (not isinstance(message_id, int) or isinstance(message_id, bool) or message_id <= 0):
        raise WeeklyCycleError("ambiguous_text_receipt")
    if (snapshot_candidate is not None and production_snapshot_out is not None and str(production_chat_id).strip()
        and str(chat_id)==str(production_chat_id) and isinstance(message_id,int) and not isinstance(message_id,bool) and message_id>0):
        write_snapshot_atomic(production_snapshot_out,finalize_snapshot(snapshot_candidate,message_id))
        print(f"WEEKLY_SNAPSHOT: {production_snapshot_out}")
    # The cover is optional: its failure never undoes the text or snapshot.
    try:
        if cycle is not None:
            cycle.require_open()
        cover=render_weekly_cover(text,start=start,output_path=Path("weekly_cover.png"))
        caption = f"Вайб недели: {_fmt_week_range(start)}"
        if cover.get("archive_photo") is True:
            caption += (f"\nАрхивное фото (кадрирование и оформление): {cover['archive_credit']}"
                        f"\n{cover['archive_source_url']}\nАдаптация фото: {cover['archive_license_url']}")
        with Path(cover["path"]).open("rb") as photo:
            if cycle is not None:
                cycle.require_open()
            photo_message = await bot.send_photo(chat_id=destination,photo=photo,caption=caption)
        photo_message_id = getattr(photo_message, "message_id", None)
        if type(photo_message_id) is int and photo_message_id > 0:
            print("KLD_WEEKLY_PHOTO_RECEIPT: " + json.dumps({
                "week_start": start.isoformat(),
                "message_id": photo_message_id,
                "renderer_version": cover.get("renderer_version"),
                "variant": cover.get("variant"),
                "asset": cover.get("asset"),
                "asset_sha256": cover.get("asset_sha256"),
                "archive_photo": cover.get("archive_photo") is True,
                "archive_credit": cover.get("archive_credit"),
                "archive_source_url": cover.get("archive_source_url"),
                "archive_license_url": cover.get("archive_license_url"),
            }, ensure_ascii=False))
        else:
            print("KLD_WEEKLY_PHOTO_UNCONFIRMED: no valid Telegram message_id; not retrying", file=sys.stderr)
    except Exception as exc:
        print(f"Weekly cover unavailable; text already sent: {type(exc).__name__}: {exc}",file=sys.stderr)
    return message_id if isinstance(message_id,int) and not isinstance(message_id,bool) else None

async def main() -> None:
    parser=argparse.ArgumentParser(description="Build/send weekly Kaliningrad VayboMeter forecast")
    parser.add_argument("--date",default="",help="Week start date, YYYY-MM-DD. Defaults to today.")
    parser.add_argument("--send",action="store_true")
    parser.add_argument("--chat-id",default=os.getenv("CHANNEL_ID_KLG",""))
    parser.add_argument("--cover-out",default="",help="Optional path for a deterministic weekly cover preview.")
    parser.add_argument("--production-snapshot-out",default="",help="Write authoritative WeeklySnapshot only after successful production text send.")
    parser.add_argument("--prepared-out",default="",help="Freeze forecast text and snapshot candidate for later sends.")
    parser.add_argument("--prepared-in",default="",help="Send/preview only the validated frozen payload; never refetch.")
    args=parser.parse_args()
    cycle = active_weekly_cycle()
    if cycle is not None:
        if not args.date:
            raise WeeklyCycleError("explicit_target_required")
        try:
            target = date.fromisoformat(args.date)
        except ValueError as exc:
            raise WeeklyCycleError("invalid_target_date") from exc
        if args.date != target.isoformat():
            raise WeeklyCycleError("invalid_target_date")
        cycle.require_target(target)
        if args.send:
            if not args.prepared_in:
                raise WeeklyCycleError("prepared_payload_required")
            cycle.require_claim()
    if args.prepared_out and (args.prepared_in or args.send):
        parser.error("--prepared-out cannot be combined with --prepared-in or --send")
    if args.prepared_in:
        expected = date.fromisoformat(args.date) if args.date else None
        start, text, candidate = _read_prepared(Path(args.prepared_in), expected_start=expected)
        if cycle is not None:
            cycle.require_target(start)
    else:
        start=datetime.strptime(args.date,"%Y-%m-%d").date() if args.date else _today()
        text, candidate = _build_prepared(start)
        if cycle is not None:
            cycle.require_target(start)
        if args.prepared_out:
            _write_prepared(Path(args.prepared_out), start, text, candidate)
    print(text, flush=True)
    if args.cover_out:
        metadata=render_weekly_cover(text,start=start,output_path=args.cover_out)
        print("WEEKLY_COVER: "+json.dumps(metadata,ensure_ascii=False,sort_keys=True))
    if args.send:
        if not args.chat_id: raise SystemExit("--chat-id or CHANNEL_ID_KLG is required for sending")
        await _send(text,args.chat_id,start,snapshot_candidate=candidate,
            production_snapshot_out=Path(args.production_snapshot_out) if args.production_snapshot_out else None,
            production_chat_id=os.getenv("CHANNEL_ID_KLG",""))

if __name__=="__main__":
    try:
        asyncio.run(main())
    except WeeklyCycleError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(3) from exc

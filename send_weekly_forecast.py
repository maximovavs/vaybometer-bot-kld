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
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from editorial_voice import build_weekly_meaning
from weekly_cover import render_weekly_cover
from weekly_snapshot import (
    build_snapshot_candidate as _make_weekly_snapshot,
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
        return float(str(value).replace(",", "."))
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
    normalized_times = [str(item)[:10] for item in times]

    def arr(*names: str) -> list[Any]:
        for name in names:
            value = daily.get(name) or []
            if isinstance(value, list) and value:
                return value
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
        try:
            src_idx = normalized_times.index(wanted)
        except ValueError:
            continue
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


def _payload_weekly_coverage(payload: dict[str, Any], start: date) -> tuple[int, bool]:
    expected = [day.isoformat() for day in _week_dates(start)]
    daily = payload.get("daily") if isinstance(payload, dict) else {}
    if not isinstance(daily, dict):
        return 0, False
    raw_dates = daily.get("time") or daily.get("date") or []
    returned = [str(item)[:10] for item in raw_dates if item is not None] if isinstance(raw_dates, list) else []
    coverage_days = len(set(expected).intersection(returned))
    exact_dates = len(returned) == 7 and len(set(returned)) == 7 and returned == expected
    meta = payload.get("_weekly_meta") if isinstance(payload.get("_weekly_meta"), dict) else None
    if meta is not None:
        exact_dates = (
            exact_dates
            and meta.get("coverage_complete") is True
            and meta.get("weather_code_system") == "wmo"
            and meta.get("normalized_units", {}).get("wind_speed") == "m/s"
            and meta.get("normalized_units", {}).get("precipitation") == "mm"
        )
    return coverage_days, exact_dates


def _snapshot_weather_days(weather_payload: dict[str, Any], start: date) -> list[dict[str, Any]]:
    rows=_daily_rows(weather_payload,start)
    result=[]
    for row in rows:
        prob=_num(row.get("rain_prob")); code=_num(row.get("code"))
        if prob is None and code is None:
            rainy=None
        else:
            rainy=(prob is not None and prob>=40) or (code is not None and int(code) in RAIN_CODES)
        result.append({"date":row["date"].isoformat(),"tmax":_num(row.get("tmax")),"tmin":_num(row.get("tmin")),
            "wind":_num(row.get("wind")),"gust":_num(row.get("gust")),"rainy":rainy,"precip_sum":_num(row.get("precip_sum"))})
    return result

def _build_snapshot_candidate(start: date, weather_payload: dict[str, Any], sea_temps: list[float]) -> dict[str, Any] | None:
    coverage_days,coverage_complete=_payload_weekly_coverage(weather_payload,start)
    return _make_weekly_snapshot(region=SNAPSHOT_REGION,week_start=start,weather_days=_snapshot_weather_days(weather_payload,start),
        weather_coverage_days=coverage_days,weather_coverage_complete=coverage_complete,sea_temps=sea_temps,
        expected_sea_samples=len(SEA_POINTS))


def _main_background(metrics: dict[str, Any]) -> str:
    if metrics.get("coverage_complete") is False:
        return "Полный прогноз на все 7 дней пока не подтверждён; погодные ориентиры недели уточнятся ближе к датам."
    rainy = bool(metrics.get("rain"))
    windy = isinstance(metrics.get("gust_max"), (int, float)) and metrics["gust_max"] >= 10
    warm = isinstance(metrics.get("tmax_max"), (int, float)) and metrics["tmax_max"] >= 25
    if rainy and windy:
        return "влажная и ветреная неделя; у Балтики лучше выбирать защищённые прогулки."
    if windy:
        return "неделя с заметным ветром у воды; ощущение дня меняют порывы."
    if rainy:
        return "неделя с дождевыми окнами; планы лучше держать гибкими."
    if warm:
        return "тёплая неделя; у Балтики свежее, но ветер заметнее."
    return "спокойная северная неделя: без резких акцентов, но с морской поправкой."


def _weather_line(metrics: dict[str, Any]) -> str:
    if metrics.get("coverage_complete") is False:
        return "Полный прогноз на все 7 дней пока не собран; температуру, осадки и ветер лучше уточнять ближе к датам."
    if isinstance(metrics.get("tmax_min"), (int, float)) and isinstance(metrics.get("tmax_max"), (int, float)):
        line = f"Температура держится в диапазоне {_fmt_num(metrics['tmax_min'])}–{_fmt_num(metrics['tmax_max'])}°C"
    else:
        line = "Погодные данные обновятся ближе к неделе"
    if metrics.get("rain"):
        line += "; дождевые окна возможны во второй половине недели."
    elif isinstance(metrics.get("gust_max"), (int, float)) and metrics["gust_max"] >= 10:
        line += "; у воды заметны порывы, лучше выбирать защищённые маршруты."
    else:
        line += "; для прогулок достаточно короткой утренней проверки ветра."
    return line


def _sea_line(sea_temps: list[float] | None) -> str:
    values = [float(x) for x in sea_temps or [] if isinstance(x, (int, float))]
    if values:
        low, high = min(values), max(values)
        if round(low) == round(high):
            return f"Вода около {_fmt_num(sum(values) / len(values))}°C; у открытой воды ветер ощущается сильнее."
        return f"Вода {_fmt_num(low)}–{_fmt_num(high)}°C; у открытой воды ветер ощущается сильнее."
    return "Данные по воде обновятся ближе к неделе; у моря ориентируйся на фактический ветер."


def _water_sport_lines(metrics: dict[str, Any]) -> list[str]:
    # Aggregate weekly weather cannot authorize any spot/time SUP window.
    return [
        "SUP: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать.",
        "Кайт/винг/винд: только опытным; проверять порывы и направление.",
        "Серф: по фактической волне; Балтика быстро меняется.",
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
    # advice derived from Kp or lunar VoC. Guidance needs complete weekly coverage
    # (metrics={} when coverage is incomplete); existing rain/gust threshold is unchanged.
    if not metrics:
        lines = ["• ориентироваться на ежедневные прогнозы: полный недельный прогноз пока не собран;"]
    else:
        lines = ["• решения по конкретным дням сверять с ежедневными прогнозами;"]
        if metrics.get("rain") or isinstance(metrics.get("gust_max"), (int, float)) and metrics["gust_max"] >= 10:
            lines.append("• оставлять буфер на дорогу и проверять ветер перед выходом;")
    if poor_air:
        lines.append("• при пыли/дымке сокращать активность на улице;")
    lines.append("• Балтику планировать по фактическому ветру и волне.")
    return lines[:5]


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
    metrics = _weather_metrics(rows)
    coverage_days, coverage_complete = _payload_weekly_coverage(weather_payload or {}, start)
    metrics["coverage_days"] = coverage_days
    metrics["coverage_complete"] = coverage_complete
    air, poor_air = _air_line(air_data or {})
    space, elevated_kp = _space_line(kp_tuple)
    lunar = _lunar_lines(start, lunar_data, astro_events)
    decision_metrics = metrics if metrics.get("coverage_complete") is not False else {}
    plan = _plan_lines(decision_metrics, poor_air, elevated_kp, lunar)
    water_sport = _water_sport_lines(decision_metrics)
    weekly_meaning = build_weekly_meaning(REGION_NAME, start, decision_metrics)
    delta_section = ["", "↔️ К прошлому недельному прогнозу", *delta_lines] if delta_lines else []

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
        "🧲 Космопогода сейчас",
        space,
        "",
        "🌙 Луна и астроритм (интерпретация)",
        *lunar,
        *delta_section,
        "",
        "✅ Как прожить неделю",
        *plan,
        "",
        HASHTAGS,
    ]
    text = "\n".join(lines).strip()
    for phrase in FORBIDDEN_PHRASES:
        text = re.sub(re.escape(phrase), "", text, flags=re.I)
    return re.sub(r"\n{3,}", "\n\n", text)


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
        if not isinstance(text, str) or not text.startswith(f"🗓 Вайб недели: {_fmt_week_range(start)}"):
            raise ValueError("text/week mismatch")
        if HASHTAGS not in text or "SUP: безопасность по спотам и времени не подтверждена" not in text:
            raise ValueError("missing required KLD sections")
        if candidate is not None and (not isinstance(candidate, dict) or
            candidate.get("region") != SNAPSHOT_REGION or candidate.get("week_start") != start.isoformat()):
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
    from telegram import Bot, constants  # type: ignore
    token=os.getenv("TELEGRAM_TOKEN_KLG","").strip()
    if not token: raise SystemExit("TELEGRAM_TOKEN_KLG is not set")
    destination=int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id
    bot=Bot(token=token)
    # Full text (with every warning) goes first. A failed or ambiguous text
    # send raises without any retry, so no cover is ever published alone.
    message=await bot.send_message(chat_id=destination,text=text,parse_mode=constants.ParseMode.HTML,disable_web_page_preview=True)
    message_id=getattr(message,"message_id",None)
    if (snapshot_candidate is not None and production_snapshot_out is not None and str(production_chat_id).strip()
        and str(chat_id)==str(production_chat_id) and isinstance(message_id,int) and not isinstance(message_id,bool) and message_id>0):
        write_snapshot_atomic(production_snapshot_out,finalize_snapshot(snapshot_candidate,message_id))
        print(f"WEEKLY_SNAPSHOT: {production_snapshot_out}")
    # The cover is optional: its failure never undoes the text or snapshot.
    try:
        cover=render_weekly_cover(text,start=start,output_path=Path("weekly_cover.png"))
        with Path(cover["path"]).open("rb") as photo:
            await bot.send_photo(chat_id=destination,photo=photo,caption=f"Вайб недели: {_fmt_week_range(start)}")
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
    if args.prepared_out and (args.prepared_in or args.send):
        parser.error("--prepared-out cannot be combined with --prepared-in or --send")
    if args.prepared_in:
        expected = date.fromisoformat(args.date) if args.date else None
        start, text, candidate = _read_prepared(Path(args.prepared_in), expected_start=expected)
    else:
        start=datetime.strptime(args.date,"%Y-%m-%d").date() if args.date else _today()
        text, candidate = _build_prepared(start)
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
    asyncio.run(main())

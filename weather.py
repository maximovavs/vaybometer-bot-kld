#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
weather.py
~~~~~~~~~~

1) Open-Meteo (локальные сегодня+завтра, Europe/Kaliningrad)
2) OpenWeather One Call — только текущие данные, если есть OWM_KEY
3) Фоллбэк — Open-Mетео «current_weather»

Дополнительно:
• day_night_stats(lat, lon, tz="UTC") → {"t_day_max","t_night_min","rh_avg","rh_min","rh_max"}
• fetch_tomorrow_temps(lat, lon, tz="UTC") → (t_day_max, t_night_min)
• get_sunrise_sunset(lat, lon, tz="UTC", day_offset=0) → (sunrise "HH:MM", sunset "HH:MM")
• get_uv_index(lat, lon, tz="UTC", day_offset=0) → {"uvi","uvi_max","label","source"}
"""

from __future__ import annotations
from datetime import date, datetime, timedelta, timezone
import os
import logging
from typing import Any, Dict, Optional, Tuple, List

import pendulum

from utils import _get  # HTTP-обёртка из utils.py
from kld_weather_payload import KLD_TZ
from kld_night_minimum import META as NIGHT_FORECAST_META, record_forecast

OWM_KEY = os.getenv("OWM_KEY")            # ключ OpenWeather, может быть None
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"

# Единый сетевой таймаут (сек)
REQUEST_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "10"))

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")


# ────────────────────────── Безопасный HTTP-обёртка ──────────────────────────

def _safe_http_get(url: str, **kwargs) -> Optional[Dict[str, Any]]:
    try:
        try:
            return _get(url, timeout=REQUEST_TIMEOUT, **kwargs)
        except TypeError:
            return _get(url, **kwargs)
    except Exception as e:
        logging.warning("_safe_http_get — HTTP error: %s", e)
        return None


# ────────────────────────── Алиасы ключей ────────────────────────────────────

def _ensure_aliases_om_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Добавляет дублирующие ключи для совместимости."""
    hr = payload.get("hourly") or {}
    dl = payload.get("daily") or {}

    # hourly
    if "wind_speed_10m" in hr and "windspeed_10m" not in hr:
        hr["windspeed_10m"] = hr["wind_speed_10m"]
    if "wind_direction_10m" in hr and "winddirection_10m" not in hr:
        hr["winddirection_10m"] = hr["wind_direction_10m"]
    if "wind_gusts_10m" in hr and "windgusts_10m" not in hr:
        hr["windgusts_10m"] = hr["wind_gusts_10m"]

    # daily
    if "wind_speed_10m_max" in dl and "windspeed_10m_max" not in dl:
        dl["windspeed_10m_max"] = dl["wind_speed_10m_max"]
    if "wind_gusts_10m_max" in dl and "windgusts_10m_max" not in dl:
        dl["windgusts_10m_max"] = dl["wind_gusts_10m_max"]

    payload["hourly"] = hr
    payload["daily"] = dl
    return payload


WEEKLY_DAILY_FIELDS = [
    "temperature_2m_max",
    "temperature_2m_min",
    "weathercode",
    "precipitation_probability_max",
    "precipitation_sum",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "uv_index_max",
]


def _weekly_expected_dates(start_date: str, end_date: str) -> list[str]:
    try:
        start = date.fromisoformat(str(start_date)[:10])
        end = date.fromisoformat(str(end_date)[:10])
    except (TypeError, ValueError):
        return []
    if (end - start).days != 6:
        return []
    return [(start + timedelta(days=offset)).isoformat() for offset in range(7)]


def _annotate_weekly_payload(
    payload: Dict[str, Any],
    *,
    start_date: str,
    end_date: str,
    provider: str = "open-meteo",
) -> Dict[str, Any]:
    out = dict(payload) if isinstance(payload, dict) else {}
    expected = _weekly_expected_dates(start_date, end_date)
    daily = out.get("daily") if isinstance(out.get("daily"), dict) else {}
    raw_dates = daily.get("time") or daily.get("date") or []
    returned_dates = [str(item)[:10] for item in raw_dates if item is not None] if isinstance(raw_dates, list) else []
    coverage_days = len(set(expected).intersection(returned_dates))
    coverage_complete = (
        len(expected) == 7
        and len(returned_dates) == 7
        and len(set(returned_dates)) == 7
        and returned_dates == expected
    )
    out["_weekly_meta"] = {
        "provider": provider,
        "requested_start": str(start_date)[:10],
        "requested_end": str(end_date)[:10],
        "returned_dates": returned_dates,
        "coverage_days": coverage_days,
        "coverage_complete": coverage_complete,
        "weather_code_system": "wmo",
        "source_daily_units": dict(out.get("daily_units") or {}),
        "normalized_units": {
            "temperature": "celsius",
            "wind_speed": "m/s",
            "precipitation": "mm",
            "precipitation_probability": "%",
        },
    }
    return out


def get_weekly_weather(
    lat: float,
    lon: float,
    *,
    start_date: str,
    end_date: str,
    tz_name: str = "Europe/Kaliningrad",
) -> Dict[str, Any]:
    """Fetch an exact weekly Open-Meteo range without changing daily provider order."""
    expected = _weekly_expected_dates(start_date, end_date)
    if len(expected) != 7:
        return _annotate_weekly_payload({}, start_date=start_date, end_date=end_date)

    payload = _safe_http_get(
        OPEN_METEO_URL,
        latitude=lat,
        longitude=lon,
        timezone=tz_name or "Europe/Kaliningrad",
        start_date=expected[0],
        end_date=expected[-1],
        temperature_unit="celsius",
        wind_speed_unit="ms",
        precipitation_unit="mm",
        daily=",".join(WEEKLY_DAILY_FIELDS),
    )
    if not isinstance(payload, dict) or "daily" not in payload:
        return _annotate_weekly_payload({}, start_date=expected[0], end_date=expected[-1])

    normalized = _ensure_aliases_om_payload(payload)
    return _annotate_weekly_payload(
        normalized,
        start_date=expected[0],
        end_date=expected[-1],
        provider="open-meteo",
    )


# ────────────────────────── Вспомогательный запрос Open-Mетео ────────────────

def _openmeteo_hourly_daily(
    lat: float,
    lon: float,
    tz: str,
    start_date: str,
    end_date: str,
    need_sun: bool = True,
) -> Optional[Dict[str, Any]]:
    """
    Возвращает словарь с hourly и daily полями на указанный диапазон дат (включая обе границы).
    Часовые метки приходят уже в локальной TZ, указанной в параметре timezone.
    """
    daily_list = ["temperature_2m_max", "temperature_2m_min", "weathercode",
                  "wind_speed_10m_max", "wind_gusts_10m_max", "uv_index_max"]
    if need_sun:
        daily_list += ["sunrise", "sunset"]

    hourly_list = [
        "temperature_2m",
        "relative_humidity_2m",
        "dew_point_2m",
        "visibility",
        "surface_pressure",
        "cloud_cover",
        "weathercode",
        "wind_speed_10m",
        "wind_direction_10m",
        "wind_gusts_10m",                 # ← порывы, важно!
        "rain",
        "thunderstorm_probability",
        "uv_index",
        "uv_index_clear_sky",
    ]

    j = _safe_http_get(
        OPEN_METEO_URL,
        latitude=lat,
        longitude=lon,
        timezone=tz or "UTC",
        start_date=start_date,
        end_date=end_date,
        temperature_unit="celsius", wind_speed_unit="kmh", precipitation_unit="mm",
        current_weather="true",
        current=(
            "temperature_2m,relative_humidity_2m,dew_point_2m,weather_code,visibility,"
            "surface_pressure,cloud_cover,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
        ),
        daily=",".join(daily_list),
        hourly=",".join(hourly_list),
    )
    if not j or "hourly" not in j or "daily" not in j:
        return None
    j.setdefault("timezone", tz or "UTC")
    return _ensure_aliases_om_payload(j)


# ────────────────────────── Агрегация день/ночь/влажность ────────────────────

def _filter_hours_for_date(
    times: List[str],
    values: List[Optional[float]],
    date_str: str,
    hour_from: int,
    hour_to: int,
) -> List[float]:
    out: List[float] = []
    for t, v in zip(times, values):
        if not isinstance(v, (int, float)):
            continue
        if not t or not t.startswith(date_str):
            continue
        try:
            hh = int(t[11:13])  # формат 'YYYY-MM-DDTHH:MM'
        except Exception:
            continue
        if hour_from <= hh <= hour_to:
            out.append(float(v))
    return out


def _all_hours_for_date(times: List[str], values: List[Optional[float]], date_str: str) -> List[float]:
    out: List[float] = []
    for t, v in zip(times, values):
        if not isinstance(v, (int, float)):
            continue
        if t and t.startswith(date_str):
            out.append(float(v))
    return out


def day_night_stats(
    lat: float,
    lon: float,
    tz: str | None = "UTC",
) -> Dict[str, Optional[float]]:
    tz_name = tz or "UTC"
    now = pendulum.now(tz_name)
    tomorrow = now.add(days=1).date().to_date_string()

    j = _openmeteo_hourly_daily(
        lat=lat,
        lon=lon,
        tz=tz_name,
        start_date=tomorrow,
        end_date=tomorrow,
        need_sun=True,
    )
    if not j:
        logging.warning("day_night_stats — Open-Meteo не вернул данные")
        return {"t_day_max": None, "t_night_min": None, "rh_avg": None, "rh_min": None, "rh_max": None}

    hourly = j.get("hourly", {}) or {}
    daily = j.get("daily", {}) or {}

    times: List[str] = hourly.get("time", []) or []
    temps: List[Optional[float]] = hourly.get("temperature_2m", []) or []
    rhs: List[Optional[float]] = hourly.get("relative_humidity_2m", []) or []

    # 1) Окно дня
    sunrise_list = daily.get("sunrise", []) or []
    sunset_list = daily.get("sunset", []) or []
    if sunrise_list and sunset_list:
        try:
            sr_hh = int(sunrise_list[0][11:13])
            ss_hh = int(sunset_list[0][11:13])
            day_from, day_to = sr_hh, ss_hh
        except Exception:
            day_from, day_to = 9, 18
    else:
        day_from, day_to = 9, 18

    day_vals = _filter_hours_for_date(times, temps, tomorrow, day_from, day_to)

    # 2) Окно ночи
    night_vals = _filter_hours_for_date(times, temps, tomorrow, 0, 6)

    # 3) Влажность по всем 24 часам
    rh_vals_all = _all_hours_for_date(times, rhs, tomorrow)

    def _safe_max(arr: List[float]) -> Optional[float]:
        return max(arr) if arr else None

    def _safe_min(arr: List[float]) -> Optional[float]:
        return min(arr) if arr else None

    def _safe_avg(arr: List[float]) -> Optional[float]:
        return (sum(arr) / len(arr)) if arr else None

    t_day_max = _safe_max(day_vals)
    t_night_min = _safe_min(night_vals)
    rh_avg = _safe_avg(rh_vals_all)
    rh_min = _safe_min(rh_vals_all)
    rh_max = _safe_max(rh_vals_all)

    # Бэкап на daily, если вдруг hourly пуст
    try:
        if t_day_max is None and daily.get("temperature_2m_max"):
            t_day_max = float(daily["temperature_2m_max"][0])
    except Exception:
        pass
    try:
        if t_night_min is None and daily.get("temperature_2m_min"):
            t_night_min = float(daily["temperature_2m_min"][0])
    except Exception:
        pass

    return {
        "t_day_max": t_day_max,
        "t_night_min": t_night_min,
        "rh_avg": rh_avg,
        "rh_min": rh_min,
        "rh_max": rh_max,
    }


# ─────────────────────────── legacy API: tmax/tmin ────────────────────────────

def fetch_tomorrow_temps(
    lat: float,
    lon: float,
    tz: str | None = "UTC"
) -> Tuple[Optional[float], Optional[float]]:
    stats = day_night_stats(lat, lon, tz=tz)
    t_day_max = stats.get("t_day_max")
    t_night_min = stats.get("t_night_min")

    if t_day_max is None or t_night_min is None:
        tomorrow = pendulum.now(tz or "UTC").add(days=1).to_date_string()
        j = None
        try:
            j = _openmeteo_hourly_daily(
                lat=lat, lon=lon, tz=tz or "UTC",
                start_date=tomorrow, end_date=tomorrow, need_sun=False
            )
        except Exception as e:
            logging.warning("fetch_tomorrow_temps — HTTP error (fallback): %s", e)

        if j and "daily" in j:
            d = j.get("daily", {}) or {}
            try:
                if t_day_max is None and d.get("temperature_2m_max"):
                    t_day_max = float((d["temperature_2m_max"] or [None])[0])
            except Exception:
                pass
            try:
                if t_night_min is None and d.get("temperature_2m_min"):
                    t_night_min = float((d["temperature_2m_min"] or [None])[0])
            except Exception:
                pass

    if t_day_max is None or t_night_min is None:
        logging.warning("fetch_tomorrow_temps — не удалось получить t_day_max/t_night_min")
    return t_day_max, t_night_min


# ───────────────────────── OpenWeather/Open-Meteo сводки ─────────────────────

def _openweather(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    if not OWM_KEY:
        return None

    for version in ("3.0", "2.5"):
        ow = _safe_http_get(
            f"https://api.openweathermap.org/data/{version}/onecall",
            lat=lat,
            lon=lon,
            appid=OWM_KEY,
            units="metric",
            exclude="minutely,hourly,alerts",
        )
        if not ow or "current" not in ow:
            logging.debug("_openweather — нет 'current' (v%s)", version)
            continue

        try:
            cur = ow.get("current", {}) or {}
            wind_speed_ms = cur.get("wind_speed")
            windspeed_kmh = (wind_speed_ms * 3.6) if isinstance(wind_speed_ms, (int, float)) else None

            unified_current = {
                "temperature":    cur.get("temp"),
                "temperature_2m": cur.get("temp"),
                "pressure":       cur.get("pressure"),
                "clouds":         cur.get("clouds", 0),
                "windspeed":      windspeed_kmh,          # км/ч
                "winddirection":  cur.get("wind_deg"),
                "weathercode":    (cur.get("weather", [{}])[0] or {}).get("id"),
                "visibility":     cur.get("visibility"),
                "relative_humidity_2m": cur.get("humidity"),
                "dew_point_2m":   cur.get("dew_point"),
                "time": (
                    pendulum.from_timestamp(cur.get("dt"), tz="UTC").to_iso8601_string()
                    if isinstance(cur.get("dt"), (int, float))
                    else None
                ),
            }

            unified_hourly = {
                "surface_pressure":    [unified_current.get("pressure")],
                "cloud_cover":         [unified_current.get("clouds")],
                "weathercode":         [unified_current.get("weathercode")],
                "wind_speed_10m":      [unified_current.get("windspeed")],
                "wind_direction_10m":  [unified_current.get("winddirection")],
                # алиасы добавим ниже
            }

            temp_val = unified_current.get("temperature")
            weather_val = unified_current.get("weathercode")
            unified_daily = {
                "temperature_2m_max": [temp_val, temp_val],
                "temperature_2m_min": [temp_val, temp_val],
                "weathercode":        [weather_val, weather_val],
            }

            ow["current"] = unified_current
            ow["hourly"] = unified_hourly
            ow["daily"] = unified_daily
            ow["strong_wind"] = (unified_current.get("windspeed") or 0) > 30.0
            ow["fog_alert"] = bool(unified_current.get("weathercode") in (45, 48))

            ow["_kld_current_only"] = True
            return _ensure_aliases_om_payload(ow)
        except Exception as e:
            logging.warning("_openweather — ошибка обработки данных: %s", e)
            continue

    return None


def _openmeteo(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    local_today = pendulum.today(KLD_TZ)
    today = local_today.to_date_string()
    tomorrow = local_today.add(days=1).to_date_string()

    om = _safe_http_get(
        OPEN_METEO_URL,
        latitude=lat,
        longitude=lon,
        timezone=KLD_TZ,
        start_date=today,
        end_date=tomorrow,
        temperature_unit="celsius", wind_speed_unit="kmh", precipitation_unit="mm",
        current_weather="true",
        current=(
            "temperature_2m,relative_humidity_2m,dew_point_2m,weather_code,visibility,"
            "surface_pressure,cloud_cover,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
        ),
        daily="temperature_2m_max,temperature_2m_min,weathercode,wind_speed_10m_max,wind_gusts_10m_max,uv_index_max,sunrise,sunset",
        hourly=(
            "temperature_2m,relative_humidity_2m,dew_point_2m,visibility,surface_pressure,"
            "cloud_cover,weathercode,wind_speed_10m,wind_direction_10m,wind_gusts_10m,"
            "rain,thunderstorm_probability,uv_index,uv_index_clear_sky"
        ),
    )
    received_at = datetime.now(timezone.utc)
    if not om or "daily" not in om or "hourly" not in om:
        logging.debug("_openmeteo — отсутствуют нужные ключи")
        return None

    try:
        cw = om.get("current_weather", {}) or {}
        current = om.get("current", {}) or {}
        cur_pressure = current.get("surface_pressure")
        if not isinstance(cur_pressure, (int, float)):
            cur_pressure = (om.get("hourly", {}).get("surface_pressure", [None]) or [None])[0]
        cur_clouds = current.get("cloud_cover")
        if not isinstance(cur_clouds, (int, float)):
            cur_clouds = (om.get("hourly", {}).get("cloud_cover", [None]) or [None])[0]

        unified_current = {
            "temperature":    current.get("temperature_2m", cw.get("temperature")),
            "temperature_2m": current.get("temperature_2m", cw.get("temperature")),
            "pressure":       cur_pressure if isinstance(cur_pressure, (int, float)) else None,
            "clouds":         cur_clouds if isinstance(cur_clouds, (int, float)) else None,
            "windspeed":      current.get("wind_speed_10m", cw.get("windspeed")),     # км/ч
            "winddirection":  current.get("wind_direction_10m", cw.get("winddirection")),
            "weathercode":    current.get("weather_code", cw.get("weathercode")),
            "visibility":     current.get("visibility"),
            "relative_humidity_2m": current.get("relative_humidity_2m"),
            "dew_point_2m":   current.get("dew_point_2m"),
            "time":           current.get("time", cw.get("time")),
        }

        source_timezone = om.get("timezone")
        om.setdefault("timezone", KLD_TZ)
        om["current"] = unified_current
        om["strong_wind"] = (isinstance(unified_current.get("windspeed"), (int, float))
                             and unified_current["windspeed"] > 30.0)
        codes = (om.get("daily") or {}).get("weathercode") or []
        om["fog_alert"] = bool(codes and codes[0] in (45, 48))

        result = _ensure_aliases_om_payload(om)
        result.pop(NIGHT_FORECAST_META, None)
        # Only the actual forecast response can supply Night Minimum provenance.
        # Do not let a request-derived timezone default authenticate a response.
        if source_timezone == KLD_TZ:
            record_forecast(result, received_at=received_at, start_date=today,
                            end_date=tomorrow, latitude=lat, longitude=lon)
        return result
    except Exception as e:
        logging.warning("_openmeteo — ошибка обработки данных: %s", e)
        return None


def _openmeteo_current_only(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    om = _safe_http_get(
        OPEN_METEO_URL,
        latitude=lat,
        longitude=lon,
        timezone="UTC",
        current_weather="true",
        current=(
            "temperature_2m,relative_humidity_2m,dew_point_2m,weather_code,visibility,"
            "surface_pressure,cloud_cover,wind_speed_10m,wind_direction_10m,wind_gusts_10m"
        ),
    )
    if not om or "current_weather" not in om:
        logging.debug("_openmeteo_current_only — нет 'current_weather'")
        return None

    try:
        cw = om.get("current_weather", {}) or {}
        current = om.get("current", {}) or {}
        unified_current = {
            "temperature":    current.get("temperature_2m", cw.get("temperature")),
            "temperature_2m": current.get("temperature_2m", cw.get("temperature")),
            "pressure":       current.get("surface_pressure"),
            "clouds":         current.get("cloud_cover"),
            "windspeed":      current.get("wind_speed_10m", cw.get("windspeed")),  # км/ч
            "winddirection":  current.get("wind_direction_10m", cw.get("winddirection")),
            "weathercode":    current.get("weather_code", cw.get("weathercode")),
            "visibility":     current.get("visibility"),
            "relative_humidity_2m": current.get("relative_humidity_2m"),
            "dew_point_2m":   current.get("dew_point_2m"),
            "time":           current.get("time", cw.get("time")),
        }
        om["current"] = unified_current

        # Дублируем текущие данные для daily и hourly
        om["daily"] = {
            "temperature_2m_max": [unified_current["temperature"], unified_current["temperature"]],
            "temperature_2m_min": [unified_current["temperature"], unified_current["temperature"]],
            "weathercode":        [unified_current["weathercode"], unified_current["weathercode"]],
        }
        om["hourly"] = {
            "time":                [unified_current["time"]],
            "temperature_2m":      [unified_current["temperature_2m"]],
            "relative_humidity_2m": [unified_current["relative_humidity_2m"]],
            "dew_point_2m":        [unified_current["dew_point_2m"]],
            "visibility":          [unified_current["visibility"]],
            "surface_pressure":    [unified_current["pressure"]],
            "cloud_cover":         [unified_current["clouds"]],
            "weathercode":         [unified_current["weathercode"]],
            "wind_speed_10m":      [unified_current["windspeed"]],
            "wind_direction_10m":  [unified_current["winddirection"]],
            # порывов и UVI в current нет
        }

        om["strong_wind"] = (isinstance(unified_current.get("windspeed"), (int, float))
                             and unified_current["windspeed"] > 30.0)
        om["fog_alert"] = (unified_current.get("weathercode") in (45, 48))
        om["_kld_current_only"] = True
        om.setdefault("timezone", "UTC")
        return _ensure_aliases_om_payload(om)
    except Exception as e:
        logging.warning("_openmeteo_current_only — ошибка формирования данных: %s", e)
        return None


def get_weather(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    """
    Возвращает единый словарь прогноза, стараясь:
      1) _openmeteo (forecast)
      2) _openweather (current only)
      3) _openmeteo_current_only
    """
    for fn in (_openmeteo, _openweather, _openmeteo_current_only):
        try:
            data = fn(lat, lon)
        except Exception as e:
            logging.warning("get_weather — исключение в %s: %s", fn.__name__, e)
            data = None

        if data:
            return data

    return None


def get_visibility_weather(
    lat: float,
    lon: float,
    *,
    tz: str = "Europe/Kaliningrad",
    target_date: str,
    capture_semantic_facts: bool = False,
) -> Optional[Dict[str, Any]]:
    """Fetch the local 04:00-10:00 visibility inputs from the existing source.

    Callers use this only when the primary weather payload lacks an hourly
    visibility window (for example, when OpenWeather won the normal fallback
    chain).  Failure is intentionally non-fatal.
    """
    response = _openmeteo_hourly_daily(
        lat=lat,
        lon=lon,
        tz=tz or "Europe/Kaliningrad",
        start_date=target_date,
        end_date=target_date,
        need_sun=False,
    )
    # R5-A provenance is opt-in for the explicit offline facts sidecar only.
    # No new request and no change to the default weather/visibility response.
    if capture_semantic_facts and isinstance(response, dict) and response.get("hourly"):
        try:
            from datetime import datetime, timezone
            from kld_semantic_qa_source import CAPTURE_SCHEMA, SOURCE, canonical_sha256
            response["_kld_r5_capture"] = {
                "schema": CAPTURE_SCHEMA,
                "source_id": SOURCE,
                "requested_target_date": target_date,
                "requested_timezone": tz or "Europe/Kaliningrad",
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "raw_payload_sha256": canonical_sha256(response),
            }
        except Exception as exc:
            # Fail closed only for the optional QA evidence; never suppress an
            # otherwise usable legacy visibility/weather response.
            logging.info("KLD R5 evidence capture skipped: %s", exc)
    return response


# ───────────────────────────── Солнце и УФ ───────────────────────────────────

def _date_for_offset(tz: str, day_offset: int) -> str:
    return pendulum.today(tz or "UTC").add(days=day_offset).to_date_string()

def _nearest_index(times: List[str], target: pendulum.DateTime) -> Optional[int]:
    best_i, best_diff = None, None
    for i, iso in enumerate(times or []):
        try:
            dt = pendulum.parse(iso)
            diff = abs((dt - target).total_seconds())
            if best_diff is None or diff < best_diff:
                best_i, best_diff = i, diff
        except Exception:
            continue
    return best_i

def get_sunrise_sunset(
    lat: float,
    lon: float,
    tz: str | None = "UTC",
    day_offset: int = 0,
) -> Tuple[Optional[str], Optional[str]]:
    """Возвращает (sunrise, sunset) в формате HH:MM локальной TZ для указанного дня."""
    tz_name = tz or "UTC"
    date_str = _date_for_offset(tz_name, day_offset)
    j = _openmeteo_hourly_daily(lat, lon, tz_name, date_str, date_str, need_sun=True)
    if not j:
        return None, None
    dl = j.get("daily", {}) or {}
    try:
        sr = (dl.get("sunrise") or [None])[0]
        ss = (dl.get("sunset")  or [None])[0]
        sr_out = sr[11:16] if isinstance(sr, str) and len(sr) >= 16 else None
        ss_out = ss[11:16] if isinstance(ss, str) and len(ss) >= 16 else None
        return sr_out, ss_out
    except Exception:
        return None, None

def _uvi_label(u: Optional[float]) -> str:
    if not isinstance(u, (int, float)):
        return "н/д"
    x = float(u)
    if x <= 2: return "низкий"
    if x <= 5: return "умеренный"
    if x <= 7: return "высокий"
    if x <= 10: return "очень высокий"
    return "экстремальный"

def get_uv_index(
    lat: float,
    lon: float,
    tz: str | None = "UTC",
    day_offset: int = 0,
) -> Dict[str, Optional[float | str]]:
    """
    Возвращает оценку УФ на указанный день:
      {"uvi": ..., "uvi_max": ..., "label": "...", "source": "hourly|daily|clear_sky"}
    • uvi — ближайший к «сейчас» (или полдню для offset>0).
    • uvi_max — максимум за день (daily uv_index_max либо max(hourly)).
    """
    tz_name = tz or "UTC"
    date_str = _date_for_offset(tz_name, day_offset)
    j = _openmeteo_hourly_daily(lat, lon, tz_name, date_str, date_str, need_sun=False)
    if not j:
        return {"uvi": None, "uvi_max": None, "label": "н/д", "source": None}

    hr = j.get("hourly", {}) or {}
    dl = j.get("daily", {}) or {}
    times: List[str] = hr.get("time", []) or []
    uvi_arr = hr.get("uv_index", []) or []
    uvi_clear = hr.get("uv_index_clear_sky", []) or []

    # точка для выборки: «сейчас» (или полдень, если прогноз не на сегодня)
    target = (pendulum.now(tz_name)
              if day_offset == 0
              else pendulum.datetime(*map(int, (date_str.split("-"))), 12, 0, tz=tz_name))

    idx = _nearest_index(times, target)
    uvi_now = None
    source = None
    try:
        if idx is not None and idx < len(uvi_arr) and isinstance(uvi_arr[idx], (int, float)):
            uvi_now = float(uvi_arr[idx]); source = "hourly"
        elif idx is not None and idx < len(uvi_clear) and isinstance(uvi_clear[idx], (int, float)):
            uvi_now = float(uvi_clear[idx]); source = "clear_sky"
    except Exception:
        pass

    # максимум за день
    uvi_max = None
    try:
        if dl.get("uv_index_max"):
            uvi_max = float((dl["uv_index_max"] or [None])[0])
        else:
            # если daily нет, посчитаем по часовым
            day_vals = [float(v) for t, v in zip(times, uvi_arr) if isinstance(v, (int, float)) and t and t.startswith(date_str)]
            if day_vals:
                uvi_max = max(day_vals)
    except Exception:
        pass

    return {
        "uvi": uvi_now,
        "uvi_max": uvi_max,
        "label": _uvi_label(uvi_now if uvi_now is not None else uvi_max),
        "source": source or ("daily" if uvi_max is not None else None),
    }

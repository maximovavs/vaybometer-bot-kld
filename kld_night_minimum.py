"""Night Minimum R1: same-run Open-Meteo hourly air-temperature evidence.

No network, interpolation, road-surface inference or daily-min fallback.
The collector envelope records retrieval time, not provider model age. Its hash
binds the normalized in-memory response; it is not a provider signature.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from zoneinfo import ZoneInfo

from kld_weather_payload import DayPayload, KLD_TZ, daily_index, number

ZONE = ZoneInfo(KLD_TZ)
META = "_kld_night_forecast_r1"
SOURCE = "open-meteo-v1-forecast"
LINE_PREFIX = "🌡 Ночной минимум "


def _hash(payload: dict) -> str:
    raw = {key: value for key, value in payload.items() if key != META}
    return sha256(json.dumps(raw, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() != timedelta(0):
        return None
    return value.astimezone(timezone.utc)


def _stamp(value):
    if not isinstance(value, str):
        return None
    try:
        return _utc(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        return None


def record_forecast(payload: dict, *, received_at: datetime, start_date: str,
                    end_date: str, latitude: float, longitude: float) -> None:
    """Called only by the existing successful Open-Meteo forecast collector.

    Never annotate current-only fallback, non-KLD timezone or invalid JSON.
    No request is made and existing weather consumers remain independent.
    """
    payload.pop(META, None)
    if (payload.get("_kld_current_only") or payload.get("timezone") != KLD_TZ
            or payload.get("utc_offset_seconds", 7200) != 7200
            or _utc(received_at) is None):
        return
    try:
        digest = _hash(payload)
    except (TypeError, ValueError, OverflowError):
        return
    payload[META] = {
        "source": SOURCE, "timezone": KLD_TZ, "temperature_unit": "celsius",
        "requested_start": start_date, "requested_end": end_date,
        "latitude": latitude, "longitude": longitude,
        "retrieved_at_utc": received_at.isoformat(), "payload_sha256": digest,
    }


def _qualified(payload, night_start: date, run_started_at: datetime, as_of: datetime,
               coordinates: tuple[float, float]) -> bool:
    if not isinstance(payload, dict) or payload.get("_kld_current_only"):
        return False
    if payload.get("timezone") != KLD_TZ or payload.get("utc_offset_seconds", 7200) != 7200:
        return False
    meta = payload.get(META)
    if not isinstance(meta, dict) or (meta.get("source"), meta.get("timezone"), meta.get("temperature_unit")) != (SOURCE, KLD_TZ, "celsius"):
        return False
    if (number(meta.get("latitude"), -90, 90), number(meta.get("longitude"), -180, 180)) != coordinates:
        return False
    start, now, received = _utc(run_started_at), _utc(as_of), _stamp(meta.get("retrieved_at_utc"))
    if None in (start, now, received) or not start <= received <= now:
        return False
    # The approved freshness contract is the same acquisition run and local
    # forecast date. It does not assert an age of the underlying model.
    today = start.astimezone(ZONE).date()
    tomorrow = today + timedelta(days=1)
    if (night_start != today or now.astimezone(ZONE).date() != today
            or received.astimezone(ZONE).date() != today
            or meta.get("requested_start") != today.isoformat()
            or meta.get("requested_end") != tomorrow.isoformat()):
        return False
    try:
        return meta.get("payload_sha256") == _hash(payload)
    except (TypeError, ValueError, OverflowError):
        return False


def _sun(payload: dict, day: date, field: str):
    index = daily_index(payload, day, KLD_TZ)
    if index is None:
        return None
    daily = payload["daily"]
    axis = daily.get("time") if "time" in daily else daily.get("time_local")
    values = daily.get(field)
    units = payload.get("daily_units", {})
    if (not isinstance(units, dict) or (field in units and units[field] != "iso8601")
            or not isinstance(values, list) or len(values) != len(axis)):
        return None
    value = values[index]
    try:
        if not isinstance(value, str) or "T" not in value:
            return None
        stamp = datetime.fromisoformat(value)
        stamp = stamp.replace(tzinfo=ZONE) if stamp.tzinfo is None else stamp.astimezone(ZONE)
        return stamp if stamp.date() == day else None
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class NightMinimum:
    sunset: datetime
    sunrise: datetime
    temperature_c: float
    hourly_points: int

    def line(self) -> str:
        value = "0" if self.temperature_c == 0 else format(Decimal(str(self.temperature_c)), "f").removesuffix(".0")
        return (f"{LINE_PREFIX}{self.sunset:%d.%m.%Y}–{self.sunrise:%d.%m.%Y}: "
                f"{value} °C (воздух, по часовому прогнозу)")


def night_minimum(payload, night_start: date, *, run_started_at: datetime,
                  as_of: datetime, coordinates: tuple[float, float]) -> NightMinimum | None:
    if not isinstance(night_start, date) or isinstance(night_start, datetime):
        return None
    night_start = date(night_start.year, night_start.month, night_start.day)
    if not _qualified(payload, night_start, run_started_at, as_of, coordinates):
        return None
    next_day = night_start + timedelta(days=1)
    sunset = _sun(payload, night_start, "sunset")
    sunrise = _sun(payload, next_day, "sunrise")
    if sunset is None or sunrise is None or sunset >= sunrise:
        return None
    days = {day: DayPayload(payload, day, KLD_TZ) for day in (night_start, next_day)}
    # Reuse the upstream one-sided hourly/daily bound checks. Since the
    # collector requested both extrema, fail closed if either is unavailable.
    if any(None in day.temperatures()[:2] for day in days.values()):
        return None
    first = sunset.replace(minute=0, second=0, microsecond=0)
    last = sunrise.replace(minute=0, second=0, microsecond=0)
    if last < sunrise:
        last += timedelta(hours=1)
    inside = []
    slot = first
    while slot <= last:
        day = days.get(slot.date())
        value = day.hour("temperature", slot.hour) if day is not None else None
        if value is None:
            return None
        if sunset <= slot <= sunrise:
            inside.append(value)
        slot += timedelta(hours=1)
    if not inside:
        return None
    return NightMinimum(sunset, sunrise, min(inside), len(inside))


def forecast_line(payload, night_start: date, *, run_started_at: datetime,
                  as_of: datetime, coordinates: tuple[float, float]) -> str:
    result = night_minimum(payload, night_start, run_started_at=run_started_at,
                           as_of=as_of, coordinates=coordinates)
    return result.line() if result is not None else ""

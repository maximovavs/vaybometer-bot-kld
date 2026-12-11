"""KLD forecast evidence: exact dates, original indices and qualified numeric fields.

Pure helpers. No I/O. Missing evidence is never a zero or an all-clear.
Open-Meteo forecast collectors explicitly request the units below. Absent unit
metadata uses that request contract; an explicit conflicting unit is rejected.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
from fractions import Fraction
import math
from zoneinfo import ZoneInfo

KLD_TZ = "Europe/Kaliningrad"
INCOMPLETE = "погодные данные неполные"
# One-sided aggregate bounds, with a conservative rounding allowance (not a
# provider accuracy guarantee). Finer-resolution daily extremes may be wider.
TEMP_BOUND_TOL_C = 0.2
WIND_BOUND_TOL_KMH = 0.2
WMO = frozenset((0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65,
                 66, 67, 71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99))


def number(value, lower=None, upper=None):
    if type(value) not in (int, float):
        return None
    try:
        value = float(value)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(value) or (lower is not None and value < lower) or (upper is not None and value > upper):
        return None
    return value


def _exceeds_bound(value, bound, tolerance):
    # Compare the decimal representations of qualified finite values exactly.
    # Binary float addition/subtraction can reject an inclusive decimal boundary.
    # Rational arithmetic avoids both ambient Decimal context and extra slack.
    return Fraction(str(value)) - Fraction(str(bound)) > Fraction(str(tolerance))


def _axis(payload, block):
    if not isinstance(payload, dict) or payload.get("_kld_current_only"):
        return [], "time"
    data = payload.get(block)
    if not isinstance(data, dict):
        return [], "time"
    key = "time" if "time" in data else "time_local"
    raw = data.get(key)
    return (raw if isinstance(raw, list) else []), key


def hourly_axis(payload, *, default_tz="UTC"):
    raw, key = _axis(payload, "hourly")
    if not raw:
        return []
    source = payload.get("timezone") or (default_tz if key == "time" else KLD_TZ)
    try:
        zone = ZoneInfo(source)
    except (TypeError, ValueError, KeyError):
        return [None] * len(raw)
    stamps = []
    for value in raw:
        try:
            if not isinstance(value, str) or "T" not in value:
                raise ValueError("not an hourly timestamp")
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=zone)
            stamp = stamp.astimezone(timezone.utc)
            if stamp.minute or stamp.second or stamp.microsecond:
                raise ValueError("not an exact hourly slot")
        except (ValueError, TypeError, OverflowError):
            stamp = None
        stamps.append(stamp)
    counts = Counter(stamp for stamp in stamps if stamp is not None)
    return [stamp if stamp is not None and counts[stamp] == 1 else None for stamp in stamps]


def daily_index(payload, target, tz_name=KLD_TZ):
    raw, _ = _axis(payload, "daily")
    if not raw or payload.get("timezone") not in (None, tz_name):
        return None
    wanted = target.isoformat()
    # Reject aliases (including datetime-looking strings) and duplicates.
    candidates = [i for i, value in enumerate(raw) if isinstance(value, str) and value[:10] == wanted]
    return candidates[0] if len(candidates) == 1 and raw[candidates[0]] == wanted else None


# Field specs: explicit aliases, requested units and physical/domain bounds.
HOURLY = {
    "wind": (("wind_speed_10m", "windspeed_10m", "windspeed", "wind_speed"), "km/h", 0, None),
    "gust": (("wind_gusts_10m", "windgusts_10m", "wind_gusts"), "km/h", 0, None),
    "direction": (("wind_direction_10m", "winddirection_10m", "winddirection", "wind_dir_10m", "wind_dir"), "°", 0, 360),
    "pressure": (("surface_pressure", "pressure"), "hPa", 0, None),
    "rain": (("rain",), "mm", 0, None),
    "thunder": (("thunderstorm_probability",), "%", 0, 100),
    "code": (("weathercode", "weather_code"), "wmo code", 0, 99),
    "visibility": (("visibility",), "m", 0, None),
    "temperature": (("temperature_2m",), "°C", -273.15, None),
    "humidity": (("relative_humidity_2m",), "%", 0, 100),
    "dew_point": (("dew_point_2m", "dewpoint_2m"), "°C", -273.15, None),
    "uv": (("uv_index",), "", 0, None),
}
DAILY = {
    "high": (("temperature_2m_max",), "°C", -273.15, None),
    "low": (("temperature_2m_min",), "°C", -273.15, None),
    "code": HOURLY["code"],
    "wind": (("wind_speed_10m_max", "windspeed_10m_max", "wind_speed_max", "windspeed_max"), "km/h", 0, None),
    "gust": (("wind_gusts_10m_max", "windgusts_10m_max", "wind_gust_max", "windgust_max"), "km/h", 0, None),
    "rh_min": (("relative_humidity_2m_min",), "%", 0, 100),
    "rh_max": (("relative_humidity_2m_max",), "%", 0, 100),
    "uv": (("uv_index_max",), "", 0, None),
}


def aligned_values(payload, block, spec):
    raw, _ = _axis(payload, block)
    missing = [None] * len(raw)
    if not raw:
        return missing
    keys, unit, lower, upper = spec
    data = payload[block]
    units = payload.get(block + "_units", {})
    if not isinstance(units, dict) or any(units[key] != unit for key in keys if key in units):
        return missing
    arrays = [data[key] for key in keys if key in data]
    if not arrays or any(not isinstance(a, list) or len(a) != len(raw) for a in arrays):
        return missing
    out = []
    for row in zip(*arrays):
        values = [number(value, lower, upper) for value in row]
        v = values[0]
        # Conflicting aliases cannot lend each other authority; retain zero.
        out.append(v if v is not None and all(x == v for x in values) else None)
    return out


def weather_codes(values):
    return [int(v) if v in WMO else None for v in values]


class DayPayload:
    def __init__(self, payload, target: date, tz_name=KLD_TZ):
        self.payload = payload if isinstance(payload, dict) else {}
        self.target = target
        self.tz_name = tz_name
        zone = ZoneInfo(tz_name)
        axis = hourly_axis(self.payload)
        self.slots = {stamp.astimezone(zone).hour: i for i, stamp in enumerate(axis)
                      if stamp is not None and stamp.astimezone(zone).date() == target}
        self.daily_idx = daily_index(self.payload, target, tz_name)
        self.hourly = {k: aligned_values(self.payload, "hourly", spec) for k, spec in HOURLY.items()}
        self.daily = {k: aligned_values(self.payload, "daily", spec) for k, spec in DAILY.items()}
        self.hourly["code"] = weather_codes(self.hourly["code"])
        self.daily["code"] = weather_codes(self.daily["code"])

    def hour(self, field, hour):
        i = self.slots.get(hour)
        return self.hourly[field][i] if i is not None else None

    def day(self, field):
        return self.daily[field][self.daily_idx] if self.daily_idx is not None else None

    def samples(self, field):
        return [v for i in self.slots.values() if (v := self.hourly[field][i]) is not None]

    def peak(self, field):
        samples = self.samples(field)
        if field in ("wind", "gust") and (daily := self.day(field)) is not None:
            samples.append(daily)
        return max(samples, default=None)

    def _temperature_conflicts(self):
        high, low = self.day("high"), self.day("low")
        if high is not None and low is not None and high < low:
            return True, True
        hourly = self.samples("temperature")
        return (high is not None and any(_exceeds_bound(t, high, TEMP_BOUND_TOL_C) for t in hourly),
                low is not None and any(_exceeds_bound(low, t, TEMP_BOUND_TOL_C) for t in hourly))

    def _wind_conflict(self):
        wind, gust = self.day("wind"), self.day("gust")
        hourly_wind, hourly_gust = self.samples("wind"), self.samples("gust")
        # A daily maximum is an upper bound, not an equality requirement.
        # Compare daily gust against both wind resolutions, even if daily wind
        # is missing. Do not remove independent peaks used for hazard warnings.
        return ((wind is not None and any(_exceeds_bound(v, wind, WIND_BOUND_TOL_KMH) for v in hourly_wind))
                or (gust is not None and any(_exceeds_bound(v, gust, WIND_BOUND_TOL_KMH)
                                            for v in hourly_wind + hourly_gust))
                or (wind is not None and gust is not None and _exceeds_bound(wind, gust, WIND_BOUND_TOL_KMH)))

    def temperatures(self):
        high, low = self.day("high"), self.day("low")
        bad_high, bad_low = self._temperature_conflicts()
        return None if bad_high else high, None if bad_low else low, self.day("code")

    def header(self):
        wind, direction = self.hour("wind", 12), self.hour("direction", 12)
        pressure, morning = self.hour("pressure", 12), self.hour("pressure", 6)
        trend = ""
        if pressure is not None and pressure > 0 and morning is not None and morning > 0:
            diff = pressure - morning
            trend = "↑" if diff >= .3 else "↓" if diff <= -.3 else "→"
        return (wind / 3.6 if wind is not None else None,
                round(direction) if direction is not None else None,
                round(pressure) if pressure is not None and pressure > 0 else None, trend)

    def hazard_complete(self):
        # KLD has a fixed UTC+02 day. A partial day cannot prove an all-clear.
        if (set(self.slots) != set(range(24)) or any(self._temperature_conflicts())
                or self._wind_conflict()):
            return False
        for hour in range(24):
            wind, gust, rain, thunder = (self.hour(field, hour) for field in ("wind", "gust", "rain", "thunder"))
            if None in (wind, gust, rain, thunder, self.hour("code", hour)) or gust < wind:
                return False
        return True

    def complete(self):
        high, low, code = self.temperatures()
        return (None not in (high, low, code, self.hour("wind", 12)) and self.hazard_complete()
                and all(self.hour("visibility", h) is not None for h in range(4, 11)))


def current_hour_value(payload, field, unit, now, *, lower=None, upper=None):
    """Current-hour model estimate only; no stale/future/nearest-index fallback."""
    if now.tzinfo is None:
        return None
    slot = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    axis = hourly_axis(payload)
    if slot not in axis:
        return None
    return aligned_values(payload, "hourly", ((field,), unit, lower, upper))[axis.index(slot)]

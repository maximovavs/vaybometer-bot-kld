#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic editorial voice helpers for Kaliningrad VayboMeter posts."""
from __future__ import annotations

import hashlib
from datetime import date
from typing import Any, Iterable


# E1-R1 closure (F1): no phrase refers to where other lines are ("строки выше"); each phrase names
# only the signal that selected its scenario (UV >= 6, t >= 20, detected precipitation).
# E1-R1 editorial contract: no wellbeing/favourable promises; WARM_UV fires on UV alone
# (it is checked before WARM), so it never implies warmth; CALM is chosen when no signal
# fired, which can also mean missing data, so it publishes no line. Bank sizes are kept,
# so deterministic_variant picks the same index as before.
KLD_VARIANTS = {
    "WARM_UV": [
        "главный ориентир дня — высокий УФ, независимо от температуры.",
        "высокий УФ — это про солнце, а не про температуру.",
        "высокий УФ стоит учитывать при любой температуре.",
    ],
    "WARM": [
        "по температуре день тёплый.",
        "в городе тепло по прогнозу; у воды ориентир — фактический ветер на месте.",
        "днём по прогнозу тепло.",
    ],
    "WINDY_BALTIC": [
        "день с балтийским характером: у воды ветер ощущается сильнее, чем в городе.",
        "планы лучше держать гибкими — ветер может немного изменить настроение маршрута.",
        "с Балтикой сегодня лучше не спорить, а выбрать защищённое место.",
    ],
    "RAIN_WINDOWS": [
        "погода может изменить маршрут прогулки; перед выходом стоит сверить свежий прогноз.",
        "сегодня полезно оставить погоде немного места для манёвра.",
        "запасной маршрут пригодится больше, чем жёсткое расписание.",
    ],
    "CALM": [],
}

KLD_EVENING_VARIANTS = {
    "WARM_UV": [
        "завтра главный ориентир — высокий УФ, независимо от температуры.",
        "высокий УФ завтра — это про солнце, а не про температуру.",
        "при высоком УФ завтра пригодится защита от солнца при любой температуре.",
    ],
    "WARM": [
        "завтра по температуре тепло.",
        "завтра в городе тепло по прогнозу; у воды ориентир — фактический ветер на месте.",
        "завтра тепло по прогнозу; маршрут лучше сверить утром по свежему прогнозу.",
    ],
    "WINDY_BALTIC": [
        "у воды всё будет ощущаться сильнее, поэтому поездку к Балтике лучше решить утром.",
        "планы у моря лучше оставить гибкими и проверить направление ветра по факту.",
        "Балтика попросит защищённый маршрут и небольшой запас по одежде.",
    ],
    "RAIN_WINDOWS": [
        "погода может скорректировать маршрут, поэтому запасной вариант завтра пригодится.",
        "лучше оставить расписанию немного места для дождевого окна.",
        "маршрут на завтра стоит подтвердить утром по свежему прогнозу.",
    ],
    "CALM": [],
}

# E1: the weekly line states what the post is based on, not a motivational rhythm.
KLD_WEEKLY_VARIANTS = [
    "Ключевые ориентиры недели — в блоках погоды, Балтики и воздуха ниже; решения по конкретным дням лучше сверять с ежедневными прогнозами.",
    "Неделя описана по собранному прогнозу ниже; детали по дням уточнят ежедневные выпуски.",
    "Общий фон недели — в блоках ниже; для конкретного дня ориентир — ежедневный прогноз.",
]
KLD_WEEKLY_INCOMPLETE = (
    "Полный недельный прогноз пока не собран, поэтому общих выводов о неделе нет; ориентир — ежедневные выпуски."
)


def deterministic_variant(region: str, date_value: Any, scenario: str, variants: Iterable[str]) -> str:
    choices = list(variants)
    if not choices:
        return ""
    seed = hashlib.sha256(f"{region}|{date_value}|{scenario}".encode("utf-8")).hexdigest()
    return choices[int(seed[:8], 16) % len(choices)]


def _num(value: Any) -> float | None:
    try:
        if value in (None, "", "н/д"):
            return None
        return float(str(value).replace(",", "."))
    except Exception:
        return None


EDITORIAL_WIND_MIN_MS = 6.0
EDITORIAL_GUST_MIN_MS = 8.0


def is_editorial_wind_significant(
    *,
    wind_ms: Any = None,
    gust_ms: Any = None,
    explicit: bool = False,
) -> bool:
    """Shared threshold for user-facing KLD wind cautions."""
    wind = _num(wind_ms)
    gust = _num(gust_ms)
    return bool(explicit) or (
        isinstance(gust, (int, float)) and gust >= EDITORIAL_GUST_MIN_MS
    ) or (
        isinstance(wind, (int, float)) and wind >= EDITORIAL_WIND_MIN_MS
    )


def _scenario(conditions: dict[str, Any]) -> str:
    gust = _num(conditions.get("gust"))
    raw_wind = conditions.get("wind")
    wind = _num(conditions.get("wind_ms"))
    if wind is None and not isinstance(raw_wind, bool):
        wind = _num(raw_wind)
    max_temp = _num(conditions.get("max_temp"))
    uv = _num(conditions.get("uv"))

    if conditions.get("rain") or conditions.get("precipitation"):
        return "RAIN_WINDOWS"
    if is_editorial_wind_significant(
        wind_ms=wind,
        gust_ms=gust,
        explicit=raw_wind is True,
    ):
        return "WINDY_BALTIC"
    if conditions.get("uv_high") or isinstance(uv, (int, float)) and uv >= 6:
        return "WARM_UV"
    if conditions.get("warm") or isinstance(max_temp, (int, float)) and max_temp >= 20:
        return "WARM"
    return "CALM"


def build_morning_human_line(region: str, date_value: Any, conditions: dict[str, Any]) -> str:
    scenario = _scenario(conditions)
    phrase = deterministic_variant(region, date_value, scenario, KLD_VARIANTS[scenario])
    return f"💬 По-человечески: {phrase}" if phrase else ""


def build_evening_human_line(region: str, date_value: Any, conditions: dict[str, Any]) -> str:
    scenario = _scenario(conditions)
    phrase = deterministic_variant(region, date_value, f"EVENING_{scenario}", KLD_EVENING_VARIANTS[scenario])
    return f"💬 Настрой на завтра: {phrase}" if phrase else ""


def build_weekly_meaning(region: str, start_date: date | str, metrics: dict[str, Any]) -> str:
    # The caller passes {} when weekly coverage is incomplete: no conclusion then.
    if not metrics:
        return KLD_WEEKLY_INCOMPLETE
    scenario = "WEEKLY_WIND" if _num(metrics.get("gust_max")) and float(metrics["gust_max"]) >= 8 else "WEEKLY"
    return deterministic_variant(region, start_date, scenario, KLD_WEEKLY_VARIANTS)

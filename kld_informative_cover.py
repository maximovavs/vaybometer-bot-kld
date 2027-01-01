#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic factual fallback cover for KLD daily publications."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Literal, Mapping

import weather_text
from curated_fallback_kld import (
    CATALOG_VERSION as CURATED_FALLBACK_VERSION,
    render_curated_cover as _render_curated_cover,
    select_asset,
)
from weather_text import clause_has_confirmed_storm as _clause_has_confirmed_storm
from weather_text import split_clauses as _split_clauses


RENDERER_VERSION = CURATED_FALLBACK_VERSION
_COVER_VARIANTS = ("north_horizon", "lower_brief", "mid_brief", "dune_window")
_NUMBER = r"-?\d+(?:[.,]\d+)?"
_CITY_TEMPERATURE_RE = re.compile(
    rf"Калининград[^\n]*?({_NUMBER})\s*/\s*({_NUMBER})\s*°?C?",
    re.IGNORECASE,
)
_WIND_RANGE_RE = re.compile(rf"({_NUMBER})\s*[–—-]\s*({_NUMBER})\s*м/с", re.IGNORECASE)
_WIND_RE = re.compile(rf"(?:ветер\s*:?)?\s*({_NUMBER})\s*м/с", re.IGNORECASE)
_GUST_RE = re.compile(rf"порыв\w*\s*(?:до\s*)?({_NUMBER})\s*м/с", re.IGNORECASE)
_SEA_RE = re.compile(rf"🌊\s*({_NUMBER})\s*°?C", re.IGNORECASE)
_WAVE_RE = re.compile(rf"волна\s*({_NUMBER})\s*м", re.IGNORECASE)
_DATE_RE = re.compile(r"\b(\d{2}\.\d{2}\.\d{4})\b")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_EDITORIAL_LINE_RE = re.compile(
    r"^\W*(?:главный\s+нюанс|нюанс|главное|настрой|vaybometer|план|рекомендации|уверенность)"
    r"(?:\s+[^:]{1,32})?\s*:",
    re.IGNORECASE,
)
_DECORATIVE_SECTION_RE = re.compile(
    r"^(?:❄️?\s*)?(?:самые\s+прохладные\s+ночи|самые\s+тёплые\s+дни|"
    r"морские\s+города|внутри\s+области|тёплые\s+города|прохладные\s+города|"
    r"солнце(?:,\s*луна)?\s+и\s+ритм|астроритм)\s*:?\s*$",
    re.IGNORECASE,
)
_STRUCTURED_WEATHER_LINE_RE = re.compile(
    rf"^[^:\n—–]{{2,48}}(?::|—|–)\s*[^\n]*?{_NUMBER}\s*/\s*{_NUMBER}\s*°?\s*C?(?:\s*•|\s*$)",
    re.IGNORECASE,
)
_LINE_TEMPERATURE_RE = re.compile(rf"({_NUMBER})\s*/\s*({_NUMBER})\s*°?\s*C?", re.IGNORECASE)
# "шторм" word/negation/uncertainty detection is shared with format_v2.py,
# safe_test_post.py and post_kld.py via weather_text.clause_has_confirmed_storm,
# so all four use one contract. "гроза" (thunderstorm) is a separate concept
# only this module tracks; it is evaluated independently of "шторм" (a negated
# storm must not cancel a confirmed thunderstorm in the same/other clause, and
# vice versa) using the same bounded-gap, actor-vs-cancellation discipline and
# the same two gap directions as precipitation (a cue-before-term gap must not
# cross a comma, so "Шторм возможен, гроза ожидается." keeps the thunderstorm).
_THUNDERSTORM_GAP_AFTER = r"(?:(?!гроз\w*)[^.!?\n]){0,40}?"
_THUNDERSTORM_GAP_BEFORE = r"(?:(?!гроз\w*)[^.!?\n,]){0,40}?"
_THUNDERSTORM_NEGATION_RE = re.compile(
    rf"гроз\w*{_THUNDERSTORM_GAP_AFTER}\b(?:не\s+(?:ожида\w*|будет|прогнозир\w*|предвид\w*|подтвержд\w*)|"
    r"маловероят\w*|исключ(?:ён\w*|ен[аоы]\w*))|"
    r"без\s+гроз\w*|"
    rf"(?:риск|вероятност\w*){_THUNDERSTORM_GAP_BEFORE}\bгроз\w*{_THUNDERSTORM_GAP_AFTER}"
    rf"\b(?:низк\w*|невысок\w*|минимал\w*|отсутств\w*)",
    re.IGNORECASE,
)
_THUNDERSTORM_UNCERTAIN_RE = re.compile(
    rf"гроз\w*{_THUNDERSTORM_GAP_AFTER}\b(?:провер\w*|уточн\w*|возмож\w*|вероятн\w*|не\s+исключ\w*|сохраня\w*)|"
    rf"(?:возмож\w*|вероятност\w*|риск){_THUNDERSTORM_GAP_BEFORE}\bгроз\w*",
    re.IGNORECASE,
)
_THUNDERSTORM_WORD_RE = re.compile(r"гроз\w*", re.IGNORECASE)
_THUNDERSTORM_ICON_RE = re.compile(r"⛈")

# Independent per-type evidence/negation/uncertainty for precipitation: a single
# global "any negation anywhere in the clause -> drop everything" check used to
# make "Дождь будет, снега не будет." lose the real rain along with the negated
# snow. Each type (rain, drizzle, snow, generic precipitation) now has its own
# regexes, and the term<->cue gap is walled off from the *other* types' stems.
# Two gap directions:
#  - term-first ("снега ... не будет"): the cue follows the term, so the gap may
#    cross commas (parenthetical modifiers: "снега, скорее всего, не будет").
#  - cue-first ("возможна морось", "риск дождя"): the cue precedes the term, so
#    the gap must NOT cross a comma, or the cue would bind to a following type
#    ("Дождь возможен, снег ожидается." must keep snow confirmed).
# Negation uses the passive participle "исключён/исключена" (fact removed), not
# a bare "исключ\w*", so the active verb "исключил" ("Снег исключил движение.")
# stays a confirmation.
_NEGATION_SUFFIX = r"не\s+(?:ожида\w*|будет|прогнозир\w*|предвид\w*|подтвержд\w*)|маловероят\w*|исключ(?:ён\w*|ен[аоы]\w*)"
_UNCERTAIN_SUFFIX_AFTER = r"провер\w*|уточн\w*|возмож\w*|вероятн\w*|не\s+исключ\w*|сохраня\w*"
_PRECIP_GROUP_STEMS = {
    "rain": ("дожд", "лив"),
    "drizzle": ("морос",),
    "snow": ("снег", "снеж"),
    "precipitation": ("осадк",),
}


def _precip_gap(group_key: str, *, block_comma: bool, max_len: int = 40) -> str:
    other_stems = [
        stem
        for key, stems in _PRECIP_GROUP_STEMS.items()
        if key != group_key
        for stem in stems
    ]
    char_class = r"[^.!?\n,]" if block_comma else r"[^.!?\n]"
    if other_stems:
        forbidden = "|".join(rf"{stem}\w*" for stem in other_stems)
        return rf"(?:(?!{forbidden}){char_class}){{0,{max_len}}}?"
    return rf"{char_class}{{0,{max_len}}}?"


def _build_precip_negation_uncertain() -> tuple[dict[str, re.Pattern[str]], dict[str, re.Pattern[str]]]:
    negation_by_group: dict[str, re.Pattern[str]] = {}
    uncertain_by_group: dict[str, re.Pattern[str]] = {}
    for group_key, stems in _PRECIP_GROUP_STEMS.items():
        gap_after = _precip_gap(group_key, block_comma=False)   # term ... cue
        gap_before = _precip_gap(group_key, block_comma=True)   # cue ... term
        negation_parts: list[str] = []
        uncertain_parts: list[str] = []
        for stem in stems:
            negation_parts.append(rf"без\s+{stem}\w*")
            negation_parts.append(rf"{stem}\w*{gap_after}\b(?:{_NEGATION_SUFFIX})")
            negation_parts.append(
                rf"(?:риск|вероятност\w*){gap_before}\b{stem}\w*{gap_after}"
                rf"\b(?:низк\w*|невысок\w*|минимал\w*|отсутств\w*)"
            )
            uncertain_parts.append(rf"{stem}\w*{gap_after}\b(?:{_UNCERTAIN_SUFFIX_AFTER})")
            uncertain_parts.append(rf"(?:возмож\w*|вероятност\w*){gap_before}\b{stem}\w*")
        if group_key == "rain":
            negation_parts.append(r"преимущественно\s+сух\w*")
        negation_by_group[group_key] = re.compile("|".join(negation_parts), re.IGNORECASE)
        uncertain_by_group[group_key] = re.compile("|".join(uncertain_parts), re.IGNORECASE)
    return negation_by_group, uncertain_by_group


_PRECIP_NEGATION_RE_BY_GROUP, _PRECIP_UNCERTAIN_RE_BY_GROUP = _build_precip_negation_uncertain()

_RAIN_WORD_RE = re.compile(r"(?:дожд\w*|лив\w*)", re.IGNORECASE)
_RAIN_ICON_RE = re.compile(r"🌧")
_SHOWERS_ICON_RE = re.compile(r"🌦")
_DRIZZLE_RE = re.compile(r"морос\w*", re.IGNORECASE)
_SNOW_WORD_RE = re.compile(r"(?:снег\w*|снеж\w*)", re.IGNORECASE)
_SNOW_ICON_RE = re.compile(r"❄")
_PRECIPITATION_RE = re.compile(r"осад\w*", re.IGNORECASE)
_STRONG_WIND_RE = re.compile(r"(?:сильн\w*\s+ветер|штормов\w*\s+ветер)", re.IGNORECASE)


def _thunderstorm_confirmed(clause: str) -> bool:
    """Thunderstorm evidence, evaluated independently of "шторм".

    The ⛈ emoji is an unambiguous fact; the word "гроза" is confirmed only
    when it is neither negated ("Грозы не будет.") nor hedged ("гроза
    возможна", "риск грозы")."""
    low = clause.lower()
    # The FORMAT_V2 marine safety checklist is advice, not a forecast fact.
    # Match the complete clause (not its whole source line), preserving any
    # independent confirmed thunderstorm in a neighboring clause or city row.
    if re.fullmatch(
        r"\W*проверьте\s+местный\s+ветер,\s*порывы,\s*направление\s+относительно\s+берега,\s*"
        r"волны,\s*грозу\s+и\s+время\s+данных[.!?;]?",
        low.strip(),
    ):
        return False
    if _THUNDERSTORM_ICON_RE.search(clause):
        return True
    if not _THUNDERSTORM_WORD_RE.search(low):
        return False
    return not _THUNDERSTORM_NEGATION_RE.search(low) and not _THUNDERSTORM_UNCERTAIN_RE.search(low)


def _precip_group_confirmed(group_key: str, clause: str, *, has_evidence: bool) -> bool:
    if not has_evidence:
        return False
    if _PRECIP_NEGATION_RE_BY_GROUP[group_key].search(clause):
        return False
    if _PRECIP_UNCERTAIN_RE_BY_GROUP[group_key].search(clause):
        return False
    return True


def _is_decorative_section_line(line: str) -> bool:
    """Return True for editorial/ranking headers that are not weather observations."""
    cleaned = _HTML_TAG_RE.sub("", str(line or "")).strip()
    cleaned = re.sub(r"^[\s•·—–-]+", "", cleaned)
    return bool(_DECORATIVE_SECTION_RE.match(cleaned))


def _structured_snow_icon_is_factual(line: str, clause: str) -> bool:
    """Accept a bare snow icon only as a plausible structured city condition."""
    if not _SNOW_ICON_RE.search(clause) or not _STRUCTURED_WEATHER_LINE_RE.search(line):
        return False
    match = _LINE_TEMPERATURE_RE.search(line)
    if not match:
        return False
    temperatures = tuple(_number(value) for value in match.groups())
    valid_temperatures = tuple(value for value in temperatures if value is not None)
    # A decorative icon in a positive-temperature summer row is not enough to
    # publish a snow badge. An explicit snow/snowy word remains valid evidence.
    return bool(valid_temperatures) and max(valid_temperatures) <= 2.0


def _number(value: object) -> float | None:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _fmt(value: float, *, signed: bool = False) -> str:
    rendered = f"{value:.1f}".rstrip("0").rstrip(".")
    if signed and value > 0:
        return "+" + rendered
    return rendered


def _first_match(pattern: re.Pattern[str], text: str) -> tuple[float, ...]:
    match = pattern.search(text)
    if not match:
        return ()
    values = tuple(_number(item) for item in match.groups())
    return tuple(value for value in values if value is not None)


def _factual_weather_analysis(message: str) -> tuple[dict[str, bool], dict[str, list[str]]]:
    """Parse explicit facts and retain the source lines that proved each flag."""
    explicit_storm = False
    actual_precipitation = False
    rain = False
    drizzle = False
    snow = False
    thunderstorm = False
    strong_wind = False
    max_gust: float | None = None
    evidence: dict[str, list[str]] = {
        "explicit_storm": [],
        "rain": [],
        "drizzle": [],
        "snow": [],
        "thunderstorm": [],
        "strong_wind": [],
        "precipitation": [],
    }

    def remember(kind: str, source_line: str) -> None:
        rendered = source_line.strip()
        if rendered and rendered not in evidence[kind]:
            evidence[kind].append(rendered)

    for raw_line in message.splitlines():
        clean_line = _HTML_TAG_RE.sub("", raw_line).strip()
        line = clean_line.lower()
        if not line or _EDITORIAL_LINE_RE.match(line) or _is_decorative_section_line(clean_line):
            continue

        # Gust value via the single shared parser (weather_text), counting only
        # "порыв …" — never average wind — so storm_gust below matches the other
        # layers exactly.
        gust = weather_text.extract_max_gust_ms(line)
        if gust is not None:
            max_gust = gust if max_gust is None else max(max_gust, gust)
        # strong_wind is a softer "notable wind" cue (>=12 м/с) and can begin
        # well below the storm threshold — it must never stand in for
        # storm_gust, which is a strict >=STORM_GUST_MS test derived below.
        if (gust is not None and gust >= 12) or _STRONG_WIND_RE.search(line):
            strong_wind = True
            remember("strong_wind", clean_line)

        # Split into clauses (sentence punctuation, or ", но"/", а" joining two
        # independent statements) so a negation in one clause ("Шторма не будет
        # утром.", "Снега не будет утром.") cannot cancel a genuine confirmation
        # in a different clause on the same line ("Вечером ожидается шторм.").
        for raw_clause in _split_clauses(line):
            clause = raw_clause.strip()
            if not clause:
                continue

            # Storm ("шторм") and thunderstorm ("гроза"/⛈) are strictly
            # independent per clause: "Шторма не будет, гроза ожидается."
            # confirms thunderstorm ONLY (explicit_storm stays False); "Грозы
            # не будет, шторм ожидается." confirms the storm ONLY. Neither flag
            # raises the other — the umbrella "either severe phenomenon" case
            # is the separate derived `severe_weather` flag computed below.
            if _clause_has_confirmed_storm(clause):
                explicit_storm = True
                remember("explicit_storm", clean_line)
            if _thunderstorm_confirmed(clause):
                thunderstorm = True
                remember("thunderstorm", clean_line)

            drizzle_evidence = bool(_DRIZZLE_RE.search(clause))
            explicit_snow_word = bool(_SNOW_WORD_RE.search(clause))
            snow_evidence = explicit_snow_word or _structured_snow_icon_is_factual(line, clause)
            explicit_rain_evidence = bool(_RAIN_WORD_RE.search(clause) or _RAIN_ICON_RE.search(clause))
            showers_icon = bool(_SHOWERS_ICON_RE.search(clause))
            rain_evidence = explicit_rain_evidence or (
                showers_icon and not drizzle_evidence and not snow_evidence
            )
            precipitation_evidence = bool(_PRECIPITATION_RE.search(clause))

            clause_rain = _precip_group_confirmed("rain", clause, has_evidence=rain_evidence)
            clause_drizzle = _precip_group_confirmed("drizzle", clause, has_evidence=drizzle_evidence)
            clause_snow = _precip_group_confirmed("snow", clause, has_evidence=snow_evidence)
            clause_precipitation = _precip_group_confirmed(
                "precipitation", clause, has_evidence=precipitation_evidence
            )
            rain = rain or clause_rain
            drizzle = drizzle or clause_drizzle
            snow = snow or clause_snow
            if clause_rain:
                remember("rain", clean_line)
            if clause_drizzle:
                remember("drizzle", clean_line)
            if clause_snow:
                remember("snow", clean_line)
            if clause_precipitation:
                remember("precipitation", clean_line)
            actual_precipitation = actual_precipitation or any(
                (clause_rain, clause_drizzle, clause_snow, clause_precipitation)
            )

    # Numeric storm scenario: gusts at/above the threshold are a storm even
    # when the word "шторм" never appears (e.g. "порывы до 16 м/с"). The
    # threshold is read live from weather_text so an env override + reload is
    # picked up here exactly as it is in format_v2/safe_test_post/post_kld.
    storm_gust = max_gust is not None and max_gust >= weather_text.STORM_GUST_MS
    # storm_badge is what drives the "ШТОРМОВОЕ ПРЕДУПРЕЖДЕНИЕ" cover fact:
    # a confirmed storm word OR a gust-threshold storm. thunderstorm alone
    # does NOT raise it (that is a lightning motif, not a storm warning).
    storm_badge = explicit_storm or storm_gust
    # severe_weather is the umbrella for the dramatic palette: storm word,
    # thunderstorm, or gust-threshold storm.
    severe_weather = explicit_storm or thunderstorm or storm_gust
    flags = {
        "explicit_storm": explicit_storm,
        "actual_precipitation": actual_precipitation,
        "rain": rain,
        "drizzle": drizzle,
        "snow": snow,
        "thunderstorm": thunderstorm,
        "storm_gust": storm_gust,
        "storm_badge": storm_badge,
        "severe_weather": severe_weather,
        "strong_wind": strong_wind,
    }
    return flags, evidence


def _factual_weather_truth(message: str) -> dict[str, bool]:
    """Parse explicit weather facts without promoting editorial advice to observations."""
    flags, _evidence = _factual_weather_analysis(message)
    return flags


def _precipitation_display(factual: Mapping[str, bool]) -> str:
    """Resolve one deterministic presentation without changing factual truth flags."""
    rain = bool(factual.get("rain"))
    drizzle = bool(factual.get("drizzle"))
    snow = bool(factual.get("snow"))
    if snow and rain:
        return "mixed_snow_rain"
    if snow and drizzle:
        return "snow_and_drizzle"
    if snow:
        return "snow"
    if rain and drizzle:
        return "rain_and_drizzle"
    if rain:
        return "rain"
    if drizzle:
        return "drizzle"
    if factual.get("actual_precipitation"):
        return "precipitation"
    return "none"


def _weather_flags(
    message: str,
    visibility_context: Mapping[str, Any] | None,
    *,
    post_type: str,
) -> dict[str, Any]:
    lowered = message.lower()
    condition = str((visibility_context or {}).get("visibility_condition") or "").strip().lower()
    factual, evidence = _factual_weather_analysis(message)
    weather_main = "unknown"
    try:
        from visual_context_kld import build_visual_context

        weather_main = build_visual_context(
            message,
            post_type=post_type,
            visibility_context=visibility_context,
        ).weather_main
    except Exception:
        # The fallback cover must remain available even if optional visual parsing fails.
        weather_main = "unknown"
    if weather_main == "unknown" and factual["actual_precipitation"]:
        if factual["rain"]:
            weather_main = "rain"
        elif factual["drizzle"]:
            weather_main = "drizzle"
        elif factual["snow"]:
            weather_main = "snow"
    fog = condition in {"dense_fog", "fog", "mist"}
    dust = condition == "dust_haze"
    mixed = condition == "mixed_visibility"
    reduced = condition == "reduced_visibility"
    if not condition:
        fog = "туман" in lowered and "без туман" not in lowered
        dust = "сухая дымка" in lowered
        mixed = "смесь влажной дымки" in lowered
        reduced = "видимость" in lowered and "снижен" in lowered
    return {
        "condition": condition or "clear",
        "weather_main": weather_main,
        "storm": factual["explicit_storm"],
        **factual,
        "evidence": evidence,
        "precipitation_display": _precipitation_display(factual),
        "fog": fog,
        "dust_haze": dust,
        "mixed_visibility": mixed,
        "reduced_visibility": reduced,
    }


def _evening_wind_hazard(message: str, reasons: list[str]) -> bool:
    """A typed non-wind warning is not itself evidence of a wind storm."""
    from format_v2 import _KLD_SEVERE_REASONS, _weather_only_lines, _is_water_sport_recommendation_line

    # Wind reasons have already passed the source's warning contract.
    if any(reason not in _KLD_SEVERE_REASONS for reason in reasons):
        return True
    for raw in _weather_only_lines(str(message or "").splitlines()):
        line = _HTML_TAG_RE.sub("", raw).strip()
        if line.startswith("#"):
            break
        if (_EDITORIAL_LINE_RE.match(line) or line.startswith(("💬", "✅"))
                or _is_water_sport_recommendation_line(line)):
            continue
        # Keep the actual reason, not the generic warning heading. Separate
        # confirmed storm clauses and measured gusts still retain priority.
        line = re.sub(r"^(?:⚠️?\s*)?штормовое(?:\s+предупреждение)?\s*:\s*", "", line, flags=re.I)
        # Only a factual gust segment (the source's own measurement syntax),
        # not a threshold or a negated/hedged prose mention, supplies wind.
        for part in re.split(r"•|,\s+", line):
            if not re.fullmatch(r"порыв\w*\s*(?:до\s*)?\d+(?:[.,]\d+)?\s*м\s*/\s*с\.?",
                                part.strip(), flags=re.I):
                continue
            gust = weather_text.extract_max_gust_ms(part)
            if gust is not None and gust >= weather_text.STORM_GUST_MS:
                return True
        if weather_text.has_confirmed_storm_word(line):
            return True
    return False


def extract_kld_cover_facts(
    message: str,
    *,
    post_type: str,
    visibility_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract at most three display facts without turning thresholds into measurements."""
    flags = _weather_flags(message, visibility_context, post_type=post_type)
    temperatures = _first_match(_CITY_TEMPERATURE_RE, message)

    wind_line = next(
        (line for line in message.splitlines() if "м/с" in line and ("Калининград" in line or "ветер" in line.lower())),
        "",
    )
    from format_v2 import _kld_evening_warning_reasons, _KLD_SEVERE_REASONS
    reasons = _kld_evening_warning_reasons(message) if post_type == "evening" else []
    if reasons:
        flags["hazard_reasons"] = reasons
        flags["wind_hazard"] = _evening_wind_hazard(message, reasons)
        # Warning wind/gust values are not the city's mean wind measurement.
        wind_line = next((line for line in message.splitlines()
                          if "Калининград" in line and "💨" in line), "")
    wind_range = _first_match(_WIND_RANGE_RE, wind_line)
    wind = _first_match(_WIND_RE, wind_line) if not wind_range else ()
    if reasons and not wind_range:
        wind = _first_match(re.compile(rf"💨\s*({_NUMBER})\s*м/с"), wind_line)
    gust = _first_match(_GUST_RE, wind_line)
    sea = _first_match(_SEA_RE, message)
    wave = _first_match(_WAVE_RE, message)
    visibility_actual = None
    for key in ("current_visibility_m", "morning_min_visibility_m", "reported_visibility_m"):
        visibility_actual = _number((visibility_context or {}).get(key))
        if visibility_actual is not None:
            break

    facts: list[str] = []
    severe = [reason for reason in reasons if reason in _KLD_SEVERE_REASONS]
    if severe:
        # Keep the umbrella warning for mixed wind/precipitation events.
        # A specific event remains visible, even when wind is also severe.
        if any(reason not in _KLD_SEVERE_REASONS for reason in reasons):
            facts.append("ШТОРМОВОЕ ПРЕДУПРЕЖДЕНИЕ")
        facts.append(severe[0].upper() if len(severe) == 1 else "ОПАСНЫЕ ЯВЛЕНИЯ")
    elif flags["storm_badge"]:
        facts.append("ШТОРМОВОЕ ПРЕДУПРЕЖДЕНИЕ")
    elif flags["precipitation_display"] != "none":
        precipitation_facts = {
            "drizzle": "МОРОСЬ МЕСТАМИ",
            "rain": "ДОЖДЬ МЕСТАМИ",
            "rain_and_drizzle": "ДОЖДЬ И МОРОСЬ МЕСТАМИ",
            "snow": "СНЕГ МЕСТАМИ",
            "snow_and_drizzle": "СНЕГ И МОРОСЬ МЕСТАМИ",
            "mixed_snow_rain": "СНЕГ И ДОЖДЬ МЕСТАМИ",
            "precipitation": "ОСАДКИ МЕСТАМИ",
        }
        facts.append(precipitation_facts[str(flags["precipitation_display"])])
    elif flags["fog"]:
        facts.append("ТУМАН УТРОМ")
    elif flags["dust_haze"]:
        facts.append("СУХАЯ ДЫМКА")
    elif flags["mixed_visibility"]:
        facts.append("СМЕШАННАЯ ДЫМКА")
    elif flags["reduced_visibility"]:
        facts.append("ВИДИМОСТЬ УТРОМ СНИЖЕНА")

    if len(temperatures) == 2:
        facts.append(f"{_fmt(temperatures[0], signed=True)}° / {_fmt(temperatures[1], signed=True)}°")

    if wind or len(wind_range) == 2:
        wind_value = (
            f"{_fmt(wind_range[0])}–{_fmt(wind_range[1])}"
            if len(wind_range) == 2
            else _fmt(wind[0])
        )
        wind_fact = f"ВЕТЕР {wind_value} М/С"
        if gust:
            wind_fact += f" · ПОРЫВЫ {_fmt(gust[0])} М/С"
        facts.append(wind_fact)
    elif sea or wave:
        parts: list[str] = []
        if sea:
            parts.append(f"ВОДА {_fmt(sea[0])}°C")
        if wave:
            parts.append(f"ВОЛНА {_fmt(wave[0])} М")
        facts.append("БАЛТИКА · " + " · ".join(parts))

    facts = facts[:3]
    date_match = _DATE_RE.search(message)
    return {
        "renderer_version": RENDERER_VERSION,
        "post_type": post_type,
        "title": "КАЛИНИНГРАД ЗАВТРА" if post_type == "evening" else "КАЛИНИНГРАД СЕГОДНЯ",
        "date": date_match.group(1) if date_match else "",
        "facts": facts,
        "weather": flags,
        "actual_values": {
            "temp_max_c": temperatures[0] if len(temperatures) == 2 else None,
            "temp_min_c": temperatures[1] if len(temperatures) == 2 else None,
            "wind_mps": wind[0] if wind else None,
            "wind_min_mps": wind_range[0] if len(wind_range) == 2 else None,
            "wind_max_mps": wind_range[1] if len(wind_range) == 2 else None,
            "gust_mps": gust[0] if gust else None,
            "sea_temp_c": sea[0] if sea else None,
            "wave_m": wave[0] if wave else None,
            "visibility_m": visibility_actual,
        },
    }


def validate_kld_cover_semantics(
    message: str,
    cover_metadata: Mapping[str, Any],
    *,
    post_type: str,
    visibility_context: Mapping[str, Any] | None = None,
    presentation_kind: Literal["curated", "ai"] = "curated",
) -> dict[str, Any]:
    """Validate source facts; require scenario/asset eligibility only for curated covers.

    The caller selects the contract, never image metadata. AI mode is used only
    after the existing image content, dedup and applicable semantic QA gates.
    It does not certify pixels, and it cannot authorize a curated fallback.
    """
    if presentation_kind not in ("curated", "ai"):
        raise ValueError("unsupported KLD presentation kind")
    expected = extract_kld_cover_facts(
        message,
        post_type=post_type,
        visibility_context=visibility_context,
    )
    errors: list[str] = []
    actual_facts = list(cover_metadata.get("facts") or [])
    expected_facts = list(expected.get("facts") or [])
    if actual_facts != expected_facts:
        errors.append("display facts differ from deterministic source extraction")

    actual_weather = cover_metadata.get("weather")
    expected_weather = expected["weather"]
    if not isinstance(actual_weather, Mapping):
        errors.append("weather metadata is missing")
        actual_weather = {}
    truth_keys = (
        "weather_main",
        "explicit_storm",
        "actual_precipitation",
        "rain",
        "drizzle",
        "snow",
        "thunderstorm",
        "storm_gust",
        "storm_badge",
        "severe_weather",
        "strong_wind",
        "fog",
        "dust_haze",
        "mixed_visibility",
        "reduced_visibility",
        "precipitation_display",
        "hazard_reasons",
        "wind_hazard",
    )
    for key in truth_keys:
        if actual_weather.get(key) != expected_weather.get(key):
            errors.append(f"weather flag mismatch: {key}")

    if presentation_kind == "curated":
        scenario, _asset, pool = select_asset(expected, post_type=post_type, source_text=message)
        if expected_weather.get("hazard_reasons"):
            if cover_metadata.get("curated_scenario") != scenario:
                errors.append("typed hazard scenario mismatch")
            if cover_metadata.get("curated_asset_id") not in pool:
                errors.append("typed hazard asset mismatch")
        if (
            scenario == "winter_clear"
            or cover_metadata.get("curated_scenario") == "winter_clear"
            or cover_metadata.get("curated_asset_id") == "kld_winter_clear_01"
        ):
            if cover_metadata.get("curated_scenario") != scenario:
                errors.append("winter clear scenario mismatch")
            if cover_metadata.get("curated_asset_id") not in pool:
                errors.append("winter clear asset mismatch")
        if (
            scenario == "winter_partly_cloudy"
            or cover_metadata.get("curated_scenario") == "winter_partly_cloudy"
            or cover_metadata.get("curated_asset_id") == "kld_kant_cathedral_winter_mixed_01"
        ):
            if cover_metadata.get("curated_scenario") != scenario:
                errors.append("winter partly cloudy scenario mismatch")
            if cover_metadata.get("curated_asset_id") not in pool:
                errors.append("winter partly cloudy asset mismatch")
        if (
            scenario == "winter_overcast_landmark"
            or cover_metadata.get("curated_scenario") == "winter_overcast_landmark"
            or cover_metadata.get("curated_asset_id") == "kld_dona_tower_winter_cloudy_01"
        ):
            if cover_metadata.get("curated_scenario") != scenario:
                errors.append("winter landmark scenario mismatch")
            if cover_metadata.get("curated_asset_id") not in pool:
                errors.append("winter landmark asset mismatch")
        if (
            scenario == "winter_drizzle_landmark"
            or cover_metadata.get("curated_scenario") == "winter_drizzle_landmark"
            or cover_metadata.get("curated_asset_id") == "kld_kant_island_winter_evening_01"
        ):
            if cover_metadata.get("curated_scenario") != scenario:
                errors.append("winter drizzle landmark scenario mismatch")
            if cover_metadata.get("curated_asset_id") not in pool:
                errors.append("winter drizzle landmark asset mismatch")
    else:
        if any(key in cover_metadata for key in ("curated_scenario", "curated_asset_id", "curated_pool")):
            errors.append("curated metadata is not valid for AI presentation")
        # Do not let the absence of an atlas scenario turn a qualified image
        # into a presentation failure. Unknown sky alone is still insufficient;
        # independently confirmed hazards/visibility keep their existing priority.
        weather_main = expected_weather.get("weather_main")
        independent_event = any(expected_weather.get(key) for key in (
            "hazard_reasons", "explicit_storm", "thunderstorm", "storm_badge",
            "actual_precipitation", "fog", "mixed_visibility", "reduced_visibility",
            "strong_wind", "severe_weather",
        ))
        dry_states = ("clear", "partly_cloudy", "cloudy")
        event_states = ("unknown", "drizzle", "rain", "fog", "snow", "storm")
        # The general parser can classify a negated weather word as a wet or
        # hazardous state. Only the factual event flags can qualify that route.
        if weather_main not in dry_states and not (weather_main in event_states and independent_event):
            errors.append("AI presentation weather state not qualified")
        if "погодные данные неполные" in message.casefold() and not independent_event:
            errors.append("AI presentation weather data incomplete")

    actual_values = cover_metadata.get("actual_values")
    expected_values = expected["actual_values"]
    if not isinstance(actual_values, Mapping):
        errors.append("actual value metadata is missing")
        actual_values = {}
    for key, expected_value in expected_values.items():
        actual_value = actual_values.get(key)
        if isinstance(expected_value, (int, float)) or isinstance(actual_value, (int, float)):
            if (type(expected_value) not in (int, float) or type(actual_value) not in (int, float)
                    or not math.isfinite(expected_value) or not math.isfinite(actual_value)
                    or abs(float(expected_value) - float(actual_value)) > 0.01):
                errors.append(f"actual value mismatch: {key}")
        elif actual_value != expected_value:
            errors.append(f"actual value mismatch: {key}")

    evidence = expected_weather.get("evidence")
    evidence = dict(evidence) if isinstance(evidence, Mapping) else {}
    if actual_weather.get("evidence") != evidence:
        errors.append("weather source evidence mismatch")
    for flag in ("explicit_storm", "rain", "drizzle", "snow", "thunderstorm"):
        if expected_weather.get(flag) and not evidence.get(flag):
            errors.append(f"missing source evidence: {flag}")

    snow_evidence = [str(line) for line in evidence.get("snow") or []]
    if expected_weather.get("snow") and snow_evidence:
        explicit_snow = any(_SNOW_WORD_RE.search(line) for line in snow_evidence)
        plausible_structured_icon = any(
            _structured_snow_icon_is_factual(line.lower(), line.lower()) for line in snow_evidence
        )
        if not explicit_snow and not plausible_structured_icon:
            errors.append("snow is not supported by an explicit or structured weather fact")

    return {
        "valid": not errors,
        "errors": errors,
        "checked_facts": actual_facts,
        "expected_facts": expected_facts,
        "source_evidence": evidence,
        "precipitation_display": expected_weather.get("precipitation_display"),
    }




def render_kld_informative_cover(
    message: str,
    *,
    post_type: str,
    visibility_context: Mapping[str, Any] | None = None,
    output_path: str | Path = "outputs/kld_informative_cover.png",
    curated_asset_id: str | None = None,
) -> dict[str, Any]:
    """Render a deterministic curated 1080x1350 factual fallback with no external calls."""
    metadata = extract_kld_cover_facts(
        message,
        post_type=post_type,
        visibility_context=visibility_context,
    )
    return _render_curated_cover(
        metadata,
        post_type=post_type,
        source_text=message,
        output_path=output_path,
        asset_id=curated_asset_id,
    )


__all__ = [
    "RENDERER_VERSION",
    "extract_kld_cover_facts",
    "render_kld_informative_cover",
    "validate_kld_cover_semantics",
]

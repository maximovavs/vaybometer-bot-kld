#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FORMAT_V2 text transformer for Kaliningrad VayboMeter posts."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from kld_night_minimum import LINE_PREFIX as NIGHT_MINIMUM_PREFIX

from editorial_voice import (
    build_evening_human_line,
    build_morning_human_line,
    is_editorial_wind_significant,
)
from visibility_context import (
    visibility_air_penalty,
    visibility_condition_from_text,
    visibility_reason,
)
from weather_text import STORM_GUST_MS as _STORM_GUST_MS
from weather_text import clause_has_confirmed_storm as _clause_has_confirmed_storm
from weather_text import extract_max_average_wind_ms as _max_average_wind_ms
from weather_text import extract_max_gust_ms as _max_gust_ms
from weather_text import extract_max_wind_ms as _max_wind_ms
from weather_text import has_confirmed_storm_word as _has_explicit_storm_text
from weather_text import split_clauses as _split_storm_clauses


def _is_sep(line: str) -> bool:
    s = line.strip()
    return bool(s) and set(s) <= {"—", "-", "─"}


def _plain(line: str) -> str:
    return re.sub(r"</?b>", "", str(line or "")).strip()


def _fmt_num(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _date_from_title(text: str) -> str:
    m = re.search(r"\((\d{2}\.\d{2}\.\d{4})\)", text)
    return m.group(1) if m else ""


def _section_after(lines: list[str], marker: str) -> list[str]:
    out: list[str] = []
    capture = False
    for line in lines:
        if marker in line:
            capture = True
            continue
        if capture:
            if _is_sep(line):
                break
            if line.strip():
                out.append(line.strip())
    return out


def _section_between(lines: list[str], start_marker: str, stop_markers: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    capture = False
    for line in lines:
        if start_marker in line:
            capture = True
            out.append(line.strip())
            continue
        if capture:
            if any(m in line for m in stop_markers):
                break
            if line.strip() and not _is_sep(line):
                out.append(line.strip())
    return out


def _first_line_starts(lines: list[str], prefixes: tuple[str, ...]) -> str:
    for line in lines:
        s = line.strip()
        if s.startswith(prefixes):
            return s
    return ""


def _first_line_contains(lines: list[str], word: str) -> str:
    for line in lines:
        s = line.strip()
        low = s.lower()
        if s.startswith("#"):
            break
        if "доброе утро" in low or s.startswith("🌾"):
            continue
        if not (s.startswith("⚠️") or "предупреждение" in low):
            continue
        if word.lower() not in low or "погода на завтра" in low:
            continue
        # Clause-aware: a negation/hedge in one clause of the line must not
        # discard a genuine confirmation in another clause, e.g. "Риск шторма
        # невысок, но штормовое предупреждение действует у моря."
        if any(_clause_has_confirmed_storm(clause) for clause in _split_storm_clauses(s)):
            return s
    return ""


# These are the atomic reasons emitted by the KLD evening weather builder.
# Do not interpret free-form, negated or hedged mentions as confirmed warnings.
_KLD_SEVERE_REASONS = frozenset({
    "гроза", "гроза с градом", "сильный дождь", "сильный ливень",
    "сильный снег", "сильный снежный ливень",
    "ледяная морось", "сильная ледяная морось",
    "ледяной дождь", "сильный ледяной дождь",
})
_KLD_SEVERE_SCORE = "✨ VayboMeter завтра: н/д — опасные погодные явления."
_KLD_SEVERE_PLAN = (
    "✅ План завтра: при опасных явлениях отложите прогулки и выходы на воду; "
    "проверьте актуальные предупреждения."
)


def _kld_warning_line_reasons(line: str) -> list[str]:
    match = re.fullmatch(
        r"⚠️?\s+Штормовое(?:\s+предупреждение)?\s*:\s*(.+?)\.?",
        _plain(line), flags=re.I,
    )
    if not match:
        return []
    reasons = re.split(r",\s+", match.group(1).lower())
    # The complete list must match the source grammar; a comma in uncertain
    # prose (e.g. "гроза, вероятно, не ожидается") is not a reason separator.
    if not all(
        reason in _KLD_SEVERE_REASONS
        or re.fullmatch(r"(?:ветер|порывы) до \d+(?:[.,]\d+)? м/с", reason)
        for reason in reasons
    ):
        return []
    return reasons


def _kld_evening_warning_reasons(text: str) -> list[str]:
    reasons: list[str] = []
    for line in _weather_only_lines(str(text or "").splitlines()):
        s = _plain(line)
        if s.startswith("#"):
            break
        reasons.extend(_kld_warning_line_reasons(s))
        # The main city's structured condition is forecast evidence too.
        # Do not infer a regional hazard from editorial or astro prose.
        if re.match(r"^(?:Погода:\s*)?(?:🏙️?\s*)?Калининград\s*[:—–]", s, re.I):
            for part in s.split("•")[1:]:
                condition = re.sub(r"^(?:⛈️?|🌧️?|🌦️?|❄️?|🌨️?)\s*", "", part.strip().lower())
                if condition in _KLD_SEVERE_REASONS:
                    reasons.append(condition)
    return list(dict.fromkeys(reasons))


def _preserve_kld_evening_warning(text: str, source: str = "") -> str:
    reasons = list(dict.fromkeys(
        _kld_evening_warning_reasons(source) + _kld_evening_warning_reasons(text)
    ))
    if not reasons:
        return text
    # Numeric comfort scores and generic editorial optimism cannot override a
    # confirmed hazard. Keep independent weather facts, explicit STOPs and astro.
    prefixes = (
        "✨ VayboMeter", "🧭 Главное завтра:", "⚠️ Главный нюанс:", "⚠️ Нюанс:",
        "💬 Настрой на завтра:", "💬 По-человечески:", "🎯 Уверенность:",
        "🎯 <b>Уверенность", "📌 <b>Вывод", "📌 Вывод", "✅ План завтра:", "✅ План:",
    )
    out: list[str] = []
    for line in str(text or "").splitlines():
        s = line.strip()
        if _kld_warning_line_reasons(s) or s.startswith(prefixes):
            continue
        if "Отлично" in s and _is_water_sport_recommendation_line(s):
            continue
        if s.startswith("🛶 SUP: на открытой воде не рекомендован"):
            line = "🛶 SUP: выход не рекомендован при опасных явлениях; проверьте предупреждения и фактические условия."
        out.append(line)
    title_at = next((i + 1 for i, line in enumerate(out) if line.strip().startswith("<b>🌅")), 0)
    incomplete = "⚠️ Погодные данные на завтра неполные." in str(text or "")
    score = (
        "✨ VayboMeter завтра: н/д — недостаточно погодных данных."
        if incomplete else _KLD_SEVERE_SCORE
    )
    out[title_at:title_at] = [
        score, "⚠️ Штормовое предупреждение: " + ", ".join(reasons) + ".",
    ]
    tag_at = next((i for i, line in enumerate(out) if line.strip().startswith("#")), len(out))
    out.insert(tag_at, _KLD_SEVERE_PLAN)
    return "\n".join(out).strip()


def _normalize_weather_line(line: str) -> str:
    s = str(line or "").strip()
    s = re.sub(r"\s*•\s*[—-]\s*•\s*", " • ", s)
    s = re.sub(r"\s*•\s*[—-]\s*(?=•|$)", "", s)
    s = re.sub(r"\bпорывы\s+до\s+(\d+)\s*м/с\s*(\d+)\s*м/с\b", r"порывы до \1\2 м/с", s, flags=re.I)
    s = re.sub(r"\bпорывы\s*[—-]\s*(\d+(?:[\.,]\d+)?)(?![\d\.,])(?:\s*м/с)?", r"порывы до \1 м/с", s, flags=re.I)
    s = re.sub(r"\bпорывы\s+до\s+(\d+(?:[\.,]\d+)?)(?![\d\.,])(?:\s*м/с)?", r"порывы до \1 м/с", s, flags=re.I)
    s = re.sub(r"[💧🔷🔹]\s*(?=\d{3,4}\s*гПа)", "давл. ", s, flags=re.I)
    s = re.sub(r"[💧🔷🔹]\s*давл\.", "давл.", s, flags=re.I)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _city_line(lines: list[str], city: str) -> str:
    for line in lines:
        p = _plain(line)
        if p.startswith((f"Погода: 🏙️ {city}", f"Погода: 🏙 {city}")):
            return _normalize_weather_line(line.strip().replace("Погода: ", ""))
        if p.startswith((f"🏙️ {city}:", f"🏙 {city}:", f"{city}:", f"🏙️ {city} —", f"🏙 {city} —")):
            return _normalize_weather_line(line.strip())
    return ""


def _astro(lines: list[str]) -> list[str]:
    out: list[str] = []
    capture = False
    for line in lines:
        s = line.strip()
        if "Астрособытия" in s:
            capture = True
            continue
        if not capture:
            continue
        if _is_sep(s) or s.startswith(("🧲", "🧪", "🔎", "✅ Сегодня", "#")):
            break
        if s.startswith(("•", "🌙", "🌕", "🌔", "🌖", "✅", "💚", "⚫", "⚠️", "➿", "✨")):
            out.append(s)
    return out


_ASTRO_SECTION_HEADERS = (
    "📻 <b>Астрособытия",
    "🌇 <b>Солнце, Луна и ритм",
    "☀️ <b>Солнце, Луна и ритм",
    "🌙 <b>Астроритм",
)
_ASTRO_SECTION_END_PREFIXES = (
    "🧲",
    "🧪",
    "🌍",
    "💱",
    "✅ Сегодня",
    "✅ План:",
    "✅ <b>Рекомендации",
    "📌 <b>Вывод",
    "#",
)


def _weather_only_lines(lines: list[str]) -> list[str]:
    """Project source text to factual non-astro lines for weather decisions."""
    out: list[str] = []
    in_astro = False
    for line in lines:
        s = line.strip()
        if "Астрособытия" in s or s.startswith(_ASTRO_SECTION_HEADERS):
            in_astro = True
            continue
        if in_astro:
            if _is_sep(s) or s.startswith(_ASTRO_SECTION_END_PREFIXES):
                in_astro = False
            else:
                continue
        out.append(line)
    return out


def _is_moon_phase_line(line: str) -> bool:
    s = _plain(line)
    if not s.startswith(("🌙", "🌑", "🌒", "🌓", "🌔", "🌕", "🌖", "🌗", "🌘")):
        return False
    if re.search(r"\(\d{1,3}%\)", s):
        return True
    if any(word in s.lower() for word in ("луна", "серп", "четверть", "полнолу", "новолу", "растущ", "убыва")):
        return True
    return bool(re.search(r"[♈♉♊♋♌♍♎♏♐♑♒♓]", s))


def _sentence(text: str) -> str:
    s = re.sub(r"^[^0-9A-Za-zА-Яа-яЁё]+", "", _plain(text))
    s = re.sub(r"^(?:В целом|Астроритм|Сегодня)\s*:\s*", "", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" .;—-")
    if not s:
        return ""
    return s[0].upper() + s[1:] + "."


def _moon_line(line: str) -> str:
    s = _plain(line)
    s = re.sub(r"^🌙\s*", "", s).strip()
    s = re.sub(r"^[🟡⚪⚫️🌑🌒🌓🌔🌕🌖🌗🌘]\s*", "", s).strip()
    pct = ""
    m_pct = re.search(r"\((\d{1,3}%)\)", s)
    if m_pct:
        pct = m_pct.group(1)
        s = (s[:m_pct.start()] + s[m_pct.end():]).strip()
    m_sign = re.search(r"([♈♉♊♋♌♍♎♏♐♑♒♓](?:\s+[А-Яа-яЁё]+)?)", s)
    sign = m_sign.group(1).strip() if m_sign else ""
    phase = (s[:m_sign.start()] + s[m_sign.end():]).strip() if m_sign else s
    phase = re.sub(r"\s*[•,]\s*$", "", phase).strip()
    phase = re.sub(r"\s+,", ",", phase)
    phase_low = phase.lower()
    if pct:
        pct_num_match = re.search(r"\d{1,3}", pct)
        pct_num = int(pct_num_match.group(0)) if pct_num_match else 0
    else:
        pct_num = 0
    if "полнолу" in phase_low:
        moon_emoji = "🌕"
        phase_text = "Почти полная Луна" if 90 <= pct_num < 97 else "Полнолуние"
    elif "новолу" in phase_low:
        moon_emoji = "🌑"
        phase_text = "Новолуние"
    elif "растущ" in phase_low and "серп" in phase_low:
        moon_emoji = "🌒"
        phase_text = "Растущий серп"
    elif "растущ" in phase_low:
        moon_emoji = "🌔"
        phase_text = phase
    elif "последн" in phase_low and "четверт" in phase_low:
        moon_emoji = "🌗"
        phase_text = phase
    elif "убыва" in phase_low and "серп" in phase_low:
        moon_emoji = "🌘"
        phase_text = phase
    elif "убыва" in phase_low:
        moon_emoji = "🌖"
        phase_text = phase
    else:
        moon_emoji = "🌙"
        phase_text = phase
    detail = phase_text
    if sign:
        detail += f" в {sign}"
    if pct:
        detail += f" — {pct} освещённости."
    return f"{moon_emoji} {detail}".strip()


def _astro_plus(moon: str, details: list[str]) -> str:
    useful = [
        _sentence(x)
        for x in details
        if x.strip().startswith(("•", "💚"))
        and not re.search(r"отлож|избег|неблагоприят|⛔", x, flags=re.I)
    ]
    useful = [x.rstrip(".") for x in useful if x]
    useful = [(x[0].lower() + x[1:]) if x and x[0].isalpha() else x for x in useful]
    sign_map = {
        "♍": "порядок, здоровье и аккуратное планирование",
        "Дева": "порядок, здоровье и аккуратное планирование",
        "♌": "творчество, самопрезентация и тёплое общение",
        "Лев": "творчество, самопрезентация и тёплое общение",
        "♋": "дом, восстановление и семья",
        "Рак": "дом, восстановление и семья",
        "♎": "баланс, красота и договорённости",
        "Весы": "баланс, красота и договорённости",
    }
    plus = next((value for key, value in sign_map.items() if key in moon), None)
    if useful:
        directions = useful[:2]
        if len(directions) < 2 and plus:
            directions.append(plus)
        return "💚 В плюсе: " + "; ".join(directions) + "."
    return f"💚 В плюсе: {plus or 'спокойные планы, восстановление и прогулки'}."


def _normalize_voc_line(line: str, date_s: str = "") -> str:
    s = str(line or "").strip()
    if not s:
        return ""
    s = re.sub(r"^⚫️?\s*", "⚫️ ", s)
    s = re.sub(r"^⚫️\s*VoC\s*:", "⚫️ VoC:", s, flags=re.I)
    m = re.search(r"(?<!\d)(\d{2}:\d{2})\s*[–-]\s*(\d{2}:\d{2})(?!\d)", s)
    if not m or not date_s:
        return s
    start_t, end_t = m.group(1), m.group(2)
    if end_t > start_t:
        return s
    dm = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", date_s)
    if not dm:
        return s
    import datetime as _dt

    base = _dt.date(int(dm.group(3)), int(dm.group(2)), int(dm.group(1)))
    end_date = base + _dt.timedelta(days=1)
    interval = f"{base:%d.%m} {start_t}–{end_date:%d.%m} {end_t}"
    suffix = s[m.end():].strip()
    if suffix in ("", "."):
        suffix = "."
    elif not suffix.startswith(("—", "-", "–")):
        suffix = " " + suffix
    else:
        suffix = " " + suffix
    return f"⚫️ VoC: {interval}{suffix}"


def _astro_block(lines: list[str], *, morning: bool, date_s: str = "") -> list[str]:
    details = _astro(lines)
    sunset = next((x.strip() for x in lines if x.strip().startswith("🌇 Закат")), "")
    sunrise = next((x.strip() for x in lines if x.strip().startswith("🌅 Рассвет")), "")
    moon_source = next((x for x in details if _is_moon_phase_line(x.strip())), "")
    if not (sunrise or sunset or moon_source or details):
        return []

    title = "🌇 <b>Солнце, Луна и ритм дня</b>" if morning else "🌇 <b>Солнце, Луна и ритм завтрашнего дня</b>"
    out = [title]
    if not morning and sunrise:
        out.append(sunrise)
    if sunset:
        out.append(sunset)
    moon = _moon_line(moon_source) if moon_source else ""
    if moon:
        out.append(moon)

    plus_source = next((x.strip() for x in details if x.strip().startswith("💚 В плюсе:")), "")
    illumination_source = next(
        (x.strip() for x in details if x.strip().startswith("✨") and re.search(r"%|освещ", x, flags=re.I)),
        "",
    )
    general_source = next((x.strip() for x in details if "Общий фон" in x), "")
    period_source = next((x.strip() for x in details if x.strip().startswith("🌙 В этот период")), "")
    voc_source = next((x.strip() for x in details if x.strip().startswith("⚫") and not _is_noop_voc(x)), "")
    if voc_source:
        voc_source = _normalize_voc_line(voc_source, date_s)
    if illumination_source and illumination_source not in out:
        out.append(illumination_source)
    if general_source and general_source not in out:
        out.append(general_source)
    if plus_source:
        out.append(plus_source)
    else:
        out.append(_astro_plus(moon, [x for x in details if x != moon_source]))
    if not morning:
        if voc_source and voc_source not in out and len(out) < 8:
            out.append(voc_source)
        if period_source and period_source not in out and len(out) < 8:
            out.append(period_source)
        return out[:8]

    extras = (period_source, voc_source)
    for extra in extras:
        if extra and extra not in out and len(out) < 7:
            out.append(extra)
    return out[:8]


def _is_noop_voc(line: str) -> bool:
    s = _plain(line)
    m = re.search(r"VoC:?\s*(\d{2}:\d{2})\s*[–-]\s*(\d{2}:\d{2})", s, flags=re.I)
    return bool(m and m.group(1) == m.group(2))


def _tips_fallback(has_storm: bool, has_rain: bool) -> list[str]:
    if has_storm:
        return [
            "🧥 У моря — ветровка/капюшон.",
            "🌊 Открытые пирсы лучше пропустить.",
        ]
    if has_rain:
        return [
            "☔ Возьми зонт или дождевик.",
            "👟 Обувь лучше закрытая.",
        ]
    return [
        "🧥 У моря пригодится лёгкая ветровка.",
        "🚶 Прогулки лучше по защищённым от ветра маршрутам.",
    ]


def _recommendations(lines: list[str], has_storm: bool, has_rain: bool) -> list[str]:
    """Use deterministic weather-specific recommendations."""
    return _tips_fallback(has_storm, has_rain)


def _soften_sea_lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        s = line.strip()
        if _is_water_sport_recommendation_line(s):
            continue
        parts = [part.strip() for part in s.split("•")]
        clean_parts: list[str] = []
        for part in parts:
            p = part.strip()
            water_match = re.fullmatch(r"🌊\s*(\d+(?:[\.,]\d+)?)(?:\s*°?\s*C)?", p, flags=re.I)
            if water_match:
                p = f"🌊 {_fmt_num(float(water_match.group(1).replace(',', '.')))}°C"
            wave_match = re.fullmatch(r"(\d+(?:[\.,]\d+)?)\s*м", p, flags=re.I)
            if wave_match:
                p = f"волна {_fmt_num(float(wave_match.group(1).replace(',', '.')))} м"
            clean_parts.append(p)
        out.append(" • ".join(part for part in clean_parts if part))
    return out


def _is_water_sport_recommendation_line(line: str) -> bool:
    s = str(line or "").strip()
    low = s.lower()
    if not any(word in low for word in ("sup", "сап", "сёрф", "серф", "кайт", "винг", "винд", "гидрокостюм", "shorty")):
        return False
    return bool(re.search(r"^(?:[🏄🛶🧜‍♂️⚠️✅]|[-•])|Отлично:|SUP:|С[ёе]рф:|Кайт|Винг|Винд", s, flags=re.I))


def _range_from_values(values: list[float]) -> tuple[float, float] | None:
    if not values:
        return None
    return min(values), max(values)


def _format_measure_range(bounds: tuple[float, float] | None, unit: str) -> str:
    if not bounds:
        return ""
    low, high = bounds
    if round(low, 1) == round(high, 1):
        return f"{_fmt_num(low)} {unit}"
    return f"{_fmt_num(low)}–{_fmt_num(high)} {unit}"


def _wave_range_m(text: str) -> tuple[float, float] | None:
    values: list[float] = []
    for m in re.finditer(r"(\d+(?:[\.,]\d+)?)\s*[–—-]\s*(\d+(?:[\.,]\d+)?)\s*м(?!\s*/\s*с)", text, flags=re.I):
        for raw in (m.group(1), m.group(2)):
            try:
                values.append(float(raw.replace(",", ".")))
            except Exception:
                pass
    for m in re.finditer(r"(?<!/)(\d+(?:[\.,]\d+)?)\s*м(?!\s*/\s*с)", text, flags=re.I):
        try:
            value = float(m.group(1).replace(",", "."))
        except Exception:
            continue
        if 0 <= value <= 5:
            values.append(value)
    return _range_from_values(values)


def _water_range_c(text: str) -> tuple[float, float] | None:
    values: list[float] = []
    for m in re.finditer(r"🌊\s*(\d+(?:[\.,]\d+)?)(?:\s*°?\s*C)?", text, flags=re.I):
        try:
            value = float(m.group(1).replace(",", "."))
        except Exception:
            continue
        if 5 <= value <= 30:
            values.append(value)
    return _range_from_values(values)


# "опасн" must start a word: inside "безопасность" (the neutral "safety not
# confirmed" note) it is not a STOP. "небезопасно" / "не безопасно" still are.
_KLD_SPORT_STOP_RE = (
    r"не\s+рекоменд\w*|лучше отложить|не выходить|запрещ|"
    r"(?<![а-яё])опасн|(?<![а-яё])не\s*безопасн"
)


def _common_sup_water_line(lines: list[str], *, has_storm: bool = False) -> str:
    raw_text = "\n".join(lines)
    text = "\n".join(line for line in lines if not _is_water_sport_recommendation_line(line))
    has_water_sport = re.search(r"\b(?:SUP|САП|Кайт|Винг|Винд|С[ёе]рф)\b|гидрокостюм|шорти|shorty", raw_text, flags=re.I)
    if not has_water_sport:
        return ""
    # Only a city-level text forecast reaches this formatter. It has no
    # authenticated spot orientation, time-aligned wind/gust/wave/swell or
    # thunder evidence. Never convert surviving wave numbers into a new
    # positive sport recommendation after upstream safety sanitization.
    max_gust = _max_gust_ms(text)
    stormy = has_storm or (isinstance(max_gust, (int, float)) and max_gust >= _STORM_GUST_MS)
    # A sport-specific STOP must not be promoted to an unrelated sport.
    stop_lines = []
    for line in lines:
        if not re.search(r"\b(?:SUP|САП|С[ёе]рф|Кайт|Винг|Винд)\b", line, flags=re.I):
            continue
        for clause in re.split(r"[;•]", line):
            if not re.search(_KLD_SPORT_STOP_RE, clause, flags=re.I):
                continue
            if re.search(r"\b(?:SUP|САП)\b", clause, flags=re.I):
                stop_lines.append("🛶 SUP: на открытой воде не рекомендован; рассматривать только защищённую акваторию после фактической проверки условий.")
            if re.search(r"\bС[ёе]рф\b", clause, flags=re.I):
                stop_lines.append("🏄 Сёрф: выход не рекомендован; проверьте предупреждения и фактические условия.")
            for sport in ("Кайт", "Винг", "Винд"):
                if re.search(rf"\b{sport}\b", clause, flags=re.I):
                    stop_lines.append(f"🪁 {sport}: выход не рекомендован; проверьте предупреждения и фактические условия.")
    if stormy:
        # Keep the existing general storm STOPs and any explicit wind-sport
        # STOPs that the sea-line sanitizer would otherwise remove.
        storm_lines = [
            "🏄 Сёрф: выход не рекомендован при неподтверждённой безопасности; проверьте предупреждения и фактические условия.",
            "🛶 SUP: на открытой воде не рекомендован; рассматривать только защищённую акваторию после фактической проверки условий.",
        ]
        storm_lines.extend(line for line in dict.fromkeys(stop_lines) if line.startswith("🪁 "))
        return "\n".join(storm_lines)
    neutral = (
        "🏄 Водные активности: безопасность SUP, сёрфа, кайта, винга и виндсёрфинга "
        "на конкретном споте не подтверждена; рекомендаций к выходу нет. "
        "Проверьте местный ветер, порывы, направление относительно берега, волны, грозу и время данных."
    )
    return "\n".join([*dict.fromkeys(stop_lines), neutral])


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    low = _plain(text).lower()
    return any(word in low for word in words)


def _max_temperature_c(text: str) -> float | None:
    values: list[float] = []
    for m in re.finditer(r"(-?\d+(?:[\.,]\d+)?)\s*/\s*-?\d+(?:[\.,]\d+)?\s*°C", text):
        try:
            values.append(float(m.group(1).replace(",", ".")))
        except Exception:
            continue
    return max(values) if values else None


def _morning_kaliningrad_temps(lines: list[str]) -> tuple[float | None, float | None]:
    weather = _city_line(lines, "Калининград")
    m = re.search(r"(-?\d+(?:[\.,]\d+)?)\s*/\s*(-?\d+(?:[\.,]\d+)?)\s*°", _plain(weather))
    if not m:
        return None, None
    try:
        return float(m.group(1).replace(",", ".")), float(m.group(2).replace(",", "."))
    except Exception:
        return None, None


def _city_temperature_pairs(lines: list[str] | str) -> list[tuple[str, float, float | None]]:
    source_lines = str(lines or "").splitlines() if isinstance(lines, str) else lines
    out: list[tuple[str, float, float | None]] = []
    seen: set[str] = set()
    for line in source_lines:
        p = _plain(line).lstrip("• ").strip()
        p = re.sub(r"^Погода:\s*", "", p, flags=re.I)
        p = re.sub(r"^\s*(?:[-–—*•]+|\d+[.)])\s*", "", p)
        p = re.sub(r"^[^A-Za-zА-Яа-яЁё]+", "", p).strip()
        m = re.match(
            r"(?P<city>[А-ЯЁA-Z][^:—\n]{1,40}?)(?:[:—-]|\s+)\s*"
            r"(?P<hi>-?\d+(?:[\.,]\d+)?)\s*/\s*(?P<lo>-?\d+(?:[\.,]\d+)?)\s*°?\s*C",
            p,
        )
        if not m:
            continue
        try:
            city = m.group("city").strip()
            key = city.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(
                (
                    city,
                    float(m.group("hi").replace(",", ".")),
                    float(m.group("lo").replace(",", ".")),
                )
            )
        except Exception:
            continue
    return out


def _normalize_city_temperature_pairs(values: object) -> list[tuple[str, float, float | None]]:
    out: list[tuple[str, float, float | None]] = []
    seen: set[str] = set()
    for item in values or []:  # type: ignore[union-attr]
        try:
            city = str(item[0]).strip()
            high = float(item[1])
            low = float(item[2]) if len(item) >= 3 and item[2] is not None else None
        except Exception:
            continue
        key = city.casefold()
        if not city or key in seen:
            continue
        seen.add(key)
        out.append((city, high, low))
    return out


def _format_region_temperature(value: float) -> str:
    return str(int(round(value))) if abs(value - round(value)) < 1e-9 else f"{value:.1f}".rstrip("0").rstrip(".")


def _region_tie_label(
    pairs: list[tuple[str, float, float | None]],
    target: float,
    value_index: int,
) -> str:
    cities = [item[0] for item in pairs if item[value_index] is not None and abs(float(item[value_index]) - target) < 1e-9]
    return ", ".join(cities[:2])


def _morning_region_context_from_pairs(values: object) -> str:
    pairs = _normalize_city_temperature_pairs(values)
    if len(pairs) < 2:
        return ""

    highs = [item[1] for item in pairs]
    warm_high = max(highs)
    cool_high = min(highs)
    has_day_contrast = abs(warm_high - cool_high) >= 0.1
    night_pairs = [item for item in pairs if item[2] is not None]
    cold_low = min(float(item[2]) for item in night_pairs) if len(night_pairs) >= 2 else None

    if not has_day_contrast:
        if len(night_pairs) < 2:
            return ""
        night_values = [float(item[2]) for item in night_pairs]
        if max(night_values) - min(night_values) < 0.1:
            return ""
        cold_cities = _region_tie_label(pairs, float(cold_low), 2)
        return (
            "🌡 По области: суточные максимумы почти одинаковые; "
            f"наименьший суточный минимум — {cold_cities} {_format_region_temperature(float(cold_low))}°."
        )

    warm_cities = _region_tie_label(pairs, warm_high, 1)
    cool_cities = _region_tie_label(pairs, cool_high, 1)
    day_part = (
        f"теплее всего — {warm_cities} {_format_region_temperature(warm_high)}°, "
        f"прохладнее — {cool_cities} {_format_region_temperature(cool_high)}°"
    )
    if cold_low is None:
        return f"🌡 По области: по суточным максимумам {day_part}."
    cold_cities = _region_tie_label(pairs, float(cold_low), 2)
    return (
        f"🌡 По области: по суточным максимумам {day_part}; наименьший суточный минимум — "
        f"{cold_cities} {_format_region_temperature(float(cold_low))}°."
    )


# _max_wind_ms / _max_gust_ms are imported from weather_text (the single shared
# parser). _max_wind_ms is the average/max wind for the softer windy /
# water-caution / comfort cues; _max_gust_ms counts only "порыв …" values and
# is the ONLY input to the storm-gust threshold — a strong average wind must
# never be read as a storm gust.


def _has_actual_precipitation(text: str) -> bool:
    plain = _plain(text)
    low = plain.lower()
    if re.search(r"\b(?:дождь|дождя|дождём|дождем|дожди|дождик|дождев\w*|морось|ливень|ливни|ливнев\w*)\b", low):
        return True
    for line in plain.splitlines():
        s = line.lower()
        if "осад" not in s:
            continue
        if re.search(
            r"(?:провер\w*|уточн\w*|вероятност\w*|возможны\s+ли)[^.\n;:]{0,45}осад|осад[^.\n;:]{0,45}(?:провер\w*|уточн\w*)",
            s,
            flags=re.I,
        ):
            continue
        if re.search(r"(?:местами|ожида\w*|пройдут|будут|возможны|прогнозируются)[^.\n;:]{0,35}осад", s, flags=re.I):
            return True
    return False


def _valid_best_window_line(line: str) -> str:
    s = str(line or "").strip()
    if not s.startswith(("🕘 Лучшее окно", "🕒 Лучшее окно")):
        return ""
    m = re.search(r"\b(\d{1,2}):(\d{2})\s*[–—-]\s*(\d{1,2}):(\d{2})\b", s)
    if not m:
        return ""
    start = int(m.group(1)) * 60 + int(m.group(2))
    end = int(m.group(3)) * 60 + int(m.group(4))
    if end <= start or end - start < 120:
        return ""
    return re.sub(r"^🕒", "🕘", s)


def _morning_score_label(score: float) -> str:
    if score >= 8.0:
        return "очень хороший"
    if score >= 7.0:
        return "хороший"
    if score >= 6.0:
        return "нормальный, с поправками"
    if score >= 5.0:
        return "неустойчивый"
    return "сложный"


def _morning_score_value(flags: dict[str, object]) -> float:
    tmax = flags.get("max_temp")
    gust = flags.get("gust")
    wind = flags.get("wind_ms")
    uv = flags.get("uv")
    score = 10.0
    if flags.get("rain"):
        score -= 1.6
    elif flags.get("drizzle"):
        score -= 1.0
    if isinstance(gust, (int, float)):
        if gust >= 13:
            score -= 2.0
        elif gust >= 10:
            score -= 1.3
        elif gust >= 8:
            score -= 0.8
    elif isinstance(wind, (int, float)):
        if wind >= 8:
            score -= 1.0
        elif wind >= 5:
            score -= 0.6
    if isinstance(tmax, (int, float)):
        if tmax >= 35:
            score -= 1.2
        elif tmax >= 30:
            score -= 0.6
        elif tmax <= 14:
            score -= 1.0
        elif tmax <= 17:
            score -= 0.7
        elif tmax <= 21 and (flags.get("rain") or flags.get("drizzle")) and (flags.get("windy")):
            score -= 0.7
    if isinstance(uv, (int, float)) and uv >= 6:
        score -= 0.3
    score -= visibility_air_penalty(
        flags.get("visibility_condition", "clear"),
        flags.get("air_penalty", 0.0),
    )
    return max(1.0, min(10.0, score))


def _morning_score_reason(flags: dict[str, object], score: float) -> str:
    visibility = str(flags.get("visibility_condition") or "clear")
    if flags.get("rain") and flags.get("windy"):
        return "дождь и порывы снижают комфорт."
    if flags.get("rain"):
        return "дождь снижает комфорт."
    if flags.get("drizzle") and flags.get("windy"):
        return "морось и порывы снижают комфорт."
    if visibility != "clear":
        return visibility_reason(visibility) + "."
    if flags.get("heat") and flags.get("uv_high"):
        return "с оговорками; жара и высокий УФ."
    if flags.get("heat"):
        return "с оговорками; жара."
    if flags.get("uv_high") and flags.get("heat_word_ok"):
        return "с оговорками; жара и высокий УФ."
    if flags.get("uv_high") and flags.get("warm_uv_day"):
        return "с оговорками; тёплый день и высокий УФ."
    if flags.get("uv_high"):
        return "с оговорками; высокий УФ."
    if flags.get("windy"):
        gust = flags.get("gust")
        if is_editorial_wind_significant(gust_ms=gust):
            return "порывы требуют поправки на маршрут."
        return "ветер требует поправки на маршрут."
    return _morning_score_label(score) + "."


def _clean_storm_warning_line(line: str) -> str:
    s = _plain(line)
    s = re.sub(r"^⚠️?\s*", "", s).strip()
    s = re.sub(r"^Предупреждение\s*:?\s*", "", s, flags=re.I)
    s = re.sub(r"^Штормовое(?:\s+предупреждение)?\s*:?\s*", "", s, flags=re.I).strip()
    gusts = [float(x.replace(",", ".")) for x in re.findall(r"порыв\w*\s*(?:до\s*)?(\d+(?:[\.,]\d+)?)\s*м/с", s, flags=re.I)]
    if gusts:
        return f"⚠️ Штормовое предупреждение: порывы до {_fmt_num(max(gusts))} м/с."
    detail = s.strip(" .")
    if not detail:
        return "⚠️ Штормовое предупреждение."
    detail = detail[0].lower() + detail[1:] if detail[0].isalpha() else detail
    return f"⚠️ Штормовое предупреждение: {detail}."


_KLD_MORNING_STORM_CAUTION = (
    "⚠️ По прогнозу: штормовые условия; на побережье и открытых участках нужна осторожность."
)


def _kld_morning_source_alert(line: str) -> str:
    """Accept only the existing deterministic forecast warning grammars."""
    reasons = _kld_warning_line_reasons(line)
    if reasons:
        return "⚠️ Штормовое предупреждение: " + ", ".join(reasons) + "."
    match = re.fullmatch(
        r"⚠️?\s+Штормовое(?:\s+предупреждение)?\s*:\s*(.+?)\.?",
        _plain(line), flags=re.I,
    )
    if not match:
        return ""
    # Morning collector grammar: preserve every independently emitted reason.
    parts = re.split(r";\s*", match.group(1))
    if not all(re.fullmatch(
        r"(?:ветер:\s*)?порывы до \d+(?:[.,]\d+)? м/с|"
        r"дождь до \d+(?:[.,]\d+)? мм/ч|гроза до \d+(?:[.,]\d+)?%",
        part, flags=re.I,
    ) for part in parts):
        return ""
    return "⚠️ Штормовое предупреждение: " + "; ".join(
        re.sub(r"^ветер:\s*", "", part, flags=re.I) for part in parts
    ) + "."


def _preserve_kld_morning_warning(text: str, source: str) -> str:
    """Retain source alerts separately from visibility/editorial nuance."""
    source_lines = [line.strip() for line in str(source or "").splitlines() if line.strip()]
    warnings: list[str] = []
    variants: set[str] = set()
    for line in _weather_only_lines(source_lines):
        warning = _kld_morning_source_alert(line)
        if warning:
            warnings.append(warning)
            variants.update((_plain(line), warning, _clean_storm_warning_line(line)))
    if not warnings:
        # Legacy summary is a deterministic collector field. The lower storm
        # classification is not the higher alert threshold, nor an official alert.
        # Require the exact summary immediately before the collector's Today line.
        for line, following in zip(source_lines, source_lines[1:]):
            if following.startswith("✅ Сегодня:") and re.fullmatch(
                r"🔎 Итого: воздух [^•]+ • шторм • Кр [^•]+", _plain(line)
            ):
                warnings.append(_KLD_MORNING_STORM_CAUTION)
                variants.add(_KLD_MORNING_STORM_CAUTION)
                break
    if not warnings:
        return text
    out = [line for line in str(text or "").splitlines() if _plain(line) not in variants]
    at = next((i + 1 for i, line in enumerate(out) if line.strip().startswith("✨ VayboMeter")), min(1, len(out)))
    out[at:at] = list(dict.fromkeys(warnings))
    if any(warning != _KLD_MORNING_STORM_CAUTION for warning in warnings):
        # Only an explicit collector alert (existing ALERT_* thresholds) is a
        # confirmed hazard; the lower-tier caution keeps the normal editorial.
        out = _kld_morning_hazard_priority(out)
    return "\n".join(out).strip()


_KLD_MORNING_SEVERE_SCORE = "✨ VayboMeter: н/д — опасные погодные явления."
_KLD_MORNING_HAZARD_HUMAN = (
    "💬 По-человечески: по прогнозу опасная погода; выходы к морю и на открытые участки "
    "лучше отложить, обычные дела — только по необходимости и с запасом времени."
)
_KLD_MORNING_HAZARD_PLAN = (
    "✅ План: следить за обновлением предупреждения; прогулки и поездки к морю отложить; "
    "в дороге держать запас времени и дистанции."
)
# Phrases that present ordinary or outdoor activity as fine. Under a confirmed
# hazard they are dropped; independent facts (temperature, visibility, air) stay.
_KLD_HAZARD_REASSURING_RE = re.compile(
    r"комфортн\w*\s+для\s+обычных\s+дел|для\s+обычных\s+дел\s+нормально|"
    r"можно\s+планировать\s+свободн|без\s+(?:специальн|отдельн)\w*\s+погодн\w*\s+огранич|"
    r"благоприятн|не\s+отменяет\s+прогулк",
    re.I,
)
_KLD_HAZARD_OUTDOOR_ITEM_RE = re.compile(r"прогул|поездк|выход|спорт|пикник|пляж|\bмор[еяюь]", re.I)


def _kld_morning_hazard_priority(lines: list[str]) -> list[str]:
    """A confirmed forecast hazard outranks reassuring editorial and the practical plan."""
    out: list[str] = []
    seen_human = seen_plan = False
    for line in lines:
        s = line.strip()
        if s.startswith("✨ VayboMeter") and "/10" in s:
            # Same contract as the evening (_KLD_SEVERE_SCORE): a comfort score is
            # not published over a confirmed hazard. Not a re-scoring.
            out.append(_KLD_MORNING_SEVERE_SCORE)
            continue
        if s.startswith("💬 По-человечески:"):
            if not seen_human:
                out.append(_KLD_MORNING_HAZARD_HUMAN)
            seen_human = True
            continue
        if s.startswith("✅ План:"):
            if not seen_plan:
                # The missing-core fail-closed plan is already a check-first plan.
                out.append(line if _plain(s) == _plain(_KLD_MISSING_CORE_PLAN) else _KLD_MORNING_HAZARD_PLAN)
            seen_plan = True
            continue
        if s.startswith("💚 В плюсе:"):
            body = s[len("💚 В плюсе:"):].strip().rstrip(".")
            items = [x.strip() for x in re.split(r";\s*|,\s*|\s+и\s+", body) if x.strip()]
            kept = [x for x in items if not _KLD_HAZARD_OUTDOOR_ITEM_RE.search(x)]
            if len(kept) != len(items):
                if kept:
                    out.append("💚 В плюсе: " + "; ".join(kept) + ".")
                continue
        elif _KLD_HAZARD_REASSURING_RE.search(_plain(s)) and not s.startswith(
            ("⚠️ Штормовое предупреждение", "✨ VayboMeter")
        ):
            continue
        out.append(line)
    if not seen_plan:
        tag_at = next((i for i, line in enumerate(out) if line.strip().startswith("#")), len(out))
        out.insert(tag_at, _KLD_MORNING_HAZARD_PLAN)
    return out


def _evening_flags(lines: list[str], *, storm: str) -> dict[str, bool]:
    effective_lines = []
    for line in lines:
        if line.strip().startswith("#"):
            break
        effective_lines.append(line)
    text = "\n".join(effective_lines)
    max_temp = _max_temperature_c(text)
    max_wind = _max_average_wind_ms(text)
    # storm_gust keys on the actual gust ("порыв …"), never on average wind:
    # "ветер 16 м/с, порывы до 14 м/с" is NOT a storm (gust 14 < threshold).
    max_gust = _max_gust_ms(text)
    storm_gust = isinstance(max_gust, (int, float)) and max_gust >= _STORM_GUST_MS
    visibility_condition = visibility_condition_from_text(text)
    region_pairs = _city_temperature_pairs(effective_lines)
    region_highs = [item[1] for item in region_pairs]
    has_day_contrast = (
        len(region_highs) >= 2
        and abs(max(region_highs) - min(region_highs)) >= 0.1
    )
    return {
        "storm": bool(storm) or _has_explicit_storm_text(text) or storm_gust,
        "rain": _has_any(text, ("дожд", "морось", "ливн", "осад")),
        "temp_high": isinstance(max_temp, (int, float)) and max_temp >= 25,
        "temp_mild": isinstance(max_temp, (int, float)) and 18 <= max_temp < 25,
        "heat": isinstance(max_temp, (int, float)) and max_temp >= 35,
        "max_temp": max_temp,
        "max_wind": max_wind,
        "max_gust": max_gust,
        "storm_gust": storm_gust,
        "wind": (
            isinstance(max_gust, (int, float)) and max_gust >= 7
        ) or (
            isinstance(max_wind, (int, float)) and max_wind >= 3
        ),
        "waves": _has_any(text, ("волна", "волн", "🌊")) and _has_any(text, ("0.8 м", "0.9 м", "1.0 м", "1 м", "1.1 м", "1.2 м")),
        "contrast": has_day_contrast,
        "local": _has_any(text, ("локаль", "местами", "неравномер", "по области", "проверить утром")),
        "chill": _has_any(text, ("свеже", "холод", "прохлад", "ветровка")),
        "visibility_condition": visibility_condition,
        "visibility_alert": visibility_condition != "clear",
    }


def _evening_score_value(score_line: str) -> float | None:
    match = re.search(
        r"VayboMeter(?:\s+завтра)?\s*:\s*(\d+(?:[\.,]\d+)?)/10",
        str(score_line or ""),
        flags=re.I,
    )
    if not match:
        return None
    try:
        return float(match.group(1).replace(",", "."))
    except ValueError:
        return None


def _high_score_wind_only(flags: dict[str, bool], score_line: str) -> bool:
    score = _evening_score_value(score_line)
    return bool(
        isinstance(score, (int, float))
        and score >= 8.0
        and flags.get("wind")
        and not flags.get("storm")
        and not flags.get("rain")
        and not flags.get("heat")
        and not flags.get("visibility_alert")
        and not flags.get("waves")
    )


def _evening_main_scenario(flags: dict[str, bool], score_line: str) -> str:
    if _high_score_wind_only(flags, score_line):
        return "🧭 Главное завтра: хороший день для обычных дел и прогулок."
    if flags["storm"]:
        return "🧭 Главное завтра: неустойчивое погодное окно; береговые планы лучше держать гибкими."
    if flags.get("visibility_condition") in {"dense_fog", "fog"}:
        return "🧭 Главное завтра: ранним утром местами туман; после его рассеивания важнее ветер и осадки."
    if flags.get("visibility_alert"):
        return "🧭 Главное завтра: утром местами ухудшится дальняя видимость; днём ориентируйся на основной прогноз."
    if flags["heat"] and flags["wind"]:
        return "🧭 Главное завтра: днём жара, у воды — ветер; активность лучше утром/вечером."
    if flags["heat"]:
        return "🧭 Главное завтра: главный фактор — дневная жара, дела лучше сместить на утро и вечер."
    if flags["rain"] and flags["wind"]:
        return "🧭 Главное завтра: влажный и ветреный день, особенно заметный на побережье."
    if flags["rain"]:
        return "🧭 Главное завтра: осадки важнее средних температур — держи маршрут гибким."
    if flags["wind"]:
        return "🧭 Главное завтра: у воды главный фактор — ветер и порывы."
    if flags["contrast"]:
        return "🧭 Главное завтра: заметен контраст побережья, Калининграда и востока области."
    if flags["chill"]:
        return "🧭 Главное завтра: день ощущается свежим, особенно у открытой воды."
    return "🧭 Главное завтра: спокойный областной день без резких погодных акцентов."


def _evening_nuance(flags: dict[str, bool], has_sea: bool, has_region: bool) -> str:
    if flags["storm"]:
        # Report the actual gust ("порывы до N м/с"), not the average wind.
        gust = flags.get("max_gust")
        if isinstance(gust, (int, float)):
            return f"⚠️ Главный нюанс: на открытом берегу и пирсах порывы до {_fmt_num(gust)} м/с."
        return "⚠️ Главный нюанс: открытый берег, пирсы и водные активности — только после фактической проверки условий."
    if flags.get("visibility_condition") in {"dense_fog", "fog"}:
        return "⚠️ Главный нюанс: завтра утром осторожнее на дорогах, мостах и открытых участках у моря."
    if flags.get("visibility_condition") in {"mist", "reduced_visibility"}:
        return "⚠️ Нюанс: утром обзор местами короче обычного — на трассах лучше держать запас дистанции."
    if flags.get("visibility_condition") in {"dust_haze", "mixed_visibility"}:
        return "⚠️ Нюанс: утром воздух и дальняя видимость могут быть хуже обычного."
    if flags["heat"] and flags["wind"]:
        return ""
    if flags["rain"] and flags["wind"]:
        return "⚠️ Нюанс: у моря дождь и порывы ощущаются резче, чем в городе."
    if flags["rain"]:
        return "⚠️ Нюанс: дождь может идти неравномерно — лучше проверить радар утром."
    if flags["wind"] and has_sea:
        return "⚠️ Нюанс: на побережье ощущение меняют порывы, а не только градусы."
    if flags["waves"]:
        return "⚠️ Нюанс: волна и холодная вода важнее формальной температуры воздуха."
    return ""


def _evening_confidence_line(flags: dict[str, bool]) -> str:
    if flags["storm"] or flags["rain"] or flags["local"] or flags.get("visibility_alert"):
        max_temp = flags.get("max_temp")
        if isinstance(max_temp, (int, float)) and max_temp >= 28:
            temp_part = "температура высокая"
        elif isinstance(max_temp, (int, float)) and max_temp >= 24:
            temp_part = "температура тёплая"
        else:
            temp_part = "по температуре спокойно"
        return f"🎯 Уверенность: {temp_part}; осадки и условия у воды лучше проверить утром."
    return ""


def _evening_plan(flags: dict[str, bool], *, high_score_wind_only: bool = False) -> str:
    if high_score_wind_only:
        return "✅ План завтра: обычные дела и прогулки без специальных погодных ограничений."
    if flags["storm"]:
        return "✅ План завтра: короткий маршрут, непромокаемый слой и без риска на пирсах."
    if flags.get("visibility_condition") in {"dense_fog", "fog"}:
        return "✅ План завтра: утром учитывать плохую видимость; позже ориентироваться на ветер, осадки и температуру."
    if flags.get("visibility_condition") in {"mist", "reduced_visibility"}:
        return "✅ План завтра: утром оставить запас дистанции и времени; позже сверить ветер и осадки."
    if flags.get("visibility_condition") in {"dust_haze", "mixed_visibility"}:
        return "✅ План завтра: утром проверить воздух и дальность обзора; долгую прогулку скорректировать по факту."
    if flags["heat"] and flags["wind"]:
        return "✅ План завтра: основные дела утром/вечером, днём — тень и вода; у моря учитывать порывы."
    if flags["heat"]:
        return "✅ План завтра: активность утром/вечером, днём — вода, тень и паузы."
    if flags["rain"] and flags["wind"]:
        return "✅ План завтра: непромокаемый слой, закрытая обувь и запасной indoor-вариант."
    if flags["rain"]:
        return "✅ План завтра: зонт/дождевик и гибкое окно для прогулки."
    if flags["wind"]:
        return "✅ План завтра: у моря выбирать защищённые променады и сверить порывы утром."
    return "✅ План завтра: обычные дела и прогулки без специальных погодных ограничений."


def _limit_warm_cold(lines: list[str], per_group: int = 3) -> list[str]:
    out: list[str] = []
    item_count = 0
    in_group = False
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if "Тёплые города" in s or "Холодные города" in s:
            if "Холодные города" in s:
                s = "🌡 <b>Наименьшие суточные минимумы</b>"
            out.append(s)
            item_count = 0
            in_group = True
            continue
        if s.startswith("•"):
            if not in_group or item_count >= per_group:
                continue
            out.append(s)
            item_count += 1
            continue
        out.append(s)
    return out


def _hashtags(lines: list[str], fallback: str) -> str:
    for line in reversed(lines):
        s = line.strip()
        if s.startswith("#"):
            return s
    return fallback


def _morning_pick(lines: list[str], prefixes: tuple[str, ...]) -> list[str]:
    return [x.strip() for x in lines if x.strip().startswith(prefixes)]


def _first_morning_pick(lines: list[str], prefixes: tuple[str, ...]) -> str:
    picked = _morning_pick(lines, prefixes)
    return picked[0] if picked else ""


def _night_minimum_row(lines: list[str], title_date: str, *, morning: bool) -> str:
    rows = _morning_pick(lines, (NIGHT_MINIMUM_PREFIX,))
    if len(rows) != 1:
        return ""
    match = re.fullmatch(
        re.escape(NIGHT_MINIMUM_PREFIX)
        + r"(\d{2}\.\d{2}\.\d{4})–(\d{2}\.\d{2}\.\d{4}): "
          r"-?\d+(?:\.\d+)? °C \(воздух, по часовому прогнозу\)", rows[0],
    )
    if match is None:
        return ""
    try:
        start, end = (datetime.strptime(value, "%d.%m.%Y").date() for value in match.groups())
        target = datetime.strptime(title_date, "%d.%m.%Y").date()
        if end != start + timedelta(days=1) or target != (start if morning else end):
            return ""
    except (ValueError, OverflowError):
        return ""
    return rows[0]


def _clean_uv_line(line: str) -> str:
    s = str(line or "").strip()
    s = re.sub(r"^☀️\s*УФ:\s*", "☀️ УФ ", s)
    s = re.sub(r"\s*•\s*(Низкий|Умеренный|Средний|Высокий|Очень высокий):\s*", ": ", s, flags=re.I)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s


def _clean_kp_line(line: str) -> str:
    s = str(line or "").strip()
    m = re.search(r"\b(?:Кр|Kp)\s*[:=]?\s*(\d+(?:[\.,]\d+)?)", s, flags=re.I)
    kp = None
    if m:
        try:
            kp = float(m.group(1).replace(",", "."))
        except Exception:
            kp = None
    alert = bool(re.search(r"бур|шторм|возмущ|alert|storm", s, flags=re.I))
    if kp is not None:
        mood = "спокойно" if kp < 4 and not alert else "возмущённо"
        return f"🧲 Космопогода: {mood}, Kp {kp:.1f}."
    return "🧲 Космопогода: спокойно."


def _sensor_age_ok(text: str) -> bool:
    low = str(text or "").lower()
    m = re.search(r"(\d+(?:[\.,]\d+)?)\s*(?:мин|m|min)\b", low, flags=re.I)
    if m:
        try:
            return float(m.group(1).replace(",", ".")) <= 24 * 60
        except Exception:
            return False
    m = re.search(r"(\d+(?:[\.,]\d+)?)\s*(?:ч|час|часа|часов|h|hour)", low, flags=re.I)
    if m:
        try:
            return float(m.group(1).replace(",", ".")) <= 24
        except Exception:
            return False
    return bool(re.search(r"\b\d{1,2}:\d{2}\b|обнов|замер|🕓|timestamp|ts", low, flags=re.I))


def _clean_safecast_line(line: str) -> str:
    s = str(line or "").strip()
    low = s.lower()
    value_match = re.search(
        r"(\d+(?:[\.,]\d+)?)\s*(?:μsv/h|µsv/h|usv/h|мкзв/ч|мкз/ч)",
        low,
        flags=re.I,
    )
    baseline_match = re.search(
        r"(?:обычно|фон|baseline|норм(?:а|ально)?|референс|диапазон)[^\d]{0,24}"
        r"(\d+(?:[\.,]\d+)?)",
        low,
        flags=re.I,
    )
    has_unit = bool(re.search(r"μsv/h|µsv/h|usv/h|мкзв/ч|мкз/ч", low, flags=re.I))
    if not (value_match and has_unit and baseline_match and _sensor_age_ok(s)):
        return ""
    try:
        value = float(value_match.group(1).replace(",", "."))
        baseline = float(baseline_match.group(1).replace(",", "."))
    except Exception:
        return ""
    if re.search(r"critical|alert|опасн|🔴", low) and value >= 0.30:
        interpretation = "выше контрольного уровня; проверьте динамику и официальные сообщения"
    elif value - baseline >= 0.02:
        interpretation = "немного выше локального фона"
    elif baseline - value >= 0.02:
        interpretation = "ниже локального фона"
    else:
        interpretation = "около локального фона"
    return (
        f"🧪 Частный датчик радиации: {value:.2f} μSv/h, обычно {baseline:.2f} — "
        f"{interpretation}."
    )


def _clean_fx_line(line: str) -> str:
    s = str(line or "").strip()

    def repl(match: re.Match[str]) -> str:
        code = match.group(1)
        raw_value = match.group(2).replace(",", ".")
        arrow_delta = match.group(3)
        raw_delta = match.group(4)
        try:
            value = f"{float(raw_value):.2f}"
        except Exception:
            value = raw_value
        if arrow_delta:
            delta = arrow_delta.replace("−", "↓")
        elif raw_delta is None:
            delta = "→0.00"
        else:
            raw = raw_delta.replace("−", "-").replace(",", ".")
            try:
                d = float(raw)
                if d > 0:
                    delta = f"↑{abs(d):.2f}"
                elif d < 0:
                    delta = f"↓{abs(d):.2f}"
                else:
                    delta = "→0.00"
            except Exception:
                delta = raw_delta
        return f"{code} {value} ₽ {delta}"

    pattern = (
        r"\b(USD|EUR|CNY)\s*:?\s*(\d+(?:[\.,]\d+)?)\s*₽"
        r"(?:\s*([↑↓→][+-]?\d+(?:[\.,]\d+)?))?"
        r"(?:\s*\(([-−+]?\d+(?:[\.,]\d+)?)\))?"
    )
    cleaned = re.sub(pattern, repl, s)
    cleaned = cleaned.replace("−", "↓")
    cleaned = re.sub(r"\+\s*(\d)", r"↑\1", cleaned)
    cleaned = re.sub(r"^💱\s*Курсы(?:\s*\([^)]*\))?\s*:", "💱 Курсы:", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*•\s*", " · ", cleaned)
    return cleaned


def _clean_morning_weather_line(line: str) -> str:
    s = _normalize_weather_line(line)
    s = s.replace("🏙️", "🏙")
    s = re.sub(r"^🏙\s*Калининград:", "🏙 Калининград —", s)
    s = re.sub(r"^Калининград:", "🏙 Калининград —", s)
    return s


def _has_wind_claim(text: str) -> bool:
    return bool(re.search(r"\bветер\w*|\bпорыв\w*", _plain(text), flags=re.I))


def _clean_evening_score_line(line: str, flags: dict[str, bool]) -> str:
    s = str(line or "").strip()
    if flags.get("storm"):
        if flags.get("storm_gust") and flags.get("rain"):
            replacement = "— неустойчивый день: локальные осадки и штормовые порывы."
        elif flags.get("storm_gust"):
            replacement = "— день с повышенной осторожностью: штормовые порывы."
        elif flags.get("rain") and flags.get("wind"):
            replacement = "— неустойчивый день: локальные осадки и порывы у моря."
        else:
            replacement = "— день с повышенной осторожностью: ветер у воды."
        s = re.sub(r"—\s*[^.\n]*\.?", replacement, s, flags=re.I)
    elif flags.get("heat") and flags.get("wind"):
        s = re.sub(r"—\s*отлично\b[^.\n]*\.?", "— жарко; у моря порывы.", s, flags=re.I)
        s = re.sub(r"—\s*хорошо\b[^.\n]*\.?", "— жарко; у моря порывы.", s, flags=re.I)
    elif flags.get("heat"):
        s = re.sub(r"—\s*отлично\b[^.\n]*\.?", "— днём жарко; активность лучше утром/вечером.", s, flags=re.I)
    elif _high_score_wind_only(flags, s):
        score = _evening_score_value(s)
        if isinstance(score, (int, float)):
            s = re.sub(r"—\s*[^.\n]*\.?", f"— {_morning_score_label(score)}.", s, flags=re.I)
    if not flags.get("wind") and _has_wind_claim(s):
        m = re.search(r"(\d+(?:[\.,]\d+)?)/10", s)
        if m:
            score = float(m.group(1).replace(",", "."))
            s = re.sub(r"—\s*[^.\n]*\.?", f"— {_morning_score_label(score)}.", s, flags=re.I)
    return s


def _uv_value(line: str) -> float | None:
    m = re.search(r"\bУФ\s*:?\s*(\d+(?:[\.,]\d+)?)", line or "", flags=re.I)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except Exception:
        return None


_KLD_MISSING_CORE_LINE = "⚠️ Данные по Калининграду обновились не полностью; проверяем источник."
_KLD_MISSING_CORE_PLAN = "✅ План: перед выходом проверьте актуальный прогноз; пост обновится после восстановления данных."


def _morning_core_weather_available(weather_line: str) -> bool:
    p = _plain(_normalize_weather_line(weather_line or "")).replace("\u00a0", " ")
    if not p or "погодные данные неполные" in p.casefold():
        return False
    has_temp = bool(
        re.search(r"-?\d+(?:[\.,]\d+)?\s*/\s*-?\d+(?:[\.,]\d+)?\s*°\s*C?", p, flags=re.I)
    )
    # A gust alone is not evidence of average wind. Zero is a valid value.
    has_wind = bool(
        re.search(r"(?:💨\s*|ветер\s*:?\s*)\d+(?:[\.,]\d+)?\s*м/с", p, flags=re.I)
    )
    return has_temp and has_wind


_KLD_MISSING_EVENING_PLAN = (
    "✅ План завтра: перед выходом проверьте актуальный прогноз и предупреждения; "
    "на открытом берегу не рискуйте, на воду — только после подтверждения безопасности."
)


def _missing_core_warnings(lines: list[str], weather_lines: list[str]) -> list[str]:
    # The morning collector may place its explicit storm alert after astronomy.
    # Generic warnings are accepted only from the non-astro weather section.
    return list(dict.fromkeys(
        line.strip() for line in lines
        if re.match(r"^⚠️?\s*Штормовое(?:\s+предупреждение)?\s*:", _plain(line), flags=re.I)
        or (line in weather_lines and re.match(r"^⚠️?\s*Предупреждение\s*:", _plain(line), flags=re.I))
    ))


def _morning_flags(lines: list[str], uv_line: str) -> dict[str, bool]:
    text = "\n".join(lines)
    max_temp = _max_temperature_c(text)
    max_average_wind = _max_average_wind_ms(text)
    max_gust = _max_gust_ms(text)
    uv = _uv_value(uv_line)
    kal_tmax, kal_tmin = _morning_kaliningrad_temps(lines)
    rain = _has_actual_precipitation(text)
    drizzle = bool(re.search(r"\bморось|drizzle\b", _plain(text).lower(), flags=re.I))
    wind_avg = None
    weather = _city_line(lines, "Калининград")
    m_wind = re.search(r"(?:💨|ветер)[^0-9]{0,16}(\d+(?:[\.,]\d+)?)\s*м/с", _plain(weather), flags=re.I)
    if m_wind:
        try:
            wind_avg = float(m_wind.group(1).replace(",", "."))
        except Exception:
            wind_avg = None
    windy = is_editorial_wind_significant(
        wind_ms=max_average_wind,
        gust_ms=max_gust,
    )
    visibility_condition = visibility_condition_from_text(text)
    aqi_match = re.search(r"\bAQI\s*(\d+(?:[\.,]\d+)?)", _plain(text), flags=re.I)
    aqi = None
    if aqi_match:
        try:
            aqi = float(aqi_match.group(1).replace(",", "."))
        except Exception:
            aqi = None
    return {
        "heat": isinstance(max_temp, (int, float)) and max_temp >= 35,
        "heat_word_ok": isinstance(max_temp, (int, float)) and max_temp >= 28,
        "warm_uv_day": isinstance(max_temp, (int, float)) and 25 <= max_temp < 28,
        "warm": isinstance(max_temp, (int, float)) and 28 <= max_temp < 35,
        "uv_high": isinstance(uv, (int, float)) and uv >= 6,
        "wind": windy,
        "windy": windy,
        "rain": rain,
        "drizzle": drizzle and not rain,
        "max_temp": kal_tmax if isinstance(kal_tmax, (int, float)) else max_temp,
        "min_temp": kal_tmin,
        "gust": max_gust,
        "wind_ms": wind_avg,
        "uv": uv,
        "visibility_condition": visibility_condition,
        "visibility_alert": visibility_condition != "clear",
        "air_penalty": 0.8 if isinstance(aqi, (int, float)) and aqi > 80 else 0.0,
    }


def _kld_voice_conditions(lines: list[str], *, flags: dict[str, bool] | None = None, uv_line: str = "") -> dict[str, object]:
    text = "\n".join(lines)
    max_temp = _max_temperature_c(text)
    max_wind = _max_average_wind_ms(text)
    max_gust = _max_gust_ms(text)
    source_flags = flags or {}
    source_uv = source_flags.get("uv")
    uv = float(source_uv) if isinstance(source_uv, (int, float)) else _uv_value(uv_line)
    wind_signal = is_editorial_wind_significant(
        wind_ms=max_wind,
        gust_ms=max_gust,
        explicit=bool(source_flags.get("wind")),
    )
    return {
        "max_temp": source_flags.get("max_temp", max_temp),
        "uv": uv,
        "uv_high": bool(source_flags.get("uv_high")) or isinstance(uv, (int, float)) and uv >= 6,
        "warm": bool(source_flags.get("warm") or source_flags.get("warm_uv_day") or source_flags.get("temp_high")),
        "wind": wind_signal,
        "wind_ms": max_wind,
        "gust": max_gust,
        "rain": bool(source_flags.get("rain")) or _has_actual_precipitation(text),
    }


def _morning_score_line(source: str, flags: dict[str, bool]) -> str:
    score = _morning_score_value(flags)
    reason = _morning_score_reason(flags, score)
    if source:
        s = source.strip()
        s = re.sub(r"^✨\s*VayboMeter\s+сегодня\s*:", "✨ VayboMeter:", s, flags=re.I)
        if not flags.get("windy") and _has_wind_claim(s):
            s = re.sub(
                r"—\s*[^.\n]*\.?",
                f"— {_morning_score_label(score)}.",
                s,
                flags=re.I,
            )
        if flags.get("rain") or flags.get("drizzle") or flags.get("visibility_alert") or (
            flags.get("windy") and not (flags.get("heat") or flags.get("uv_high"))
        ):
            s = re.sub(
                r"VayboMeter:\s*\d+(?:[\.,]\d+)?/10\s+—\s*[^.\n]*\.?",
                f"VayboMeter: {score:.1f}/10 — {_morning_score_label(score)}; {reason}",
                s,
                flags=re.I,
            )
        elif flags["heat"] and flags["uv_high"]:
            s = re.sub(
                r"—\s*[^.\n]*\.?",
                "— с оговорками; жара и высокий УФ.",
                s,
                flags=re.I,
            )
        elif flags["heat"]:
            s = re.sub(
                r"—\s*[^.\n]*\.?",
                "— с оговорками; жара.",
                s,
                flags=re.I,
            )
        elif flags["uv_high"] and flags.get("heat_word_ok"):
            s = re.sub(
                r"—\s*[^.\n]*\.?",
                "— с оговорками; жара и высокий УФ.",
                s,
                flags=re.I,
            )
        elif flags["uv_high"] and flags.get("warm_uv_day"):
            s = re.sub(
                r"—\s*[^.\n]*\.?",
                "— с оговорками; тёплый день и высокий УФ.",
                s,
                flags=re.I,
            )
        elif flags["uv_high"]:
            replacement = "— с оговорками; высокий УФ."
            s = re.sub(r"—\s*[^.\n]*\.?", replacement, s, flags=re.I)
        return s
    label = _morning_score_label(score)
    normalized_reason = reason.strip().rstrip(".").strip().casefold()
    if normalized_reason == label.casefold():
        return f"✨ VayboMeter: {score:.1f}/10 — {label}."
    return f"✨ VayboMeter: {score:.1f}/10 — {label}; {reason}"


def _morning_feels_line(source: str, flags: dict[str, bool]) -> str:
    if (flags.get("rain") or flags.get("drizzle")) and flags.get("windy"):
        return "🌡 Ощущается: прохладно и сыро; на открытых местах заметно свежее."
    if flags.get("rain") or flags.get("drizzle"):
        return "🌡 Ощущается: прохладно и сыро."
    if source:
        return source.strip()
    if flags["heat"]:
        return "🌡 Ощущается: жарко; на солнце высокая нагрузка."
    if flags["warm"]:
        return "🌡 Ощущается: тепло; активность лучше без перегруза."
    return "🌡 Ощущается: комфортно для обычных дел."


def _morning_best_window_line(source: str, flags: dict[str, bool]) -> str:
    return _valid_best_window_line(source)


def _ground_morning_source_wind_line(source: str, flags: dict[str, bool]) -> str:
    s = str(source or "").strip()
    if s and _has_wind_claim(s) and not flags.get("windy"):
        return ""
    return s


def _nuance_signal_categories(text: str) -> set[str]:
    low = _plain(text).lower()
    out: set[str] = set()
    if re.search(r"\b(?:дожд|морос|ливн|осад)\w*", low, flags=re.I):
        out.add("rain")
    if _has_wind_claim(low):
        out.add("wind")
    if re.search(r"\b(?:жар|зно|пекл)\w*", low, flags=re.I):
        out.add("heat")
    if re.search(r"\b(?:уф|uv)\b|\bspf\b", low, flags=re.I):
        out.add("uv")
    return out


def _ground_morning_source_nuance(source: str, flags: dict[str, bool], score_line: str = "") -> str:
    s = str(source or "").strip()
    if not s:
        return ""
    source_signals = _nuance_signal_categories(s)
    supported: set[str] = set()
    if "rain" in source_signals and (flags.get("rain") or flags.get("drizzle")):
        supported.add("rain")
    if "wind" in source_signals and flags.get("windy"):
        supported.add("wind")
    if "heat" in source_signals and flags.get("heat"):
        supported.add("heat")
    if "uv" in source_signals and flags.get("uv_high"):
        supported.add("uv")
    if not supported:
        return ""
    score_signals = _nuance_signal_categories(score_line)
    if supported - score_signals:
        return s
    low = _plain(s).lower()
    detail_markers = (
        "у воды", "у моря", "побереж", "открыт", "местами",
        "локаль", "по области", "в калининград", "утром", "днём",
    )
    return s if any(marker in low for marker in detail_markers) else ""


def _morning_main_nuance_line(
    source: str,
    warning: str,
    flags: dict[str, bool],
    score_line: str = "",
) -> str:
    visibility = str(flags.get("visibility_condition") or "clear")
    if visibility in {"dense_fog", "fog"}:
        return "⚠️ Главный нюанс: утром осторожнее на дорогах, развязках, мостах и открытых участках."
    if visibility in {"mist", "reduced_visibility"}:
        return "⚠️ Главный нюанс: утром обзор местами короче обычного; на дорогах держать запас дистанции."
    if visibility in {"dust_haze", "mixed_visibility"}:
        return "⚠️ Главный нюанс: утром воздух и дальняя видимость могут быть хуже обычного."
    grounded_source = _ground_morning_source_nuance(source, flags, score_line)
    if grounded_source:
        return grounded_source
    if warning:
        return _clean_storm_warning_line(warning)
    if flags.get("windy"):
        return "⚠️ Главный нюанс: у воды порывы ощущаются сильнее, чем в городе."
    if flags["heat"] and flags["uv_high"]:
        return "⚠️ Главный нюанс: жара и УФ важнее формальной облачности."
    if flags["uv_high"]:
        return "⚠️ Главный нюанс: высокий УФ днём; планировать активность лучше без перегруза."
    return ""


def _morning_plan_line(lines: list[str], flags: dict[str, bool], has_warning: bool, has_rain: bool) -> str:
    visibility = str(flags.get("visibility_condition") or "clear")
    if visibility in {"dense_fog", "fog"}:
        return "✅ План: утром учитывать плохую видимость; позже ориентироваться на ветер, осадки и температуру."
    if visibility in {"mist", "reduced_visibility"}:
        return "✅ План: утром оставить запас дистанции и времени; позже сверить ветер и осадки."
    if visibility in {"dust_haze", "mixed_visibility"}:
        return "✅ План: утром проверить воздух и дальность обзора; прогулку скорректировать по факту."
    if (flags.get("rain") or flags.get("drizzle")) and flags.get("windy"):
        return "✅ План: дождевик и закрытая обувь; у моря выбирать защищённый маршрут."
    if flags.get("rain") or flags.get("drizzle"):
        return "✅ План: дождевик или зонт, закрытая обувь; дела лучше короткими выходами."
    if flags["heat"] and flags["uv_high"]:
        return "✅ План: дела и прогулка утром/вечером; днём — вода, тень, SPF и короткие выходы."
    if flags["heat"]:
        return "✅ План: дела и прогулка утром/вечером; днём — вода, тень и короткие выходы."
    if flags["uv_high"] and flags.get("heat_word_ok"):
        return "✅ План: дела и прогулка утром/вечером; днём — вода, тень, SPF и короткие выходы."
    if flags["uv_high"] and flags.get("warm_uv_day"):
        return "✅ План: дела и прогулка утром/вечером; днём — SPF, вода, тень и паузы."
    if flags["uv_high"]:
        return "✅ План: SPF, очки/кепка и короткие паузы в тени."
    return _final_plan_line(lines, has_warning, has_rain)


def _morning_region_context_line(lines: list[str], flags: dict[str, bool]) -> str:
    del flags
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("🌡 По области:") and any(
            marker in stripped
            for marker in ("суточные максимумы почти одинаковые", "теплее всего —")
        ):
            return stripped
    return _morning_region_context_from_pairs(_city_temperature_pairs(lines))


def _morning_human_line(lines: list[str], flags: dict[str, object], date_s: str) -> str:
    if (flags.get("rain") or flags.get("drizzle")) and flags.get("windy"):
        return "💬 По-человечески: прохладно и сыро; для обычных дел нормально в непромокаемой одежде."
    if flags.get("rain") or flags.get("drizzle"):
        return "💬 По-человечески: день сырой; обычные дела лучше держать короткими выходами."
    return build_morning_human_line("Калининград", date_s or "today", _kld_voice_conditions(lines, flags=flags, uv_line=""))


def _quake_line_publishable(line: str) -> bool:
    low = _plain(line).lower()
    if "сейсмика" not in low:
        return False
    if "не найдено" in low or "данные временно" in low or "региональные данные" in low:
        return False
    return bool(re.search(r"\bm\d+(?:[\.,]\d+)?|микрособыт|слабое событие|сильнейшее|⚠️", low, flags=re.I))


def _clean_baltic_line(line: str) -> str:
    s = _normalize_weather_line(line)
    water = ""
    wave = ""
    water_match = re.search(r"(?:вода|море)[^\d-]{0,20}(-?\d+(?:[\.,]\d+)?)\s*°?\s*C?", s, flags=re.I)
    if not water_match:
        water_match = re.search(r"🌊\s*(-?\d+(?:[\.,]\d+)?)(?:\s*(?:°?\s*C|•|$))", s, flags=re.I)
    if water_match:
        water = water_match.group(1).replace(",", ".")
    wave_match = re.search(r"(?:волна|wave)[^\d]{0,20}(\d+(?:[\.,]\d+)?)\s*м", s, flags=re.I)
    if not wave_match:
        wave_match = re.search(r"•\s*(\d+(?:[\.,]\d+)?)\s*м\b", s)
    if wave_match:
        wave = wave_match.group(1).replace(",", ".")
    if water or wave:
        parts = []
        if water:
            parts.append(f"вода {water}°C")
        if wave:
            parts.append(f"волна {wave} м")
        return "🌊 Балтика: " + "; ".join(parts) + "; у воды свежее, ветер ощущается заметнее."
    return s


def _morning_sea_lines(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        s = line.strip()
        if s.startswith("🌊") and "Морские города" not in s:
            out.append(_clean_baltic_line(s))
        elif s.startswith(("Балтика:", "Море:")):
            out.append(_clean_baltic_line("🌊 " + s))
        elif "🌊" in s and "°C" in s and "Морские города" not in s:
            out.append(_clean_baltic_line(s))
    if out:
        return out[:1]
    return []


def _final_plan_line(lines: list[str], has_warning: bool, has_rain: bool) -> str:
    forbidden_generic = (
        "избегайте стрессовых новостей",
        "лёгкая растяжка перед сном",
        "легкая растяжка перед сном",
        "планируйте поездки заранее",
    )
    for line in lines:
        s = line.strip()
        if s.startswith("✅ План:"):
            if any(phrase in s.lower() for phrase in forbidden_generic):
                continue
            return s
        if s.startswith("✅ Сегодня:"):
            plan = "✅ План: " + s.split(":", 1)[1].strip()
            if any(phrase in plan.lower() for phrase in forbidden_generic):
                continue
            return plan
    tips = _tips_fallback(has_warning, has_rain)
    return "✅ План: " + " ".join(tips)


def build_morning_format_v2(region_name: str, safe_legacy_text: str) -> str:
    """Compact morning post: current weather + FX + air + UV + space weather + 2 practical tips."""
    lines = [x.rstrip() for x in str(safe_legacy_text or "").splitlines() if x.strip()]
    weather_lines = _weather_only_lines(lines)
    date_s = _date_from_title(safe_legacy_text)
    title_date = f" ({date_s})" if date_s else ""

    weather = _city_line(weather_lines, "Калининград")
    night = _night_minimum_row(weather_lines, date_s, morning=True)
    warning = _first_line_contains(weather_lines, "Шторм") or _first_line_contains(weather_lines, "шторм")
    score = _first_morning_pick(weather_lines, ("✨ VayboMeter", "✨"))
    scenario = _first_morning_pick(weather_lines, ("🧭",))
    feels = _first_morning_pick(weather_lines, ("🌡 Ощущается", "🌡️ Ощущается"))
    best_window = _first_morning_pick(weather_lines, ("🕘 Лучшее окно",))
    main_nuance = _first_morning_pick(weather_lines, ("⚠️ Главный нюанс",))
    fx = _morning_pick(lines, ("💱",))
    air = [x for x in _morning_pick(lines, ("🏭", "🌬", "🌿", "🫁", "💨", "🟢", "🟡", "🔴", "ℹ️")) if "Safecast" not in x]
    visibility = _morning_pick(weather_lines, ("🌫 Видимость:",))
    quakes = _morning_pick(lines, ("🌍 Сейсмика",))
    uv = _morning_pick(weather_lines, ("☀️", "🌞", "🔥"))
    uv_line = _clean_uv_line(uv[0]) if uv else ""
    sunset = _morning_pick(lines, ("🌇",))
    astro = _astro_block(lines, morning=True)
    safecast = _morning_pick(lines, ("🧪",))
    sea = _morning_sea_lines(lines)
    space = [x for x in _morning_pick(lines, ("🧲",)) if "н/д" not in x]
    kp_peak = _first_morning_pick(lines, ("🛰 Пик Kp за 24 ч:",))
    tags = _hashtags(lines, "#Калининград #погода #здоровье #сегодня #море")
    flags = _morning_flags(weather_lines, uv_line)
    scenario = _ground_morning_source_wind_line(scenario, flags)

    has_warning = bool(warning)
    has_rain = _has_actual_precipitation("\n".join(weather_lines))

    out: list[str] = [f"<b>🌅 Калининград сегодня{title_date}</b>"]

    if not _morning_core_weather_available(weather):
        out.append(_KLD_MISSING_CORE_LINE)
        # Keep partial measured facts, not an entirely empty weather row.
        if weather and (
            _max_temperature_c(weather) is not None
            or _max_wind_ms(weather) is not None
            or re.search(r"\d+\s*(?:гПа|%)", _plain(weather))
            or _has_actual_precipitation(weather)
        ):
            out.append(_clean_morning_weather_line(weather))
        if night:
            out.append(night)
        out.extend(_missing_core_warnings(lines, weather_lines))
        if uv_line:
            out.append(uv_line)
        out.extend(visibility)
        # Verified NOAA peak remains useful even when local weather is unavailable.
        if kp_peak:
            out.append(kp_peak)
        if astro:
            out.append("")
            out.extend(astro)
        elif sunset:
            out.append(sunset[0])
        out.append(_KLD_MISSING_CORE_PLAN)
        out.append(tags)
        return _preserve_kld_morning_warning("\n".join(out).strip(), safe_legacy_text)

    score_line = _morning_score_line(score, flags)
    for line in (score_line, scenario):
        if line and line not in out:
            out.append(line)
    human_line = _morning_human_line(lines, flags, date_s)
    if human_line:
        out.append(human_line)
    region_context = _morning_region_context_line(lines, flags)
    if region_context:
        out.append(region_context)
    if weather:
        out.append(_clean_morning_weather_line(weather))
    if night:
        out.append(night)
    out.append(_morning_feels_line(feels, flags))
    best_line = _morning_best_window_line(best_window, flags)
    if best_line:
        out.append(best_line)
    nuance = _morning_main_nuance_line(main_nuance, warning, flags, score_line)
    if nuance:
        out.append(nuance)
    if uv_line:
        out.append(uv_line)
    if air:
        out.append(air[0])
    if visibility:
        out.append(visibility[0])
    if safecast:
        sensor_line = _clean_safecast_line(safecast[0])
        if sensor_line:
            out.append(sensor_line)
    if space:
        out.append(_clean_kp_line(space[0]))
    # Preserve history verbatim: _clean_kp_line applies to *current* Kp only.
    if kp_peak:
        out.append(kp_peak)
    for line in sea:
        if line not in out:
            out.append(line)
    for line in [line for line in quakes if _quake_line_publishable(line)]:
        if line not in out:
            out.append(line)
    if fx:
        out.append(_clean_fx_line(fx[0]))
    if astro:
        if fx and out and out[-1].strip():
            out.append("")
        out.extend(astro)
    elif sunset:
        if fx and out and out[-1].strip():
            out.append("")
        out.append(sunset[0])

    out.append(_morning_plan_line(lines, flags, has_warning, has_rain))
    out.append(tags)
    return _preserve_kld_morning_warning("\n".join(out).strip(), safe_legacy_text)


def build_evening_format_v2(region_name: str, safe_legacy_text: str) -> str:
    lines = [x.rstrip() for x in str(safe_legacy_text or "").splitlines()]
    weather_lines = _weather_only_lines(lines)
    date_s = _date_from_title(safe_legacy_text)
    title_date = f" ({date_s})" if date_s else ""

    kal = _city_line(weather_lines, "Калининград")
    night = _night_minimum_row(weather_lines, date_s, morning=False)
    storm = _first_line_contains(weather_lines, "Шторм") or _first_line_contains(weather_lines, "шторм")
    reasons = _kld_evening_warning_reasons(safe_legacy_text)
    if reasons:
        storm = "⚠️ Штормовое предупреждение: " + ", ".join(reasons) + "."
    raw_sea = _section_after(weather_lines, "Морские города")
    sea = _soften_sea_lines(raw_sea)
    warm_cold = _section_between(weather_lines, "Тёплые города", ("🌅 Рассвет", "🌇 Закат", "Астрособытия", "Рекомендации"))
    astro = _astro_block(lines, morning=False, date_s=date_s)
    quakes = _morning_pick(lines, ("🌍 Сейсмика",))
    visibility = _morning_pick(weather_lines, ("🌫 Видимость:",))
    score = _first_line_starts(weather_lines, ("✨ VayboMeter завтра:", "✨ VayboMeter:"))
    flags = _evening_flags(weather_lines, storm=storm)
    core_available = _morning_core_weather_available(kal)
    high_score_wind_only = core_available and _high_score_wind_only(flags, score)
    sup_water = _common_sup_water_line(raw_sea, has_storm=bool(flags.get("storm")))
    nuance = (
        "⚠️ Нюанс: у моря условия ощущаются иначе, чем в городе."
        if high_score_wind_only
        else _evening_nuance(flags, bool(sea), bool(warm_cold))
    )
    confidence = "" if high_score_wind_only else _evening_confidence_line(flags)

    out: list[str] = [f"<b>🌅 Калининградская область завтра{title_date}</b>"]

    if core_available:
        if score:
            out.append(_clean_evening_score_line(score, flags))
        out.append(_evening_main_scenario(flags, score))
        if nuance:
            out.append(nuance)
    else:
        out.append(_KLD_MISSING_CORE_LINE)
        warnings = _missing_core_warnings(lines, weather_lines)
        if storm and storm not in warnings:
            warnings.append(storm)
        out.extend(warnings)
        if flags["storm"] and nuance and not warnings:
            out.append(nuance)
    if visibility:
        out.append(visibility[0])
    if core_available:
        human_line = build_evening_human_line("Калининград", date_s or "tomorrow", _kld_voice_conditions(lines, flags=flags))
        if human_line:
            out.append(human_line)
        if confidence:
            out.append(confidence)
    out.append("")

    if kal:
        out.append(_clean_morning_weather_line(kal))
    if night:
        out.append(night)
    if kal or night:
        out.append("")

    if sea:
        out.append("🌊 <b>Морские города</b>")
        out.extend(sea)
    # A sport-specific STOP can be the only surviving marine evidence.
    if sup_water:
        out.append(sup_water)
    if sea or sup_water:
        out.append("")

    if warm_cold:
        out.append("🌡 <b>Внутри области</b>")
        out.extend(_limit_warm_cold(warm_cold))
        out.append("")

    if astro:
        out.extend(astro)
        out.append("")

    quakes = [line for line in quakes if _quake_line_publishable(line)]
    if quakes:
        for line in quakes:
            if line not in out:
                out.append(line)
        out.append("")

    out.append(_evening_plan(flags, high_score_wind_only=high_score_wind_only) if core_available else _KLD_MISSING_EVENING_PLAN)
    out.append("#Калининград #погода #здоровье #море")
    return _preserve_kld_evening_warning("\n".join(out).strip(), safe_legacy_text)


def build_format_v2(region_name: str, mode: str, safe_legacy_text: str) -> str:
    mode_s = (mode or "").strip().lower()
    if mode_s.startswith("morn"):
        return build_morning_format_v2(region_name, safe_legacy_text)
    return build_evening_format_v2(region_name, safe_legacy_text)

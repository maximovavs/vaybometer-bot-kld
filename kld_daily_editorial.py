"""Conservative final daily FORMAT_V2 layout. No weather classification or I/O."""
from __future__ import annotations

from datetime import datetime
import logging
import re


_PLAN = {"morning": "✅ План:", "evening": "✅ План завтра:"}
_TITLE = {"morning": "Калининград сегодня", "evening": "Калининградская область завтра"}
_HEADER = re.compile(r"[^<]*<b>[^<]+</b>\s*")
_CITY = re.compile(r"^🏙(?:️)?\s+Калининград\s*[—–-]")
_ANCHORS = ("✨ VayboMeter", "💬 По-человечески:", "💬 Настрой на завтра:",
            "🧭 Главный сценарий:", "🧭 Главное завтра:", "🌡 По области:",
            "🌡 Ощущается:", "🌡️ Ощущается:", "🕘 Лучшее окно:",
            "⚠️", "🌫 Видимость:", "🎯 Уверенность:")
_MORNING_SCENARIO = "🧭 Главный сценарий: мягко, облачно, у воды свежее."
_MORNING_FEELS = "🌡 Ощущается: комфортно в городе, свежее у воды."
_EVENING_SCENARIO = "🧭 Главное завтра: хороший день для обычных дел и прогулок."
_EVENING_PLAN = "✅ План завтра: обычные дела и прогулки без специальных погодных ограничений."


def propose_daily_layout(text: str, edition: str) -> str:
    """Only move known whole rows; remove two specifically reviewed overlaps.

    Never infer a new comparison, weather condition, time window or plan.
    Ambiguous layout, multiple plans, late warnings and unknown markup keep
    the baseline. All section headers, details and non-editorial rows stay put.
    """
    if edition not in _PLAN or not isinstance(text, str) or "\r" in text or "\x00" in text:
        return text
    rows = text.split("\n")
    if not re.fullmatch(r"<b>🌅 " + _TITLE[edition] + r" \(\d{2}\.\d{2}\.\d{4}\)</b>", rows[0]):
        return text
    footer = max((i for i, row in enumerate(rows) if row.strip()), default=0)
    if footer == 0 or not rows[footer].startswith("#Калининград") or sum(row.startswith("#") for row in rows) != 1:
        return text
    plans = [i for i, row in enumerate(rows) if row.startswith(tuple(_PLAN.values()))]
    if len(plans) != 1 or not rows[plans[0]].startswith(_PLAN[edition]):
        return text
    plan_at = plans[0]
    if not 0 < plan_at < footer or any(row.strip() for row in rows[plan_at + 1:footer]):
        return text
    first_section = next((i for i in range(1, footer) if _HEADER.fullmatch(rows[i])), footer)
    band_end = min(plan_at, first_section)
    # All top-level warning/visibility rows precede the moved plan. Never put
    # an ordinary activity plan ahead of a warning in a later named section.
    if any(row.strip().startswith("⚠️") for row in rows[band_end:plan_at]):
        return text
    anchors = [i for i in range(1, band_end)
               if rows[i].startswith(_ANCHORS) or _CITY.match(rows[i])]
    if not anchors:
        return text
    at = max(anchors) + 1
    if at >= plan_at:
        return text

    # Existing regional extrema stay intact and are placed beside the local
    # city row, not interpreted as a complete coastal/inland forecast.
    regions = [i for i in range(1, band_end) if rows[i].startswith("🌡 По области:")]
    cities = [i for i in range(1, band_end) if _CITY.match(rows[i])]
    region_at = regions[0] if edition == "morning" and len(regions) == len(cities) == 1 else None
    if region_at is not None and region_at == cities[0] + 1:
        region_at = None

    # Two proven template overlaps only. Preserve the more specific row and
    # the distinct weather facts. No fuzzy similarity or deletion of advice.
    replacements = {}
    removed = set()
    risk = any(row.startswith(("⚠️ Штормовое", "⚠️ Данные по Калининграду", "⚠️ Погодные данные"))
               for row in rows)
    if not risk and edition == "morning" and rows.count(_MORNING_SCENARIO) == rows.count(_MORNING_FEELS) == 1:
        idx = rows.index(_MORNING_SCENARIO)
        if 0 < idx < band_end and 0 < rows.index(_MORNING_FEELS) < band_end:
            replacements[idx] = "🧭 Главный сценарий: мягко, облачно."
    if not risk and edition == "evening" and rows[plan_at] == _EVENING_PLAN and rows.count(_EVENING_SCENARIO) == 1:
        idx = rows.index(_EVENING_SCENARIO)
        if 0 < idx < band_end:
            removed.add(idx)

    out = []
    for i, row in enumerate(rows):
        if i == at:
            out.append(rows[plan_at])
        if i == plan_at or i == region_at or i in removed:
            continue
        out.append(replacements.get(i, row))
        if region_at is not None and i == cities[0]:
            out.append(rows[region_at])
    return "\n".join(out)


def apply_daily_editorial(body: str, *, source: str, edition: str, visibility_context=None) -> str:
    """Final pre-E2W seam. Optional layout must pass existing safety/visual guards.

    The already finalized body remains the fallback. No temporal check is
    caught or changed here: the caller still owns the original cycle guards.
    """
    candidate = propose_daily_layout(body, edition)
    if candidate == body:
        return body
    try:
        from post_safety import split_telegram_text
        from tools.e2_weather_event_first_kld import TITLE_MATCH, _inline
        from tools.e2w_r2_guarded_kld import (
            _astro_background_proof, _environment_signals, _qualify,
            _sanitizer_fixed_point, _source_title_matches, _visual_parity,
            SCHEDULED_PROVENANCE,
        )

        day = datetime.strptime(body.split("\n")[0].rsplit("(", 1)[1], "%d.%m.%Y)</b>").date()
        if not TITLE_MATCH(body.split("\n")[0], edition, day) or not _source_title_matches(source, day, edition):
            return body
        # Comparison only: the sentinel is NOT a valid run reference, and no
        # Preview or production provenance is issued by this layout helper.
        def qualification(text):
            if not _sanitizer_fixed_point(text):
                return None
            signals = _qualify(text, source, edition, day, SCHEDULED_PROVENANCE, "e3-comparison")
            if signals is None:
                return None
            environment = _environment_signals(text, source, edition, day, "e3-comparison")
            astro_rows = tuple(text.split("\n")[i] for i in sorted(_astro_background_proof(text, source)))
            return signals, environment, astro_rows

        before = qualification(body)
        if before is None or before != qualification(candidate):
            return body
        if not _visual_parity(body, candidate, edition, visibility_context):
            return body
        chunks = split_telegram_text(candidate)
        if not chunks or any(len(chunk.encode("utf-16-le")) // 2 > 4096 or not all(_inline(row) for row in chunk.splitlines()) for chunk in chunks):
            return body
        if [row for chunk in chunks for row in chunk.splitlines() if row.strip()] != [row for row in candidate.splitlines() if row.strip()]:
            return body
    except Exception as exc:
        logging.warning("KLD_E3_LAYOUT: fallback (%s)", type(exc).__name__)
        return body
    logging.info("KLD_E3_LAYOUT: applied edition=%s", edition)
    return candidate

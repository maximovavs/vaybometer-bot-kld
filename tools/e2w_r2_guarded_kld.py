"""E2W-R2 offline source-bound presentation seam. No publisher wiring or I/O.
Only pinned historical fixtures or explicit synthetic guard inputs are admitted.
Re-use the regional safety guard; never infer a warning from the reordered body.
The resulting Preview is not publication permission or provider authentication.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib
import logging
import os
import re

from post_safety import sanitize_post_text, split_telegram_text, _promote_vaybometer_after_title
from visibility_context import visibility_condition_from_text
from tools.e2_weather_event_first_kld import (
    Signal, Preview, build_preview, digest, TITLE_MATCH, MODES, _inline, ASTRO_BACKGROUND_PREFIX, ASTRO_BACKGROUND_ROW,
    SCHEDULED_PROVENANCE, REPOSITORY, _build_ordered,
)

ARCHIVE_SHA256 = "3cfe2852dc2319d9e6308c3b95f88c8c169a7d38553bd9f52b4aa74c29a45eef"
ARCHIVE_REF = "git:maximovavs/vaybometer-bot-kld@d0d773d1b2037de4123e458d270bb8ad120e4489:tools/fixtures/kld_storm_marine_r2_20261208_source.txt"
REGION_TITLE = "Калининград(?:ская область)?"


def _blocked(body: str, reason: str, provenance: str) -> Preview:
    return Preview("BLOCKED", reason, body, "", (), (), tuple(range(len(body.split("\n")))), provenance)


def _source_title_matches(source: str, day: date, edition: str) -> bool:
    rows = source.splitlines()
    if not rows or sum(row.startswith("<b>🌅") for row in rows) != 1:
        return False
    when = "сегодня" if edition == "morning" else "завтра"
    return bool(re.fullmatch(r"<b>🌅 " + REGION_TITLE + r"(?:: погода на)? " + when
                             + r" \(" + re.escape(day.strftime("%d.%m.%Y")) + r"\)</b>", rows[0]))


def _environment_signals(body: str, source: str, edition: str, day: date, ref: str) -> list[Signal]:
    # Use exact single-line factual source matches; no inferred AQI/UV event,
    # weather trend, Kp peak, radiation, cyclone or road ice from missing data.
    # All other environmental signal types stay available only via reviewed R1
    # synthetic tests until their structured provenance is integrated.
    source_rows = _weather_only_lines(sanitize_post_text(source).text.split("\n"))
    found = []
    # One standalone, unambiguous visibility record only. Do not rank multiple
    # potentially incompatible local observations without their structured scope.
    source_visibility = [row for row in source_rows if row.startswith("🌫 Видимость:")]
    if len(source_visibility) != 1:
        return found
    for row in body.split("\n"):
        if source_rows.count(row) != 1 or not row.startswith("🌫 Видимость:"):
            continue
        explicit_dates = re.findall(r"\b\d{2}\.\d{2}\.\d{4}\b|\b\d{4}-\d{2}-\d{2}\b", row)
        if any(value not in (day.strftime("%d.%m.%Y"), day.isoformat()) for value in explicit_dates):
            continue
        when = next((w for w in ("утром", "сейчас", "завтра") if w in row), "")
        if not when or (edition == "evening" and when == "сейчас") or (edition == "morning" and when == "завтра"):
            continue
        if visibility_condition_from_text(row) != "clear":
            found.append(Signal("visibility", row, "Калининград", when, ref))
    return found


@dataclass(frozen=True)
class NoaaFixtureBinding:
    """Explicit offline capture pin and independently supplied fixture clock.

    This is internal-consistency evidence, NOT authentication of historical TLS,
    actual observations or permission to publish. Never infer it from text, an
    environment flag, an unpinned file or a current Kp reading.
    """
    path: Path
    sha256: str
    as_of_utc: datetime


def _qualified_noaa_fixture_peak(body, source, edition, day, provenance, ref, binding):
    if provenance != "SYNTHETIC_GUARD_OUTPUT" or edition != "morning" or not isinstance(binding, NoaaFixtureBinding):
        return []
    try:
        from geomagnetic_noaa_evidence import verify_evidence
        from geomagnetic_history import EXPECTED_BARS, OBSERVED_SOURCE, kp_g_level

        as_of = binding.as_of_utc
        if (not isinstance(binding.path, Path) or binding.path.is_symlink()
                or not binding.path.is_file() or not isinstance(binding.sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", binding.sha256) is None
                or not isinstance(as_of, datetime) or as_of.tzinfo is None
                or as_of.utcoffset() != timedelta(0)
                or as_of.astimezone(ZoneInfo("Europe/Kaliningrad")).date() != day):
            return []
        original = binding.path.read_bytes()
        if hashlib.sha256(original).hexdigest() != binding.sha256:
            return []
        envelope = verify_evidence(binding.path)
        if binding.path.read_bytes() != original:
            return []
        origin, peak = envelope["origin"], envelope["calculation"]
        captured = datetime.fromisoformat(origin["as_of_utc"].replace("Z", "+00:00"))
        if (captured != as_of or origin["source"] != OBSERVED_SOURCE
                or envelope["current_kp"]["attested_by_this_snapshot"] is not False
                or peak["coverage"] != "COMPLETE"
                or peak["observed_count"] != EXPECTED_BARS
                or peak["expected_count"] != EXPECTED_BARS
                or not peak["peak_interval_start_utc"]):
            return []
        kp, level = peak["peak_kp_raw"], peak["peak_g_level"]
        if level not in ("G1", "G2", "G3", "G4", "G5") or kp_g_level(kp) != level:
            return []
        begin = datetime.fromisoformat(peak["peak_interval_start_utc"].replace("Z", "+00:00"))
        end = begin + timedelta(hours=3)
        window_start = datetime.fromisoformat(peak["window_start_utc"].replace("Z", "+00:00"))
        if begin.utcoffset() != timedelta(0) or not (begin < end and window_start < end <= as_of):
            return []
        interval = f"{begin:%d.%m %H:%M}–{end:%d.%m %H:%M} UTC"
        # Same wording as post_common._kld_geomag_24h_peak_line. Only the exact
        # historical 24h peak can move, never a new or reclassified fact.
        row = (f"🛰 Пик Kp за 24 ч: {kp} ({level}) • {interval}"
               f" • полнота COMPLETE ({EXPECTED_BARS}/{EXPECTED_BARS}).")
        def unique_fact(text):
            rows = text.splitlines()
            return ([x for x in rows if x.startswith("🛰 Пик Kp за 24 ч:")] == [row]
                    and _weather_only_lines(rows).count(row) == 1)
        if not unique_fact(source) or not unique_fact(body):
            return []
        return [Signal("geomag", row, "Калининград", interval,
                       ref + "#noaa-envelope-sha256=" + binding.sha256)]
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, ImportError):
        return []


def _sanitizer_fixed_point(text: str) -> bool:
    # Production spacing passes may re-add or collapse blank lines that later
    # passes changed. Every content line must be a sanitizer fixed point.
    def content(value):
        return [line for line in value.split("\n") if line.strip()]
    return content(sanitize_post_text(text).text) == content(text)


def _same_inventory(a: str, b: str) -> bool:
    return Counter(a.split("\n")) == Counter(b.split("\n"))


def _same_content(a: str, b: str) -> bool:
    # Guard validation compares content rows; blank-line multiplicity is layout.
    return Counter(x for x in a.split("\n") if x.strip()) == Counter(x for x in b.split("\n") if x.strip())


def _delivery_integrity(before: str, p: Preview) -> bool:
    if not _same_inventory(before, p.body) or not _sanitizer_fixed_point(before):
        return False
    def content(text):
        return [row for row in text.split("\n") if row.strip()]
    # Only the existing score promotion is allowed to change order in the
    # validation copy. Any dropped, rewritten, duplicated or other moved
    # content row still blocks. Do not disable or change sanitizer flags.
    checked = sanitize_post_text(p.body).text
    if content(checked) != content(_promote_vaybometer_after_title(p.body)):
        return False
    if not _same_content(p.body, checked):
        return False
    chunks = split_telegram_text(p.body)
    if not chunks or any(len(c.encode("utf-16-le")) // 2 > 4096 or not all(_inline(l) for l in c.splitlines()) for c in chunks):
        return False
    # The current splitter can split an overlong line or strip boundary spaces.
    # Fail closed rather than assert transport parity after losing a fragment.
    if [l for c in chunks for l in c.splitlines() if l.strip()] != [l for l in p.body.splitlines() if l.strip()]:
        return False
    first = chunks[0].splitlines()
    rows = p.body.split("\n")
    content = [line for line in first if line.strip()]
    return bool(p.lead and len(content) > 1 and content[1] == p.lead
                and rows[1] == p.lead and all(rows[i] in first for i in p.read3))


def preview_guarded(body: str, *, source: str, expected_date: str, edition: str,
                    body_sha256: str, source_sha256: str, provenance: str,
                    source_ref: str, visibility_context=None, noaa_fixture: NoaaFixtureBinding | None = None) -> Preview:
    """Consume actual finalized text; only a validated offline preview may move rows.

    This is the intended downstream seam, after the current safety guard and
    hashtag/sanitizer passes. It does not activate either publisher.
    """
    def block(reason):
        return _blocked(body, reason, provenance)
    if not isinstance(body, str):
        raise TypeError("body must be text")
    if (not isinstance(source, str) or not isinstance(provenance, str) or provenance not in MODES
            or not isinstance(source_ref, str) or digest(body) != body_sha256 or digest(source) != source_sha256):
        return block("body/source provenance mismatch")
    if edition not in ("morning", "evening"):
        return block("unsupported edition")
    try:
        day = date.fromisoformat(expected_date)
    except (TypeError, ValueError):
        return block("invalid target date")
    if day.isoformat() != expected_date or not TITLE_MATCH(body.split("\n")[0], edition, day) or not _source_title_matches(source, day, edition):
        return block("source/body region, edition or date mismatch")
    if provenance == "ARCHIVE_GUARD_REPLAY":
        if source_sha256 != ARCHIVE_SHA256 or source_ref != ARCHIVE_REF or edition != "morning" or visibility_context is not None or noaa_fixture is not None:
            return block("unknown historical source; no new archive claims")
    elif not source_ref.startswith("fixture:") or not source_ref.removeprefix("fixture:"):
        return block("synthetic provenance required")
    if not _sanitizer_fixed_point(body):
        return block("input is not finalized sanitized text")
    qualified = _qualify(body, source, edition, day, provenance, source_ref)
    if qualified is None:
        return block("existing safety guard does not validate this body")
    signals = tuple(qualified + _environment_signals(body, source, edition, day, source_ref)
                    + _qualified_noaa_fixture_peak(body, source, edition, day, provenance, source_ref, noaa_fixture))
    p = build_preview(body, expected_date=expected_date, edition=edition,
                      expected_body_sha256=body_sha256, provenance=provenance, signals=signals,
                      astro_scoped=_astro_background_proof(body, source))
    if p.state != "PREVIEW_ONLY":
        return p
    if not _delivery_integrity(body, p):
        return block("sanitizer or Telegram integrity mismatch")
    if not _visual_parity(body, p.body, edition, visibility_context):
        return block("visual semantic parity mismatch")
    return p

from format_v2 import (
    _preserve_kld_morning_warning, _preserve_kld_evening_warning,
    _kld_morning_source_alert, _kld_evening_warning_reasons, _weather_only_lines,
    _KLD_MORNING_STORM_CAUTION, _KLD_MISSING_CORE_LINE,
    _morning_core_weather_available, _city_line, _astro, _ASTRO_SECTION_END_PREFIXES, _is_sep,
)
from tools.kld_visual_fixture_image import build_payload
from kld_informative_cover import extract_kld_cover_facts


def _qualify(body, source, edition, day, provenance, ref):
    guard = _preserve_kld_morning_warning if edition == "morning" else _preserve_kld_evening_warning
    if not _same_content(body, sanitize_post_text(guard(body, source)).text):
        return None
    expected = {}
    source_rows = _weather_only_lines(source.splitlines())
    if edition == "morning":
        # Invoke existing source-only guard on an empty body to isolate the
        # warnings it emits. The probe is never used as a weather publication.
        qualified = guard(body.split("\n")[0] + "\n#Калининград", source)
        explicit = {x for line in source_rows if (x := _kld_morning_source_alert(line))}
        for row in qualified.splitlines():
            if row == _KLD_MORNING_STORM_CAUTION:
                expected[row] = "caution"
            elif row in explicit and provenance in {"SYNTHETIC_GUARD_OUTPUT", SCHEDULED_PROVENANCE}:
                expected[row] = "hazard"
    elif provenance in {"SYNTHETIC_GUARD_OUTPUT", SCHEDULED_PROVENANCE}:
        reasons = _kld_evening_warning_reasons(source)
        if reasons:
            expected["⚠️ Штормовое предупреждение: " + ", ".join(reasons) + "."] = "hazard"
    if not _morning_core_weather_available(_city_line(source_rows, "Калининград")) and _KLD_MISSING_CORE_LINE in body.splitlines():
        expected[_KLD_MISSING_CORE_LINE] = "limitation"
    rows = body.split("\n")
    if any(rows.count(row) != 1 for row in expected):
        return None
    return [Signal(kind, row, "Калининград", day.strftime("%d.%m.%Y"), ref) for row, kind in expected.items()]


def _inside_named_astro(rows, index, headers):
    # Use exact known headings and a single contiguous section. Never let a
    # permissive astro extractor run across another named weather block.
    starts = [i for i, row in enumerate(rows) if row.strip() in headers]
    if len(starts) != 1 or not starts[0] < index:
        return False
    for row in rows[starts[0] + 1:index]:
        line = row.strip()
        if (not line or _is_sep(line) or line.startswith(_ASTRO_SECTION_END_PREFIXES)
                or re.fullmatch(r"[^<]*<b>[^<]+</b>\s*", line)):
            return False
    return True


def _astro_background_proof(body, source):
    """Indexes of "⚠️ Общий фон:" rows proven to belong to the astro section.

    Proof uses the existing format_v2 section logic on both texts: the row is
    excluded from the factual weather projection of the body and of the source,
    and it is the exact row the existing astro extractor reads from the source
    astro section. Unproven rows are not exempt and keep blocking the reorder.
    """
    rows = body.split("\n")
    source_rows = [row.strip() for row in source.split("\n")]
    body_weather = _weather_only_lines(rows)
    source_weather = [row.strip() for row in _weather_only_lines(source.split("\n"))]
    source_astro = _astro(source.split("\n"))
    proven = set()
    for i, row in enumerate(rows):
        if row != ASTRO_BACKGROUND_ROW:
            continue
        if (rows.count(row) == 1 and row not in body_weather
                and source_rows.count(row) == 1 and source_astro.count(row) == 1
                and row not in source_weather
                and _inside_named_astro(source_rows, source_rows.index(row),
                                        {"📻 <b>Астрособытия</b>"})
                and _inside_named_astro(rows, i, {"🌇 <b>Солнце, Луна и ритм дня</b>",
                    "🌇 <b>Солнце, Луна и ритм завтрашнего дня</b>"})):
            proven.add(i)
    return frozenset(proven)


def _visual_parity(before, after, edition, visibility_context):
    def decision(text):
        d = build_payload(text, "e2w-r2-offline", post_type=edition, visibility_context=visibility_context)
        d.pop("message")  # The intentionally reordered text; all other payload fields must match.
        return d, extract_kld_cover_facts(text, post_type=edition)
    return decision(before) == decision(after)


def _scheduled_visibility(body, source, edition, day, ref, context):
    from visibility_context import (KldVisibilityContext, build_kld_visibility_line,
                                    normalize_visibility_m, MORNING_HOUR_FROM, MORNING_HOUR_TO)
    # Only the existing same-run forecast context; no current-only observation
    # or unbound text is upgraded. The collector already selected the local window.
    if (type(context) is not KldVisibilityContext
            or context.location_label != "Калининград"
            or context.target_date != day.isoformat()
            or context.confidence not in {"medium", "high"}
            or context.evidence_source not in {"hourly_morning", "hourly_morning+air_quality"}
            or normalize_visibility_m(context.effective_visibility_m) is None):
        return []
    try:
        when = datetime.fromisoformat(context.observation_time.replace("Z", "+00:00"))
        if when.tzinfo is not None:
            when = when.astimezone(ZoneInfo("Europe/Kaliningrad"))
    except (AttributeError, ValueError, OverflowError):
        return []
    if when.date() != day or not MORNING_HOUR_FROM <= when.hour <= MORNING_HOUR_TO:
        return []
    row = build_kld_visibility_line(context, post_type=edition)
    return [signal for signal in _environment_signals(body, source, edition, day, ref)
            if signal.text == row]


def reorder_scheduled(body: str, *, raw_msg, expected_date: str, edition: str,
                      visibility_context=None) -> Preview | None:
    """Reorder an existing guarded collector result, not authenticate a provider.

    This is used only by the explicit scheduled image-first preview entry point.
    It cannot send, fetch weather, change a receipt or enable the offline API.
    A run reference binds this invocation's source and edition, not TLS evidence.
    """
    if (os.getenv("KLD_E2W_PRODUCTION_ENABLED") != "1"
            or edition not in {"morning", "evening"}
            or os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("GITHUB_EVENT_NAME") != "schedule"
            or os.getenv("GITHUB_RUN_ATTEMPT") != "1"
            or os.getenv("GITHUB_REPOSITORY") != REPOSITORY
            or os.getenv("GITHUB_REF") != "refs/heads/main"
            or os.getenv("GITHUB_WORKFLOW_REF") != REPOSITORY + "/.github/workflows/daily_post_klg.yml@refs/heads/main"
            or not re.fullmatch(r"[1-9]\d*", os.getenv("GITHUB_RUN_ID", ""))
            or os.getenv("KLD_E2W_PREVIEW_FIXTURE_REF")
            or os.getenv("KLD_E2W_PREVIEW_OFFLINE", "").lower() in {"1", "true", "yes", "on"}
            or os.getenv("KLD_SEMANTIC_QA_ENABLED", "").lower() in {"1", "true", "yes", "on"}):
        return None
    from kld_evening_cycle import active_cycle
    from post_common import KldMorningMessage, KldEveningMessage

    cycle = active_cycle(edition)
    if cycle is None:
        return None
    # Never turn a temporal guard failure into a successful editorial fallback.
    cycle.require_open()
    cycle.require_target(expected_date)
    cycle.require_text(body)
    def block(reason):
        return _blocked(body, reason, SCHEDULED_PROVENANCE)

    expected_type = KldMorningMessage if edition == "morning" else KldEveningMessage
    if type(raw_msg) is not expected_type or raw_msg.semantic_qa_source is not None:
        return block("same-invocation collector output required")
    source = str(raw_msg)
    day = date.fromisoformat(expected_date)
    if not _source_title_matches(source, day, edition):
        return block("source region, edition or date mismatch")
    ref = f"run:{os.environ['GITHUB_RUN_ID']}:1:{edition}:{expected_date}:{digest(source)}"
    try:
        if not _sanitizer_fixed_point(body):
            return block("input is not finalized sanitized text")
        qualified = _qualify(body, source, edition, day, SCHEDULED_PROVENANCE, ref)
        if qualified is None:
            return block("existing safety guard does not validate this body")
        signals = tuple(qualified + _scheduled_visibility(
            body, source, edition, day, ref, raw_msg.visibility_context))
        # No fixture-bound NOAA or unbound AQI/UV/radiation promotion.
        p = _build_ordered(body, expected_date=expected_date, edition=edition,
                           expected_body_sha256=digest(body), provenance=SCHEDULED_PROVENANCE,
                           signals=signals, astro_scoped=_astro_background_proof(body, source),
                           scheduled_ref=ref)
        if p.state != "PREVIEW_ONLY":
            return p
        if not _delivery_integrity(body, p) or not _visual_parity(body, p.body, edition, visibility_context):
            return block("delivery or visual semantic parity mismatch")
    except Exception as exc:
        # Optional ordering must never break the already finalized baseline.
        # Temporal checks are deliberately outside this exception boundary.
        logging.warning("KLD_E2W_SCHEDULED: ordering fallback (%s)", type(exc).__name__)
        return block("optional ordering exception")
    cycle.require_open()
    cycle.require_text(p.body)
    return replace(p, state="SCHEDULED_REORDER", production_eligible=True)

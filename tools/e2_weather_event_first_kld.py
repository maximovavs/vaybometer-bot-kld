"""Offline Event-First editorial preview for KLD. No I/O, no publisher.

Input is an already safety-processed body plus reviewed, body-bound signals.
This is not a weather classifier or an authenticator of source provenance.
Only archival text replay and synthetic guard output are admitted. Reading
anchors are navigation aids, not independently publishable short posts.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from html.parser import HTMLParser
import re

from geomagnetic_history import kp_g_level

REGION = "KLD"
HAZARD_PREFIXES = ("⚠️ Штормовое предупреждение:",)
LIMITATION_PREFIXES = ("⚠️ Данные по Калининграду обновились не полностью;", "⚠️ Погодные данные на завтра неполные.")
RADIATION_PREFIXES = ("🧪 Частный датчик радиации:",)
FOOTER_PREFIX = "#Калининград"


def CAUTION_MATCH(text: str) -> bool:
    # Exact lower-tier wording from Storm & Marine Safety R2.
    return text == "⚠️ По прогнозу: штормовые условия; на побережье и открытых участках нужна осторожность."


def TITLE_MATCH(title: str, edition: str, day: date) -> bool:
    prefix = "Калининград сегодня" if edition == "morning" else "Калининградская область завтра"
    return title == f"<b>🌅 {prefix} ({day:%d.%m.%Y})</b>"

REPOSITORY = "maximovavs/vaybometer-bot-kld"
PRIORITY = {"hazard": 0, "caution": 1, "limitation": 1,
            "visibility": 2, "air": 3, "uv": 3,
            "geomag": 3, "radiation": 3}
SAFETY = {"hazard", "caution", "limitation"}
MODES = {"ARCHIVE_GUARD_REPLAY", "SYNTHETIC_GUARD_OUTPUT"}
# Distinct internal scheduled collector ordering; never a fixture/replay mode.
SCHEDULED_PROVENANCE = "KLD_SCHEDULED_COLLECTOR_OUTPUT"
SCHEDULED_KINDS = SAFETY | {"visibility"}
ENV_PREFIXES = {"visibility": ("🌫 Видимость:",),
                "air": ("🏭 Воздух:", "🏭 Воздух сейчас:", "🏭 Воздух завтра:"),
                "uv": ("☀️ УФ ",), "geomag": ("🛰 Пик Kp за 24 ч:",),
                "radiation": RADIATION_PREFIXES}
EXCLUDED_WARNING = ("⚠️ Астроритм:", "⚠️ Главный нюанс:", "⚠️ Нюанс:")
# Astro "general background" row; exempt from the warning block only with proof.
ASTRO_BACKGROUND_PREFIX = "⚠️ Общий фон: "
ASTRO_BACKGROUND_ROW = ASTRO_BACKGROUND_PREFIX + "неблагоприятный день."
# These are provenance/qualifier guards, not new meteorological thresholds.
UNCERTAIN = re.compile(r"н/д|не подтверж|не ожида|без шторма|без грозы|вероятно, не|устарел|данные недоступны", re.I)


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Signal:
    kind: str
    text: str
    scope_anchor: str
    time_anchor: str
    evidence_ref: str


@dataclass(frozen=True)
class Preview:
    state: str
    reason: str
    body: str
    lead: str
    read3: tuple[int, ...]
    read15: tuple[int, ...]
    read60: tuple[int, ...]
    provenance: str
    production_eligible: bool = False


class _Inline(HTMLParser):
    """Reject moving lines across unbalanced/unsupported markup boundaries."""
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.stack = []
        self.ok = True

    def handle_starttag(self, tag, attrs):
        if tag not in {"b", "strong", "i", "em", "u", "s", "code", "a", "tg-spoiler", "span"}:
            self.ok = False
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.ok = False

    def handle_startendtag(self, tag, attrs):
        self.ok = False

    def handle_comment(self, data):
        self.ok = False

    def handle_decl(self, decl):
        self.ok = False

    def unknown_decl(self, data):
        self.ok = False


def _inline(text: str) -> bool:
    p = _Inline()
    try:
        p.feed(text)
        p.close()
    except (ValueError, AssertionError):
        return False
    return p.ok and not p.stack


def _plain(text: str) -> str:
    return re.sub(r"</?b>", "", text).strip()


def _mandatory(line: str) -> bool:
    s = _plain(line)
    return ((s.startswith("⚠️") and not s.startswith(EXCLUDED_WARNING))
            or s.startswith(HAZARD_PREFIXES))


def _eligible(signal: Signal, provenance: str, edition: str) -> bool:
    s = _plain(signal.text)
    if edition == "morning" and re.search(r"\bзавтра\b", s, re.I):
        return False
    if edition == "evening" and re.search(r"\b(?:сейчас|сегодня)\b", s, re.I):
        return False
    if signal.kind == "hazard":
        # No verified historical provider snapshot is available in this R1.
        # A text replay must not become a confirmed hazard via this adapter.
        return (provenance in {"SYNTHETIC_GUARD_OUTPUT", SCHEDULED_PROVENANCE}
                and s.startswith(HAZARD_PREFIXES) and not UNCERTAIN.search(s))
    if signal.kind == "caution":
        return CAUTION_MATCH(s)
    if signal.kind == "limitation":
        return s.startswith(LIMITATION_PREFIXES)
    if signal.kind in ENV_PREFIXES:
        if not (s.startswith(ENV_PREFIXES[signal.kind]) and not UNCERTAIN.search(s)
                and not s.endswith(":")):
            return False
        # Promote only explicitly labelled, reviewed environmental signals.
        # Do not compute a new AQI/UV/Kp/radiation threshold or infer a cause.
        low = s.lower()
        if signal.kind == "visibility":
            return (any(x in low for x in ("снижена", "ограничена", "плохая видимость", "плотный туман"))
                    and not any(x in low for x in ("не снижена", "не ограничена", "без тумана")))
        if signal.kind == "uv":
            return bool(re.search(r"(?:—|\()\s*(?:очень высокий|высокий|экстремальный)\b", low))
        if signal.kind == "air":
            # Current and forecast air are not interchangeable. In an evening
            # edition require an explicit tomorrow/forecast label; in a morning
            # edition require an observation label. Preserve the time anchor.
            if signal.time_anchor not in s or (edition == "evening" and not any(
                    x in low for x in ("завтра", "по прогнозу"))) or (edition == "morning"
                    and not any(x in low for x in ("сейчас", "наблюдение"))):
                return False
            return bool(re.search(r"(?:AQI\s*\d+(?:[.,]\d+)?\s*\((?:неблагоприятный|высокий|очень высокий)\)|"
                                  r"(?:неблагоприятный|очень высокий|высокий)\s*\(AQI\s*\d+(?:[.,]\d+)?\))", s, re.I))
        if signal.kind == "geomag":
            # This is a reviewed 24-hour *observed peak*, not a current storm.
            # Reuse the existing unrounded NOAA scale, not a new threshold.
            match = re.fullmatch(r"🛰 Пик Kp за 24 ч: (\d+(?:\.\d+)?) \((G[1-5])\) • "
                                 r"(\d{2}\.\d{2} \d{2}:\d{2}–\d{2}\.\d{2} \d{2}:\d{2} UTC) • полнота COMPLETE \(8/8\)\.", s)
            return (edition == "morning" and match is not None
                    and match[3] == signal.time_anchor and kp_g_level(float(match[1])) == match[2])
        if signal.kind == "radiation":
            return (edition == "morning" and "выше контрольного уровня" in low
                    and bool(re.search(r"\d+(?:[.,]\d+)?\s*(?:μSv/h|µSv/h|мкЗв/ч)", s, re.I))
                    and bool(re.fullmatch(r"\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}", signal.time_anchor))
                    and signal.scope_anchor in s and signal.time_anchor in s)
        return False
    return False


def _peak_interval_near_edition(anchor: str, day: date) -> bool:
    """Only a complete UTC three-hour bar near this edition. Not freshness proof."""
    try:
        start_s, end_s = anchor.removesuffix(" UTC").split("–")
        for start_day in (day - timedelta(days=1), day):
            start = datetime.strptime(f"{start_day.year} {start_s}", "%Y %d.%m %H:%M")
            if start.date() != start_day or start.minute or start.hour % 3:
                continue
            end = start + timedelta(hours=3)
            if end.strftime("%d.%m %H:%M") == end_s and end.date() <= day:
                return True
    except (ValueError, OverflowError):
        pass
    return False


def build_preview(body: str, *, expected_date: str, edition: str,
                  expected_body_sha256: str, provenance: str,
                  signals: tuple[Signal, ...] = (),
                  astro_scoped: frozenset[int] = frozenset(), pinned: int = 0) -> Preview:
    """Offline API: never accept scheduled collector provenance."""
    return _build_ordered(body, expected_date=expected_date, edition=edition,
                          expected_body_sha256=expected_body_sha256, provenance=provenance,
                          signals=signals, astro_scoped=astro_scoped, pinned=pinned)


def _build_ordered(body: str, *, expected_date: str, edition: str,
                   expected_body_sha256: str, provenance: str,
                   signals: tuple[Signal, ...] = (),
                   astro_scoped: frozenset[int] = frozenset(), pinned: int = 0,
                   scheduled_ref: str | None = None) -> Preview:
    """Move exact reviewed standalone lines; leave all other bytes/lines intact.

    A caller must supply reviewed signals from the existing regional guards;
    their presence is not proof of freshness. The private scheduled entry is
    restricted to the same-run collector adapter, never a fixture reference.
    Indexes are zero-based in the returned full body split on LF, and are not
    cropped texts. Unknown warning grammar prevents any reordering.
    """
    if not isinstance(body, str):
        raise TypeError("body must be text")
    lines = body.split("\n")
    all_indexes = tuple(range(len(lines)))

    def blocked(reason: str) -> Preview:
        return Preview("BLOCKED", reason, body, "", (), (), all_indexes, provenance)

    live = scheduled_ref is not None
    if live:
        provenance_ok = (provenance == SCHEDULED_PROVENANCE
                         and isinstance(scheduled_ref, str)
                         and re.fullmatch(r"run:[1-9]\d*:1:" + re.escape(edition)
                                          + ":" + re.escape(expected_date)
                                          + r":[0-9a-f]{64}", scheduled_ref) is not None)
    else:
        provenance_ok = isinstance(provenance, str) and provenance in MODES
    if not provenance_ok or expected_body_sha256 != digest(body):
        return blocked("provenance/body digest mismatch")
    if not isinstance(signals, tuple) or edition not in ("morning", "evening") or "\r" in body or "\x00" in body:
        return blocked("unsupported edition or line separator")
    try:
        day = date.fromisoformat(expected_date)
    except (TypeError, ValueError):
        return blocked("invalid target date")
    if expected_date != day.isoformat() or not TITLE_MATCH(lines[0], edition, day):
        return blocked("region/edition/date mismatch")
    footer = max((i for i, line in enumerate(lines) if line.strip()), default=0)
    if footer == 0 or not lines[footer].startswith(FOOTER_PREFIX) or any(
            not _inline(line) for line in lines):
        return blocked("unknown footer or cross-line markup")
    if any(line.startswith("<b>🌅") for line in lines[1:footer]):
        return blocked("multiple edition titles")
    found = {}
    for signal in signals:
        if not isinstance(signal, Signal) or signal.kind not in PRIORITY or not all(
                isinstance(x, str) and x.strip() for x in (signal.text, signal.scope_anchor,
                signal.time_anchor, signal.evidence_ref)):
            return blocked("invalid reviewed signal")
        ref_ok = (signal.kind in SCHEDULED_KINDS and signal.evidence_ref == scheduled_ref
                  if live else
                  bool(re.fullmatch(r"git:" + re.escape(REPOSITORY) + r"@[0-9a-f]{40}:[^\s]+", signal.evidence_ref))
                  if provenance == "ARCHIVE_GUARD_REPLAY" else signal.evidence_ref.startswith("fixture:")
                  and len(signal.evidence_ref) > len("fixture:"))
        if not ref_ok:
            return blocked("wrong evidence reference mode or repository")
        indexes = [i for i, line in enumerate(lines) if line == signal.text]
        if len(indexes) != 1 or not 0 < indexes[0] < footer or indexes[0] in found:
            return blocked("missing, ambiguous or duplicate signal line")
        if not _eligible(signal, provenance, edition):
            return blocked("unqualified signal")
        # Scope/time may live in the unchanged edition title or the exact line.
        # Never move a row whose supplied anchors depend on an omitted heading.
        context = _plain(lines[0]) + "\n" + _plain(signal.text)
        if signal.scope_anchor not in context or signal.time_anchor not in context:
            return blocked("scope/time anchor absent")
        if signal.kind == "radiation" and not signal.time_anchor.startswith(f"{day:%d.%m.%Y} "):
            return blocked("sensor observation date differs from edition")
        if signal.kind == "geomag" and not _peak_interval_near_edition(signal.time_anchor, day):
            return blocked("invalid observed three-hour peak interval")
        found[indexes[0]] = signal
    # A caller may exempt only exact astro-background rows it has proven to lie
    # inside the astro section of both source and body. They are never moved
    # and never become signals; every other warning row still blocks.
    first_header = next((i for i in range(1, footer) if re.fullmatch(r"[^<]*<b>[^<]+</b>\s*", lines[i])), footer)
    if not isinstance(astro_scoped, frozenset) or any(
            not isinstance(i, int) or not first_header < i < footer or i in found
            or lines[i] != ASTRO_BACKGROUND_ROW for i in astro_scoped):
        return blocked("invalid astro scope proof")
    if any(_mandatory(line) and i not in found and i not in astro_scoped for i, line in enumerate(lines)):
        return blocked("unreviewed warning; retain original order")
    if not found:
        return Preview("NO_QUALIFIED_LEAD", "no eligible event; not a calm verdict", body, "", (0,), (), all_indexes, provenance)
    ordered = sorted(found, key=lambda i: (PRIORITY[found[i].kind], i))
    primary = ordered[0]
    moved = [i for i in ordered if found[i].kind in SAFETY] or [primary]
    # R1 admits only the top-level pre-section band. Do not detach a city,
    # sport, warning detail or astro/environment row from its named subsection.
    # A future integration needs evidence for complete structured blocks.
    def section_header(line: str) -> bool:
        return bool(re.fullmatch(r"[^<]*<b>[^<]+</b>\s*", line))
    first_section = next((i for i in range(1, footer) if section_header(lines[i])), footer)
    if any(i >= first_section or _plain(lines[i]).endswith(":") for i in moved):
        return blocked("incomplete or section-dependent event block")
    if type(pinned) is not int or pinned != 0:
        return blocked("score pinning is not permitted in strict Event-First")
    indexes = [0] + moved + [i for i in range(1, len(lines)) if i not in moved]
    out = "\n".join(lines[i] for i in indexes)
    read3 = tuple(range(1 + len(moved)))
    # Navigation pointers include every alert, practical plan and marine STOP;
    # the full body is always retained and is the only complete preview.
    read15 = tuple(j for j, i in enumerate(indexes) if j in read3 or i in found
                   or _plain(lines[i]).startswith(("⚠️", "✅ План", "😷", "🌫 Видимость:"))
                   or any(word in lines[i].lower() for word in ("sup", "сёрф", "виндсёрф", "кайт", "винг", "волна")))
    return Preview("PREVIEW_ONLY", "reviewed event first; no reclassification", out,
                   lines[primary], read3, read15, all_indexes, provenance)

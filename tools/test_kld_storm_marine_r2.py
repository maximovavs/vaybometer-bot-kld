#!/usr/bin/env python3
"""KLD R2: storm/marine safety through the real safe_test_post entrypoint.

The production preview command (``safe_test_post.py --mode … --format-v2``,
no ``--send``) runs in-process with the non-secret daily workflow flags.
Network is replaced below the application code, before any socket exists:
Open-Meteo forecast/marine requests get deterministic fixture payloads; every
other request is refused inside ``requests``/``urllib`` and recorded here.
The CI runner's socket guard additionally fails the step on any real attempt.
"""
from __future__ import annotations

import contextlib
import io
import json
import math
import os
from pathlib import Path
import re
import runpy
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import urllib.error
import urllib.request

import requests

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tools" / "fixtures"
WORK_DATE = "2026-12-08"

# Non-secret env of .github/workflows/daily_post_klg.yml (checked below for drift).
PROD_COMMON = {
    "TZ": "Europe/Kaliningrad", "DISABLE_LLM_DAILY": "0", "DEBUG_WATER": "0", "GEN_SKIP_SHORT": "1",
    "FORMAT_V2_MORNING_SPACING": "1", "MORNING_FEELS_LIKE": "1", "MORNING_BEST_WINDOW": "1",
    "MORNING_SMART_PLAN": "1", "MORNING_VAYBOMETER_SCORE": "1", "EVENING_VAYBOMETER_SCORE": "1",
    "FORMAT_V2_POLISH": "1", "FORMAT_V2_SCORE_CONCLUSION": "1", "FORMAT_V2_SENSOR_LINE": "1",
    "FORMAT_V2_REASON_CONCLUSION": "1", "FORMAT_V2_MAIN_NUANCE": "1", "FORMAT_V2_ASTRO_CLEANUP": "1",
    "FORMAT_V2_CONFIDENCE_POLISH": "1", "KLD_QUAKES_24H": "1", "KLD_QUAKE_SHOW_CALM": "0",
    "KLD_QUAKE_HOURS": "24", "KLD_QUAKE_RADIUS_KM": "500", "KLD_QUAKE_MIN_MAG": "0.9",
}
PROD_JOB = {
    "morning": {"POST_MODE": "morning", "DAY_OFFSET": "0", "ASTRO_OFFSET": "0", "SHOW_AIR": "1",
                "SHOW_SPACE": "1", "SHOW_SCHUMANN": "1", "DISABLE_SCHUMANN": "0",
                # Repository variable; the published 2026-12-08 post carries its 🛰 line.
                "KLD_GEOMAG_24H_PEAK_ENABLED": "1"},
    "evening": {"POST_MODE": "evening", "DAY_OFFSET": "1", "ASTRO_OFFSET": "1", "SHOW_AIR": "0",
                "SHOW_SPACE": "0", "SHOW_SCHUMANN": "0", "DISABLE_SCHUMANN": "0"},
}
# Secrets and event context are blanked so nothing can authenticate or schedule.
BLANK = ("TELEGRAM_TOKEN_KLG", "TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN", "CHANNEL_ID_KLG", "CHANNEL_ID_TEST",
         "CHANNEL_ID_OVERRIDE", "OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "WORK_DATE",
         "GITHUB_EVENT_SCHEDULE", "KLD_SEMANTIC_QA_ENABLED", "KLD_NOAA_EVIDENCE_DIR")
KNOWN_REFUSED_HOSTS = {
    "air-quality-api.open-meteo.com", "earthquake.usgs.gov", "eurdep.jrc.ec.europa.eu", "radmon.org",
    "services.swpc.noaa.gov", "www.cbr-xml-daily.ru", "www.seismicportal.eu", "marine-api.open-meteo.com#sst",
}

HAZARD_ALERT = "⚠️ Штормовое предупреждение: порывы до 25 м/с; дождь до 10 мм/ч; гроза до 80%."
CAUTION = "⚠️ По прогнозу: штормовые условия; на побережье и открытых участках нужна осторожность."
NEUTRAL_WATER = "🏄 Водные активности: безопасность SUP, сёрфа, кайта, винга и виндсёрфинга на конкретном споте не подтверждена"
REASSURING = re.compile(
    r"для обычных дел нормально|комфортн\w* для обычных дел|можно планировать свободн|"
    r"благоприятн|Отлично|без специальных погодных ограничений", re.I,
)


# ───────────── fixture transport ─────────────
def _weather(scenario: str, hour: int) -> dict:
    if scenario == "storm":   # >= existing ALERT_* thresholds: 25 m/s, 10 mm/h, 80 %
        wind, gust, rain, thunder, vis = 45, 90, (10 if 10 <= hour <= 16 else 1), (80 if 12 <= hour <= 15 else 5), (
            3000 if 4 <= hour <= 10 else 20000)
    elif scenario == "lowtier":  # 16 m/s: storm class, below the 20 m/s alert
        wind, gust, rain, thunder, vis = 30, 58, 1.0, 5, 20000
    else:
        wind, gust, rain, thunder, vis = 9, 14, 0.0, 0, 30000
    return {
        "temperature_2m": 5 + (hour % 12) / 3, "relative_humidity_2m": 85, "dew_point_2m": 2, "visibility": vis,
        "surface_pressure": 1008, "pressure_msl": 1008, "cloud_cover": 20 if scenario == "calm" else 90,
        "weathercode": 95 if thunder >= 50 else 61 if rain >= 1 else 1, "wind_speed_10m": wind,
        "wind_direction_10m": 290, "wind_gusts_10m": gust, "rain": rain, "precipitation": rain,
        "precipitation_probability": 80 if rain else 5, "thunderstorm_probability": thunder,
        "uv_index": 0.5, "uv_index_clear_sky": 0.6,
    }


def _days(query: dict) -> list[str]:
    from datetime import date, timedelta
    start = date.fromisoformat((query.get("start_date") or ["2026-12-06"])[0])
    end = date.fromisoformat((query.get("end_date") or ["2026-12-11"])[0])
    return [(start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1)]


def _forecast(query: dict, scenario: str) -> dict:
    days = _days(query)
    hourly: dict = {"time": []}
    daily: dict = {"time": days}
    for day in days:
        rows = [_weather(scenario, h) for h in range(24)]
        for h, row in enumerate(rows):
            hourly["time"].append(f"{day}T{h:02d}:00")
            for key, value in row.items():
                hourly.setdefault(key, []).append(value)
        for key, value in {
            "temperature_2m_max": max(r["temperature_2m"] for r in rows),
            "temperature_2m_min": min(r["temperature_2m"] for r in rows),
            "weathercode": max(r["weathercode"] for r in rows),
            "wind_speed_10m_max": max(r["wind_speed_10m"] for r in rows),
            "wind_gusts_10m_max": max(r["wind_gusts_10m"] for r in rows),
            "uv_index_max": 0.6, "precipitation_sum": sum(r["rain"] for r in rows),
            "sunrise": f"{day}T08:50", "sunset": f"{day}T16:12",
        }.items():
            daily.setdefault(key, []).append(value)
    current = {k: v[12] for k, v in hourly.items() if k != "time"}
    current.update(time=f"{days[0]}T12:00", weather_code=current["weathercode"])
    return {
        "timezone": (query.get("timezone") or ["UTC"])[0], "hourly": hourly, "daily": daily, "current": current,
        "current_weather": {"temperature": current["temperature_2m"], "windspeed": current["wind_speed_10m"],
                            "winddirection": 290, "weathercode": current["weathercode"], "time": current["time"]},
    }


def _marine(variant: str) -> dict:
    """Local (Europe/Kaliningrad) marine rows; only 2026-12-09 12:00 carries 0.9 m."""
    from datetime import datetime, timedelta, timezone
    noon_value = {"invalid": -0.5, "nonfinite": "__NAN__"}.get(variant, 0.9)
    times, height = [], []
    if variant == "utc_aware":   # explicit UTC stamps: 10:00Z is 12:00 local
        start = datetime(2026, 12, 7, 22, tzinfo=timezone.utc)   # 2026-12-08 00:00 local
        times = [(start + timedelta(hours=n)).strftime("%Y-%m-%dT%H:%MZ") for n in range(72)]
        height = [0.9 if n == 36 else 1.6 for n in range(72)]
    else:
        for day in ("2026-12-08", "2026-12-09", "2026-12-10"):
            for h in range(24):
                noon = day == "2026-12-09" and h == 12
                if variant == "missing" and noon:
                    continue
                times.append(f"{day}T{h:02d}:{30 if variant == 'offset' else 0:02d}")
                height.append(noon_value if noon else 1.6)
        if variant == "duplicate":
            times.append("2026-12-09T12:00")
            height.append(0.9)
    return {"hourly": {"time": times, "wave_height": height, "wave_period": [5.0] * len(times)}}


class _Transport:
    def __init__(self, scenario: str, marine: str):
        self.scenario, self.marine = scenario, marine
        self.refused: list[str] = []
        self.forecast = self.marine_calls = 0

    def _json(self, request, payload) -> requests.Response:
        # A corrupt row as a lenient JSON producer could send it (bare NaN token).
        body = json.dumps(payload).replace('"__NAN__"', "NaN")
        response = requests.Response()
        response.status_code, response._content = 200, body.encode()
        response.headers["Content-Type"] = "application/json"
        response.url, response.request, response.encoding = request.url, request, "utf-8"
        return response

    def send(self, _adapter, request, **_kwargs):
        parts = urlsplit(request.url)
        if parts.netloc == "api.open-meteo.com" and parts.path == "/v1/forecast":
            self.forecast += 1
            return self._json(request, _forecast(parse_qs(parts.query), self.scenario))
        query = parse_qs(parts.query)
        if (parts.netloc == "marine-api.open-meteo.com" and parts.path == "/v1/marine"
                and query.get("hourly") == ["wave_height,wave_period"]):
            self.marine_calls += 1
            return self._json(request, _marine(self.marine))
        # Sea-surface temperature (air.get_sst) stays unavailable: optional for safety text.
        self.refused.append(parts.netloc + ("#sst" if "sea_surface_temperature" in parts.query else ""))
        raise requests.ConnectionError("KLD R2 fixture transport: refused " + parts.netloc)

    def open(self, _director, fullurl, *_args, **_kwargs):
        url = fullurl.full_url if hasattr(fullurl, "full_url") else str(fullurl)
        self.refused.append(urlsplit(url).netloc)
        raise urllib.error.URLError("KLD R2 fixture transport: refused")


# Libraries that sibling suites in the same CI process may replace with stubs
# (test_format_v2_evening_kld.py uses sys.modules.setdefault). The entrypoint
# needs the real ones; the stubs are restored afterwards.
_STUBBABLE = ("pendulum", "telegram")
_REAL_LIBS: dict = {}


def _lib(name: str) -> bool:
    return name.split(".", 1)[0] in _STUBBABLE


@contextlib.contextmanager
def _fresh_application_modules():
    """Fresh-process semantics: application modules read env at import time."""
    def app() -> dict:
        return {name: mod for name, mod in list(sys.modules.items())
                if Path(str(getattr(mod, "__file__", "") or "")).parent == ROOT}
    saved = app()
    saved_libs = {name: mod for name, mod in list(sys.modules.items()) if _lib(name)}
    for name in [*saved, *saved_libs]:
        del sys.modules[name]
    sys.modules.update(_REAL_LIBS)   # imported once, reused (extension modules)
    try:
        import pendulum
        import telegram
        assert getattr(pendulum, "__spec__", None) and getattr(telegram, "__spec__", None)
        yield
    finally:
        _REAL_LIBS.update({name: mod for name, mod in sys.modules.items() if _lib(name)})
        for name in [*app(), *[n for n in list(sys.modules) if _lib(n)]]:
            sys.modules.pop(name, None)
        sys.modules.update(saved_libs)
        sys.modules.update(saved)


def run_entrypoint(mode: str, scenario: str, *, marine: str = "exact", source: str | None = None,
                   overrides: dict | None = None, legacy_layout: bool = False) -> SimpleNamespace:
    transport = _Transport(scenario, marine)
    env = {**PROD_COMMON, **PROD_JOB[mode], **(overrides or {})}
    with tempfile.TemporaryDirectory() as tmp, _fresh_application_modules(), contextlib.ExitStack() as stack:
        env["VAYBOMETER_CACHE_DIR"] = os.path.join(tmp, "cache")
        # Explicit non-scheduled dry-run context; retain the production fail-closed guard.
        env["GITHUB_EVENT_NAME"] = "workflow_dispatch"
        argv = ["safe_test_post.py", "--mode", mode, "--format-v2", "--date", WORK_DATE]
        if mode == "morning":
            argv += ["--visibility-context-out", os.path.join(tmp, "format_v2_visibility_context.json")]
        stack.enter_context(patch.dict(os.environ, env))
        for key in BLANK:
            stack.enter_context(patch.dict(os.environ, {key: ""}))
        stack.enter_context(patch.object(requests.adapters.HTTPAdapter, "send",
                                         lambda self, req, **kw: transport.send(self, req, **kw)))
        stack.enter_context(patch.object(urllib.request.OpenerDirector, "open",
                                         lambda self, url, *a, **kw: transport.open(self, url, *a, **kw)))
        stack.enter_context(patch.object(sys, "argv", argv))
        cwd = os.getcwd()
        os.chdir(ROOT)
        stack.callback(os.chdir, cwd)
        if source is not None:
            import post_common
            stack.enter_context(patch.object(post_common, "build_message", lambda **_kw: source))
        if legacy_layout:
            # Patch only the test's freshly imported presentation seam.
            stack.enter_context(patch("kld_daily_editorial.apply_daily_editorial",
                                      new=lambda body, **_kw: body))
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            runpy.run_path(str(ROOT / "safe_test_post.py"), run_name="__main__")
        from kld_image_first import extract_format_v2_message   # production extraction
        out = stdout.getvalue()
    raw = out.split("===== RAW MESSAGE BEGIN =====", 1)[1].split("===== RAW MESSAGE END =====", 1)[0].strip()
    assert set(transport.refused) <= KNOWN_REFUSED_HOSTS, sorted(set(transport.refused) - KNOWN_REFUSED_HOSTS)
    return SimpleNamespace(final=extract_format_v2_message(out), raw=raw, transport=transport)


def _line(text: str, prefix: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip().startswith(prefix)]


# ───────────── entrypoint checks ─────────────
def entrypoint_flags_match_daily_workflow() -> None:
    workflow = (ROOT / ".github" / "workflows" / "daily_post_klg.yml").read_text(encoding="utf-8")
    for key, value in {**PROD_COMMON, **PROD_JOB["morning"], **PROD_JOB["evening"]}.items():
        if key == "KLD_GEOMAG_24H_PEAK_ENABLED":
            assert "KLD_GEOMAG_24H_PEAK_ENABLED:" in workflow
            continue
        assert re.search(rf"^\s+{key}:\s+\"?{re.escape(value)}\"?\s*$", workflow, re.M) or (
            key == "TZ" and "TZ: Europe/Kaliningrad" in workflow), key
    assert 'args = ["safe_test_post.py", "--mode", "morning", "--format-v2"]' in workflow
    assert 'args = ["safe_test_post.py", "--mode", "evening", "--format-v2"]' in workflow


def morning_confirmed_hazard_outranks_editorial() -> None:
    result = run_entrypoint("morning", "storm")
    final, raw = result.final, result.raw
    assert final.count(HAZARD_ALERT) == 1 and final.count("Штормовое предупреждение") == 1, final
    assert CAUTION not in final and "около 3000 м" in final, final
    assert _line(final, "✨ VayboMeter") == ["✨ VayboMeter: н/д — опасные погодные явления."], final
    assert _line(final, "💬") == [
        "💬 По-человечески: по прогнозу опасная погода; выходы к морю и на открытые участки лучше отложить, "
        "обычные дела — только по необходимости и с запасом времени."], final
    assert _line(final, "✅ План:") == [
        "✅ План: следить за обновлением предупреждения; прогулки и поездки к морю отложить; "
        "в дороге держать запас времени и дистанции."], final
    assert not REASSURING.search(final), final
    for line in _line(final, "💚"):
        assert not re.search(r"прогул|поездк|выход|пляж", line), line
    # Collector contract: the alert is a weather-section fact, before astrology.
    lines = raw.splitlines()
    alert_at = next(i for i, line in enumerate(lines) if line.startswith("⚠️ Штормовое предупреждение:"))
    astro_at = next(i for i, line in enumerate(lines) if "Астрособытия" in line)
    assert alert_at < astro_at, raw
    assert result.transport.forecast and not result.transport.marine_calls


def morning_alert_survives_without_space_block() -> None:
    # safe_test_post only setdefaults SHOW_SPACE: an operator's 0 must not hide the alert in astro.
    final = run_entrypoint("morning", "storm", overrides={"SHOW_SPACE": "0"}).final
    assert final.count(HAZARD_ALERT) == 1 and CAUTION not in final, final


def morning_lower_tier_keeps_caution_and_editorial() -> None:
    final = run_entrypoint("morning", "lowtier").final
    assert final.count(CAUTION) == 1 and "Штормовое предупреждение" not in final, final
    assert re.search(r"✨ VayboMeter: \d+\.\d/10", final) and "опасные погодные явления" not in final, final
    assert "следить за обновлением предупреждения" not in final, final


def morning_calm_has_no_alert() -> None:
    final = run_entrypoint("morning", "calm").final
    assert "Штормовое" not in final and CAUTION not in final and "/10" in final, final


def _historic_replay_fixture() -> tuple[str, list[str]]:
    """2026-12-08 production text through the production preview command.

    Published (run head 9e69acf0) vs main: the regional line needs the structured
    raw-message attribute absent from the archived text; hashtags changed in
    E1-R1 (#104); R1 adds the lower-tier caution. Score stays the published 4.8.
    """
    source = (FIXTURES / "kld_storm_marine_r2_20261208_source.txt").read_text(encoding="utf-8")
    published = (FIXTURES / "kld_storm_marine_r2_20261208_published.txt").read_text(encoding="utf-8")
    expected = [line for line in published.strip().splitlines() if not line.startswith("🌡 По области:")]
    expected.insert(next(i for i, l in enumerate(expected) if l.startswith("✨ VayboMeter")) + 1, CAUTION)
    expected[-1] = "#Калининград #Погода #Сегодня"
    return source, expected


def morning_historic_replay_matches_publication() -> None:
    source, expected = _historic_replay_fixture()
    result = run_entrypoint("morning", "calm", source=source, legacy_layout=True)
    assert result.final.strip().splitlines() == expected, result.final
    assert "4.8/10 — сложный" in result.final
    assert not result.transport.forecast


def morning_historic_replay_e3_moves_only_plan() -> None:
    source, expected = _historic_replay_fixture()
    plan = "✅ План: утром оставить запас дистанции и времени; позже сверить ветер и осадки."
    visibility = "🌫 Видимость: утром местами снижена; местами около 3140 м; на дорогах и у побережья обзор короче обычного."
    assert expected.count(plan) == expected.count(visibility) == 1
    assert expected.index(visibility) < expected.index(plan)
    expected.remove(plan)
    expected.insert(expected.index(visibility) + 1, plan)
    result = run_entrypoint("morning", "calm", source=source)
    assert result.final.strip().splitlines() == expected, result.final
    assert "4.8/10 — сложный" in result.final
    assert not result.transport.forecast


def evening_neutral_marine_note_is_not_a_sup_stop() -> None:
    result = run_entrypoint("evening", "calm", marine="exact")
    final = result.final
    assert result.raw.count(NEUTRAL_WATER) == 1 and final.count(NEUTRAL_WATER) == 1, final
    assert not _line(final, "🛶 SUP:") and not REASSURING.search(final), final
    assert result.raw.count(" • 0.9 м") == 5 and " • 1.6 м" not in result.raw, result.raw


def evening_storm_keeps_real_stops() -> None:
    final = run_entrypoint("evening", "storm").final
    assert "⚠️ Штормовое предупреждение: гроза, порывы до 25 м/с, сильный дождь." in final, final
    assert "✨ VayboMeter завтра: н/д — опасные погодные явления." in final, final
    assert "🛶 SUP: выход не рекомендован при опасных явлениях; проверьте предупреждения и фактические условия." in final
    assert "🏄 Сёрф: выход не рекомендован" in final and not REASSURING.search(final), final


def evening_marine_slot_fixtures() -> None:
    for variant, shown in (("exact", True), ("utc_aware", True), ("missing", False), ("offset", False),
                           ("duplicate", False), ("invalid", False), ("nonfinite", False)):
        result = run_entrypoint("evening", "calm", marine=variant)
        waves = re.findall(r" • (\d+\.\d) м\b", result.raw)
        assert waves == (["0.9"] * 5 if shown else []), (variant, waves)
        assert result.transport.marine_calls == 5, (variant, result.transport.marine_calls)
        assert "Отлично" not in result.raw + result.final, variant


# ───────────── targeted unit checks ─────────────
def wave_values_must_be_finite_non_negative_numbers() -> None:
    import post_common
    from test_kld_storm_marine_r1 import CLOCK, TZ
    for value, expected in ((-0.5, None), (float("nan"), None), (float("inf"), None), (True, None),
                            ("1.2", None), (None, None), (0.0, 0.0), (1.25, 1.25)):
        payload = {"hourly": {"time": ["2026-12-09T12:00"], "wave_height": [value], "wave_period": [value]}}
        response = SimpleNamespace(raise_for_status=lambda: None, json=lambda p=payload: p)
        with patch.object(post_common, "pendulum", CLOCK), patch.object(
            post_common, "requests", SimpleNamespace(get=lambda *_a, **_kw: response)
        ):
            got = post_common._fetch_wave_for_tomorrow(54.65, 20.05, TZ)
        assert got == (expected, expected) and not any(isinstance(x, float) and math.isnan(x) for x in got), (value, got)


def lower_tier_summary_needs_exact_provenance() -> None:
    from format_v2 import _preserve_kld_morning_warning
    body = "<b>🌅 Калининград сегодня</b>\n✨ VayboMeter: 5.0/10 — неустойчивый.\n🏙 Калининград — 6/2 °C"
    summary = "🔎 Итого: воздух 🟢 • шторм • Кр 1.7"
    assert CAUTION in _preserve_kld_morning_warning(body, f"{summary}\n\n✅ Сегодня: вода.")
    for source in (
        f"{summary}\n#Калининград\n✅ Сегодня: вода.",            # not the collector's adjacent Today line
        f"✅ Сегодня: вода.\n{summary}",                           # order reversed
        f"{summary}\n💬 шторм пройдёт\n✅ Сегодня: вода.",         # inserted prose
        "🔎 Итого: воздух 🟢 • без шторма • Кр 1.7\n✅ Сегодня: вода.",
        "🔎 Итого: шторм\n✅ Сегодня: вода.",                       # truncated summary grammar
    ):
        assert CAUTION not in _preserve_kld_morning_warning(body, source), source


def every_alert_reason_must_match_collector_grammar() -> None:
    from format_v2 import _kld_morning_source_alert, _preserve_kld_morning_warning
    ok = "⚠️ Штормовое предупреждение: ветер: порывы до 24 м/с; дождь до 10 мм/ч; гроза до 80%"
    assert _kld_morning_source_alert(ok) == "⚠️ Штормовое предупреждение: порывы до 24 м/с; дождь до 10 мм/ч; гроза до 80%."
    body = "<b>🌅 Калининград сегодня</b>\n✨ VayboMeter: 5.0/10 — неустойчивый.\n🏙 Калининград — 6/2 °C"
    for bad in (
        "⚠️ Штормовое предупреждение: ветер: порывы до 24 м/с; торнадо",
        "⚠️ Штормовое предупреждение: порывы до 24 м/с; дождь до 10 мм/ч; гроза вероятна",
        "⚠️ Штормовое предупреждение: дождь до 10 мм/ч; порывы примерно 30 м/с",
    ):
        assert _kld_morning_source_alert(bad) == "", bad
        assert "порывы до 24 м/с" not in _preserve_kld_morning_warning(body, bad), bad


def sport_stop_grammar_is_word_bound() -> None:
    from format_v2 import _common_sup_water_line
    neutral = NEUTRAL_WATER + "; рекомендаций к выходу нет."
    assert "🛶 SUP:" not in _common_sup_water_line([neutral]), "neutral note became a SUP STOP"
    assert "🛶 SUP:" not in _common_sup_water_line(["🛶 SUP: неопасно у берега"])
    for stop in ("🛶 SUP: опасно", "🛶 SUP: Опасные условия", "🛶 SUP: небезопасно", "🛶 SUP: не безопасно",
                 "🛶 SUP: не рекомендован", "🛶 SUP: запрещено"):
        assert "🛶 SUP: на открытой воде не рекомендован" in _common_sup_water_line([stop]), stop
    storm = _common_sup_water_line([neutral], has_storm=True)
    assert "🛶 SUP: на открытой воде не рекомендован" in storm and "🏄 Сёрф: выход не рекомендован" in storm


def hazard_priority_keeps_facts_and_fail_closed_plan() -> None:
    from format_v2 import _KLD_MISSING_CORE_PLAN, _kld_morning_hazard_priority
    lines = [
        "✨ VayboMeter: 7.1/10 — хороший.", HAZARD_ALERT,
        "💬 По-человечески: прохладно и сыро; для обычных дел нормально в непромокаемой одежде.",
        "🌡 Ощущается: комфортно для обычных дел.", "🌫 Видимость: местами около 3000 м.",
        "💚 В плюсе: спокойные планы, восстановление и прогулки.", "✅ План: дела и прогулка утром/вечером.",
        "#Калининград #Погода #Сегодня",
    ]
    out = "\n".join(_kld_morning_hazard_priority(lines))
    assert "/10" not in out and HAZARD_ALERT in out and "около 3000 м" in out, out
    assert not REASSURING.search(out) and "прогулки." not in out, out
    assert "💚 В плюсе: спокойные планы; восстановление." in out, out
    kept = _kld_morning_hazard_priority([HAZARD_ALERT, _KLD_MISSING_CORE_PLAN])
    assert kept == [HAZARD_ALERT, _KLD_MISSING_CORE_PLAN], kept
    added = _kld_morning_hazard_priority([HAZARD_ALERT, "#Калининград"])
    assert added[1].startswith("✅ План: следить за обновлением предупреждения"), added


def main() -> None:
    checks = (
        entrypoint_flags_match_daily_workflow,
        morning_confirmed_hazard_outranks_editorial,
        morning_alert_survives_without_space_block,
        morning_lower_tier_keeps_caution_and_editorial,
        morning_calm_has_no_alert,
        morning_historic_replay_matches_publication,
        morning_historic_replay_e3_moves_only_plan,
        evening_neutral_marine_note_is_not_a_sup_stop,
        evening_storm_keeps_real_stops,
        evening_marine_slot_fixtures,
        wave_values_must_be_finite_non_negative_numbers,
        lower_tier_summary_needs_exact_provenance,
        every_alert_reason_must_match_collector_grammar,
        sport_stop_grammar_is_word_bound,
        hazard_priority_keeps_facts_and_fail_closed_plan,
    )
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"OK: {len(checks)} KLD storm/marine R2 checks passed")
    from tools.test_kld_weather_payload_r1 import main as payload_checks
    payload_checks()


if __name__ == "__main__":
    main()

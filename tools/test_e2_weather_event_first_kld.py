"""Deterministic offline Event-First presentation regression; synthetic only."""
from collections import Counter
from dataclasses import replace
from pathlib import Path
import sys
import unittest

NETWORK_ATTEMPTS = []
def _deny_network(event, args):
    if event.startswith("socket."):
        NETWORK_ATTEMPTS.append(event)
        raise AssertionError("OFFLINE_NETWORK_FORBIDDEN")
sys.addaudithook(_deny_network)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2_weather_event_first_kld import Signal, build_preview, digest, REPOSITORY

TITLE = '<b>🌅 Калининград сегодня (08.12.2026)</b>'
MODE = 'morning'
SCOPE = 'Калининград'
DAY = "2026-12-08"
FOOTER = '#Калининград #погода #море'
HAZARD = '⚠️ Штормовое предупреждение: порывы до 25 м/с; дождь до 10 мм/ч; гроза до 80%.'
CAUTION = '⚠️ По прогнозу: штормовые условия; на побережье и открытых участках нужна осторожность.'
LIMITATION = '⚠️ Данные по Калининграду обновились не полностью; проверяем источник.'
SCORE = '✨ VayboMeter: н/д — опасные погодные явления.'
VISIBILITY = "🌫 Видимость: утром местами снижена; около 3140 м; на дорогах обзор короче обычного."
MARINE = "🛶 SUP: выход не рекомендован; проверьте фактические условия."
UV = "☀️ УФ 7 — высокий: защита от солнца."
AIR = "🏭 Воздух сейчас: высокий (AQI 110) • PM₂.₅ 30 • замер 08:30."
RADIATION = '🧪 Частный датчик радиации: Калининград, замер 08.12.2026 08:30; 0.35 μSv/h — выше контрольного уровня.'
GEOMAG = "🛰 Пик Kp за 24 ч: 6.00 (G2) • 07.12 18:00–07.12 21:00 UTC • полнота COMPLETE (8/8)."
PLAN = "✅ План: проверить местные предупреждения."
ASTRO = "⚠️ Астроритм: напряжённый (общий фон по лунному календарю)."


def body(*rows):
    return "\n".join((TITLE, SCORE, *rows, "", MARINE, PLAN, ASTRO, FOOTER)) + "\n"


def signal(kind, text, scope=SCOPE, time="08.12.2026", ref="fixture:reviewed-synthetic"):
    return Signal(kind, text, scope, time, ref)


def preview(text, *events, **kwargs):
    params = dict(expected_date=DAY, edition=MODE, expected_body_sha256=digest(text),
                  provenance="SYNTHETIC_GUARD_OUTPUT", signals=tuple(events))
    params.update(kwargs)
    return build_preview(text, **params)


class EditorialContract(unittest.TestCase):
    def assert_blocked(self, result, original):
        self.assertEqual("BLOCKED", result.state)
        self.assertEqual(original, result.body)
        self.assertFalse(result.production_eligible)

    def assert_preserved(self, result, original):
        self.assertEqual("PREVIEW_ONLY", result.state)
        self.assertEqual(Counter(original.split("\n")), Counter(result.body.split("\n")))
        self.assertEqual(original.split("\n")[0], result.body.split("\n")[0])
        self.assertEqual(original.split("\n")[-2:], result.body.split("\n")[-2:])
        self.assertFalse(result.production_eligible)

    def test_hazard_before_score_and_environment(self):
        t = body(UV, VISIBILITY, HAZARD)
        x = preview(t, signal("uv", UV), signal("visibility", VISIBILITY), signal("hazard", HAZARD))
        self.assert_preserved(x, t)
        self.assertEqual(HAZARD, x.body.split("\n")[1])
        self.assertEqual(HAZARD, x.lead)

    def test_qualified_caution_beats_visibility(self):
        t = body(VISIBILITY, CAUTION)
        x = preview(t, signal("visibility", VISIBILITY), signal("caution", CAUTION))
        self.assert_preserved(x, t)
        self.assertEqual(CAUTION, x.lead)

    def test_multiple_safety_signals_before_score(self):
        t = body(CAUTION, VISIBILITY, HAZARD, LIMITATION)
        x = preview(t, signal("caution", CAUTION), signal("visibility", VISIBILITY),
                    signal("hazard", HAZARD), signal("limitation", LIMITATION))
        self.assert_preserved(x, t)
        self.assertEqual([HAZARD, CAUTION, LIMITATION, SCORE], x.body.split("\n")[1:5])

    def test_nonselected_order_preserved(self):
        t = body(VISIBILITY, UV, HAZARD, AIR)
        x = preview(t, signal("hazard", HAZARD), signal("visibility", VISIBILITY))
        self.assert_preserved(x, t)
        self.assertEqual([l for l in t.split("\n") if l != HAZARD],
                         [l for l in x.body.split("\n") if l != HAZARD])

    def test_15_anchor_contains_plan_and_marine_stop(self):
        t = body(VISIBILITY, CAUTION)
        x = preview(t, signal("visibility", VISIBILITY), signal("caution", CAUTION))
        rows = x.body.split("\n")
        self.assertIn(MARINE, [rows[i] for i in x.read15])
        self.assertIn(PLAN, [rows[i] for i in x.read15])
        self.assertIn(CAUTION, [rows[i] for i in x.read3])
        self.assertEqual(tuple(range(len(rows))), x.read60)

    def test_no_signal_is_not_calm(self):
        t = body(VISIBILITY)
        x = preview(t)
        self.assertEqual("NO_QUALIFIED_LEAD", x.state)
        self.assertEqual(t, x.body)
        self.assertIn("not a calm verdict", x.reason)

    def test_digest_guard(self):
        t = body(HAZARD)
        self.assert_blocked(preview(t, signal("hazard", HAZARD), expected_body_sha256="0"*64), t)

    def test_date_edition_region_guard(self):
        t = body(HAZARD)
        self.assert_blocked(preview(t, signal("hazard", HAZARD), expected_date="2026-12-09"), t)
        self.assert_blocked(preview(t, signal("hazard", HAZARD), edition="bad"), t)
        foreign = t.replace(TITLE, "<b>🌅 Other region сегодня (08.12.2026)</b>")
        self.assert_blocked(preview(foreign, signal("hazard", HAZARD)), foreign)

    def test_unsupported_production_mode(self):
        t = body(HAZARD)
        self.assert_blocked(preview(t, signal("hazard", HAZARD), provenance="PRODUCTION"), t)

    def test_archive_cannot_upgrade_hazard(self):
        t = body(HAZARD)
        archive = signal("hazard", HAZARD, ref=f"git:{REPOSITORY}@{'a'*40}:fixture.txt")
        self.assert_blocked(preview(t, archive, provenance="ARCHIVE_GUARD_REPLAY"), t)

    def test_archive_caution_allowed(self):
        t = body(CAUTION)
        archive = signal("caution", CAUTION, ref=f"git:{REPOSITORY}@{'a'*40}:fixture.txt")
        x = preview(t, archive, provenance="ARCHIVE_GUARD_REPLAY")
        self.assert_preserved(x, t)
        self.assertEqual("ARCHIVE_GUARD_REPLAY", x.provenance)

    def test_foreign_archive_reference(self):
        t = body(CAUTION)
        foreign = signal("caution", CAUTION, ref=f"git:other/repo@{'a'*40}:fixture.txt")
        self.assert_blocked(preview(t, foreign, provenance="ARCHIVE_GUARD_REPLAY"), t)

    def test_wrong_scope_time(self):
        t = body(HAZARD)
        self.assert_blocked(preview(t, signal("hazard", HAZARD, scope="Несуществующий район")), t)
        self.assert_blocked(preview(t, signal("hazard", HAZARD, time="17.01.2027")), t)

    def test_duplicate_signal_and_duplicate_source_line(self):
        t = body(HAZARD)
        s = signal("hazard", HAZARD)
        self.assert_blocked(preview(t, s, s), t)
        t = body(HAZARD, HAZARD)
        self.assert_blocked(preview(t, s), t)

    def test_missing_signal_line(self):
        t = body(VISIBILITY)
        self.assert_blocked(preview(t, signal("visibility", VISIBILITY + " extra")), t)

    def test_unreviewed_warning_blocks_environment(self):
        t = body(HAZARD, UV)
        self.assert_blocked(preview(t, signal("uv", UV)), t)

    def test_unknown_warning_and_multiline_section(self):
        for extra in ("⚠️ <b>Предупреждение</b>\nМестами опасность.",
                      "🌊 <b>Морские города</b>\n" + HAZARD):
            t = body(UV, extra)
            events = (signal("hazard", HAZARD),) if HAZARD in extra else (signal("uv", UV),)
            self.assert_blocked(preview(t, *events), t)

    def test_stale_or_negated_not_hazard(self):
        for extra in (HAZARD + " (актуальность не подтверждена)", HAZARD + " — не ожидается"):
            t = body(extra)
            self.assert_blocked(preview(t, signal("hazard", extra)), t)

    def test_environment_standalone(self):
        for kind, line in (("visibility", VISIBILITY), ("uv", UV), ("air", AIR), ("radiation", RADIATION)):
            with self.subTest(kind=kind):
                t = body(line)
                time = ("08.12.2026 08:30" if kind == "radiation" else
                        ("завтра" if MODE == "evening" else "08:30") if kind == "air" else "08.12.2026")
                s = signal(kind, line, scope=SCOPE, time=time)
                x = preview(t, s)
                if kind == "radiation" and MODE == "evening":
                    self.assert_blocked(x, t)
                else:
                    self.assert_preserved(x, t)
                    self.assertEqual(line, x.lead)

    def test_below_g1_or_incomplete_peak_is_not_event(self):
        for line in (GEOMAG.replace("(G2)", "(ниже G1)"), GEOMAG.replace("COMPLETE (8/8)", "PARTIAL (7/8)")):
            t = body(line)
            self.assert_blocked(preview(t, signal("geomag", line)), t)

    def test_peak_requires_morning_and_preserves_utc(self):
        t = body(GEOMAG)
        x = preview(t, signal("geomag", GEOMAG, time="07.12 18:00–07.12 21:00 UTC"))
        if MODE == "morning":
            self.assert_preserved(x, t)
            self.assertEqual(GEOMAG, x.lead)
        else:
            self.assert_blocked(x, t)

    def test_no_night_meteogate_meteoalarm_cyclone_inference(self):
        t = body("🌡 Ночь: н/д", "MeteoGate: н/д", "MeteoAlarm: н/д", "Циклон: н/д")
        self.assertEqual(t, preview(t).body)
        self.assert_blocked(preview(t, signal("night_minimum", "🌡 Ночь: н/д")), t)

    def test_astro_finance_not_weather(self):
        for line in (ASTRO, "💱 Курсы: EUR/RUB 100.", "🧲 Космопогода: спокойно."):
            t = body(line) if line != ASTRO else body()
            self.assert_blocked(preview(t, signal("weather", line)), t)

    def test_malformed_html_and_footer(self):
        t = body(VISIBILITY).replace(SCORE, "<b>" + SCORE)
        self.assert_blocked(preview(t, signal("visibility", VISIBILITY)), t)
        t = body(VISIBILITY).replace(FOOTER, "#другой")
        self.assert_blocked(preview(t, signal("visibility", VISIBILITY)), t)

    def test_stale_current_air_not_tomorrow_or_wrong_edition(self):
        line = AIR.replace("Воздух завтра:" if MODE == "evening" else "Воздух сейчас:",
                           "Воздух сейчас:" if MODE == "evening" else "Воздух завтра:")
        t = body(line)
        self.assert_blocked(preview(t, signal("air", line)), t)

    def test_generic_editorial_scenario_not_an_event(self):
        line = "🧭 Главное завтра: спокойный день."
        t = body(line)
        self.assert_blocked(preview(t, signal("weather", line)), t)

    def test_untimed_environment_and_wrong_sensor_day(self):
        for kind, line in (("air", "🏭 Воздух: высокий (AQI 110)."),
                           ("radiation", RADIATION.replace("08.12.2026", "07.12.2026")),
                           ("geomag", GEOMAG)):
            t = body(line)
            time = "07.12.2026 08:30" if kind == "radiation" else "08.12.2026"
            self.assert_blocked(preview(t, signal(kind, line, time=time)), t)

    def test_no_network_attempts(self):
        self.assertEqual([], NETWORK_ATTEMPTS)

    def test_idempotent_with_rebound_digest(self):
        t = body(HAZARD, CAUTION)
        sig = (signal("hazard", HAZARD), signal("caution", CAUTION))
        x = preview(t, *sig)
        self.assert_preserved(x, t)
        y = preview(x.body, *sig)
        self.assertEqual(x.body, y.body)

    def test_no_new_facts_or_scores(self):
        t = body(CAUTION, VISIBILITY)
        x = preview(t, signal("caution", CAUTION), signal("visibility", VISIBILITY))
        self.assert_preserved(x, t)
        self.assertEqual(t.count(SCORE), x.body.count(SCORE))
        self.assertEqual(t.count(MARINE), x.body.count(MARINE))


if __name__ == "__main__":
    unittest.main(verbosity=2)

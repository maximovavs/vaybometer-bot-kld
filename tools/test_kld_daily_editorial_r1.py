"""E3 daily final layout and real publisher ON/OFF parity, offline only."""
from __future__ import annotations

from collections import Counter
import unittest
from unittest.mock import patch

from kld_daily_editorial import apply_daily_editorial, propose_daily_layout
from tools import test_e2w_scheduled_kld as scheduled
from tools.e2w_r2_guarded_kld import _visual_parity


def content(text):
    return [row for row in text.splitlines() if row.strip()]


def plan_rows(text, mode):
    prefix = "✅ План:" if mode == "morning" else "✅ План завтра:"
    return [row for row in content(text) if row.startswith(prefix)]


def plan(text, mode):
    rows = plan_rows(text, mode)
    assert len(rows) == 1, rows
    return rows[0]


class EditorialLayout(unittest.TestCase):
    def run_real(self, raw, mode, target, *, on, baseline=False):
        harness = scheduled.ScheduledOrdering()
        if baseline:
            with patch("kld_daily_editorial.apply_daily_editorial", side_effect=lambda body, **kwargs: body):
                return harness.run_publisher(raw, mode, target, on=on)[0]
        return harness.run_publisher(raw, mode, target, on=on)[0]

    def compare(self, raw, mode, target, *, must_change=False, lead=None, plan_absent=False):
        old = {on: self.run_real(raw, mode, target, on=on, baseline=True) for on in (False, True)}
        new = {on: self.run_real(raw, mode, target, on=on) for on in (False, True)}
        proposed = propose_daily_layout(old[False], mode)
        self.assertIn(content(new[False]), (content(old[False]), content(proposed)))
        for on in (False, True):
            with self.subTest(on=on):
                self.assertEqual(Counter(content(new[False])), Counter(content(new[on])))
                if plan_absent:
                    self.assertEqual([], plan_rows(old[on], mode))
                    self.assertEqual([], plan_rows(new[on], mode))
                    self.assertEqual(old[on], new[on])
                else:
                    self.assertEqual(plan(old[on], mode), plan(new[on], mode))
                self.assertEqual(content(old[on])[0], content(new[on])[0])
                self.assertEqual(content(old[on])[-1], content(new[on])[-1])
                self.assertTrue(_visual_parity(old[on], new[on], mode, None))
                if must_change:
                    self.assertNotEqual(content(old[on]), content(new[on]))
                    self.assertLess(content(new[on]).index(plan(new[on], mode)),
                                    next(i for i, row in enumerate(content(new[on])) if i and "<b>" in row))
                for prefix in ("⚠️", "🧪", "🛰", "🧲", "🌫 Видимость:", "✨ VayboMeter"):
                    self.assertEqual(Counter(row for row in content(old[on]) if row.startswith(prefix)),
                                     Counter(row for row in content(new[on]) if row.startswith(prefix)))
                self.assertEqual(b"", scheduled.audit_bytes())
        if lead:
            self.assertTrue(content(old[True])[1].startswith(lead), old[True])
            self.assertEqual(content(old[True])[1], content(new[True])[1])
        self.assertEqual(Counter(content(new[False])), Counter(content(new[True])))
        return old, new

    def test_normal_morning_and_evening_real_paths(self):
        for mode, target, source in (("morning", "2026-06-19", scheduled.MORNING),
                                     ("evening", "2026-06-20", scheduled.EVENING)):
            with self.subTest(mode=mode):
                # The ordinary evening plan is removed by production astronomy cleanup.
                self.compare(scheduled.source_for(mode, source), mode, target,
                             must_change=mode == "morning", plan_absent=mode == "evening")

    def test_evening_protective_plan_moves_after_warning(self):
        # The real safety path keeps this protective plan with astronomy cleanup on.
        source = scheduled.fixture("test_format_v2_evening_kld.py", "RAIN_EVENING")
        old, new = self.compare(scheduled.source_for("evening", source), "evening",
                                "2026-06-20", must_change=True)
        for on in (False, True):
            with self.subTest(on=on):
                before, after = content(old[on]), content(new[on])
                plan_row = plan(old[on], "evening")
                self.assertIn("при опасных явлениях", plan_row)
                self.assertEqual([row for row in before if row != plan_row],
                                 [row for row in after if row != plan_row])
                warning_indices = [i for i, row in enumerate(after) if row.startswith("⚠️")]
                self.assertTrue(warning_indices)
                self.assertLess(max(warning_indices), after.index(plan_row))

    def test_qualified_visibility_real_paths(self):
        for mode, target in (("morning", "2026-06-19"), ("evening", "2026-06-20")):
            with self.subTest(mode=mode):
                source, ctx, row = scheduled.visibility_case(mode, target)
                self.compare(scheduled.source_for(mode, source, ctx), mode, target, lead=row,
                             plan_absent=mode == "evening")

    def test_hazard_and_incomplete_real_paths(self):
        storm_evening = scheduled.fixture("test_format_v2_evening_kld.py", "STORM_REAL_EVENING")
        alert = "⚠️ Штормовое предупреждение: порывы до 25 м/с; дождь до 10 мм/ч; гроза до 80%."
        severe = scheduled.ARCHIVE.replace("порывы — 15", "порывы — 25")
        severe = scheduled.replace_once(severe, "———\n💱 Курсы", alert + "\n\n———\n💱 Курсы")
        missing_evening = scheduled.replace_once(scheduled.EVENING,
            next(row for row in scheduled.EVENING.splitlines() if row.startswith("Погода:")),
            next(row for row in scheduled.MISSING.splitlines() if row.startswith("Погода:")))
        for mode, target, source, lead in (
                ("morning", "2026-12-08", severe, "⚠️ Штормовое предупреждение:"),
                ("evening", "2026-07-03", storm_evening, "⚠️ Штормовое предупреждение:"),
                ("morning", "2026-07-03", scheduled.MISSING, "⚠️ Данные по Калининграду обновились не полностью;"),
                ("evening", "2026-06-20", missing_evening, "⚠️ Данные по Калининграду обновились не полностью;")):
            with self.subTest(mode=mode, target=target, lead=lead):
                _, new = self.compare(scheduled.source_for(mode, source), mode, target, lead=lead)
                if "Данные по Калининграду" in lead:
                    self.assertNotRegex(new[True], r"VayboMeter(?: завтра| сегодня)?:\s*\d")
                    self.assertIn("проверьте актуальный прогноз", new[True])

    def test_radiation_and_ambiguous_visibility(self):
        target = "2026-06-19"
        source, ctx, row = scheduled.visibility_case("morning", target)
        ambiguous = source.replace(row, row + "\n" + row.replace("3140", "1500"))
        self.compare(scheduled.source_for("morning", ambiguous, ctx), "morning", target)
        sensor = scheduled.replace_once(scheduled.MORNING, "🧪 Safecast: 0.12 мкЗв/ч — фон спокойный.",
            "🧪 Safecast: 0.14 μSv/h, обычно 0.11 — немного выше локального фона; замер 15 мин назад.")
        _, new = self.compare(scheduled.source_for("morning", sensor), "morning", target)
        self.assertIn("замер 15 мин назад.", new[False])

    def test_actual_validation_refuses_visual_mismatch(self):
        raw = scheduled.source_for("morning", scheduled.MORNING)
        body = self.run_real(raw, "morning", "2026-06-19", on=False, baseline=True)
        self.assertNotEqual(body, propose_daily_layout(body, "morning"))
        with patch("tools.e2w_r2_guarded_kld._visual_parity", return_value=False) as visual:
            self.assertEqual(body, apply_daily_editorial(body, source=str(raw), edition="morning"))
            visual.assert_called_once()
        self.assertEqual(b"", scheduled.audit_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)

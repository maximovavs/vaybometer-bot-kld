"""Deterministic morning R1 contract tests; no provider or Telegram transport."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import kld_morning_cycle as cycle

DAY = "2026-12-10"
ENV = {"GITHUB_EVENT_NAME": "schedule", "GITHUB_EVENT_SCHEDULE": '50 4 * * *',
       "GITHUB_RUN_ATTEMPT": "1", "WORK_DATE": ""}

def clock(day, hhmm):
    return datetime.fromisoformat(f"{day}T{hhmm}:00+02:00")

class MorningContractTests(unittest.TestCase):
    def anchored(self, now=None):
        c = cycle.resolve_cycle(ENV, now or clock(DAY, "10:00"))
        return c, dict(ENV, **{cycle.ANCHOR: c.target_date, cycle.ANCHOR_SCHEDULE: c.schedule})

    def test_open_then_noon_and_midnight(self):
        c, env = self.anchored()
        self.assertEqual(cycle.active_cycle(env, now=clock(DAY, "11:59")).target_date, DAY)
        for now in (clock(DAY, "12:00"), clock(DAY, "19:19"), clock("2026-12-11", "00:01"), clock("2026-12-11", "10:00")):
            self.assertRaisesRegex(cycle.MorningCycleError, "slot_expired", c.require_open, now)

    def test_production_late_run(self):
        for when in (clock(DAY, "19:19"), clock(DAY, "00:46")):
            with self.assertRaisesRegex(cycle.MorningCycleError, "slot_expired"):
                cycle.resolve_cycle(ENV, when)

    def test_fail_closed_inputs(self):
        c, env = self.anchored()
        for changes in ({cycle.ANCHOR: ""}, {cycle.ANCHOR: "20261210"},
                        {cycle.ANCHOR_SCHEDULE: ""}, {"GITHUB_RUN_ATTEMPT": "2"},
                        {"GITHUB_RUN_ATTEMPT": ""}, {"GITHUB_EVENT_SCHEDULE": ""},
                        {"WORK_DATE": DAY}, {"GITHUB_EVENT_NAME": "", "GITHUB_ACTIONS": "true"}):
            with self.assertRaises(cycle.MorningCycleError):
                cycle.active_cycle(dict(env, **changes), now=clock(DAY, "10:00"))
        with self.assertRaisesRegex(cycle.MorningCycleError, "naive_clock"):
            cycle.resolve_cycle(ENV, datetime(2026, 12, 10, 10))
        self.assertIsNone(cycle.active_cycle({"GITHUB_EVENT_NAME": "workflow_dispatch", "WORK_DATE": "2026-10-01"}))
        self.assertIsNone(cycle.active_cycle({}))
        self.assertIsNone(cycle.active_cycle({"GITHUB_EVENT_NAME": "pull_request"}))

    def test_payload_identity(self):
        c, _ = self.anchored()
        text = "<b>🌅 Калининград сегодня (10.12.2026)</b>\nПрогноз"
        c.require_text(text)
        c.require_metadata({"forecast_date": DAY, "target_date": DAY})
        for bad in (text.replace("10.12", "11.12"), "No header", text + "\n" + text):
            self.assertRaises(cycle.MorningCycleError, c.require_text, bad)
        self.assertRaises(cycle.MorningCycleError, c.require_metadata, {"forecast_date": "2026-12-11"})

    def test_kld_constant_offset(self):
        for day in ("2026-03-29", "2026-10-25"):
            dt = datetime.fromisoformat(day + "T04:50:00+02:00")
            self.assertEqual(cycle.resolve_cycle(ENV, dt).target_date, day)

    def test_real_morning_workflow_sender_stops_and_keeps_partial_ids(self):
        import ast
        import asyncio
        import textwrap
        import tempfile
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        workflow = (ROOT/".github/workflows/daily_post_klg.yml").read_text("utf-8")
        morning = workflow.split("\n  morning:\n", 1)[1].split("\n  evening:\n", 1)[0]
        inline = "          async def send_extracted_text" + morning.split("          async def send_extracted_text", 1)[1].split('\n          print("Morning post (for today)")', 1)[0]
        tree = ast.parse(textwrap.dedent(inline))
        c, _ = self.anchored()
        times = iter((clock(DAY, "11:59"), clock(DAY, "12:00")))
        calls = []
        class FakeBot:
            def __init__(self, token): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def send_message(self, **kw):
                calls.append(kw["text"])
                return SimpleNamespace(message_id=7)
        ns = dict(Path=Path, os=os, Bot=FakeBot, constants=SimpleNamespace(ParseMode=SimpleNamespace(HTML="HTML")),
                  split_telegram_text=lambda _: ["a", "b"], cycle=SimpleNamespace(require_open=lambda: c.require_open(next(times))))
        exec(compile(tree, "actual_workflow_sender", "exec"), ns)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"TELEGRAM_TOKEN_KLG": "fixture"}):
            path = Path(tmp)/"text.txt"
            path.write_text("fixture")
            with self.assertRaisesRegex(cycle.MorningCycleError, "slot_expired") as cm:
                asyncio.run(ns["send_extracted_text"]("1", str(path), False))
            self.assertEqual(cm.exception.kld_partial_message_ids, [7])
        self.assertEqual(calls, ["a"])

    def test_existing_image_and_preview_hooks_are_reused(self):
        workflow = (ROOT/".github/workflows/daily_post_klg.yml").read_text("utf-8")
        morning = workflow.split("\n  morning:\n", 1)[1].split("\n  evening:\n", 1)[0]
        self.assertLess(morning.index("actions/checkout@v4"), morning.index("kld_morning_cycle.py --github-env"))
        self.assertLess(morning.index("kld_morning_cycle.py --github-env"), morning.index("Restore KLD delivery receipts"))
        self.assertIn("target_date = cycle.target_date", morning)
        for name, markers in (("safe_test_post.py", ("active_cycle(mode)", "base_date.date() != cycle.slot_date")),
                              ("kld_image_first.py", ("active_cycle(mode)", "cycle.require_text(block)", "cycle.require_metadata")),
                              ("tools/kld_visual_fixture_image.py", ('active_cycle(os.getenv("POST_MODE", "evening"))', "cycle.require_metadata(metadata)"))):
            source = (ROOT/name).read_text("utf-8")
            for marker in markers:
                self.assertIn(marker, source)

if __name__ == "__main__":
    unittest.main(verbosity=2)

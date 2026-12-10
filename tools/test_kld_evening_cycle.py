#!/usr/bin/env python3
"""Offline native evening date contract; real orchestration, fake I/O and clocks."""
from __future__ import annotations

import ast
import asyncio
import json
import os
import sys
import textwrap
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import kld_evening_cycle as cycle
from tools.test_kld_morning_cycle_r1 import MorningContractTests
from kld_image_first import (
    FORMAT_V2_BEGIN, FORMAT_V2_END, load_kld_delivery_receipt,
    run_image_first_publication,
)

ENV = {
    "GITHUB_EVENT_NAME": "schedule",
    "GITHUB_EVENT_SCHEDULE": "50 13 * * *",
    "GITHUB_RUN_ATTEMPT": "1",
    "POST_MODE": "evening",
    "WORK_DATE": "",
}
DAY = "2026-11-30"
TARGET = "2026-12-01"
MESSAGE = "<b>🌅 Калининградская область завтра (01.12.2026)</b>\n🌦 морось"
META = {"target_date": TARGET, "forecast_date": TARGET}


def clock(day: str, hour: str) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour}:00+02:00")


class TemporalTests(unittest.TestCase):
    def setUp(self):
        self.now = clock(DAY, "18:30")
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.events = []
        self.message = MESSAGE
        self.meta = META.copy()
        self.expire_after = ""
        self.photo_sent = True
        env = patch.dict(os.environ, ENV | {cycle.ANCHOR: DAY}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        time_patch = patch.object(cycle, "utc_now", side_effect=lambda: self.now)
        time_patch.start()
        self.addCleanup(time_patch.stop)

    def _expire(self):
        self.now = clock(TARGET, "00:00")

    def _run(self, **overrides):
        root = self.root
        def process(cmd, **kwargs):
            self.events.append(cmd[0])
            if cmd[0] == "preview":
                if self.expire_after == "preview":
                    self._expire()
                return SimpleNamespace(returncode=0, stdout=f"{FORMAT_V2_BEGIN}\n{self.message}\n{FORMAT_V2_END}\n")
            # Stand-in image worker; real child send seam has its own test below.
            (root / "result.json").write_text(json.dumps({
                "telegram_image_sent": self.photo_sent,
                "telegram_image_message_id": 21 if self.photo_sent else None,
                "result": "sent" if self.photo_sent else "failed_nonfatal",
            }), encoding="utf-8")
            (root / "meta.json").write_text(json.dumps({"metadata": self.meta}), encoding="utf-8")
            if self.expire_after == "image":
                self._expire()
            return SimpleNamespace(returncode=0)
        def text_send(path):
            self.events.append("text")
            self.assertEqual(Path(path).read_text(encoding="utf-8"), self.message + "\n")
            return [31]
        opts = dict(mode="evening", preview_cmd=["preview"], image_cmd=["image"],
                    send_text=text_send, message_path=root / "message.txt",
                    preview_log_path=root / "preview.log", result_path=root / "result.json",
                    prompt_metadata_path=root / "meta.json", run_process=process,
                    production=True, production_chat_id="-100123", target_date=TARGET,
                    delivery_dir=root / "receipts")
        return run_image_first_publication(**(opts | overrides))

    def _receipt(self, target=TARGET):
        return load_kld_delivery_receipt(target_date=target, post_type="evening",
                                         production_chat_id="-100123", delivery_dir=self.root / "receipts")

    def test_historical_late_slots(self):
        for day, hour in (("2026-11-28", "00:24"), ("2026-12-01", "06:18")):
            with self.subTest(day=day), self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
                cycle.resolve_cycle(ENV, clock(day, hour))
        valid = cycle.resolve_cycle(ENV, clock("2026-11-29", "23:29"))
        self.assertEqual(valid.target_date, DAY)

    def test_boundary_and_month_year(self):
        for day, expected in (("2026-07-01", "2026-07-02"), ("2026-11-30", "2026-12-01"), ("2026-12-31", "2027-01-01")):
            with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
                cycle.resolve_cycle(ENV, clock(day, "13:49"))
            c = cycle.resolve_cycle(ENV, clock(day, "13:50"))
            self.assertEqual(c.target_date, expected)
            c.require_open(clock(day, "23:59"))
            with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
                c.require_open(clock(expected, "00:00"))

    def test_invalid_trigger_and_rerun(self):
        for changes, reason in (({"GITHUB_EVENT_SCHEDULE": "50 4 * * *"}, "unexpected_schedule"),
                                ({"GITHUB_EVENT_SCHEDULE": "0 16 * * *"}, "unexpected_schedule"),
                                ({"GITHUB_RUN_ATTEMPT": "2"}, "scheduled_rerun"),
                                ({"WORK_DATE": DAY}, "scheduled_date_override")):
            with self.subTest(changes=changes), self.assertRaisesRegex(cycle.CycleError, reason):
                cycle.resolve_cycle(ENV | changes, self.now)
        with self.assertRaisesRegex(cycle.CycleError, "naive_clock"):
            cycle.resolve_cycle(ENV, self.now.replace(tzinfo=None))

    def test_cli_writes_anchor_only_for_valid_slot(self):
        out = self.root / "github_env"
        with patch.dict(os.environ, {cycle.ANCHOR: ""}):
            self.assertEqual(cycle.main(["--github-env", str(out)]), 0)
            self.assertEqual(out.read_text(), f"{cycle.ANCHOR}={DAY}\n")
            self._expire()
            out.unlink()
            self.assertEqual(cycle.main(["--github-env", str(out)]), 3)
            self.assertFalse(out.exists())

    def test_expired_before_any_work_or_receipt(self):
        self._expire()
        with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
            self._run()
        self.assertEqual(self.events, [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_anchor_not_recomputed_next_evening(self):
        self.now = clock(TARGET, "19:00")
        with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
            self._run(target_date="2026-12-02")
        self.assertEqual(self.events, [])

    def test_missing_anchor_and_wrong_target(self):
        with patch.dict(os.environ, {cycle.ANCHOR: ""}), self.assertRaisesRegex(cycle.CycleError, "anchor_missing"):
            self._run()
        with self.assertRaisesRegex(cycle.CycleError, "target_date_mismatch"):
            self._run(target_date="2026-12-02")
        self.assertEqual(self.events, [])

    def test_normal_evening_and_repeat(self):
        result = self._run()
        self.assertTrue(result["text_sent"])
        self.assertEqual(self.events, ["preview", "image", "text"])
        receipt = self._receipt()
        self.assertTrue(receipt["image_delivered"] and receipt["text_delivered"])
        self.assertEqual(receipt["target_date"], TARGET)
        self.assertIsNone(self._receipt("2026-12-02"))
        self.events.clear()
        result = self._run()
        self.assertEqual(result["result"], "skipped_delivery_receipt_complete")
        self.assertEqual(self.events, [])

    def test_wrong_text_header_blocks_image_and_text(self):
        for message in (MESSAGE.replace("01.12.2026", "02.12.2026"), "forecast without date", MESSAGE + "\n" + MESSAGE):
            self.events.clear()
            self.message = message
            with self.assertRaises(cycle.CycleError):
                self._run()
            self.assertEqual(self.events, ["preview"])
            self.assertIsNone(self._receipt())

    def test_expiry_after_preview_blocks_image_and_text(self):
        self.expire_after = "preview"
        with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
            self._run()
        self.assertEqual(self.events, ["preview"])
        self.assertIsNone(self._receipt())

    def test_expiry_after_ack_retains_only_original_photo_receipt(self):
        self.expire_after = "image"
        with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
            self._run()
        self.assertEqual(self.events, ["preview", "image"])
        receipt = self._receipt()
        self.assertTrue(receipt["image_delivered"])
        self.assertFalse(receipt["text_delivered"])
        self.assertIsNone(self._receipt("2026-12-02"))
        self.events.clear()
        with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
            self._run()
        self.assertEqual(self.events, [])

    def test_image_metadata_mismatch_cannot_create_receipt(self):
        self.meta["forecast_date"] = "2026-12-02"
        with self.assertRaisesRegex(cycle.CycleError, "image_date_mismatch"):
            self._run()
        self.assertEqual(self.events, ["preview", "image"])
        self.assertIsNone(self._receipt())

    def test_image_unavailable_valid_text_still_delivered(self):
        self.photo_sent = False
        result = self._run()
        self.assertTrue(result["text_sent"])
        self.assertEqual(self.events, ["preview", "image", "text"])
        self.assertFalse(self._receipt()["image_delivered"])
        self.assertTrue(self._receipt()["text_delivered"])

    def test_manual_unchanged_and_scheduled_morning_requires_anchor(self):
        from kld_morning_cycle import MorningCycleError
        with patch.dict(os.environ, {"GITHUB_EVENT_NAME": "workflow_dispatch"}):
            self._expire()
            self.assertIsNone(cycle.active_cycle("evening"))
            self.assertIsNone(cycle.active_cycle("morning"))
            self.assertTrue(self._run()["text_sent"])
        with patch.dict(os.environ, {cycle.ANCHOR: "", "GITHUB_EVENT_SCHEDULE": "50 4 * * *"}):
            with self.assertRaises(MorningCycleError):
                cycle.active_cycle("morning")

    def test_real_workflow_sender_stops_between_chunks(self):
        # Execute the actual async send function extracted from the evening job.
        workflow = (ROOT / ".github/workflows/daily_post_klg.yml").read_text(encoding="utf-8")
        evening = workflow.split("\n  evening:\n", 1)[1].split("\n  noon_fx:\n", 1)[0]
        inline = "          async def send_extracted_text" + evening.split("          async def send_extracted_text", 1)[1].split("\n          print(\"Evening post (for tomorrow)\")", 1)[0]
        tree = ast.parse(textwrap.dedent(inline))
        sender = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "send_extracted_text")
        sends = []
        class FakeBot:
            def __init__(self, **kw): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *exc): pass
            async def send_message(self, **kw):
                sends.append(kw["text"])
                self_outer._expire()
                return SimpleNamespace(message_id=7)
        self_outer = self
        ns = dict(Path=Path, os=os, Bot=FakeBot, constants=SimpleNamespace(ParseMode=SimpleNamespace(HTML="HTML")),
                  split_telegram_text=lambda _: ["first", "second"], cycle=cycle.active_cycle("evening"))
        exec(compile(ast.Module(body=[sender], type_ignores=[]), "<workflow sender>", "exec"), ns)
        msg = self.root / "sender.txt"
        msg.write_text(MESSAGE, encoding="utf-8")
        with patch.dict(os.environ, {"TELEGRAM_TOKEN_KLG": "offline-placeholder"}):
            with self.assertRaisesRegex(cycle.CycleError, "slot_expired") as stopped:
                asyncio.run(ns["send_extracted_text"]("-100123", str(msg), False))
        self.assertEqual(sends, ["first"])
        # The acknowledged first chunk keeps its identity for diagnostics.
        self.assertEqual(stopped.exception.kld_partial_message_ids, [7])

    def test_partial_text_recorded_without_receipt(self):
        def partial_text(path):
            self.events.append("text")
            exc = cycle.CycleError("slot_expired")
            exc.kld_partial_message_ids = [31]
            raise exc
        with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
            self._run(send_text=partial_text)
        result = json.loads((self.root / "result.json").read_text(encoding="utf-8"))
        self.assertFalse(result["text_sent"])
        self.assertTrue(result["text_partial"])
        self.assertEqual(result["telegram_text_message_ids"], [31])
        receipt = self._receipt()
        self.assertTrue(receipt["image_delivered"])
        self.assertFalse(receipt["text_delivered"])
        self.assertIsNone(self._receipt("2026-12-02"))

    def test_real_image_send_metadata_gate(self):
        from tools.kld_visual_fixture_image import _send_and_record
        image = self.root / "cover.png"
        image.write_bytes(b"not a real photo; no transport")
        args = SimpleNamespace(send_to_test=True, chat_id="-100123", post_type="evening", caption="offline")
        events = []
        def fake_send(*a, **kw):
            events.append("photo")
            return 10
        def fake_record(**kw):
            events.append("history")
            return {"sha256": "fixture", "scene_family": "fixture"}
        meta = META | {"scene_family": "fixture", "composition": "fixture", "prompt_version": "fixture"}
        opts = dict(args=args, outcome={}, backend="pollinations", image_path=str(image),
                    metadata=meta, cache_key="fixture", style_name="fixture", history_path=self.root / "history.json",
                    send_photo=fake_send, record_publication=fake_record)
        with self.assertRaisesRegex(cycle.CycleError, "image_date_mismatch"):
            _send_and_record(**(opts | {"metadata": meta | {"target_date": "2026-12-02"}}))
        self.assertEqual(events, [])
        _send_and_record(**opts)
        self.assertEqual(events, ["photo", "history"])
        events.clear()
        self._expire()
        with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
            _send_and_record(**opts)
        self.assertEqual(events, [])


    def test_real_transport_rechecks_clock(self):
        from tools.kld_visual_fixture_image import _send_photo
        image = self.root / "cover.png"
        image.write_bytes(b"offline-placeholder")
        sends = []
        class FakeBot:
            def __init__(self, **kwargs): pass
            async def send_photo(self, **kwargs):
                sends.append(kwargs["caption"])
                return SimpleNamespace(message_id=42)
        with patch.dict(sys.modules, {"telegram": SimpleNamespace(Bot=FakeBot)}), patch.dict(
                os.environ, {"TELEGRAM_TOKEN_KLG": "offline-placeholder"}):
            self.assertEqual(asyncio.run(_send_photo(str(image), "fixture", chat_id_override="-100123")), 42)
            self._expire()
            with self.assertRaisesRegex(cycle.CycleError, "slot_expired"):
                asyncio.run(_send_photo(str(image), "fixture", chat_id_override="-100123"))
        self.assertEqual(sends, ["fixture"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

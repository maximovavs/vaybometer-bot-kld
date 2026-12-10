"""Synthetic scheduled context, real publisher/orchestrator; no live I/O."""
from __future__ import annotations

import asyncio
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from datetime import date, datetime, time, timedelta
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from tools.test_e2w_r2c1_runtime_kld import (
    ARCHIVE, EVENING, MISSING, MORNING, PROD, VIS, audit_bytes, fixture,
    insert_weather, replace_once, publisher,
)
from post_common import KldMorningMessage, KldEveningMessage
from visibility_context import get_kld_visibility_context, build_kld_visibility_line
from kld_image_first import extract_format_v2_message, run_image_first_publication
from post_safety import split_telegram_text
from tools.e2_weather_event_first_kld import SCHEDULED_PROVENANCE, build_preview, digest
from tools.e2w_r2_guarded_kld import preview_guarded

REPO = "maximovavs/vaybometer-bot-kld"
TZ = ZoneInfo("Europe/Kaliningrad")


@contextmanager
def schedule(mode, target, *, on=True, extra=None):
    slot = date.fromisoformat(target) - timedelta(days=(mode == "evening"))
    cron = "50 4 * * *" if mode == "morning" else "50 13 * * *"
    now = datetime.combine(slot, time(8 if mode == "morning" else 14), TZ)
    env = {**PROD, "GITHUB_ACTIONS": "true", "GITHUB_EVENT_NAME": "schedule",
           "GITHUB_EVENT_SCHEDULE": cron, "GITHUB_RUN_ATTEMPT": "1",
           "GITHUB_REPOSITORY": REPO, "GITHUB_REF": "refs/heads/main",
           "GITHUB_WORKFLOW_REF": REPO + "/.github/workflows/daily_post_klg.yml@refs/heads/main",
           "GITHUB_RUN_ID": "123", "WORK_DATE": "", "POST_MODE": mode,
           "KLD_MORNING_SLOT_DATE": slot.isoformat() if mode == "morning" else "",
           "KLD_MORNING_SLOT_SCHEDULE": cron if mode == "morning" else "",
           "KLD_EVENING_SLOT_DATE": slot.isoformat() if mode == "evening" else "",
           "KLD_E2W_PRODUCTION_ENABLED": "1" if on else "0",
           "KLD_E2W_PREVIEW_OFFLINE": "0", "KLD_E2W_PREVIEW_FIXTURE_REF": "",
           "KLD_SEMANTIC_QA_ENABLED": "0"}
    with patch.dict(os.environ, {**env, **(extra or {})}), \
            patch("kld_morning_cycle.local_now", return_value=now), \
            patch("kld_evening_cycle.local_now", return_value=now):
        yield slot


def source_for(mode, source, context=None):
    cls = KldMorningMessage if mode == "morning" else KldEveningMessage
    return cls(source, visibility_context=context)


def visibility_case(mode, target):
    context = get_kld_visibility_context(
        {"timezone": "Europe/Kaliningrad",
         "hourly": {"time": [target + "T07:00"], "visibility": [3140]}},
        post_type=mode, target_date=target)
    row = build_kld_visibility_line(context, post_type=mode)
    source = insert_weather(MORNING if mode == "morning" else EVENING, row)
    return source, context, row


class ScheduledOrdering(unittest.TestCase):
    def run_publisher(self, raw, mode, target, *, on=True, requested=True, extra=None, send=False):
        self.assertEqual(b"", audit_bytes())
        with schedule(mode, target, on=on, extra=extra) as slot, \
                tempfile.TemporaryDirectory() as tmp:
            argv = ["safe_test_post.py", "--mode", mode, "--format-v2",
                    "--date", slot.isoformat() + "T08:00:00+02:00",
                    "--visibility-context-out", str(Path(tmp) / "visibility.json")]
            if requested:
                argv += ["--event-first-scheduled"]
            if send:
                argv += ["--send"]
            out = StringIO()
            with patch.object(sys, "argv", argv), \
                    patch.object(publisher, "build_message", return_value=raw) as builder, \
                    patch.object(publisher, "Bot", side_effect=AssertionError("Telegram forbidden")) as bot, \
                    redirect_stdout(out):
                if send:
                    with self.assertRaises(SystemExit):
                        asyncio.run(publisher.main())
                    builder.assert_not_called()
                    bot.assert_not_called()
                    return None
                asyncio.run(publisher.main())
                builder.assert_called_once()
                bot.assert_not_called()
            self.assertEqual(b"", audit_bytes())
            text = extract_format_v2_message(out.getvalue())
            self.assertEqual([x for x in text.splitlines() if x.strip()],
                             [x for c in split_telegram_text(text) for x in c.splitlines() if x.strip()])
            return text, out.getvalue()

    def test_scheduled_visibility_and_opt_in(self):
        for mode, target in (("morning", "2026-06-19"), ("evening", "2026-06-20")):
            with self.subTest(mode=mode):
                source, ctx, row = visibility_case(mode, target)
                raw = source_for(mode, source, ctx)
                baseline, _ = self.run_publisher(raw, mode, target, on=False)
                ordered, _ = self.run_publisher(raw, mode, target)
                self.assertEqual(row, ordered.splitlines()[1])
                self.assertLess(ordered.index(row), ordered.index("VayboMeter"))
                self.assertGreater(baseline.index(row), baseline.index("VayboMeter"))
                self.assertEqual(Counter(baseline.split("\n")), Counter(ordered.split("\n")))
                for extra, requested in (({}, False),
                    ({"GITHUB_WORKFLOW_REF": "other"}, True),
                    ({"KLD_SEMANTIC_QA_ENABLED": "1"}, True),
                    ({"KLD_E2W_PREVIEW_FIXTURE_REF": "fixture:forbidden"}, True)):
                    refused, _ = self.run_publisher(raw, mode, target, extra=extra, requested=requested)
                    self.assertEqual(baseline, refused)
                manual = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_EVENT_SCHEDULE": "",
                          "KLD_MORNING_SLOT_DATE": "", "KLD_MORNING_SLOT_SCHEDULE": "",
                          "KLD_EVENING_SLOT_DATE": ""}
                self.assertEqual(baseline, self.run_publisher(raw, mode, target, extra=manual)[0])
                self.run_publisher(raw, mode, target, send=True)

    def test_existing_warning_priority_and_missing_core(self):
        alert = "⚠️ Штормовое предупреждение: порывы до 25 м/с; дождь до 10 мм/ч; гроза до 80%."
        severe = ARCHIVE.replace("порывы — 15", "порывы — 25")
        severe = replace_once(severe, "———\n💱 Курсы", alert + "\n\n———\n💱 Курсы")
        storm_evening = fixture("test_format_v2_evening_kld.py", "STORM_REAL_EVENING")
        cases = (
            ("morning", "2026-12-08", ARCHIVE, "⚠️ По прогнозу: штормовые условия;"),
            ("morning", "2026-12-08", severe, "⚠️ Штормовое предупреждение:"),
            ("evening", "2026-07-03", storm_evening, "⚠️ Штормовое предупреждение:"),
            ("morning", "2026-07-03", MISSING, "⚠️ Данные по Калининграду обновились не полностью;"),
        )
        for mode, target, source, lead in cases:
            with self.subTest(mode=mode, target=target, lead=lead):
                raw = source_for(mode, source)
                before, _ = self.run_publisher(raw, mode, target, on=False)
                after, _ = self.run_publisher(raw, mode, target)
                self.assertTrue(after.splitlines()[1].startswith(lead), after)
                self.assertEqual(Counter(before.split("\n")), Counter(after.split("\n")))

    def test_unbound_or_ambiguous_evidence_preserves_baseline(self):
        target = "2026-06-19"
        source, ctx, row = visibility_case("morning", target)
        from dataclasses import replace
        for raw in (source_for("morning", source),
                    source_for("morning", source, replace(ctx, target_date="2026-06-18")),
                    source_for("morning", source.replace(row, row + "\n" + row.replace("3140", "1500")), ctx),
                    source):  # Plain replay text cannot masquerade as collector output.
            self.assertEqual(self.run_publisher(raw, "morning", target, on=False)[0],
                             self.run_publisher(raw, "morning", target)[0])
        sensor = replace_once(MORNING, "🧪 Safecast: 0.12 мкЗв/ч — фон спокойный.",
                              "🧪 Safecast: 0.14 μSv/h, обычно 0.11 — немного выше локального фона; замер 15 мин назад.")
        sensor = replace_once(sensor, "🟢 низкий (AQI 22)", "🔴 высокий (AQI 110)")
        raw = source_for("morning", sensor)
        before = self.run_publisher(raw, "morning", target, on=False)[0]
        self.assertIn("замер 15 мин назад.", before)
        self.assertEqual(before, self.run_publisher(raw, "morning", target)[0])

    def test_offline_apis_reject_scheduled_provenance(self):
        body = "<b>🌅 Калининград сегодня (19.06.2026)</b>\n#Калининград"
        args = dict(expected_date="2026-06-19", edition="morning",
                    expected_body_sha256=digest(body), provenance=SCHEDULED_PROVENANCE)
        self.assertEqual("BLOCKED", build_preview(body, **args).state)
        p = preview_guarded(body, source=body, source_sha256=digest(body),
                            body_sha256=digest(body), expected_date=args["expected_date"],
                            edition="morning", provenance=SCHEDULED_PROVENANCE, source_ref="fixture:fake")
        self.assertEqual("BLOCKED", p.state)
        self.assertFalse(p.production_eligible)

    def test_image_first_uses_exact_ordered_text_and_receipt(self):
        mode, target = "morning", "2026-06-19"
        source, ctx, row = visibility_case(mode, target)
        text, output = self.run_publisher(source_for(mode, source, ctx), mode, target)
        self.assertEqual(row, text.splitlines()[1])
        with schedule(mode, target), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            message, result, metadata = (root / n for n in ("message.txt", "result.json", "metadata.json"))
            calls = []
            def run_process(cmd, **kwargs):
                calls.append(cmd[0])
                if cmd[0] == "preview":
                    return SimpleNamespace(returncode=0, stdout=output)
                self.assertEqual("image", cmd[0])
                self.assertEqual(text + "\n", message.read_text())
                result.write_text(json.dumps({"result": "success", "backend": "local_informative_cover",
                                              "telegram_image_sent": True, "telegram_image_message_id": 101}))
                metadata.write_text(json.dumps({"metadata": {"target_date": target, "forecast_date": target}}))
                return SimpleNamespace(returncode=0)
            def send_text(path):
                calls.append("text")
                self.assertEqual(text + "\n", Path(path).read_text())
                return [102]
            kwargs = dict(mode=mode, preview_cmd=["preview"], image_cmd=["image"], send_text=send_text,
                          message_path=message, preview_log_path=root / "preview.log", result_path=result,
                          prompt_metadata_path=metadata, run_process=run_process, production=True,
                          production_chat_id="-100123", target_date=target, delivery_dir=root / "receipts")
            first = run_image_first_publication(**kwargs)
            self.assertEqual(["preview", "image", "text"], calls)
            self.assertTrue(first["delivery_text_present"])
            self.assertTrue(first["delivery_image_present"])
            second = run_image_first_publication(**kwargs)
            self.assertEqual("skipped_delivery_receipt_complete", second["result"])
            self.assertEqual(["preview", "image", "text"], calls)
        self.assertEqual(b"", audit_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""Remaining E2W product matrix through the real safe_test_post.main().

Run only via the existing CI offline runner. Inject synthetic source text at
build_message; never mock formatter, sanitizer, qualification or splitter.
The local dry-run context is scoped to this test process; Actions refusal is
also exercised with the flag ON. No observation or production claim is made.
"""
from __future__ import annotations

import ast
import asyncio
from collections import Counter
from contextlib import redirect_stdout
from datetime import date, timedelta
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
AUDIT = Path(os.environ.get("KLD_PR_OFFLINE_AUDIT", ""))
if os.environ.get("KLD_PR_OFFLINE") != "1" or not AUDIT.is_absolute():
    raise RuntimeError("Run through tools/ci_offline_guard/runner.py")

# Read the existing literal fixtures without importing the legacy test modules,
# which install dependency stubs. The actual publisher uses real dependencies.
def fixture(module: str, name: str) -> str:
    tree = ast.parse((ROOT / "tools" / module).read_text(encoding="utf-8"))
    matches = [node.value for node in tree.body if isinstance(node, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)]
    if len(matches) != 1:
        raise AssertionError(f"Fixture not unique: {module}:{name}")
    value = ast.literal_eval(matches[0])
    assert isinstance(value, str)
    return value


MORNING = fixture("test_format_v2_morning_kld.py", "LEGACY_FIXTURE")
MISSING = fixture("test_format_v2_morning_kld.py", "MISSING_CORE_REAL_FIXTURE")
EVENING = fixture("test_format_v2_evening_kld.py", "NORMAL_EVENING")
ARCHIVE = (ROOT / "tools/fixtures/kld_storm_marine_r2_20261208_source.txt").read_text(encoding="utf-8")
VIS = next(row for row in ARCHIVE.splitlines() if row.startswith("🌫 Видимость:"))
LIMITATION = "⚠️ Данные по Калининграду обновились не полностью; проверяем источник."
# Same non-secret editorial flags as the accepted R2 completion tests.
PROD = {name: "1" for name in (
    "FORMAT_V2", "FORMAT_V2_MORNING_SPACING", "MORNING_FEELS_LIKE",
    "MORNING_BEST_WINDOW", "MORNING_SMART_PLAN", "MORNING_VAYBOMETER_SCORE",
    "EVENING_VAYBOMETER_SCORE", "FORMAT_V2_POLISH", "FORMAT_V2_SCORE_CONCLUSION",
    "FORMAT_V2_SENSOR_LINE", "FORMAT_V2_REASON_CONCLUSION", "FORMAT_V2_MAIN_NUANCE",
    "FORMAT_V2_ASTRO_CLEANUP", "FORMAT_V2_CONFIDENCE_POLISH",
)}

# CI already supplies dummy/empty credentials. Pin timezone before real import.
os.environ["TZ"] = "Europe/Kaliningrad"
import safe_test_post as publisher  # noqa: E402
from tools.e2_weather_event_first_kld import TITLE_MATCH, digest  # noqa: E402


def insert_weather(source: str, *rows: str) -> str:
    lines = source.splitlines()
    indexes = [i for i, line in enumerate(lines) if line.startswith("Погода:")]
    assert len(indexes) == 1
    at = indexes[0] + 1
    lines[at:at] = rows
    return "\n".join(lines) + "\n"


def replace_once(source: str, old: str, new: str) -> str:
    assert source.count(old) == 1, old
    return source.replace(old, new, 1)


def audit_bytes() -> bytes:
    return AUDIT.read_bytes() if AUDIT.exists() else b""


class RemainingRuntime(unittest.TestCase):
    def run_preview(self, source, mode, target, *, enabled=True, actions=False):
        """Use actual CLI entry point, collect actual delivery text/chunks."""
        self.assertEqual(b"", audit_bytes(), "pre-existing prohibited attempts")
        target_day = date.fromisoformat(target)
        slot = target_day - timedelta(days=(mode == "evening"))
        with tempfile.TemporaryDirectory(prefix="kld-e2w-r2c1-") as tmp:
            out = Path(tmp) / "preview"
            env = {**PROD, "KLD_E2W_PREVIEW_OFFLINE": "1" if enabled else "0",
                   "KLD_E2W_PREVIEW_FIXTURE_REF": "fixture:kld-e2w-r2c1",
                   "KLD_E2W_PREVIEW_DIR": str(out), "TZ": "Europe/Kaliningrad"}
            argv = ["safe_test_post.py", "--mode", mode, "--format-v2",
                    "--date", slot.isoformat() + "T08:00:00+02:00"]
            stdout = StringIO()
            actual_chunks = []
            real_split = publisher.split_telegram_text

            def capture_split(text):
                result = real_split(text)
                actual_chunks.append(result)
                return result

            with patch.dict(os.environ, env), patch.object(sys, "argv", argv), \
                    patch.object(publisher, "build_message", return_value=source) as builder, \
                    patch.object(publisher, "Bot", side_effect=AssertionError("Telegram construction prohibited")) as bot, \
                    patch.object(publisher, "split_telegram_text", side_effect=capture_split) as splitter, \
                    redirect_stdout(stdout):
                # Simulate ONLY the local dry-run context, not a workflow flag
                # change. Leave the offline audit/runner and its hooks intact.
                for key in ("GITHUB_EVENT_SCHEDULE", "KLD_EVENING_SLOT_DATE",
                            "KLD_MORNING_SLOT_DATE", "KLD_MORNING_SLOT_SCHEDULE"):
                    os.environ.pop(key, None)
                if actions:
                    os.environ["GITHUB_ACTIONS"] = "true"
                    os.environ["GITHUB_EVENT_NAME"] = "pull_request"
                else:
                    os.environ.pop("GITHUB_ACTIONS", None)
                    os.environ.pop("GITHUB_EVENT_NAME", None)
                self.assertEqual("1", os.environ["KLD_PR_OFFLINE"])
                self.assertEqual(str(AUDIT), os.environ["KLD_PR_OFFLINE_AUDIT"])
                asyncio.run(publisher.main())
                builder.assert_called_once()
                self.assertEqual(mode, builder.call_args.kwargs["mode"])
                self.assertEqual("Калининградская область", builder.call_args.kwargs["region_name"])
                self.assertFalse(builder.call_args.kwargs["semantic_facts_capture"])
                bot.assert_not_called()
                splitter.assert_called_once()
                delivery = splitter.call_args.args[0]
                chunks = actual_chunks[0]
            begin = "\n===== FORMAT_V2 MESSAGE BEGIN =====\n\n"
            end = "\n\n===== FORMAT_V2 MESSAGE END =====\n\n"
            output = stdout.getvalue()
            self.assertEqual(1, output.count(begin))
            self.assertEqual(1, output.count(end))
            _, _, tail = output.partition(begin)
            printed, marker, _ = tail.partition(end)
            self.assertEqual(end, marker)
            self.assertEqual(delivery, printed)
            self.assertTrue(TITLE_MATCH(delivery.splitlines()[0], mode, target_day))
            self.assertTrue(chunks)
            self.assertEqual([x for x in delivery.splitlines() if x.strip()],
                             [x for chunk in chunks for x in chunk.splitlines() if x.strip()])
            self.assertTrue(all(len(chunk.encode("utf-16-le")) // 2 <= 4096 for chunk in chunks))
            self.assertEqual(b"", audit_bytes(), "new prohibited attempts")
            if not enabled or actions:
                self.assertFalse(out.exists(), "OFF/Actions must not emit preview artifacts")
                return delivery, None
            self.assertEqual({"before.txt", "after.txt", "source.txt", "preview.json"},
                             {p.name for p in out.iterdir()})
            before = (out / "before.txt").read_text(encoding="utf-8")
            after = (out / "after.txt").read_text(encoding="utf-8")
            self.assertEqual(source, (out / "source.txt").read_text(encoding="utf-8"))
            meta = json.loads((out / "preview.json").read_text(encoding="utf-8"))
            self.assertEqual("SYNTHETIC_GUARD_OUTPUT", meta["provenance"])
            self.assertIs(meta["production_eligible"], False)
            self.assertEqual(digest(source), meta["source_sha256"])
            self.assertEqual(digest(before), meta["body_sha256"])
            self.assertEqual(digest(after), meta["preview_sha256"])
            self.assertEqual(after, delivery)
            self.assertEqual(Counter(before.split("\n")), Counter(after.split("\n")))
            if meta["state"] == "PREVIEW_ONLY":
                self.assertEqual(meta["lead"], after.splitlines()[1])
                self.assertEqual(meta["lead"], [x for x in chunks[0].splitlines() if x.strip()][1])
            else:
                self.assertEqual(before, after)
                self.assertEqual("", meta["lead"])
            print(f"R2C1 {mode} {target} {meta['state']}: {meta['reason']} "
                  f"lead={meta['lead']!r} before={meta['body_sha256']} after={meta['preview_sha256']}")
            return delivery, (before, meta)

    def assert_lead(self, source, mode, target, expected):
        delivery, (before, meta) = self.run_preview(source, mode, target)
        self.assertEqual("PREVIEW_ONLY", meta["state"], meta["reason"])
        self.assertEqual(expected, meta["lead"])
        self.assertEqual(1, delivery.splitlines().count(expected))
        self.assertIn(expected, before.splitlines())
        return delivery, before

    def test_reduced_visibility_morning_and_evening(self):
        for mode, source, target, row in (
            ("morning", MORNING, "2026-06-19", VIS),
            ("evening", EVENING, "2026-06-20", VIS.replace("утром", "завтра утром", 1)),
        ):
            with self.subTest(mode=mode):
                source = insert_weather(source, row)
                delivery, before = self.assert_lead(source, mode, target, row)
                self.assertIn("VayboMeter", before)
                self.assertLess(delivery.index(row), delivery.index("VayboMeter"))

    def test_ambiguous_visibility_no_promotion(self):
        source = insert_weather(MORNING, VIS, VIS.replace("3140", "1500"))
        delivery, (before, meta) = self.run_preview(source, "morning", "2026-06-19")
        self.assertIn("🌫 Видимость:", before)  # non-vacuous formatted input
        self.assertEqual("NO_QUALIFIED_LEAD", meta["state"], meta["reason"])
        self.assertEqual(before, delivery)

    def test_missing_core_morning_and_evening(self):
        old = next(x for x in EVENING.splitlines() if x.startswith("Погода:"))
        missing = next(x for x in MISSING.splitlines() if x.startswith("Погода:"))
        evening = replace_once(EVENING, old, missing)
        for mode, source, target in (("morning", MISSING, "2026-07-03"),
                                     ("evening", evening, "2026-06-20")):
            with self.subTest(mode=mode):
                delivery, _ = self.assert_lead(source, mode, target, LIMITATION)
                self.assertNotRegex(delivery, r"VayboMeter(?: завтра| сегодня)?:\s*\d")
                self.assertIn("проверьте актуальный прогноз", delivery)

    def test_environment_unbound_no_promotion(self):
        # Independent adverse rows; no structured source binding is supplied.
        # All are explicitly synthetic mutations of existing fixture values.
        peak = next(x for x in ARCHIVE.splitlines() if x.startswith("🛰 Пик Kp за 24 ч:"))
        peak = replace_once(peak, "2.67 (ниже G1)", "6.00 (G2)")
        peak = peak.replace("07.12", "18.06")
        cases = (
            ("AQI", replace_once(MORNING, "🟢 низкий (AQI 22)", "🔴 высокий (AQI 110)"), "AQI 110"),
            ("UV", replace_once(MORNING, "УФ: 4 — умеренный", "УФ: 7 — высокий"), "высокий"),
            ("radiation-incomplete", replace_once(MORNING, "0.12 мкЗв/ч — фон спокойный", "0.22 мкЗв/ч — выше обычного по датчику"), None),
            ("NOAA", insert_weather(MORNING, peak), peak),
        )
        for label, source, marker in cases:
            with self.subTest(signal=label):
                delivery, (before, meta) = self.run_preview(source, "morning", "2026-06-19")
                if marker is not None:
                    self.assertIn(marker, before)  # cannot pass if formatter drops the fact
                if label == "UV":
                    self.assertRegex(before, r"(?m)^☀️.*УФ.*7.*высокий")
                if label == "radiation-incomplete":
                    self.assertIn("0.22 мкЗв/ч", source)
                    self.assertNotRegex(before, r"(?m)^🧪")
                self.assertEqual("NO_QUALIFIED_LEAD", meta["state"], meta["reason"])
                self.assertEqual(before, delivery)

    def test_complete_private_sensor_preserved_without_event_binding(self):
        # Existing complete private-sensor fixture: value, baseline and age.
        # No structured Event-First provenance is supplied. Do not waive the
        # preservation assertion if finalization drops the valid sensor fact.
        source = replace_once(
            MORNING, "🧪 Safecast: 0.12 мкЗв/ч — фон спокойный.",
            "🧪 Safecast: 0.14 μSv/h, обычно 0.11 — немного выше локального фона; замер 15 мин назад.",
        )
        delivery, (before, meta) = self.run_preview(source, "morning", "2026-06-19")
        expected = "🧪 Частный датчик радиации: 0.14 μSv/h, обычно 0.11 — немного выше локального фона; замер 15 мин назад."
        self.assertEqual(1, before.splitlines().count(expected))
        self.assertEqual("NO_QUALIFIED_LEAD", meta["state"], meta["reason"])
        self.assertEqual(before, delivery)

    def test_sensor_normalization_fixed_point(self):
        normalize = publisher._sensor_line_from_legacy
        soften = publisher._soften_private_sensor_wording
        source = "🧪 Safecast: 0.14 μSv/h, обычно 0.11 — немного выше локального фона; замер 15 мин назад."
        expected = "🧪 Частный датчик радиации: 0.14 μSv/h, обычно 0.11 — немного выше локального фона; замер 15 мин назад."
        critical = "🧪 Safecast: 0.35 μSv/h, обычно 0.11 — 🔴 alert; замер 3ч назад."
        critical_expected = "🧪 Частный датчик радиации: 0.35 μSv/h, обычно 0.11 — выше контрольного уровня; проверьте динамику и официальные сообщения; замер 3ч назад."
        pm_high = "🧪 Safecast: 🔴 очень высокий · PM₂.₅ 60 · 0.30 μSv/h, обычно 0.11 — немного выше локального фона, 🟡 повышенный; замер 3ч назад"
        pm_expected = "🧪 Частный датчик радиации: 0.30 μSv/h, обычно 0.11 — немного выше локального фона; замер 3ч назад."
        for raw, wanted in ((source, expected), (critical, critical_expected), (pm_high, pm_expected),
                            (source.replace("15 мин", "0 мин"), expected.replace("15 мин", "0 мин")),
                            (source.replace("15 мин", "24ч"), expected.replace("15 мин", "24ч")),
                            (source.replace("15 мин", "1440 мин"), expected.replace("15 мин", "1440 мин"))):
            with self.subTest(source=raw):
                self.assertEqual(wanted, normalize(raw))
                self.assertEqual(wanted, normalize(wanted))
                self.assertEqual(wanted, soften(wanted))
        for bad in (source.replace("; замер 15 мин назад", ""),
                    source.replace("15 мин назад", ""),
                    source.replace(", обычно 0.11", ""),
                    source.replace("15 мин", "1441 мин"),
                    source.replace("15 мин", "25ч"),
                    source.replace("15 мин", "-1 мин"),
                    source.replace("0.14", "-0.14", 1),
                    source.replace("0.11", "-0.11", 1),
                    source.replace("0.14", "0.141", 1),
                    source.replace("; замер", "; замер 10 мин назад; замер"),
                    source.replace("обычно 0.11 —", "обычно 0.11 — 0.12 —"),
                    source.replace("; замер", " 3ч назад; замер"),
                    source.replace("0.14 μSv/h", "0.15 μSv/h, 0.14 μSv/h"),
                    source + "\n" + critical):
            with self.subTest(invalid=bad):
                self.assertEqual("", normalize(bad))

    def test_ambiguous_private_sensor_source_not_restored_from_formatter(self):
        source = replace_once(
            MORNING, "🧪 Safecast: 0.12 мкЗв/ч — фон спокойный.",
            "🧪 Safecast: 0.14 μSv/h, обычно 0.11 — немного выше локального фона; замер 15 мин назад.\n"
            "🧪 Safecast: 0.22 μSv/h, обычно 0.11 — немного выше локального фона; замер 30 мин назад.",
        )
        delivery, (before, meta) = self.run_preview(source, "morning", "2026-06-19")
        self.assertNotRegex(before, r"(?m)^🧪")
        self.assertEqual("NO_QUALIFIED_LEAD", meta["state"], meta["reason"])
        self.assertEqual(before, delivery)

    def test_off_and_actions_paths_preserve_same_delivery(self):
        source = insert_weather(MORNING, VIS)
        off, _ = self.run_preview(source, "morning", "2026-06-19", enabled=False)
        actions, _ = self.run_preview(source, "morning", "2026-06-19", actions=True)
        _, (before, _) = self.run_preview(source, "morning", "2026-06-19")
        self.assertEqual(off, before)
        self.assertEqual(actions, before)


if __name__ == "__main__":
    unittest.main(verbosity=2)

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Focused tests for separate KLD FX + Market Pulse posts."""
from __future__ import annotations

import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("TELEGRAM_TOKEN_KLG", "test-token")

telegram = types.ModuleType("telegram")
telegram.Bot = object
telegram.constants = types.SimpleNamespace(ParseMode=types.SimpleNamespace(HTML="HTML"))
sys.modules.setdefault("telegram", telegram)

pendulum = types.ModuleType("pendulum")
pendulum.DateTime = object
pendulum.Timezone = object
sys.modules.setdefault("pendulum", pendulum)

post_common = types.ModuleType("post_common")
post_common.build_message = lambda *args, **kwargs: ""
post_common.fx_morning_line = lambda *args, **kwargs: None
sys.modules.setdefault("post_common", post_common)

import post_kld  # noqa: E402
import post_kld_fx_market_pulse as pulse  # noqa: E402


def _rates(usd: float | None, eur: float | None, cny: float | None) -> dict:
    return {
        "date": "2026-08-01",
        "USD": {"value": 79.46, "delta": usd},
        "EUR": {"value": 91.19, "delta": eur},
        "CNY": {"value": 11.77, "delta": cny},
    }


def kld_fx_message_keeps_numeric_line() -> None:
    post_kld._load_fx_rates = lambda _date, _tz: _rates(-0.39, 0.31, -0.05)
    text, _rates_data = post_kld._build_fx_message(None, None)
    assert "💱 <b>Курсы ЦБ РФ на 01.08</b>" in text
    assert "USD 79.46 ₽ ↓0.39 · EUR 91.19 ₽ ↑0.31 · CNY 11.77 ₽ ↓0.05" in text


def kld_plain_summary_explains_mixed_moves_without_repeating_numbers() -> None:
    rates = _rates(-0.39, 0.31, -0.05)
    raw = "💱 Курсы\nUSD/EUR/CNY\n🧭 Валюты к ₽ движутся смешанно."
    text = pulse.replace_ruble_summary(raw, rates)
    assert text.endswith("🧭 К рублю: доллар подешевел, евро подорожал, юань подешевел.")
    assert "движутся смешанно" not in text
    assert "39 коп" not in text and "31 коп" not in text and "5 коп" not in text


def kld_plain_summary_large_moves_still_avoids_duplicate_numbers() -> None:
    summary = pulse.build_plain_ruble_summary(_rates(1.43, -1.63, 0.29))
    assert summary == "🧭 К рублю: доллар подорожал, евро подешевел, юань подорожал."
    assert "1,43" not in summary and "1,63" not in summary and "29 коп" not in summary


def kld_plain_summary_handles_zero_and_missing() -> None:
    rates = _rates(0.0, None, 0.004)
    summary = pulse.build_plain_ruble_summary(rates)
    assert summary == "🧭 К рублю: доллар почти не изменился, юань почти не изменился."


def kld_missing_deltas_never_restore_old_jargon() -> None:
    rates = _rates(None, None, None)
    raw = "💱 Курсы\nUSD/EUR/CNY\n🧭 Валюты к ₽ движутся смешанно."
    text = pulse.replace_ruble_summary(raw, rates)
    assert text.endswith("🧭 К рублю: динамика за день пока недоступна.")
    assert "движутся смешанно" not in text


def kld_plain_summary_is_appended_when_old_line_missing() -> None:
    rates = _rates(-0.39, 0.31, -0.05)
    text = pulse.replace_ruble_summary("💱 Курсы\nUSD/EUR/CNY", rates)
    assert text.count("🧭 К рублю:") == 1


def kld_market_pulse_is_compact() -> None:
    pulse._fetch_crypto = lambda: ["24ч: BTC $60.3K ↑1.2% · ETH $1.6K ↑2.0%"]
    pulse._fetch_gold = lambda: ["Gold/oz $4.1K"]
    block = pulse.build_market_pulse_block()
    assert "📊 <b>Пульс рынков</b>" in block
    assert "24ч: BTC $60.3K ↑1.2% · ETH $1.6K ↑2.0%" in block
    assert "Gold/oz $4.1K" in block
    assert "Gold/oz:" not in block
    assert "Инфо-ориентир, не инвестрекомендация." in block
    assert "(" not in block
    text = pulse.inject_market_pulse("💱 <b>Курсы ЦБ РФ на 27.06</b>", block)
    # E1-R1 FX taxonomy footer.
    assert text.rstrip().endswith("\n#Калининград #КурсыВалют #Рынки")
    assert "#курсы_валют" not in text


def kld_fx_cycle_identity() -> None:
    from datetime import date, datetime
    from kld_fx_cycle import ANCHOR, FxCycleError, active_fx_cycle, resolve_fx_cycle
    from unittest.mock import patch

    env = {"GITHUB_EVENT_NAME": "schedule", "GITHUB_EVENT_SCHEDULE": "50 9 * * *",
           "GITHUB_RUN_ATTEMPT": "1", "WORK_DATE": ""}
    valid = datetime.fromisoformat("2026-12-09T09:50:00+02:00")
    cycle = resolve_fx_cycle(env, valid)
    assert cycle.slot_date == date(2026, 12, 9)
    cycle.require_target(date(2026, 12, 9))

    def blocked(fn, reason):
        try:
            fn()
        except FxCycleError as exc:
            assert str(exc).endswith(reason), str(exc)
        else:
            raise AssertionError(f"expected block: {reason}")

    late = datetime.fromisoformat("2026-12-10T00:46:48+02:00")
    blocked(lambda: resolve_fx_cycle(env, late), "slot_expired")
    blocked(lambda: cycle.require_open(late), "slot_expired")
    blocked(lambda: cycle.require_target(date(2026, 12, 10)), "target_date_mismatch")
    blocked(lambda: resolve_fx_cycle({**env, "GITHUB_RUN_ATTEMPT": "2"}, valid), "scheduled_rerun_or_attempt_unknown")
    blocked(lambda: resolve_fx_cycle({**env, "WORK_DATE": "2026-12-09"}, valid), "scheduled_date_override")
    blocked(lambda: resolve_fx_cycle({**env, "GITHUB_EVENT_SCHEDULE": "50 4 * * *"}, valid), "unexpected_schedule")
    blocked(lambda: resolve_fx_cycle(env, valid.replace(tzinfo=None)), "naive_clock")
    blocked(lambda: active_fx_cycle(env), "anchor_missing_or_invalid")
    with patch("kld_fx_cycle.utc_now", return_value=valid):
        assert active_fx_cycle({**env, ANCHOR: "2026-12-09"}) == cycle
    assert active_fx_cycle({"GITHUB_EVENT_NAME": "workflow_dispatch"}) is None


def _exercise_kld_fx_gate(start_text, end_text, *, scheduled, expected_block, expect_build):
    import asyncio
    from contextlib import ExitStack
    from datetime import datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock, patch
    from kld_fx_cycle import ANCHOR, FxCycleError
    from zoneinfo import ZoneInfo

    start, end = map(datetime.fromisoformat, (start_text, end_text))
    env = {"GITHUB_EVENT_NAME": "schedule" if scheduled else "workflow_dispatch",
           "GITHUB_EVENT_SCHEDULE": "50 9 * * *", "GITHUB_RUN_ATTEMPT": "1",
           "WORK_DATE": "", ANCHOR: "2026-12-09"}
    send = AsyncMock(return_value=SimpleNamespace(chat=SimpleNamespace(id=1), message_id=1))
    build = Mock(return_value=("FX", {"date": "2026-12-09"}))
    fake_pendulum = SimpleNamespace(timezone=ZoneInfo, now=lambda tz: start.astimezone(tz))
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, env, clear=False))
        stack.enter_context(patch.object(sys, "argv", ["post_kld_fx_market_pulse.py"]))
        stack.enter_context(patch("kld_fx_cycle.utc_now", side_effect=[start, end]))
        for name, value in {
            "TOKEN_KLG": "test", "TZ_STR": "Europe/Kaliningrad", "pendulum": fake_pendulum,
            "_build_fx_message": build, "replace_ruble_summary": Mock(return_value="FX"),
            "build_market_pulse_block": Mock(return_value="pulse"),
            "inject_market_pulse": Mock(return_value="FX pulse"),
            "_normalize_cbr_date": Mock(return_value="2026-12-09"),
            "_should_publish": Mock(return_value=True), "_force_publish": Mock(return_value=False),
            "resolve_chat_id": Mock(return_value=1), "Bot": Mock(return_value=SimpleNamespace(send_message=send)),
            "_save_fx_cache": Mock(),
        }.items():
            stack.enter_context(patch.object(pulse, name, value))
        blocked = False
        try:
            asyncio.run(pulse.main())
        except FxCycleError:
            blocked = True
        assert blocked == expected_block, f"unexpected block state {blocked}; send_count={send.await_count}"
        assert build.call_count == int(expect_build)
        assert send.await_count == int(not expected_block)
        assert pulse._save_fx_cache.call_count == int(not expected_block)


def kld_fx_expired_slot_never_fetches_or_sends() -> None:
    _exercise_kld_fx_gate("2026-12-10T00:46:48+02:00", "2026-12-10T00:47:16+02:00",
                          scheduled=True, expected_block=True, expect_build=False)


def kld_fx_midnight_crossing_never_sends_or_saves() -> None:
    _exercise_kld_fx_gate("2026-12-09T23:59:59+02:00", "2026-12-10T00:00:00+02:00",
                          scheduled=True, expected_block=True, expect_build=True)


def kld_fx_valid_and_manual_paths_preserved() -> None:
    _exercise_kld_fx_gate("2026-12-09T09:50:00+02:00", "2026-12-09T09:50:10+02:00",
                          scheduled=True, expected_block=False, expect_build=True)
    _exercise_kld_fx_gate("2026-12-10T00:46:48+02:00", "2026-12-10T00:47:16+02:00",
                          scheduled=False, expected_block=False, expect_build=True)


def main() -> None:
    checks = (
        kld_fx_message_keeps_numeric_line,
        kld_plain_summary_explains_mixed_moves_without_repeating_numbers,
        kld_plain_summary_large_moves_still_avoids_duplicate_numbers,
        kld_plain_summary_handles_zero_and_missing,
        kld_missing_deltas_never_restore_old_jargon,
        kld_plain_summary_is_appended_when_old_line_missing,
        kld_market_pulse_is_compact,
        kld_fx_cycle_identity,
        kld_fx_expired_slot_never_fetches_or_sends,
        kld_fx_midnight_crossing_never_sends_or_saves,
        kld_fx_valid_and_manual_paths_preserved,
    )
    for check in checks:
        check()
        print(f"PASS {check.__name__}")
    print(f"OK: {len(checks)} KLD FX/Market Pulse checks passed")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""KLD weekly scheduled temporal identity, attempt reservation and sender seams.

No network/Telegram/provider calls: API and transport are substituted explicitly.
Run from the existing weekly forecast canonical suite via its offline runner.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import kld_weekly_cycle as cycle

WORKFLOW = ROOT / ".github/workflows/weekly_forecast.yml"
START = date(2026, 12, 14)
SAT = datetime(2026, 12, 12, 22, tzinfo=cycle.TZ)
SUN = datetime(2026, 12, 13, 23, 59, 59, tzinfo=cycle.TZ)
MON = datetime(2026, 12, 14, 0, tzinfo=cycle.TZ)
ENV = {"GITHUB_EVENT_NAME": "schedule", "SCHEDULE_EXPR": cycle.SCHEDULE,
       "GITHUB_RUN_ATTEMPT": "1", "GITHUB_REPOSITORY": cycle.REPO,
       "GITHUB_RUN_ID": "123456", "WEEK_START_DATE": "", "GH_TOKEN": "fixture"}
ANCHORED = {**ENV, cycle.ANCHOR: START.isoformat(), cycle.ANCHOR_RUN: ENV["GITHUB_RUN_ID"]}
CLAIMED = {**ANCHORED, cycle.CLAIM_ID: "987", "CHANNEL_ID_KLG": "-100123",
           "TELEGRAM_TOKEN_KLG": "fixture"}


def blocked(fn, reason):
    try:
        fn()
    except cycle.WeeklyCycleError as exc:
        assert str(exc) == f"KLD_WEEKLY_BLOCKED: {reason}", str(exc)
    else:
        raise AssertionError(f"expected weekly block: {reason}")


def test_calendar_boundaries():
    for stamp in (SAT, SAT.astimezone(timezone.utc), SAT + timedelta(hours=5), SUN):
        assert cycle.resolve_weekly_cycle(ENV, stamp).week_start == START
    blocked(lambda: cycle.resolve_weekly_cycle(ENV, SAT - timedelta(microseconds=1)), "before_slot")
    for stamp in (MON, MON + timedelta(days=1), MON + timedelta(days=4)):
        blocked(lambda: cycle.resolve_weekly_cycle(ENV, stamp), "slot_expired")
    for stamp, wanted in ((datetime(2026, 12, 26, 22, tzinfo=cycle.TZ), date(2026, 12, 28)),
                          (datetime(2027, 1, 2, 22, tzinfo=cycle.TZ), date(2027, 1, 4))):
        assert cycle.resolve_weekly_cycle(ENV, stamp).week_start == wanted
    blocked(lambda: cycle.resolve_weekly_cycle(ENV, SAT.replace(tzinfo=None)), "naive_clock")


def test_anchor_never_rolls_to_next_week():
    anchor = cycle.resolve_weekly_cycle(ENV, SAT)
    blocked(lambda: anchor.require_target(START + timedelta(days=7), SAT), "target_week_mismatch")
    blocked(lambda: anchor.require_open(MON), "slot_expired")
    blocked(lambda: anchor.require_open(SAT + timedelta(days=7)), "slot_expired")
    with patch.object(cycle, "utc_now", return_value=SUN):
        assert cycle.active_weekly_cycle(ANCHORED) == anchor
        assert cycle.active_weekly_cycle({**ANCHORED, "WEEK_START_DATE": START.isoformat()}) == anchor
    with patch.object(cycle, "utc_now", return_value=SAT + timedelta(days=7)):
        blocked(lambda: cycle.active_weekly_cycle(ANCHORED), "slot_expired")


def test_unknown_trigger_and_override_fail_closed():
    for change, reason in (({"GITHUB_RUN_ATTEMPT": "2"}, "scheduled_rerun_or_attempt_unknown"),
                           ({"GITHUB_RUN_ATTEMPT": ""}, "scheduled_rerun_or_attempt_unknown"),
                           ({"SCHEDULE_EXPR": "50 4 * * *"}, "unexpected_schedule"),
                           ({"GITHUB_EVENT_NAME": ""}, "unexpected_schedule"),
                           ({"GITHUB_REPOSITORY": "maximovavs/vaybometer-bot"}, "repository_mismatch"),
                           ({"GITHUB_RUN_ID": ""}, "missing_run_id"),
                           ({"WEEK_START_DATE": START.isoformat()}, "scheduled_date_override")):
        blocked(lambda: cycle.resolve_weekly_cycle({**ENV, **change}, SAT), reason)
    with patch.object(cycle, "utc_now", return_value=SAT):
        for change, reason in (({cycle.ANCHOR: ""}, "anchor_missing_or_invalid"),
                               ({cycle.ANCHOR: "20261214"}, "anchor_identity_mismatch"),
                               ({cycle.ANCHOR: "2026-12-15"}, "target_not_monday"),
                               ({cycle.ANCHOR_RUN: "other"}, "anchor_identity_mismatch"),
                               ({"WEEK_START_DATE": "2026-12-21"}, "scheduled_date_override"),
                               ({"GITHUB_EVENT_NAME": "workflow_dispatch"}, "ambiguous_event_context")):
            blocked(lambda: cycle.active_weekly_cycle({**ANCHORED, **change}), reason)
    assert cycle.active_weekly_cycle({"GITHUB_EVENT_NAME": "workflow_dispatch"}) is None
    assert cycle.active_weekly_cycle({"GITHUB_EVENT_NAME": "pull_request", "GITHUB_ACTIONS": "true"}) is None
    assert cycle.active_weekly_cycle({}) is None
    blocked(lambda: cycle.active_weekly_cycle({"GITHUB_ACTIONS": "true"}), "ambiguous_event_context")


def test_claim_history_is_strict_and_reservation_is_not_receipt():
    empty = json.dumps({"total_count": 0, "artifacts": []})
    def found(name):
        return json.dumps({"total_count": 1, "artifacts": [{"name": name, "expired": True}]})
    snapshot = f"weekly-snapshot-kld-{START}"
    marker = f"weekly-publication-kld-{START}"
    anchor = cycle.WeeklyCycle(START, ENV["GITHUB_RUN_ID"])
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ANCHORED, clear=True), \
            patch.object(cycle, "utc_now", return_value=SAT):
        path = Path(tmp) / "claim.json"
        for responses, reason in (
            ([found(snapshot)], "prior_weekly_attempt_or_snapshot"),
            ([empty, found(marker)], "prior_weekly_attempt_or_snapshot"),
            (["{}"], "history_unavailable_or_ambiguous"),
            ([json.dumps({"total_count": 1, "artifacts": []})], "history_unavailable_or_ambiguous"),
            ([found("wrong-name")], "history_unavailable_or_ambiguous"),
            (["not-json"], "history_unavailable_or_ambiguous"),
            ([subprocess.CalledProcessError(1, "gh")], "history_unavailable_or_ambiguous"),
            ([subprocess.TimeoutExpired("gh", 15)], "history_unavailable_or_ambiguous"),
        ):
            with patch.object(cycle.subprocess, "check_output", side_effect=responses):
                blocked(lambda: cycle.reserve_attempt(anchor, path), reason)
                assert not path.exists()
        with patch.dict(os.environ, {"GH_TOKEN": ""}):
            blocked(lambda: cycle.reserve_attempt(anchor, path), "history_auth_missing")
        with patch.object(cycle.subprocess, "check_output", side_effect=[empty, empty]) as api:
            cycle.reserve_attempt(anchor, path)
            assert api.call_count == 2
            assert snapshot in api.call_args_list[0].args[0][-1]
            assert marker in api.call_args_list[1].args[0][-1]
        record = json.loads(path.read_text(encoding="utf-8"))
        assert record == anchor.record() and "message_id" not in record
        blocked(lambda: anchor.require_claim(ANCHORED, path), "claim_upload_unconfirmed")
        anchor.require_claim(CLAIMED, path)
        with patch.dict(os.environ, {cycle.CLAIM_ID: CLAIMED[cycle.CLAIM_ID]}):
            anchor.begin_send(path)
            blocked(lambda: anchor.begin_send(path), "attempt_already_started")
        with patch.object(cycle.subprocess, "check_output", side_effect=[empty, empty]):
            blocked(lambda: cycle.reserve_attempt(anchor, path), "claim_write_failed")
        path.write_text(json.dumps({**record, "run_id": "other"}), encoding="utf-8")
        blocked(lambda: anchor.require_claim(CLAIMED, path), "claim_identity_mismatch")
        path.unlink()
        blocked(lambda: anchor.require_claim(CLAIMED, path), "claim_missing_or_invalid")
        with patch.object(cycle, "utc_now", side_effect=[SUN, MON]), \
                patch.object(cycle.subprocess, "check_output", side_effect=[empty, empty]):
            blocked(lambda: cycle.reserve_attempt(anchor, path), "slot_expired")
            assert not path.exists()


def test_workflow_wires_guard_and_claim_before_preparation():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert 'cron: "0 20 * * 6"' in text
    assert "SCHEDULE_EXPR: ${{ github.event.schedule }}" in text
    assert "group: weekly-vaybometer-forecast-kld" in text and "cancel-in-progress: false" in text
    assert text.index("actions/checkout@v4") < text.index("--github-output")
    assert text.index("--github-output") < text.index("Restore previous canonical weekly snapshot")
    assert text.index("--claim-out weekly_snapshot_state/publication_claim.json") < text.index("id: weekly_claim_upload")
    assert text.index("id: weekly_claim_upload") < text.index("Build preview / optionally send weekly forecast")
    assert "name: weekly-publication-kld-${{ steps.weekly_date.outputs.week_start }}" in text
    assert "KLD_WEEKLY_CLAIM_ID: ${{ steps.weekly_claim_upload.outputs.artifact-id }}" in text
    assert 'WEEK_START_DATE="${{ steps.weekly_date.outputs.week_start }}"' in text
    assert 'args+=("--date" "$WEEK_START_DATE")' in text
    assert 'python "${args[@]}" --prepared-out "$prepared_payload" | tee weekly_forecast_preview.log' in text
    assert 'send_args=("${args[@]}" "--prepared-in" "$prepared_payload" "--send" "--chat-id" "${targets[$i]}")' in text
    assert 'CHANNEL_ID_OVERRIDE=""' in text and 'SEND_TO_TEST="false"' in text and 'PUBLISH_TO_PROD="true"' in text
    assert 'DRY_RUN="false"' in text
    assert 'WEEK_START_DATE: ${{ github.event.inputs.date }}' in text
    assert 'description: "Week start date YYYY-MM-DD, empty = today"' in text
    assert 'if [ "$GITHUB_EVENT_NAME" != "schedule" ]; then' in text
    assert "weekly-snapshot-kld-" in text and "canonical-exists" in text and "retention-days: 30" in text


def _text(weekly):
    return (f"🗓 Вайб недели: {weekly._fmt_week_range(START)}\n"
            "SUP: безопасность по спотам и времени не подтверждена; выход без локальной проверки не планировать.\n"
            "Полный прогноз на все 7 дней пока не собран.\n" + weekly.HASHTAGS)


def _write_claim():
    cycle.CLAIM_PATH.parent.mkdir(parents=True, exist_ok=True)
    cycle.CLAIM_PATH.write_text(json.dumps(cycle.WeeklyCycle(START, ENV["GITHUB_RUN_ID"]).record()), encoding="utf-8")


def test_scheduled_main_checks_target_and_claim_before_fetch_or_send():
    import send_weekly_forecast as weekly
    def invoke(*args):
        with patch.object(sys, "argv", ["send_weekly_forecast.py", *args]):
            asyncio.run(weekly.main())
    with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp), \
            patch.dict(os.environ, ANCHORED, clear=True), patch.object(cycle, "utc_now", return_value=SAT), \
            patch.object(weekly, "_build_prepared", side_effect=AssertionError("unexpected fetch")), \
            patch.object(weekly, "_read_prepared", side_effect=AssertionError("unexpected read")), \
            patch.object(weekly, "_send", side_effect=AssertionError("unexpected send")):
        blocked(lambda: invoke(), "explicit_target_required")
        blocked(lambda: invoke("--date", "bad"), "invalid_target_date")
        blocked(lambda: invoke("--date", "2026-12-21"), "target_week_mismatch")
        blocked(lambda: invoke("--date", START.isoformat(), "--send"), "prepared_payload_required")
        blocked(lambda: invoke("--date", START.isoformat(), "--prepared-in", "x", "--send"), "claim_upload_unconfirmed")
    with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp), \
            patch.dict(os.environ, ANCHORED, clear=True), patch.object(cycle, "utc_now", return_value=SAT), \
            patch.object(weekly, "_build_prepared", return_value=(_text(weekly), None)) as build:
        invoke("--date", START.isoformat(), "--prepared-out", "frozen.json")
        assert build.call_count == 1 and Path("frozen.json").exists()
    with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp), \
            patch.dict(os.environ, ANCHORED, clear=True), patch.object(cycle, "utc_now", side_effect=[SUN, SUN, MON]), \
            patch.object(weekly, "_build_prepared", return_value=(_text(weekly), None)):
        blocked(lambda: invoke("--date", START.isoformat(), "--prepared-out", "frozen.json"), "slot_expired")
        assert not Path("frozen.json").exists()


def test_prepared_rejects_wrong_exact_header_and_week_end():
    import send_weekly_forecast as weekly
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GITHUB_RUN_ID": "123456"}):
        path = Path(tmp) / "frozen.json"
        text = _text(weekly)
        weekly._write_prepared(path, START, text, None)
        assert weekly._read_prepared(path, START) == (START, text, None)
        for mutated in (
            {"text": text.replace("\n", " (другая дата)\n", 1)},
            {"text": text.replace("Полный прогноз на все 7 дней пока не собран.\n", ""),
             "snapshot_candidate": {"region": "kld", "week_start": START.isoformat(), "week_end": "2026-12-21"}},
        ):
            weekly._write_prepared(path, START, text, None)
            data = json.loads(path.read_text(encoding="utf-8"))
            data.update(mutated)
            data.pop("sha256")
            data["sha256"] = weekly._prepared_digest(data)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            try:
                weekly._read_prepared(path, START)
            except SystemExit as exc:
                assert "KLD_WEEKLY_PREPARED_REJECTED" in str(exc)
            else:
                raise AssertionError("ambiguous frozen payload accepted")


def test_sender_rechecks_cutoff_and_preserves_partial_ack():
    import send_weekly_forecast as weekly
    candidate = {"region": "kld", "week_start": START.isoformat(), "week_end": "2026-12-20"}
    for scenario in ("valid", "wrong_route", "wrong_header", "expired_before_text", "expired_after_text",
                     "expired_during_render", "ambiguous_ack", "text_failure", "cover_failure"):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp), \
                patch.dict(os.environ, CLAIMED, clear=True):
            _write_claim()
            stamp = [SUN]
            events = []
            class Bot:
                def __init__(self, **kwargs):
                    if scenario == "expired_before_text":
                        stamp[0] = MON
                async def send_message(self, **kwargs):
                    events.append("text")
                    if scenario == "text_failure":
                        raise RuntimeError("synthetic ambiguous text failure")
                    if scenario == "expired_after_text":
                        stamp[0] = MON
                    return SimpleNamespace(message_id=None if scenario == "ambiguous_ack" else 42)
                async def send_photo(self, **kwargs):
                    events.append("photo")
                    assert kwargs["caption"] == f"Вайб недели: {weekly._fmt_week_range(START)}"
                    assert Path("snapshot.json").exists()
                    if scenario == "cover_failure":
                        raise RuntimeError("synthetic cover failure")
            fake_telegram = SimpleNamespace(Bot=Bot, constants=SimpleNamespace(ParseMode=SimpleNamespace(HTML="HTML")))
            def render(text, *, start, output_path):
                events.append("render")
                assert start == START and text == _text(weekly)
                Path(output_path).write_bytes(b"fixture cover")
                if scenario == "expired_during_render":
                    stamp[0] = MON
                return {"path": str(output_path)}
            def snapshot(path, payload):
                events.append("receipt")
                assert payload["message_id"] == 42
                Path(path).write_text(json.dumps(payload), encoding="utf-8")
            with patch.object(cycle, "utc_now", side_effect=lambda: stamp[0]), \
                    patch.dict(sys.modules, {"telegram": fake_telegram}), \
                    patch.object(weekly, "render_weekly_cover", render), \
                    patch.object(weekly, "finalize_snapshot", side_effect=lambda payload, mid: {**payload, "message_id": mid}), \
                    patch.object(weekly, "write_snapshot_atomic", snapshot):
                def send():
                    return asyncio.run(weekly._send(_text(weekly) if scenario != "wrong_header" else "wrong",
                        "-100999" if scenario == "wrong_route" else "-100123", START,
                        snapshot_candidate=candidate, production_snapshot_out=Path("snapshot.json"), production_chat_id="-100123"))
                if scenario in ("wrong_route", "wrong_header", "expired_before_text", "ambiguous_ack"):
                    blocked(send, {"wrong_route": "scheduled_destination_mismatch", "wrong_header": "text_week_mismatch",
                                   "expired_before_text": "slot_expired", "ambiguous_ack": "ambiguous_text_receipt"}[scenario])
                elif scenario == "text_failure":
                    try:
                        send()
                    except RuntimeError as exc:
                        assert "synthetic ambiguous text failure" in str(exc)
                    else:
                        raise AssertionError("ambiguous text failure swallowed")
                else:
                    assert send() == 42
                    if scenario == "valid":
                        blocked(send, "attempt_already_started")
            expected = {"valid": ["text", "receipt", "render", "photo"], "wrong_route": [], "wrong_header": [],
                        "expired_before_text": [], "expired_after_text": ["text", "receipt"],
                        "expired_during_render": ["text", "receipt", "render"], "ambiguous_ack": ["text"],
                        "text_failure": ["text"], "cover_failure": ["text", "receipt", "render", "photo"]}[scenario]
            assert events == expected, (scenario, events)
            assert cycle.CLAIM_PATH.exists()  # never discard a potentially sent attempt


def test_exact_daily_dates_and_series_alignment():
    import send_weekly_forecast as weekly
    days = [(START + timedelta(days=i)).isoformat() for i in range(7)]
    def payload(dates, temperatures=None):
        return {"daily": {"time": dates, "temperature_2m_max": temperatures if temperatures is not None else [7]*len(dates),
                          "wind_speed_10m_max": [3]*len(dates)}}
    assert weekly._payload_weekly_coverage(payload(days), START) == (7, True)
    assert len(weekly._daily_rows(payload(days), START)) == 7
    variants = [(days[:3]+[days[3]+"T00:00"]+days[4:], 6),
                (days+[days[3]+"T00:00"], 6), (days+[days[3]], 6),
                (days+[None], 7), (list(reversed(days)), 7), (days[:6], 6)]
    for dates, count in variants:
        data = payload(dates)
        assert weekly._payload_weekly_coverage(data, START) == (count, False), dates
        assert len(weekly._daily_rows(data, START)) == count
    for n in (6, 8):
        rows = weekly._daily_rows(payload(days, [7]*n), START)
        assert len(rows) == 7 and all(row["tmax"] is None and row["wind"] == 3 for row in rows)


TESTS = (test_calendar_boundaries, test_anchor_never_rolls_to_next_week,
         test_unknown_trigger_and_override_fail_closed, test_claim_history_is_strict_and_reservation_is_not_receipt,
         test_workflow_wires_guard_and_claim_before_preparation,
         test_scheduled_main_checks_target_and_claim_before_fetch_or_send,
         test_prepared_rejects_wrong_exact_header_and_week_end,
         test_exact_daily_dates_and_series_alignment,
         test_sender_rechecks_cutoff_and_preserves_partial_ack)


def main():
    for check in TESTS:
        check()
        print("PASS", check.__name__)
    print(f"OK: {len(TESTS)} KLD weekly temporal integrity R1 groups passed")


if __name__ == "__main__":
    main()

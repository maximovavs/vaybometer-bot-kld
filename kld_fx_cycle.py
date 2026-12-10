"""Calendar identity for the native KLD FX schedule; no I/O except CLI env output.

The cron event does not identify a unique occurrence. Like the existing evening
contract, resolve the latest local occurrence and reject it after midnight.
A delay of >=24h landing in a new open window remains indistinguishable.
"""
from __future__ import annotations

import argparse
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Kaliningrad")
SCHEDULE = "50 9 * * *"
SLOT_TIME = time(9, 50)
ANCHOR = "KLD_FX_SLOT_DATE"


class FxCycleError(ValueError):
    def __init__(self, reason: str):
        super().__init__(f"KLD_FX_BLOCKED: {reason}")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def local_now(now: datetime | None = None) -> datetime:
    clock = utc_now() if now is None else now
    if clock.tzinfo is None or clock.utcoffset() is None:
        raise FxCycleError("naive_clock")
    return clock.astimezone(TZ)


def _check_trigger(env: Mapping[str, str]) -> None:
    if env.get("GITHUB_EVENT_NAME") != "schedule" or env.get("GITHUB_EVENT_SCHEDULE") != SCHEDULE:
        raise FxCycleError("unexpected_schedule")
    if env.get("GITHUB_RUN_ATTEMPT") != "1":
        raise FxCycleError("scheduled_rerun_or_attempt_unknown")
    if env.get("WORK_DATE"):
        raise FxCycleError("scheduled_date_override")


@dataclass(frozen=True)
class FxCycle:
    slot_date: date

    def require_open(self, now: datetime | None = None) -> datetime:
        local = local_now(now)
        if local < datetime.combine(self.slot_date, SLOT_TIME, TZ):
            raise FxCycleError("before_slot")
        if local.date() != self.slot_date:
            raise FxCycleError("slot_expired")
        return local

    def require_target(self, target: date) -> None:
        if target != self.slot_date:
            raise FxCycleError("target_date_mismatch")


def resolve_fx_cycle(env: Mapping[str, str], now: datetime | None = None) -> FxCycle:
    _check_trigger(env)
    if env.get(ANCHOR):
        raise FxCycleError("anchor_already_set")
    local = local_now(now)
    day = local.date() if local.time() >= SLOT_TIME else local.date() - timedelta(days=1)
    cycle = FxCycle(day)
    cycle.require_open(local)
    return cycle


def active_fx_cycle(env: Mapping[str, str] | None = None) -> FxCycle | None:
    source = os.environ if env is None else env
    if source.get("GITHUB_EVENT_NAME") != "schedule":
        return None
    _check_trigger(source)
    raw = source.get(ANCHOR, "")
    try:
        day = date.fromisoformat(raw)
        if day.isoformat() != raw:
            raise ValueError("noncanonical date")
    except ValueError as exc:
        raise FxCycleError("anchor_missing_or_invalid") from exc
    cycle = FxCycle(day)
    cycle.require_open()
    return cycle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-env", required=True)
    args = parser.parse_args(argv)
    try:
        cycle = resolve_fx_cycle(os.environ)
    except FxCycleError as exc:
        print(str(exc))
        return 3
    with Path(args.github_env).open("a", encoding="utf-8") as handle:
        handle.write(f"{ANCHOR}={cycle.slot_date.isoformat()}\n")
    print(f"KLD_FX_CYCLE_VALID: slot={cycle.slot_date}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Calendar identity for the native KLD scheduled evening publisher.

GitHub exposes the cron expression, not a unique intended occurrence. As in
Cyprus, choose the most recent local occurrence; a delay of >=24h landing in
another evening window cannot be distinguished from that day's trigger.
Manual dispatches retain their existing contract. Scheduled reruns have no
trusted original occurrence and are rejected rather than reinterpreted.
"""
from __future__ import annotations

import argparse
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from kld_morning_cycle import MorningCycle, active_cycle as active_morning_cycle

TZ = ZoneInfo("Europe/Kaliningrad")
SCHEDULE = "50 13 * * *"
SLOT_TIME = time(13, 50)
ANCHOR = "KLD_EVENING_SLOT_DATE"
TITLE = re.compile(r"<b>🌅 Калининградская область завтра \((\d{2}\.\d{2}\.\d{4})\)</b>")


class CycleError(ValueError):
    def __init__(self, reason: str):
        super().__init__(f"KLD_EVENING_BLOCKED: {reason}")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def local_now(now: datetime | None = None) -> datetime:
    clock = utc_now() if now is None else now
    if clock.tzinfo is None or clock.utcoffset() is None:
        raise CycleError("naive_clock")
    return clock.astimezone(TZ)


def _check_trigger(env: Mapping[str, str]) -> None:
    if env.get("GITHUB_EVENT_NAME") != "schedule" or env.get("GITHUB_EVENT_SCHEDULE") != SCHEDULE:
        raise CycleError("unexpected_schedule")
    if env.get("GITHUB_RUN_ATTEMPT") != "1":
        raise CycleError("scheduled_rerun_or_attempt_unknown")
    if env.get("WORK_DATE"):
        raise CycleError("scheduled_date_override")


@dataclass(frozen=True)
class EveningCycle:
    slot_date: date

    @property
    def target_date(self) -> str:
        return (self.slot_date + timedelta(days=1)).isoformat()

    def require_open(self, now: datetime | None = None) -> datetime:
        local = local_now(now)
        slot = datetime.combine(self.slot_date, SLOT_TIME, TZ)
        if local < slot:
            raise CycleError("before_slot")
        if local.date() != self.slot_date:
            raise CycleError("slot_expired")
        return local

    def require_target(self, target: str) -> None:
        if target != self.target_date:
            raise CycleError("target_date_mismatch")

    def require_text(self, text: str) -> None:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            raise CycleError("text_date_unproven")
        match = TITLE.fullmatch(lines[0])
        if match is None or sum(TITLE.fullmatch(line) is not None for line in lines) != 1:
            raise CycleError("text_date_unproven")
        try:
            target = datetime.strptime(match.group(1), "%d.%m.%Y").date().isoformat()
        except ValueError as exc:
            raise CycleError("text_date_unproven") from exc
        self.require_target(target)

    def require_metadata(self, metadata: object) -> None:
        if not isinstance(metadata, Mapping):
            raise CycleError("image_date_unproven")
        if metadata.get("target_date") != self.target_date or metadata.get("forecast_date") != self.target_date:
            raise CycleError("image_date_mismatch")


def resolve_cycle(env: Mapping[str, str], now: datetime | None = None) -> EveningCycle:
    """Resolve once at job entry, before receipts, weather or image work."""
    _check_trigger(env)
    if env.get(ANCHOR):
        raise CycleError("anchor_already_set")
    local = local_now(now)
    slot_day = local.date() if local.time() >= SLOT_TIME else local.date() - timedelta(days=1)
    cycle = EveningCycle(slot_day)
    cycle.require_open(local)
    return cycle


def active_cycle(mode: str, env: Mapping[str, str] | None = None) -> EveningCycle | MorningCycle | None:
    source = os.environ if env is None else env
    if mode == "morning":
        if source.get(ANCHOR) or source.get("GITHUB_EVENT_SCHEDULE") == SCHEDULE:
            if source.get("GITHUB_EVENT_NAME") == "schedule":
                raise CycleError("mode_mismatch")
        return active_morning_cycle(source)
    if source.get("GITHUB_EVENT_NAME") != "schedule":
        return None
    if mode != "evening" and not source.get(ANCHOR) and source.get("GITHUB_EVENT_SCHEDULE") != SCHEDULE:
        return None
    if mode != "evening":
        raise CycleError("mode_mismatch")
    _check_trigger(source)
    raw = source.get(ANCHOR, "")
    try:
        day = date.fromisoformat(raw)
        if day.isoformat() != raw:
            raise ValueError("noncanonical date")
    except ValueError as exc:
        raise CycleError("anchor_missing_or_invalid") from exc
    cycle = EveningCycle(day)
    cycle.require_open()
    return cycle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-env", required=True)
    args = parser.parse_args(argv)
    try:
        cycle = resolve_cycle(os.environ)
    except CycleError as exc:
        print(str(exc))
        return 3
    with Path(args.github_env).open("a", encoding="utf-8") as handle:
        handle.write(f"{ANCHOR}={cycle.slot_date.isoformat()}\n")
    print(f"KLD_EVENING_CYCLE_VALID: slot={cycle.slot_date} target={cycle.target_date}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Anchored scheduled morning publication window; no provider dependencies.

Cron identifies a recurring wall-clock slot, not a unique intended occurrence.
A delay >=24h that lands in the next open window cannot be distinguished.
Full morning publication expires at local noon. Cyprus image-only recovery
has its own window, ending at the evening primary slot. Manual calls retain
their previous behavior. No date override or automatic scheduled rerun.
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

TZ = ZoneInfo('Europe/Kaliningrad')
SCHEDULES = {"50 4 * * *": time(4, 50)}
IMAGE_ONLY = frozenset()
ANCHOR = "KLD_MORNING_SLOT_DATE"
ANCHOR_SCHEDULE = "KLD_MORNING_SLOT_SCHEDULE"
TITLE = re.compile(r"(?:<b>)?🌅 Калининград сегодня \((\d{2}\.\d{2}\.\d{4})\)(?:</b>)?")


class MorningCycleError(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"KLD_MORNING_BLOCKED: {reason}")


def local_now(now: datetime | None = None) -> datetime:
    clock = datetime.now(timezone.utc) if now is None else now
    if clock.tzinfo is None or clock.utcoffset() is None:
        raise MorningCycleError("naive_clock")
    return clock.astimezone(TZ)


def _slot(day: date, schedule: str) -> datetime:
    first = datetime.combine(day, SCHEDULES[schedule], TZ)
    if first.utcoffset() != first.replace(fold=1).utcoffset():
        raise MorningCycleError("ambiguous_local_slot")
    if first.astimezone(timezone.utc).astimezone(TZ).replace(tzinfo=None) != first.replace(tzinfo=None):
        raise MorningCycleError("nonexistent_local_slot")
    return first


def _check_trigger(env: Mapping[str, str]) -> str:
    schedule = env.get("GITHUB_EVENT_SCHEDULE", "")
    if env.get("GITHUB_EVENT_NAME") != "schedule" or schedule not in SCHEDULES:
        raise MorningCycleError("unexpected_schedule")
    if env.get("GITHUB_RUN_ATTEMPT") != "1":
        raise MorningCycleError("scheduled_rerun_or_attempt_unknown")
    if env.get("WORK_DATE"):
        raise MorningCycleError("scheduled_date_override")
    return schedule


@dataclass(frozen=True)
class MorningCycle:
    slot_date: date
    schedule: str

    @property
    def target_date(self) -> str:
        return self.slot_date.isoformat()

    def require_open(self, now: datetime | None = None) -> datetime:
        local = local_now(now)
        slot = _slot(self.slot_date, self.schedule)
        cutoff = datetime.combine(self.slot_date, time(13, 50) if self.schedule in IMAGE_ONLY else time(12), TZ)
        if local < slot:
            raise MorningCycleError("before_slot")
        if local.date() != self.slot_date or local >= cutoff:
            raise MorningCycleError("slot_expired")
        return local

    def require_target(self, target: str) -> None:
        if target != self.target_date:
            raise MorningCycleError("target_date_mismatch")

    def require_text(self, text: str) -> None:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        match = TITLE.fullmatch(lines[0]) if lines else None
        if match is None or sum(TITLE.fullmatch(line) is not None for line in lines) != 1:
            raise MorningCycleError("text_date_unproven")
        try:
            target = datetime.strptime(match.group(1), "%d.%m.%Y").date().isoformat()
        except ValueError as exc:
            raise MorningCycleError("text_date_unproven") from exc
        self.require_target(target)

    def require_metadata(self, metadata: object) -> None:
        if not isinstance(metadata, Mapping):
            raise MorningCycleError("image_date_unproven")
        self.require_target(metadata.get("forecast_date"))
        self.require_target(metadata.get("target_date"))


def resolve_cycle(env: Mapping[str, str], now: datetime | None = None) -> MorningCycle:
    schedule = _check_trigger(env)
    if env.get(ANCHOR) or env.get(ANCHOR_SCHEDULE):
        raise MorningCycleError("anchor_already_set")
    local = local_now(now)
    day = local.date()
    if local < _slot(day, schedule):
        day -= timedelta(days=1)
    cycle = MorningCycle(day, schedule)
    cycle.require_open(local)
    return cycle


def active_cycle(env: Mapping[str, str] | None = None, *, now: datetime | None = None) -> MorningCycle | None:
    source = os.environ if env is None else env
    event = source.get("GITHUB_EVENT_NAME", "")
    if event != "schedule":
        if source.get(ANCHOR) or source.get(ANCHOR_SCHEDULE):
            raise MorningCycleError("anchor_on_manual_run")
        if not event and (source.get("GITHUB_ACTIONS") == "true" or source.get("GITHUB_EVENT_SCHEDULE")):
            raise MorningCycleError("missing_event_name")
        return None
    schedule = _check_trigger(source)
    if source.get(ANCHOR_SCHEDULE) != schedule:
        raise MorningCycleError("anchor_schedule_mismatch")
    raw = source.get(ANCHOR, "")
    try:
        day = date.fromisoformat(raw)
        if day.isoformat() != raw:
            raise ValueError("noncanonical date")
    except ValueError as exc:
        raise MorningCycleError("anchor_missing_or_invalid") from exc
    cycle = MorningCycle(day, schedule)
    cycle.require_open(now)
    return cycle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-env", required=True)
    args = parser.parse_args(argv)
    try:
        cycle = resolve_cycle(os.environ)
    except MorningCycleError as exc:
        print(str(exc))
        return 3
    with Path(args.github_env).open("a", encoding="utf-8") as handle:
        handle.write(f"{ANCHOR}={cycle.target_date}\n{ANCHOR_SCHEDULE}={cycle.schedule}\n")
    print(f"KLD_MORNING_CYCLE_VALID: slot={cycle.target_date} schedule={cycle.schedule}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

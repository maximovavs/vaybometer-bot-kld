"""Scheduled KLD weekly cycle and conservative production-attempt reservation.

The native cron does not carry an occurrence ID. A delay >=7 days landing
inside the next open window remains indistinguishable. A reservation is an
attempt marker, not a delivery receipt; never retry an ambiguous attempt.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Kaliningrad")
SCHEDULE = "0 20 * * 6"
REPO = "maximovavs/vaybometer-bot-kld"
ANCHOR = "KLD_WEEKLY_WEEK_START"
ANCHOR_RUN = "KLD_WEEKLY_RUN_ID"
CLAIM_ID = "KLD_WEEKLY_CLAIM_ID"
CLAIM_PATH = Path("weekly_snapshot_state/publication_claim.json")


class WeeklyCycleError(ValueError):
    def __init__(self, reason: str):
        super().__init__(f"KLD_WEEKLY_BLOCKED: {reason}")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def local_now(now: datetime | None = None) -> datetime:
    stamp = utc_now() if now is None else now
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise WeeklyCycleError("naive_clock")
    return stamp.astimezone(TZ)


def _positive_id(value: str) -> bool:
    return isinstance(value, str) and value.isascii() and value.isdecimal() and int(value) > 0


def _trigger(env: Mapping[str, str]) -> str:
    if env.get("GITHUB_EVENT_NAME") != "schedule" or env.get("SCHEDULE_EXPR") != SCHEDULE:
        raise WeeklyCycleError("unexpected_schedule")
    if env.get("GITHUB_RUN_ATTEMPT") != "1":
        raise WeeklyCycleError("scheduled_rerun_or_attempt_unknown")
    if env.get("GITHUB_REPOSITORY") != REPO:
        raise WeeklyCycleError("repository_mismatch")
    run = env.get("GITHUB_RUN_ID", "")
    if not _positive_id(run):
        raise WeeklyCycleError("missing_run_id")
    return run


@dataclass(frozen=True)
class WeeklyCycle:
    week_start: date
    run_id: str

    def require_open(self, now: datetime | None = None) -> datetime:
        if self.week_start.weekday() != 0:
            raise WeeklyCycleError("target_not_monday")
        local = local_now(now)
        slot = datetime.combine(self.week_start - timedelta(days=2), time(22), TZ)
        cutoff = datetime.combine(self.week_start, time(0), TZ)
        if local < slot:
            raise WeeklyCycleError("before_slot")
        if local >= cutoff:
            raise WeeklyCycleError("slot_expired")
        return local

    def require_target(self, target: date, now: datetime | None = None) -> None:
        if target != self.week_start:
            raise WeeklyCycleError("target_week_mismatch")
        self.require_open(now)

    def record(self) -> dict:
        return {"schema": "kld-weekly-attempt-v1", "region": "kld",
                "week_start": self.week_start.isoformat(), "run_id": self.run_id,
                "attempt": 1}

    def require_claim(self, env: Mapping[str, str] | None = None,
                      path: Path = CLAIM_PATH) -> None:
        source = os.environ if env is None else env
        self.require_open()
        if not _positive_id(source.get(CLAIM_ID, "")):
            raise WeeklyCycleError("claim_upload_unconfirmed")
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise WeeklyCycleError("claim_missing_or_invalid") from exc
        if record != self.record():
            raise WeeklyCycleError("claim_identity_mismatch")

    def begin_send(self, path: Path = CLAIM_PATH) -> None:
        """Consume the local reservation once, even if the transport is ambiguous."""
        self.require_claim(path=path)
        try:
            with path.with_suffix(".started").open("x", encoding="utf-8") as stream:
                json.dump(self.record(), stream, sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError as exc:
            raise WeeklyCycleError("attempt_already_started") from exc
        except OSError as exc:
            raise WeeklyCycleError("attempt_start_write_failed") from exc


def resolve_weekly_cycle(env: Mapping[str, str], now: datetime | None = None) -> WeeklyCycle:
    run = _trigger(env)
    if env.get("WEEK_START_DATE") or env.get(ANCHOR) or env.get(ANCHOR_RUN):
        raise WeeklyCycleError("scheduled_date_override")
    local = local_now(now)
    saturday = local.date() - timedelta(days=(local.weekday() - 5) % 7)
    cycle = WeeklyCycle(saturday + timedelta(days=2), run)
    cycle.require_open(local)
    return cycle


def active_weekly_cycle(env: Mapping[str, str] | None = None) -> WeeklyCycle | None:
    source = os.environ if env is None else env
    event = source.get("GITHUB_EVENT_NAME", "")
    if event != "schedule":
        if source.get(ANCHOR) or source.get(ANCHOR_RUN) or (source.get("GITHUB_ACTIONS") == "true" and not event):
            raise WeeklyCycleError("ambiguous_event_context")
        return None
    run = _trigger(source)
    raw = source.get(ANCHOR, "")
    try:
        week = date.fromisoformat(raw)
    except (ValueError, TypeError) as exc:
        raise WeeklyCycleError("anchor_missing_or_invalid") from exc
    if raw != week.isoformat() or source.get(ANCHOR_RUN) != run:
        raise WeeklyCycleError("anchor_identity_mismatch")
    if source.get("WEEK_START_DATE") not in (None, "", raw):
        raise WeeklyCycleError("scheduled_date_override")
    cycle = WeeklyCycle(week, run)
    cycle.require_open()
    return cycle


def _require_no_artifact(name: str) -> None:
    """Strict complete lookup; even an unreadable/expired matching marker blocks."""
    if not os.getenv("GH_TOKEN"):
        raise WeeklyCycleError("history_auth_missing")
    endpoint = f"repos/{REPO}/actions/artifacts?{urlencode({'name': name, 'per_page': 100})}"
    try:
        data = json.loads(subprocess.check_output(["gh", "api", endpoint], text=True, timeout=15))
        artifacts = data["artifacts"]
        count = data["total_count"]
        if (type(count) is not int or count < 0 or not isinstance(artifacts, list)
                or count != len(artifacts) or any(not isinstance(a, dict) or a.get("name") != name for a in artifacts)):
            raise ValueError("incomplete or unexpected lookup")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError) as exc:
        raise WeeklyCycleError("history_unavailable_or_ambiguous") from exc
    if artifacts:
        raise WeeklyCycleError("prior_weekly_attempt_or_snapshot")


def reserve_attempt(cycle: WeeklyCycle, path: Path = CLAIM_PATH) -> None:
    cycle.require_open()
    target = cycle.week_start.isoformat()
    # The existing workflow concurrency group serializes its runs. Check both
    # legacy authoritative snapshots and new attempt markers before reserving.
    _require_no_artifact(f"weekly-snapshot-kld-{target}")
    _require_no_artifact(f"weekly-publication-kld-{target}")
    cycle.require_open()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            json.dump(cycle.record(), stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise WeeklyCycleError("claim_write_failed") from exc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--github-env", type=Path)
    parser.add_argument("--claim-out", type=Path)
    args = parser.parse_args()
    if args.claim_out is not None and args.github_output is None and args.github_env is None:
        cycle = active_weekly_cycle()
        if cycle is None or args.claim_out != CLAIM_PATH:
            raise WeeklyCycleError("invalid_claim_context")
        reserve_attempt(cycle, args.claim_out)
        print(f"KLD_WEEKLY_ATTEMPT_RESERVED: week={cycle.week_start} run={cycle.run_id}")
        return
    if args.github_output is None or args.github_env is None or args.claim_out is not None:
        parser.error("provide both --github-output and --github-env, or --claim-out")
    cycle = resolve_weekly_cycle(os.environ)
    with args.github_env.open("a", encoding="utf-8") as stream:
        stream.write(f"{ANCHOR}={cycle.week_start}\n{ANCHOR_RUN}={cycle.run_id}\n")
    with args.github_output.open("a", encoding="utf-8") as stream:
        stream.write(f"should_run=true\nweek_start={cycle.week_start}\n")
    print(f"Accepted KLD weekly scheduled event: {SCHEDULE}")
    print(f"Scheduled weekly range starts Monday: {cycle.week_start}")


if __name__ == "__main__":
    try:
        main()
    except WeeklyCycleError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(3) from exc

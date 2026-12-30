"""The weekly run: a launchd agent, and the clock that decides when it is due.

launchd only knows the Mac's local time, so "Sunday 18:00 in Montréal" would drift
as soon as the Mac travels. The agent therefore ticks every hour and `scheduled`
returns at once unless that moment has come and has not been handled yet.
"""

import logging
import os
import plistlib
import shutil
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .core import config, log
from .pipeline import parse_days
from .unattended import notify, run_unattended

logger = logging.getLogger(__name__)

TIMEZONE = ZoneInfo("America/Toronto")
RUN_AT = time(18)
CATCH_UP = timedelta(hours=6)
"""How late a run may still start: a Mac opened at 20:00 catches up, one opened on
Monday must not take over a phone that is in use."""

LABEL = "com.strivee-btwb.weekly"
TEST_LABEL = "com.strivee-btwb.test"
_REPO = Path(__file__).resolve().parents[2]


# ── When ──────────────────────────────────────────────────────────────────────


def local_now() -> datetime:
    return datetime.now(TIMEZONE)


def last_due(now: datetime) -> datetime:
    """The most recent Sunday 18:00 in Montréal, at or before *now*."""
    now = now.astimezone(TIMEZONE)
    sunday = now.date() - timedelta(days=(now.weekday() + 1) % 7)
    due = datetime.combine(sunday, RUN_AT, TIMEZONE)
    return due if due <= now else due - timedelta(days=7)


def upcoming_week(now: datetime) -> date:
    """The Monday after *now* in Montréal: the week a Sunday-evening run prepares."""
    today = now.astimezone(TIMEZONE).date()
    return today + timedelta(days=7 - today.weekday())


def _marker() -> Path:
    return config.LOGS_DIR / "last_scheduled.txt"


def _mark_handled(due: datetime) -> None:
    _marker().parent.mkdir(parents=True, exist_ok=True)
    _marker().write_text(due.date().isoformat())


def run_if_due(now: datetime, dry_run: bool = False) -> int:
    """Run the upcoming week if Sunday 18:00 has passed unhandled; return the exit code."""
    due = last_due(now)
    if _marker().exists() and date.fromisoformat(_marker().read_text()) >= due.date():
        return 0
    # Marked before running: a failed run is reported once, not retried every hour.
    _mark_handled(due)
    log.add_run_file(config.LOGS_DIR)
    if now - due > CATCH_UP:
        message = f"Sunday {due.date()} run missed — the Mac was asleep or off"
        logger.error("%s", message)
        notify(message)
        return 1
    return run_unattended(parse_days(None), upcoming_week(due), dry_run)


# ── launchd ───────────────────────────────────────────────────────────────────


def _agent(label: str, args: list[str], trigger: dict) -> dict:
    adb = shutil.which("adb")
    if adb is None:
        raise RuntimeError("adb is not on PATH — install it: brew install android-platform-tools")
    logs = config.LOGS_DIR.resolve()
    return {
        "Label": label,
        # caffeinate: on battery the Mac would fall back asleep a minute into the run.
        "ProgramArguments": [
            "/usr/bin/caffeinate",
            "-i",
            str(Path(sys.executable).with_name("strivee-btwb")),
            *args,
        ],
        "WorkingDirectory": str(_REPO),
        "EnvironmentVariables": {"PATH": f"{Path(adb).parent}:/usr/bin:/bin:/usr/sbin:/sbin"},
        # Each run writes its own dated log; this only holds a crash before that.
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": str(logs / "launchd.err.log"),
        **trigger,
    }


def _launchctl(*args: str, check: bool = True) -> None:
    subprocess.run(["launchctl", *args], check=check, capture_output=not check)


def _load(path: Path, agent: dict) -> None:
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    _launchctl("bootout", f"{domain}/{agent['Label']}", check=False)  # absent on first install
    path.write_bytes(plistlib.dumps(agent))
    _launchctl("bootstrap", domain, str(path))


def _agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def install(now: datetime, dry_run: bool = False) -> None:
    """Load the hourly agent; the first run is the next Sunday 18:00."""
    args = ["scheduled", *(["--dry-run"] if dry_run else [])]
    # Calendar ticks missed during sleep fire on wake; StartInterval ones are lost.
    agent = _agent(LABEL, args, {"StartCalendarInterval": {"Minute": 0}})
    due = last_due(now)
    _mark_handled(due)
    _load(_agent_path(), agent)
    logger.info(
        "Scheduled%s — first run %s",
        " (dry run)" if dry_run else "",
        (due + timedelta(days=7)).strftime("%A %Y-%m-%d %H:%M %Z"),
    )


def uninstall() -> None:
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}", check=False)
    _agent_path().unlink(missing_ok=True)
    logger.info("Weekly run removed")


def start_test() -> None:
    """Start a dry run now, under launchd: its environment is not the terminal's."""
    args = ["run", "--non-interactive", "--dry-run", "--next-week"]
    _load(config.LOGS_DIR / f"{TEST_LABEL}.plist", _agent(TEST_LABEL, args, {"RunAtLoad": True}))
    logger.info("Dry run started under launchd — follow the newest log in %s/", config.LOGS_DIR)

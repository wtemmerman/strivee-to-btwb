"""Command-line interface: argument parsing and subcommand dispatch."""

import argparse
import logging
import sys
from datetime import date

from . import schedule
from .audit import do_audit
from .capture import DeviceError, connect_wifi
from .core import config, log
from .garmin_sync import GARMIN_DEFAULT_DAYS_BACK, do_garmin, do_garmin_login
from .pipeline import (
    do_analyse,
    do_capture,
    do_delete,
    do_post,
    do_preview,
    do_verify,
    parse_days,
    week_start,
)
from .unattended import run_unattended

logger = logging.getLogger(__name__)

_DAYS_HELP = "Comma-separated days to process (default: Mon-Sat)"
_WEEK_HELP = "Week to process as YYYY-MM-DD (any day in the week); defaults to current week"
_RELEVEL_HELP = (
    "Ask again which difficulty level (RX / INTER+ / INTER) to post for every"
    " multi-level block, discarding the cached choices and reformatting"
)


def _parse_week(raw: str | None) -> date | None:
    if raw is None:
        return None
    try:
        anchor = date.fromisoformat(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid date '{raw}' — expected YYYY-MM-DD")
    return week_start(anchor)


def _add_garmin_commands(sub: argparse._SubParsersAction) -> None:
    """Register the Garmin sync and its one-off login."""
    p = sub.add_parser(
        "garmin",
        help="Log the runs and rides Garmin recorded into BTWB, skipping what is already there",
    )
    p.add_argument(
        "--days-back",
        type=int,
        default=GARMIN_DEFAULT_DAYS_BACK,
        metavar="N",
        help=f"Days of history to sync, ending today (default: {GARMIN_DEFAULT_DAYS_BACK})",
    )
    p.add_argument(
        "--week", metavar="YYYY-MM-DD", help="Sync a whole week instead, Mon-Sun, by any date in it"
    )
    p.add_argument(
        "--min-bike-km",
        type=float,
        metavar="KM",
        help="Rides shorter than this count as travel: a day's short rides become one entry",
    )
    p.add_argument("--post", action="store_true", help="Write to BTWB (default: show only)")
    p.add_argument("--yes", "-y", action="store_true", help="Skip the confirmation before posting")
    p.add_argument("--headless", action="store_true", help="Run browser without a visible window")
    p.add_argument(
        "--refetch", action="store_true", help="Ask Garmin again instead of reading cached weeks"
    )
    p.add_argument(
        "--no-commutes",
        action="store_true",
        help="Leave the short rides out entirely instead of merging each day's into one entry",
    )

    sub.add_parser(
        "garmin-login",
        help="Sign in to Garmin once and store the tokens the sync uses (may ask for an MFA code)",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transfer Strivee CrossFit programming to BTWB",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable DEBUG-level logging; during capture, also saves raw uncropped frames"
        " to captures/<week>/debug/",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    sub.add_parser("adb-wifi", help="Connect the phone over Wi-Fi (ADB_WIFI_HOST in .env)")

    p = sub.add_parser("capture", help="Step 1 — capture phone screen via ADB")
    p.add_argument("--days", metavar="Mon,Tue,...", help=_DAYS_HELP)
    p.add_argument("--week", metavar="YYYY-MM-DD", help=_WEEK_HELP)
    p.add_argument("--no-scrcpy", action="store_true", help="Skip launching scrcpy")

    p = sub.add_parser("analyse", help="Step 2 — run vision analysis on saved captures")
    p.add_argument("--days", metavar="Mon,Tue,...", help=_DAYS_HELP)
    p.add_argument("--week", metavar="YYYY-MM-DD", help=_WEEK_HELP)

    p = sub.add_parser(
        "audit",
        help="Report EMF's per-muscle set volume for a week and the accessory work it leaves",
    )
    p.add_argument("--days", metavar="Mon,Tue,...", help=_DAYS_HELP)
    p.add_argument("--week", metavar="YYYY-MM-DD", help=_WEEK_HELP)
    p.add_argument(
        "--location",
        choices=("gym", "basement"),
        default="gym",
        help="Where the accessory work will be done, which decides the movements suggested",
    )
    p.add_argument(
        "--on",
        metavar="Tue,Fri",
        help="Day(s) to put the accessory work on; shows the blocks that would close the gap",
    )
    p.add_argument("--post", action="store_true", help="Post those blocks to BTWB (needs --on)")
    p.add_argument("--yes", "-y", action="store_true", help="Skip the confirmation before posting")
    p.add_argument("--headless", action="store_true", help="Run browser without a visible window")
    p.add_argument(
        "--dry-run", action="store_true", help="Show what --post would send, without posting"
    )
    p.add_argument(
        "--actual",
        action="store_true",
        help="Count only blocks logged as done on BTWB, instead of everything programmed",
    )
    p.add_argument(
        "--from-last-week",
        action="store_true",
        help="Measure the previous week's completed work as the baseline for --week (implies"
        " --actual); this week's delivery is not knowable until it is over",
    )

    p = sub.add_parser("preview", help="Step 3 — show formatted block content before posting")
    p.add_argument("--days", metavar="Mon,Tue,...", help=_DAYS_HELP)
    p.add_argument("--week", metavar="YYYY-MM-DD", help=_WEEK_HELP)
    p.add_argument("--relevel", action="store_true", help=_RELEVEL_HELP)

    p = sub.add_parser("post", help="Step 4 — post cached results to BTWB")
    p.add_argument("--days", metavar="Mon,Tue,...", help=_DAYS_HELP)
    p.add_argument("--week", metavar="YYYY-MM-DD", help=_WEEK_HELP)
    p.add_argument("--yes", "-y", action="store_true", help="Skip confirmation")
    p.add_argument("--headless", action="store_true", help="Run browser without a visible window")
    p.add_argument("--relevel", action="store_true", help=_RELEVEL_HELP)

    p = sub.add_parser(
        "verify",
        help="Check what BTWB stored against what was posted, and report substituted movements",
    )
    p.add_argument("--days", metavar="Mon,Tue,...", help=_DAYS_HELP)
    p.add_argument("--week", metavar="YYYY-MM-DD", help=_WEEK_HELP)

    p = sub.add_parser("delete", help="Delete planned workouts for a week on BTWB")
    p.add_argument("--days", metavar="Mon,Tue,...", help=_DAYS_HELP)
    p.add_argument("--week", metavar="YYYY-MM-DD", help=_WEEK_HELP)
    p.add_argument("--yes", "-y", action="store_true", help="Skip confirmation")
    p.add_argument("--headless", action="store_true", help="Run browser without a visible window")
    p.add_argument(
        "--dry-run", action="store_true", help="List the workouts that would be deleted, then stop"
    )
    p.add_argument(
        "--only",
        metavar="TITLE",
        action="append",
        help="Delete only the workout with this exact title (repeatable); others are kept",
    )

    _add_garmin_commands(sub)

    _add_run_commands(sub)

    return parser


def _add_run_commands(sub: argparse._SubParsersAction) -> None:
    """Register the full pipeline and its weekly schedule."""
    p = sub.add_parser("run", help="Run the week: capture → analyse → preview → post → verify")
    p.add_argument("--days", metavar="Mon,Tue,...", help=_DAYS_HELP)
    week = p.add_mutually_exclusive_group()
    week.add_argument("--week", metavar="YYYY-MM-DD", help=_WEEK_HELP)
    week.add_argument("--next-week", action="store_true", help="Process the week after this one")
    p.add_argument(
        "--non-interactive",
        action="store_true",
        help="Ask nothing: DEFAULT_LEVEL for every multi-level block, --yes, --headless and"
        " --no-scrcpy; notify the outcome and exit non-zero if anything needs a look",
    )
    p.add_argument("--dry-run", action="store_true", help="Stop after preview, posting nothing")
    p.add_argument("--yes", "-y", action="store_true", help="Skip confirmation before posting")
    p.add_argument("--headless", action="store_true", help="Run browser without a visible window")
    p.add_argument("--no-scrcpy", action="store_true", help="Skip launching scrcpy")
    p.add_argument("--relevel", action="store_true", help=_RELEVEL_HELP)

    p = sub.add_parser(
        "schedule", help="Run every Sunday 18:00 (Montréal) through launchd — macOS only"
    )
    p.add_argument(
        "action",
        choices=("install", "uninstall", "test"),
        help="test: one dry run now, in the environment launchd gives it",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="install: stop each week after preview, leaving the posting to you",
    )

    p = sub.add_parser("scheduled", help="What launchd calls hourly: runs only when due")
    p.add_argument("--dry-run", action="store_true", help="Stop after preview, posting nothing")


def _confirm_unconfirmed(names: list[str]) -> bool:
    """Ask before posting blocks whose movement BTWB may not have — post would skip them."""
    listed = ", ".join(sorted(set(names)))
    try:
        answer = input(f"BTWB has not confirmed: {listed}. Post anyway? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def _run(args: argparse.Namespace, days: list[str], ws: date | None) -> None:
    log.add_run_file(config.LOGS_DIR)
    if args.next_week:
        ws = schedule.upcoming_week(schedule.local_now())
    if args.non_interactive:
        sys.exit(run_unattended(days, ws or week_start(), args.dry_run))

    do_capture(days, args.no_scrcpy, ws)
    do_analyse(days, ws)
    # preview collects the level choices; post reuses them from the formatted cache.
    unconfirmed = do_preview(days, ws, args.relevel)
    if args.dry_run:
        logger.info("Dry run — nothing posted")
        return
    if unconfirmed and not _confirm_unconfirmed(unconfirmed):
        return
    do_post(days, args.yes, args.headless, ws)
    # BTWB can store something other than what was posted; the week ends on the check.
    do_verify(days, ws)


def _adb_wifi() -> None:
    try:
        logger.info("Connected to %s", connect_wifi())
    except DeviceError as e:
        logger.error("%s", e)
        sys.exit(1)


def _schedule(args: argparse.Namespace) -> None:
    if args.action == "install":
        schedule.install(schedule.local_now(), args.dry_run)
    elif args.action == "uninstall":
        schedule.uninstall()
    else:
        schedule.start_test()


def main() -> None:  # noqa: PLR0912 — one branch per subcommand
    args = _build_parser().parse_args()
    log.setup(debug=args.debug)

    days = parse_days(getattr(args, "days", None))
    ws = _parse_week(getattr(args, "week", None))

    if args.command == "adb-wifi":
        _adb_wifi()
    elif args.command == "schedule":
        _schedule(args)
    elif args.command == "scheduled":
        sys.exit(schedule.run_if_due(schedule.local_now(), args.dry_run))
    elif args.command == "capture":
        do_capture(days, getattr(args, "no_scrcpy", False), ws)
    elif args.command == "analyse":
        do_analyse(days, ws)
    elif args.command == "audit":
        raw_on = getattr(args, "on", None)
        do_audit(
            days,
            ws,
            getattr(args, "location", "gym"),
            [d.strip() for d in raw_on.split(",") if d.strip()] if raw_on else None,
            getattr(args, "post", False),
            getattr(args, "yes", False),
            getattr(args, "headless", False),
            getattr(args, "dry_run", False),
            getattr(args, "actual", False),
            getattr(args, "from_last_week", False),
        )
    elif args.command == "preview":
        do_preview(days, ws, getattr(args, "relevel", False))
    elif args.command == "post":
        do_post(
            days,
            getattr(args, "yes", False),
            getattr(args, "headless", False),
            ws,
            getattr(args, "relevel", False),
        )
    elif args.command == "garmin":
        do_garmin(
            getattr(args, "days_back", GARMIN_DEFAULT_DAYS_BACK),
            ws,
            getattr(args, "min_bike_km", None),
            getattr(args, "post", False),
            getattr(args, "yes", False),
            getattr(args, "headless", False),
            getattr(args, "refetch", False),
            getattr(args, "no_commutes", False),
        )
    elif args.command == "garmin-login":
        do_garmin_login()
    elif args.command == "verify":
        do_verify(days, ws)
    elif args.command == "delete":
        do_delete(
            days,
            getattr(args, "yes", False),
            getattr(args, "headless", False),
            ws,
            getattr(args, "dry_run", False),
            frozenset(args.only) if getattr(args, "only", None) else None,
        )
    elif args.command == "run":
        _run(args, days, ws)

"""The week's run with nobody at the keyboard: same steps, one outcome, one notification."""

import logging
import shutil
import subprocess
from collections.abc import Callable
from datetime import date

from .core import config
from .core.llm import LLMUnavailableError, check_models
from .pipeline import do_analyse, do_capture, do_post, do_preview, do_verify

logger = logging.getLogger(__name__)

_TITLE = "Strivee → BTWB"


class _LastError(logging.Handler):
    """Remembers the last ERROR logged: steps log their reason, then exit with a bare 1."""

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.message = ""

    def emit(self, record: logging.LogRecord) -> None:
        self.message = record.getMessage()


def notify(message: str) -> None:
    """Show a macOS notification. Never fails the run: the log holds the outcome too."""
    osascript = shutil.which("osascript")
    if osascript is None:
        logger.warning("No local notification: osascript is macOS only")
        return
    script = [
        "on run argv",
        "display notification (item 2 of argv) with title (item 1 of argv)",
        "end run",
    ]
    cmd = [osascript, *(arg for line in script for arg in ("-e", line)), _TITLE, message]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode:
        logger.warning("Notification not shown: %s", result.stderr.strip())


def _run_steps(steps: list[tuple[str, Callable[[], list[str]]]]) -> tuple[bool, list[str]]:
    """Run each step until one fails; return (reached the end, what needs a look)."""
    last_error = _LastError()
    logging.root.addHandler(last_error)
    problems: list[str] = []
    try:
        for name, step in steps:
            logger.info("── %s ──", name)
            last_error.message = ""
            try:
                problems += [f"{name}: {p}" for p in step()]
            except SystemExit:
                return False, [f"{name} failed: {last_error.message or 'see the log'}"]
            except LLMUnavailableError as exc:
                return False, [f"{name} failed: {exc}"]
            except Exception as exc:
                logger.exception("%s failed", name)
                return False, [f"{name} failed: {exc}"]
    finally:
        logging.root.removeHandler(last_error)
    return True, problems


def run_unattended(days: list[str], ws: date, dry_run: bool = False) -> int:
    """Run the week without asking anything; notify the outcome and return the exit code.

    Non-zero when a step failed, and also when the run reached the end but left
    something to fix by hand — a day not captured, a block BTWB refused or altered.
    """
    level = config.DEFAULT_LEVEL

    def check_ollama() -> list[str]:
        check_models([config.OLLAMA_TEXT_MODEL, config.OLLAMA_FORMAT_MODEL])
        return []

    def preview() -> list[str]:
        do_preview(days, ws, default_level=level)
        return []  # a movement BTWB lacks is reported by post, which skips its block

    steps: list[tuple[str, Callable[[], list[str]]]] = [
        ("ollama", check_ollama),
        ("capture", lambda: do_capture(days, True, ws)),
        ("analyse", lambda: do_analyse(days, ws)),
        ("preview", preview),
    ]
    if not dry_run:
        steps += [
            ("post", lambda: do_post(days, True, True, ws, default_level=level)),
            ("verify", lambda: do_verify(days, ws, default_level=level)),
        ]

    finished, problems = _run_steps(steps)
    if not finished:
        outcome = problems[0]
    else:
        done = "dry run done, nothing posted" if dry_run else "posted and verified"
        outcome = f"needs a look — {'; '.join(problems)}" if problems else f"OK, {done}"
    message = f"Week of {ws}: {outcome}"
    logger.log(logging.ERROR if problems else logging.INFO, "%s", message)
    notify(message)
    return 1 if problems else 0

"""Unit tests for the unattended run: step order, outcome, exit code, notification."""

import logging
import sys
from datetime import date
from unittest.mock import MagicMock

import pytest

from strivee_btwb import unattended
from strivee_btwb.core.llm import LLMUnavailableError

WEEK = date(2027, 1, 4)
STEPS = ("check_models", "do_capture", "do_analyse", "do_preview", "do_post", "do_verify")


@pytest.fixture
def steps(monkeypatch):
    parent = MagicMock()
    for name in STEPS:
        getattr(parent, name).return_value = []
        monkeypatch.setattr(unattended, name, getattr(parent, name))
    monkeypatch.setattr(unattended, "notify", parent.notify)
    monkeypatch.setattr(unattended.config, "DEFAULT_LEVEL", "inter")
    return parent


def _ran(steps) -> list[str]:
    return [call[0] for call in steps.mock_calls if call[0] in STEPS]


def test_a_clean_run_goes_through_every_step(steps):
    assert unattended.run_unattended(["Mon"], WEEK) == 0
    assert _ran(steps) == list(STEPS)
    for step in (steps.do_preview, steps.do_post, steps.do_verify):
        assert step.call_args.kwargs["default_level"] == "inter"
    steps.notify.assert_called_once_with("Week of 2027-01-04: OK, posted and verified")


def test_a_dry_run_never_reaches_btwb(steps):
    assert unattended.run_unattended(["Mon"], WEEK, dry_run=True) == 0
    assert _ran(steps) == ["check_models", "do_capture", "do_analyse", "do_preview"]
    assert "nothing posted" in steps.notify.call_args.args[0]


def test_a_failed_step_stops_the_run_and_is_named_with_its_reason(steps):
    def locked(*_a):
        logging.getLogger("x").error("The phone is locked")
        sys.exit(1)

    steps.do_capture.side_effect = locked
    assert unattended.run_unattended(["Mon"], WEEK) == 1
    assert _ran(steps) == ["check_models", "do_capture"]
    steps.notify.assert_called_once_with("Week of 2027-01-04: capture failed: The phone is locked")


def test_a_missing_model_stops_before_the_phone_is_touched(steps):
    steps.check_models.side_effect = LLMUnavailableError("Model 'qwen3:8b' is not pulled")
    assert unattended.run_unattended(["Mon"], WEEK) == 1
    steps.do_capture.assert_not_called()
    assert "ollama failed: Model 'qwen3:8b' is not pulled" in steps.notify.call_args.args[0]


def test_a_block_btwb_refused_finishes_the_run_but_exits_non_zero(steps):
    steps.do_post.return_value = ["'Row' (2027-01-05) not posted"]
    assert unattended.run_unattended(["Mon"], WEEK) == 1
    steps.do_verify.assert_called_once()
    assert "post: 'Row' (2027-01-05) not posted" in steps.notify.call_args.args[0]


def test_notify_passes_the_text_as_arguments_not_as_script(monkeypatch):
    run = MagicMock(return_value=MagicMock(returncode=0))
    monkeypatch.setattr(unattended.shutil, "which", lambda _: "/usr/bin/osascript")
    monkeypatch.setattr(unattended.subprocess, "run", run)
    unattended.notify('block "A" failed')
    assert run.call_args.args[0][-1] == 'block "A" failed'

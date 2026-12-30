"""Unit tests for CLI argument parsing."""

import sys
from datetime import date
from unittest.mock import patch

import pytest

from strivee_btwb.capture import DeviceError
from strivee_btwb.cli import _build_parser, main
from strivee_btwb.pipeline import parse_days

# ── parse_days ────────────────────────────────────────────────────────────────


def test_parse_days_none_returns_mon_to_sat():
    result = parse_days(None)
    assert result == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


def test_parse_days_single():
    assert parse_days("Mon") == ["Mon"]


def test_parse_days_comma_separated():
    assert parse_days("Mon,Wed,Fri") == ["Mon", "Wed", "Fri"]


def test_parse_days_strips_whitespace():
    assert parse_days("Mon, Tue , Wed") == ["Mon", "Tue", "Wed"]


# ── _build_parser ─────────────────────────────────────────────────────────────


def test_parser_has_all_subcommands():
    parser = _build_parser()
    # Parse each command — no error means the subcommand exists
    for cmd in ("capture", "analyse", "preview", "post", "run"):
        args = parser.parse_args([cmd])
        assert args.command == cmd


def test_parser_capture_no_scrcpy_flag():
    args = _build_parser().parse_args(["capture", "--no-scrcpy"])
    assert args.no_scrcpy is True


def test_parser_post_yes_flag():
    args = _build_parser().parse_args(["post", "--yes"])
    assert args.yes is True


def test_parser_post_headless_flag():
    args = _build_parser().parse_args(["post", "--headless"])
    assert args.headless is True


def test_parser_post_days_flag():
    args = _build_parser().parse_args(["post", "--days", "Mon,Tue"])
    assert args.days == "Mon,Tue"


def test_parser_debug_flag():
    args = _build_parser().parse_args(["--debug", "capture"])
    assert args.debug is True


def test_parser_delete_flags():
    args = _build_parser().parse_args(
        ["delete", "--days", "Mon,Tue", "--week", "2026-06-08", "--yes", "--headless", "--dry-run"]
    )
    assert args.days == "Mon,Tue"
    assert args.yes is True
    assert args.headless is True
    assert args.dry_run is True


def test_parser_delete_only_is_repeatable():
    args = _build_parser().parse_args(
        ["delete", "--only", "EMF 60 - Weighted pull-up", "--only", "EMF 60 - Back Squat"]
    )
    assert args.only == ["EMF 60 - Weighted pull-up", "EMF 60 - Back Squat"]


def test_parser_requires_subcommand():
    with pytest.raises(SystemExit):
        _build_parser().parse_args([])


# ── main() dispatch ───────────────────────────────────────────────────────────


def _run_main(argv: list[str]) -> None:
    with (
        patch.object(sys, "argv", ["strivee-btwb", *argv]),
        patch("strivee_btwb.cli.log") as mock_log,
    ):
        mock_log.setup.return_value = None
        main()


def test_main_capture_calls_do_capture(monkeypatch):
    with patch("strivee_btwb.cli.do_capture") as mock:
        _run_main(["capture"])
        mock.assert_called_once()


def test_main_analyse_calls_do_analyse(monkeypatch):
    with patch("strivee_btwb.cli.do_analyse") as mock:
        _run_main(["analyse"])
        mock.assert_called_once()


def test_main_preview_calls_do_preview(monkeypatch):
    with patch("strivee_btwb.cli.do_preview") as mock:
        _run_main(["preview"])
        mock.assert_called_once()


def test_main_post_calls_do_post(monkeypatch):
    with patch("strivee_btwb.cli.do_post") as mock:
        _run_main(["post", "--yes"])
        mock.assert_called_once()
        args = mock.call_args[0]
        assert args[1] is True  # yes=True


def test_main_delete_calls_do_delete(monkeypatch):
    with patch("strivee_btwb.cli.do_delete") as mock:
        _run_main(["delete", "--yes", "--dry-run"])
        mock.assert_called_once()
        args = mock.call_args[0]
        assert args[1] is True  # yes=True
        assert args[4] is True  # dry_run=True


def test_main_run_calls_all_steps(monkeypatch):
    with (
        patch("strivee_btwb.cli.do_capture") as mc,
        patch("strivee_btwb.cli.do_analyse") as ma,
        patch("strivee_btwb.cli.do_preview", return_value=[]) as mp,
        patch("strivee_btwb.cli.do_post") as mpost,
        patch("strivee_btwb.cli.do_verify") as mv,
    ):
        _run_main(["run", "--yes"])
        mc.assert_called_once()
        ma.assert_called_once()
        mp.assert_called_once()
        mpost.assert_called_once()
        mv.assert_called_once()  # the week ends on the posted-vs-stored check


def test_main_run_stops_before_posting_an_unconfirmed_movement(monkeypatch):
    """Unless told otherwise: post would skip the block BTWB has no movement for."""
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    with (
        patch("strivee_btwb.cli.do_capture"),
        patch("strivee_btwb.cli.do_analyse"),
        patch("strivee_btwb.cli.do_preview", return_value=["Hang Pause Clean"]),
        patch("strivee_btwb.cli.do_post") as mpost,
        patch("strivee_btwb.cli.do_verify") as mv,
    ):
        _run_main(["run", "--yes"])
        mpost.assert_not_called()
        mv.assert_not_called()


def test_main_capture_no_scrcpy_flag(monkeypatch):
    with patch("strivee_btwb.cli.do_capture") as mock:
        _run_main(["capture", "--no-scrcpy"])
        args = mock.call_args[0]
        assert args[1] is True  # no_scrcpy=True


def test_main_post_headless_flag(monkeypatch):
    with patch("strivee_btwb.cli.do_post") as mock:
        _run_main(["post", "--headless"])
        args = mock.call_args[0]
        assert args[2] is True  # headless=True


def test_main_days_flag_passed_through(monkeypatch):
    with patch("strivee_btwb.cli.do_capture") as mock:
        _run_main(["capture", "--days", "Mon,Tue"])
        args = mock.call_args[0]
        assert args[0] == ["Mon", "Tue"]


def test_main_run_dry_run_stops_after_preview():
    with (
        patch("strivee_btwb.cli.do_capture"),
        patch("strivee_btwb.cli.do_analyse"),
        patch("strivee_btwb.cli.do_preview", return_value=["Hang Pause Clean"]) as mp,
        patch("strivee_btwb.cli.do_post") as mpost,
    ):
        _run_main(["run", "--yes", "--dry-run"])
        mp.assert_called_once()
        mpost.assert_not_called()


def test_main_run_non_interactive_exits_with_the_outcome():
    with (
        patch("strivee_btwb.cli.run_unattended", return_value=1) as mock,
        pytest.raises(SystemExit) as exit_info,
    ):
        _run_main(["run", "--non-interactive", "--week", "2027-01-06", "--dry-run"])
    assert exit_info.value.code == 1
    assert mock.call_args.args[1:] == (date(2027, 1, 4), True)


def test_main_adb_wifi_reports_failure_with_its_exit_code():
    with (
        patch("strivee_btwb.cli.connect_wifi", side_effect=DeviceError("no phone")),
        pytest.raises(SystemExit) as exit_info,
    ):
        _run_main(["adb-wifi"])
    assert exit_info.value.code == 1


# ── garmin ────────────────────────────────────────────────────────────────────


def test_parser_has_the_garmin_commands():
    parser = _build_parser()
    for cmd in ("garmin", "garmin-login"):
        assert parser.parse_args([cmd]).command == cmd


def test_garmin_defaults_to_showing_a_week_without_writing():
    args = _build_parser().parse_args(["garmin"])
    assert args.days_back == 7
    assert args.post is False


def test_garmin_flags_reach_the_step():
    with patch("strivee_btwb.cli.do_garmin") as do_garmin:
        with patch.object(sys, "argv", ["strivee-btwb", "garmin", "--post", "--min-bike-km", "5"]):
            main()
    assert do_garmin.call_args.args[2] == 5.0
    assert do_garmin.call_args.args[3] is True

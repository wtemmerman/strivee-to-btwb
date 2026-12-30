"""Unit tests for the weekly schedule: when a run is due, and the agent launchd gets."""

from datetime import date, datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from strivee_btwb import schedule

MTL = schedule.TIMEZONE
PARIS = ZoneInfo("Europe/Paris")
SUNDAY_18H = datetime(2027, 1, 3, 18, 0, tzinfo=MTL)


@pytest.fixture
def run(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule.config, "LOGS_DIR", tmp_path / "logs")
    monkeypatch.setattr(schedule.log, "add_run_file", MagicMock())
    monkeypatch.setattr(schedule, "notify", MagicMock())
    mock = MagicMock(return_value=0)
    monkeypatch.setattr(schedule, "run_unattended", mock)
    schedule._mark_handled(datetime(2026, 12, 27, 18, tzinfo=MTL))
    return mock


@pytest.mark.parametrize(
    ("now", "due"),
    [
        (SUNDAY_18H, date(2027, 1, 3)),
        (datetime(2027, 1, 3, 17, 59, tzinfo=MTL), date(2026, 12, 27)),
        (datetime(2027, 1, 6, 9, 0, tzinfo=MTL), date(2027, 1, 3)),
        # Midnight Monday in Paris is 18:00 Sunday in Montréal.
        (datetime(2027, 1, 4, 0, 0, tzinfo=PARIS), date(2027, 1, 3)),
        (datetime(2027, 1, 3, 18, 0, tzinfo=PARIS), date(2026, 12, 27)),
        # The two change clocks on different dates: 23:00 in Paris that week.
        (datetime(2027, 3, 14, 23, 0, tzinfo=PARIS), date(2027, 3, 14)),
    ],
)
def test_last_due_follows_montreal_wherever_the_mac_is(now, due):
    result = schedule.last_due(now)
    assert result.date() == due
    assert result.hour == 18


def test_upcoming_week_is_the_next_monday():
    assert schedule.upcoming_week(SUNDAY_18H) == date(2027, 1, 4)
    assert schedule.upcoming_week(datetime(2027, 1, 4, 9, tzinfo=MTL)) == date(2027, 1, 11)


def test_the_due_run_happens_once_for_the_coming_week(run):
    assert schedule.run_if_due(SUNDAY_18H) == 0
    assert schedule.run_if_due(SUNDAY_18H.replace(hour=19)) == 0
    run.assert_called_once()
    assert run.call_args.args[1:] == (date(2027, 1, 4), False)


def test_nothing_runs_before_it_is_due(run):
    assert schedule.run_if_due(datetime(2027, 1, 2, 12, tzinfo=MTL)) == 0
    run.assert_not_called()


def test_a_failed_run_is_not_retried_every_hour(run):
    run.return_value = 1
    assert schedule.run_if_due(SUNDAY_18H) == 1
    assert schedule.run_if_due(SUNDAY_18H.replace(hour=19)) == 0
    run.assert_called_once()


def test_a_mac_woken_the_same_evening_catches_up(run):
    schedule.run_if_due(SUNDAY_18H.replace(hour=21, minute=17))
    run.assert_called_once()


def test_a_mac_woken_on_monday_reports_the_miss_instead_of_running(run):
    assert schedule.run_if_due(datetime(2027, 1, 4, 8, tzinfo=MTL)) == 1
    run.assert_not_called()
    assert "missed" in schedule.notify.call_args.args[0]


def test_install_loads_an_hourly_agent_and_waits_for_the_next_sunday(run, monkeypatch, tmp_path):
    loaded = {}
    monkeypatch.setattr(schedule.shutil, "which", lambda _: "/opt/homebrew/bin/adb")
    monkeypatch.setattr(schedule, "_load", lambda path, agent: loaded.update(agent))
    monkeypatch.setattr(schedule, "_agent_path", lambda: tmp_path / "agent.plist")

    now = datetime(2027, 1, 3, 20, tzinfo=MTL)
    schedule.install(now, dry_run=True)

    assert loaded["StartCalendarInterval"] == {"Minute": 0}
    assert loaded["ProgramArguments"][-2:] == ["scheduled", "--dry-run"]
    assert loaded["EnvironmentVariables"]["PATH"].startswith("/opt/homebrew/bin:")
    schedule.run_if_due(now)
    run.assert_not_called()

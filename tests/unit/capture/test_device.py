"""Unit tests for finding the phone and checking its screen — adb itself is faked."""

import subprocess

import pytest

from strivee_btwb.capture import device
from strivee_btwb.capture.device import (
    DeviceError,
    connect_device,
    connect_wifi,
    ensure_unlocked,
    list_devices,
)

USB = "0B241FDD4003UN"
WIFI = "192.168.1.42:5555"


class FakeAdb:
    """adb as seen from the command line: a device list that `connect` can extend."""

    def __init__(self) -> None:
        self.devices: dict[str, str] = {}
        self.reachable: dict[str, str] = {}  # address -> state once connected
        self.phones: dict[str, str] = {}  # serial -> ro.serialno
        self.mdns = ""
        self.server_blocked = False
        self.awake = True
        self.wakes = True
        self.showing = False
        self.secure = True
        self.calls: list[list[str]] = []

    def __call__(self, cmd, serial=None, timeout=15):
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, self._answer(cmd, serial).encode(), b"")

    def _answer(self, cmd: list[str], serial: str | None) -> str:  # noqa: PLR0911, PLR0912
        match cmd:
            case ["devices"]:
                rows = [f"{s}\t{state}" for s, state in self.devices.items()]
                return "\n".join(["List of devices attached", *rows, ""])
            case ["kill-server"]:
                self.server_blocked = False
            case ["connect", address]:
                if self.server_blocked:
                    return f"failed to connect to '{address}': No route to host"
                if address not in self.reachable:
                    return f"failed to connect to '{address}': Connection refused"
                self.devices[address] = self.reachable[address]
                if self.reachable[address] == "unauthorized":
                    return f"failed to authenticate to {address}"
                return f"connected to {address}"
            case ["disconnect", address]:
                self.devices.pop(address, None)
            case ["mdns", "services"]:
                return self.mdns
            case ["shell", "getprop", "ro.serialno"]:
                return self.phones.get(serial or "", USB) + "\n"
            case ["shell", "dumpsys", "power"]:
                return f"  mWakefulness={'Awake' if self.awake else 'Asleep'}\n"
            case ["shell", "input", "keyevent", "KEYCODE_WAKEUP"]:
                self.awake = self.wakes
            case ["shell", "dumpsys", "window", "policy"]:
                return (
                    "    KeyguardServiceDelegate\n"
                    f"      showing={str(self.showing).lower()}\n"
                    f"      showingAndNotOccluded={str(self.showing).lower()}\n"
                    f"      secure={str(self.secure).lower()}\n"
                )
            case ["shell", "wm", "dismiss-keyguard"]:
                self.showing = False
        return ""

    def ran(self, *cmd: str) -> bool:
        return list(cmd) in self.calls


@pytest.fixture
def adb(monkeypatch):
    fake = FakeAdb()
    monkeypatch.setattr(device, "_adb", fake)
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setattr(device.config, "ANDROID_SERIAL", None)
    monkeypatch.setattr(device.config, "ADB_WIFI_HOST", "192.168.1.42")
    monkeypatch.setattr(device.config, "ADB_WIFI_PORT", 5555)
    return fake


# ── Connection ────────────────────────────────────────────────────────────────


def test_list_devices_skips_the_header_and_daemon_lines(monkeypatch):
    out = f"* daemon started successfully\nList of devices attached\n{USB}\tunauthorized\n\n"
    monkeypatch.setattr(
        device, "_adb", lambda *_a: subprocess.CompletedProcess([], 0, out.encode(), b"")
    )
    assert list_devices() == {USB: "unauthorized"}


def test_a_phone_on_usb_is_used_without_trying_wifi(adb):
    adb.devices = {USB: "device"}
    assert connect_device() == USB
    assert not adb.ran("connect", WIFI)


def test_no_device_listed_falls_back_to_wifi(adb):
    adb.reachable = {WIFI: "device"}
    assert connect_device() == WIFI


def test_a_pinned_usb_serial_accepts_the_same_phone_over_wifi(adb, monkeypatch):
    monkeypatch.setattr(device.config, "ANDROID_SERIAL", USB)
    adb.reachable = {WIFI: "device"}
    assert connect_device() == WIFI


def test_a_pinned_serial_refuses_another_phone_at_that_address(adb, monkeypatch):
    monkeypatch.setattr(device.config, "ANDROID_SERIAL", USB)
    adb.reachable = {WIFI: "device"}
    adb.phones = {WIFI: "SOMEONE-ELSE"}
    with pytest.raises(DeviceError, match=f"Phone {USB} not connected"):
        connect_device()


def test_one_phone_listed_twice_prefers_usb(adb):
    adb.devices = {WIFI: "device", USB: "device"}
    assert connect_device() == USB


def test_two_different_devices_need_android_serial(adb):
    adb.devices = {USB: "device", "emulator-5554": "device"}
    adb.phones = {"emulator-5554": "EMULATOR"}
    with pytest.raises(DeviceError, match="ANDROID_SERIAL"):
        connect_device()


def test_an_offline_entry_is_dropped_before_reconnecting(adb):
    adb.devices = {WIFI: "offline"}
    adb.reachable = {WIFI: "device"}
    assert connect_device() == WIFI
    assert adb.calls.index(["disconnect", WIFI]) < adb.calls.index(["connect", WIFI])


def test_a_changed_port_is_found_through_mdns(adb):
    adb.reachable = {"192.168.1.42:41233": "device"}
    adb.mdns = (
        "List of discovered mdns services\n"
        "adb-OTHER-x\t_adb-tls-connect._tcp\t192.168.1.99:40000\n"
        f"adb-{USB}-abc\t_adb-tls-connect._tcp\t192.168.1.42:41233\n"
    )
    assert connect_wifi() == "192.168.1.42:41233"


def test_a_phone_that_refuses_the_connection_is_reported(adb):
    with pytest.raises(DeviceError, match="No phone answers at 192.168.1.42:5555"):
        connect_device()


def test_an_unauthorized_phone_is_not_used(adb):
    adb.reachable = {WIFI: "unauthorized"}
    with pytest.raises(DeviceError, match="has not accepted this computer"):
        connect_wifi()


def test_an_adb_server_without_network_access_is_restarted(adb):
    adb.server_blocked = True
    adb.reachable = {WIFI: "device"}
    assert connect_wifi() == WIFI


def test_without_a_wifi_host_nothing_is_tried(adb, monkeypatch):
    monkeypatch.setattr(device.config, "ADB_WIFI_HOST", "")
    with pytest.raises(DeviceError, match="adb lists: none"):
        connect_device()
    assert not any(cmd[0] == "connect" for cmd in adb.calls)


def test_an_unreachable_phone_that_hangs_adb_is_a_device_error(adb, monkeypatch):
    def hang(cmd, serial=None, timeout=15):
        if cmd[0] == "connect":
            raise subprocess.TimeoutExpired(cmd, timeout)
        return adb(cmd, serial)

    monkeypatch.setattr(device, "_adb", hang)
    with pytest.raises(DeviceError, match="No phone answers"):
        connect_wifi()


def test_missing_adb_is_named(monkeypatch):
    def missing(*_a):
        raise FileNotFoundError("adb")

    monkeypatch.setattr(device, "_adb", missing)
    with pytest.raises(DeviceError, match="android-platform-tools"):
        list_devices()


# ── Screen ────────────────────────────────────────────────────────────────────


def test_an_unlocked_awake_phone_is_left_alone(adb):
    ensure_unlocked(USB)
    assert not any("KEYCODE_WAKEUP" in cmd or "dismiss-keyguard" in cmd for cmd in adb.calls)


def test_a_dark_screen_is_woken(adb):
    adb.awake = False
    ensure_unlocked(USB)
    assert adb.awake


def test_a_screen_that_stays_dark_is_reported(adb):
    adb.awake = adb.wakes = False
    with pytest.raises(DeviceError, match="does not turn on"):
        ensure_unlocked(USB)


def test_a_code_locked_phone_stops_without_touching_the_lock(adb):
    adb.awake, adb.showing = False, True
    with pytest.raises(DeviceError, match="locked"):
        ensure_unlocked(USB)
    sent = [cmd for cmd in adb.calls if cmd[:2] in (["shell", "input"], ["shell", "wm"])]
    assert sent == [["shell", "input", "keyevent", "KEYCODE_WAKEUP"]]


def test_a_swipe_lock_screen_is_dismissed(adb):
    adb.showing, adb.secure = True, False
    ensure_unlocked(USB)
    assert not adb.showing


def test_an_unreadable_lock_state_stops(adb, monkeypatch):
    monkeypatch.setattr(device, "_is_awake", lambda _s: True)
    monkeypatch.setattr(device, "_output", lambda *_a: "")
    with pytest.raises(DeviceError, match="Cannot tell"):
        ensure_unlocked(USB)

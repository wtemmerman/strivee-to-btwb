"""Finding the phone (USB or ADB over Wi-Fi) and checking its screen can be read."""

import logging
import re
import subprocess
import time

from ..core import config
from .adb import _adb, _retry_until

logger = logging.getLogger("device")


class DeviceError(RuntimeError):
    """No phone to capture from, or one whose screen cannot be read as it stands."""


def _output(cmd: list[str], serial: str | None = None) -> str:
    """The command's stdout, "" when adb gave up on an unreachable phone."""
    try:
        return _adb(cmd, serial).stdout.decode(errors="replace")
    except subprocess.TimeoutExpired:
        logger.warning("adb %s timed out", cmd[0])
        return ""
    except FileNotFoundError:
        raise DeviceError(
            "adb is not on PATH — install it: brew install android-platform-tools"
        ) from None


# ── Connection ────────────────────────────────────────────────────────────────


def list_devices() -> dict[str, str]:
    """{serial: state} as `adb devices` reports it; only state "device" is usable."""
    rows = (line.split("\t") for line in _output(["devices"]).splitlines())
    return {row[0].strip(): row[1].strip() for row in rows if len(row) == 2}


def _connect(address: str) -> bool:
    if list_devices().get(address) == "device":
        return True
    # A phone that slept or changed network stays listed as "offline", and
    # `adb connect` then answers "already connected" without reconnecting.
    _output(["disconnect", address])
    logger.info("Connecting to %s…", address)
    answer = _output(["connect", address]).strip()
    if "No route to host" in answer:
        # macOS grants local network access to whatever started the adb server, so one
        # left by another app can be blocked where a server of our own is not.
        logger.info("adb has no access to the network — restarting its server")
        _output(["kill-server"])
        answer = _output(["connect", address]).strip()
    # `adb connect` exits 0 on failure; only the device list says whether it worked.
    if "connected to" not in answer and "failed to authenticate" not in answer:
        logger.warning("adb connect: %s", answer or "no answer")
        return False
    state = _retry_until(
        lambda: list_devices().get(address),
        lambda s: s == "device",
        delay_s=1.0,
        what=f"{address} not ready",
    )
    if state == "unauthorized":
        raise DeviceError(
            f"{address} has not accepted this computer — on the phone, tick 'Always allow' "
            "and accept the debugging prompt, then run again"
        )
    return state == "device"


def _discover(host: str) -> str | None:
    """The ip:port a paired phone currently announces for wireless debugging.

    Android 11+ picks a new port every time wireless debugging is switched on, so
    the one in .env goes stale; the phone advertises the live one over mDNS.
    """
    for line in _output(["mdns", "services"]).splitlines():
        if "_adb-tls-connect" in line and (m := re.search(rf"{re.escape(host)}:\d+", line)):
            return m.group()
    return None


def connect_wifi() -> str:
    """Connect to the phone at ADB_WIFI_HOST and return its ip:port serial."""
    host = config.ADB_WIFI_HOST
    if not host:
        raise DeviceError("ADB_WIFI_HOST is not set in .env — the phone's Wi-Fi IP address")
    address = f"{host}:{config.ADB_WIFI_PORT}"
    if _connect(address):
        return address
    announced = _discover(host)
    if announced and announced != address and _connect(announced):
        return announced
    raise DeviceError(
        f"No phone answers at {address} — check it is on this Wi-Fi with wireless debugging on "
        "(after a phone restart: switch it on again, or redo `adb tcpip` over USB)"
    )


def _is_network(serial: str) -> bool:
    return ":" in serial or "_adb-tls-connect" in serial


def _pick(serials: list[str]) -> str | None:
    """The serial to capture from, None when the phone is not among *serials*."""
    wanted = config.ANDROID_SERIAL
    if wanted in serials:
        return wanted
    if not serials:
        return None
    # Over Wi-Fi a phone is listed by address, so its own serial has to be asked for:
    # it matches a USB serial pinned in .env, and spots one phone listed twice.
    phones = {s: _output(["shell", "getprop", "ro.serialno"], s).strip() for s in serials}
    if wanted:
        return next((s for s, phone in phones.items() if phone == wanted), None)
    if len(serials) > 1 and len(set(phones.values())) > 1:
        raise DeviceError(
            f"Several devices connected ({', '.join(serials)}) — set ANDROID_SERIAL in .env"
        )
    return min(serials, key=_is_network)


def connect_device() -> str:
    """The serial of the phone to capture from, connecting over Wi-Fi if none is listed."""

    def pick() -> str | None:
        return _pick([s for s, state in list_devices().items() if state == "device"])

    serial = pick()
    if serial is None and config.ADB_WIFI_HOST:
        logger.info("Phone not listed by adb — trying Wi-Fi")
        connect_wifi()
        serial = pick()
    if serial is None:
        listed = ", ".join(f"{s} ({state})" for s, state in list_devices().items()) or "none"
        wanted = f" {config.ANDROID_SERIAL}" if config.ANDROID_SERIAL else ""
        raise DeviceError(
            f"Phone{wanted} not connected (adb lists: {listed}) — plug it in over USB, "
            "or set ADB_WIFI_HOST in .env"
        )
    logger.info("Using device %s", serial)
    return serial


# ── Screen ────────────────────────────────────────────────────────────────────


def _is_awake(serial: str) -> bool:
    return "mWakefulness=Awake" in _output(["shell", "dumpsys", "power"], serial)


def _keyguard(serial: str) -> tuple[bool, bool]:
    """(lock screen showing, protected by a code)."""
    policy = _output(["shell", "dumpsys", "window", "policy"], serial)
    delegate = policy.partition("KeyguardServiceDelegate")[2]
    showing = re.search(r"\bshowing=(true|false)", delegate)
    secure = re.search(r"\bsecure=(true|false)", delegate)
    if showing and secure:
        return showing[1] == "true", secure[1] == "true"
    raise DeviceError("Cannot tell whether the phone is locked (unexpected dumpsys output)")


def ensure_unlocked(serial: str) -> None:
    """Wake the screen, and refuse to go on behind a code-protected lock screen."""
    if not _is_awake(serial):
        logger.info("Screen is off — waking it")
        _output(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], serial)
        if not _retry_until(lambda: _is_awake(serial), bool, what="screen still off"):
            raise DeviceError("The phone's screen does not turn on")
        time.sleep(1.0)  # the lock screen is drawn a moment after the wake-up

    showing, secure = _keyguard(serial)
    if not showing:
        return
    if secure:
        raise DeviceError("The phone is locked — unlock it, then run again")
    _output(["shell", "wm", "dismiss-keyguard"], serial)
    if not _retry_until(
        lambda: not _keyguard(serial)[0], bool, what="swipe lock screen still showing"
    ):
        raise DeviceError("The phone's lock screen did not close — unlock it, then run again")


def ready_device() -> str:
    """Connect to the phone and make sure its screen can be read; return its serial."""
    serial = connect_device()
    ensure_unlocked(serial)
    return serial

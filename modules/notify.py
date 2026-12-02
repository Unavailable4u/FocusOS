"""
modules/notify.py
-----------------
Desktop notifications and the end-of-sprint chime, in one place.

Before, the Pomodoro timer and the Tasks page each held their own copy of a
Windows-only ``win10toast`` call that ignored the "Desktop notifications" and
"Sound alerts" switches in Settings. Now both go through ``notify()``:

* it reads the two switches every time (so a change applies immediately);
* Windows uses ``win10toast`` when installed; macOS uses ``osascript``;
  Linux uses ``notify-send`` when it is on the PATH. Anything missing is a
  quiet no-op, and a failure is logged, never raised;
* the chime is ``winsound`` on Windows, ``afplay`` on macOS, and
  ``paplay``/``canberra-gtk-play`` on Linux when present.

The platform calls are separate small functions so tests can replace them.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys

import data_manager as dm

log = logging.getLogger("focusos")

_toaster = None
if os.name == "nt":
    try:
        from win10toast import ToastNotifier
        _toaster = ToastNotifier()
    except ImportError:
        _toaster = None


def _quote_applescript(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _spawn(args: list[str]) -> None:
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def _show_toast(title: str, message: str, duration: int) -> bool:
    """Show one native notification. True if a notifier handled it."""
    if sys.platform == "win32":
        if _toaster is None:
            return False
        _toaster.show_toast(title, message, duration=duration, threaded=True)
        return True
    if sys.platform == "darwin":
        _spawn(["osascript", "-e",
                f'display notification "{_quote_applescript(message)}" '
                f'with title "{_quote_applescript(title)}"'])
        return True
    tool = shutil.which("notify-send")
    if tool is None:
        return False
    _spawn([tool, "--app-name=FocusOS", f"--expire-time={duration * 1000}", title, message])
    return True


def _play_chime() -> bool:
    """Play a short system sound. True if something was started."""
    if sys.platform == "win32":
        import winsound
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
        return True
    if sys.platform == "darwin":
        _spawn(["afplay", "/System/Library/Sounds/Glass.aiff"])
        return True
    for tool, args in (("canberra-gtk-play", ["-i", "complete"]),
                       ("paplay", ["/usr/share/sounds/freedesktop/stereo/complete.oga"])):
        path = shutil.which(tool)
        if path:
            _spawn([path, *args])
            return True
    return False


def desktop_enabled() -> bool:
    return bool(dm.get_settings().get("notify_desktop", True))


def sound_enabled() -> bool:
    return bool(dm.get_settings().get("notify_sound", True))


def notify(title: str, message: str, *, duration: int = 5, sound: bool = False) -> None:
    """
    Show a desktop notification if "Desktop notifications" is on, and play the
    chime if *sound* is True and "Sound alerts" is on. Never raises.
    """
    try:
        if desktop_enabled():
            _show_toast(title, message, duration)
    except Exception:  # noqa: BLE001 - a notification must never break the app
        log.warning("Could not show the notification", exc_info=True)
    if sound:
        chime()


def chime() -> None:
    """Play the chime if "Sound alerts" is on. Never raises."""
    try:
        if sound_enabled():
            _play_chime()
    except Exception:  # noqa: BLE001
        log.warning("Could not play the chime", exc_info=True)

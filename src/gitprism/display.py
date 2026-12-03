"""Graphical environment checks that do not depend on Qt.

Qt aborts the process (SIGABRT) when no platform plugin initializes, so the
display connection is tested before importing PySide6.
"""

from __future__ import annotations

import socket
from collections.abc import Mapping
from ctypes.util import find_library
from pathlib import Path

PROBE_TIMEOUT_S = 1.0
X11_SOCKET_DIR = Path("/tmp/.X11-unix")  # noqa: S108 - fixed path of the X11 protocol


def _unix_socket_accepts(path: Path) -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(PROBE_TIMEOUT_S)
            sock.connect(str(path))
    except OSError:
        return False
    return True


def x11_reachable(display: str) -> bool:
    """Probe the local X server socket. Remote displays (host:N) are accepted untested."""
    host, sep, rest = display.rpartition(":")
    if not sep or not rest:
        return False
    number = rest.split(".", 1)[0]
    if not number.isdigit():
        return False
    if host and host != "unix":
        return True
    return _unix_socket_accepts(X11_SOCKET_DIR / f"X{number}")


def wayland_reachable(env: Mapping[str, str]) -> bool:
    """Probe the Wayland compositor socket."""
    name = env.get("WAYLAND_DISPLAY", "")
    if not name:
        return False
    path = Path(name)
    if not path.is_absolute():
        runtime = env.get("XDG_RUNTIME_DIR", "")
        if not runtime:
            return False
        path = Path(runtime) / name
    return _unix_socket_accepts(path)


def display_connectable(env: Mapping[str, str], platform: str) -> bool:
    """Whether a display server is accepting connections (always true outside Linux)."""
    if not platform.startswith(("linux", "freebsd", "openbsd", "netbsd")):
        return True
    if env.get("QT_QPA_PLATFORM"):
        return True
    return wayland_reachable(env) or x11_reachable(env.get("DISPLAY", ""))


def missing_xcb_cursor(env: Mapping[str, str], platform: str) -> bool:
    """True if X11 is the only option and the libxcb-cursor required by Qt 6.5+ is missing."""
    if not platform.startswith("linux") or env.get("QT_QPA_PLATFORM"):
        return False
    if wayland_reachable(env):
        return False
    return find_library("xcb-cursor") is None

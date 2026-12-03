from __future__ import annotations

import socket
from pathlib import Path

from gitprism.display import display_connectable, wayland_reachable, x11_reachable


def test_non_linux_always_connectable() -> None:
    assert display_connectable({}, "darwin")
    assert display_connectable({}, "win32")


def test_qt_qpa_platform_skips_probe() -> None:
    assert display_connectable({"QT_QPA_PLATFORM": "offscreen"}, "linux")


def test_unreachable_x11_and_wayland() -> None:
    assert not x11_reachable(":99999")
    assert not x11_reachable("")
    assert not x11_reachable(":abc")
    assert not display_connectable({"DISPLAY": ":99999"}, "linux")
    assert not wayland_reachable({"WAYLAND_DISPLAY": "wl-x", "XDG_RUNTIME_DIR": "/nonexistent"})
    assert not wayland_reachable({"WAYLAND_DISPLAY": "wl-x"})
    assert not wayland_reachable({})


def test_remote_x11_host_is_accepted_without_probe() -> None:
    assert x11_reachable("example.invalid:0")


def test_wayland_socket_reachable(tmp_path: Path) -> None:
    path = tmp_path / "wl-test"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path))
        server.listen(5)
        env = {"WAYLAND_DISPLAY": "wl-test", "XDG_RUNTIME_DIR": str(tmp_path)}
        assert wayland_reachable(env)
        assert display_connectable(env, "linux")
        assert wayland_reachable({"WAYLAND_DISPLAY": str(path)})

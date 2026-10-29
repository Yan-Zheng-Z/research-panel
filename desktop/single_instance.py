"""Single-instance guard: named mutex + loopback port used to signal SHOW."""
import ctypes
import os
import socket
import threading
from collections.abc import Callable
from pathlib import Path

ERROR_ALREADY_EXISTS = 183
_SHOW = b"SHOW"


def _port_file(name: str) -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "ResearchPanel" / f"{name}.port"


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    k.ReleaseMutex.argtypes = [ctypes.c_void_p]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    return k


class Guard:
    def __init__(self, name: str, handle, sock: socket.socket, on_show):
        self._name = name
        self._handle = handle
        self._sock = sock
        self._on_show = on_show
        self._released = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return  # socket closed
            with conn:
                try:
                    conn.settimeout(2)
                    if conn.recv(16).strip() == _SHOW:
                        self._on_show()
                except (OSError, TimeoutError):
                    pass

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            _port_file(self._name).unlink()
        except OSError:
            pass
        k = _kernel32()
        k.ReleaseMutex(self._handle)
        k.CloseHandle(self._handle)


def acquire(name: str = "ResearchPanel", on_show: Callable[[], None] = lambda: None):
    k = _kernel32()
    handle = k.CreateMutexW(None, True, f"Local\\{name}")
    if not handle:
        return None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        k.CloseHandle(handle)
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(4)
    pf = _port_file(name)
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text(str(sock.getsockname()[1]), encoding="ascii")
    return Guard(name, handle, sock, on_show)


def signal_existing(name: str = "ResearchPanel") -> bool:
    try:
        port = int(_port_file(name).read_text(encoding="ascii").strip())
        with socket.create_connection(("127.0.0.1", port), timeout=2) as s:
            s.sendall(_SHOW)
        return True
    except (OSError, ValueError):
        return False

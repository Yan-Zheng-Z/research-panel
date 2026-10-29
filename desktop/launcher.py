"""Desktop launcher: single instance, WebView2 check, backend thread, window, tray."""
import argparse
import ctypes
import logging
import secrets
import socket
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

if __package__ in (None, ""):  # run as `python desktop/launcher.py`
    _root = Path(__file__).resolve().parent.parent
    for _p in (_root, _root / "backend"):
        if str(_p) not in sys.path:
            sys.path.insert(0, str(_p))

import uvicorn

from panel import settings_store, workspaces
from panel.context import AppContext
from panel.main import create_app
from panel.paths import load_data_root

TITLE = "投研面板"
WEBVIEW2_MSG = (
    "缺少 Microsoft Edge WebView2 运行时，请从 "
    "https://go.microsoft.com/fwlink/p/?LinkId=2124703 下载安装后重新打开。"
)
DEV_BACKEND_PORT = 8765
DEV_FRONTEND_URL = "http://localhost:5173"

log = logging.getLogger("panel.launcher")


def web_dir() -> Path:
    """Directory holding the built frontend."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", None) or Path(sys.executable).parent)
        return base / "web"
    return Path(__file__).resolve().parent.parent / "frontend" / "dist"


def parse_args(argv) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="ResearchPanel")
    p.add_argument("--minimized", action="store_true")
    p.add_argument("--dev", action="store_true")
    p.add_argument("--smoke", action="store_true")
    args, _unknown = p.parse_known_args(argv)
    return args


@dataclass
class BackendHandle:
    port: int
    token: str
    _server: uvicorn.Server
    _thread: threading.Thread

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=10)


def start_backend(
    ctx: AppContext, port: int, static_dir: Path | None = None
) -> BackendHandle:
    app = create_app(ctx, static_dir=static_dir)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True, name="uvicorn")
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("后端启动失败")
        time.sleep(0.02)
    bound = server.servers[0].sockets[0].getsockname()[1]
    return BackendHandle(port=bound, token=ctx.token, _server=server, _thread=thread)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _tray_image():
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((4, 4, 60, 60), fill=(37, 99, 235, 255))
    return img


class _Api:
    """Exposed to the page as window.pywebview.api (public methods only)."""

    def __init__(self, webview_mod):
        self._wv = webview_mod
        self._window = None

    def bind(self, window) -> None:
        self._window = window

    def _pick(self, mode, **kw):
        res = self._window.create_file_dialog(
            mode, file_types=("Zip 文件 (*.zip)",), **kw
        )
        if not res:
            return None
        return res if isinstance(res, str) else res[0]

    def pick_save_path(self):
        return self._pick(
            self._wv.FileDialog.SAVE,
            save_filename=f"投研面板备份-{date.today():%Y%m%d}.zip",
        )

    def pick_open_path(self):
        return self._pick(self._wv.FileDialog.OPEN)


def smoke() -> int:
    """Start only the backend on a throw-away data root and probe /api/health."""
    import os
    import tempfile

    import httpx

    keys = ("RESEARCH_PANEL_APPDATA", "LOCALAPPDATA")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        with tempfile.TemporaryDirectory(
            prefix="rp-smoke-", ignore_cleanup_errors=True
        ) as tmp:
            os.environ["RESEARCH_PANEL_APPDATA"] = str(Path(tmp) / "roaming")
            os.environ["LOCALAPPDATA"] = str(Path(tmp) / "local")
            root = load_data_root()
            ws = workspaces.get_current(root)
            token = secrets.token_urlsafe(32)
            ctx = AppContext(data_root=root, workspace_id=ws.id, token=token)
            backend = start_backend(ctx, 0, static_dir=web_dir())
            try:
                r = httpx.get(
                    f"http://127.0.0.1:{backend.port}/api/health",
                    headers={"X-Panel-Token": token},
                    timeout=10,
                )
                if r.status_code != 200:
                    print(f"SMOKE FAIL: /api/health returned {r.status_code}")
                    return 1
                print("SMOKE OK")
                return 0
            finally:
                backend.stop()
                try:
                    if ctx.conn is not None:
                        ctx.conn.close()
                except Exception:
                    pass
    except Exception as e:  # noqa: BLE001
        print(f"SMOKE FAIL: {e!r}")
        return 1
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _ensure_std_streams() -> None:
    """A windowed (console=False) exe has no stdout/stderr; uvicorn's logging needs them."""
    import os

    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def main(argv=None) -> int:
    _ensure_std_streams()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.smoke:
        return smoke()

    from desktop import single_instance, webview2

    state: dict = {"window": None}

    def show_window() -> None:
        w = state["window"]
        if w is None:
            return
        try:
            w.show()
            w.restore()
            w.on_top = True
            w.on_top = False
        except Exception:
            log.exception("show failed")

    guard = single_instance.acquire("ResearchPanel", on_show=show_window)
    if guard is None:
        single_instance.signal_existing("ResearchPanel")
        return 0

    if not webview2.installed():
        ctypes.windll.user32.MessageBoxW(0, WEBVIEW2_MSG, TITLE, 0x10)
        guard.release()
        return 0

    import pystray
    import webview

    root = load_data_root()
    ws = workspaces.get_current(root)
    token = secrets.token_urlsafe(32)
    ctx = AppContext(data_root=root, workspace_id=ws.id, token=token)
    port = DEV_BACKEND_PORT if args.dev else _free_port()
    backend = start_backend(ctx, port, static_dir=None if args.dev else web_dir())

    base = DEV_FRONTEND_URL if args.dev else f"http://127.0.0.1:{backend.port}"
    url = f"{base}/?token={token}"

    quitting = threading.Event()
    api = _Api(webview)
    window = webview.create_window(
        TITLE, url, width=1280, height=820, hidden=args.minimized, js_api=api
    )
    api.bind(window)
    state["window"] = window

    def minimize_to_tray_enabled() -> bool:
        try:
            with ctx.lock:
                return bool(
                    settings_store.get_all(ctx.conn)["startup.minimize_to_tray"]
                )
        except Exception:
            return False

    def on_closing():
        if not quitting.is_set() and minimize_to_tray_enabled():
            window.hide()
            return False
        return True

    window.events.closing += on_closing

    icon_holder: dict = {}

    def do_quit(*_a) -> None:
        quitting.set()
        try:
            icon_holder["icon"].stop()
        except Exception:
            pass
        backend.stop()
        guard.release()
        try:
            window.destroy()
        except Exception:
            pass

    icon = pystray.Icon(
        "ResearchPanel",
        _tray_image(),
        TITLE,
        menu=pystray.Menu(
            pystray.MenuItem("打开", lambda *_: show_window(), default=True),
            pystray.MenuItem("退出", do_quit),
        ),
    )
    icon_holder["icon"] = icon
    icon.run_detached()

    try:
        webview.start()
    finally:
        quitting.set()
        try:
            icon.stop()
        except Exception:
            pass
        backend.stop()
        guard.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())

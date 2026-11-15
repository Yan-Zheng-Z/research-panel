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

from panel import net, settings_store, workspaces
from panel.context import AppContext
from panel.main import create_app
from panel.monitor import alerts
from panel.paths import load_data_root

TITLE = "投研面板"
WEBVIEW2_MSG = (
    "缺少 Microsoft Edge WebView2 运行时，请从 "
    "https://go.microsoft.com/fwlink/p/?LinkId=2124703 下载安装后重新打开。"
)
STARTUP_FAIL_MSG = (
    r"投研面板启动失败：{kind}，详情见日志 %LOCALAPPDATA%\ResearchPanel\logs\app.log"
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

    def _bind(self, window) -> None:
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


def _message_box(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, text, TITLE, 0x10)


def _smoke_report(ok: bool, message: str) -> int:
    """Print the result and persist it next to the exe.

    The packaged build is a windowed exe, so ``print`` has no console; the
    PowerShell wrapper reads ``smoke-result.txt`` to show the reason.
    """
    if getattr(sys, "frozen", False):
        try:
            (Path(sys.executable).parent / "smoke-result.txt").write_text(
                message + "\n", encoding="utf-8"
            )
        except OSError:
            pass
    try:
        print(message)
    except (UnicodeEncodeError, OSError):
        # Windowed builds have no console; a redirected console may not encode Chinese.
        pass
    return 0 if ok else 1


def _smoke_library_models() -> str | None:
    """Check the bundled embedding model and OCR engine; return a failure message or None."""
    try:
        from panel.library import embed

        vec = embed.get_embedder().embed(["向量模型自检"])
        if tuple(vec.shape) != (1, embed.DIM):
            return f"SMOKE FAIL: embed shape {tuple(vec.shape)}"
    except Exception as e:  # noqa: BLE001
        return f"SMOKE FAIL: embed ({type(e).__name__}: {e})"
    try:
        import io

        from PIL import Image, ImageDraw, ImageFont

        from panel.library import ocr

        font_path = "C:/Windows/Fonts/msyh.ttc"
        try:
            font = ImageFont.truetype(font_path, 40)
        except OSError:
            font = ImageFont.load_default(size=40)
        img = Image.new("RGB", (320, 90), "white")
        ImageDraw.Draw(img).text((20, 20), "1309.04", fill="black", font=font)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        text = "".join(ocr.get_engine()(buf.getvalue()))
        if "1309.04" not in text:
            return "SMOKE FAIL: ocr text mismatch"
    except Exception as e:  # noqa: BLE001
        return f"SMOKE FAIL: ocr ({type(e).__name__}: {e})"
    return None


def _smoke_library_files() -> str | None:
    """Render a tiny docx / pdf (fonts, python-docx, fpdf2) and parse them back
    (python-docx, pypdf); return a failure message naming the check, or None."""
    from panel.library import export, parse

    want = "营业收入 120 亿元"
    rendered = {}
    for kind, render, magic in (("docx", export.to_docx, b"PK"), ("pdf", export.to_pdf, b"%PDF")):
        try:
            data = render("资料自检", want, [])
        except Exception as e:  # noqa: BLE001
            return f"SMOKE FAIL: export {kind} ({type(e).__name__}: {e})"
        if not data.startswith(magic):
            return f"SMOKE FAIL: export {kind} (bad header)"
        rendered[kind] = data
    for kind, data in rendered.items():
        try:
            text = "\n".join(b.text for b in parse.parse(kind, data, ocr=lambda _img: []))
        except Exception as e:  # noqa: BLE001
            return f"SMOKE FAIL: parse {kind} ({type(e).__name__}: {e})"
        if "120" not in text:
            return f"SMOKE FAIL: parse {kind} (text mismatch)"
    return None


def smoke() -> int:
    """Start only the backend on a throw-away data root and probe the main APIs."""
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
            _ensure_std_streams()
            if net.ensure_ascii_ca_bundle() is None:
                return _smoke_report(
                    False,
                    "SMOKE FAIL: no ASCII-safe CA bundle"
                    f" (temp={tempfile.gettempdir()},"
                    f" profile={os.environ.get('USERPROFILE')},"
                    f" errors={net.CA_ERRORS})",
                )
            try:
                import akshare  # noqa: F401  (packaged build must bundle it fully)
            except Exception as e:  # noqa: BLE001
                return _smoke_report(False, f"SMOKE FAIL: akshare import ({e!r})")
            failed = _smoke_library_models() or _smoke_library_files()
            if failed:
                return _smoke_report(False, failed)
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
                    return _smoke_report(
                        False, f"SMOKE FAIL: /api/health returned {r.status_code}"
                    )
                r = httpx.get(
                    f"http://127.0.0.1:{backend.port}/api/market/status",
                    headers={"X-Panel-Token": token},
                    timeout=10,
                )
                if r.status_code != 200:
                    return _smoke_report(
                        False, f"SMOKE FAIL: /api/market/status returned {r.status_code}"
                    )
                r = httpx.get(
                    f"http://127.0.0.1:{backend.port}/api/briefings",
                    headers={"X-Panel-Token": token},
                    timeout=10,
                )
                if r.status_code != 200:
                    return _smoke_report(
                        False, f"SMOKE FAIL: /api/briefings returned {r.status_code}"
                    )
                r = httpx.get(
                    f"http://127.0.0.1:{backend.port}/api/templates/briefing",
                    headers={"X-Panel-Token": token},
                    timeout=10,
                )
                if r.status_code != 200:
                    return _smoke_report(
                        False,
                        f"SMOKE FAIL: /api/templates/briefing returned {r.status_code}",
                    )
                r = httpx.get(
                    f"http://127.0.0.1:{backend.port}/api/templates",
                    headers={"X-Panel-Token": token},
                    timeout=10,
                )
                if r.status_code != 200:
                    return _smoke_report(
                        False, f"SMOKE FAIL: /api/templates returned {r.status_code}"
                    )
                try:
                    templates_ok = isinstance(r.json(), list) and len(r.json()) == 3
                except ValueError:
                    templates_ok = False
                if not templates_ok:
                    return _smoke_report(
                        False, "SMOKE FAIL: /api/templates did not return 3 templates"
                    )
                r = httpx.get(
                    f"http://127.0.0.1:{backend.port}/api/dd/subjects",
                    headers={"X-Panel-Token": token},
                    timeout=10,
                )
                if r.status_code != 200:
                    return _smoke_report(
                        False,
                        f"SMOKE FAIL: /api/dd/subjects returned {r.status_code}",
                    )
                try:
                    dd_ok = isinstance(r.json(), list)
                except ValueError:
                    dd_ok = False
                if not dd_ok:
                    return _smoke_report(
                        False,
                        "SMOKE FAIL: /api/dd/subjects returned a non-list body",
                    )
                r = httpx.get(
                    f"http://127.0.0.1:{backend.port}/api/industry-research/industry-stocks?industry=测试",
                    headers={"X-Panel-Token": token},
                    timeout=10,
                )
                if r.status_code != 200:
                    return _smoke_report(
                        False,
                        f"SMOKE FAIL: /api/industry-research/industry-stocks returned {r.status_code}",
                    )
                return _smoke_report(True, "SMOKE OK")
            finally:
                backend.stop()
                try:
                    if ctx.conn is not None:
                        ctx.conn.close()
                except Exception:
                    pass
    except Exception as e:  # noqa: BLE001
        return _smoke_report(False, f"SMOKE FAIL: {e!r}")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class _LogStream:
    """File-like object that forwards writes to a logger (line buffered)."""

    def __init__(self, logger: logging.Logger, level: int):
        self._logger, self._level, self._buf = logger, level, ""

    def write(self, text: str) -> int:
        self._buf += text
        *lines, self._buf = self._buf.split("\n")
        for line in lines:
            if line.strip():
                self._logger.log(self._level, "%s", line)
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def _ensure_std_streams() -> None:
    """A windowed (console=False) exe has no stdout/stderr; uvicorn's logging needs
    them. Send them to %LOCALAPPDATA%/ResearchPanel/logs/app.log (rotating, redacted)."""
    import os
    from logging.handlers import RotatingFileHandler

    from panel import logsafe

    if sys.stdout is not None and sys.stderr is not None:
        return
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    log_dir = Path(local) / "ResearchPanel" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_dir / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level in (logging.NOTSET, logging.WARNING):
        root.setLevel(logging.INFO)
    logsafe.install(root)
    if sys.stdout is None:
        sys.stdout = _LogStream(logging.getLogger("stdout"), logging.INFO)
    if sys.stderr is None:
        sys.stderr = _LogStream(logging.getLogger("stderr"), logging.ERROR)


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.smoke:
        return smoke()
    _ensure_std_streams()
    net.ensure_ascii_ca_bundle()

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
        _message_box(WEBVIEW2_MSG)
        guard.release()
        return 0

    import pystray
    import webview

    try:
        root = load_data_root()
        ws = workspaces.get_current(root)
        token = secrets.token_urlsafe(32)
        ctx = AppContext(data_root=root, workspace_id=ws.id, token=token)
        port = DEV_BACKEND_PORT if args.dev else _free_port()
        backend = start_backend(ctx, port, static_dir=None if args.dev else web_dir())
        from panel.jobs.runner import JobRunner

        job_runner = JobRunner(ctx)
        job_runner.start()
    except Exception as e:  # noqa: BLE001
        log.exception("backend start failed")
        _message_box(STARTUP_FAIL_MSG.format(kind=type(e).__name__))
        guard.release()
        return 1

    base = DEV_FRONTEND_URL if args.dev else f"http://127.0.0.1:{backend.port}"
    url = f"{base}/?token={token}"

    quitting = threading.Event()
    api = _Api(webview)
    window = webview.create_window(
        TITLE, url, width=1280, height=820, hidden=args.minimized, js_api=api
    )
    api._bind(window)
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
        job_runner.stop()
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
    alerts.set_notifier(lambda title, body: icon.notify(body, title))
    icon.run_detached()

    try:
        webview.start()
    finally:
        quitting.set()
        try:
            icon.stop()
        except Exception:
            pass
        job_runner.stop()
        backend.stop()
        guard.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())

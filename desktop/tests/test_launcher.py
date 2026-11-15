import httpx
import pytest

from desktop import launcher
from panel.context import AppContext


def ctx_for(tmp_path):
    return AppContext(data_root=tmp_path / "ws", workspace_id="personal", token="ignored")


def test_backend_thread_serves_health(tmp_path):
    srv = launcher.start_backend(ctx_for(tmp_path), port=0)
    try:
        assert srv.port > 0
        r = httpx.get(
            f"http://127.0.0.1:{srv.port}/api/health",
            headers={"X-Panel-Token": srv.token},
        )
        assert r.status_code == 200
        assert httpx.get(f"http://127.0.0.1:{srv.port}/api/health").status_code == 401
    finally:
        srv.stop()


def test_web_dir_source_run():
    assert launcher.web_dir().name in ("dist", "web")


def test_parse_args():
    a = launcher.parse_args(["--minimized", "--dev"])
    assert a.minimized and a.dev
    assert not launcher.parse_args([]).minimized


def test_smoke_mode_exits_zero(capsys):
    assert launcher.main(["--smoke"]) == 0
    assert "SMOKE OK" in capsys.readouterr().out


def test_missing_std_streams_go_to_log_file(tmp_path, monkeypatch):
    import logging
    import sys

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        launcher._ensure_std_streams()
        assert sys.stdout is not None and sys.stderr is not None
        sys.stderr.write("boom sk-ABCDEFGHIJKLMNOP1234\n")
        for h in root.handlers:
            h.flush()
        log = tmp_path / "ResearchPanel" / "logs" / "app.log"
        text = log.read_text(encoding="utf-8")
        assert "boom" in text and "sk-ABCDEFGHIJKLMNOP1234" not in text
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_api_bind_not_exposed_to_js():
    public = [n for n in dir(launcher._Api) if not n.startswith("_")]
    assert sorted(public) == ["pick_open_path", "pick_save_path"]


def test_backend_start_failure_shows_message_and_releases_guard(tmp_path, monkeypatch, caplog):
    from desktop import single_instance, webview2

    released, boxes = [], []

    class Guard:
        def release(self):
            released.append(True)

    monkeypatch.setattr(single_instance, "acquire", lambda *a, **k: Guard())
    monkeypatch.setattr(webview2, "installed", lambda: True)
    monkeypatch.setattr(launcher, "load_data_root", lambda: tmp_path / "ws")

    def boom(*a, **k):
        raise OSError("port in use")

    monkeypatch.setattr(launcher, "start_backend", boom)
    monkeypatch.setattr(launcher, "_message_box", boxes.append)
    assert launcher.main([]) == 1
    assert released == [True]
    assert len(boxes) == 1 and "投研面板启动失败：OSError" in boxes[0]
    assert r"%LOCALAPPDATA%\ResearchPanel\logs\app.log" in boxes[0]
    assert any(r.exc_info for r in caplog.records if r.name == "panel.launcher")


class _FakeBackend:
    port = 4321

    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


def _patch_smoke_deps(monkeypatch, fake_get):
    handle = _FakeBackend()

    class _Workspace:
        id = "personal"

    monkeypatch.setattr(launcher, "start_backend", lambda *a, **k: handle)
    monkeypatch.setattr(launcher.workspaces, "get_current", lambda root: _Workspace())
    monkeypatch.setattr(launcher.net, "ensure_ascii_ca_bundle", lambda: "ca.pem")
    monkeypatch.setattr(httpx, "get", fake_get)
    return handle


def test_smoke_probes_phase3_endpoints(monkeypatch, capsys):
    seen = []

    def fake_get(url, headers=None, timeout=None):
        seen.append((url, headers, timeout))
        body = [] if url.endswith("/api/dd/subjects") else {}
        if url.endswith("/api/templates"):
            body = [{}, {}, {}]
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    handle = _patch_smoke_deps(monkeypatch, fake_get)
    assert launcher.smoke() == 0
    assert [url.rsplit(":4321", 1)[1] for url, _, _ in seen] == [
        "/api/health",
        "/api/market/status",
        "/api/briefings",
        "/api/templates/briefing",
        "/api/templates",
        "/api/dd/subjects",
        "/api/industry-research/industry-stocks?industry=测试",
    ]
    tokens = {headers.get("X-Panel-Token") for _, headers, _ in seen}
    assert len(tokens) == 1 and next(iter(tokens))
    assert all(timeout == 10 for _, _, timeout in seen)
    assert handle.stopped
    assert "SMOKE OK" in capsys.readouterr().out


@pytest.mark.parametrize(
    "path",
    ["/api/briefings", "/api/templates/briefing", "/api/templates", "/api/dd/subjects",
     "/api/industry-research/industry-stocks"],
)
def test_smoke_fails_when_phase3_probe_fails(monkeypatch, capsys, path):
    def fake_get(url, headers=None, timeout=None):
        status = 500 if url.split("?")[0].endswith(path) else 200
        body = [] if url.endswith("/api/dd/subjects") else {}
        if url.endswith("/api/templates"):
            body = [{}, {}, {}]
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))

    handle = _patch_smoke_deps(monkeypatch, fake_get)
    assert launcher.smoke() == 1
    assert f"SMOKE FAIL: {path} returned 500" in capsys.readouterr().out
    assert handle.stopped


def test_smoke_fails_when_akshare_cannot_import(monkeypatch, capsys):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "akshare" or name.startswith("akshare."):
            raise ImportError("no py_mini_racer")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert launcher.main(["--smoke"]) == 1
    assert "SMOKE FAIL: akshare import" in capsys.readouterr().out


def test_smoke_checks_export_and_parse(monkeypatch, capsys):
    from panel.library import export, parse

    calls = []
    real_parse = parse.parse
    monkeypatch.setattr(parse, "parse", lambda kind, data, **k: calls.append(kind) or real_parse(kind, data, **k))
    assert launcher._smoke_library_files() is None
    assert calls == ["docx", "pdf"]

    def broken(*a, **k):
        raise RuntimeError("no font")

    monkeypatch.setattr(export, "to_pdf", broken)
    assert launcher._smoke_library_files().startswith("SMOKE FAIL: export pdf")
    monkeypatch.undo()
    monkeypatch.setattr(parse, "parse", lambda kind, data, **k: [])
    assert launcher._smoke_library_files().startswith("SMOKE FAIL: parse docx")


def test_smoke_fails_when_library_files_check_fails(monkeypatch, capsys):
    def fake_get(url, headers=None, timeout=None):
        return httpx.Response(200, request=httpx.Request("GET", url))

    handle = _patch_smoke_deps(monkeypatch, fake_get)
    monkeypatch.setattr(launcher, "_smoke_library_models", lambda: None)
    monkeypatch.setattr(launcher, "_smoke_library_files", lambda: "SMOKE FAIL: export docx (x)")
    assert launcher.smoke() == 1
    assert "SMOKE FAIL: export docx" in capsys.readouterr().out

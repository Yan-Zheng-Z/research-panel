import httpx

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

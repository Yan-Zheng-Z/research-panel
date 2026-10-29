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

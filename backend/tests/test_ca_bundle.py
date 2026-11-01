import os

import pytest

from panel import net


def test_ca_bundle_moved_to_ascii_path(tmp_path, monkeypatch):
    monkeypatch.setenv("CURL_CA_BUNDLE", "")
    monkeypatch.setenv("SSL_CERT_FILE", "")
    src = tmp_path / "操作面板" / "cacert.pem"; src.parent.mkdir(); src.write_text("PEM")
    target_dir = tmp_path / "ascii"
    p = net.ensure_ascii_ca_bundle(src=src, candidates=[target_dir])
    assert p == target_dir / "cacert.pem" and p.read_text() == "PEM"
    assert str(p).isascii() and os.environ["CURL_CA_BUNDLE"] == str(p)


def test_ca_bundle_ascii_source_used_in_place(tmp_path, monkeypatch):
    monkeypatch.setenv("CURL_CA_BUNDLE", "")
    monkeypatch.setenv("SSL_CERT_FILE", "")
    src = tmp_path / "cacert.pem"; src.write_text("PEM")
    assert net.ensure_ascii_ca_bundle(src=src, candidates=[]) == src


def test_ca_bundle_no_ascii_candidate_returns_none(tmp_path):
    src = tmp_path / "操作面板" / "c.pem"; src.parent.mkdir(); src.write_text("PEM")
    assert net.ensure_ascii_ca_bundle(src=src, candidates=[tmp_path / "中文"]) is None
    assert net.CA_ERRORS and "non-ascii" in net.CA_ERRORS[0]


def test_default_candidates_include_user_temp(monkeypatch, tmp_path):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("ProgramData", str(tmp_path / "pd"))
    monkeypatch.setenv("PUBLIC", str(tmp_path / "pub"))
    monkeypatch.setattr(net.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    candidates = net._default_ca_candidates()
    assert tmp_path / "AppData" / "Local" / "Temp" / "ResearchPanel" in candidates


def test_windows_short_path_is_ascii(tmp_path):
    src = tmp_path / "操作面板" / "c.pem"
    src.parent.mkdir()
    src.write_text("PEM")
    short = net._windows_short_path(src)
    if short is None:
        pytest.skip("Windows 8.3 short names are disabled on this volume")
    assert str(short).isascii()
    assert short.read_text() == "PEM"

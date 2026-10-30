import os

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

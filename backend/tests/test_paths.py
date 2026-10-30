from panel import paths


def test_bootstrap_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("RESEARCH_PANEL_APPDATA", str(tmp_path / "ap"))
    assert paths.bootstrap_file() == tmp_path / "ap" / "ResearchPanel" / "bootstrap.json"
    target = tmp_path / "数据 根"
    paths.save_data_root(target)
    assert paths.load_data_root() == target


def test_default_data_root(tmp_path, monkeypatch):
    monkeypatch.setenv("RESEARCH_PANEL_APPDATA", str(tmp_path / "ap"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert paths.load_data_root() == tmp_path / "local" / "ResearchPanel" / "workspaces"

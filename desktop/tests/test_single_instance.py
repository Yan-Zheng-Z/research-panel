import threading

from desktop.single_instance import acquire, signal_existing


def test_second_instance_signals_first(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    shown = threading.Event()
    g = acquire("RP-test", on_show=shown.set)
    assert g is not None
    assert acquire("RP-test", on_show=lambda: None) is None
    assert signal_existing("RP-test") is True and shown.wait(2)
    g.release()


def test_release_allows_reacquire(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    g = acquire("RP-test2", on_show=lambda: None)
    assert g is not None
    g.release()
    assert signal_existing("RP-test2") is False
    g2 = acquire("RP-test2", on_show=lambda: None)
    assert g2 is not None
    g2.release()

from desktop.webview2 import installed

KEY = r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
KEY64 = KEY.replace("Software", r"SOFTWARE\WOW6432Node", 1)


def test_webview2_detected_via_hkcu(fake_reg):
    fake_reg.set("HKCU", KEY, "pv", "130.0.2849.80")
    assert installed(reg=fake_reg)


def test_webview2_detected_via_hklm(fake_reg):
    fake_reg.set("HKLM", KEY64, "pv", "130.0.2849.80")
    assert installed(reg=fake_reg)


def test_webview2_missing(fake_reg):
    assert not installed(reg=fake_reg)


def test_webview2_zero_version_is_missing(fake_reg):
    fake_reg.set("HKCU", KEY, "pv", "0.0.0.0")
    assert not installed(reg=fake_reg)

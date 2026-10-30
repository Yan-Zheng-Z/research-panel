"""Detect the Microsoft Edge WebView2 runtime via the registry."""
import winreg

_GUID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
_HKLM_PATH = rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{_GUID}"
_HKCU_PATH = rf"Software\Microsoft\EdgeUpdate\Clients\{_GUID}"


def _has_version(reg, hive, path) -> bool:
    try:
        key = reg.OpenKey(hive, path)
    except OSError:
        return False
    try:
        pv, _ = reg.QueryValueEx(key, "pv")
    except OSError:
        return False
    finally:
        reg.CloseKey(key)
    return bool(pv) and str(pv) != "0.0.0.0"


def installed(reg=winreg) -> bool:
    return _has_version(reg, reg.HKEY_LOCAL_MACHINE, _HKLM_PATH) or _has_version(
        reg, reg.HKEY_CURRENT_USER, _HKCU_PATH
    )

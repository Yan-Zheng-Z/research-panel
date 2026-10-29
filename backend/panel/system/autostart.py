try:
    import winreg
except ImportError:  # non-Windows (never packaged there)
    winreg = None

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "ResearchPanel"


def set_enabled(enabled: bool, exe_path: str, reg=winreg) -> None:
    if enabled:
        key = reg.CreateKey(reg.HKEY_CURRENT_USER, RUN_KEY)
        try:
            reg.SetValueEx(key, VALUE_NAME, 0, reg.REG_SZ, f'"{exe_path}" --minimized')
        finally:
            reg.CloseKey(key)
        return
    try:
        key = reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE)
    except FileNotFoundError:
        return
    try:
        reg.DeleteValue(key, VALUE_NAME)
    except FileNotFoundError:
        pass
    finally:
        reg.CloseKey(key)


def is_enabled(reg=winreg) -> bool:
    try:
        key = reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_READ)
    except FileNotFoundError:
        return False
    try:
        reg.QueryValueEx(key, VALUE_NAME)
        return True
    except FileNotFoundError:
        return False
    finally:
        reg.CloseKey(key)

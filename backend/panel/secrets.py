import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from panel import logsafe
from panel.errors import ApiError

SERVICE = "ResearchPanel"


def _fail() -> ApiError:
    return ApiError(500, "无法访问 Windows 凭据管理器")


def _username(workspace_id: str) -> str:
    return f"{workspace_id}:llm_api_key"


def get_api_key(workspace_id: str) -> str | None:
    try:
        key = keyring.get_password(SERVICE, _username(workspace_id))
    except KeyringError:
        raise _fail() from None
    logsafe.register_key(key)
    return key


def set_api_key(workspace_id: str, key: str | None) -> None:
    if key is None:
        try:
            keyring.delete_password(SERVICE, _username(workspace_id))
        except PasswordDeleteError:
            pass
        except KeyringError:
            raise _fail() from None
        return
    logsafe.register_key(key)
    try:
        keyring.set_password(SERVICE, _username(workspace_id), key)
    except KeyringError:
        raise _fail() from None

import keyring
from keyring.errors import PasswordDeleteError

from panel import logsafe

SERVICE = "ResearchPanel"


def _username(workspace_id: str) -> str:
    return f"{workspace_id}:llm_api_key"


def get_api_key(workspace_id: str) -> str | None:
    key = keyring.get_password(SERVICE, _username(workspace_id))
    logsafe.register_key(key)
    return key


def set_api_key(workspace_id: str, key: str | None) -> None:
    if key is None:
        try:
            keyring.delete_password(SERVICE, _username(workspace_id))
        except PasswordDeleteError:
            pass
        return
    logsafe.register_key(key)
    keyring.set_password(SERVICE, _username(workspace_id), key)

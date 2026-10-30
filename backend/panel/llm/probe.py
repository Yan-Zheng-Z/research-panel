from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    message: str


def test_connection(base_url: str, api_key: str, client: httpx.Client) -> ProbeResult:
    try:
        resp = client.get(
            f"{base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {api_key}"},
        )
    except httpx.HTTPError as e:
        return ProbeResult(False, f"无法连接：{type(e).__name__}")
    if resp.status_code == 200:
        return ProbeResult(True, "连接成功")
    if resp.status_code == 401:
        return ProbeResult(False, "API Key 无效")
    if resp.status_code == 402:
        return ProbeResult(False, "账户余额不足")
    return ProbeResult(False, f"连接失败（HTTP {resp.status_code}）")

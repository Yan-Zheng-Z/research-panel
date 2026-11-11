import json
import re
import sqlite3
from typing import Any

DEFAULTS: dict[str, Any] = {
    "llm.base_url": "https://api.deepseek.com",
    "llm.default_model": "deepseek-flash",
    "llm.daily_token_cap": 3000000,
    # 思考强度（OpenAI 兼容字段 reasoning_effort），按区域分别设置：
    # "none" = 关闭思考（DeepSeek 不传参数时默认开启，推理 token 计入输出上限，
    # 曾导致晨报输出被截断）；low / high / max = 开启；"" = 不发送，交给服务端默认
    "llm.reasoning_effort.briefing": "none",
    "llm.reasoning_effort.workspace": "none",
    "refresh.intraday_seconds": 30,
    "briefing.time": "08:30",
    "report.midday.time": "12:10",
    "report.midday.enabled": True,
    "report.close.time": "15:30",
    "report.close.enabled": True,
    "report.weekly.time": "16:00",
    "network.akshare_enabled": True,
    "network.llm_enabled": True,
    "network.proxy_mode": "system",
    "network.proxy_url": "",
    "alerts.enabled": True,
    "alerts.daily_move_pct": 5,
    "alerts.drawdown_pct": 15,
    "alert.daily_move.enabled": True,
    "alert.drawdown.enabled": True,
    "alert.notice.enabled": True,
    "alert.manager_change.enabled": True,
    "alert.scheme.enabled": True,
    "startup.autostart": False,
    "startup.minimize_to_tray": True,
    "library.extract.enabled": True,
    # 检索读取哪个向量模型的向量；空 = 当前内置模型（embed.MODEL_ID）
    "library.index_model": "",
    "consistency.scenes": ["deep_report", "fund_dd", "briefing_highlights"],
}

PROXY_MODES = ("system", "manual", "none")
REASONING_EFFORTS = ("", "none", "low", "high", "max")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class SettingsError(Exception):
    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def get_all(conn: sqlite3.Connection) -> dict:
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    for key, value_json in conn.execute("SELECT key, value_json FROM settings"):
        if key in out:
            out[key] = json.loads(value_json)
    return out


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _validate_one(key: str, value: Any) -> None:
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise SettingsError(key, "该项必须为开关值（是/否）")
    elif isinstance(default, list):
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise SettingsError(key, "该项必须为字符串列表")
    elif isinstance(default, (int, float)):
        if not _is_number(value):
            raise SettingsError(key, "该项必须为数字")
    elif not isinstance(value, str):
        raise SettingsError(key, "该项必须为文本")

    if key == "refresh.intraday_seconds" and value < 15:
        raise SettingsError(key, "盘中刷新间隔不能小于 15 秒")
    if key in ("alerts.daily_move_pct", "alerts.drawdown_pct") and not 0 < value <= 100:
        raise SettingsError(key, "预警阈值必须大于 0 且不超过 100")
    if key in (
        "briefing.time", "report.midday.time", "report.close.time", "report.weekly.time"
    ) and not _TIME_RE.match(value):
        raise SettingsError(key, "简报时间格式应为 HH:MM")
    if key == "network.proxy_mode" and value not in PROXY_MODES:
        raise SettingsError(key, "代理模式只能是 system、manual 或 none")
    if key == "llm.base_url" and not value.startswith(("http://", "https://")):
        raise SettingsError(key, "接口地址必须以 http:// 或 https:// 开头")
    if key == "llm.default_model" and not value.strip():
        raise SettingsError(key, "模型名称不能为空")
    if key.startswith("llm.reasoning_effort.") and value not in REASONING_EFFORTS:
        raise SettingsError(key, "思考强度只能是 none、low、high、max 或留空")
    if key == "llm.daily_token_cap":
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise SettingsError(key, "每日 token 上限必须为不小于 0 的整数")


def preview(conn: sqlite3.Connection, patch: dict) -> dict:
    """Validate ``patch`` and return the merged settings without writing."""
    merged = get_all(conn)
    for key, value in patch.items():
        if key not in DEFAULTS:
            raise SettingsError(key, f"未知的设置项：{key}")
        _validate_one(key, value)
        merged[key] = value
    if merged["network.proxy_mode"] == "manual" and not str(
        merged["network.proxy_url"]
    ).startswith(("http://", "https://")):
        raise SettingsError(
            "network.proxy_url", "手动代理地址必须以 http:// 或 https:// 开头"
        )
    return merged


def set_many(conn: sqlite3.Connection, patch: dict) -> dict:
    merged = preview(conn, patch)
    with conn:
        for key, value in patch.items():
            conn.execute(
                "INSERT INTO settings(key, value_json) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                (key, json.dumps(value, ensure_ascii=False)),
            )
    return merged

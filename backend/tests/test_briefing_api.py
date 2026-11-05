"""Briefing API tests: history, manual trigger, strip/restore and template."""

from datetime import date

from panel import clock, settings_store, workspaces
from panel.ai import guard
from panel.api import briefing as briefing_api
from panel.briefing import repo, service

TODAY = date(2026, 10, 30)
DAY = TODAY.isoformat()

HL_TEXT = "营收 100 亿元，来源 [1]。"
IMPACT = "毛利 20 亿元，来源 [2]。"


def _check(text: str, raw: str, status: str = "unverified") -> dict:
    start = text.index(raw)
    return {
        "start": start,
        "end": start + len(raw),
        "raw": raw,
        "value": 0.0,
        "unit": "",
        "cited": [1],
        "status": status,
        "reason": None if status == "verified" else guard.REASON_NOT_FOUND,
    }


def _content() -> dict:
    return {
        "highlights": {
            "items": [
                {
                    "text": HL_TEXT,
                    "checks": [_check(HL_TEXT, "100 亿元"), {"status": "unverified"}],
                    "sources": [1],
                }
            ],
            "error": None,
            "consistency_done": True,
        },
        "holdings": [
            {
                "instrument": {"kind": "stock", "code": "600519", "name": "贵州茅台"},
                "group": "stock",
                "error": None,
                "news": [
                    {
                        "source": 2,
                        "title": "公司公告",
                        "time": "2026-10-29T18:00:00",
                        "url": "https://example.test/2",
                        "importance": "high",
                        "impact": IMPACT,
                        "checks": [_check(IMPACT, "20 亿元")],
                    }
                ],
            }
        ],
        "macro": {"items": [], "error": None},
        "overnight": {"items": [], "error": None},
        "market_news": {"items": [], "error": None},
        "verification": {"total": 2, "verified": 0, "unverified": 2},
        "omitted": {"classify": 0, "highlights": 0, "review": 0},
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "calls": 1, "cached_calls": 0},
    }


def _record(day: str, *, status: str = "done", content: dict | None = None) -> dict:
    return {
        "status": status,
        "created_at": f"{day}T08:30:00",
        "window_start": f"{day}T00:00:00",
        "window_end": f"{day}T08:30:00",
        "model": "deepseek-flash",
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "template": {"id": "briefing", "params": {"highlight_count": 4}},
        "sources": [{"id": 1, "kind": "news", "title": "t"}],
        "content": content or _content(),
        "error": None,
    }


def _seed(ctx, day: str, **kwargs) -> None:
    with ctx.lock:
        repo.save(ctx.conn, day, _record(day, **kwargs))


def test_list_and_get_briefing(ctx, client):
    _seed(ctx, "2026-10-29")
    content = _content()
    content["verification"] = {"total": 5, "verified": 4, "unverified": 1}
    _seed(ctx, "2026-10-30", content=content)

    listed = client.get("/api/briefings")
    assert listed.status_code == 200
    days = listed.json()["days"]
    assert [d["day"] for d in days] == ["2026-10-30", "2026-10-29"]
    assert set(days[0]) == {"day", "status", "created_at", "verification"}
    assert days[0]["status"] == "done"
    # 读取时统一清理（用户 2026-11-04：晨报只保留已核实数字）；这两份的数字都没有来源可核对
    cleaned = {"total": 0, "verified": 0, "unverified": 0, "removed": 2}
    assert days[0]["verification"] == cleaned
    assert days[1]["verification"] == cleaned

    got = client.get("/api/briefings/2026-10-30")
    assert got.status_code == 200
    record = got.json()
    assert record["day"] == "2026-10-30"
    assert record["content"]["verification"]["unverified"] == 0
    assert record["sources"] == [{"id": 1, "kind": "news", "title": "t"}]
    assert record["model"] == "deepseek-flash"

    missing = client.get("/api/briefings/2026-10-28")
    assert missing.status_code == 404
    assert missing.json()["message"] == "当天没有晨报"


def test_generate_only_today_any_day(client, monkeypatch):
    # 用户决定（2026-11-01）：非交易日也能生成，只限"今天"。
    monkeypatch.setattr(clock, "today_cn", lambda: date(2026, 10, 31))  # Saturday
    started = []
    monkeypatch.setattr(
        service,
        "generate_in_background",
        lambda ctx, day, reason: started.append((day, reason)) or True,
    )

    other = client.post(f"/api/briefings/{DAY}/generate")
    assert other.status_code == 422
    assert "只能生成今天的晨报" in other.json()["message"]
    assert started == []

    ok = client.post("/api/briefings/2026-10-31/generate")
    assert ok.status_code == 202
    assert ok.json() == {"started": True}
    assert started == [("2026-10-31", "manual")]


def test_generate_rejected_when_akshare_disabled(ctx, client, monkeypatch):
    monkeypatch.setattr(clock, "today_cn", lambda: TODAY)
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"network.akshare_enabled": False})
    started = []
    monkeypatch.setattr(
        service,
        "generate_in_background",
        lambda ctx, day, reason: started.append((day, reason)) or True,
    )

    blocked = client.post(f"/api/briefings/{DAY}/generate")
    assert blocked.status_code == 422
    assert blocked.json()["message"] == "联网取数已在设置中关闭"
    assert started == []


def test_reading_a_briefing_never_shows_unverified_numbers(ctx, client):
    _seed(ctx, DAY)  # 旧晨报：库里仍有未核实数字
    record = client.get(f"/api/briefings/{DAY}").json()
    item = record["content"]["highlights"]["items"][0]
    news = record["content"]["holdings"][0]["news"][0]
    assert item["text"] == "营收 " + guard.DELETED_MARK + "，来源 [1]。"
    # 来源 [2] 不存在：引用它的分句整句删掉（Q60），无出处的数字照旧删除
    assert news["impact"] == "毛利 " + guard.DELETED_MARK
    assert item["checks"] == [] and news["checks"] == []
    with ctx.lock:  # 库里的原记录不改，留作追溯
        assert repo.get(ctx.conn, DAY)["content"]["highlights"]["items"][0]["text"] == HL_TEXT


def test_strip_and_restore_endpoints_removed(ctx, client):
    _seed(ctx, DAY)
    assert client.post(f"/api/briefings/{DAY}/strip-unverified").status_code in (404, 405)
    assert client.post(f"/api/briefings/{DAY}/restore").status_code in (404, 405)


def test_template_get_put_reset(client):
    got = client.get("/api/templates/briefing")
    assert got.status_code == 200
    template = got.json()
    assert template["id"] == "briefing"
    assert template["builtin"] == 1
    assert template["params"]["highlight_count"] == 3

    put = client.put(
        "/api/templates/briefing",
        json={
            "highlight_count": 5,
            "tone": "严谨",
            "focus": "行业景气",
            "extra": "少用形容词",
            "model": "deepseek-flash",
        },
    )
    assert put.status_code == 200
    params = put.json()["params"]
    assert params["highlight_count"] == 5
    assert params["tone"] == "严谨"
    assert params["focus"] == "行业景气"
    assert params["extra"] == "少用形容词"

    bad = client.put("/api/templates/briefing", json={"highlight_count": 9})
    assert bad.status_code == 422
    assert bad.json()["field"] == "highlight_count"
    assert bad.json()["message"] == "要点条数只能是 3 到 5"

    reset = client.post("/api/templates/briefing/reset")
    assert reset.status_code == 200
    template = reset.json()
    assert template["builtin"] == 1
    assert template["params"]["highlight_count"] == 3
    assert client.get("/api/templates/briefing").json()["params"] == template["params"]


# ---- 删除与归档（计划 2026-11-04-briefing-delete-archive.md） ----


def _archivable_content() -> dict:
    content = _content()
    hl = content["highlights"]["items"][0]
    hl["consistent"] = False
    hl["consistency_reason"] = "资料写的是 99 亿元"
    verified_text = "收入 5 亿元 [1]"
    content["highlights"]["items"].append(
        {"text": verified_text, "checks": [_check(verified_text, "5 亿元", "verified")], "sources": [1]}
    )
    summary_text = "毛利 20 亿元，偏利好 [2]。"
    content["holdings"][0]["summary"] = {
        "text": summary_text, "stance": "利好", "checks": [_check(summary_text, "20 亿元")],
    }
    return content


def test_delete_briefing_is_permanent_with_versions(ctx, client):
    _seed(ctx, DAY)
    _seed(ctx, DAY)  # 第二次保存会把第一份放进历史版本
    assert client.delete(f"/api/briefings/{DAY}").json() == {"ok": True}
    assert client.get(f"/api/briefings/{DAY}").status_code == 404
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM briefing_versions WHERE day=?", (DAY,)).fetchone()[0] == 0
    assert client.delete(f"/api/briefings/{DAY}").status_code == 404


def test_archive_strips_every_unverified_number(ctx, client):
    record = _record(DAY, content=_archivable_content())
    record["sources"] = [{"id": 1, "kind": "news", "title": "t", "text": "收入 500000000 元"}]
    with ctx.lock:
        repo.save(ctx.conn, DAY, record)
    r = client.post(f"/api/briefings/{DAY}/archive")
    assert r.status_code == 200
    item = r.json()
    assert item["kind"] == "briefing" and item["ref"] == DAY and item["title"] == f"晨报 {DAY}"
    # 移出晨报列表
    assert client.get(f"/api/briefings/{DAY}").status_code == 404
    assert [d["day"] for d in client.get("/api/briefings").json()["days"]] == []

    listed = client.get("/api/library/archive", params={"kind": "briefing"}).json()
    assert [(i["id"], i["ref"]) for i in listed] == [(item["id"], DAY)]
    payload = client.get(f"/api/library/archive/{item['id']}").json()["payload"]
    content = payload["content"]
    texts = [i["text"] for i in content["highlights"]["items"]]
    texts.append(content["holdings"][0]["news"][0]["impact"])
    texts.append(content["holdings"][0]["summary"]["text"])
    assert texts[0] == "营收 " + guard.DELETED_MARK + "，来源 [1]。"
    assert texts[1] == "收入 5 亿元 [1]"  # 已核实的数字保留
    assert all("100 亿" not in t and "20 亿" not in t for t in texts)
    # 复核理由也逐个核对：99 亿元没有出处，被删
    assert content["highlights"]["items"][0]["consistency_reason"] == "资料写的是 " + guard.DELETED_MARK
    all_checks = [c for i in content["highlights"]["items"] for c in i["checks"]]
    all_checks += content["holdings"][0]["news"][0]["checks"] + content["holdings"][0]["summary"]["checks"]
    assert all(c["status"] == "verified" for c in all_checks)
    assert content["verification"]["unverified"] == 0
    assert "stripped" not in content


def test_restore_archived_briefing_and_conflict(ctx, client):
    _seed(ctx, DAY, content=_archivable_content())
    aid = client.post(f"/api/briefings/{DAY}/archive").json()["id"]
    _seed(ctx, DAY)  # 当天又有了一份
    conflict = client.post(f"/api/library/archive/{aid}/restore")
    assert conflict.status_code == 409 and conflict.json()["message"] == "当天已有晨报，请先删除或归档它"
    client.delete(f"/api/briefings/{DAY}")
    restored = client.post(f"/api/library/archive/{aid}/restore")
    assert restored.status_code == 200
    record = client.get(f"/api/briefings/{DAY}").json()
    assert guard.DELETED_MARK in record["content"]["highlights"]["items"][0]["text"]  # 恢复的是清理后的版本
    assert client.get("/api/library/archive", params={"kind": "briefing"}).json() == []


def test_delete_archived_briefing_is_permanent(ctx, client):
    _seed(ctx, DAY)
    _seed(ctx, DAY)
    aid = client.post(f"/api/briefings/{DAY}/archive").json()["id"]
    assert client.delete(f"/api/library/archive/{aid}").json() == {"ok": True}
    assert client.get(f"/api/library/archive/{aid}").status_code == 404
    with ctx.lock:
        assert ctx.conn.execute("SELECT COUNT(*) FROM briefing_versions WHERE day=?", (DAY,)).fetchone()[0] == 0


def test_delete_or_archive_refused_while_generating(ctx, client):
    _seed(ctx, DAY, status="running")
    service._runs[(ctx.workspace_id, DAY)] = {"started_at": f"{DAY}T08:30:00"}
    try:
        assert client.delete(f"/api/briefings/{DAY}").status_code == 409
        assert client.post(f"/api/briefings/{DAY}/archive").status_code == 409
    finally:
        service._runs.pop((ctx.workspace_id, DAY), None)

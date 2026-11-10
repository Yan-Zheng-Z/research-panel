from datetime import date, datetime, timedelta

import pytest

from panel import settings_store
from panel.archive import service as archive_service
from panel.briefing import repo as briefing_repo
from panel.data import source
from panel.instruments import repo as irepo
from panel.jobs import runner as runner_mod
from panel.jobs.runner import POST_CLOSE_KEY, JobRunner
from panel.market import calendar as cal
from panel.market.calendar import CN_TZ, Calendar
from panel.quotes import service as quotes_service

# 10-29 pretend holiday, 10-31/11-01 weekend
DAYS = {date(2026, 10, 28), date(2026, 10, 30), date(2026, 11, 2)}


def at(s):
    return datetime.fromisoformat(s).replace(tzinfo=CN_TZ)


class Clock:
    def __init__(self, s):
        self.t = at(s)

    def __call__(self):
        return self.t


@pytest.fixture
def calls(monkeypatch):
    log = []
    monkeypatch.setattr(quotes_service, "refresh_quotes", lambda ctx, today=None: log.append("rq") or 0)
    monkeypatch.setattr(quotes_service, "refresh_estimates", lambda ctx: log.append("re") or 0)
    monkeypatch.setattr(cal, "refresh_calendar", lambda conn, settings, lock=None: log.append("rc"))
    monkeypatch.setattr(cal, "load_calendar", lambda conn, lock=None: Calendar(set(DAYS)))
    monkeypatch.setattr(
        archive_service, "refresh_block",
        lambda ctx, inst, name: log.append(f"blk:{inst['kind']}:{inst['code']}:{name}")
        or {"status": "ok", "error": None},
    )
    monkeypatch.setattr(archive_service, "is_stale", lambda ctx, inst, name: False)
    return log


@pytest.fixture
def runner_at(ctx, calls, monkeypatch):
    ctx.ensure_connection()
    # Existing job tests use clock times after 08:30; never start a real generation.
    monkeypatch.setattr(
        runner_mod.briefing_service,
        "generate_in_background",
        lambda ctx, day, reason: False,
    )
    # Same for the midday / close reports and the evening NAV update (Task 10).
    monkeypatch.setattr(
        runner_mod.report_service, "generate_in_background", lambda ctx, day, kind, reason: False
    )
    monkeypatch.setattr(runner_mod.report_service, "update_nav", lambda ctx, day: False)
    # The daily market-wide fund refresh must never start a real background pull here.
    monkeypatch.setattr("panel.funds.screen.start_market_refresh", lambda ctx: False)

    def make(s, last_post=None):
        if last_post:
            with ctx.lock:
                source.mark_success(ctx.conn, POST_CLOSE_KEY)
                ctx.conn.execute(
                    "UPDATE source_status SET last_success_at=? WHERE source=?",
                    (last_post, POST_CLOSE_KEY),
                )
                ctx.conn.commit()
        r = JobRunner(ctx, now=Clock(s))
        # Completion stamps follow the fake clock, not the machine's date; otherwise
        # tests set before today see post_close as "already done" (failed on 2026-11-03).
        monkeypatch.setattr(source, "_now", lambda: r.now().replace(tzinfo=None).isoformat(timespec="seconds"))
        r._calendar_day = at(s).date()  # keep "calendar" out of unrelated tests
        r._post_close_done = (ctx.workspace_id, at(s).date())  # and post_close, unless a test resets it
        return r

    return make



def test_quotes_run_only_in_session(runner_at):
    assert "quotes" in runner_at("2026-10-30T10:00").tick()
    assert "quotes" not in runner_at("2026-10-30T12:00").tick()
    assert "quotes" not in runner_at("2026-10-31T10:00").tick()


def test_quotes_respect_interval(runner_at):
    r = runner_at("2026-10-30T10:00:00")
    assert "quotes" in r.tick()
    r.now.t += timedelta(seconds=10)
    assert "quotes" not in r.tick()
    r.now.t += timedelta(seconds=20)
    assert "quotes" in r.tick()


def test_estimates_every_300s_only_with_funds(ctx, runner_at, monkeypatch):
    r = runner_at("2026-10-30T10:00:00")
    assert "estimates" not in r.tick()
    monkeypatch.setattr(quotes_service, "tracked", lambda conn, kinds: [{"kind": "fund"}] if kinds == ("fund",) else [])
    r.now.t += timedelta(seconds=31)
    assert "estimates" in r.tick()
    r.now.t += timedelta(seconds=120)
    assert "estimates" not in r.tick()
    r.now.t += timedelta(seconds=200)
    assert "estimates" in r.tick()


def test_post_close_runs_once_after_1530(ctx, runner_at, calls):
    r = runner_at("2026-10-30T15:29:00", last_post="2026-10-28T16:00:00")
    r._post_close_done = None
    assert "post_close" not in r.tick()  # before 15:30 the target is still 10-28, already done
    r2 = runner_at("2026-10-30T15:31:00", last_post="2026-10-28T16:00:00")
    r2._post_close_done = None
    assert "post_close" in r2.tick()
    assert "blk:market:000300:index_kline" in calls and "blk:market::managers" in calls
    r2.now.t += timedelta(minutes=1)
    assert "post_close" not in r2.tick()
    with ctx.lock:
        assert source.last_success(ctx.conn, POST_CLOSE_KEY)


def test_post_close_covers_tracked_and_stale_blocks(ctx, runner_at, calls, monkeypatch):
    monkeypatch.setattr(
        quotes_service, "tracked",
        lambda conn, kinds: [{"id": 1, "kind": "stock", "code": "600519", "name": "x", "exchange": "SH"}],
    )
    r = runner_at("2026-10-30T16:00:00")
    r._post_close_done = None
    assert "post_close" in r.tick()
    assert "blk:stock:600519:kline" in calls and "blk:stock:600519:profile" not in calls
    monkeypatch.setattr(archive_service, "is_stale", lambda ctx, inst, name: name == "profile")
    r.now.t = at("2026-11-02T16:00:00")
    calls.clear()
    assert "post_close" in r.tick()
    assert "blk:stock:600519:profile" in calls and "blk:stock:600519:financials" not in calls
    assert "rq" in calls


def test_post_close_catch_up_on_startup(runner_at, calls):
    r = runner_at("2026-10-30T08:00:00", last_post="2026-10-27T16:00:00")
    r._post_close_done = None
    assert "post_close" in r.tick()  # target = 10-28 (previous trading day)
    calls.clear()
    r2 = runner_at("2026-10-30T08:00:00", last_post="2026-10-28T16:00:00")
    r2._post_close_done = None
    assert "post_close" not in r2.tick()


def test_calendar_on_first_tick_and_new_day(ctx, runner_at):
    r = runner_at("2026-10-30T10:00:00")
    r._calendar_day = None
    assert "calendar" in r.tick()
    assert "calendar" not in r.tick()
    r.now.t = at("2026-11-02T08:00:00")
    assert "calendar" in r.tick()


def test_all_jobs_skipped_when_akshare_disabled(ctx, runner_at, calls):
    r = runner_at("2026-10-30T16:00:00")
    r._post_close_done = None
    r._calendar_day = None
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"network.akshare_enabled": False})
    assert r.tick() == []
    assert calls == []


def test_tick_survives_job_exception(runner_at, calls, monkeypatch):
    def boom(ctx, today=None):
        raise RuntimeError("x")

    monkeypatch.setattr(quotes_service, "refresh_quotes", boom)
    r = runner_at("2026-10-30T10:00:00")
    assert "quotes" in r.tick()
    r._last_quotes = None
    assert "quotes" in r.tick()


def test_post_close_not_marked_when_everything_fails(ctx, runner_at, monkeypatch):
    monkeypatch.setattr(archive_service, "refresh_block", lambda c, i, n: {"status": "error", "error": "down"})
    r = runner_at("2026-10-30T16:00:00")
    r._post_close_done = None
    assert "post_close" in r.tick()
    with ctx.lock:
        assert source.last_success(ctx.conn, POST_CLOSE_KEY) is None
    r.now.t += timedelta(minutes=1)
    assert "post_close" not in r.tick()  # retry backoff
    r.now.t += timedelta(minutes=11)
    assert "post_close" in r.tick()


def test_start_stop(ctx, calls, monkeypatch):
    monkeypatch.setattr(runner_mod, "TICK_SECONDS", 0.01)
    r = JobRunner(ctx, now=Clock("2026-10-31T10:00:00"))
    ctx.ensure_connection()
    # Only the thread lifecycle is under test: with network off, tick() returns early
    # and never starts a real briefing / report generation.
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"network.akshare_enabled": False})
    r.start()
    r.stop()
    assert not r._thread.is_alive()


def test_post_close_done_is_per_workspace(ctx, runner_at, calls):
    r = runner_at("2026-10-30T16:00:00")
    r._post_close_done = None
    assert "post_close" in r.tick()
    assert "post_close" not in r.tick()
    from panel import workspaces

    b = workspaces.create_workspace(ctx.data_root, "B")
    ctx.switch_workspace(b.id)
    r.now.t += timedelta(seconds=1)
    assert "post_close" in r.tick()


def test_late_post_close_success_does_not_suppress_next_day(ctx, runner_at, calls, cn_clock, monkeypatch):
    """Ruling P14: a post-close success at 21:30 Beijing on day D is stamped D (the
    machine is UTC+11, where it is already D+1) and so D+1's 15:30 run still happens."""
    monkeypatch.setattr(cal, "load_calendar", lambda conn, lock=None: Calendar(None))  # weekdays
    cn_clock.now = datetime(2026, 11, 2, 21, 30)
    ctx.ensure_connection()
    with ctx.lock:
        source.mark_success(ctx.conn, POST_CLOSE_KEY)
        assert source.last_success(ctx.conn, POST_CLOSE_KEY) == "2026-11-02T21:30:00"
    assert runner_mod._date_of("2026-11-02T21:30:00") == date(2026, 11, 2)
    assert runner_mod._date_of("2026-11-02T13:30:00+00:00") == date(2026, 11, 2)
    r = runner_at("2026-11-03T15:20:00")
    r._post_close_done = None
    assert "post_close" not in r.tick()  # before 15:30: target is 11-02, done
    r.now.t = at("2026-11-03T15:31:00")
    assert "post_close" in r.tick()


def _briefing_record() -> dict:
    return {
        "status": "done",
        "created_at": "2026-10-30T08:30:00",
        "window_start": "2026-10-29T15:00:00",
        "window_end": "2026-10-30T08:30:00",
        "model": "deepseek-flash",
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "template": {"id": "briefing", "params": {"highlight_count": 4}},
        "sources": [],
        "content": {},
        "error": None,
    }


def _patch_briefing(monkeypatch, calls):
    """Synchronous fake that records the trigger and writes a done placeholder."""

    def fake(ctx, day, reason):
        calls.append((day, reason))
        with ctx.lock:
            briefing_repo.save(ctx.conn, day, _briefing_record())
        return True

    monkeypatch.setattr(runner_mod.briefing_service, "generate_in_background", fake)


def test_briefing_on_startup_even_on_non_trading_day(runner_at, monkeypatch):
    # 用户决定（2026-11-01）：打开程序就生成当天晨报，周末节假日也生成。
    calls = []
    _patch_briefing(monkeypatch, calls)
    r = runner_at("2026-10-31T10:00:00")  # Saturday
    assert "briefing" in r.tick()
    assert calls == [("2026-10-31", "auto")]
    r.now.t = at("2026-10-31T10:00:31")
    assert "briefing" not in r.tick()
    assert calls == [("2026-10-31", "auto")]


def test_briefing_on_startup_before_configured_time(ctx, runner_at, monkeypatch):
    calls = []
    _patch_briefing(monkeypatch, calls)
    r = runner_at("2026-10-30T07:00:00")
    assert "briefing" in r.tick()
    assert calls == [("2026-10-30", "auto")]
    r.now.t = at("2026-10-30T08:31:00")  # already done: the 08:30 slot does not rerun
    assert "briefing" not in r.tick()
    assert calls == [("2026-10-30", "auto")]


def test_briefing_job_runs_at_configured_time_when_left_open(ctx, runner_at, monkeypatch):
    calls = []
    _patch_briefing(monkeypatch, calls)
    with ctx.lock:
        briefing_repo.save(ctx.conn, "2026-10-29", _briefing_record())
    r = runner_at("2026-10-29T20:00:00")  # opened the evening before, already done
    assert "briefing" not in r.tick()
    r.now.t = at("2026-10-30T08:29:00")  # left open overnight, before the slot
    assert "briefing" not in r.tick()
    assert calls == []
    r.now.t = at("2026-10-30T08:31:00")
    assert "briefing" in r.tick()
    assert calls == [("2026-10-30", "auto")]


def test_briefing_job_runs_with_llm_disabled(ctx, runner_at, monkeypatch):
    # Only "联网取数" may block the automatic run; with the LLM off the briefing
    # still generates its data sections and records the AI reason.
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"network.llm_enabled": False})
    calls = []
    _patch_briefing(monkeypatch, calls)
    r = runner_at("2026-10-30T08:31:00")
    assert "briefing" in r.tick()
    assert calls == [("2026-10-30", "auto")]


def test_catch_up_once_per_day(ctx, runner_at, monkeypatch):
    calls = []
    _patch_briefing(monkeypatch, calls)
    r = runner_at("2026-10-30T10:00:00")  # app opened after the 08:30 slot
    assert "briefing" in r.tick()
    assert calls == [("2026-10-30", "auto")]
    r.now.t = at("2026-10-30T10:00:31")
    assert "briefing" not in r.tick()
    assert calls == [("2026-10-30", "auto")]
    # A done row suppresses the job even after the 10-minute retry cooldown.
    r.now.t = at("2026-10-30T10:11:00")
    assert "briefing" not in r.tick()
    assert calls == [("2026-10-30", "auto")]


def test_briefing_retries_stale_running_row(ctx, runner_at, monkeypatch):
    """A persisted running row with no live run is a crashed attempt, not "done"."""
    calls = []
    _patch_briefing(monkeypatch, calls)
    with ctx.lock:
        briefing_repo.save(
            ctx.conn, "2026-10-30", {**_briefing_record(), "status": "running"}
        )
    r = runner_at("2026-10-30T10:00:00")
    assert "briefing" in r.tick()
    assert calls == [("2026-10-30", "auto")]


def test_default_runner_clock_is_beijing(cn_clock):
    cn_clock.now = datetime(2026, 11, 2, 21, 30)
    n = runner_mod.beijing_now()
    assert n.utcoffset() == timedelta(hours=8) and n.replace(tzinfo=None) == cn_clock.now


def test_archived_today_not_auto_generated(ctx, runner_at, monkeypatch):
    from panel.briefing import archive as briefing_archive

    calls = []
    _patch_briefing(monkeypatch, calls)
    with ctx.lock:
        briefing_repo.save(ctx.conn, "2026-10-30", _briefing_record())
        briefing_archive.archive(ctx.conn, "2026-10-30")
    r = runner_at("2026-10-30T10:00:00")
    assert "briefing" not in r.tick()
    assert calls == []


def test_deleted_today_not_regenerated_this_session(ctx, runner_at, monkeypatch):
    from panel.briefing import service as briefing_service

    calls = []
    _patch_briefing(monkeypatch, calls)
    with ctx.lock:
        briefing_repo.save(ctx.conn, "2026-10-30", _briefing_record())
    briefing_service.mark_deleted(ctx.workspace_id, "2026-10-30")
    try:
        r = runner_at("2026-10-30T10:00:00")
        with ctx.lock:
            briefing_repo.delete(ctx.conn, "2026-10-30")
        assert "briefing" not in r.tick()
        assert calls == []
    finally:
        briefing_service.clear_deleted()


# ---- Task 10: midday / close reports and the evening fund-NAV update ----


def _report_record(kind: str, status: str = "done", nav_updated: bool = False) -> dict:
    return {
        "status": status,
        "created_at": "2026-10-30T12:10:00",
        "window_start": "2026-10-30T09:30:00",
        "window_end": "2026-10-30T12:10:00",
        "model": "deepseek-flash",
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "template": {"id": kind, "params": {}},
        "sources": [],
        "content": {"nav_updated": nav_updated},
        "error": None,
    }


@pytest.fixture
def reports(ctx, runner_at, monkeypatch):
    """Stub every report call: nothing real is generated; calls are recorded."""
    from panel.briefing import report_service, reports_repo

    log = {"gen": [], "nav": []}

    def fake_gen(c, day, kind, reason):
        log["gen"].append((day, kind, reason))
        with c.lock:
            reports_repo.save(c.conn, day, kind, _report_record(kind))
        return True

    def fake_nav(c, day):
        log["nav"].append(day)
        return False

    monkeypatch.setattr(report_service, "generate_in_background", fake_gen)
    monkeypatch.setattr(report_service, "update_nav", fake_nav)
    report_service.clear_deleted()
    yield log
    report_service.clear_deleted()


def test_midday_generated_at_1210_on_trading_day(reports, runner_at):
    r = runner_at("2026-10-30T12:09:00")
    r.tick()
    assert reports["gen"] == []
    r.now.t = at("2026-10-30T12:10:00")
    r.tick()
    assert reports["gen"] == [("2026-10-30", "midday", "auto")]
    r.now.t = at("2026-10-30T12:30:00")
    r.tick()
    assert len(reports["gen"]) == 1  # done: not again


def test_midday_not_caught_up_after_1500(reports, runner_at):
    r = runner_at("2026-10-30T15:01:00")
    r.tick()
    assert [g for g in reports["gen"] if g[1] == "midday"] == []


def test_close_generated_after_1530(reports, runner_at):
    r = runner_at("2026-10-30T15:29:00")
    r.tick()
    assert [g for g in reports["gen"] if g[1] == "close"] == []
    r.now.t = at("2026-10-30T15:30:00")
    r.tick()
    assert ("2026-10-30", "close", "auto") in reports["gen"]
    r.now.t = at("2026-10-30T16:00:00")
    r.tick()
    assert len([g for g in reports["gen"] if g[1] == "close"]) == 1


def test_close_not_caught_up_next_day(reports, runner_at):
    r = runner_at("2026-11-02T09:00:00")  # Monday; Friday's close was never made
    r.tick()
    assert reports["gen"] == []


def test_reports_skip_non_trading_day(reports, runner_at):
    r = runner_at("2026-10-31T12:20:00")  # Saturday
    r.tick()
    r.now.t = at("2026-10-31T16:00:00")
    r.tick()
    assert reports["gen"] == []


def test_report_disabled_switch(ctx, reports, runner_at):
    with ctx.lock:
        settings_store.set_many(
            ctx.conn, {"report.midday.enabled": False, "report.close.enabled": False}
        )
    r = runner_at("2026-10-30T12:20:00")
    r.tick()
    r.now.t = at("2026-10-30T16:00:00")
    r.tick()
    # 周报 / 月报有自己的时间，不受午报 / 复盘开关影响
    assert [g for g in reports["gen"] if g[1] in ("midday", "close")] == []


def test_report_deleted_not_regenerated(ctx, reports, runner_at):
    from panel.briefing import report_service

    report_service.mark_deleted(ctx.workspace_id, "2026-10-30", "midday")
    r = runner_at("2026-10-30T12:20:00")
    r.tick()
    assert reports["gen"] == []


def test_report_archived_not_regenerated(ctx, reports, runner_at):
    from panel.briefing import archive as briefing_archive
    from panel.briefing import reports_repo

    with ctx.lock:
        reports_repo.save(ctx.conn, "2026-10-30", "midday", _report_record("midday"))
        briefing_archive.archive_report(ctx.conn, "2026-10-30", "midday")
        reports_repo.delete(ctx.conn, "2026-10-30", "midday")
    r = runner_at("2026-10-30T12:20:00")
    r.tick()
    assert reports["gen"] == []


def test_report_retry_cooldown_after_error(ctx, reports, runner_at, monkeypatch):
    from panel.briefing import report_service

    log = []
    monkeypatch.setattr(
        report_service, "generate_in_background",
        lambda c, day, kind, reason: log.append(kind) or False,
    )
    r = runner_at("2026-10-30T12:20:00")
    r.tick()
    r.now.t += timedelta(minutes=5)
    r.tick()
    assert log == ["midday"]
    r.now.t += timedelta(minutes=6)
    r.tick()
    assert log == ["midday", "midday"]


def test_nav_update_after_2130_once_per_30min(ctx, reports, runner_at, calls, monkeypatch):
    from panel.briefing import reports_repo

    monkeypatch.setattr(
        quotes_service, "tracked",
        lambda conn, kinds: [{"kind": "fund", "code": "110022"}] if kinds == ("fund",) else [],
    )
    with ctx.lock:
        reports_repo.save(ctx.conn, "2026-10-30", "close", _report_record("close"))
    r = runner_at("2026-10-30T21:29:00")
    r.tick()
    assert reports["nav"] == []
    r.now.t = at("2026-10-30T21:30:00")
    r.tick()
    assert reports["nav"] == ["2026-10-30"]
    assert "blk:fund:110022:nav" in calls
    r.now.t = at("2026-10-30T21:50:00")
    r.tick()
    assert reports["nav"] == ["2026-10-30"]  # within 30 minutes
    r.now.t = at("2026-10-30T22:01:00")
    r.tick()
    assert reports["nav"] == ["2026-10-30", "2026-10-30"]


def test_nav_update_stops_once_updated(ctx, reports, runner_at, monkeypatch):
    from panel.briefing import report_service, reports_repo

    monkeypatch.setattr(
        quotes_service, "tracked",
        lambda conn, kinds: [{"kind": "fund", "code": "110022"}] if kinds == ("fund",) else [],
    )
    monkeypatch.setattr(report_service, "update_nav", lambda c, day: reports["nav"].append(day) or True)
    with ctx.lock:
        reports_repo.save(ctx.conn, "2026-10-30", "close", _report_record("close"))
    r = runner_at("2026-10-30T21:30:00")
    r.tick()
    r.now.t = at("2026-10-30T22:30:00")
    r.tick()
    assert reports["nav"] == ["2026-10-30"]


def test_nav_update_needs_funds_and_finished_close(ctx, reports, runner_at):
    r = runner_at("2026-10-30T21:40:00")  # no funds, no close report
    r.tick()
    assert reports["nav"] == []


def test_custom_report_time_respected(ctx, reports, runner_at):
    with ctx.lock:
        settings_store.set_many(ctx.conn, {"report.midday.time": "11:45"})
    r = runner_at("2026-10-30T11:44:00")
    r.tick()
    assert reports["gen"] == []
    r.now.t = at("2026-10-30T11:45:00")
    r.tick()
    assert reports["gen"] == [("2026-10-30", "midday", "auto")]


def test_broken_report_time_falls_back_to_default(ctx, reports, runner_at):
    with ctx.lock:
        # validation rejects this through the API; a hand-edited database may still hold it
        with ctx.conn:
            ctx.conn.execute(
                "INSERT INTO settings(key, value_json) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
                ("report.midday.time", '"abc"'),
            )
    r = runner_at("2026-10-30T12:09:00")
    r.tick()
    assert reports["gen"] == []
    r.now.t = at("2026-10-30T12:10:00")
    r.tick()
    assert reports["gen"] == [("2026-10-30", "midday", "auto")]


def test_crashed_running_row_retried_live_run_not(ctx, runner_at, monkeypatch):
    from panel.briefing import report_service, reports_repo

    log = []
    monkeypatch.setattr(
        report_service, "generate_in_background",
        lambda c, day, kind, reason: log.append(kind) or False,
    )
    with ctx.lock:
        reports_repo.save(ctx.conn, "2026-10-30", "midday", _report_record("midday", "running"))
    r = runner_at("2026-10-30T12:20:00")
    r.tick()  # no live run behind the running row: a crashed attempt, regenerate
    assert log == ["midday"]
    r.now.t = at("2026-10-30T12:25:00")
    r.tick()
    assert log == ["midday"]  # cooldown
    # a live run is never interrupted, even after the cooldown
    live = {"on": True}
    real_status = report_service.status
    monkeypatch.setattr(
        report_service, "status",
        lambda c, day, kind: {"state": "running"} if live["on"] else real_status(c, day, kind),
    )
    r.now.t = at("2026-10-30T12:40:00")
    r.tick()
    assert log == ["midday"]
    live["on"] = False  # the run is gone: crashed again, retried after the cooldown
    r.now.t = at("2026-10-30T12:41:00")
    r.tick()
    assert log == ["midday", "midday"]


def test_alerts_checked_and_flushed_after_quotes(runner_at, monkeypatch):
    log = []
    monkeypatch.setattr(runner_mod.alerts, "check", lambda c, today: log.append(("check", today)) or [])
    monkeypatch.setattr(runner_mod.alerts, "flush", lambda c: log.append("flush") or 0)
    r = runner_at("2026-10-30T10:00:00")
    r.tick()
    assert log == [("check", date(2026, 10, 30)), "flush"]
    r.tick()  # within the refresh interval: no new quotes, no new check
    assert len(log) == 2


def test_alert_failure_does_not_break_tick(runner_at, monkeypatch):
    def boom(c, today):
        raise RuntimeError("x")

    monkeypatch.setattr(runner_mod.alerts, "check", boom)
    r = runner_at("2026-10-30T10:00:00")
    assert "quotes" in r.tick()


def test_alerts_checked_after_post_close(runner_at, monkeypatch):
    log = []
    monkeypatch.setattr(runner_mod.alerts, "check", lambda c, today: log.append("check") or [])
    monkeypatch.setattr(runner_mod.alerts, "flush", lambda c: log.append("flush") or 0)
    r = runner_at("2026-10-30T15:40:00")
    r._post_close_done = None
    assert "post_close" in r.tick()
    assert log == ["check", "flush"]


def _scheme_runner(ctx, runner_at, monkeypatch, when, ok=True):
    from panel.monitor import repo as monitor_repo

    with ctx.lock:
        monitor_repo.save_scheme(ctx.conn, "稳健", {"types": ["债券型"]})
    log = []
    monkeypatch.setattr(runner_mod.alerts, "check_schemes", lambda c, today: log.append(today) or ok)
    monkeypatch.setattr(runner_mod.alerts, "flush", lambda c: 0)
    # today's market refresh already finished: the scheme job reuses it
    monkeypatch.setattr("panel.funds.screen.market_refreshed", lambda c, day, ws=None: True, raising=False)
    monkeypatch.setattr("panel.funds.screen.universe_failed", lambda c, ws=None: False)
    return runner_at(when), log


def test_scheme_weekly_run_on_friday_once(ctx, runner_at, monkeypatch):
    r, log = _scheme_runner(ctx, runner_at, monkeypatch, "2026-10-30T15:40:00")  # Friday
    assert "schemes" in r.tick()
    assert "schemes" not in r.tick()
    assert log == [date(2026, 10, 30)]


def test_scheme_not_run_before_close_or_off_friday(ctx, runner_at, monkeypatch):
    r, log = _scheme_runner(ctx, runner_at, monkeypatch, "2026-10-30T15:00:00")
    assert "schemes" not in r.tick()
    r2, _ = _scheme_runner(ctx, runner_at, monkeypatch, "2026-10-28T16:00:00")  # Wednesday
    assert "schemes" not in r2.tick()
    assert log == []


def test_scheme_retried_after_cooldown_when_not_ok(ctx, runner_at, monkeypatch):
    r, log = _scheme_runner(ctx, runner_at, monkeypatch, "2026-10-30T15:40:00", ok=False)
    assert "schemes" in r.tick()
    assert "schemes" not in r.tick()
    r.now.t = at("2026-10-30T16:20:00")
    assert "schemes" in r.tick()
    assert len(log) == 2


def test_scheme_not_run_on_holiday_friday(ctx, runner_at, monkeypatch):
    r, log = _scheme_runner(ctx, runner_at, monkeypatch, "2026-11-06T16:00:00")  # Friday, not in DAYS
    assert "schemes" not in r.tick()
    assert log == []


# ---- Task 9: weekly / monthly portfolio reports ----


def _kinds(reports, kind):
    return [g for g in reports["gen"] if g[1] == kind]


def test_weekly_scheduled_friday_after_close(reports, runner_at):
    r = runner_at("2026-10-30T15:59:00")  # Friday
    r.tick()
    assert _kinds(reports, "weekly") == []
    r.now.t = at("2026-10-30T16:00:00")
    r.tick()
    assert _kinds(reports, "weekly") == [("2026-10-30", "weekly", "auto")]
    r.now.t = at("2026-10-30T17:00:00")
    r.tick()
    assert len(_kinds(reports, "weekly")) == 1  # done: not again


def test_weekly_not_on_midweek_or_next_day(reports, runner_at):
    # 11-02 (Monday) is a trading day in DAYS but not the last one of its week (calendar is
    # incomplete for later days, so only check that nothing is caught up from Friday)
    r = runner_at("2026-10-31T17:00:00")  # Saturday
    r.tick()
    assert _kinds(reports, "weekly") == [] and _kinds(reports, "monthly") == []


def test_weekly_on_last_trading_day_when_friday_is_holiday(ctx, reports, runner_at, monkeypatch):
    # Thursday 10-29 is the pretend holiday; make Wednesday the last trading day of that week
    monkeypatch.setattr(
        cal, "load_calendar", lambda conn, lock=None: Calendar({date(2026, 10, 26), date(2026, 10, 28)})
    )
    r = runner_at("2026-10-28T16:05:00")
    r.tick()
    assert _kinds(reports, "weekly") == [("2026-10-28", "weekly", "auto")]


def test_monthly_scheduled_last_trading_day(reports, runner_at):
    # 2026-10-30 is the last trading day of October; 10-28 is not
    r = runner_at("2026-10-28T16:30:00")
    r.tick()
    assert _kinds(reports, "monthly") == []
    r = runner_at("2026-10-30T16:00:00")
    r.tick()
    assert _kinds(reports, "monthly") == [("2026-10-30", "monthly", "auto")]


def test_weekly_time_setting_and_cooldown(ctx, reports, runner_at, monkeypatch):
    from panel.briefing import report_service

    with ctx.lock:
        settings_store.set_many(ctx.conn, {"report.weekly.time": "17:30"})
    r = runner_at("2026-10-30T17:29:00")
    r.tick()
    assert _kinds(reports, "weekly") == []
    log = []
    monkeypatch.setattr(
        report_service, "generate_in_background",
        lambda c, day, kind, reason: log.append(kind) or False,
    )
    r.now.t = at("2026-10-30T17:30:00")
    r.tick()
    r.now.t += timedelta(minutes=5)
    r.tick()
    assert log.count("weekly") == 1  # cooldown after a failed start
    r.now.t += timedelta(minutes=6)
    r.tick()
    assert log.count("weekly") == 2


# ---- final review: daily market-wide fund refresh ----


def test_universe_refresh_daily_after_post_close(ctx, runner_at, monkeypatch):
    started = []
    monkeypatch.setattr("panel.funds.screen.start_market_refresh", lambda c: started.append(1) or True)
    r = runner_at("2026-10-30T15:20:00")  # trading day, before the close job time
    assert "universe" not in r.tick()
    r.now.t = at("2026-10-30T15:40:00")
    assert "universe" in r.tick()
    assert "universe" not in r.tick()  # once per trading day per workspace
    assert started == [1]
    r.now.t = at("2026-11-02T15:40:00")
    r._post_close_done = (ctx.workspace_id, date(2026, 11, 2))
    assert "universe" in r.tick()
    assert started == [1, 1]


def test_universe_refresh_waits_for_post_close_and_trading_day(ctx, runner_at, monkeypatch):
    started = []
    monkeypatch.setattr("panel.funds.screen.start_market_refresh", lambda c: started.append(1) or True)
    monkeypatch.setattr(archive_service, "refresh_block", lambda ctx, inst, name: {"status": "error", "error": "x"})
    r = runner_at("2026-10-30T15:40:00")
    r._post_close_done = None  # today's close data not in yet (and it fails)
    assert "universe" not in r.tick()
    r2 = runner_at("2026-10-31T16:00:00")  # Saturday
    assert "universe" not in r2.tick()
    assert started == []


def test_scheme_job_waits_for_todays_market_refresh(ctx, runner_at, monkeypatch):
    r, log = _scheme_runner(ctx, runner_at, monkeypatch, "2026-10-30T15:40:00")  # Friday
    started = []
    monkeypatch.setattr("panel.funds.screen.market_refreshed", lambda c, day, ws=None: False, raising=False)
    monkeypatch.setattr("panel.funds.screen.start_market_refresh", lambda c: started.append(1) or True)
    r._universe_done = (ctx.workspace_id, date(2026, 10, 30))  # keep the daily job out of this test
    assert "schemes" in r.tick()
    assert log == [] and started == [1]  # started (or joined) the refresh; schemes wait for it
    monkeypatch.setattr("panel.funds.screen.market_refreshed", lambda c, day, ws=None: True)
    r.now.t = at("2026-10-30T16:20:00")
    assert "schemes" in r.tick()
    assert log == [date(2026, 10, 30)]


def test_universe_refresh_skipped_after_restart_when_already_done(ctx, runner_at, monkeypatch):
    from panel.funds import screen

    started = []
    monkeypatch.setattr("panel.funds.screen.start_market_refresh", lambda c: started.append(1) or True)
    with ctx.lock:  # today's after-close refresh finished before the app restarted
        ctx.conn.execute("INSERT INTO source_status (source, last_success_at) VALUES (?, ?)",
                         (screen.MARKET_KEY, "2026-10-30T15:35:00"))
        ctx.conn.commit()
    r = runner_at("2026-10-30T15:40:00")  # a fresh runner: nothing in memory
    assert "universe" not in r.tick()
    assert started == []


def test_universe_refresh_runs_when_only_a_pre_close_refresh_exists(ctx, runner_at, monkeypatch):
    from panel.funds import screen

    started = []
    monkeypatch.setattr("panel.funds.screen.start_market_refresh", lambda c: started.append(1) or True)
    with ctx.lock:  # a manual refresh in the morning does not count as the after-close pull
        ctx.conn.execute("INSERT INTO source_status (source, last_success_at) VALUES (?, ?)",
                         (screen.MARKET_KEY, "2026-10-30T10:00:00"))
        ctx.conn.commit()
    r = runner_at("2026-10-30T15:40:00")
    assert "universe" in r.tick()
    assert started == [1]


def test_scheme_job_passes_its_workspace(ctx, runner_at, monkeypatch):
    r, log = _scheme_runner(ctx, runner_at, monkeypatch, "2026-10-30T15:40:00")  # Friday
    seen = []
    monkeypatch.setattr("panel.funds.screen.market_refreshed",
                        lambda c, day, ws=None: seen.append(("refreshed", ws)) or True)
    monkeypatch.setattr("panel.funds.screen.universe_failed",
                        lambda c, ws=None: seen.append(("failed", ws)) or False)
    r._universe_done = (ctx.workspace_id, date(2026, 10, 30))
    assert "schemes" in r.tick()
    assert seen == [("refreshed", ctx.workspace_id), ("failed", ctx.workspace_id)]

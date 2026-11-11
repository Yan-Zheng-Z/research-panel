"""Background jobs: intraday quotes, fund estimates, post-close update, calendar,
daily market-wide fund refresh.

One daemon thread runs `tick()` every few seconds; jobs run serially inside it. The
runner caches nothing from `ctx` (connection / workspace are read fresh each tick) and
the services it calls guard their own writes against a workspace switch.
"""

import logging
import threading
from collections.abc import Callable
from datetime import date, datetime, time, timedelta

from panel import net, settings_store
from panel.archive import datasets, snapshots
from panel.archive import service as archive_service
from panel.briefing import archive as briefing_archive
from panel.briefing import repo as briefing_repo
from panel.briefing import report_service, reports_repo
from panel.briefing import service as briefing_service
from panel.data import source as data_source
from panel.funds import screen
from panel.market import calendar as cal
from panel.monitor import alerts, portfolio_report
from panel.monitor import repo
from panel.clock import now_cn_aware, to_cn
from panel.quotes import service as quotes_service

log = logging.getLogger("panel.jobs")

TICK_SECONDS = 5.0
ESTIMATE_SECONDS = 300
POST_CLOSE_AT = time(15, 30)
POST_CLOSE_RETRY = timedelta(minutes=10)
POST_CLOSE_KEY = "job:post_close"
BRIEFING_AT = time(8, 30)
BRIEFING_RETRY = timedelta(minutes=10)
REPORT_RETRY = timedelta(minutes=10)
MIDDAY_END = time(15, 0)  # 午报只在 15:00 前生成，不补
WEEKLY_AT = time(16, 0)  # 周报 / 月报默认时间（report.weekly.time），只补当天
NAV_UPDATE_AT = time(21, 30)
NAV_RETRY = timedelta(minutes=30)
SCHEME_AT = time(15, 30)
SCHEME_RETRY = timedelta(minutes=30)


def beijing_now() -> datetime:
    return now_cn_aware()


class JobRunner:
    def __init__(self, ctx, now: Callable[[], datetime] = beijing_now):
        self.ctx = ctx
        self.now = now
        self._last_quotes: datetime | None = None
        self._last_estimates: datetime | None = None
        self._last_post_close_try: tuple[str, datetime] | None = None  # (workspace, when)
        self._last_briefing_try: tuple[str, date, datetime] | None = None
        self._last_report_try: dict[tuple[str, date, str], datetime] = {}
        self._last_nav_try: tuple[str, date, datetime] | None = None
        self._nav_done: tuple[str, date] | None = None
        self._last_scheme_try: tuple[str, date, datetime] | None = None
        self._scheme_done: tuple[str, date] | None = None
        self._universe_done: tuple[str, date] | None = None  # daily market-wide fund refresh started
        self._briefing_seen_ws: str | None = None  # workspace already given its startup run
        self._calendar_day: date | None = None
        self._post_close_done: tuple[str, date] | None = None  # (workspace, target) finished
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- lifecycle ----

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="job-runner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - never leave the loop
                log.exception("job tick failed")
            self._stop.wait(TICK_SECONDS)

    # ---- one pass ----

    def tick(self) -> list[str]:
        ctx = self.ctx
        with ctx.lock:
            if ctx.conn is None:
                return []
            ws = ctx.workspace_id
            settings = settings_store.get_all(ctx.conn)
            calendar = cal.load_calendar(ctx.conn)
            funds = quotes_service.tracked(ctx.conn, ("fund",))
            fund_tracked = bool(funds)
            last_post = _date_of(data_source.last_success(ctx.conn, POST_CLOSE_KEY))
        if not net.akshare_allowed(settings):
            return []

        done = self._post_close_done
        if done and done[0] == ws and (last_post is None or last_post < done[1]):
            last_post = done[1]
        now = self.now()
        local = to_cn(now)
        today = local.date()
        ran: list[str] = []

        def run(name: str, fn) -> None:
            ran.append(name)
            try:
                fn()
            except Exception:  # noqa: BLE001 - one failing job must not stop the others
                log.exception("job %s failed", name)

        if self._calendar_day != today:
            self._calendar_day = today
            run("calendar", lambda: self._refresh_calendar(settings))
            with ctx.lock:
                if ctx.conn is not None:
                    calendar = cal.load_calendar(ctx.conn)

        session = calendar.session(now)
        interval = timedelta(seconds=int(settings.get("refresh.intraday_seconds", 30)))
        if session == "open":
            if self._last_quotes is None or now - self._last_quotes >= interval:
                self._last_quotes = now
                run("quotes", lambda: quotes_service.refresh_quotes(ctx, today))
                self._alerts(today)
            if fund_tracked and (
                self._last_estimates is None
                or now - self._last_estimates >= timedelta(seconds=ESTIMATE_SECONDS)
            ):
                self._last_estimates = now
                run("estimates", lambda: quotes_service.refresh_estimates(ctx))

        target = self._post_close_target(calendar, local)
        if (
            (last_post is None or last_post < target)
            and (
                self._last_post_close_try is None
                or self._last_post_close_try[0] != ws
                or now - self._last_post_close_try[1] >= POST_CLOSE_RETRY
            )
        ):
            self._last_post_close_try = (ws, now)
            run("post_close", lambda: self._post_close(today, target))
            self._alerts(today)

        # 用户决定（2026-11-01）：每个工作空间打开后的第一轮就生成当天晨报
        # （周末节假日也生成）；一直开着的程序跨天后在设定时间生成。
        first_look = self._briefing_seen_ws != ws
        self._briefing_seen_ws = ws
        if (
            first_look
            or local.time() >= self._hhmm(settings, "briefing.time", BRIEFING_AT)
        ) and self._briefing_due(ws, today, now):
            self._last_briefing_try = (ws, today, now)
            run(
                "briefing",
                lambda: briefing_service.generate_in_background(
                    ctx, today.isoformat(), "auto"
                ),
            )

        if calendar.is_trading_day(today):
            t = local.time()
            midday_at = self._hhmm(settings, "report.midday.time", time(12, 10))
            close_at = self._hhmm(settings, "report.close.time", time(15, 30))
            if (
                settings.get("report.midday.enabled", True)
                and midday_at <= t < MIDDAY_END
                and self._report_due(ws, today, "midday", now)
            ):
                self._start_report(ran, ws, today, "midday", now)
            if (
                settings.get("report.close.enabled", True)
                and t >= close_at
                and self._report_due(ws, today, "close", now)
            ):
                self._start_report(ran, ws, today, "close", now)
            weekly_at = self._hhmm(settings, "report.weekly.time", WEEKLY_AT)
            for kind in portfolio_report.KINDS:  # 周五（或当周最后一个交易日）/ 当月最后一个交易日
                if (
                    t >= weekly_at
                    and portfolio_report.is_period_end(calendar, kind, today)
                    and self._report_due(ws, today, kind, now)
                ):
                    self._start_report(ran, ws, today, kind, now)
            # 收盘任务完成后，每个交易日在后台拉一次全市场基金数据（筛选 / 方案用）；
            # 今天收盘后已成功拉过（记在库里，重启后也认）就不再拉
            if (
                t >= POST_CLOSE_AT
                and last_post is not None
                and last_post >= today
                and self._universe_done != (ws, today)
            ):
                self._universe_done = (ws, today)
                if not screen.refreshed_since(ctx, datetime.combine(today, POST_CLOSE_AT), ws):
                    run("universe", lambda: screen.start_market_refresh(ctx))  # False: already running
            if t >= NAV_UPDATE_AT and funds and self._nav_due(ws, today, now):
                self._last_nav_try = (ws, today, now)
                run("nav_update", lambda: self._nav_update(ws, today, funds))
            if (
                today.weekday() == 4
                and t >= SCHEME_AT
                and self._scheme_due(ws, today, now)
            ):
                self._last_scheme_try = (ws, today, now)
                run("schemes", lambda: self._schemes(ws, today))
        return ran

    def _alerts(self, today: date) -> None:
        """Check the alert rules on the local caches, then pop the tray notices."""
        try:
            alerts.check(self.ctx, today)
            alerts.flush(self.ctx)
        except Exception:  # noqa: BLE001 - alerts never break the tick
            log.exception("alerts failed")

    def _scheme_due(self, ws: str, today: date, now: datetime) -> bool:
        if self._scheme_done == (ws, today):
            return False
        attempt = self._last_scheme_try
        if attempt is not None and attempt[0] == ws and attempt[1] == today and now - attempt[2] < SCHEME_RETRY:
            return False
        with self.ctx.lock:
            if self.ctx.workspace_id != ws or self.ctx.conn is None:
                return False
            return bool(repo.list_schemes(self.ctx.conn))

    def _schemes(self, ws: str, today: date) -> None:
        """Reuse today's background market refresh; until it has finished ok, (re)start it
        and try again after SCHEME_RETRY. Never pulls the market inside the tick."""
        if not screen.market_refreshed(self.ctx, today, ws) or screen.universe_failed(self.ctx, ws):
            screen.start_market_refresh(self.ctx)  # no-op while one is running
            return
        if alerts.check_schemes(self.ctx, today):
            self._scheme_done = (ws, today)
        alerts.flush(self.ctx)

    def _start_report(self, ran: list[str], ws: str, today: date, kind: str, now: datetime) -> None:
        self._last_report_try[(ws, today, kind)] = now
        ran.append(f"report_{kind}")
        try:
            report_service.generate_in_background(self.ctx, today.isoformat(), kind, "auto")
        except Exception:  # noqa: BLE001 - one failing job must not stop the others
            log.exception("job report_%s failed", kind)

    @staticmethod
    def _hhmm(settings: dict, key: str, default: time) -> time:
        try:
            hour, minute = str(settings.get(key, "")).split(":")
            return time(int(hour), int(minute))
        except (TypeError, ValueError):
            return default

    def _report_due(self, ws: str, today: date, kind: str, now: datetime) -> bool:
        """Same rules as `_briefing_due`, per (workspace, day, kind)."""
        for key in [k for k in self._last_report_try if k[1] != today or k[0] != ws]:
            del self._last_report_try[key]  # a new day / workspace starts clean
        last = self._last_report_try.get((ws, today, kind))
        if last is not None and now - last < REPORT_RETRY:
            return False
        day = today.isoformat()
        if report_service.is_deleted(ws, day, kind):
            return False
        with self.ctx.lock:
            if self.ctx.workspace_id != ws or self.ctx.conn is None:
                return False
            if briefing_archive.is_archived(self.ctx.conn, kind, day):
                return False
            row = reports_repo.get(self.ctx.conn, day, kind)
        if row is None:
            return True
        if row["status"] == "done":
            return False
        if row["status"] == "running":
            return report_service.status(self.ctx, day, kind)["state"] == "error"
        return True

    def _nav_due(self, ws: str, today: date, now: datetime) -> bool:
        if self._nav_done == (ws, today):
            return False
        attempt = self._last_nav_try
        if attempt is not None and attempt[0] == ws and attempt[1] == today and now - attempt[2] < NAV_RETRY:
            return False
        with self.ctx.lock:
            if self.ctx.workspace_id != ws or self.ctx.conn is None:
                return False
            row = reports_repo.get(self.ctx.conn, today.isoformat(), "close")
        if row is None or row["status"] != "done":
            return False
        content = row["content"]
        if isinstance(content, dict) and content.get("nav_updated"):
            self._nav_done = (ws, today)
            return False
        return True

    def _nav_update(self, ws: str, today: date, funds: list[dict]) -> None:
        for inst in funds:
            if self._stop.is_set():
                return
            try:
                archive_service.refresh_block(self.ctx, inst, "nav")
            except Exception:  # noqa: BLE001
                log.exception("nav refresh %s failed", inst.get("code"))
        if report_service.update_nav(self.ctx, today.isoformat()):
            self._nav_done = (ws, today)

    def _briefing_due(self, ws: str, today: date, now: datetime) -> bool:
        """Whether to start today's briefing now, honouring the Q11 retry cooldown."""
        attempt = self._last_briefing_try
        if attempt is not None and (attempt[0] != ws or attempt[1] != today):
            # A new workspace or day starts with a clean retry budget.
            self._last_briefing_try = attempt = None
        if attempt is not None and now - attempt[2] < BRIEFING_RETRY:
            return False
        if briefing_service.is_deleted(ws, today.isoformat()):
            return False  # 用户删掉了今天的晨报：本次运行不再自动生成
        with self.ctx.lock:
            if self.ctx.workspace_id != ws or self.ctx.conn is None:
                return False
            if briefing_archive.is_archived(self.ctx.conn, briefing_archive.KIND, today.isoformat()):
                return False  # 今天的晨报已归档
            row = briefing_repo.get(self.ctx.conn, today.isoformat())
        if row is None:
            return True
        if row["status"] == "done":
            return False
        if row["status"] == "running":
            # A persisted "running" row without a live in-memory run is a crashed
            # attempt; status() reports "error" for it, so today's catch-up may retry.
            return briefing_service.status(self.ctx, today.isoformat())["state"] == "error"
        return True

    @staticmethod
    def _post_close_target(calendar, local: datetime) -> date:
        """The trading day whose close data must exist by now: today once it is a
        trading day past 15:30, else the previous trading day."""
        today = local.date()
        if calendar.is_trading_day(today) and local.time() >= POST_CLOSE_AT:
            return today
        return calendar.last_trading_day(today - timedelta(days=1))

    # ---- jobs ----

    def _refresh_calendar(self, settings: dict) -> None:
        with self.ctx.lock:
            conn = self.ctx.conn
        if conn is None:
            return
        cal.refresh_calendar(conn, settings, self.ctx.lock)

    def _post_close(self, today: date, target: date) -> None:
        ctx = self.ctx
        with ctx.lock:
            if ctx.conn is None:
                return
            ws = ctx.workspace_id
            insts = quotes_service.tracked(ctx.conn, ("stock", "etf", "fund"))
        work: list[tuple[dict, str, bool]] = []  # (instrument, dataset, forced)
        for inst in insts:
            for spec in datasets.SPECS.get(inst["kind"], []):
                work.append((inst, spec.name, spec.daily))
        for name in ("index_kline", "managers"):
            work.append((datasets.market_instrument(datasets.MARKET_CODES[name]), name, True))

        attempted = failed = 0
        for inst, name, forced in work:
            if self._stop.is_set():
                return
            if not forced and not archive_service.is_stale(ctx, inst, name):
                continue
            attempted += 1
            try:
                res = archive_service.refresh_block(ctx, inst, name)
                if res.get("status") != "ok" or res.get("error"):
                    failed += 1
            except Exception:  # noqa: BLE001
                log.exception("post-close %s/%s failed", inst["code"], name)
                failed += 1
        quotes_service.refresh_quotes(ctx, today)
        if attempted and failed == attempted:
            log.warning("post-close: every dataset failed, will retry")
            return
        marked = False
        with ctx.lock:
            if ctx.workspace_id == ws and ctx.conn is not None:
                data_source.mark_success(ctx.conn, POST_CLOSE_KEY)
                self._post_close_done = (ws, target)
                marked = True
        if not marked:
            return
        # Snapshotting is best effort: its failure must not undo the success mark.
        try:
            snapshots.record_daily(ctx, target, workspace=ws)
        except Exception:  # noqa: BLE001
            log.exception("post-close snapshots failed")


def _date_of(ts: str | None) -> date | None:
    """Beijing date of a stored stamp (naive stamps are Beijing, ruling P14)."""
    if not ts:
        return None
    try:
        return to_cn(datetime.fromisoformat(ts)).date()
    except ValueError:
        return None

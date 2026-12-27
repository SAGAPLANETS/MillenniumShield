import shutil
from datetime import datetime, timedelta

from django.conf import settings
from django.utils.timezone import localtime, now

from development.collectors.step03_public_calendar import load_calendar_events
from development.step10.rest_alert_monitor import evaluate_microstructure

from ..services.events import allowed, collection_problem, transition
from ..services.market import LIVE, candles, dt, inst, stamp, summary
from ..web.models import Control, Notice, Point


def detect(asset, src, at):
    current = src == "live"
    pts = Point.objects.filter(
        asset=inst(asset),
        ts__lte=stamp(at),
        ts__gte=stamp(at - timedelta(hours=8)),
        received__lte=at,
    )
    pts = pts.filter(source__startswith="live-") if current else pts.filter(source=src)

    def series(k):
        return [
            dict(event_time=dt(x.ts).isoformat(), value=x.value)
            for x in pts.filter(kind=k).order_by("-ts")[:32]
        ][::-1]

    basis = [
        dict(price_basis=x.kind, event_time=dt(x.ts).isoformat(), price=x.value)
        for x in pts.filter(
            kind__in=["TRADE", "MARK"], ts__gte=stamp(at) - 600000
        ).order_by("-ts")[:80]
    ]
    hours = candles(asset, "1H", src, 24, at=at)
    rows = [
        dict(
            close_at=dt(b.ts + 3600000).isoformat(),
            open=b.o,
            high=b.h,
            low=b.l,
            close=b.c,
            volume=b.volume,
        )
        for b in hours
    ]
    funding = series("PREDICTED_FUNDING")
    if (
        funding
        and (at - datetime.fromisoformat(funding[-1]["event_time"])).total_seconds()
        > 1800
    ):
        funding = []
    if not funding:
        funding = series("SETTLED_FUNDING")
    r = evaluate_microstructure(rows, series("OI"), funding, at, basis_snapshots=basis)
    minute = candles(asset, "1m", src, 6, at=at)
    if (
        len(minute) == 6
        and minute[-1].ts - minute[0].ts == 300000
        and stamp(at) - minute[-1].ts <= 180000
    ):
        r["signals"].update(
            SHORT_DROP=1 - float(minute[-1].c / minute[0].c) >= 0.01,
            HIGH_VOLATILITY=float(
                max(x.h for x in minute[1:]) / min(x.l for x in minute[1:]) - 1
            )
            >= 0.02,
        )
    return r


def once():
    s = Control.read()
    t = now()
    problem = collection_problem(s, t)
    failed = problem is not None
    transition(
        "VPS",
        "SYSTEM",
        failed,
        "系统",
        problem or s.state,
        live=True,
        notify_recovery=s.enabled and s.state == "运行中",
    )
    if not s.enabled:
        return
    transition(
        "VPS",
        "DISK",
        shutil.disk_usage(settings.DATA).free < 2 * 1024**3,
        "系统",
        "磁盘检查",
        live=True,
    )
    for a in LIVE:
        latest = (
            Point.objects.filter(
                source__startswith="live-",
                asset=inst(a),
                kind="TRADE",
                ts__lte=stamp(t),
            )
            .order_by("-ts")
            .first()
        )
        if not latest:
            continue
        stale = stamp(t) - latest.ts > 180000
        transition(
            a, "GAP", stale, "系统", "数据超时" if stale else "新报价已收到", live=True
        )
        if stale or failed:
            continue
        result = detect(a, "live", t)
        flags = result["signals"]
        if (
            not result.get("last_basis_at")
            or (t - datetime.fromisoformat(result["last_basis_at"])).total_seconds()
            > 180
        ):
            flags.pop("BASIS_DISLOCATION", None)
        state = summary(a, "live")
        if state.get("fresh") and state["code"]:
            flags["TREND"] = state["code"] == "R3"
        target = s.options.get("target_" + a)
        if target and float(target) > 0:
            flags["TARGET"] = float(latest.value) >= float(target)
        for code, on in flags.items():
            level = (
                "紧急"
                if code in ("SHORT_DROP", "HIGH_VOLATILITY", "LIQUIDITY_SWEEP_TRAP")
                else "提醒"
                if code == "TARGET"
                else "警告"
            )
            transition(
                a, code, on, level, f"{float(latest.value):,.2f} USDT", live=True
            )
    from ..services.quality import sample

    sample(t)
    if allowed("提醒"):
        for ev in load_calendar_events(settings.DATA / "calendar.json"):
            until = datetime.fromisoformat(ev.scheduled_at_utc) - t
            if timedelta(0) < until <= timedelta(minutes=ev.pre_window_minutes):
                Notice.objects.get_or_create(
                    key="macro:" + ev.event_id,
                    defaults=dict(
                        text=f"【提醒】{ev.event_type} 将于 {ev.scheduled_at_utc} 公布"
                    ),
                )
    if localtime(t).hour == s.options.get("report_hour", 8) and allowed("报告"):
        from .telegram import query

        Notice.objects.get_or_create(
            key="report:" + str(localtime(t).date()),
            defaults=dict(text=query("/report")),
        )

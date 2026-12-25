from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal as D

from django.conf import settings
from django.utils.timezone import now

from development.forecast import barrier_probability as bp
from development.regime.regime_math_v2 import analyze_regime_v2
from development.step08.track_c_stress import GridPlan, evaluate_grid_stress

from ..web.models import Bar, Control, Dataset, Point

ASSETS = ("BTC", "ETH", "SOL", "XAU", "XAG")
LIVE = ASSETS[:2]
MS = {"1m": 60000, "15m": 900000, "1H": 3600000, "4H": 14400000, "1D": 86400000}


def inst(a):
    if a not in ASSETS:
        raise ValueError("未知品种")
    return a + "-USDT-SWAP"


def dt(t):
    return datetime.fromtimestamp(t / 1000, UTC)


def stamp(t):
    return int(t.timestamp() * 1000)


def human(t):
    return dt(t).astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def mode():
    s = Control.read()
    return "live" if s.enabled else "history"


def candles(a, interval="1H", src="history", n=240, basis="TRADE", at=None):
    asof = at or now()
    if interval not in MS:
        raise ValueError("周期无效")
    q = Bar.objects.filter(
        asset=inst(a),
        interval=interval,
        basis=basis,
        ts__lte=stamp(asof) - MS[interval],
    )
    if src == "live":
        q = q.filter(
            source__startswith="live-", available__lte=asof, received__lte=asof
        )
    elif src == "history":
        q = q.filter(source="history")
    elif Dataset.objects.filter(pk=src).exists():
        q = q.filter(source=src, received__lte=asof)
    else:
        raise ValueError("数据源无效")
    data = {}
    for b in q.order_by("-ts", "-rev", "-id")[: n * 2]:
        if b.ts not in data:
            data[b.ts] = b
        if len(data) >= n:
            break
    return list(reversed(data.values()))


def contiguous(rows, step):
    for i in range(len(rows) - 1, 0, -1):
        if rows[i].ts - rows[i - 1].ts != step:
            return rows[i:]
    return rows


def summary(a, src, interval="1H", at=None):
    rows = candles(a, interval, src, 240, at=at)
    if not rows:
        return dict(asset=a, empty=True, trend="暂无数据")
    end = rows[-1].ts + MS[interval]
    segment = contiguous(rows, MS[interval])
    closes = [float(b.c) for b in segment]
    ref = next((b.c for b in rows if b.ts == rows[-1].ts - 86400000), None)
    pct = round(float(rows[-1].c / ref - 1) * 100, 2) if ref else None
    r = analyze_regime_v2(closes)
    code = r.get("regime_code")
    fresh = False
    if src == "live":
        ctl = Control.read()
        fresh = bool(
            ctl.enabled
            and ctl.state == "运行中"
            and ctl.heartbeat
            and now() - ctl.heartbeat < timedelta(minutes=4)
            and 0 <= stamp(now()) - end <= MS[interval] + 120000
        )
    return dict(
        asset=a,
        ts=end,
        asof=human(end),
        price=float(rows[-1].c),
        change=pct,
        trend={"BULL": "偏强", "BEAR": "偏弱", "NEUTRAL": "中性"}[r["trend_direction"]],
        regime={
            "R1": "区间震荡",
            "R2": "趋势行情",
            "R3": "异常冲击",
            "R4": "冲击过渡",
        }.get(code, "样本不足" if r["status"] == "UNAVAILABLE" else "状态未定"),
        code=code,
        high=max(float(x.h) for x in rows[-24:]),
        low=min(float(x.l) for x in rows[-24:]),
        fresh=fresh,
        chart=[
            [b.ts, float(b.o), float(b.c), float(b.l), float(b.h), float(b.volume)]
            for b in rows
        ],
    )


def extras(a, src, cutoff):
    q = Point.objects.filter(asset=inst(a), ts__lte=cutoff)
    if src == "live":
        q = q.filter(source__startswith="live-", received__lte=dt(cutoff))
    else:
        q = q.filter(source=src)
    data = []
    for key, title in [
        ("TRADE", "最新成交"),
        ("MARK", "标记价格"),
        ("OI", "持仓量 · 张"),
        ("PREDICTED_FUNDING", "预测费率"),
        ("SETTLED_FUNDING", "结算费率"),
    ]:
        x = q.filter(kind=key).order_by("-ts").first()
        if x:
            data.append(
                (
                    title,
                    f"{float(x.value) * 100:.5f}%"
                    if "FUNDING" in key
                    else f"{float(x.value):,.3f}",
                    human(x.ts),
                )
            )
    return data


def latest_trade(a):
    t = now()
    p = (
        Point.objects.filter(
            source__startswith="live-",
            asset=inst(a),
            kind="TRADE",
            received__lte=t,
            ts__gte=stamp(t) - 180000,
            ts__lte=stamp(t),
        )
        .order_by("-ts")
        .first()
    )
    return p


def price_target(a, src, target, hours):
    if hours not in range(1, 169) or not 0 < target <= 1e8:
        raise ValueError("价格或期限超出范围")
    rows = contiguous(candles(a, "1H", src, 8760), MS["1H"])
    if len(rows) < max(50, hours + 1):
        raise ValueError("连续小时线不足，暂不可估算")
    bars = [
        bp.OHLCBar(
            dt(b.ts), dt(b.ts + MS["1H"]), *map(float, [b.o, b.h, b.l, b.c, b.volume])
        )
        for b in rows
    ]
    end = bars[-1].close_at_utc
    if src == "live" and (
        not summary(a, src).get("fresh") or now() - end > timedelta(minutes=62)
    ):
        raise ValueError("数据已过期，暂停实时估算")
    report = bp.estimate_one_touch_probability(
        bars,
        end,
        current_price=bars[-1].close,
        barrier_price=target,
        horizon_hours=hours,
        override_calendar_json=settings.DATA / "calendar.json",
    )
    e = report["empirical"]
    coverage = report["macro_risk_window"].get("calendar_coverage") or {}
    outside = (
        not coverage.get("end_utc")
        or end + timedelta(hours=hours) > datetime.fromisoformat(coverage["end_utc"])
        or end < datetime.fromisoformat(coverage["start_utc"])
    )
    return dict(
        coverage_warning=outside,
        time=human(stamp(end)),
        price=bars[-1].close,
        prob=round(100 * report["calibrated_one_touch_prob"], 2),
        blocks=e["independent_blocks"],
        ci=[round(x * 100, 2) for x in e["wilson_95_ci_blocks"]],
        adequate=e["sample_adequate"],
        sigma=report["volatility_summary"]["sigma_daily_equiv_pct"],
        gbm=round(report["analytical_reflection_gbm"]["prob_adjusted"] * 100, 2),
        macro="未覆盖"
        if outside
        else report["macro_risk_window"].get("effective_risk_state", "—"),
        empirical=round(100 * e["independent_block_prob"], 2)
        if e["independent_block_prob"] is not None
        else None,
    )


def stress(a, args):
    plan = GridPlan(
        inst(a),
        args["side"],
        D(args["lower"]),
        D(args["upper"]),
        int(args["grids"]),
        D(args["price"]),
        D(args["margin"]),
        D(args["lev"]),
        D(args["size"]),
    )
    if not plan.lower_price < plan.reference_price < plan.upper_price:
        raise ValueError("参考价应位于网格区间内")
    return evaluate_grid_stress(plan)

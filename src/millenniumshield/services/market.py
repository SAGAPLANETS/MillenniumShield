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


def _closed_bars(a, interval, src, basis, asof):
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
    return q.order_by("-ts", "-rev", "-id")


def candles(a, interval="1H", src="history", n=240, basis="TRADE", at=None):
    q = _closed_bars(a, interval, src, basis, at or now())
    data = {}
    for b in q[: n * 2]:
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
    if interval not in MS:
        raise ValueError("周期无效")
    day_count = MS["1D"] // MS[interval]
    rows = candles(a, interval, src, max(240, day_count), at=at)
    if not rows:
        return dict(asset=a, empty=True, trend="暂无数据")
    end = rows[-1].ts + MS[interval]
    day = contiguous(rows[-day_count:], MS[interval])
    rows = rows[-240:]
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
        high_24h=max(float(x.h) for x in day) if len(day) == day_count else None,
        low_24h=min(float(x.l) for x in day) if len(day) == day_count else None,
        fresh=fresh,
        chart=[
            [b.ts, float(b.o), float(b.c), float(b.l), float(b.h), float(b.volume)]
            for b in rows
        ],
    )


def _points(a, src, cutoff):
    q = Point.objects.filter(asset=inst(a), ts__lte=cutoff)
    if src == "live":
        q = q.filter(source__startswith="live-", received__lte=dt(cutoff))
    else:
        q = q.filter(source=src)
    return q.order_by("-ts", "-id")


def extras(a, src, cutoff):
    q = _points(a, src, cutoff)
    data = []
    for key, title in [
        ("TRADE", "最新成交"),
        ("MARK", "标记价格"),
        ("OI", "持仓量 · 张"),
        ("PREDICTED_FUNDING", "预测费率"),
        ("SETTLED_FUNDING", "结算费率"),
    ]:
        x = q.filter(kind=key).first()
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


def _position_zone(pos):
    if pos is None:
        return "unknown"
    if pos <= 25:
        return "low"
    if pos >= 75:
        return "high"
    return "mid"


def cockpit_metrics(a, src, m, cutoff):
    points = _points(a, src, cutoff).values_list("value", flat=True)

    def latest(kind):
        return points.filter(kind=kind).first()

    trade, mark = latest("TRADE"), latest("MARK")
    if trade is None or mark is None:
        asof = dt(cutoff)
        bar = _closed_bars(a, "1H", src, "TRADE", asof).first()
        trade = bar.c if bar else None
        mark = (
            _closed_bars(a, "1H", src, "MARK", asof)
            .filter(ts=bar.ts, source=bar.source)
            .values_list("c", flat=True)
            .first()
            if bar else None
        )
    basis = (
        round(float((trade - mark) / mark * 10000), 2)
        if trade is not None and mark else None
    )
    funding = latest("PREDICTED_FUNDING")
    if funding is None:
        funding = latest("SETTLED_FUNDING")
    oi = latest("OI")
    treasury = (
        Point.objects.filter(asset="US10Y", kind="YIELD", ts__lte=cutoff)
        .order_by("-ts", "-id")
        .first()
    )
    high, low = m.get("high_24h", m["high"]), m.get("low_24h", m["low"])
    pos = amplitude = None
    if high is not None and low is not None and low > 0:
        amplitude = round((high - low) / low * 100, 2)
        pos = (m["price"] - low) / (high - low) * 100 if high > low else 50.0
        pos = round(max(0.0, min(100.0, pos)), 1)
    return dict(
        basis_bps=basis,
        basis_warn=basis is not None and abs(basis) >= 12,
        funding_bps=round(float(funding) * 10000, 3) if funding is not None else None,
        oi_value=f"{float(oi):,.0f}" if oi is not None else None,
        range_24h_pct=amplitude,
        pos_24h_pct=pos,
        pos_label={"low": "低位区间", "mid": "中位区间", "high": "高位区间", "unknown": "—"}[
            _position_zone(pos)
        ],
        us10y=dict(value=round(float(treasury.value), 2), date=human(treasury.ts)[:10])
        if treasury else None,
    )


def shield_posture(summary_data, cockpit_data, upcoming_events):
    """Classify one snapshot without fetching data or issuing a forecast."""
    trend = {"偏强": "bullish", "偏弱": "bearish"}.get(summary_data.get("trend"), "neutral")
    zone = _position_zone(cockpit_data.get("pos_24h_pct"))
    funding = cockpit_data.get("funding_bps")
    basis = cockpit_data.get("basis_bps")
    shorts = (funding is not None and funding <= -0.2) or (basis is not None and basis <= -10)
    longs = (funding is not None and funding >= 1.5) or (basis is not None and basis >= 12)
    # A single label cannot express opposing extremes. Keep both flags for the decision.
    sentiment = "short_crowded" if shorts else "long_crowded" if longs else "balanced"
    hazards = []
    if summary_data.get("code") == "R4":
        hazards.append("shock")
    if cockpit_data.get("basis_warn"):
        hazards.append("basis_alert")
    near_event = any(0 < event["hours"] <= 24 for event in upcoming_events)
    if near_event:
        hazards.append("event_near")

    if hazards:
        stance = "DEFENSIVE"
        reasons = hazards + ["risk_first"]
    elif trend == "neutral":
        stance = "RANGE_NEUTRAL"
        reasons = ["no_direction", "range_study"]
    else:
        bullish = trend == "bullish"
        conflicts = []
        if zone == "unknown":
            conflicts.append("missing_range")
        elif bullish and zone == "high":
            conflicts.append("at_top")
        elif not bullish and zone == "low":
            conflicts.append("at_bottom")
        if shorts and longs:
            conflicts.append("opposing")
        elif bullish and longs:
            conflicts.append("crowded_longs")
        elif not bullish and shorts:
            conflicts.append("crowded_shorts")

        if conflicts:
            stance = "CONFLICT_WAIT"
            reasons = ["uptrend" if bullish else "downtrend", *conflicts]
        else:
            stance = "BULLISH_ALIGN" if bullish else "BEARISH_ALIGN"
            reasons = ["up_room" if bullish else "down_room"]
            if funding is None and basis is None:
                reasons.append("missing_sentiment")
            else:
                reasons.append("no_long_pressure" if bullish else "no_short_pressure")

    if upcoming_events and not near_event:
        reasons.append("event_later")
    return dict(
        stance=stance,
        trend_signal=trend,
        position_zone=zone,
        sentiment=sentiment,
        risk_flag="elevated" if hazards or upcoming_events else "normal",
        reasons=reasons[:3],
    )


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


def _target_rows(a, src, hours, minimum=0):
    rows = contiguous(candles(a, "1H", src, 8760), MS["1H"])
    if len(rows) < max(minimum, hours + 1):
        raise ValueError("连续小时线不足，暂不可估算")
    end = dt(rows[-1].ts + MS["1H"])
    if src == "live" and (
        not summary(a, src).get("fresh") or now() - end > timedelta(minutes=62)
    ):
        raise ValueError("数据已过期，暂停实时估算")
    return rows


def price_target(a, src, target, hours):
    if hours not in range(1, 169) or not 0 < target <= 1e8:
        raise ValueError("价格或期限超出范围")
    rows = _target_rows(a, src, hours, minimum=50)
    bars = [
        bp.OHLCBar(
            dt(b.ts), dt(b.ts + MS["1H"]), *map(float, [b.o, b.h, b.l, b.c, b.volume])
        )
        for b in rows
    ]
    end = bars[-1].close_at_utc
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


def multi_horizon_targets(a, src, target, horizons=(24, 72, 168)):
    results = []
    for h in horizons:
        try:
            result = price_target(a, src, target, h)
        except (ValueError, ArithmeticError):
            continue
        fields = ("prob", "empirical", "gbm", "blocks", "adequate")
        results.append(dict(
            hours=h, label="7D" if h == 168 else f"{h}H",
            **{key: result[key] for key in fields},
        ))
    return results


def dual_barrier_race(a, src, target_a, target_b, hours):
    if hours not in range(1, 169) or not all(0 < t <= 1e8 for t in (target_a, target_b)):
        raise ValueError("价格或期限超出范围")
    rows = _target_rows(a, src, hours)
    cur = rows[-1].c
    a_price, b_price = D(str(target_a)), D(str(target_b))
    lower, upper = sorted((a_price, b_price))
    if not lower < cur < upper:
        return {"error": "双边赛跑要求两个目标价分别位于现价上方和下方"}

    stride = 1 if len(rows) <= 2000 else 2
    starts = range(0, len(rows) - hours, stride)
    high_first = low_first = same = neither = 0
    for i in starts:
        # Scale the barriers to each starting close before division to preserve ties.
        hi = rows[i].c * upper / cur
        lo = rows[i].c * lower / cur
        for bar in rows[i + 1 : i + 1 + hours]:
            up, down = bar.h >= hi, bar.l <= lo
            if up and down:
                same += 1
            elif up:
                high_first += 1
            elif down:
                low_first += 1
            else:
                continue
            break
        else:
            neither += 1

    def pct(count):
        return round(count * 100 / len(starts), 2)

    return dict(
        target_a=target_a, target_b=target_b, hours=hours, windows=len(starts),
        first_a_pct=pct(high_first if a_price == upper else low_first),
        first_b_pct=pct(low_first if a_price == upper else high_first),
        neither_pct=pct(neither), same_bar_pct=pct(same), cur_price=float(cur),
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

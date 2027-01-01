import calendar
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal as D
from math import isfinite, log, sqrt
from statistics import fmean, stdev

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
                    x.ts,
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
        us10y=dict(value=round(float(treasury.value), 2), ts=treasury.ts)
        if treasury else None,
    )


def structural_calendar_windows(clock):
    """Deterministic non-data risk windows (options expiry, holiday thin book, quarter-end)."""
    now_utc = clock.astimezone(UTC) if clock.tzinfo else clock.replace(tzinfo=UTC)
    windows = []

    # 1. Monthly / quarterly / year-end major options expiry (last Friday at 08:00 UTC).
    months = [(now_utc.year, now_utc.month)]
    if now_utc.month == 12:
        months.append((now_utc.year + 1, 1))
    else:
        months.append((now_utc.year, now_utc.month + 1))
    for year, month in months:
        last_day = calendar.monthrange(year, month)[1]
        expiry = datetime(year, month, last_day, 8, 0, tzinfo=UTC)
        expiry -= timedelta(days=(expiry.weekday() - 4) % 7)
        hours = (expiry - now_utc).total_seconds() / 3600
        if -2.0 <= hours <= 48.0:
            windows.append(dict(
                code="OPTIONS_EXPIRY",
                kind="期权到期",
                category="structural",
                active=hours <= 0,
                hours=max(0.0, hours),
                at=expiry,
            ))
            break

    # 2. Major US/EU holiday thin-liquidity windows.
    holiday_ranges = []
    for year in (now_utc.year - 1, now_utc.year, now_utc.year + 1):
        nov1 = datetime(year, 11, 1, 0, 0, tzinfo=UTC)
        first_thu = 1 + (3 - nov1.weekday()) % 7
        thanksgiving = datetime(year, 11, first_thu + 21, 0, 0, tzinfo=UTC)
        holiday_ranges.extend([
            (datetime(year, 7, 4, 0, 0, tzinfo=UTC), datetime(year, 7, 4, 23, 59, tzinfo=UTC)),
            (thanksgiving, thanksgiving + timedelta(days=1, hours=23, minutes=59)),
            (datetime(year, 12, 24, 0, 0, tzinfo=UTC), datetime(year, 12, 28, 23, 59, tzinfo=UTC)),
            (datetime(year, 12, 31, 0, 0, tzinfo=UTC), datetime(year + 1, 1, 2, 23, 59, tzinfo=UTC)),
        ])
    for start, end in holiday_ranges:
        if start <= now_utc <= end:
            windows.append(dict(
                code="HOLIDAY_THIN_BOOK",
                kind="欧美假期薄盘窗口",
                category="structural",
                active=True,
                hours=0.0,
                at=end,
            ))
            break
        hours = (start - now_utc).total_seconds() / 3600
        if 0 < hours <= 48.0:
            windows.append(dict(
                code="HOLIDAY_THIN_BOOK",
                kind="欧美假期薄盘窗口",
                category="structural",
                active=False,
                hours=hours,
                at=start,
            ))
            break

    # 3. Quarter-end / year-end close window (+/-6h around 00:00 UTC close, alerted 24h prior).
    for year in (now_utc.year - 1, now_utc.year, now_utc.year + 1):
        found = False
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            close_at = datetime(year, month, day, 0, 0, tzinfo=UTC) + timedelta(days=1)
            win_start = close_at - timedelta(hours=6)
            win_end = close_at + timedelta(hours=6)
            if win_start <= now_utc <= win_end:
                windows.append(dict(
                    code="QUARTER_END_CLOSE",
                    kind="季末/年末收盘窗口",
                    category="structural",
                    active=True,
                    hours=0.0,
                    at=close_at,
                ))
                found = True
                break
            hours = (close_at - now_utc).total_seconds() / 3600
            if 0 < hours <= 24.0:
                windows.append(dict(
                    code="QUARTER_END_CLOSE",
                    kind="季末/年末收盘窗口",
                    category="structural",
                    active=False,
                    hours=hours,
                    at=close_at,
                ))
                found = True
                break
        if found:
            break

    return sorted(windows, key=lambda item: (not item["active"], item["hours"]))


def shield_posture(summary_data, cockpit_data, upcoming_events):
    """Classify one snapshot without fetching data or issuing a forecast."""
    trend = {"偏强": "bullish", "偏弱": "bearish"}.get(summary_data.get("trend"), "neutral")
    zone = _position_zone(cockpit_data.get("pos_24h_pct"))
    funding = cockpit_data.get("funding_bps")
    basis = cockpit_data.get("basis_bps")
    change = summary_data.get("change")
    shorts = (funding is not None and funding <= -0.2) or (basis is not None and basis <= -10)
    longs = (funding is not None and funding >= 1.5) or (basis is not None and basis >= 12)
    price_rising = (change is not None and change >= 1.0) or trend == "bullish"
    spot_squeeze = bool(
        price_rising
        and basis is not None and basis <= -3.5
        and funding is not None and funding <= 0.5
    )
    # A single label cannot express opposing extremes. Keep both flags for the decision.
    sentiment = (
        "short_crowded" if shorts
        else "long_crowded" if longs
        else "spot_squeeze" if spot_squeeze
        else "balanced"
    )
    macro_events = [event for event in upcoming_events if event.get("category") != "structural"]
    structural_events = [
        event for event in upcoming_events
        if event.get("category") == "structural"
        and (event.get("active") or 0 < event["hours"] <= 48)
    ]
    hazards = []
    if summary_data.get("code") == "R4":
        hazards.append("shock")
    if cockpit_data.get("basis_warn"):
        hazards.append("basis_alert")
    near_event = any(0 < event["hours"] <= 24 for event in macro_events)
    if near_event:
        hazards.append("event_near")

    if hazards:
        stance = "DEFENSIVE"
        reasons = hazards + ["risk_first"]
    elif trend == "neutral":
        stance = "RANGE_NEUTRAL"
        reasons = ["no_direction", "spot_squeeze_guard" if spot_squeeze else "range_study"]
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
            if spot_squeeze:
                reasons.append("spot_squeeze_guard")
        else:
            stance = "BULLISH_ALIGN" if bullish else "BEARISH_ALIGN"
            reasons = ["up_room" if bullish else "down_room"]
            if spot_squeeze:
                reasons.append("spot_squeeze_guard")
            elif funding is None and basis is None:
                reasons.append("missing_sentiment")
            else:
                reasons.append("no_long_pressure" if bullish else "no_short_pressure")

    if macro_events and not near_event:
        reasons.append("event_later")
    if structural_events and not hazards:
        reasons.append("anomaly_window")
    return dict(
        stance=stance,
        trend_signal=trend,
        position_zone=zone,
        sentiment=sentiment,
        spot_squeeze=spot_squeeze,
        anomaly_window=bool(structural_events),
        risk_flag="elevated" if hazards or macro_events or structural_events else "normal",
        reasons=reasons[:3],
    )


_WEATHER = {
    "BULLISH_ALIGN": "sunny_up",
    "RANGE_NEUTRAL": "cloudy_range",
    "BEARISH_ALIGN": "overcast_down",
    "CONFLICT_WAIT": "wind_conflict",
    "DEFENSIVE": "storm_defensive",
}


def _sigma(rows, periods):
    """Sample volatility of close-to-close log returns, scaled to periods."""
    closes = [float(row.c) for row in rows]
    returns = [log(b / a) for a, b in zip(closes, closes[1:])]
    return stdev(returns) * sqrt(periods) * 100


def _price_box(rows):
    low = min(float(row.l) for row in rows)
    high = max(float(row.h) for row in rows)
    pos = (float(rows[-1].c) - low) * 100 / (high - low) if high > low else 50
    return dict(low=low, high=high, position_pct=round(pos, 1))


def _climate(asset, src, clock, end):
    # Never stitch resolutions together or use a bar closing after the hourly snapshot.
    candidates = []
    for interval, per_day in (("1D", 1), ("4H", 6)):
        step = MS[interval]
        rows = candles(asset, interval, src, 30 * per_day + 2, at=clock)
        rows = contiguous([b for b in rows if b.ts + step <= end], step)
        if len(rows) < 14 * per_day + 1 or end - (rows[-1].ts + step) >= step:
            continue
        if any(not 0 < b.l <= b.c <= b.h for b in rows):
            continue
        candidates.append((len(rows) // per_day, interval, per_day, rows))
        if len(rows) >= 30 * per_day:
            break
    if not candidates:
        return dict(weather="unavailable", sigma_pct=None)

    days, interval, n, rows = max(candidates, key=lambda item: item[0])
    boxes = {d: _price_box(rows[-d * n:]) for d in (7, 14, 30) if days >= d}
    slow_days = 25 if days >= 25 else 14
    fast = fmean(float(b.c) for b in rows[-7 * n:])
    slow = fmean(float(b.c) for b in rows[-slow_days * n:])
    spread = (fast / slow - 1) * 100
    daily7 = _sigma(rows[-7 * n - 1:], n)
    daily14 = _sigma(rows[-14 * n - 1:], n)
    # Require a material MA gap and confirmation from the 14-day range.
    threshold = max(0.5, daily14 * 0.5)
    position = boxes[14]["position_pct"]
    if max(daily7, daily14) >= 6:
        weather = "storm_defensive"
    elif spread >= threshold and position >= 50:
        weather = "sunny_up"
    elif spread <= -threshold and position <= 50:
        weather = "overcast_down"
    else:
        weather = "cloudy_range"
    return dict(
        weather=weather, interval=interval, boxes=boxes, slow_days=slow_days,
        ma_fast=round(fast, 2), ma_slow=round(slow, 2),
        ma_spread_pct=spread, daily_7d_pct=daily7, daily_14d_pct=daily14,
        sigma_pct=daily14 * sqrt(14), asof=rows[-1].ts + MS[interval],
    )


def _weather_relation(short, long, posture):
    if "unavailable" in (short, long):
        return "insufficient"
    if short == long:
        return "aligned"
    if "storm_defensive" in (short, long):
        return "risk_split"
    if short == "wind_conflict":
        if long == "overcast_down" and posture.get("position_zone") == "low":
            return "low_conflict"
        if long == "sunny_up" and posture.get("position_zone") == "high":
            return "high_conflict"
        return "mixed"
    if "cloudy_range" in (short, long):
        return "mixed"
    return "divergent"


def _post_event_rebound(rows, recent_events):
    """Detect exhaustion rebound risk 1-4h after FOMC/CPI/PCE without breaking prior 12h low."""
    if not recent_events or len(rows) < 13:
        return None
    for event in recent_events:
        ev_at = event.get("at")
        if not isinstance(ev_at, datetime):
            continue
        ev_ms = stamp(ev_at)
        # Only bars fully closed at or before the release belong to the pre-event baseline.
        pre_bars = [
            b for b in rows
            if ev_ms - 12 * MS["1H"] <= b.ts and b.ts + MS["1H"] <= ev_ms
        ]
        post_bars = [b for b in rows if b.ts + MS["1H"] > ev_ms]
        if len(pre_bars) < 6 or not post_bars:
            continue
        pre_low = min(float(b.l) for b in pre_bars)
        pre_high = max(float(b.h) for b in pre_bars)
        pre_mid = (pre_low + pre_high) / 2
        post_low = min(float(b.l) for b in post_bars)
        latest_close = float(post_bars[-1].c)
        if post_low >= pre_low and latest_close >= pre_mid:
            return dict(
                kind=event.get("kind", "FOMC"),
                hours_ago=round(float(event.get("hours_ago", 1.0)), 1),
            )
    return None


def _structure_pulse(rows):
    """Derive 1H volume spike, 4H-ago vs now 24H position, watch levels, and scenario branches."""
    if len(rows) < 24 or any(not 0 < b.l <= b.c <= b.h for b in rows[-24:]):
        return None
    last24 = rows[-24:]
    low24 = min(float(b.l) for b in last24)
    high24 = max(float(b.h) for b in last24)
    span = high24 - low24
    c_now = float(rows[-1].c)
    c_4h = float(rows[-5].c)
    pos_now = round(max(0.0, min(100.0, (c_now - low24) / span * 100)), 1) if span > 0 else 50.0
    pos_4h = round(max(0.0, min(100.0, (c_4h - low24) / span * 100)), 1) if span > 0 else 50.0
    delta_4h = round((c_now / c_4h - 1) * 100, 2) if c_4h > 0 else 0.0

    last_bar, prev_bar = rows[-1], rows[-2]
    vol_last, vol_prev = float(last_bar.volume), float(prev_bar.volume)
    prior_vols = [float(b.volume) for b in last24[:-1] if float(b.volume) > 0]
    vol_avg = fmean(prior_vols) if prior_vols else 0.0
    ratio_prev = round(vol_last / vol_prev, 1) if vol_prev > 0 else None
    ratio_avg = round(vol_last / vol_avg, 1) if vol_avg > 0 else None
    o, h, l, c = float(last_bar.o), float(last_bar.h), float(last_bar.l), float(last_bar.c)
    amp_pct = round((h - l) / o * 100, 2) if o > 0 else 0.0
    bar_dir = "up" if c >= o else "down"
    spike = bool(
        (ratio_prev is not None and ratio_prev >= 3.0)
        or (ratio_avg is not None and ratio_avg >= 3.0)
    )
    volume_spike = (
        dict(
            ratio_prev=ratio_prev if ratio_prev is not None else ratio_avg,
            ratio_avg=ratio_avg if ratio_avg is not None else ratio_prev,
            amp_pct=amp_pct,
            direction=bar_dir,
            bar_ts=last_bar.ts,
        )
        if spike
        else None
    )

    prior20 = last24[:-4]
    prior_low = min(float(b.l) for b in prior20)
    prior_high = max(float(b.h) for b in prior20)
    if c_now < prior_low:
        breakout = "down"
        levels = [("lv_low_watch", low24), ("lv_box_low", prior_low), ("lv_box_high", prior_high)]
        branches = [
            ("br_dn_cont", dict(low=f"{low24:,.2f}")),
            ("br_dn_weak", dict(low=f"{low24:,.2f}", box_low=f"{prior_low:,.2f}")),
            ("br_dn_reclaim", dict(box_low=f"{prior_low:,.2f}")),
        ]
    elif c_now > prior_high:
        breakout = "up"
        levels = [("lv_high_watch", high24), ("lv_box_high", prior_high), ("lv_box_low", prior_low)]
        branches = [
            ("br_up_cont", dict(high=f"{high24:,.2f}")),
            ("br_up_pullback", dict(high=f"{high24:,.2f}", box_high=f"{prior_high:,.2f}")),
            ("br_up_fail", dict(box_high=f"{prior_high:,.2f}")),
        ]
    else:
        breakout = "range"
        mid24 = (low24 + high24) / 2
        levels = [("lv_range_low", low24), ("lv_range_mid", mid24), ("lv_range_high", high24)]
        branches = [
            ("br_rg_dn", dict(low=f"{low24:,.2f}")),
            ("br_rg_hold", dict(low=f"{low24:,.2f}", high=f"{high24:,.2f}")),
            ("br_rg_up", dict(high=f"{high24:,.2f}")),
        ]

    if breakout == "down" and (volume_spike or delta_4h <= -1.5):
        pace_1_4h = "pace_dn_vol"
    elif breakout == "up" and (volume_spike or delta_4h >= 1.5):
        pace_1_4h = "pace_up_vol"
    elif breakout == "down":
        pace_1_4h = "pace_dn_mild"
    elif breakout == "up":
        pace_1_4h = "pace_up_mild"
    else:
        pace_1_4h = "pace_range"

    return dict(
        pos_now_pct=pos_now,
        pos_4h_ago_pct=pos_4h,
        delta_4h_pct=delta_4h,
        volume_spike=volume_spike,
        breakout=breakout,
        pace_1_4h=pace_1_4h,
        levels=levels,
        branches=branches,
    )


def _fmt_mins(total_minutes):
    h, m = divmod(max(1, int(total_minutes)), 60)
    return f"{h}h{m:02d}m" if h else f"{m}m"


def intraday_pulse(asset, src, clock, cockpit_data, cutoff=None):
    """Detect 15m volume-probe turning points, 1H funding acceleration, and candle close countdowns."""
    now_utc = clock.astimezone(UTC) if clock.tzinfo else clock.replace(tzinfo=UTC)
    sec_day = now_utc.hour * 3600 + now_utc.minute * 60 + now_utc.second
    mins_4h = max(1, (4 * 3600 - (sec_day % (4 * 3600)) + 59) // 60)
    mins_1d = max(1, (24 * 3600 - sec_day + 59) // 60)

    turn = None
    rows15 = contiguous(candles(asset, "15m", src, 6, at=now_utc), MS["15m"])
    if len(rows15) >= 4 and all(0 < b.l <= b.c <= b.h for b in rows15[-4:]):
        win = rows15[-4:]
        last = win[-1]
        last_vol = float(last.volume)
        # Check for an earlier volume-spike low probe followed by shrinking-volume bounce.
        low_bar = min(win[:-1], key=lambda b: float(b.l))
        low_others = [float(b.volume) for b in win if b is not low_bar and float(b.volume) > 0]
        if (
            low_others
            and float(low_bar.volume) >= 1.8 * fmean(low_others)
            and last_vol <= 0.65 * float(low_bar.volume)
            and float(last.c) > float(low_bar.c)
        ):
            drop = round((1 - last_vol / float(low_bar.volume)) * 100)
            turn = dict(
                key="ip_probe_low",
                params=dict(low=f"{float(low_bar.l):,.2f}", cur=f"{float(last.c):,.2f}", drop=drop),
            )
        else:
            high_bar = max(win[:-1], key=lambda b: float(b.h))
            high_others = [float(b.volume) for b in win if b is not high_bar and float(b.volume) > 0]
            if (
                high_others
                and float(high_bar.volume) >= 1.8 * fmean(high_others)
                and last_vol <= 0.65 * float(high_bar.volume)
                and float(last.c) < float(high_bar.c)
            ):
                drop = round((1 - last_vol / float(high_bar.volume)) * 100)
                turn = dict(
                    key="ip_probe_high",
                    params=dict(high=f"{float(high_bar.h):,.2f}", cur=f"{float(last.c):,.2f}", drop=drop),
                )

    funding_delta = None
    funding_shift = None
    cur_funding = cockpit_data.get("funding_bps")
    if cur_funding is not None:
        ref_ms = cutoff if cutoff is not None else stamp(now_utc)
        pts = Point.objects.filter(
            asset=inst(asset),
            kind__in=("PREDICTED_FUNDING", "SETTLED_FUNDING"),
            ts__lte=ref_ms - 45 * 60 * 1000,
            ts__gte=ref_ms - 180 * 60 * 1000,
        )
        pts = pts.filter(source__startswith="live-") if src == "live" else pts.filter(source=src)
        prev_val = pts.order_by("-ts", "-id").values_list("value", flat=True).first()
        if prev_val is not None:
            prev_bps = round(float(prev_val) * 10000, 3)
            funding_delta = round(cur_funding - prev_bps, 3)
            if cur_funding <= -0.2 and funding_delta <= -0.08:
                funding_shift = dict(
                    key="ip_fund_shorts",
                    params=dict(prev=f"{prev_bps:+.3f}", cur=f"{cur_funding:+.3f}"),
                )
            elif cur_funding >= 1.2 and funding_delta >= 0.15:
                funding_shift = dict(
                    key="ip_fund_longs",
                    params=dict(prev=f"{prev_bps:+.3f}", cur=f"{cur_funding:+.3f}"),
                )

    return dict(
        mins_4h=mins_4h,
        mins_1d=mins_1d,
        countdown_4h=_fmt_mins(mins_4h),
        countdown_1d=_fmt_mins(mins_1d),
        countdown_urgent=mins_1d <= 30 or mins_4h <= 15,
        turn=turn,
        funding_delta_bps=funding_delta,
        funding_shift=funding_shift,
    )


def plain_verdict(summary_data, cockpit_data, posture, forecast):
    """Build a blunt, plain-language objective risk verdict with concrete numbers."""
    short = forecast.get("short", {})
    long = forecast.get("long", {})
    stance = posture.get("stance", "RANGE_NEUTRAL")
    zone = posture.get("position_zone", "unknown")
    sentiment = posture.get("sentiment", "balanced")
    squeeze = bool(posture.get("spot_squeeze") or short.get("spot_squeeze"))
    anomaly = bool(posture.get("anomaly_window") or short.get("anomaly_window"))
    rebound = short.get("post_event_rebound")
    near_macro = "event_near" in posture.get("reasons", ())
    long_weather = long.get("weather", "unavailable")

    if stance == "DEFENSIVE":
        headline, tone = "verdict_high_risk", "danger"
    elif squeeze or rebound:
        headline, tone = "verdict_squeeze_warn", "warn"
    elif long_weather == "sunny_up" and (zone == "high" or stance == "CONFLICT_WAIT"):
        headline, tone = "verdict_conflict_top", "warn"
    elif long_weather == "overcast_down" and (zone == "low" or stance == "CONFLICT_WAIT"):
        headline, tone = "verdict_conflict_bottom", "warn"
    elif long_weather == "sunny_up" or stance == "BULLISH_ALIGN":
        headline, tone = "verdict_bull_trend", "bull"
    elif long_weather == "overcast_down" or stance == "BEARISH_ALIGN":
        headline, tone = "verdict_bear_trend", "bear"
    elif anomaly:
        headline, tone = "verdict_anomaly_chop", "warn"
    else:
        headline, tone = "verdict_range", "neutral"

    boxes = long.get("boxes") or {}
    box_days = 30 if 30 in boxes else 14 if 14 in boxes else 7 if 7 in boxes else None
    box = boxes.get(box_days) if box_days else None
    box_low = f"{box['low']:,.2f}" if box else "—"
    box_high = f"{box['high']:,.2f}" if box else "—"

    bullets = []
    pulse = forecast.get("pulse")
    if pulse and pulse.get("volume_spike"):
        vs = pulse["volume_spike"]
        key = "vb_vol_spike_up" if vs["direction"] == "up" else "vb_vol_spike_down"
        bullets.append((
            key,
            dict(
                r_prev=f"{vs['ratio_prev']:.1f}",
                r_avg=f"{vs['ratio_avg']:.1f}",
                amp=f"{vs['amp_pct']:.2f}",
            ),
        ))
    if long_weather != "unavailable" and long.get("ma_fast") is not None and long.get("ma_slow") is not None:
        spread = long["ma_spread_pct"]
        params = dict(
            fast=f"{long['ma_fast']:,.2f}",
            slow=f"{long['ma_slow']:,.2f}",
            slow_days=long.get("slow_days", 25),
            spread=f"{spread:+.2f}%",
        )
        if spread >= 0.5:
            bullets.append(("vb_ma_up", params))
        elif spread <= -0.5:
            bullets.append(("vb_ma_down", params))
        else:
            bullets.append(("vb_ma_flat", params))

    if squeeze:
        bullets.append((
            "vb_squeeze",
            dict(
                basis=f"{cockpit_data['basis_bps']:+.2f}" if cockpit_data.get("basis_bps") is not None else "—",
                funding=f"{cockpit_data['funding_bps']:+.3f}" if cockpit_data.get("funding_bps") is not None else "—",
            ),
        ))
    elif sentiment == "short_crowded":
        bullets.append(("vb_short_crowd", {}))
    elif sentiment == "long_crowded":
        bullets.append(("vb_long_crowd", {}))

    if rebound:
        bullets.append(("vb_rebound", dict(hours=rebound["hours_ago"])))
    if near_macro:
        bullets.append(("vb_macro_near", {}))
    if anomaly:
        bullets.append(("vb_anomaly", {}))

    pos = cockpit_data.get("pos_24h_pct")
    if pos is not None and box_days:
        pos_params = dict(pos=f"{pos:.1f}", box_days=box_days, box_low=box_low, box_high=box_high)
        if zone == "high":
            bullets.append(("vb_pos_high", pos_params))
        elif zone == "low":
            bullets.append(("vb_pos_low", pos_params))
        else:
            bullets.append(("vb_pos_mid", pos_params))

    redlines = []
    if box_days and (long_weather == "sunny_up" or squeeze):
        redlines.append(("vr_no_tight_short", dict(box_days=box_days, box_high=box_high)))
    if box_days and long_weather == "overcast_down":
        redlines.append(("vr_no_tight_long", dict(box_days=box_days, box_low=box_low)))
    if anomaly or stance == "DEFENSIVE" or zone in ("high", "low") or not redlines:
        redlines.append(("vr_wide_low_lev", {}))

    # Strict 5-gate action posture with hard veto + explicit invalidation line.
    trend = posture.get("trend_signal", "neutral")
    funding = cockpit_data.get("funding_bps")
    breakout = pulse["breakout"] if pulse else "range"
    vs = pulse.get("volume_spike") if pulse else None
    max_vol_ratio = max(vs["ratio_prev"] or 0, vs["ratio_avg"] or 0) if vs else 0.0
    shock_break = bool(vs and max_vol_ratio >= 5.0 and breakout in ("up", "down"))

    if stance == "DEFENSIVE" or shock_break:
        action_key, action_tone = "ah_veto_shock", "danger"
    elif (trend == "bearish" or breakout == "down" or long_weather == "overcast_down") and (
        zone == "low" or sentiment == "short_crowded" or squeeze or rebound
    ):
        action_key, action_tone = "ah_no_chase_short", "warn"
    elif (trend == "bullish" or breakout == "up" or long_weather == "sunny_up") and (
        zone == "high" or sentiment == "long_crowded"
    ):
        action_key, action_tone = "ah_no_chase_long", "warn"
    elif (
        long_weather == "sunny_up"
        and trend == "bullish"
        and breakout != "down"
        and pos is not None and 25.0 < pos <= 68.0
        and sentiment != "long_crowded"
        and (funding is None or funding < 1.2)
        and not anomaly
        and not near_macro
    ):
        action_key, action_tone = "ah_follow_bull", "bull"
    elif (
        long_weather == "overcast_down"
        and trend == "bearish"
        and breakout != "up"
        and pos is not None and 32.0 <= pos < 75.0
        and sentiment != "short_crowded"
        and (funding is None or funding > -0.2)
        and not squeeze
        and not rebound
        and not anomaly
        and not near_macro
    ):
        action_key, action_tone = "ah_follow_bear", "bear"
    elif anomaly:
        action_key, action_tone = "ah_thin_wait", "warn"
    else:
        action_key, action_tone = "ah_range_wait", "neutral"

    invalidation = None
    if pulse and pulse.get("levels"):
        lv_map = dict(pulse["levels"])
        if breakout == "down" and "lv_box_low" in lv_map:
            invalidation = ("inv_down", dict(level=f"{lv_map['lv_box_low']:,.2f}"))
        elif breakout == "up" and "lv_box_high" in lv_map:
            invalidation = ("inv_up", dict(level=f"{lv_map['lv_box_high']:,.2f}"))
        elif long_weather == "sunny_up" and "lv_range_low" in lv_map:
            invalidation = ("inv_range_bull", dict(level=f"{lv_map['lv_range_low']:,.2f}"))
        elif long_weather == "overcast_down" and "lv_range_high" in lv_map:
            invalidation = ("inv_range_bear", dict(level=f"{lv_map['lv_range_high']:,.2f}"))
        elif "lv_range_low" in lv_map and "lv_range_high" in lv_map:
            invalidation = (
                "inv_range_both",
                dict(low=f"{lv_map['lv_range_low']:,.2f}", high=f"{lv_map['lv_range_high']:,.2f}"),
            )

    return dict(
        headline=headline,
        tone=tone,
        action_key=action_key,
        action_tone=action_tone,
        invalidation=invalidation,
        bullets=bullets[:4],
        redlines=redlines[:2],
    )


def multi_horizon_forecast(asset, src, short_posture, upcoming, *, at=None, recent_events=None):
    """Two descriptive horizons. All volatility and position values are percentages."""
    clock = at or now()
    rows = contiguous(candles(asset, "1H", src, 73, at=clock), MS["1H"])
    end = rows[-1].ts + MS["1H"] if rows else stamp(clock)
    price = float(rows[-1].c) if rows else None
    macro_events = [e for e in upcoming if e.get("category") != "structural"]
    structural_events = [
        e for e in upcoming
        if e.get("category") == "structural" and (e.get("active") or 0 < e["hours"] <= 48)
    ]
    short = dict(
        weather="unavailable",
        sigma_pct=None,
        events=len(upcoming),
        anomaly_window=bool(structural_events),
        spot_squeeze=bool(short_posture.get("spot_squeeze")),
        post_event_rebound=None,
    )
    if len(rows) >= 49 and all(0 < b.l <= b.c <= b.h for b in rows):
        weather = _WEATHER[short_posture["stance"]]
        if any(0 < event["hours"] <= 24 for event in macro_events):
            weather = "storm_defensive"
        short.update(
            weather=weather, sigma_pct=_sigma(rows, 48), hours=len(rows) - 1,
            position_pct=_price_box(rows[-24:])["position_pct"],
            post_event_rebound=_post_event_rebound(rows, recent_events),
        )
    long = _climate(asset, src, clock, end)
    pulse = _structure_pulse(rows)
    return dict(
        asset=asset, source=src, price=price, short=short, long=long, pulse=pulse,
        relation=_weather_relation(short["weather"], long["weather"], short_posture),
    )


def grid_drafts(asset, src, forecast):
    """Offline reference bands. Spacing is reported after count and price rounding."""
    if (asset, src) != (forecast["asset"], forecast["source"]):
        raise ValueError("数据源无效")
    price = forecast["price"]
    result = {"short": [], "long": []}
    for horizon, drafts in result.items():
        data = forecast[horizon]
        sigma = data["sigma_pct"]
        if not price or not sigma or not isfinite(sigma) or sigma <= 0:
            continue
        short = horizon == "short"
        weather = data["weather"]
        anomaly = bool(short and data.get("anomaly_window"))
        squeeze = bool(short and data.get("spot_squeeze"))
        side = {"sunny_up": "long", "overcast_down": "short"}.get(weather, "neutral")
        if squeeze and side == "short":
            side = "neutral"
        bias = {"long": 0.10, "short": -0.10, "neutral": 0}[side]
        caution = weather in ("wind_conflict", "storm_defensive")
        # (style, sigma multiplier, target spacing in percent, leverage)
        if short:
            reg_lev = 2 if (caution or squeeze) else 3
            def_lev = 2
            if anomaly:
                reg_lev = max(1, reg_lev - 1) if reg_lev == 3 else min(reg_lev, 2)
                def_lev = max(1, def_lev - 1)
            styles = (("regular", 1.1, 0.7, reg_lev), ("defensive", 1.8, 0.85, def_lev))
        else:
            styles = (("regular", 1.3, 1.7, 1 if caution else 2), ("wide", 2.0, 2.4, 1))
            boxes = data["boxes"]
            recent, outer = boxes[14], boxes.get(30, boxes[14])
            # Clamp the common scale, preserving the wider stress band.
            floor = 0.35 * (recent["high"] - recent["low"]) / price * 100
            ceiling = (outer["high"] - outer["low"]) / price * 100
            sigma = min(max(sigma, floor), ceiling)
        width_scale = 1.25 if anomaly else 1.0
        upper_guard = 1.20 if squeeze else 1.0
        for style, multiplier, spacing, leverage in styles:
            radius = min(0.85, multiplier * width_scale * sigma / 100)
            lower_radius = min(0.85, radius * (1 - bias))
            upper_radius = min(0.85, radius * (1 + bias) * upper_guard)
            lower = round(price * (1 - lower_radius), 2)
            upper = round(price * (1 + upper_radius), 2)
            if not 0 < lower < price < upper:
                continue
            width = (upper - lower) / price * 100
            count = max(10 if short else 12, min(40 if short else 50, round(width / spacing)))
            drafts.append(dict(
                style=style, direction=side, lower=lower, upper=upper, leverage=leverage,
                grids=count, spacing_pct=width / count, width_pct=width,
            ))
    return result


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
        time=stamp(end),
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

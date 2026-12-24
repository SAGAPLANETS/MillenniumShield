#!/usr/bin/env python3
"""Reproducible empirical statistics generator for MillenniumShield v1.0 Knowledge Base.

Reads strictly from the local read-only SQLite research database
(`okx_multiyear_2017_2026.sqlite`, zero network calls, pure Python stdlib)
and outputs every empirical table cited across Knowledge Base Chapters 01-06.

Epistemic note:
  All statistics reported here are in-sample descriptive measurements or
  falsification checks. They do NOT establish live predictive edge and do NOT
  generate trading signals (AUTO_TRADE = PROHIBITED).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path
import sqlite3
import statistics
from typing import Any

DEFAULT_DB = Path(
    r"H:\MillenniumShield_Unified\HISTORICAL_RESEARCH_DATA\okx_multiyear_2017_2026.sqlite"
)


def percentile(sorted_vals: list[float], p: float) -> float:
    """Linear-interpolated percentile on an already sorted non-empty list."""
    if not sorted_vals:
        return float("nan")
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    k = (n - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def is_us_dst(utc_dt: dt.datetime) -> bool:
    """Return True if utc_dt falls inside US Daylight Saving Time (2007+ rules).

    US DST starts 2nd Sunday in March at 02:00 EST (= 07:00 UTC) and ends
    1st Sunday in November at 02:00 EDT (= 06:00 UTC).
    """
    year = utc_dt.year
    # 2nd Sunday of March
    mar1 = dt.datetime(year, 3, 1, tzinfo=dt.timezone.utc)
    first_sun_mar = 1 + (6 - mar1.weekday()) % 7
    dst_start = dt.datetime(year, 3, first_sun_mar + 7, 7, 0, tzinfo=dt.timezone.utc)
    # 1st Sunday of November
    nov1 = dt.datetime(year, 11, 1, tzinfo=dt.timezone.utc)
    first_sun_nov = 1 + (6 - nov1.weekday()) % 7
    dst_end = dt.datetime(year, 11, first_sun_nov, 6, 0, tzinfo=dt.timezone.utc)
    return dst_start <= utc_dt < dst_end


def pearson_corr(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3 or n != len(ys):
        return float("nan")
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0.0 or dy == 0.0:
        return float("nan")
    return num / (dx * dy)


def open_readonly(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def compute_sample_coverage(con: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {"candles": {}, "mark_index_candles": {}, "joins": {}}
    for inst, bar in [
        ("BTC-USDT-SWAP", "1H"),
        ("ETH-USDT-SWAP", "1H"),
        ("SOL-USDT-SWAP", "1H"),
        ("BTC-USDT", "1H"),
        ("ETH-USDT", "1H"),
        ("BTC-USDT", "1D"),
        ("ETH-USDT", "1D"),
        ("XAU-USDT-SWAP", "1D"),
        ("XAU-USDT-SWAP", "1H"),
        ("XAG-USDT-SWAP", "1D"),
        ("XAG-USDT-SWAP", "1H"),
    ]:
        row = con.execute(
            "SELECT COUNT(*), MIN(open_utc), MAX(open_utc) FROM candles WHERE instrument=? AND bar=?",
            (inst, bar),
        ).fetchone()
        out["candles"][f"{inst} {bar}"] = {
            "count": row[0],
            "min_utc": row[1],
            "max_utc": row[2],
        }

    for kind, inst, bar in [
        ("INDEX", "BTC-USDT", "1H"),
        ("INDEX", "ETH-USDT", "1H"),
        ("MARK", "BTC-USDT-SWAP", "1H"),
        ("MARK", "ETH-USDT-SWAP", "1H"),
    ]:
        row = con.execute(
            "SELECT COUNT(*), MIN(open_utc), MAX(open_utc) FROM mark_index_candles "
            "WHERE kind=? AND instrument=? AND bar=?",
            (kind, inst, bar),
        ).fetchone()
        out["mark_index_candles"][f"{kind} {inst} {bar}"] = {
            "count": row[0],
            "min_utc": row[1],
            "max_utc": row[2],
        }

    for asset in ("BTC", "ETH"):
        swap_inst = f"{asset}-USDT-SWAP"
        idx_inst = f"{asset}-USDT"
        r_idx = con.execute(
            "SELECT COUNT(*), MIN(c.open_utc), MAX(c.open_utc) "
            "FROM candles c INNER JOIN mark_index_candles m "
            "ON c.ts_ms = m.ts_ms AND c.bar = m.bar "
            "WHERE c.instrument=? AND c.bar='1H' AND m.kind='INDEX' AND m.instrument=?",
            (swap_inst, idx_inst),
        ).fetchone()
        r_mark = con.execute(
            "SELECT COUNT(*), MIN(c.open_utc), MAX(c.open_utc) "
            "FROM candles c INNER JOIN mark_index_candles m "
            "ON c.ts_ms = m.ts_ms AND c.bar = m.bar "
            "WHERE c.instrument=? AND c.bar='1H' AND m.kind='MARK' AND m.instrument=?",
            (swap_inst, swap_inst),
        ).fetchone()
        out["joins"][f"{asset}_SWAP_vs_INDEX_1H"] = {
            "count": r_idx[0],
            "min_utc": r_idx[1],
            "max_utc": r_idx[2],
        }
        out["joins"][f"{asset}_SWAP_vs_MARK_1H"] = {
            "count": r_mark[0],
            "min_utc": r_mark[1],
            "max_utc": r_mark[2],
        }

    r_tr = con.execute(
        "SELECT COUNT(*), MIN(obs_date), MAX(obs_date) FROM us_treasury_yields"
    ).fetchone()
    out["us_treasury_yields"] = {"count": r_tr[0], "min_date": r_tr[1], "max_date": r_tr[2]}

    r_fr = con.execute(
        "SELECT COUNT(*), MIN(funding_utc), MAX(funding_utc) FROM funding_rates"
    ).fetchone()
    out["funding_rates"] = {"count": r_fr[0], "min_utc": r_fr[1], "max_utc": r_fr[2]}
    return out


def compute_basis_stats(con: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for asset in ("BTC", "ETH"):
        swap_inst = f"{asset}-USDT-SWAP"
        idx_inst = f"{asset}-USDT"
        rows = con.execute(
            "SELECT c.ts_ms, c.open_utc, c.close, c.high, c.low, m.close "
            "FROM candles c INNER JOIN mark_index_candles m "
            "ON c.ts_ms = m.ts_ms AND c.bar = m.bar "
            "WHERE c.instrument=? AND c.bar='1H' AND m.kind='INDEX' AND m.instrument=? "
            "ORDER BY c.ts_ms ASC",
            (swap_inst, idx_inst),
        ).fetchall()

        basis_bps: list[float] = []
        ts_list: list[int] = []
        close_list: list[float] = []
        high_list: list[float] = []
        low_list: list[float] = []
        for ts_ms, _ou, sc, sh, sl, ic in rows:
            if ic > 0:
                basis_bps.append((sc - ic) / ic * 10000.0)
                ts_list.append(ts_ms)
                close_list.append(sc)
                high_list.append(sh)
                low_list.append(sl)

        sb = sorted(basis_bps)
        # Forward 24H conditional stats (strictly 24*3600*1000 ms ahead)
        ts_to_idx = {t: i for i, t in enumerate(ts_list)}
        buckets: dict[str, list[tuple[float, float]]] = {
            "deep_discount_le_-15bps": [],
            "normal_-15_to_+15bps": [],
            "high_premium_ge_+15bps": [],
        }
        for i, b in enumerate(basis_bps):
            j = ts_to_idx.get(ts_list[i] + 24 * 3600 * 1000)
            if j is None or j <= i:
                continue
            fwd_ret_pct = (close_list[j] / close_list[i] - 1.0) * 100.0
            fwd_hi = max(high_list[i + 1 : j + 1])
            fwd_lo = min(low_list[i + 1 : j + 1])
            fwd_rng_pct = (fwd_hi - fwd_lo) / close_list[i] * 100.0
            if b <= -15.0:
                key = "deep_discount_le_-15bps"
            elif b >= 15.0:
                key = "high_premium_ge_+15bps"
            else:
                key = "normal_-15_to_+15bps"
            buckets[key].append((fwd_ret_pct, fwd_rng_pct))

        cond_summary: dict[str, Any] = {}
        for k, vals in buckets.items():
            rets = [v[0] for v in vals]
            rngs = [v[1] for v in vals]
            cond_summary[k] = {
                "n": len(vals),
                "mean_fwd24h_ret_pct": round(statistics.mean(rets), 3) if rets else None,
                "median_fwd24h_ret_pct": round(statistics.median(rets), 3) if rets else None,
                "pos_rate_pct": round(100.0 * sum(1 for r in rets if r > 0) / len(rets), 2)
                if rets
                else None,
                "median_fwd24h_range_pct": round(statistics.median(rngs), 3) if rngs else None,
            }

        # Also SWAP vs MARK 1H
        rows_mark = con.execute(
            "SELECT c.close, m.close "
            "FROM candles c INNER JOIN mark_index_candles m "
            "ON c.ts_ms = m.ts_ms AND c.bar = m.bar "
            "WHERE c.instrument=? AND c.bar='1H' AND m.kind='MARK' AND m.instrument=?",
            (swap_inst, swap_inst),
        ).fetchall()
        sm_bps = sorted((sc - mc) / mc * 10000.0 for sc, mc in rows_mark if mc > 0)

        out[asset] = {
            "swap_vs_index_n": len(sb),
            "swap_vs_index_bps": {
                "min": round(sb[0], 2),
                "p1": round(percentile(sb, 1), 2),
                "p5": round(percentile(sb, 5), 2),
                "p25": round(percentile(sb, 25), 2),
                "median": round(percentile(sb, 50), 2),
                "p75": round(percentile(sb, 75), 2),
                "p95": round(percentile(sb, 95), 2),
                "p99": round(percentile(sb, 99), 2),
                "max": round(sb[-1], 2),
            },
            "swap_vs_mark_n": len(sm_bps),
            "swap_vs_mark_bps": {
                "min": round(sm_bps[0], 2),
                "p1": round(percentile(sm_bps, 1), 2),
                "median": round(percentile(sm_bps, 50), 2),
                "p99": round(percentile(sm_bps, 99), 2),
                "max": round(sm_bps[-1], 2),
            },
            "conditional_fwd24h": cond_summary,
        }
    return out


def compute_session_and_dst_stats(con: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {}
    bjt_tz = dt.timezone(dt.timedelta(hours=8))
    wd_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    for asset in ("BTC", "ETH"):
        inst = f"{asset}-USDT-SWAP"
        rows = con.execute(
            "SELECT ts_ms, open, high, low FROM candles WHERE instrument=? AND bar='1H'",
            (inst,),
        ).fetchall()

        sessions: dict[str, list[float]] = {
            "Asia_08_15": [],
            "Europe_15_20": [],
            "US_20_02": [],
            "LateNight_02_08": [],
        }
        weekdays: dict[str, list[float]] = {d: [] for d in wd_names}
        dst_hours: dict[int, list[float]] = {h: [] for h in range(24)}
        std_hours: dict[int, list[float]] = {h: [] for h in range(24)}

        for ts_ms, o, h, l in rows:
            if o <= 0:
                continue
            rng = (h - l) / o * 100.0
            utc_dt = dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=dt.timezone.utc)
            bjt_dt = utc_dt.astimezone(bjt_tz)
            hr = bjt_dt.hour
            if 8 <= hr < 15:
                sessions["Asia_08_15"].append(rng)
            elif 15 <= hr < 20:
                sessions["Europe_15_20"].append(rng)
            elif hr >= 20 or hr < 2:
                sessions["US_20_02"].append(rng)
            else:
                sessions["LateNight_02_08"].append(rng)

            weekdays[wd_names[bjt_dt.weekday()]].append(rng)
            if is_us_dst(utc_dt):
                dst_hours[hr].append(rng)
            else:
                std_hours[hr].append(rng)

        sess_summary = {
            k: {
                "n": len(v),
                "mean_rng_pct": round(statistics.mean(v), 3),
                "median_rng_pct": round(statistics.median(v), 3),
                "ge_2pct_rate_pct": round(100.0 * sum(1 for x in v if x >= 2.0) / len(v), 2),
            }
            for k, v in sessions.items()
        }
        wd_summary = {
            d: {
                "n": len(v),
                "mean_rng_pct": round(statistics.mean(v), 3),
                "median_rng_pct": round(statistics.median(v), 3),
            }
            for d, v in weekdays.items()
        }
        # Focus on US macro/open window BJT 19:00..01:00
        dst_compare: dict[str, Any] = {}
        for hr in [19, 20, 21, 22, 23, 0, 1]:
            dv = dst_hours[hr]
            sv = std_hours[hr]
            dst_compare[f"BJT_{hr:02d}h"] = {
                "dst_n": len(dv),
                "dst_mean_rng_pct": round(statistics.mean(dv), 3),
                "std_n": len(sv),
                "std_mean_rng_pct": round(statistics.mean(sv), 3),
                "diff_dst_minus_std_pct": round(statistics.mean(dv) - statistics.mean(sv), 3),
            }
        # Peak hour in DST vs Standard Time
        dst_peak_hr = max(range(24), key=lambda h: statistics.mean(dst_hours[h]))
        std_peak_hr = max(range(24), key=lambda h: statistics.mean(std_hours[h]))

        out[asset] = {
            "total_1h_bars": len(rows),
            "sessions": sess_summary,
            "weekdays": wd_summary,
            "us_dst_peak_bjt_hour": dst_peak_hr,
            "us_dst_peak_mean_rng_pct": round(statistics.mean(dst_hours[dst_peak_hr]), 3),
            "us_std_peak_bjt_hour": std_peak_hr,
            "us_std_peak_mean_rng_pct": round(statistics.mean(std_hours[std_peak_hr]), 3),
            "us_dst_vs_std_bjt_evening": dst_compare,
        }
    return out


def compute_treasury_and_macro_link(con: sqlite3.Connection) -> dict[str, Any]:
    rows = con.execute(
        "SELECT obs_date, y2y, y10y, spread_10y_2y, spread_10y_3m "
        "FROM us_treasury_yields ORDER BY obs_date ASC"
    ).fetchall()
    spreads_2y = [r[3] for r in rows if r[3] is not None]
    spreads_3m = [r[4] for r in rows if r[4] is not None]
    inv_2y_days = sum(1 for s in spreads_2y if s < 0.0)
    inv_3m_days = sum(1 for s in spreads_3m if s < 0.0)
    latest = rows[-1]

    # Map obs_date -> (y2y, y10y, spread_10y_2y)
    tr_map = {r[0]: (r[1], r[2], r[3]) for r in rows}

    # Join with BTC-USDT 1D spot daily returns
    btc_days = con.execute(
        "SELECT substr(open_utc, 1, 10) AS d, open, high, low, close "
        "FROM candles WHERE instrument='BTC-USDT' AND bar='1D' ORDER BY ts_ms ASC"
    ).fetchall()

    regime_buckets: dict[str, list[tuple[float, float]]] = {
        "inverted_lt_0": [],
        "flat_0_to_0.50": [],
        "steep_ge_0.50": [],
    }
    rate_buckets: dict[str, list[tuple[float, float]]] = {
        "low_rate_y2y_lt_2.0": [],
        "mid_rate_y2y_2_to_4": [],
        "high_rate_y2y_ge_4.0": [],
    }
    prev_close: float | None = None
    for d, o, h, l, c in btc_days:
        if prev_close is not None and prev_close > 0 and o > 0 and d in tr_map:
            y2y, _y10y, sp = tr_map[d]
            ret = (c / prev_close - 1.0) * 100.0
            rng = (h - l) / o * 100.0
            if sp is not None:
                if sp < 0.0:
                    regime_buckets["inverted_lt_0"].append((ret, rng))
                elif sp < 0.50:
                    regime_buckets["flat_0_to_0.50"].append((ret, rng))
                else:
                    regime_buckets["steep_ge_0.50"].append((ret, rng))
            if y2y is not None:
                if y2y < 2.0:
                    rate_buckets["low_rate_y2y_lt_2.0"].append((ret, rng))
                elif y2y < 4.0:
                    rate_buckets["mid_rate_y2y_2_to_4"].append((ret, rng))
                else:
                    rate_buckets["high_rate_y2y_ge_4.0"].append((ret, rng))
        prev_close = c

    def summarize_b(b: dict[str, list[tuple[float, float]]]) -> dict[str, Any]:
        res = {}
        for k, vals in b.items():
            rets = [v[0] for v in vals]
            rngs = [v[1] for v in vals]
            res[k] = {
                "n_trading_days": len(vals),
                "mean_daily_ret_pct": round(statistics.mean(rets), 3) if rets else None,
                "median_daily_ret_pct": round(statistics.median(rets), 3) if rets else None,
                "median_daily_range_pct": round(statistics.median(rngs), 3) if rngs else None,
            }
        return res

    return {
        "total_obs": len(rows),
        "start_date": rows[0][0],
        "end_date": latest[0],
        "latest": {
            "obs_date": latest[0],
            "y2y": latest[1],
            "y10y": latest[2],
            "spread_10y_2y": latest[3],
            "spread_10y_3m": latest[4],
        },
        "spread_10y_2y_inverted_days": inv_2y_days,
        "spread_10y_2y_min": round(min(spreads_2y), 2),
        "spread_10y_2y_max": round(max(spreads_2y), 2),
        "spread_10y_3m_inverted_days": inv_3m_days,
        "btc_daily_by_curve_regime": summarize_b(regime_buckets),
        "btc_daily_by_y2y_rate_level": summarize_b(rate_buckets),
    }


def compute_annual_returns_and_election_check(con: sqlite3.Connection) -> dict[str, Any]:
    # US presidential cycle tagging (descriptive ONLY)
    def pres_tag(yr: int) -> str:
        mod = yr % 4
        if mod == 1:
            return "Y1_PostElection"
        if mod == 2:
            return "Y2_Midterm"
        if mod == 3:
            return "Y3_PreElection"
        return "Y4_Election"

    out: dict[str, Any] = {}
    for asset in ("BTC", "ETH"):
        inst = f"{asset}-USDT"
        rows = con.execute(
            "SELECT open_utc, open, high, low, close FROM candles "
            "WHERE instrument=? AND bar='1D' ORDER BY ts_ms ASC",
            (inst,),
        ).fetchall()
        by_year: dict[int, list[tuple[str, float, float, float, float]]] = {}
        for ou, o, h, l, c in rows:
            yr = int(ou[:4])
            by_year.setdefault(yr, []).append((ou, o, h, l, c))

        yearly: dict[str, Any] = {}
        by_cycle_year: dict[str, list[float]] = {}
        prev_yr_close: float | None = None
        for yr in sorted(by_year):
            bars = by_year[yr]
            # Data-hygiene guard: OKX 2017-10-10 listing bar has placeholder open=1.0, low=1.0.
            # When no prior-year close exists, start from the first bar's closing price and
            # exclude placeholder open/low == 1.0 on the listing bar from drawdown calculation.
            first_ref = prev_yr_close if prev_yr_close is not None else bars[0][4]
            last_close = bars[-1][4]
            ret_pct = (last_close / first_ref - 1.0) * 100.0
            dd_bars = bars[1:] if (prev_yr_close is None and bars[0][1] <= 1.0 and bars[0][4] > 50.0) else bars
            peak = dd_bars[0][2]
            max_dd = 0.0
            for _ou, _o, h, l, _c in dd_bars:
                if h > peak:
                    peak = h
                dd = (l / peak - 1.0) * 100.0
                if dd < max_dd:
                    max_dd = dd
            tag = pres_tag(yr)
            yearly[str(yr)] = {
                "bars": len(bars),
                "start_utc": bars[0][0][:10],
                "end_utc": bars[-1][0][:10],
                "return_pct": round(ret_pct, 1),
                "intra_year_max_dd_pct": round(max_dd, 1),
                "us_election_cycle_year": tag,
                "note": "partial_year_from_listing_close" if prev_yr_close is None else (
                    "ytd_partial_year" if len(bars) < 365 else "full_year"
                ),
            }
            by_cycle_year.setdefault(tag, []).append(ret_pct)
            prev_yr_close = last_close

        cycle_summary = {
            tag: {
                "n_years_ONLY": len(vals),
                "returns_pct": [round(v, 1) for v in vals],
                "median_pct": round(statistics.median(vals), 1),
                "statistically_valid_for_inference": False,
            }
            for tag, vals in sorted(by_cycle_year.items())
        }
        out[asset] = {
            "yearly": yearly,
            "election_cycle_descriptive_only": cycle_summary,
        }
    return out


def compute_metals_and_cross_corr(con: sqlite3.Connection) -> dict[str, Any]:
    series: dict[str, dict[str, tuple[float, float, float, float]]] = {}
    for inst in ("XAU-USDT-SWAP", "XAG-USDT-SWAP", "BTC-USDT-SWAP", "ETH-USDT-SWAP"):
        rows = con.execute(
            "SELECT substr(open_utc, 1, 10), open, high, low, close FROM candles "
            "WHERE instrument=? AND bar='1D' ORDER BY ts_ms ASC",
            (inst,),
        ).fetchall()
        series[inst] = {d: (o, h, l, c) for d, o, h, l, c in rows}

    summary: dict[str, Any] = {}
    for inst in ("XAU-USDT-SWAP", "XAG-USDT-SWAP"):
        dates = sorted(series[inst])
        lows = [series[inst][d][2] for d in dates]
        highs = [series[inst][d][1] for d in dates]
        rngs = sorted((series[inst][d][1] - series[inst][d][2]) / series[inst][d][0] * 100.0 for d in dates)
        summary[inst] = {
            "n_days": len(dates),
            "start_date": dates[0],
            "end_date": dates[-1],
            "min_low": round(min(lows), 2),
            "max_high": round(max(highs), 2),
            "last_close": round(series[inst][dates[-1]][3], 2),
            "median_1d_range_pct": round(percentile(rngs, 50), 2),
            "p95_1d_range_pct": round(percentile(rngs, 95), 2),
        }

    # Gold/Silver ratio on overlap
    gs_dates = sorted(set(series["XAU-USDT-SWAP"]) & set(series["XAG-USDT-SWAP"]))
    gs_ratios = [
        series["XAU-USDT-SWAP"][d][3] / series["XAG-USDT-SWAP"][d][3]
        for d in gs_dates
        if series["XAG-USDT-SWAP"][d][3] > 0
    ]
    summary["gold_silver_ratio"] = {
        "overlap_days": len(gs_dates),
        "start_date": gs_dates[0],
        "end_date": gs_dates[-1],
        "min": round(min(gs_ratios), 2),
        "median": round(statistics.median(gs_ratios), 2),
        "max": round(max(gs_ratios), 2),
        "last": round(gs_ratios[-1], 2),
    }

    # Daily log return correlations over XAU-BTC overlap and XAG-XAU-BTC overlap
    def log_ret_map(inst: str) -> dict[str, float]:
        ds = sorted(series[inst])
        res = {}
        for i in range(1, len(ds)):
            c0 = series[inst][ds[i - 1]][3]
            c1 = series[inst][ds[i]][3]
            if c0 > 0 and c1 > 0:
                res[ds[i]] = math.log(c1 / c0)
        return res

    lmaps = {inst: log_ret_map(inst) for inst in series}
    pairs = [
        ("XAU-USDT-SWAP", "BTC-USDT-SWAP"),
        ("XAU-USDT-SWAP", "ETH-USDT-SWAP"),
        ("XAU-USDT-SWAP", "XAG-USDT-SWAP"),
        ("XAG-USDT-SWAP", "BTC-USDT-SWAP"),
        ("BTC-USDT-SWAP", "ETH-USDT-SWAP"),
    ]
    corrs: dict[str, Any] = {}
    for a, b in pairs:
        common = sorted(set(lmaps[a]) & set(lmaps[b]))
        corrs[f"{a}_vs_{b}"] = {
            "n_days": len(common),
            "start_date": common[0],
            "end_date": common[-1],
            "pearson_daily_logret": round(
                pearson_corr([lmaps[a][d] for d in common], [lmaps[b][d] for d in common]), 4
            ),
        }
    summary["daily_log_return_correlations"] = corrs
    return summary


def compute_extreme_microstructure_stats(con: sqlite3.Connection) -> dict[str, Any]:
    """Empirical fat-tail, 1H wick ('天地针'), and Gaussian failure test for Chapter 09."""
    out: dict[str, Any] = {}
    for asset in ("BTC", "ETH"):
        inst = f"{asset}-USDT-SWAP"
        rows = con.execute(
            "SELECT open_utc, open, high, low, close FROM candles "
            "WHERE instrument=? AND bar='1H' ORDER BY ts_ms ASC",
            (inst,),
        ).fetchall()
        rets: list[float] = []
        rngs: list[float] = []
        top_events: list[tuple[float, str, float, float, float, float, float]] = []
        # "Wick-dominated" (天地针) metric: range >= 4% while |close-open|/open <= 0.4 * range
        wick_dominated_ge4 = 0
        ge_3pct = 0
        ge_5pct = 0
        ge_8pct = 0
        ge_10pct = 0
        for ou, o, h, l, c in rows:
            if o <= 0 or c <= 0:
                continue
            r = math.log(c / o)
            rng = (h - l) / o * 100.0
            body = abs(c - o) / o * 100.0
            rets.append(r)
            rngs.append(rng)
            if rng >= 3.0:
                ge_3pct += 1
            if rng >= 5.0:
                ge_5pct += 1
            if rng >= 8.0:
                ge_8pct += 1
            if rng >= 10.0:
                ge_10pct += 1
            if rng >= 4.0 and body <= 0.4 * rng:
                wick_dominated_ge4 += 1
            if rng >= 8.0:
                top_events.append((rng, ou, o, h, l, c, (c / o - 1.0) * 100.0))

        n = len(rets)
        mean_r = statistics.mean(rets)
        std_r = statistics.stdev(rets)
        # Excess kurtosis (Gaussian = 0)
        m4 = sum((x - mean_r) ** 4 for x in rets) / n
        excess_kurt = (m4 / (std_r ** 4)) - 3.0 if std_r > 0 else float("nan")
        ge_5sigma = sum(1 for x in rets if abs(x - mean_r) >= 5.0 * std_r)
        ge_8sigma = sum(1 for x in rets if abs(x - mean_r) >= 8.0 * std_r)
        # Gaussian expected count of |Z| >= 5 in n samples is n * 5.733e-7
        gauss_exp_5sigma = n * 5.7330314e-7

        top_events.sort(reverse=True)
        sr = sorted(rngs)
        out[asset] = {
            "n_1h_bars": n,
            "hourly_logret_std_pct": round(std_r * 100.0, 4),
            "excess_kurtosis": round(excess_kurt, 2),
            "actual_ge_5sigma_hours": ge_5sigma,
            "gaussian_expected_ge_5sigma_hours": round(gauss_exp_5sigma, 4),
            "actual_ge_8sigma_hours": ge_8sigma,
            "range_quantiles_pct": {
                "p50": round(percentile(sr, 50), 3),
                "p95": round(percentile(sr, 95), 3),
                "p99": round(percentile(sr, 99), 3),
                "p99_9": round(percentile(sr, 99.9), 3),
                "max": round(sr[-1], 2),
            },
            "hours_range_ge_3pct": ge_3pct,
            "hours_range_ge_5pct": ge_5pct,
            "hours_range_ge_8pct": ge_8pct,
            "hours_range_ge_10pct": ge_10pct,
            "wick_dominated_hours_ge_4pct": wick_dominated_ge4,
            "top_5_extreme_1h_bars": [
                {
                    "open_utc": ev[1],
                    "range_pct": round(ev[0], 2),
                    "close_vs_open_pct": round(ev[6], 2),
                    "open": ev[2],
                    "high": ev[3],
                    "low": ev[4],
                    "close": ev[5],
                }
                for ev in top_events[:5]
            ],
        }
    return out


def compute_funding_summary(con: sqlite3.Connection) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for inst in ("BTC-USDT-SWAP", "ETH-USDT-SWAP", "SOL-USDT-SWAP", "XAU-USDT-SWAP", "XAG-USDT-SWAP"):
        rows = con.execute(
            "SELECT funding_utc, funding_rate FROM funding_rates WHERE instrument=? ORDER BY funding_time_ms ASC",
            (inst,),
        ).fetchall()
        rates_bps = [r[1] * 10000.0 for r in rows]
        out[inst] = {
            "n_settlements": len(rows),
            "min_utc": rows[0][0] if rows else None,
            "max_utc": rows[-1][0] if rows else None,
            "mean_bps_per_8h": round(statistics.mean(rates_bps), 3) if rates_bps else None,
            "median_bps_per_8h": round(statistics.median(rates_bps), 3) if rates_bps else None,
            "min_bps": round(min(rates_bps), 3) if rates_bps else None,
            "max_bps": round(max(rates_bps), 3) if rates_bps else None,
            "pct_positive": round(100.0 * sum(1 for x in rates_bps if x > 0) / len(rates_bps), 1)
            if rates_bps
            else None,
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Reproduce MillenniumShield Knowledge Base empirical tables.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to okx_multiyear_2017_2026.sqlite")
    parser.add_argument("--json", action="store_true", help="Print full JSON output")
    parser.add_argument("--out", type=Path, default=None, help="Optional path to write JSON report")
    args = parser.parse_args()

    if not args.db.exists():
        print(f"ERROR: Database not found at {args.db}")
        print("Run backfill_multiyear_extended.py first or pass --db <path>.")
        return 2

    con = open_readonly(args.db)
    try:
        report = {
            "db_path": str(args.db),
            "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "sample_coverage": compute_sample_coverage(con),
            "basis_stats": compute_basis_stats(con),
            "session_and_dst_stats": compute_session_and_dst_stats(con),
            "treasury_and_macro_link": compute_treasury_and_macro_link(con),
            "annual_returns_and_election_check": compute_annual_returns_and_election_check(con),
            "metals_and_cross_corr": compute_metals_and_cross_corr(con),
            "funding_90d_summary": compute_funding_summary(con),
            "extreme_microstructure_1h": compute_extreme_microstructure_stats(con),
        }
    finally:
        con.close()

    if args.out is not None:
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

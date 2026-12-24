r"""Resumable, polite multi-year official research archiver (2017-2026).

Enriches H:\MillenniumShield_Unified\HISTORICAL_RESEARCH_DATA\okx_multiyear_2017_2026.sqlite
with strictly official, non-fabricated public data:
  1. `us_treasury_yields`  : 10-year official US Treasury Daily Yield Curve CSV (2017-2026)
  2. `funding_rates`       : Full multi-year OKX 8H settled funding rates (BTC/ETH/SOL/XAU/XAG)
  3. `candles`             : Incremental top-up + SOL-USDT-SWAP/SOL-USDT + XAG-USDT-SWAP + 1H Spot
  4. `mark_index_candles`  : Official OKX MARK & INDEX historical OHLC (1D/4H in Stage 1, 1H in Stage 2)

Polite concurrency (2 workers + small pacing delay) so it never competes with
the running MillenniumShield Day 7 collector.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import datetime as dt
import http.client
import io
import json
from pathlib import Path
import sqlite3
import threading
import time
import urllib.request

DB_PATH = Path(r"H:\MillenniumShield_Unified\HISTORICAL_RESEARCH_DATA\okx_multiyear_2017_2026.sqlite")
DB_LOCK = threading.Lock()
UA = {"User-Agent": "Mozilla/5.0 (MillenniumShieldResearchArchiver/1.0)"}

STAGE1_CANDLES_FULL = [
    ("SOL-USDT-SWAP", "1D"),
    ("SOL-USDT-SWAP", "4H"),
    ("SOL-USDT-SWAP", "1H"),
    ("SOL-USDT", "1D"),
    ("SOL-USDT", "4H"),
    ("XAG-USDT-SWAP", "1D"),
    ("XAG-USDT-SWAP", "4H"),
    ("XAG-USDT-SWAP", "1H"),
]

TOPUP_EXISTING_CANDLES = [
    ("BTC-USDT-SWAP", "1D"),
    ("ETH-USDT-SWAP", "1D"),
    ("BTC-USDT-SWAP", "4H"),
    ("ETH-USDT-SWAP", "4H"),
    ("BTC-USDT-SWAP", "1H"),
    ("ETH-USDT-SWAP", "1H"),
    ("BTC-USDT", "1D"),
    ("ETH-USDT", "1D"),
    ("BTC-USDT", "4H"),
    ("ETH-USDT", "4H"),
    ("XAU-USDT-SWAP", "1D"),
    ("XAU-USDT-SWAP", "4H"),
    ("XAU-USDT-SWAP", "1H"),
]

FUNDING_INSTRUMENTS = [
    "BTC-USDT-SWAP",
    "ETH-USDT-SWAP",
    "SOL-USDT-SWAP",
    "XAU-USDT-SWAP",
    "XAG-USDT-SWAP",
]

STAGE1_MARK_INDEX = [
    ("MARK", "BTC-USDT-SWAP", "1D"),
    ("MARK", "ETH-USDT-SWAP", "1D"),
    ("MARK", "SOL-USDT-SWAP", "1D"),
    ("MARK", "XAU-USDT-SWAP", "1D"),
    ("MARK", "XAG-USDT-SWAP", "1D"),
    ("MARK", "BTC-USDT-SWAP", "4H"),
    ("MARK", "ETH-USDT-SWAP", "4H"),
    ("MARK", "SOL-USDT-SWAP", "4H"),
    ("MARK", "XAU-USDT-SWAP", "4H"),
    ("MARK", "XAG-USDT-SWAP", "4H"),
    ("INDEX", "BTC-USDT", "1D"),
    ("INDEX", "ETH-USDT", "1D"),
    ("INDEX", "SOL-USDT", "1D"),
    ("INDEX", "XAU-USDT", "1D"),
    ("INDEX", "XAG-USDT", "1D"),
    ("INDEX", "BTC-USDT", "4H"),
    ("INDEX", "ETH-USDT", "4H"),
    ("INDEX", "SOL-USDT", "4H"),
    ("INDEX", "XAU-USDT", "4H"),
    ("INDEX", "XAG-USDT", "4H"),
]

STAGE2_SPOT_1H = [
    ("BTC-USDT", "1H"),
    ("ETH-USDT", "1H"),
    ("SOL-USDT", "1H"),
]

STAGE2_MARK_INDEX_1H = [
    ("MARK", "BTC-USDT-SWAP", "1H"),
    ("MARK", "ETH-USDT-SWAP", "1H"),
    ("MARK", "SOL-USDT-SWAP", "1H"),
    ("MARK", "XAU-USDT-SWAP", "1H"),
    ("MARK", "XAG-USDT-SWAP", "1H"),
    ("INDEX", "BTC-USDT", "1H"),
    ("INDEX", "ETH-USDT", "1H"),
    ("INDEX", "SOL-USDT", "1H"),
    ("INDEX", "XAU-USDT", "1H"),
    ("INDEX", "XAG-USDT", "1H"),
]


def utc_iso(ts_ms: int) -> str:
    return dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def init_tables() -> None:
    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS candles (
                instrument TEXT NOT NULL,
                bar TEXT NOT NULL,
                ts_ms INTEGER NOT NULL,
                open_utc TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                vol REAL NOT NULL,
                PRIMARY KEY (instrument, bar, ts_ms)
            );
            CREATE TABLE IF NOT EXISTS funding_rates (
                instrument TEXT NOT NULL,
                funding_time_ms INTEGER NOT NULL,
                funding_utc TEXT NOT NULL,
                funding_rate REAL NOT NULL,
                realized_rate REAL,
                method TEXT,
                PRIMARY KEY (instrument, funding_time_ms)
            );
            CREATE TABLE IF NOT EXISTS mark_index_candles (
                kind TEXT NOT NULL,
                instrument TEXT NOT NULL,
                bar TEXT NOT NULL,
                ts_ms INTEGER NOT NULL,
                open_utc TEXT NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                PRIMARY KEY (kind, instrument, bar, ts_ms)
            );
            CREATE TABLE IF NOT EXISTS us_treasury_yields (
                obs_date TEXT PRIMARY KEY,
                y1m REAL,
                y2m REAL,
                y3m REAL,
                y6m REAL,
                y1y REAL,
                y2y REAL,
                y3y REAL,
                y5y REAL,
                y7y REAL,
                y10y REAL,
                y20y REAL,
                y30y REAL,
                spread_10y_2y REAL,
                spread_10y_3m REAL,
                source TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS dataset_metadata (
                instrument TEXT NOT NULL,
                bar TEXT NOT NULL,
                row_count INTEGER NOT NULL,
                min_utc TEXT NOT NULL,
                max_utc TEXT NOT NULL,
                updated_utc TEXT NOT NULL,
                source TEXT NOT NULL,
                PRIMARY KEY (instrument, bar)
            );
            """
        )
        con.commit()
        con.close()


def okx_request(conn: http.client.HTTPSConnection, path: str) -> tuple[http.client.HTTPSConnection, list]:
    for attempt in range(6):
        try:
            conn.request("GET", path, headers=UA)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")
            if resp.status == 429:
                time.sleep(0.8 * (attempt + 1))
                continue
            if resp.status != 200:
                time.sleep(0.5 * (attempt + 1))
                continue
            payload = json.loads(raw)
            if payload.get("code") == "0":
                return conn, payload.get("data") or []
            if payload.get("code") in ("50011",):
                time.sleep(1.0 * (attempt + 1))
                continue
            return conn, []
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            conn = http.client.HTTPSConnection("www.okx.com", timeout=15)
            time.sleep(0.6 * (attempt + 1))
    return conn, []


def fetch_us_treasury(start_year: int = 2017, end_year: int = 2026) -> dict:
    t0 = time.time()
    rows: list[tuple] = []

    def fval(d: dict, *keys: str) -> float | None:
        for k in keys:
            v = (d.get(k) or "").strip()
            if v and v.upper() != "N/A":
                try:
                    return float(v)
                except ValueError:
                    pass
        return None

    for year in range(start_year, end_year + 1):
        url = (
            f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
            f"&field_tdr_date_value={year}&page&_format=csv"
        )
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                text = r.read().decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text))
            for item in reader:
                dstr = (item.get("Date") or "").strip()
                if not dstr:
                    continue
                try:
                    iso_d = dt.datetime.strptime(dstr, "%m/%d/%Y").strftime("%Y-%m-%d")
                except ValueError:
                    continue
                y1m = fval(item, "1 Mo")
                y2m = fval(item, "2 Mo")
                y3m = fval(item, "3 Mo")
                y6m = fval(item, "6 Mo")
                y1y = fval(item, "1 Yr")
                y2y = fval(item, "2 Yr")
                y3y = fval(item, "3 Yr")
                y5y = fval(item, "5 Yr")
                y7y = fval(item, "7 Yr")
                y10y = fval(item, "10 Yr")
                y20y = fval(item, "20 Yr")
                y30y = fval(item, "30 Yr")
                sp_10_2 = round(y10y - y2y, 4) if (y10y is not None and y2y is not None) else None
                sp_10_3m = round(y10y - y3m, 4) if (y10y is not None and y3m is not None) else None
                rows.append((
                    iso_d, y1m, y2m, y3m, y6m, y1y, y2y, y3y, y5y, y7y, y10y, y20y, y30y,
                    sp_10_2, sp_10_3m, "US_TREASURY_OFFICIAL_CSV",
                ))
        except Exception as exc:
            print(f"  [TREASURY {year}] WARN: {exc}", flush=True)

    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        con.executemany(
            "INSERT OR REPLACE INTO us_treasury_yields VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        con.commit()
        total, dmin, dmax = con.execute(
            "SELECT COUNT(*), MIN(obs_date), MAX(obs_date) FROM us_treasury_yields"
        ).fetchone()
        con.close()
    print(f"[TREASURY] rows={total} span={dmin}..{dmax} ({time.time()-t0:.1f}s)", flush=True)
    return {"table": "us_treasury_yields", "rows": total, "min": dmin, "max": dmax}


def fetch_funding_history(inst: str) -> dict:
    t0 = time.time()
    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        max_existing = con.execute(
            "SELECT MAX(funding_time_ms) FROM funding_rates WHERE instrument=?", (inst,)
        ).fetchone()[0]
        min_existing = con.execute(
            "SELECT MIN(funding_time_ms) FROM funding_rates WHERE instrument=?", (inst,)
        ).fetchone()[0]
        con.close()

    conn = http.client.HTTPSConnection("www.okx.com", timeout=15)
    batch: list[tuple] = []
    pages = 0
    try:
        # Top-up newest + full backfill if empty
        after: str | None = None
        while True:
            path = f"/api/v5/public/funding-rate-history?instId={inst}&limit=100"
            if after:
                path += f"&after={after}"
            conn, data = okx_request(conn, path)
            if not data:
                break
            pages += 1
            hit_existing = False
            oldest_ts = None
            for row in data:
                ts_ms = int(row["fundingTime"])
                if oldest_ts is None or ts_ms < oldest_ts:
                    oldest_ts = ts_ms
                if max_existing is not None and ts_ms <= max_existing and min_existing is not None:
                    hit_existing = True
                fr = float(row["fundingRate"])
                rr_raw = row.get("realizedRate")
                rr = float(rr_raw) if rr_raw not in (None, "") else None
                batch.append((inst, ts_ms, utc_iso(ts_ms), fr, rr, row.get("method")))
            if len(batch) >= 1000:
                with DB_LOCK:
                    con = sqlite3.connect(DB_PATH, timeout=30.0)
                    con.executemany("INSERT OR IGNORE INTO funding_rates VALUES (?,?,?,?,?,?)", batch)
                    con.commit()
                    con.close()
                batch.clear()
            if hit_existing or len(data) < 100 or oldest_ts is None:
                break
            after = str(oldest_ts)
            time.sleep(0.18)
        if batch:
            with DB_LOCK:
                con = sqlite3.connect(DB_PATH, timeout=30.0)
                con.executemany("INSERT OR IGNORE INTO funding_rates VALUES (?,?,?,?,?,?)", batch)
                con.commit()
                con.close()
    finally:
        conn.close()

    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        cnt, tmin, tmax = con.execute(
            "SELECT COUNT(*), MIN(funding_utc), MAX(funding_utc) FROM funding_rates WHERE instrument=?",
            (inst,),
        ).fetchone()
        con.close()
    print(f"[FUNDING] {inst:14s} rows={cnt:5d} pages={pages:3d} span={tmin}..{tmax} ({time.time()-t0:.1f}s)", flush=True)
    return {"inst": inst, "rows": cnt, "min": tmin, "max": tmax}


def fetch_candles_series(inst: str, bar: str, *, topup_only: bool = False) -> dict:
    t0 = time.time()
    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        max_existing, min_existing = con.execute(
            "SELECT MAX(ts_ms), MIN(ts_ms) FROM candles WHERE instrument=? AND bar=?",
            (inst, bar),
        ).fetchone()
        con.close()

    conn = http.client.HTTPSConnection("www.okx.com", timeout=15)
    batch: list[tuple] = []
    pages = 0
    try:
        # Pass 1: top-up from latest down to max_existing (or full walk if new)
        after: str | None = None
        while True:
            path = f"/api/v5/market/history-candles?instId={inst}&bar={bar}&limit=100"
            if after:
                path += f"&after={after}"
            conn, data = okx_request(conn, path)
            if not data:
                break
            pages += 1
            hit_existing = False
            oldest_ts = None
            for row in data:
                if len(row) < 9 or row[8] != "1":
                    continue
                ts_ms = int(row[0])
                if oldest_ts is None or ts_ms < oldest_ts:
                    oldest_ts = ts_ms
                if max_existing is not None and ts_ms <= max_existing:
                    hit_existing = True
                batch.append((
                    inst, bar, ts_ms, utc_iso(ts_ms),
                    float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5]),
                ))
            if len(batch) >= 2000:
                with DB_LOCK:
                    con = sqlite3.connect(DB_PATH, timeout=30.0)
                    con.executemany("INSERT OR IGNORE INTO candles VALUES (?,?,?,?,?,?,?,?,?)", batch)
                    con.commit()
                    con.close()
                batch.clear()
            if (topup_only and hit_existing) or (max_existing is not None and hit_existing) or len(data) < 100 or oldest_ts is None:
                break
            after = str(oldest_ts)
            time.sleep(0.18)

        # Pass 2: if not topup_only and we already had partial data, resume deeper from min_existing
        if not topup_only and min_existing is not None:
            after = str(min_existing)
            while True:
                path = f"/api/v5/market/history-candles?instId={inst}&bar={bar}&limit=100&after={after}"
                conn, data = okx_request(conn, path)
                if not data:
                    break
                pages += 1
                oldest_ts = None
                for row in data:
                    if len(row) < 9 or row[8] != "1":
                        continue
                    ts_ms = int(row[0])
                    if oldest_ts is None or ts_ms < oldest_ts:
                        oldest_ts = ts_ms
                    batch.append((
                        inst, bar, ts_ms, utc_iso(ts_ms),
                        float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5]),
                    ))
                if len(batch) >= 2000:
                    with DB_LOCK:
                        con = sqlite3.connect(DB_PATH, timeout=30.0)
                        con.executemany("INSERT OR IGNORE INTO candles VALUES (?,?,?,?,?,?,?,?,?)", batch)
                        con.commit()
                        con.close()
                    batch.clear()
                if len(data) < 100 or oldest_ts is None:
                    break
                after = str(oldest_ts)
                time.sleep(0.18)

        if batch:
            with DB_LOCK:
                con = sqlite3.connect(DB_PATH, timeout=30.0)
                con.executemany("INSERT OR IGNORE INTO candles VALUES (?,?,?,?,?,?,?,?,?)", batch)
                con.commit()
                con.close()
    finally:
        conn.close()

    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        cnt, tmin, tmax = con.execute(
            "SELECT COUNT(*), MIN(open_utc), MAX(open_utc) FROM candles WHERE instrument=? AND bar=?",
            (inst, bar),
        ).fetchone()
        if cnt:
            con.execute(
                "INSERT OR REPLACE INTO dataset_metadata VALUES (?,?,?,?,?,?,?)",
                (inst, bar, cnt, tmin, tmax, dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "OKX_PUBLIC_REST"),
            )
            con.commit()
        con.close()
    print(f"[CANDLE]  {inst:14s} {bar:3s} rows={cnt:6d} pages={pages:3d} span={tmin}..{tmax} ({time.time()-t0:.1f}s)", flush=True)
    return {"inst": inst, "bar": bar, "rows": cnt}


def fetch_mark_index_series(kind: str, inst: str, bar: str) -> dict:
    t0 = time.time()
    endpoint = "/api/v5/market/history-mark-price-candles" if kind == "MARK" else "/api/v5/market/history-index-candles"
    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        max_existing, min_existing = con.execute(
            "SELECT MAX(ts_ms), MIN(ts_ms) FROM mark_index_candles WHERE kind=? AND instrument=? AND bar=?",
            (kind, inst, bar),
        ).fetchone()
        con.close()

    conn = http.client.HTTPSConnection("www.okx.com", timeout=15)
    batch: list[tuple] = []
    pages = 0
    try:
        # Pass 1: newest -> max_existing (or full walk if empty)
        after: str | None = None
        while True:
            path = f"{endpoint}?instId={inst}&bar={bar}&limit=100"
            if after:
                path += f"&after={after}"
            conn, data = okx_request(conn, path)
            if not data:
                break
            pages += 1
            hit_existing = False
            oldest_ts = None
            for row in data:
                if len(row) < 6 or row[5] != "1":
                    continue
                ts_ms = int(row[0])
                if oldest_ts is None or ts_ms < oldest_ts:
                    oldest_ts = ts_ms
                if max_existing is not None and ts_ms <= max_existing:
                    hit_existing = True
                batch.append((
                    kind, inst, bar, ts_ms, utc_iso(ts_ms),
                    float(row[1]), float(row[2]), float(row[3]), float(row[4]),
                ))
            if len(batch) >= 2000:
                with DB_LOCK:
                    con = sqlite3.connect(DB_PATH, timeout=30.0)
                    con.executemany("INSERT OR IGNORE INTO mark_index_candles VALUES (?,?,?,?,?,?,?,?,?)", batch)
                    con.commit()
                    con.close()
                batch.clear()
            if (max_existing is not None and hit_existing) or len(data) < 100 or oldest_ts is None:
                break
            after = str(oldest_ts)
            time.sleep(0.18)

        # Pass 2: resume deeper if partial history existed
        if min_existing is not None:
            after = str(min_existing)
            while True:
                path = f"{endpoint}?instId={inst}&bar={bar}&limit=100&after={after}"
                conn, data = okx_request(conn, path)
                if not data:
                    break
                pages += 1
                oldest_ts = None
                for row in data:
                    if len(row) < 6 or row[5] != "1":
                        continue
                    ts_ms = int(row[0])
                    if oldest_ts is None or ts_ms < oldest_ts:
                        oldest_ts = ts_ms
                    batch.append((
                        kind, inst, bar, ts_ms, utc_iso(ts_ms),
                        float(row[1]), float(row[2]), float(row[3]), float(row[4]),
                    ))
                if len(batch) >= 2000:
                    with DB_LOCK:
                        con = sqlite3.connect(DB_PATH, timeout=30.0)
                        con.executemany("INSERT OR IGNORE INTO mark_index_candles VALUES (?,?,?,?,?,?,?,?,?)", batch)
                        con.commit()
                        con.close()
                    batch.clear()
                if len(data) < 100 or oldest_ts is None:
                    break
                after = str(oldest_ts)
                time.sleep(0.18)

        if batch:
            with DB_LOCK:
                con = sqlite3.connect(DB_PATH, timeout=30.0)
                con.executemany("INSERT OR IGNORE INTO mark_index_candles VALUES (?,?,?,?,?,?,?,?,?)", batch)
                con.commit()
                con.close()
    finally:
        conn.close()

    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        cnt, tmin, tmax = con.execute(
            "SELECT COUNT(*), MIN(open_utc), MAX(open_utc) FROM mark_index_candles WHERE kind=? AND instrument=? AND bar=?",
            (kind, inst, bar),
        ).fetchone()
        con.close()
    print(f"[{kind:5s}]   {inst:14s} {bar:3s} rows={cnt:6d} pages={pages:3d} span={tmin}..{tmax} ({time.time()-t0:.1f}s)", flush=True)
    return {"kind": kind, "inst": inst, "bar": bar, "rows": cnt}


def run_stage1() -> None:
    print("=== STAGE 1: US Treasury (10y) + Funding (5 perps) + SOL/XAG + Top-up + MARK/INDEX (1D/4H) ===", flush=True)
    fetch_us_treasury(2017, 2026)

    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = [ex.submit(fetch_funding_history, inst) for inst in FUNDING_INSTRUMENTS]
        futs += [ex.submit(fetch_candles_series, inst, bar, topup_only=True) for inst, bar in TOPUP_EXISTING_CANDLES]
        futs += [ex.submit(fetch_candles_series, inst, bar, topup_only=False) for inst, bar in STAGE1_CANDLES_FULL]
        futs += [ex.submit(fetch_mark_index_series, k, inst, bar) for k, inst, bar in STAGE1_MARK_INDEX]
        for fut in as_completed(futs):
            fut.result()


def run_stage2() -> None:
    print("=== STAGE 2: 1H Spot (BTC/ETH/SOL) + 1H MARK & INDEX (BTC/ETH/SOL/XAU/XAG) ===", flush=True)
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = [ex.submit(fetch_candles_series, inst, bar, topup_only=False) for inst, bar in STAGE2_SPOT_1H]
        futs += [ex.submit(fetch_mark_index_series, k, inst, bar) for k, inst, bar in STAGE2_MARK_INDEX_1H]
        for fut in as_completed(futs):
            fut.result()


def print_summary() -> None:
    con = sqlite3.connect(DB_PATH)
    ic = con.execute("PRAGMA integrity_check").fetchone()[0]
    c_cnt = con.execute("SELECT COUNT(*) FROM candles").fetchone()[0]
    f_cnt = con.execute("SELECT COUNT(*) FROM funding_rates").fetchone()[0]
    m_cnt = con.execute("SELECT COUNT(*) FROM mark_index_candles").fetchone()[0]
    t_cnt = con.execute("SELECT COUNT(*) FROM us_treasury_yields").fetchone()[0]
    con.close()
    size_mb = DB_PATH.stat().st_size / (1024 * 1024)
    print(f"=== SUMMARY === size={size_mb:.2f}MB integrity={ic} candles={c_cnt} funding={f_cnt} mark_index={m_cnt} treasury={t_cnt}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["1", "2", "all"], default="1")
    args = ap.parse_args()
    init_tables()
    if args.stage in ("1", "all"):
        run_stage1()
    if args.stage in ("2", "all"):
        run_stage2()
    print_summary()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

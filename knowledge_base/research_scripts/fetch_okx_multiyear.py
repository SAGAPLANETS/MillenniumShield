"""Resumable, polite OKX multi-year historical candle archiver (2017-2026).

Stores strictly closed official OKX public candles into:
  H:\MillenniumShield_Unified\HISTORICAL_RESEARCH_DATA\okx_multiyear_2017_2026.sqlite

Schema is directly compatible with `development.forecast.barrier_probability.load_bars_from_sqlite`
and extensible for future assets (SOL, crude oil, macro tables, etc.).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
import http.client
import json
from pathlib import Path
import sqlite3
import threading
import time

DB_PATH = Path(r"H:\MillenniumShield_Unified\HISTORICAL_RESEARCH_DATA\okx_multiyear_2017_2026.sqlite")
DB_LOCK = threading.Lock()

TASKS: list[tuple[str, str]] = [
    # 7.1y Perps (2019-11 ~ 2026-12): 1D, 4H, 1H
    ("BTC-USDT-SWAP", "1D"),
    ("ETH-USDT-SWAP", "1D"),
    ("BTC-USDT-SWAP", "4H"),
    ("ETH-USDT-SWAP", "4H"),
    ("BTC-USDT-SWAP", "1H"),
    ("ETH-USDT-SWAP", "1H"),
    # 9.2y Spot (2017-10 ~ 2026-12): 1D, 4H
    ("BTC-USDT", "1D"),
    ("ETH-USDT", "1D"),
    ("BTC-USDT", "4H"),
    ("ETH-USDT", "4H"),
    # 1.7y Gold Perp (2025-04 ~ 2026-12): 1D, 4H, 1H
    ("XAU-USDT-SWAP", "1D"),
    ("XAU-USDT-SWAP", "4H"),
    ("XAU-USDT-SWAP", "1H"),
]


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute(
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
        )
        """
    )
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS dataset_metadata (
            instrument TEXT NOT NULL,
            bar TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            min_utc TEXT NOT NULL,
            max_utc TEXT NOT NULL,
            updated_utc TEXT NOT NULL,
            source TEXT NOT NULL,
            PRIMARY KEY (instrument, bar)
        )
        """
    )
    con.commit()
    con.close()


def flush_batch(batch: list[tuple]) -> None:
    if not batch:
        return
    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        con.executemany(
            "INSERT OR IGNORE INTO candles VALUES (?,?,?,?,?,?,?,?,?)",
            batch,
        )
        con.commit()
        con.close()


def fetch_series(inst: str, bar: str) -> dict:
    t0 = time.time()
    conn = http.client.HTTPSConnection("www.okx.com", timeout=15)
    after: str | None = None
    batch: list[tuple] = []
    pages = 0
    inserted_candidates = 0

    try:
        while True:
            path = f"/api/v5/market/history-candles?instId={inst}&bar={bar}&limit=100"
            if after:
                path += f"&after={after}"
            data = None
            for attempt in range(6):
                try:
                    conn.request("GET", path, headers={"User-Agent": "Mozilla/5.0"})
                    resp = conn.getresponse()
                    raw = resp.read().decode("utf-8")
                    if resp.status == 429:
                        time.sleep(0.8 * (attempt + 1))
                        continue
                    if resp.status != 200:
                        time.sleep(0.5 * (attempt + 1))
                        continue
                    payload = json.loads(raw)
                    if payload.get("code") == "50011":  # OKX rate limit code
                        time.sleep(0.8 * (attempt + 1))
                        continue
                    data = payload.get("data", [])
                    break
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = http.client.HTTPSConnection("www.okx.com", timeout=15)
                    time.sleep(0.6 * (attempt + 1))

            if not data:
                break
            pages += 1
            for c in data:
                if len(c) < 9 or c[8] != "1":
                    continue
                ts = int(c[0])
                iso = datetime.datetime.fromtimestamp(ts / 1000.0, datetime.timezone.utc).isoformat()
                batch.append((inst, bar, ts, iso, float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5])))
                inserted_candidates += 1

            if len(batch) >= 2000:
                flush_batch(batch)
                batch.clear()

            oldest_ts = data[-1][0]
            if oldest_ts == after or len(data) < 100:
                break
            after = oldest_ts
            time.sleep(0.085)

        if batch:
            flush_batch(batch)
            batch.clear()
    finally:
        try:
            conn.close()
        except Exception:
            pass

    with DB_LOCK:
        con = sqlite3.connect(DB_PATH, timeout=30.0)
        cnt, mn, mx = con.execute(
            "SELECT COUNT(*), MIN(open_utc), MAX(open_utc) FROM candles WHERE instrument=? AND bar=?",
            (inst, bar),
        ).fetchone()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if cnt:
            con.execute(
                "INSERT OR REPLACE INTO dataset_metadata VALUES (?,?,?,?,?,?,?)",
                (inst, bar, cnt, mn, mx, now_iso, "OKX_PUBLIC_HISTORY_CANDLES"),
            )
            con.commit()
        con.close()

    elapsed = round(time.time() - t0, 1)
    print(f"DONE {inst:15s} {bar:3s} | rows={cnt:6d} | {str(mn)[:10]} ~ {str(mx)[:10]} | pages={pages:4d} | {elapsed}s", flush=True)
    return {"instrument": inst, "bar": bar, "rows": cnt, "min_utc": mn, "max_utc": mx, "elapsed_s": elapsed}


def main() -> None:
    init_db()
    t_start = time.time()
    print(f"Starting multi-year OKX fetch -> {DB_PATH} ({len(TASKS)} series, 3 workers)", flush=True)
    results = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(fetch_series, inst, bar) for inst, bar in TASKS]
        for fut in as_completed(futs):
            results.append(fut.result())

    # Print final summary & file size
    size_mb = DB_PATH.stat().st_size / (1024 * 1024)
    total_rows = sum(r["rows"] for r in results)
    print(f"\n=== ALL COMPLETE in {time.time() - t_start:.1f}s | Total Rows={total_rows:,} | DB Size={size_mb:.2f} MB ===", flush=True)


if __name__ == "__main__":
    main()

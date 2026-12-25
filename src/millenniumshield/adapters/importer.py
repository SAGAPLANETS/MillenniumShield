"""Read immutable 1.0 exports. Each input is promoted in one transaction."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction

from ..web.models import Bar, Dataset, Point


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def millis(value):
    d = datetime.fromisoformat(value)
    if d.tzinfo is None:
        raise ValueError("missing timezone")
    return int(d.timestamp() * 1000)


def save_rows(model, fields, rows):
    fields = fields.split()
    table = model._meta.db_table
    with connection.cursor() as cur:
        if connection.vendor == "postgresql":
            with cur.copy(f"COPY {table} ({','.join(fields)}) FROM STDIN") as cp:
                for row in rows:
                    cp.write_row(row)
        else:
            from itertools import batched

            for chunk in batched(rows, 2000):
                cur.executemany(
                    f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join(['%s'] * len(fields))})",
                    chunk,
                )


def bars(c, name):
    if name == "history":
        for row in c.execute(
            "SELECT instrument,bar,ts_ms,open,high,low,close,vol FROM candles"
        ):
            yield (name, "TRADE", 1, None, None, "", *row)
        for k, *row in c.execute(
            "SELECT kind,instrument,bar,ts_ms,open,high,low,close FROM mark_index_candles"
        ):
            yield (name, k, 1, None, None, "", *row, 0)
    else:
        for r in c.execute("""SELECT b.*,p.sha256,(SELECT max(t.effective_available_at) FROM causal_time_records t
        WHERE t.raw_id=b.raw_id AND t.record_key=b.record_key AND t.qualification_status='QUALIFIED') AS effective
        FROM market_bars b JOIN raw_payloads p ON b.raw_id=p.id WHERE b.closed=1"""):
            yield (
                name,
                r["price_basis"],
                r["revision"],
                r["system_received_at"],
                r["effective"],
                r["sha256"],
                r["instrument"],
                r["interval"],
                millis(r["open_at"]),
                r["open"],
                r["high"],
                r["low"],
                r["close"],
                r["volume"],
            )


def points(c, name):
    if name == "history":
        for r in c.execute("select * from funding_rates"):
            yield (
                name,
                r["instrument"],
                "SETTLED_FUNDING",
                r["funding_time_ms"],
                None,
                r["realized_rate"]
                if r["realized_rate"] is not None
                else r["funding_rate"],
                json.dumps(dict(r)),
            )
        for r in c.execute("select * from us_treasury_yields"):
            yield (
                name,
                "US10Y",
                "YIELD",
                millis(r["obs_date"] + "T00:00:00Z"),
                None,
                r["y10y"],
                json.dumps(dict(r)),
            )
    else:
        for t, k, v in [
            ("market_snapshots", "price_basis", "price"),
            ("derivatives", "kind", "value"),
        ]:
            for r in c.execute(
                f"SELECT b.*,p.sha256 FROM {t} b JOIN raw_payloads p ON b.raw_id=p.id"
            ):
                yield (
                    name,
                    r["instrument"],
                    r[k],
                    millis(r["event_time"]),
                    r["system_received_at"],
                    r[v],
                    json.dumps(dict(r)),
                )


@transaction.atomic
def load_one(path, name, expected):
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise ValueError("use sealed DB only")
    digest = sha(path)
    prior = Dataset.objects.filter(pk=name).first()
    if prior:
        if prior.digest != digest:
            raise ValueError("同名数据集内容冲突 " + name)
        return "已校验，跳过"
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as c:
        c.row_factory = sqlite3.Row
        if c.execute("pragma integrity_check").fetchone()[0] != "ok":
            raise ValueError("数据库完整性异常")
        for t, n in expected.items():
            if c.execute(f"select count(*) from {t}").fetchone()[0] != n:
                raise ValueError(t + " 行数不匹配")
        save_rows(
            Bar,
            "source basis rev received available digest asset interval ts o h l c volume",
            bars(c, name),
        )
        save_rows(Point, "source asset kind ts received value meta", points(c, name))
        nbar = Bar.objects.filter(source=name).count()
        npoints = Point.objects.filter(source=name).count()
        if nbar + npoints != sum(expected.values()) or sha(path) != digest:
            raise ValueError("导入校验失败")
        Dataset.objects.create(name=name, digest=digest, counts=expected)
    return expected


def run(folder):
    meta = json.loads(
        (settings.ROOT / "docs/audits/V1_0_CLOSEOUT_SUMMARY.json").read_text(
            encoding="utf-8-sig"
        )
    )
    print(
        "history",
        load_one(
            folder / "history.sqlite",
            "history",
            dict(
                candles=528489,
                mark_index_candles=502585,
                funding_rates=1375,
                us_treasury_yields=2493,
            ),
        ),
        flush=True,
    )
    for i, d in enumerate(meta["completed_7_days"], 1):
        print(
            i,
            load_one(
                folder / f"day{i}.sqlite",
                d["run_id"],
                dict(
                    market_bars=d["bars"],
                    market_snapshots=d["snaps"],
                    derivatives=d["deriv"],
                ),
            ),
            flush=True,
        )

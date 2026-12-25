"""Six-track observational checks. Never grant live forecast or trade permission."""

import hashlib
import json
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings

from development.regime import step04_adapter as s4

from ..adapters.storage import raw
from ..web.models import Audit, Batch, Request
from .market import LIVE, MS, candles, contiguous, dt, stamp


def features(rows, period, t):
    inputs = []
    for b in rows:
        close = dt(b.ts + MS[period]).isoformat()
        inputs.append(
            dict(
                open=str(b.o),
                close=str(b.c),
                volume=str(b.volume),
                event_time=close,
                close_at=close,
                system_received_at=b.received.isoformat(),
            )
        )
    return s4._features(inputs, period, t.isoformat(), s4.w3.research_config())


def receipt(q):
    name = f"{q.pk}.json"
    path = raw(q.day) / name
    if path.exists():
        content = path.read_bytes()
    else:
        with zipfile.ZipFile(settings.DATA / "archives" / f"{q.day}.zip") as z:
            content = z.read(name)
    if hashlib.sha256(content).hexdigest() != q.digest:
        raise ValueError("凭证摘要不符")
    return json.loads(content)["data"]


def track(a, k, t):
    rows = contiguous(candles(a, k, "live", s4.WINDOW, at=t), MS[k])
    if len(rows) != s4.WINDOW or stamp(t) - rows[-1].ts > 3 * MS[k] + 180000:
        raise ValueError("连续样本不足或过期")
    q = (
        Request.objects.filter(route=a + "/" + k, outcome="ok", at__lte=t)
        .order_by("-pk")
        .first()
    )
    if not q or t - q.at > timedelta(milliseconds=MS[k], minutes=3):
        raise ValueError("最近一次采集不合格")
    data = receipt(q)
    by_ts = {int(r[0]): r for r in data if r[8] == "1"}
    for b in rows:
        item = by_ts.get(b.ts)
        if item is None or list(map(Decimal, item[1:6])) != [
            b.o,
            b.h,
            b.l,
            b.c,
            b.volume,
        ]:
            raise ValueError("响应与行情库不一致")
    f = features(rows, k, t)
    return dict(
        latest=rows[-1].ts,
        receipt=q.digest,
        features=hashlib.sha256(json.dumps(f, sort_keys=True).encode()).hexdigest(),
    )


def sample(t):
    key = f"quality-{int(t.timestamp()) // 600}"
    if Audit.objects.filter(key=key).exists():
        return
    data = {}
    state = "READY"
    for a in LIVE:
        for k in ("1H", "4H", "1D"):
            try:
                data[a + k] = track(a, k, t)
            except Exception as exc:
                data[a + k] = type(exc).__name__
                state = "BLOCKED"
    Audit.objects.get_or_create(
        key=key, defaults=dict(action="Step04 " + state, detail=data)
    )


def report():
    days = list(Batch.objects.filter(state="已封存").order_by("-day")[:7])
    output = []
    for d in days:
        at = datetime.fromisoformat(d.day + "T00:00:00Z")
        checks = Audit.objects.filter(
            key__startswith="quality-", at__gte=at, at__lt=at + timedelta(days=1)
        )
        n = checks.filter(action="Step04 READY").count()
        output.append(
            dict(
                day=d.day,
                ready=n,
                total=144,
                observed=checks.count(),
                requests=d.manifest.get("requests"),
            )
        )
    return output

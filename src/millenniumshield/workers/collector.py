"""Capped public OKX reader. LIVE is disabled unless operator and signed release agree."""

import hashlib
import os
import shutil
import sys
import time
from datetime import timedelta
from decimal import Decimal

import httpx
from cryptography.exceptions import InvalidSignature
from django.conf import settings
from django.db import transaction
from django.utils.timezone import now

from ..adapters.storage import raw, seal, verify_release
from ..services.market import LIVE, MS, inst, stamp
from ..web.models import Audit, Bar, Batch, Control, Point, Request

CAP = 12500
# Seconds between requests per instrument. ~9,200 slots per 24h for two assets.
ROUTES = {
    "TRADE": ("market/ticker", 60),
    "MARK": ("public/mark-price", 60),
    "OI": ("public/open-interest", 1200),
    "PREDICTED_FUNDING": ("public/funding-rate", 1800),
    "SETTLED_FUNDING": ("public/funding-rate-history", 3600),
    "1m": ("market/candles", 60),
    "15m": ("market/candles", 900),
    "1H": ("market/candles", 3600),
    "4H": ("market/candles", 14400),
    "1D": ("market/candles", 86400),
}


def missing_permissions():
    missing = []
    if not settings.PROD:
        missing.append("MS_PRODUCTION=1")
    if os.getenv("MS_PUBLIC_OKX") != "1":
        missing.append("MS_PUBLIC_OKX=1")
    return missing


class CollectionConfigError(ValueError):
    """Operator-facing configuration error. Never include credentials."""


@transaction.atomic
def apply_startup_intent():
    """Apply the operator's environment once per long-running worker startup."""
    control, _ = Control.objects.select_for_update().get_or_create(pk=1)
    enabled = not missing_permissions()
    if not enabled and not control.enabled:
        return
    control.enabled = enabled
    control.epoch += 1
    control.state = "等待预检" if enabled else "已停止"
    control.heartbeat = now()
    control.save(update_fields=["enabled", "epoch", "state", "heartbeat"])
    Audit.objects.create(
        action="环境配置请求启动采集" if enabled else "环境配置停止采集",
        detail={"epoch": control.epoch},
    )


def preflight():
    missing = missing_permissions()
    if missing:
        raise CollectionConfigError("采集进程缺少配置 " + "、".join(missing))
    if not sys.platform.startswith("linux"):
        raise CollectionConfigError("采集进程需要 Linux 环境")
    if shutil.disk_usage(settings.DATA).free < 1024**3:
        raise ValueError("磁盘空间不足")
    try:
        return verify_release()
    except InvalidSignature as exc:
        raise CollectionConfigError("发布签名与当前版本或公钥不匹配") from exc
    except FileNotFoundError as exc:
        raise CollectionConfigError("缺少 release.sig 或签名所需的版本文件") from exc
    except PermissionError as exc:
        raise CollectionConfigError(
            "无法读取发布签名或版本文件，请检查挂载权限"
        ) from exc
    except (KeyError, ValueError) as exc:
        raise CollectionConfigError(
            "请检查 MS_RELEASE_PUBLIC 和 release.sig 的格式"
        ) from exc


@transaction.atomic
def reserve(route, epoch, day):
    c = Control.objects.select_for_update().get(pk=1)
    t = now()
    if not c.enabled or c.epoch != epoch or t.date().isoformat() != day:
        raise ValueError("采集意图已变化")
    if Request.objects.filter(at__gte=t - timedelta(hours=24)).count() >= CAP:
        raise ValueError("滚动预算耗尽")
    return Request.objects.create(day=day, route=route, at=t)


def number(rawval, positive=True):
    val = Decimal(str(rawval))
    if not val.is_finite() or abs(val) > Decimal("1e20") or (positive and val <= 0):
        raise ValueError("数值异常")
    return val


@transaction.atomic
def ingest(q, a, k, items, recv):
    asset = inst(a)
    source = "live-" + q.day
    if not items:
        raise ValueError("无有效数据")
    if k in MS:
        seen = set()
        if not any(row[-1] == "1" for row in items):
            raise ValueError("无闭合 K 线")
        for row in reversed(items):
            if len(row) != 9 or row[0] in seen or row[-1] not in ("0", "1"):
                raise ValueError("K 线字段或时间重复")
            seen.add(row[0])
            if row[-1] != "1":
                continue
            ts = int(row[0])
            if (
                ts + MS[k] > stamp(recv)
                or ts <= 0
                or (ts + (28800000 if k == "1D" else 0)) % MS[k]
            ):
                raise ValueError("未到收盘时刻")
            vals = [number(x) for x in row[1:5]]
            v = number(row[5], False)
            if vals[1] < max(vals) or vals[2] > min(vals) or v < 0:
                raise ValueError("K 线异常")
            old = (
                Bar.objects.filter(
                    asset=asset,
                    interval=k,
                    basis="TRADE",
                    ts=ts,
                    source__startswith="live-",
                )
                .order_by("-rev")
                .first()
            )
            if old and [old.o, old.h, old.l, old.c, old.volume] == vals + [v]:
                continue
            Bar.objects.create(
                asset=asset,
                interval=k,
                ts=ts,
                source=source,
                received=recv,
                available=now(),
                digest=q.digest,
                rev=old.rev + 1 if old else 1,
                o=vals[0],
                h=vals[1],
                l=vals[2],
                c=vals[3],
                volume=v,
            )
    else:
        row = items[0]
        if row["instId"] != asset:
            raise ValueError("品种不匹配")
        field = {
            "MARK": "markPx",
            "TRADE": "last",
            "OI": "oi",
            "PREDICTED_FUNDING": "fundingRate",
            "SETTLED_FUNDING": "realizedRate",
        }[k]
        ts = int(row["fundingTime" if k == "SETTLED_FUNDING" else "ts"])
        if (
            not 0
            <= stamp(recv) - ts
            <= (9 * 3600000 if k == "SETTLED_FUNDING" else 180000)
        ):
            raise ValueError("报价时间不合格")
        value = number(row[field], "FUNDING" not in k)
        Point.objects.create(
            asset=asset,
            kind=k,
            ts=ts,
            value=value,
            received=recv,
            source=source,
            meta={"sha256": q.digest, "request_id": q.pk},
        )
    q.outcome = "ok"
    q.save()


def request_one(a, k, epoch, day):
    if a not in LIVE:
        raise ValueError("未知实时品种")
    route, _ = ROUTES[k]
    params = {"instId": inst(a)}
    if k in MS:
        params.update(bar=k, limit=300 if k != "1m" else 20)
    if k in ("MARK", "OI"):
        params.update(instType="SWAP")
    if k == "SETTLED_FUNDING":
        params.update(limit=1)
    q = reserve(a + "/" + k, epoch, day)
    try:
        # Serialize operator stop against the final dispatch check. Budget already committed.
        with transaction.atomic():
            c = Control.objects.select_for_update().get(pk=1)
            if not c.enabled or c.epoch != epoch or now().date().isoformat() != day:
                raise ValueError("许可变化")
            if not settings.PROD or os.getenv("MS_PUBLIC_OKX") != "1":
                raise ValueError("未配置 Linux 生产采集许可")
            sent_monotonic = time.monotonic()
            sent_at = now()
            r = httpx.get(
                "https://www.okx.com/api/v5/" + route,
                params=params,
                timeout=6,
                follow_redirects=False,
                trust_env=False,
            )
        recv = now()
        out = raw(day)
        out.mkdir(parents=True, exist_ok=True)
        file = out / f"{q.pk}.json"
        content = r.content
        with file.open("xb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        q.digest = hashlib.sha256(content).hexdigest()
        r.raise_for_status()
        if (
            abs((recv - sent_at).total_seconds() - (time.monotonic() - sent_monotonic))
            > 0.25
        ):
            raise ValueError("时钟阶跃")
        doc = r.json()
        if doc["code"] != "0":
            raise ValueError("行情接口拒绝")
        ingest(q, a, k, doc["data"], recv)
    except Exception as e:
        q.outcome = type(e).__name__
        q.save()
        raise


def once():
    c = Control.read()
    if not c.enabled:
        for pending in Batch.objects.filter(
            state="采集中", day__lt=now().date().isoformat()
        ):
            seal(pending.day)
        return
    start = now()
    day = start.date().isoformat()
    base = time.monotonic()
    release = preflight()
    for pending in Batch.objects.exclude(state="已封存").filter(day__lt=day):
        seal(pending.day)
    batch, _ = Batch.objects.get_or_create(
        day=day, defaults={"manifest": {"release": release}}
    )
    if batch.state != "采集中" or batch.manifest.get("release") != release:
        raise ValueError("批次或版本变化")
    pending_error = None
    for k, (_, period) in ROUTES.items():
        for a in LIVE:
            if abs((now() - start).total_seconds() - (time.monotonic() - base)) > 0.25:
                raise ValueError("时钟阶跃")
            prev = Request.objects.filter(route=a + "/" + k).order_by("-at").first()
            if prev:
                edge = 28800 if k == "1D" else 0
                if prev.outcome != "ok":
                    if (now() - prev.at).total_seconds() < 45:
                        pending_error = ValueError("等待重试")
                        continue
                elif (now().timestamp() + edge - 5) // period <= (
                    prev.at.timestamp() + edge - 5
                ) // period:
                    continue
            try:
                request_one(a, k, c.epoch, day)
            except httpx.HTTPStatusError:
                raise
            except (httpx.TransportError, ValueError, KeyError) as exc:
                if not Control.read().enabled or str(exc) in (
                    "滚动预算耗尽",
                    "许可变化",
                ):
                    raise
                pending_error = exc
    if pending_error:
        raise pending_error
    Control.objects.filter(pk=1, enabled=True, epoch=c.epoch).update(
        state="运行中", heartbeat=now()
    )

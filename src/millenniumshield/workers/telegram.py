"""Read-only private Bot API. Persist inbound offset before confirming updates."""

import os
import re
from datetime import timedelta

import httpx
from django.db import transaction
from django.utils.timezone import localtime, now

from ..services.events import collection_problem, event_text
from ..services.market import (
    ASSETS,
    LIVE,
    human,
    latest_trade,
    mode,
    price_target,
    summary,
)
from ..web.models import Control, Event, Notice


def query(text):
    cmd, *args = text.strip().split()
    a = args[0].upper() if args else "BTC"
    c = Control.read()
    src = mode()
    if cmd == "/status":
        t = localtime(c.heartbeat).strftime("%m-%d %H:%M") if c.heartbeat else "暂无"
        return f"采集 · {c.display_state}  最近心跳 {t} 北京时间\n活动告警 {Event.objects.filter(ended=None).count()} · 交易禁用"
    if cmd == "/alert":
        return (
            "\n".join(
                x.message
                for x in Event.objects.filter(ended=None).order_by("-started")[:10]
            )
            or "暂无活动告警，请同时检查采集状态。"
        )
    if cmd == "/report":
        return (
            "市场摘要 · 北京时间\n"
            + "\n".join(query("/risk " + a) for a in LIVE)
            + "\n"
            + query("/status")
        )
    if cmd not in ("/price", "/risk", "/prob") or a not in ASSETS:
        return (
            "/price ETH · /risk BTC · /prob ETH 1800 24h · /status · /alert · /report"
        )
    s = summary(a, src)
    if s.get("empty"):
        return a + " 暂无可用数据"
    label = (
        "实时采集"
        if s["fresh"]
        else "采集已停 · 历史研究"
        if src == "history"
        else "数据过期"
    )
    head = f"{a} {label} · {s['asof']} 北京时间 · 小时收盘 {s['price']} USDT"
    if cmd == "/price":
        quote = latest_trade(a) if src == "live" and s["fresh"] else None
        return (
            f"{a} 最新成交 {float(quote.value)} USDT · {human(quote.ts)} 北京时间"
            if quote
            else head
        )
    if not s["fresh"]:
        return head + "，暂停实时分析"
    if cmd == "/risk":
        return (
            head
            + f" · {s['regime']} / {s['trend']} · 24 根高低 {s['high']} / {s['low']}"
        )
    try:
        _, price, h = args
        r = price_target(a, src, float(price), int(h.lower().removesuffix("h")))
        return (
            head
            + f"\n{h} 触达 {price} 的历史频率与 GBM 混合估算 {r['prob']}% · 独立块 {r['blocks']} · 研究参考"
        )
    except (ValueError, ArithmeticError):
        return "检查格式或连续样本是否足够。示例 /prob ETH 1800 24h"


def api(method, **payload):
    token = os.environ["MS_BOT_TOKEN"]
    if not re.fullmatch(r"\d+:[\w-]+", token):
        raise ValueError("机器人凭据格式无效")
    try:
        r = httpx.post(
            f"https://api.telegram.org/bot{token}/{method}",
            json=payload,
            timeout=15,
            trust_env=False,
        )
        data = r.json()
    except (httpx.HTTPError, ValueError):
        raise RuntimeError("结果未知") from None
    if not data.get("ok"):
        raise ValueError("发送失败")
    return data["result"]


@transaction.atomic
def receive(u, chat):
    c = Control.objects.select_for_update().get(pk=1)
    if u["update_id"] < c.cursor:
        return
    msg = u.get("message") or {}
    peer = msg.get("chat") or {}
    text = msg.get("text", "").strip()[:128]
    if (
        peer.get("type") == "private"
        and peer.get("id") == chat
        and msg.get("from", {}).get("id") == chat
        and text.startswith("/")
        and abs(now().timestamp() - msg.get("date", 0)) < 300
    ):
        Notice.objects.get_or_create(
            key=f"reply:{u['update_id']}", defaults={"text": query(text)}
        )
    c.cursor = u["update_id"] + 1
    c.save(update_fields=["cursor"])


def dispatch(n, chat):
    if n.event_id and n.event.code == "SYSTEM" and n.event.asset == "VPS":
        ctl = Control.read()
        problem = collection_problem(ctl, now())
        if n.key.endswith(":1"):
            current = problem and n.event.message == event_text("VPS", "SYSTEM", problem)
        else:
            current = ctl.enabled and not problem and ctl.state == "运行中"
        if not current:
            Notice.objects.filter(pk=n.pk, status="待发送").update(status="已过期")
            return
    if (
        n.event_id
        and n.event.code not in ("GAP", "SYSTEM", "DISK")
        and not n.event.ended
    ):
        ctl = Control.read()
        if (
            not ctl.enabled
            or ctl.state != "运行中"
            or not ctl.heartbeat
            or now() - ctl.heartbeat > timedelta(minutes=4)
        ):
            n.status = "已过期"
            n.save()
            return
    if n.key.startswith("reply:") and n.created < now() - timedelta(minutes=3):
        n.status = "已过期"
        n.save()
        return
    if n.created < now() - timedelta(minutes=15) or (
        n.event_id and n.event.ended and n.key.endswith(":1")
    ):
        n.status = "已过期"
        n.save()
        return
    if not Notice.objects.filter(pk=n.pk, status="待发送").update(status="发送中"):
        return
    n.attempts += 1
    try:
        api("sendMessage", chat_id=chat, text=n.text[:4000])
        n.status = "已发送"
    except RuntimeError:
        n.status = "结果未知"
    except ValueError:
        n.status = "待发送" if n.attempts < 4 else "失败"
        n.retry = now() + timedelta(seconds=15 * 2**n.attempts)
    n.save()


def once():
    if os.getenv("MS_TELEGRAM_ENABLED") != "1":
        return
    if not os.getenv("MS_BOT_TOKEN") or not os.getenv("MS_CHAT_ID"):
        return
    chat = int(os.environ["MS_CHAT_ID"])
    if chat <= 0:
        raise ValueError("仅限私人会话")
    for n in Notice.objects.filter(status="待发送", retry__lte=now()).order_by("pk")[
        :10
    ]:
        dispatch(n, chat)
    for u in api(
        "getUpdates",
        offset=Control.read().cursor,
        timeout=4,
        allowed_updates=["message"],
    ):
        receive(u, chat)

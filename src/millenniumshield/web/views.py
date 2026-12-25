import hashlib
import json
import os
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.db import transaction
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect, render
from django.utils.timezone import now
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_otp import login as otp_login
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice

from ..services.events import LEVELS
from ..services.market import (
    ASSETS,
    LIVE,
    MS,
    extras,
    mode,
    price_target,
    stamp,
    stress,
    summary,
)
from ..workers.collector import CAP
from ..workers.monitor import detect
from ..workers.research import KINDS
from .library import render_chapter
from .models import (
    Audit,
    Batch,
    Control,
    Dataset,
    Event,
    Job,
    LoginGuard,
    Notice,
    Request,
)

NAV = {
    "overview": "总览仪表盘",
    "market": "行情中心",
    "probability": "概率分析",
    "risk": "风控中心",
    "alerts": "告警中心",
    "research": "研究中心",
    "knowledge": "知识中心",
    "system": "系统管理",
}


def preview(req):
    return (
        not settings.PROD
        and os.getenv("MS_PREVIEW") == "1"
        and req.META.get("REMOTE_ADDR") in ("127.0.0.1", "::1")
        and req.get_host().split(":")[0] in ("localhost", "127.0.0.1")
    )


def verified(req):
    if not settings.PROD and os.getenv("MS_PREVIEW") == "1":
        return False
    return (
        req.user.is_authenticated and req.user.is_superuser and req.user.is_verified()
    )


def private(fn):
    @wraps(fn)
    def call(req, *args, **kwargs):
        if not (verified(req) or preview(req)):
            if req.path.startswith("/api/"):
                return JsonResponse({"error": "请登录"}, status=401)
            return redirect("/login/")
        return fn(req, *args, **kwargs)

    return call


@transaction.atomic
def check(req, password, token):
    address = (
        req.META.get("HTTP_X_REAL_IP") if settings.PROD else req.META.get("REMOTE_ADDR")
    )
    guard, _ = LoginGuard.objects.select_for_update().get_or_create(
        tag=hashlib.sha256(str(address).encode()).hexdigest()
    )
    if now() - guard.since > timedelta(minutes=10):
        guard.count = 0
        guard.since = now()
    if guard.count >= 8:
        return False
    u = authenticate(req, username="owner", password=password)
    if u and u.is_superuser:
        model = TOTPDevice if len(token) == 6 and token.isdecimal() else StaticDevice
        device = (
            model.objects.select_for_update().filter(user=u, confirmed=True).first()
        )
        if device and (len(token) > 16 or not device.verify_token(token)):
            device = None
        if device:
            login(req, u)
            otp_login(req, device)
            guard.delete()
            Audit.objects.create(action="管理员登录")
            return True
    guard.count += 1
    guard.save()
    return False


@require_http_methods(["GET", "POST"])
def signin(req):
    if not settings.PROD and os.getenv("MS_PREVIEW") == "1":
        return HttpResponseForbidden("请运行 Admin.cmd 后访问 http://127.0.0.1:8798/")
    if req.method == "POST":
        if check(req, req.POST.get("password", ""), req.POST.get("otp", "").strip()):
            return redirect("/")
        messages.error(req, "登录失败，请检查凭据或稍后再试。")
    return render(req, "login.html")


@require_POST
def signout(req):
    if not verified(req):
        return HttpResponseForbidden()
    logout(req)
    return redirect("/login/")


def num(d, key, low, high, default=None, integer=False):
    v = Decimal(str(d.get(key, default)))
    if (
        not v.is_finite()
        or not low <= v <= high
        or not -10 <= v.as_tuple().exponent <= 10
        or (integer and v != int(v))
    ):
        raise ValueError("参数超出范围")
    return int(v) if integer else format(v, "f")


def key(d):
    return str(uuid.UUID(d.get("token", "")))


def pairs(q):
    return list(
        q.values("id", "asset", "code", "level", "message", "started", "ended")[:100]
    )


@private
@require_GET
def alerts(req):
    return JsonResponse({"events": pairs(Event.objects.order_by("-pk"))})


@private
@require_GET
def status(req):
    c = Control.read()
    return JsonResponse(
        dict(
            state=c.state,
            enabled=c.enabled,
            heartbeat=c.heartbeat,
            active=Event.objects.filter(ended=None).count(),
            trade="DENY",
        )
    )


@require_POST
@transaction.atomic
def intent(req):
    if not verified(req):
        return HttpResponseForbidden()
    d = req.POST
    try:
        k = key(d)
        if Audit.objects.filter(key=k).exists():
            return redirect("/system/")
        if not check(req, d.get("password", ""), d.get("otp", "")):
            messages.error(req, "身份复核失败，请使用新的动态码。")
            return redirect("/system/")
        c = Control.objects.select_for_update().get(pk=1)
        before = [c.enabled, c.options]
        action = d.get("action")
        if action in ("start", "stop"):
            if action == "start" and (
                not settings.PROD or os.getenv("MS_PUBLIC_OKX") != "1"
            ):
                raise ValueError("未配置生产采集许可")
            c.enabled = action == "start"
            c.epoch += 1
            c.state = "等待预检" if c.enabled else "已停止"
            c.heartbeat = now()
        elif action == "save":
            c.options = dict(
                levels=[x for x in LEVELS if x in d.getlist("levels")],
                report_hour=num(d, "hour", 0, 23, 8, True),
                **{"target_" + a: num(d, a, 0, 100000000, 0) for a in LIVE},
            )
        else:
            raise ValueError("未知操作")
        c.save(update_fields=["enabled", "epoch", "state", "options", "heartbeat"])
        Audit.objects.create(
            action=action,
            detail=dict(before=before, after=[c.enabled, c.options]),
            key=k,
        )
        messages.success(req, "设置已保存，实际采集状态以预检与心跳为准。")
    except (InvalidOperation, ValueError):
        messages.error(req, "设置未生效，请检查数值及采集许可。")
    return redirect("/system/")


@require_POST
@transaction.atomic
def jobs(req):
    if not verified(req):
        return HttpResponseForbidden()
    d = req.POST
    try:
        if "cancel" in d:
            Job.objects.filter(
                pk=num(d, "cancel", 1, 10**10, integer=True),
                status__in=["等待", "运行中"],
            ).update(status="已取消", updated=now())
        else:
            if d.get("kind") not in KINDS or d.get("asset") not in LIVE:
                raise ValueError
            fields = {
                "asset": d["asset"],
                "days": num(d, "days", 14, 365, 30, True),
                "capital": num(d, "capital", 10, 10000000),
                "leverage": num(d, "leverage", 1, 100),
                "qty": num(d, "qty", 2, 100000, integer=True),
                "spacing": num(d, "spacing", Decimal("0.05"), 10),
            }
            obj, created = Job.objects.get_or_create(
                token=key(d), defaults=dict(kind=d["kind"], args=fields)
            )
            if created:
                Audit.objects.create(
                    action="提交研究", detail={"id": obj.pk, "kind": obj.kind}
                )
        messages.success(req, "研究任务已更新")
    except (ValueError, InvalidOperation):
        messages.error(req, "研究参数无效")
    return redirect("/research/")


def context(req, tab):
    c = Control.read()
    sources = {"history": "多年研究库", "live": "实时采集"}
    meta = json.loads(
        (settings.ROOT / "docs/audits/V1_0_CLOSEOUT_SUMMARY.json").read_text(
            encoding="utf8"
        )
    )
    ids = {r["run_id"]: r["day"] for r in meta["completed_7_days"]}
    for x in Dataset.objects.exclude(name="history").order_by("imported"):
        sources[x.name] = ids.get(x.name, x.name[:8]) + " 封存"
    src = req.GET.get("source", mode())
    if src not in sources:
        raise Http404
    assets = ASSETS if src == "history" and tab != "risk" else LIVE
    a = req.GET.get("asset", "BTC")
    if a not in assets:
        a = "BTC"
    return dict(
        nav=NAV,
        tab=tab,
        title=NAV[tab],
        control=c,
        sources=sources,
        src=src,
        source=sources[src],
        asset=a,
        assets=assets,
        preview=not verified(req),
        token=str(uuid.uuid4()),
        active=Event.objects.filter(ended=None).count(),
        clock=now(),
        tg=bool(
            os.getenv("MS_TELEGRAM_ENABLED") == "1"
            or (os.getenv("MS_BOT_TOKEN") and os.getenv("MS_CHAT_ID"))
        ),
    )


@private
@require_GET
def page(req, tab="overview"):
    if tab not in NAV:
        raise Http404
    ctx = context(req, tab)
    d = req.GET
    a, src, c = ctx["asset"], ctx["src"], ctx["control"]
    if tab in ("overview", "market", "probability", "risk"):
        options = ["1H", "4H", "1D"] if src == "history" else list(MS)
        frame = d.get("interval", "1H") if tab == "market" else "1H"
        if frame not in options:
            frame = "1H"
        values = [
            summary(x, src, frame)
            for x in (ctx["assets"] if tab == "overview" else [a])
        ]
        m = next(x for x in values if x["asset"] == a)
        ctx.update(m=m, quotes=values, interval=frame, intervals=options)
        if not m.get("empty"):
            price = m["price"]
            ctx.update(
                chart=m["chart"],
                extra=extras(a, src, stamp(now()) if src == "live" else m["ts"]),
            )
            try:
                if tab == "probability":
                    target = float(
                        num(
                            d,
                            "target",
                            Decimal("0.0001"),
                            10**8,
                            round(price * 1.03, 3),
                        )
                    )
                    hours = num(d, "hours", 1, 168, 24, True)
                    ctx.update(target=target, hours=hours)
                    ctx["analysis"] = price_target(a, src, target, hours)
                if tab == "risk":
                    vals = {
                        k: num(d, k, Decimal("0.01"), 1e8, default, k == "grids")
                        for k, default in dict(
                            lower=round(price * 0.9, 2),
                            upper=round(price * 1.1, 2),
                            price=price,
                            margin=5000,
                            grids=12,
                            lev=2,
                            size=1,
                        ).items()
                    }
                    vals["side"] = d.get("side", "LONG_GRID")
                    ctx["plan"] = vals
                    ctx["stress"] = stress(a, vals)
            except (ValueError, ArithmeticError):
                ctx["error"] = (
                    "无法计算。请检查区间、合约参数、数据新鲜度及连续样本量。"
                )
    if tab in ("overview", "alerts"):
        events = Event.objects.order_by("-started")
        ctx.update(
            events=events[: 6 if tab == "overview" else 100],
            notices=Notice.objects.order_by("-pk")[:40],
        )
        if src not in ("history", "live"):
            end = next(
                x["captured_as_of_utc"]
                for x in json.loads(
                    (
                        settings.ROOT / "docs/audits/V1_0_CLOSEOUT_SUMMARY.json"
                    ).read_text()
                )["completed_7_days"]
                if x["run_id"] == src
            )
            from datetime import datetime

            ctx["snapshot"] = detect(a, src, datetime.fromisoformat(end))
    if tab == "knowledge":
        docs = sorted((settings.ROOT / "knowledge_base").glob("[0-9]*.md"))
        idx = next((i for i in range(len(docs)) if str(i) == d.get("book")), 0)
        ctx.update(
            books=[x.stem.replace("_", " ") for x in docs],
            idx=idx,
            article=render_chapter(docs, idx),
        )
    if tab == "research":
        tasks = list(Job.objects.order_by("-pk")[:30])
        for j in tasks:
            j.display = json.dumps(j.result, indent=2, ensure_ascii=False)
            j.title = KINDS.get(j.kind)
        ctx.update(kinds=KINDS, tasks=tasks)
    if tab == "system":
        from ..services.quality import report

        ctx["quality"] = report()
        ctx.update(
            levels=LEVELS,
            selected=c.options.get("levels", LEVELS),
            batches=Batch.objects.order_by("-day")[:14],
            audit=Audit.objects.order_by("-pk")[:30],
            datasets=Dataset.objects.order_by("imported"),
            budget=Request.objects.filter(at__gte=now() - timedelta(hours=24)).count(),
            cap=CAP,
        )
    return render(req, "base.html", ctx)

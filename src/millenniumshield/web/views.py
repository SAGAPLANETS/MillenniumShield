import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from math import isfinite

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.db import transaction
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.middleware.csrf import (
    REASON_BAD_ORIGIN,
    REASON_CSRF_TOKEN_MISSING,
    REASON_NO_CSRF_COOKIE,
    get_token,
)
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.timezone import now
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_otp import login as otp_login
from django_otp.plugins.otp_static.models import StaticDevice
from django_otp.plugins.otp_totp.models import TOTPDevice

from .. import __version__
from ..services.events import LEVELS
from ..services.market import (
    ASSETS,
    LIVE,
    MS,
    cockpit_metrics,
    dual_barrier_race,
    extras,
    grid_drafts,
    intraday_pulse,
    mode,
    multi_horizon_forecast,
    multi_horizon_targets,
    plain_verdict,
    price_target,
    shield_posture,
    stamp,
    stress,
    structural_calendar_windows,
    summary,
)
from ..workers.collector import CAP, missing_permissions
from ..workers.monitor import detect
from ..workers.research import KINDS
from development.collectors.step03_public_calendar import load_calendar_events
from .i18n import get_tr, normalize_lang, resolve_lang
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
from .origins import browser_origin

NAV = ("overview", "market", "probability", "risk", "alerts", "research", "knowledge", "system")


@never_cache
@require_GET
def set_lang(request, code):
    target = request.GET.get("next", "/")
    if not (
        target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
        and url_has_allowed_host_and_scheme(target, allowed_hosts=set())
    ):
        target = "/"
    return remember_language(redirect(target), code)


def remember_language(response, code):
    # A direct ?lang= link should survive navigation and form redirects too.
    code = normalize_lang(code)
    if code:
        response.set_cookie("ms_lang", code, max_age=365 * 86400, path="/", samesite="Lax")
    return response


def language_context(request):
    lang = resolve_lang(request)
    query = request.GET.copy()
    query.pop("lang", None)
    return dict(lang=lang, tr=get_tr(lang), next_path=request.path + ("?" + query.urlencode() if query else ""))


def bark_status():
    """Expose only display fields from the local worker snapshot."""
    try:
        with (settings.DATA / "bark_state.json").open("rb") as stream:
            raw = stream.read(1_048_577)
        state = json.loads(raw) if len(raw) <= 1_048_576 else None
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(state, dict) or not isinstance(state.get("last_snapshots"), list):
        return None

    def number(value):
        if type(value) in (int, float) and -1e12 < value < 1e12:
            return value
        return None

    rows = []
    for snap in state["last_snapshots"]:
        if not isinstance(snap, dict) or snap.get("inst") not in ("BTC-USDT-SWAP", "ETH-USDT-SWAP"):
            continue
        integrity = snap.get("quote_integrity")
        if not isinstance(integrity, str) or any(c in integrity for c in (":", "//", "\\", ".")):
            integrity = "—"
        rows.append(dict(
            asset=snap["inst"][:3],
            moves=[number(snap.get(f"move_{unit}_pct")) for unit in ("1m", "5m", "15m", "1h", "4h")],
            basis=number(snap.get("basis_bps")),
            integrity=integrity[:64],
        ))
        if len(rows) == 2:
            break
    try:
        poll = datetime.fromisoformat(state["last_poll"])
        if poll.tzinfo is None:
            poll = None
    except (TypeError, KeyError, ValueError, OverflowError):
        poll = None
    return dict(poll=poll, rows=rows) if rows else None


_REBOUND_KEYWORDS = ("fomc", "cpi", "pce", "美联储", "利率决议", "消费者价格指数", "个人消费支出")


def _load_calendar_file():
    path = settings.DATA / "calendar.json"
    try:
        if not path.is_file() or path.stat().st_size > 1_048_576:
            return []
        return load_calendar_events(path)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return []


def upcoming_events(clock):
    upcoming = []
    for event in _load_calendar_file():
        try:
            at = datetime.fromisoformat(event.scheduled_at_utc.replace("Z", "+00:00"))
            if at.tzinfo is None:
                continue
            at = at.astimezone(UTC)
        except (ValueError, OverflowError):
            continue
        hours = (at - clock).total_seconds() / 3600
        if 0 < hours <= 72:
            upcoming.append(dict(
                kind=event.event_type[:64], hours=hours,
                at=at, category="macro", active=False,
            ))
    upcoming.extend(structural_calendar_windows(clock))
    return sorted(
        upcoming,
        key=lambda item: (item.get("category") == "structural", not item.get("active", False), item["hours"]),
    )


def recent_macro_events(clock):
    recent = []
    for event in _load_calendar_file():
        kind = event.event_type[:64]
        lowered = kind.lower()
        if not any(token in lowered for token in _REBOUND_KEYWORDS):
            continue
        try:
            at = datetime.fromisoformat(event.scheduled_at_utc.replace("Z", "+00:00"))
            if at.tzinfo is None:
                continue
            at = at.astimezone(UTC)
        except (ValueError, OverflowError):
            continue
        hours_ago = (clock - at).total_seconds() / 3600
        if 1.0 <= hours_ago <= 4.0:
            recent.append(dict(kind=kind, at=at, hours_ago=hours_ago))
    return sorted(recent, key=lambda item: item["hours_ago"])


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
                return JsonResponse({"error": get_tr(resolve_lang(req))["sign_in_required"]}, status=401)
            return remember_language(redirect("/login/"), req.GET.get("lang"))
        return fn(req, *args, **kwargs)

    return call


@transaction.atomic
def check(req, password, token):
    address = req.META.get("REMOTE_ADDR")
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


@never_cache
@require_GET
def csrf_token(req):
    # Also needed before authentication. get_token masks the current secret
    # and asks Django to set a cookie when the browser no longer has one.
    return JsonResponse({"token": get_token(req)})


@never_cache
def csrf_failure(request, reason=""):
    details = {}
    language = language_context(request)
    tr = language["tr"]
    if reason.startswith(REASON_BAD_ORIGIN.partition("%s")[0]):
        code = "origin"
        raw = request.META.get("HTTP_ORIGIN", "")
        if raw == "null":
            hint = tr["csrf_null"]
        elif raw.startswith("https://") and not request.is_secure():
            hint = tr["csrf_tls"]
        else:
            hint = tr["csrf_host"]
        details = {
            "origin": "null" if raw == "null" else browser_origin(raw) or tr["invalid"],
            "backend": browser_origin(f"{request.scheme}://{request.get_host()}"),
        }
    elif reason == REASON_NO_CSRF_COOKIE or reason.startswith("CSRF cookie "):
        code, hint = "cookie", tr["csrf_cookie"]
    elif reason == REASON_CSRF_TOKEN_MISSING:
        code, hint = "missing", tr["csrf_missing"]
    else:
        code, hint = "stale", tr["csrf_stale"]
    target = {
        "/api/v1/collection/intent": "/system/",
        "/api/v1/research/jobs": "/research/",
        "/logout/": "/",
    }.get(request.path, "/login/")
    return render(
        request,
        "csrf_failure.html",
        {**language, "code": code, "hint": hint, "target": target, **details},
        status=403,
    )


@never_cache
@require_http_methods(["GET", "POST"])
def signin(req):
    if not settings.PROD and os.getenv("MS_PREVIEW") == "1":
        return HttpResponseForbidden(get_tr(resolve_lang(req))["preview_login"])
    if req.method == "POST":
        if check(req, req.POST.get("password", ""), req.POST.get("otp", "").strip()):
            return redirect("/")
        messages.error(req, get_tr(resolve_lang(req))["failed"])
    return remember_language(render(req, "login.html", language_context(req)), req.GET.get("lang"))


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
            state=c.display_state,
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
    except ValueError:
        messages.error(req, "表单编号无效，请重新打开系统管理页面。")
        return redirect("/system/")
    if Audit.objects.filter(key=k).exists():
        return redirect("/system/")
    action = d.get("action")
    if action == "start":
        missing = missing_permissions()
        if missing:
            messages.error(req, "未启动采集。Web 缺少配置 " + "、".join(missing))
            return redirect("/system/")
    elif action == "save":
        options = {"levels": [x for x in LEVELS if x in d.getlist("levels")]}
        try:
            options["report_hour"] = num(d, "hour", 0, 23, 8, True)
        except (InvalidOperation, ValueError):
            messages.error(req, "通知设置未保存。日报时间须为 0 到 23 的整数。")
            return redirect("/system/")
        for asset in LIVE:
            try:
                options["target_" + asset] = num(d, asset, 0, 100000000, 0)
            except (InvalidOperation, ValueError):
                messages.error(
                    req,
                    f"通知设置未保存。{asset} 目标价须在 0 到 100000000 之间，最多 10 位小数。",
                )
                return redirect("/system/")
    elif action != "stop":
        messages.error(req, "未识别操作，请重新打开页面并点击对应按钮。")
        return redirect("/system/")
    password, otp = d.get("password", ""), d.get("otp", "").strip()
    if not password or not otp:
        messages.error(req, "请填写管理员密码和新的动态码。")
        return redirect("/system/")
    if not check(req, password, otp):
        messages.error(req, "身份复核失败，请检查管理员密码并使用新的动态码。")
        return redirect("/system/")
    c = Control.objects.select_for_update().get(pk=1)
    before = [c.enabled, c.options]
    if action == "save":
        c.options = options
        c.save(update_fields=["options"])
        message = "通知设置已保存。"
    else:
        c.enabled = action == "start"
        c.epoch += 1
        c.state = "等待预检" if c.enabled else "已停止"
        c.heartbeat = now()
        c.save(update_fields=["enabled", "epoch", "state", "heartbeat"])
        message = "已提交启动请求，等待采集进程预检。" if c.enabled else "已停止采集。"
    Audit.objects.create(
        action=action,
        detail={"before": before, "after": [c.enabled, c.options]},
        key=k,
    )
    messages.success(req, message)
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
            try:
                qty = num(d, "qty", Decimal("0.0000000001"), 100000)
            except (ValueError, InvalidOperation):
                messages.error(req, "每格张数须大于 0 且不超过 100000，最多 10 位小数。")
                return redirect("/research/")
            fields = {
                "asset": d["asset"],
                "days": num(d, "days", 14, 365, 30, True),
                "capital": num(d, "capital", 10, 10000000),
                "leverage": num(d, "leverage", 1, 100),
                "qty": qty,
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
    language = language_context(req)
    tr = language["tr"]
    sources = {"history": tr["history"], "live": tr["live"]}
    meta = json.loads(
        (settings.ROOT / "docs/audits/V1_0_CLOSEOUT_SUMMARY.json").read_text(
            encoding="utf8"
        )
    )
    ids = {r["run_id"]: r["day"] for r in meta["completed_7_days"]}
    for x in Dataset.objects.exclude(name="history").order_by("imported"):
        sources[x.name] = ids.get(x.name, x.name[:8]) + " " + tr["archive"]
    src = req.GET.get("source", mode())
    if src not in sources:
        raise Http404
    assets = ASSETS if src == "history" and tab != "risk" else LIVE
    a = req.GET.get("asset", "BTC")
    if a not in assets:
        a = "BTC"
    return dict(
        **language,
        version=__version__,
        nav={key: tr[key] for key in NAV},
        bark=bark_status(),
        tab=tab,
        title=tr[tab],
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


def job_view(job):
    result = job.result
    if job.status != "完成" or not isinstance(result, dict):
        return None
    paths = ("先高后低", "先低后高")
    if job.kind == "grid" and all(isinstance(result.get(p), dict) for p in paths):
        keys = (
            "状态", "期末权益", "已实现", "最大回撤百分比",
            "手续费", "资金费", "成交次数", "期末张数",
        )
        return dict(
            paths=[(p, [(k, result[p].get(k)) for k in keys]) for p in paths],
            chart_id=f"job-chart-{job.pk}",
            chart_data={
                "high_first": result["先高后低"].get("权益抽样", []),
                "low_first": result["先低后高"].get("权益抽样", []),
            },
        )
    if job.kind in ("score", "macro", "counter"):
        kpis = []
        for key, value in result.items():
            if key in ("类型", "数据", "品种", "假设", "备注"):
                continue
            if isinstance(value, dict):
                for name, metric in value.items():
                    if isinstance(metric, (str, int, float)):
                        kpis.append((f"{key} · {name}", str(metric)))
            elif isinstance(value, (str, int, float)):
                kpis.append((key, str(value)))
        return dict(kpis=kpis)


def posture_panel(result, cockpit, tr):
    dimensions = []
    for key in ("trend_signal", "position_zone", "sentiment", "risk_flag"):
        value = result[key]
        if key == "sentiment" and cockpit["funding_bps"] is None and cockpit["basis_bps"] is None:
            value = "unknown"
        dimensions.append((tr["posture_" + key], tr["posture_" + value]))
    return dict(
        stance=result["stance"],
        label=tr["posture_" + result["stance"]],
        dimensions=dimensions,
        reasons=[tr["posture_" + key] for key in result["reasons"]],
    )


def weather_panels(ctx):
    m, cockpit, tr = ctx["m"], ctx.get("cockpit", {}), ctx["tr"]
    events = ctx["upcoming"]
    recent = ctx.get("recent_events", [])
    posture = shield_posture(m, cockpit, events)
    forecast = multi_horizon_forecast(
        m["asset"], ctx["src"], posture, events, at=ctx["clock"], recent_events=recent,
    )
    if ctx["tab"] == "overview":
        ctx["posture"] = posture_panel(posture, cockpit, tr)
        ctx["relation"] = tr["relation_" + forecast["relation"]]
    if not m.get("empty"):
        raw_verdict = plain_verdict(m, cockpit, posture, forecast)
        pulse = forecast.get("pulse")
        pulse_view = None
        if pulse:
            pos_now = cockpit.get("pos_24h_pct")
            if pos_now is None:
                pos_now = pulse["pos_now_pct"]
            pulse_view = dict(
                pos_now_pct=pos_now,
                pos_4h_ago_pct=pulse["pos_4h_ago_pct"],
                delta_4h_pct=pulse["delta_4h_pct"],
                legend=tr["pulse_4h_legend"].format(
                    p4=f"{pulse['pos_4h_ago_pct']:.1f}",
                    pn=f"{pos_now:.1f}",
                    d4=f"{pulse['delta_4h_pct']:+.2f}%",
                ),
                horizons=[
                    (tr["pulse_h14"], tr[pulse["pace_1_4h"]]),
                    (tr["pulse_h24"], tr["short_" + forecast["short"]["weather"]]),
                    (tr["pulse_h30"], tr["long_" + forecast["long"]["weather"]]),
                ],
                levels=[(tr[key], f"{val:,.2f}") for key, val in pulse["levels"]],
                branches=[tr[key].format(**params) for key, params in pulse["branches"]],
            )
        inv = raw_verdict.get("invalidation")
        cutoff = stamp(ctx["clock"]) if ctx["src"] == "live" else m.get("ts")
        ip = intraday_pulse(m["asset"], ctx["src"], ctx["clock"], cockpit, cutoff=cutoff)
        intraday_notes = []
        if ip["turn"]:
            intraday_notes.append(tr[ip["turn"]["key"]].format(**ip["turn"]["params"]))
        if ip["funding_shift"]:
            intraday_notes.append(tr[ip["funding_shift"]["key"]].format(**ip["funding_shift"]["params"]))
        if ip["funding_delta_bps"] is not None:
            cockpit["funding_delta_bps"] = ip["funding_delta_bps"]
        ctx["pulse"] = pulse_view
        ctx["verdict"] = dict(
            tone=raw_verdict["tone"],
            headline=tr[raw_verdict["headline"]],
            action_label=tr[raw_verdict["action_key"]],
            action_tone=raw_verdict["action_tone"],
            invalidation=tr[inv[0]].format(**inv[1]) if inv else "",
            countdown=tr["cd_label"].format(m4=ip["countdown_4h"], m1d=ip["countdown_1d"]),
            countdown_urgent=ip["countdown_urgent"],
            intraday_notes=intraday_notes,
            bullets=[tr[key].format(**params) for key, params in raw_verdict["bullets"]],
            redlines=[tr[key].format(**params) for key, params in raw_verdict["redlines"]],
            pulse=pulse_view,
        )
    drafts = grid_drafts(m["asset"], ctx["src"], forecast) if ctx["tab"] == "risk" else {}
    panels = {}
    for period in ("short", "long"):
        data = forecast[period]
        state = data["weather"]
        cards = []
        for draft in drafts.get(period, []):
            cards.append(dict(**draft, title=tr["draft_" + draft["style"]], bias=tr[draft["direction"]]))
        guard_notes = []
        if period == "short":
            if data.get("anomaly_window"):
                guard_notes.append(tr["draft_guard_anomaly"])
            if data.get("spot_squeeze"):
                guard_notes.append(tr["draft_guard_squeeze"])
        panels[period] = dict(
            **data, period=period, title=tr["weather_" + period],
            label=tr[period + "_" + state], scaled=tr["sigma_" + period],
            warning=tr["wait_" + period] if state in ("wind_conflict", "storm_defensive") else "",
            guard_notes=guard_notes,
            drafts=cards,
        )
    ctx["weather"] = panels


@never_cache
@private
@require_GET
def page(req, tab="overview"):
    if tab not in NAV:
        raise Http404
    ctx = context(req, tab)
    d = req.GET
    a, src, c = ctx["asset"], ctx["src"], ctx["control"]
    hourly = {}
    if tab in ("overview", "risk"):
        ctx["upcoming"] = upcoming_events(ctx["clock"])
        ctx["recent_events"] = recent_macro_events(ctx["clock"])
    if tab in ("overview", "market", "probability", "risk"):
        options = ["1H", "4H", "1D"] if src == "history" else list(MS)
        frame = d.get("interval", "1H") if tab == "market" else "1H"
        if frame not in options:
            frame = "1H"
        values = [
            summary(x, src, frame, ctx["clock"])
            for x in (ctx["assets"] if tab == "overview" else [a])
        ]
        if frame == "1H":
            hourly = {q["asset"]: q for q in values}
        m = next(x for x in values if x["asset"] == a)
        ctx.update(m=m, quotes=values, interval=frame, intervals=options)
        if tab == "overview":
            # Sparklines need only price history and change, not internal regime labels.
            ctx["sparks"] = [
                {"chart": q.get("chart", [])[-30:], "change": q.get("change")} for q in values
            ]
        if m.get("empty") and tab == "risk":
            weather_panels(ctx)
        if not m.get("empty"):
            price = m["price"]
            cutoff = stamp(ctx["clock"]) if src == "live" else m["ts"]
            ctx.update(chart=m["chart"], extra=extras(a, src, cutoff))
            if tab in ("overview", "market", "risk"):
                ctx["cockpit"] = cockpit_metrics(a, src, m, cutoff)
            if tab in ("overview", "market"):
                try:
                    target_price = float(c.options.get("target_" + a))
                except (ValueError, TypeError, OverflowError):
                    target_price = 0
                ctx.update(
                    overlays=dict(
                        target_price=target_price
                        if isfinite(target_price) and target_price > 0 else None,
                        high_24h=m["high_24h"],
                        low_24h=m["low_24h"],
                    ),
                )
            if tab in ("overview", "risk"):
                weather_panels(ctx)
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
                    ctx["horizons"] = multi_horizon_targets(a, src, target)
                    if d.get("alt_target", "").strip():
                        try:
                            alt_target = num(d, "alt_target", Decimal("0.0001"), 10**8)
                            ctx["alt_target"] = alt_target
                            ctx["race"] = dual_barrier_race(
                                a, src, target, float(alt_target), hours
                            )
                        except (ValueError, ArithmeticError):
                            ctx["race"] = {"error": "无法计算双边赛跑，请检查对照警戒价及数据。"}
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
    ctx["ticker"] = [hourly.get(symbol) or summary(symbol, src) for symbol in ("BTC", "ETH")]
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
            j.title = KINDS.get(j.kind)
            j.view = job_view(j)
        ctx.update(kinds=KINDS, tasks=tasks)
    if tab == "system":
        from ..services.quality import report

        ctx["quality"] = report()
        ctx.update(
            levels=LEVELS,
            missing_permissions=missing_permissions(),
            has_release_key=bool(os.getenv("MS_RELEASE_PUBLIC", "").strip()),
            selected=c.options.get("levels", LEVELS),
            batches=Batch.objects.order_by("-day")[:14],
            audit=Audit.objects.order_by("-pk")[:30],
            datasets=Dataset.objects.order_by("imported"),
            budget=Request.objects.filter(at__gte=now() - timedelta(hours=24)).count(),
            cap=CAP,
        )
    return remember_language(render(req, "base.html", ctx), req.GET.get("lang"))

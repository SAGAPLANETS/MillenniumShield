from datetime import timedelta

from django.db import transaction
from django.utils.timezone import now

from ..web.models import Control, Event, Notice

LABELS = {
    "SHORT_DROP": "短时下跌",
    "HIGH_VOLATILITY": "异常波动",
    "FUNDING_CROWDING": "资金费率拥挤",
    "BASIS_DISLOCATION": "成交价偏离标记价",
    "DEAD_WATER_BREAKOUT": "压缩突破",
    "LIQUIDITY_SWEEP_TRAP": "流动性扫盘",
    "GAP": "行情中断",
    "SYSTEM": "采集预检异常",
    "TARGET": "价格触达",
    "TREND": "市场状态突变",
    "DISK": "归档剩余空间不足",
}
LEVELS = ["紧急", "警告", "提醒", "系统", "报告"]


def allowed(level):
    return level in Control.read().options.get("levels", LEVELS)


def collection_problem(control, at):
    if not control.enabled:
        return None
    if control.state.startswith("暂停"):
        return control.display_state
    if not control.heartbeat or at - control.heartbeat > timedelta(minutes=4):
        return "未收到近期心跳，请检查 collector 容器"
    return None


def event_text(asset, code, detail):
    return f"{asset} · {LABELS.get(code, code)} · {detail}"


def finish(event):
    event.ended = now()
    event.save(update_fields=["ended"])
    Notice.objects.filter(event=event, status="待发送").update(status="已过期")


@transaction.atomic
def transition(asset, code, active, level, detail, *, live, notify_recovery=True):
    if not live or active is None:
        return
    e = (
        Event.objects.select_for_update()
        .filter(asset=asset, code=code, ended=None)
        .first()
    )
    text = event_text(asset, code, detail)
    # A new preflight failure supersedes the old cause, without implying recovery.
    if active and e and code == "SYSTEM" and e.message != text:
        finish(e)
        e = None
    if bool(e) == active:
        return
    if active:
        e = Event.objects.create(asset=asset, code=code, message=text, level=level)
    else:
        finish(e)
        if not notify_recovery:
            return
    if allowed(level):
        Notice.objects.get_or_create(
            key=f"event:{e.pk}:{int(active)}",
            defaults={
                "event": e,
                "text": f"【{level if active else '恢复'}】{text}  #{e.pk}",
            },
        )

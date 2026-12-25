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


@transaction.atomic
def transition(asset, code, active, level, detail, *, live):
    if not live or active is None:
        return
    e = (
        Event.objects.select_for_update()
        .filter(asset=asset, code=code, ended=None)
        .first()
    )
    if bool(e) == active:
        return
    text = f"{asset} · {LABELS.get(code, code)} · {detail}"
    if active:
        e = Event.objects.create(asset=asset, code=code, message=text, level=level)
    else:
        e.ended = now()
        e.save(update_fields=["ended"])
        Notice.objects.filter(event=e, status="待发送").update(status="已过期")
    if allowed(level):
        Notice.objects.get_or_create(
            key=f"event:{e.pk}:{int(active)}",
            defaults=dict(
                event=e, text=f"【{level if active else '恢复'}】{text}  #{e.pk}"
            ),
        )

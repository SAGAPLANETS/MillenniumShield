from decimal import Decimal as D
from statistics import mean

from django.db import transaction
from django.utils.timezone import now

from development.forecast.countertrend_events import Tracker
from development.forecast.slim_step05_v2 import compute_slim_regime_forecast
from development.macro_cycle.data_governance import causal_one_sided_detrend

from ..domain.grid import replay
from ..services.market import MS, candles, contiguous, human, inst
from ..web.models import Job, Point

KINDS = {
    "grid": "网格路径回测",
    "score": "滚动历史模型评分",
    "macro": "宏观周期研究",
    "counter": "逆趋势事件回放",
}


def evaluate(job):
    p = job.args

    def cancelled():
        return bool(job.pk and Job.objects.filter(pk=job.pk, status="已取消").exists())

    a = p["asset"]
    n = p["days"] * 24
    asof = job.created
    rows = contiguous(candles(a, "1H", "history", n, at=asof), MS["1H"])
    if len(rows) < 264:
        raise ValueError("连续样本不足")
    closes = [float(r.c) for r in rows]
    result = {
        "类型": KINDS[job.kind],
        "数据": "历史研究库 · 回放，未经前瞻认证",
        "样本数": len(rows),
        "品种": a,
        "截至": human(rows[-1].ts + 3600000),
    }
    if job.kind == "score":
        losses = []
        cover = []
        ignored = 0
        for i in range(240, len(rows) - 23, 24):
            if i % 240 == 0 and cancelled():
                raise ValueError("任务取消")
            pred = compute_slim_regime_forecast(closes[i - 240 : i], 24)
            if pred["abstain_recommended"]:
                ignored += 1
                continue
            truth = closes[i + 23]
            losses.append((pred["prob_up"] - int(truth > closes[i - 1])) ** 2)
            cover.append(pred["p10_price"] <= truth <= pred["p90_price"])
        result.update(
            期限="24 小时", 有效窗口=len(losses), 弃权次数=ignored, 基准Brier=0.25
        )
        if losses:
            result.update(
                Brier=round(mean(losses), 5),
                相对基准技能=round(1 - mean(losses) * 4, 5),
                区间覆盖率=round(mean(cover), 4),
            )
    elif job.kind == "counter":
        for label, sign in [("上行假设", 1), ("下行假设", -1)]:
            tr = Tracker(sign, 0.005, closes[0])
            for i, r in enumerate(rows):
                tr.advance(i, float(r.c), float(r.h), float(r.l))
            result[label] = {
                "确认次数": tr.confirmed_count,
                "盘中触及": tr.edges,
                "当前阶段": tr.phase,
            }
        result["假设"] = "1 小时研究尺度，偏离 0.5%，不与旧版 15 分钟评分合并"
    elif job.kind == "macro":
        pts = list(
            Point.objects.filter(
                asset="US10Y", kind="YIELD", ts__lt=rows[-1].ts
            ).order_by("-ts")[:252]
        )[::-1]
        if len(pts) < 60:
            raise ValueError("收益率样本不足")
        y = [float(x.value) for x in pts]
        result.update(
            样本="美国十年期国债收益率，MCSRE 单边去趋势",
            观测日期=human(pts[-1].ts)[:10],
            收益率百分比=y[-1],
            趋势偏差={
                str(w): round(causal_one_sided_detrend(y, w)[-1], 5)
                for w in [5, 20, 60]
            },
            备注="只按观测日期描述，未认证首次发布时间",
        )
    else:
        marks = candles(a, "1H", "history", len(rows), "MARK", asof)
        funds = dict(
            Point.objects.filter(
                asset=inst(a),
                source="history",
                kind="SETTLED_FUNDING",
                ts__gte=rows[0].ts,
                ts__lte=rows[-1].ts,
            ).values_list("ts", "value")
        )
        for name, first in [("先高后低", True), ("先低后高", False)]:
            r = replay(
                inst(a),
                rows,
                marks,
                funds,
                D(p["capital"]),
                D(p["leverage"]),
                D(p["qty"]),
                D(p["spacing"]) / 100,
                first,
                cancelled=cancelled,
            )
            curve = r.pop("路径")
            r["权益抽样"] = curve[:: max(1, len(curve) // 8)]
            result[name] = r
        result.update(
            每格张数=str(p["qty"]),
            假设="六档多头网格，按小数张模拟，单次最多成交每格的 50%，不按交易所最小张数取整。滑点 5 bps，其余合约参数采用 1.0 快照。缺失资金费按零做敏感性分析。",
            路径顺序="未知，两个同步标记价路径仅作情景估计",
        )
    return result


def once():
    with transaction.atomic():
        j = Job.objects.select_for_update().filter(status="等待").order_by("pk").first()
        if not j:
            return
        j.status = "运行中"
        j.save()
    try:
        result = evaluate(j)
        status = "完成"
    except (ValueError, ArithmeticError) as e:
        result = {"原因": str(e)}
        status = "失败"
    except Exception as e:
        result = {"原因": type(e).__name__}
        status = "失败"
    Job.objects.filter(pk=j.pk, status="运行中").update(
        status=status, result=result, updated=now()
    )

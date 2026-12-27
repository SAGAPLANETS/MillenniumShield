"""Single-account long-grid replay. Two explicit intrabar path hypotheses."""

from decimal import Decimal as D

from development.step08.track_c_stress import get_contract_spec, lookup_tier


def replay(
    asset,
    rows,
    marks,
    funding,
    capital,
    leverage,
    qty,
    step,
    high_first,
    fill=D("0.5"),
    slip=D("0.0005"),
    cancelled=None,
):
    spec = get_contract_spec(asset)
    if (
        not rows
        or len(rows) != len(marks)
        or any(r.ts != m.ts for r, m in zip(rows, marks))
    ):
        raise ValueError("标记价未完整对齐")
    qty = D(str(qty))
    if not qty.is_finite() or not 0 < qty <= 100000:
        raise ValueError("每格张数须大于 0 且不超过 100000")
    if not (0 < fill <= 1 and 0 < step < D(".15") and 0 < leverage <= 100):
        raise ValueError("网格参数无效")
    # Research models proportional fills without rounding to exchange order lots.
    q = qty * fill
    tick = spec.tick_sz
    base = rows[0].o
    levels = [
        (base * (1 - step * i) / tick).to_integral_value() * tick for i in range(7)
    ]
    if len(set(levels)) != 7:
        raise ValueError("格距小于最小价格变动")
    ct = spec.ct_val
    wallet = capital
    lots = {}
    fees = fund = realized = turnover = slippage = D(0)
    trade_count = 0
    missing = 0
    peak = capital
    dd = D(0)
    curve = []

    def position():
        return sum((n for _, n in lots.values()), D(0))

    def equity(mp):
        return wallet + sum(((mp - price) * n * ct for price, n in lots.values()), D(0))

    def margin(mp):
        size = position()
        tier = lookup_tier(spec, size)
        if size and equity(mp) <= size * ct * mp * (tier.mmr + spec.taker_fee):
            return "触发强平边界"
        reserve = sum(
            levels[i] * (qty - lots.get(i, (0, 0))[1]) * ct for i in range(1, 7)
        )
        if leverage > lookup_tier(spec, qty * 6).max_leverage or (
            reserve + size * ct * mp
        ) / leverage > equity(mp):
            return "保证金不足，暂停"

    def finish(status, mp):
        net = equity(mp)
        worst = max(dd, 1 - net / peak)
        if abs(net - (capital + turnover - fees - fund + position() * ct * mp)) > D(
            "0.000001"
        ):
            raise ArithmeticError("账本不平")
        return dict(
            状态=status,
            期末权益=round(float(net), 3),
            已实现=round(float(realized), 3),
            手续费=round(float(fees), 4),
            资金费=round(float(fund), 4),
            资金费缺失次数=missing,
            滑点=round(float(slippage), 4),
            最大回撤百分比=round(float(worst * 100), 2),
            成交次数=trade_count,
            期末张数=float(position()),
            路径=curve,
        )

    order = ("o", "h", "l", "c") if high_first else ("o", "l", "h", "c")
    last = base
    mark = marks[0].o
    for idx, (row, m) in enumerate(zip(rows, marks)):
        if cancelled and idx % 128 == 0 and cancelled():
            raise ValueError("任务取消")
        if row.ts % 28800000 == 0 and lots:
            if row.ts not in funding:
                missing += 1
            payment = funding.get(row.ts, D(0)) * position() * ct * m.o
            fund += payment
            wallet -= payment
        for field in order:
            end = getattr(row, field)
            mp = getattr(m, field)
            up = end > last
            crosses = [
                i
                for i in range(1, 7)
                if (
                    i in lots and last < levels[i - 1] <= end
                    if up
                    else end <= levels[i] < last and lots.get(i, (0, 0))[1] < qty
                )
            ]
            for i in sorted(crosses, reverse=up) + [0]:
                level = levels[i - 1 if up else i] if i else end
                current = (
                    mark + (mp - mark) * (level - last) / (end - last)
                    if i and field != "o"
                    else mp
                )
                reason = margin(current)
                if reason:
                    return finish(reason, current)
                if i:
                    old, held = lots.get(i, (D(0), D(0)))
                    n = min(q, held if up else qty - held)
                    px = level * (1 - slip if up else 1 + slip)
                    fee = px * n * ct * spec.maker_fee
                    fees += fee
                    wallet -= fee
                    slippage += abs(px - level) * ct * n
                    turnover += (1 if up else -1) * px * n * ct
                    trade_count += 1
                    if up:
                        gain = (px - old) * n * ct
                        realized += gain
                        wallet += gain
                        if n == held:
                            del lots[i]
                        else:
                            lots[i] = (old, held - n)
                    else:
                        lots[i] = ((old * held + px * n) / (held + n), held + n)
                    reason = margin(current)
                    if reason:
                        return finish(reason, current)
                net = equity(current)
                peak = max(net, peak)
                dd = max(dd, 1 - net / peak)
            last, mark = end, mp
        curve.append(round(float(equity(mp)), 2))
    return finish("资金费不完整，仅供敏感性分析" if missing else "模拟完成", mark)

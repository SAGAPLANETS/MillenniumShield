"""Optional 3-tier Bark rapid-move & basis watchdog worker.

Disabled by default. Requires MS_BARK_ENABLED=1 and a valid MS_BARK_URL in .env.
Read-only public OKX market feeds only (zero trading API, zero credentials in code).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import datetime as dt
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from django.conf import settings

BJT = dt.timezone(dt.timedelta(hours=8))
HTTP_HEADERS = {"User-Agent": "MillenniumShield-BarkWatchdog/1.1"}
PRICE_LINE_RE = re.compile(
    r"^\s*([A-Za-z0-9_-]+)\s*(>=|<=)\s*([0-9]+(?:\.[0-9]+)?)\s*(?:@(mark|swap))?\s*(?::\s*(.*))?$",
    re.IGNORECASE,
)

DEFAULT_CONFIG: dict[str, Any] = {
    "bark_base_url": "",
    "bark_group": "MillenniumShield",
    "deadman_ping_url": "",
    "offline_monitor": {
        "consecutive_failures_to_alert": 5,
        "stale_data_seconds": 180,
        "offline_alert_cooldown_seconds": 900,
    },
    "anomaly_filter": {
        "single_rail_divergence_pct": 1.0,
        "reference_flat_pct": 0.2,
        "min_1m_quote_vol_usd": 50000.0,
        "anomaly_alert_cooldown_seconds": 600,
    },
    "tiers": {
        "1": {
            "label": "🟢 一档·轻微提示",
            "level": "active",
            "volume": None,
            "call": 0,
            "sound": "bell",
            "burst_count": 1,
            "burst_interval_seconds": 0,
            "cooldown_seconds": 1800,
        },
        "2": {
            "label": "🟠 二档·较严重预警",
            "level": "critical",
            "volume": 5,
            "call": 0,
            "sound": "bell",
            "burst_count": 2,
            "burst_interval_seconds": 3,
            "cooldown_seconds": 1200,
        },
        "3": {
            "label": "🔴 三档·急涨急跌红警",
            "level": "critical",
            "volume": 10,
            "call": 1,
            "sound": "alarm",
            "burst_count": 3,
            "burst_interval_seconds": 3,
            "cooldown_seconds": 900,
        },
    },
    "thresholds": {
        "ETH-USDT-SWAP": {
            "oi_shift_pct": 1.2,
            "tier1": {
                "move_1m_pct": 0.5,
                "move_5m_pct": 0.8,
                "move_15m_pct": 1.2,
                "move_1h_pct": 2.0,
                "move_4h_pct": 3.0,
                "basis_bps": 18.0,
            },
            "tier2": {
                "move_1m_pct": 0.7,
                "move_5m_pct": 1.1,
                "move_15m_pct": 1.6,
                "move_1h_pct": 2.8,
                "move_4h_pct": 4.5,
                "basis_bps": 25.0,
            },
            "tier3": {
                "move_1m_pct": 1.0,
                "move_5m_pct": 1.5,
                "move_15m_pct": 2.2,
                "move_1h_pct": 4.0,
                "move_4h_pct": None,
                "basis_bps": None,
            },
        },
        "BTC-USDT-SWAP": {
            "oi_shift_pct": 1.0,
            "tier1": {
                "move_1m_pct": 0.4,
                "move_5m_pct": 0.7,
                "move_15m_pct": 1.0,
                "move_1h_pct": 1.6,
                "move_4h_pct": 2.5,
                "basis_bps": 15.0,
            },
            "tier2": {
                "move_1m_pct": 0.6,
                "move_5m_pct": 0.9,
                "move_15m_pct": 1.3,
                "move_1h_pct": 2.2,
                "move_4h_pct": 3.5,
                "basis_bps": 20.0,
            },
            "tier3": {
                "move_1m_pct": 0.8,
                "move_5m_pct": 1.2,
                "move_15m_pct": 1.8,
                "move_1h_pct": 3.5,
                "move_4h_pct": None,
                "basis_bps": None,
            },
        },
    },
    "emergency_price_lines": [],
}


def iso_bjt() -> str:
    return dt.datetime.now(BJT).isoformat(timespec="seconds")


def validate_endpoint_url(raw: str, *, require_path: bool = True) -> str:
    url = (raw or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise ValueError("Bark 推送地址格式无效")
    if parsed.username or parsed.password:
        raise ValueError("Bark 推送地址格式无效")
    if require_path and not parsed.path.strip("/"):
        raise ValueError("Bark 推送地址缺少设备路径")
    return url


def parse_price_lines(spec: str) -> list[dict[str, Any]]:
    """Parse MS_BARK_PRICE_LINES such as 'ETH>=1650:防守线,BTC<=45000@mark:下沿'."""
    lines: list[dict[str, Any]] = []
    if not (spec or "").strip():
        return lines
    for raw_item in re.split(r"[,;\n]+", spec):
        item = raw_item.strip()
        if not item:
            continue
        m = PRICE_LINE_RE.match(item)
        if not m:
            raise ValueError("Bark 保命线配置格式无效")
        sym, op, price_s, mode_s, note = m.groups()
        sym_up = sym.upper()
        inst = sym_up if "-" in sym_up else f"{sym_up}-USDT-SWAP"
        price = float(price_s)
        if not math.isfinite(price) or price <= 0:
            raise ValueError("Bark 保命线价格必须为正数")
        lines.append(
            {
                "inst": inst,
                "op": op,
                "price": price,
                "use_mark": (mode_s or "").lower() == "mark",
                "note": (note or "").strip() or "自定义保命预警线",
                "enabled": True,
            }
        )
    return lines


def _parse_volume_override(env_name: str, default: int) -> int:
    raw = os.getenv(env_name, "").strip()
    if not raw:
        return default
    try:
        val = int(raw)
    except ValueError as exc:
        raise ValueError(f"{env_name} 必须为 0-10 的整数") from exc
    if not 0 <= val <= 10:
        raise ValueError(f"{env_name} 必须为 0-10 的整数")
    return val


def load_env_config() -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["bark_base_url"] = validate_endpoint_url(
        os.getenv("MS_BARK_URL", ""), require_path=True
    )
    group = os.getenv("MS_BARK_GROUP", "").strip()
    if group:
        cfg["bark_group"] = group[:64]
    deadman = os.getenv("MS_BARK_DEADMAN_URL", "").strip()
    if deadman:
        cfg["deadman_ping_url"] = validate_endpoint_url(deadman, require_path=False)
    cfg["tiers"]["2"]["volume"] = _parse_volume_override("MS_BARK_TIER2_VOLUME", 5)
    cfg["tiers"]["3"]["volume"] = _parse_volume_override("MS_BARK_TIER3_VOLUME", 10)
    cfg["emergency_price_lines"] = parse_price_lines(
        os.getenv("MS_BARK_PRICE_LINES", "")
    )
    return cfg


def state_path() -> Path:
    return Path(settings.DATA) / "bark_state.json"


def log_path() -> Path:
    return Path(settings.DATA) / "bark_events.jsonl"


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
        encoding="utf-8",
    ) as fh:
        fh.write(json.dumps(data, ensure_ascii=False, indent=2))
        tmp = Path(fh.name)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def append_event_log(record: dict[str, Any]) -> None:
    p = log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def okx_get(path_and_query: str, timeout: float = 10.0, retries: int = 2) -> list[Any]:
    url = f"https://www.okx.com{path_and_query}"
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = httpx.get(
                url, headers=HTTP_HEADERS, timeout=timeout, trust_env=False
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("code") == "0":
                return payload.get("data", [])
            last_exc = RuntimeError(
                f"OKX API error {payload.get('code')}: {payload.get('msg')}"
            )
        except Exception as exc:
            last_exc = exc
        if attempt < retries:
            time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"OKX_GET_FAILED:{path_and_query}:{type(last_exc).__name__}")


def _post_bark(url: str, payload: dict[str, Any], timeout: float = 8.0) -> dict[str, Any]:
    resp = httpx.post(
        url,
        json=payload,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": HTTP_HEADERS["User-Agent"],
        },
        timeout=timeout,
        trust_env=False,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise RuntimeError("Bark invalid JSON payload")
    return data


def send_bark_tier(
    cfg: dict[str, Any],
    tier: int,
    title: str,
    body: str,
    *,
    force_burst: int | None = None,
) -> dict[str, Any]:
    base = str(cfg["bark_base_url"]).rstrip("/")
    tcfg = cfg.get("tiers", {}).get(str(tier), {})
    burst_count = max(
        1, int(force_burst if force_burst is not None else tcfg.get("burst_count", 1))
    )
    burst_interval = max(0.0, float(tcfg.get("burst_interval_seconds", 3)))
    level = tcfg.get("level", "active")

    last_resp: dict[str, Any] = {}
    for idx in range(burst_count):
        params: dict[str, Any] = {
            "title": title if idx == 0 else f"{title} ({idx + 1}/{burst_count})",
            "body": body,
            "group": cfg.get("bark_group", "MillenniumShield"),
            "level": level,
        }
        if tcfg.get("sound"):
            params["sound"] = tcfg["sound"]
        if level == "critical":
            if tcfg.get("volume") is not None:
                params["volume"] = int(tcfg["volume"])
            if tcfg.get("call"):
                params["call"] = 1

        sent_ok = False
        last_err = "unknown"
        for attempt in range(3):
            try:
                last_resp = _post_bark(base + "/", params, timeout=8.0)
                if int(last_resp.get("code", 0)) == 200:
                    sent_ok = True
                    break
                last_err = f"code={last_resp.get('code')}"
            except Exception as exc:
                last_err = type(exc).__name__
            time.sleep(0.8 * (attempt + 1))
        if not sent_ok:
            raise RuntimeError(f"BARK_PUSH_FAILED:{last_err}")
        if idx + 1 < burst_count and burst_interval > 0:
            time.sleep(burst_interval)
    return {"tier": tier, "burst_sent": burst_count, "code": last_resp.get("code")}


def ping_deadman(cfg: dict[str, Any]) -> None:
    url = str(cfg.get("deadman_ping_url") or "").strip()
    if not url:
        return
    try:
        httpx.get(url, headers=HTTP_HEADERS, timeout=5.0, trust_env=False)
    except Exception:
        pass


def _valid_pos(x: Any) -> float:
    val = float(x)
    if not math.isfinite(val) or val <= 0:
        raise ValueError(f"INVALID_NON_POSITIVE_PRICE:{x}")
    return val


def fetch_snapshot(swap_inst: str, *, stale_limit_sec: float = 180.0) -> dict[str, Any]:
    ccy = swap_inst.split("-")[0]
    spot_inst = f"{ccy}-USDT"
    now_ms = time.time() * 1000.0

    endpoints = {
        "swap_tk": f"/api/v5/market/ticker?instId={swap_inst}",
        "spot_tk": f"/api/v5/market/ticker?instId={spot_inst}",
        "mark_tk": f"/api/v5/public/mark-price?instId={swap_inst}&instType=SWAP",
        "c1m": f"/api/v5/market/candles?instId={swap_inst}&bar=1m&limit=3",
        "c5m": f"/api/v5/market/candles?instId={swap_inst}&bar=5m&limit=6",
        "c1h": f"/api/v5/market/candles?instId={swap_inst}&bar=1H&limit=5",
        "oi": f"/api/v5/rubik/stat/contracts/open-interest-volume?ccy={ccy}&period=5m",
        "tk": f"/api/v5/rubik/stat/taker-volume-contract?instId={swap_inst}&period=5m&limit=2",
    }

    fetched: dict[str, Any] = {}
    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {k: ex.submit(okx_get, path) for k, path in endpoints.items()}
        for k, fut in futs.items():
            try:
                fetched[k] = fut.result()
            except Exception as exc:
                errors[k] = type(exc).__name__

    for req_k in ("swap_tk", "c1m", "c5m", "c1h"):
        if req_k not in fetched or not fetched[req_k]:
            raise RuntimeError(
                f"DATA_SOURCE_MISSING:{req_k}:{errors.get(req_k, 'empty')}"
            )

    swap_row = fetched["swap_tk"][0]
    swap_px = _valid_pos(swap_row["last"])
    swap_ts_ms = float(swap_row["ts"])
    age_sec = (now_ms - swap_ts_ms) / 1000.0
    if age_sec > stale_limit_sec or age_sec < -30.0:
        raise RuntimeError(f"DATA_SOURCE_STALE:age={age_sec:.1f}s")

    spot_px = _valid_pos(fetched["spot_tk"][0]["last"]) if fetched.get("spot_tk") else None
    mark_px = _valid_pos(fetched["mark_tk"][0]["markPx"]) if fetched.get("mark_tk") else None

    basis_bps = ((swap_px - spot_px) / spot_px) * 10000.0 if spot_px else 0.0
    mark_diff_pct = ((swap_px - mark_px) / mark_px) * 100.0 if mark_px else 0.0
    spot_diff_pct = ((swap_px - spot_px) / spot_px) * 100.0 if spot_px else 0.0

    c1m = fetched["c1m"]
    open_1m = _valid_pos(c1m[0][1])
    high_1m = _valid_pos(c1m[0][2])
    low_1m = _valid_pos(c1m[0][3])
    if high_1m < low_1m:
        raise RuntimeError("DATA_SOURCE_CORRUPT_OHLC_1M")
    vol_1m_quote = float(c1m[0][7])
    move_1m_pct = ((swap_px - open_1m) / open_1m) * 100.0
    amp_1m_pct = ((high_1m - low_1m) / low_1m) * 100.0

    c5 = fetched["c5m"]
    open_5m = _valid_pos(c5[0][1])
    high_5m = _valid_pos(c5[0][2])
    low_5m = _valid_pos(c5[0][3])
    move_5m_pct = ((swap_px - open_5m) / open_5m) * 100.0
    amp_5m_pct = ((high_5m - low_5m) / low_5m) * 100.0

    open_15m = _valid_pos(c5[2][1]) if len(c5) >= 3 else open_5m
    high_15m = max(_valid_pos(x[2]) for x in c5[:3])
    low_15m = min(_valid_pos(x[3]) for x in c5[:3])
    move_15m_pct = ((swap_px - open_15m) / open_15m) * 100.0
    amp_15m_pct = ((high_15m - low_15m) / low_15m) * 100.0

    c1h = fetched["c1h"]
    open_1h = _valid_pos(c1h[0][1])
    high_1h = _valid_pos(c1h[0][2])
    low_1h = _valid_pos(c1h[0][3])
    move_1h_pct = ((swap_px - open_1h) / open_1h) * 100.0
    amp_1h_pct = ((high_1h - low_1h) / low_1h) * 100.0

    span_4h = c1h[:4] if len(c1h) >= 4 else c1h
    open_4h = _valid_pos(span_4h[-1][1])
    high_4h = max(_valid_pos(x[2]) for x in span_4h)
    low_4h = min(_valid_pos(x[3]) for x in span_4h)
    move_4h_pct = ((swap_px - open_4h) / open_4h) * 100.0
    amp_4h_pct = ((high_4h - low_4h) / low_4h) * 100.0

    vol_now = float(c5[0][7])
    prior_vols = [float(x[7]) for x in c5[1:5]]
    vol_avg = (sum(prior_vols) / len(prior_vols)) if prior_vols else 0.0
    vol_ratio = (vol_now / vol_avg) if vol_avg > 0 else 0.0

    oi_shift_15m_pct = 0.0
    oi_rows = fetched.get("oi") or []
    if len(oi_rows) >= 4:
        oi_now = float(oi_rows[0][1])
        oi_prev = float(oi_rows[3][1])
        if oi_prev > 0:
            oi_shift_15m_pct = ((oi_now - oi_prev) / oi_prev) * 100.0

    taker_bs = None
    tk_rows = fetched.get("tk") or []
    if tk_rows:
        sell_v = float(tk_rows[0][1])
        buy_v = float(tk_rows[0][2])
        taker_bs = (buy_v / sell_v) if sell_v > 0 else None

    return {
        "ts": iso_bjt(),
        "inst": swap_inst,
        "ccy": ccy,
        "swap_px": swap_px,
        "spot_px": spot_px,
        "mark_px": mark_px,
        "data_age_sec": round(age_sec, 1),
        "basis_bps": round(basis_bps, 2),
        "mark_diff_pct": round(mark_diff_pct, 3),
        "spot_diff_pct": round(spot_diff_pct, 3),
        "vol_1m_quote": round(vol_1m_quote, 1),
        "move_1m_pct": round(move_1m_pct, 3),
        "amp_1m_pct": round(amp_1m_pct, 3),
        "move_5m_pct": round(move_5m_pct, 3),
        "amp_5m_pct": round(amp_5m_pct, 3),
        "move_15m_pct": round(move_15m_pct, 3),
        "amp_15m_pct": round(amp_15m_pct, 3),
        "move_1h_pct": round(move_1h_pct, 3),
        "amp_1h_pct": round(amp_1h_pct, 3),
        "move_4h_pct": round(move_4h_pct, 3),
        "amp_4h_pct": round(amp_4h_pct, 3),
        "vol_ratio": round(vol_ratio, 2),
        "oi_shift_15m_pct": round(oi_shift_15m_pct, 3),
        "taker_bs": round(taker_bs, 2) if taker_bs is not None else None,
        "partial_errors": errors,
    }


def classify_quote_integrity(
    snap: dict[str, Any],
    prev_snap: dict[str, Any] | None,
    cfg: dict[str, Any],
) -> tuple[str, str]:
    """Zero-delay 3-rail cross-check: REAL_MARKET | SINGLE_RAIL_ANOMALY | DATA_FAULT."""
    af = cfg.get("anomaly_filter", {})
    div_pct = float(af.get("single_rail_divergence_pct", 1.0))
    ref_flat_pct = float(af.get("reference_flat_pct", 0.2))
    min_vol = float(af.get("min_1m_quote_vol_usd", 50000.0))

    swap_px = snap.get("swap_px")
    spot_px = snap.get("spot_px")
    mark_px = snap.get("mark_px")
    if swap_px is None or swap_px <= 0:
        return "DATA_FAULT", "永续价格无效"

    if spot_px and mark_px:
        spot_mark_gap_pct = abs((spot_px - mark_px) / mark_px) * 100.0
        swap_spot_gap_pct = abs((swap_px - spot_px) / spot_px) * 100.0
        swap_mark_gap_pct = abs((swap_px - mark_px) / mark_px) * 100.0

        ref_moved_pct = None
        if prev_snap and prev_snap.get("spot_px") and prev_snap.get("mark_px"):
            sp_chg = abs((spot_px - prev_snap["spot_px"]) / prev_snap["spot_px"]) * 100.0
            mk_chg = abs((mark_px - prev_snap["mark_px"]) / prev_snap["mark_px"]) * 100.0
            ref_moved_pct = max(sp_chg, mk_chg)

        single_swap_glitch = (
            swap_spot_gap_pct >= div_pct
            and swap_mark_gap_pct >= div_pct
            and spot_mark_gap_pct <= ref_flat_pct
            and (
                float(snap.get("vol_1m_quote", 0.0)) < min_vol
                or (ref_moved_pct is not None and ref_moved_pct <= ref_flat_pct)
            )
        )
        if single_swap_glitch:
            return (
                "SINGLE_RAIL_ANOMALY",
                f"仅永续单边报价偏离 {swap_mark_gap_pct:.2f}%（现货 {spot_px:.2f} 与标记价 {mark_px:.2f} 仅差 {spot_mark_gap_pct:.2f}%，1m成交额 {snap.get('vol_1m_quote', 0):.0f}U），疑似单轨异常报价/薄盘毛刺",
            )

        single_spot_glitch = (
            spot_mark_gap_pct >= div_pct
            and swap_spot_gap_pct >= div_pct
            and swap_mark_gap_pct <= ref_flat_pct
        )
        if single_spot_glitch:
            return (
                "SINGLE_RAIL_ANOMALY",
                f"仅现货单轨报价异常（现货 {spot_px:.2f} 偏离永续/标记价 {spot_mark_gap_pct:.2f}%），已拦截假基差误报",
            )

    return "REAL_MARKET", "三轨交叉校验一致"


def explain_shock(snap: dict[str, Any], oi_thresh: float) -> str:
    candidates = [
        snap["move_1m_pct"],
        snap["move_5m_pct"],
        snap["move_15m_pct"],
        snap["move_1h_pct"],
        snap["move_4h_pct"],
    ]
    dom = max(candidates, key=lambda v: abs(v))
    direction_up = dom >= 0
    oi = snap["oi_shift_15m_pct"]
    basis = snap["basis_bps"]
    bs = snap["taker_bs"]

    if direction_up:
        if oi <= -oi_thresh:
            driver = "空头连环强平/轧空（涨价+持仓大降）"
        elif oi >= oi_thresh:
            driver = "杠杆追多拉盘（涨价+持仓大增）"
        else:
            driver = "多头急拉（换手放大）"
    else:
        if oi <= -oi_thresh:
            driver = "多头连环强平/踩踏（跌价+持仓大降）"
        elif oi >= oi_thresh:
            driver = "空头加仓砸盘（跌价+持仓大增）"
        else:
            driver = "卖盘集中下压"

    basis_tag = (
        f"大幅升水 {basis:+.1f}bps"
        if basis >= 15
        else (f"大幅贴水 {basis:+.1f}bps" if basis <= -15 else f"基差 {basis:+.1f}bps")
    )
    bs_tag = f"5m买卖比 {bs:.2f}" if bs is not None else "买卖比 N/A"
    return f"{driver}；{basis_tag}；{bs_tag}"


def evaluate_highest_tier(
    snap: dict[str, Any], inst_cfg: dict[str, Any]
) -> tuple[int, list[str], str]:
    """Return (highest_tier 0..3, hit_reasons, direction)."""
    for tier in (3, 2, 1):
        t = inst_cfg.get(f"tier{tier}")
        if not t:
            continue
        reasons: list[str] = []
        dir_votes: list[float] = []

        if t.get("move_1m_pct") is not None:
            if abs(snap["move_1m_pct"]) >= float(t["move_1m_pct"]):
                reasons.append(f"1m {snap['move_1m_pct']:+.2f}%")
                dir_votes.append(snap["move_1m_pct"])
            elif snap["amp_1m_pct"] >= float(t["move_1m_pct"]) * 1.45:
                reasons.append(f"1m振幅 {snap['amp_1m_pct']:.2f}%")
                dir_votes.append(snap["move_1m_pct"])

        if t.get("move_5m_pct") is not None:
            if abs(snap["move_5m_pct"]) >= float(t["move_5m_pct"]):
                reasons.append(f"5m {snap['move_5m_pct']:+.2f}%")
                dir_votes.append(snap["move_5m_pct"])
            elif snap["amp_5m_pct"] >= float(t["move_5m_pct"]) * 1.4:
                reasons.append(f"5m振幅 {snap['amp_5m_pct']:.2f}%")
                dir_votes.append(snap["move_5m_pct"])

        if t.get("move_15m_pct") is not None:
            if abs(snap["move_15m_pct"]) >= float(t["move_15m_pct"]):
                reasons.append(f"15m {snap['move_15m_pct']:+.2f}%")
                dir_votes.append(snap["move_15m_pct"])
            elif snap["amp_15m_pct"] >= float(t["move_15m_pct"]) * 1.35:
                reasons.append(f"15m振幅 {snap['amp_15m_pct']:.2f}%")
                dir_votes.append(snap["move_15m_pct"])

        if t.get("move_1h_pct") is not None:
            if abs(snap["move_1h_pct"]) >= float(t["move_1h_pct"]):
                reasons.append(f"1H {snap['move_1h_pct']:+.2f}%")
                dir_votes.append(snap["move_1h_pct"])
            elif snap["amp_1h_pct"] >= float(t["move_1h_pct"]) * 1.3:
                reasons.append(f"1H振幅 {snap['amp_1h_pct']:.2f}%")
                dir_votes.append(snap["move_1h_pct"])

        if t.get("move_4h_pct") is not None and abs(snap["move_4h_pct"]) >= float(
            t["move_4h_pct"]
        ):
            reasons.append(f"4H累计 {snap['move_4h_pct']:+.2f}%")
            dir_votes.append(snap["move_4h_pct"])

        if t.get("basis_bps") is not None and abs(snap["basis_bps"]) >= float(
            t["basis_bps"]
        ):
            reasons.append(f"永续基差 {snap['basis_bps']:+.1f}bps")

        if reasons:
            if dir_votes:
                primary_sign = next((v for v in dir_votes if v != 0), snap["move_1m_pct"])
                direction = "UP" if primary_sign >= 0 else "DN"
            else:
                direction = "BASIS_PREM" if snap["basis_bps"] >= 0 else "BASIS_DISC"
            return tier, reasons, direction

    dom = max(
        [
            snap["move_1m_pct"],
            snap["move_5m_pct"],
            snap["move_15m_pct"],
            snap["move_1h_pct"],
            snap["move_4h_pct"],
        ],
        key=lambda v: abs(v),
    )
    return 0, [], ("UP" if dom >= 0 else "DN")


def should_fire_volatility_alert(
    state: dict[str, Any],
    cfg: dict[str, Any],
    inst: str,
    direction: str,
    tier: int,
    now_ts: float,
) -> tuple[bool, str]:
    rec = state.get("last_vol_alert", {}).get(inst)
    if not rec:
        return True, "FIRST_TRIGGER"
    last_tier = int(rec.get("tier", 0))
    last_dir = rec.get("direction")
    last_ts = float(rec.get("ts", 0.0))
    cd = int(cfg.get("tiers", {}).get(str(last_tier), {}).get("cooldown_seconds", 1200))

    if direction in ("UP", "DN") and last_dir in ("UP", "DN") and direction != last_dir:
        return True, "DIRECTION_REVERSAL_BYPASS"
    if tier > last_tier:
        return True, "ESCALATION_BYPASS"
    if (now_ts - last_ts) >= cd:
        return True, "COOLDOWN_EXPIRED"
    return False, "IN_COOLDOWN"


def mark_vol_fired(
    state: dict[str, Any], inst: str, direction: str, tier: int, now_ts: float
) -> None:
    state.setdefault("last_vol_alert", {})[inst] = {
        "tier": tier,
        "direction": direction,
        "ts": now_ts,
    }


def dispatch_with_outage_tracking(
    cfg: dict[str, Any],
    state: dict[str, Any],
    tier: int,
    title: str,
    body: str,
    now_ts: float,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    if dry_run:
        return {"dry_run": True, "tier": tier}
    try:
        outage_start = state.get("push_outage_started_at")
        if outage_start:
            missed = int(state.get("push_outage_missed_count", 0))
            body = (
                f"[推送已恢复：此前推送通道自 {outage_start} 起中断，期间约 {missed} 条告警未能送达]\n"
                + body
            )
        resp = send_bark_tier(cfg, tier, title, body)
        state["push_outage_started_at"] = None
        state["push_outage_missed_count"] = 0
        return resp
    except Exception as exc:
        if not state.get("push_outage_started_at"):
            state["push_outage_started_at"] = iso_bjt()
        state["push_outage_missed_count"] = int(state.get("push_outage_missed_count", 0)) + 1
        append_event_log(
            {
                "type": "PUSH_OUTAGE",
                "ts": iso_bjt(),
                "tier": tier,
                "title": title,
                "error": type(exc).__name__,
            }
        )
        return {"push_failed": True, "error": type(exc).__name__}


def handle_data_source_failure(
    cfg: dict[str, Any],
    state: dict[str, Any],
    inst: str,
    err_msg: str,
    now_ts: float,
    *,
    dry_run: bool = False,
) -> dict[str, Any] | None:
    om = cfg.get("offline_monitor", {})
    need_fails = int(om.get("consecutive_failures_to_alert", 5))
    cd = int(om.get("offline_alert_cooldown_seconds", 900))

    fails = state.setdefault("source_failures", {})
    rec = fails.setdefault(
        inst,
        {
            "count": 0,
            "offline_alerted": False,
            "last_alert_ts": 0.0,
            "first_fail_at": None,
        },
    )
    rec["count"] = int(rec.get("count", 0)) + 1
    if rec["count"] == 1:
        rec["first_fail_at"] = iso_bjt()

    if rec["count"] >= need_fails and (now_ts - float(rec.get("last_alert_ts", 0.0))) >= cd:
        title = f"🟢 一档·监控断联提示 | {inst} 数据源中断"
        body = (
            f"没有警报不代表市场安全！{inst} 已连续 {rec['count']} 次拉取失败（起始 {rec['first_fail_at']}）。\n"
            f"原因: {err_msg[:180]}\n"
            f"请留意手动看盘，恢复后会自动通知你。\n"
            f"时间: {iso_bjt()}"
        )
        resp = dispatch_with_outage_tracking(
            cfg, state, 1, title, body, now_ts, dry_run=dry_run
        )
        rec["offline_alerted"] = True
        rec["last_alert_ts"] = now_ts
        evt = {
            "type": "MONITOR_OFFLINE",
            "tier": 1,
            "inst": inst,
            "title": title,
            "body": body,
            "resp": resp,
        }
        if not dry_run:
            append_event_log(evt)
        return evt
    return None


def handle_data_source_recovery(
    cfg: dict[str, Any],
    state: dict[str, Any],
    inst: str,
    now_ts: float,
    *,
    dry_run: bool = False,
) -> dict[str, Any] | None:
    fails = state.setdefault("source_failures", {})
    rec = fails.get(inst)
    if not rec or int(rec.get("count", 0)) == 0:
        return None
    was_alerted = bool(rec.get("offline_alerted"))
    first_at = rec.get("first_fail_at")
    fail_cnt = int(rec.get("count", 0))
    fails[inst] = {
        "count": 0,
        "offline_alerted": False,
        "last_alert_ts": 0.0,
        "first_fail_at": None,
    }
    if was_alerted:
        title = f"✅ 监控已恢复 | {inst} 行情采集恢复正常"
        body = (
            f"中断起始 {first_at}（累计失败 {fail_cnt} 次），现已重新恢复实时 1m~4H 监控。\n"
            f"时间: {iso_bjt()}"
        )
        resp = dispatch_with_outage_tracking(
            cfg, state, 1, title, body, now_ts, dry_run=dry_run
        )
        evt = {
            "type": "MONITOR_RECOVERED",
            "tier": 1,
            "inst": inst,
            "title": title,
            "body": body,
            "resp": resp,
        }
        if not dry_run:
            append_event_log(evt)
        return evt
    return None


def check_once(
    cfg: dict[str, Any],
    state: dict[str, Any],
    *,
    dry_run: bool = False,
    injected_snapshots: list[dict[str, Any]] | None = None,
    injected_errors: dict[str, str] | None = None,
    now_ts_override: float | None = None,
    persist_path: Path | None = None,
) -> list[dict[str, Any]]:
    now_ts = time.time() if now_ts_override is None else now_ts_override
    stale_limit = float(cfg.get("offline_monitor", {}).get("stale_data_seconds", 180))
    prev_by_inst = {
        s["inst"]: s
        for s in state.get("last_snapshots", [])
        if isinstance(s, dict) and s.get("inst")
    }

    snapshots: list[dict[str, Any]] = []
    alerts_fired: list[dict[str, Any]] = []
    any_source_ok = False

    targets = (
        [(s["inst"], s, None) for s in injected_snapshots]
        if injected_snapshots is not None
        else [
            (inst, None, (injected_errors or {}).get(inst))
            for inst in cfg.get("thresholds", {})
        ]
    )

    for inst, pre_snap, pre_err in targets:
        if pre_err:
            off_evt = handle_data_source_failure(
                cfg, state, inst, pre_err, now_ts, dry_run=dry_run
            )
            if off_evt:
                alerts_fired.append(off_evt)
            continue

        try:
            snap = (
                pre_snap
                if pre_snap is not None
                else fetch_snapshot(inst, stale_limit_sec=stale_limit)
            )
        except Exception as exc:
            off_evt = handle_data_source_failure(
                cfg, state, inst, str(exc), now_ts, dry_run=dry_run
            )
            if off_evt:
                alerts_fired.append(off_evt)
            continue

        any_source_ok = True
        rec_evt = handle_data_source_recovery(
            cfg, state, inst, now_ts, dry_run=dry_run
        )
        if rec_evt:
            alerts_fired.append(rec_evt)

        inst_cfg = cfg.get("thresholds", {}).get(inst)
        if not inst_cfg:
            continue

        integrity, integrity_detail = classify_quote_integrity(
            snap, prev_by_inst.get(inst), cfg
        )
        snap["quote_integrity"] = integrity
        snap["quote_integrity_detail"] = integrity_detail
        snapshots.append(snap)

        ccy = snap["ccy"]
        px = snap["swap_px"]
        oi_th = float(inst_cfg.get("oi_shift_pct", 1.2))

        if integrity == "SINGLE_RAIL_ANOMALY":
            anom_cd = int(
                cfg.get("anomaly_filter", {}).get("anomaly_alert_cooldown_seconds", 600)
            )
            last_a = float(state.get("anomaly_cooldowns", {}).get(inst, 0.0))
            if (now_ts - last_a) >= anom_cd:
                title = f"⚠️ 异常报价过滤 | {ccy} 单轨毛刺（非全市场异动）"
                body = (
                    f"{integrity_detail}\n"
                    f"永续 {px:.2f} | 现货 {snap.get('spot_px')} | 标记价 {snap.get('mark_px')}\n"
                    f"提示：合约强平以标记价为准，已拦截假市场恐慌警报。\n"
                    f"时间: {snap['ts']}"
                )
                resp = dispatch_with_outage_tracking(
                    cfg, state, 1, title, body, now_ts, dry_run=dry_run
                )
                state.setdefault("anomaly_cooldowns", {})[inst] = now_ts
                evt = {
                    "type": "SINGLE_RAIL_ANOMALY",
                    "tier": 1,
                    "inst": inst,
                    "title": title,
                    "body": body,
                    "resp": resp,
                }
                alerts_fired.append(evt)
                if not dry_run:
                    append_event_log(evt)
            continue

        tier, reasons, direction = evaluate_highest_tier(snap, inst_cfg)
        if tier > 0:
            can_fire, bypass_reason = should_fire_volatility_alert(
                state, cfg, inst, direction, tier, now_ts
            )
            if can_fire:
                tlabel = cfg.get("tiers", {}).get(str(tier), {}).get("label", f"Tier {tier}")
                arrow = {
                    "UP": "急涨",
                    "DN": "急跌",
                    "BASIS_PREM": "永续升水偏离",
                    "BASIS_DISC": "永续贴水偏离",
                }.get(direction, "波动提示")
                tag_suffix = (
                    " [方向反转!]"
                    if bypass_reason == "DIRECTION_REVERSAL_BYPASS"
                    else (" [警报升级!]" if bypass_reason == "ESCALATION_BYPASS" else "")
                )
                title = f"{tlabel}{tag_suffix} | {ccy} {arrow} {px:.2f} ({reasons[0]})"
                reason_str = explain_shock(snap, oi_th)
                body = (
                    f"触发: {' / '.join(reasons)}\n"
                    f"现价 {px:.2f} (标记 {snap.get('mark_px')} / 现货 {snap.get('spot_px')})\n"
                    f"1m {snap['move_1m_pct']:+.2f}% | 5m {snap['move_5m_pct']:+.2f}% | "
                    f"15m {snap['move_15m_pct']:+.2f}% | 1H {snap['move_1h_pct']:+.2f}% | 4H {snap['move_4h_pct']:+.2f}%\n"
                    f"归因: {reason_str}\n"
                    f"时间: {snap['ts']}"
                )
                resp = dispatch_with_outage_tracking(
                    cfg, state, tier, title, body, now_ts, dry_run=dry_run
                )
                mark_vol_fired(state, inst, direction, tier, now_ts)
                evt = {
                    "type": f"TIER{tier}",
                    "tier": tier,
                    "direction": direction,
                    "bypass_reason": bypass_reason,
                    "inst": inst,
                    "title": title,
                    "body": body,
                    "resp": resp,
                }
                alerts_fired.append(evt)
                if not dry_run:
                    append_event_log(evt)

        line_states = state.setdefault("price_line_active", {})
        for idx, line in enumerate(cfg.get("emergency_price_lines", [])):
            if not line.get("enabled", True) or line.get("inst") != inst:
                continue
            op = line.get("op")
            target = float(line["price"])
            lkey = f"line:{inst}:{op}:{target}:{idx}"
            was_triggered = bool(line_states.get(lkey, False))
            eval_px = (
                float(snap["mark_px"])
                if (line.get("use_mark") and snap.get("mark_px"))
                else px
            )
            hyst = target * 0.0015
            if op == ">=":
                is_hit = eval_px >= target
                rearmed = eval_px <= (target - hyst)
            else:
                is_hit = eval_px <= target
                rearmed = eval_px >= (target + hyst)

            if is_hit and not was_triggered:
                note = line.get("note", "自定义保命预警线")
                title = f"🔴 三档·保命线触及(无视冷却) | {ccy} {op} {target}"
                body = (
                    f"现价 {px:.2f} / 标记价 {snap.get('mark_px')} ({note})\n"
                    f"1m {snap['move_1m_pct']:+.2f}% | 5m {snap['move_5m_pct']:+.2f}% | "
                    f"15m {snap['move_15m_pct']:+.2f}% | 基差 {snap['basis_bps']:+.1f}bps\n"
                    f"时间: {snap['ts']}"
                )
                resp = dispatch_with_outage_tracking(
                    cfg, state, 3, title, body, now_ts, dry_run=dry_run
                )
                line_states[lkey] = True
                evt = {
                    "type": "PRICE_LINE",
                    "tier": 3,
                    "inst": inst,
                    "title": title,
                    "body": body,
                    "resp": resp,
                }
                alerts_fired.append(evt)
                if not dry_run:
                    append_event_log(evt)
            elif rearmed and was_triggered:
                line_states[lkey] = False

    if not dry_run:
        state["last_poll"] = iso_bjt()
        state["last_poll_ts"] = now_ts
        if snapshots:
            state["last_snapshots"] = snapshots
        save_state(persist_path or state_path(), state)
        if any_source_ok:
            ping_deadman(cfg)
    return alerts_fired


def once() -> None:
    if os.getenv("MS_BARK_ENABLED") != "1":
        return
    if not os.getenv("MS_BARK_URL", "").strip():
        return
    cfg = load_env_config()
    sp = state_path()
    state = load_state(sp)
    check_once(cfg, state, dry_run=False, persist_path=sp)

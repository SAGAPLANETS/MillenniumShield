"""千禧年之盾 1.0 快捷入口 — 条件触达概率 & 波动分布分析（纯离线零联网）。"""

from __future__ import annotations

import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("PYTHONTZPATH", str(ROOT / "development" / "collectors" / "rest_timezone"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from development.forecast import barrier_probability as bp  # noqa: E402

DEFAULT_MULTIYEAR_DB = Path(r"H:\MillenniumShield_Unified\HISTORICAL_RESEARCH_DATA\okx_multiyear_2017_2026.sqlite")


def quick_eth_barrier_demo(
    target_price: float = 1585.0,
    horizon_hours: int = 24,
    db_path: Path = DEFAULT_MULTIYEAR_DB,
) -> dict:
    """用本地多年官方历史库做一次严格因果条件触达概率评估（零联网）。"""
    if not db_path.is_file():
        raise FileNotFoundError(f"未找到多年历史库: {db_path}")
    bars = bp.load_bars_from_sqlite(db_path, instrument="ETH-USDT-SWAP", interval="1H")
    if not bars:
        raise RuntimeError("历史库中未读取到 ETH-USDT-SWAP 1H 数据")
    spot = float(bars[-1]["close"])
    res = bp.estimate_one_touch_probability(
        bars=bars,
        current_price=spot,
        target_price=target_price,
        horizon_bars=horizon_hours,
    )
    return {
        "instrument": "ETH-USDT-SWAP",
        "bars_loaded": len(bars),
        "latest_close": spot,
        "target_price": target_price,
        "horizon_hours": horizon_hours,
        "result": res,
    }


if __name__ == "__main__":
    import json
    out = quick_eth_barrier_demo()
    print(json.dumps(out, indent=2, ensure_ascii=False))

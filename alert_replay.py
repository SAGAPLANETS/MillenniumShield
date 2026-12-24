"""千禧年之盾 1.0 快捷入口 — Step 10 微观告警 & Day 7 封箱只读回放（NEW_GETS=0）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("PYTHONTZPATH", str(ROOT / "development" / "collectors" / "rest_timezone"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from development.step10 import rest_alert_monitor as monitor  # noqa: E402

DAY7_CAPTURE = Path(r"H:\MillenniumShield_Unified\MS_REST_LIVE_RUNTIME\captures\8857b4b978c0483f9a6c6d83256b22d4")


def replay_day7(capture_dir: Path = DAY7_CAPTURE) -> dict:
    """只读回放 Day 7 原子封箱库（强制零网络，校验凭证与 TRADE/MARK 偏离）。"""
    if not capture_dir.is_dir():
        raise FileNotFoundError(f"未找到 Day 7 封箱目录: {capture_dir}")
    cap = monitor.Capture(capture_dir.resolve(), sealed=True)
    res = monitor.read_json(cap.path / "result.json")
    cutoff = monitor.live.utc(res["captured_as_of"])
    tracks = cap.inspect(cutoff)
    summary = {}
    for asset, info in tracks.items():
        micro = info.get("microstructure") or {}
        summary[asset] = {
            "candles": info.get("candles"),
            "ticker": info.get("ticker"),
            "window": info.get("window"),
            "last_close_at": info.get("last_close_at"),
            "basis_pair_count": micro.get("basis_pair_count"),
            "latest_basis_bps": micro.get("latest_basis_bps"),
            "basis_bias": micro.get("basis_bias"),
            "signals": info.get("signals"),
        }
    return {
        "run_id": cap.run_id,
        "as_of": monitor.crypto.iso(cutoff),
        "NEW_GETS": 0,
        "tracks": summary,
    }


if __name__ == "__main__":
    sys.addaudithook(monitor.forbid_network)
    print(json.dumps(replay_day7(), indent=2, ensure_ascii=False))

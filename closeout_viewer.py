"""千禧年之盾 1.0 快捷入口 — 查看 7/7 结项总账 & Ed25519 发布清单状态。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARCHIVE_DIR = ROOT / "archive_v1_0"


def show_closeout_summary() -> dict:
    summary_path = ARCHIVE_DIR / "V1_0_CLOSEOUT_SUMMARY.json"
    if not summary_path.is_file():
        raise FileNotFoundError(f"未找到结项文件: {summary_path}")
    doc = json.loads(summary_path.read_text(encoding="utf-8"))
    rb = doc["release_binding"]
    slo = doc["slo_7d_evaluation"]["summary"]
    hist = doc["historical_research_archive"]

    print("=" * 68)
    print(f"  千禧年之盾 1.0 结项总账 | {rb['release_id']}")
    print("=" * 68)
    print(f"  锁定提交      : {rb['commit_sha'][:12]} (Ed25519 验签={rb['ed25519_verified']})")
    print(f"  冻结核心保护  : {rb['frozen_core_unchanged_count']} 个原始文件零改动")
    print(f"  7 天连续实采  : {slo['completed_24h_runs']}/7 完成 ({slo['total_uptime_hours']}h) | 崩溃={slo['crash_runs']} | 时钟断层={slo['clock_discontinuity_exits']}")
    print(f"  预算最低余量  : {slo['min_budget_headroom_ratio']*100:.2f}% | 7天 Step04 READY={slo['aggregate_step04_ready_ratio']*100:.2f}%")
    print(f"  多年官方大库  : {hist['size_mb']} MB ({hist['candles_rows']:,} K线 / {hist['mark_index_rows']:,} MARK+INDEX / {hist['us_treasury_rows']:,} 美债)")
    print(f"  安全门状态    : AUTO_TRADE={doc['safety_gates']['AUTO_TRADE']} | PERMISSION={doc['safety_gates']['FORMAL_TRADE_PERMISSION']}")
    print("=" * 68)
    return doc


if __name__ == "__main__":
    show_closeout_summary()

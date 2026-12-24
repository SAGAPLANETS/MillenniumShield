"""
千禧年之盾 1.0（MillenniumShield Unified v1.0）— PyCharm 一键总入口

直接在 PyCharm 点右上角绿色 ▶ 运行，无需配置任何环境变量或交易所 API Key。
全程只读、零自动交易（AUTO_TRADE = PROHIBITED）。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
TZ_PATH = ROOT / "development" / "collectors" / "rest_timezone"
os.environ.setdefault("PYTHONTZPATH", str(TZ_PATH))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import alert_replay  # noqa: E402
import barrier_calc  # noqa: E402
import closeout_viewer  # noqa: E402


def run_unit_tests(modules: list[str]) -> int:
    env = dict(os.environ, PYTHONTZPATH=str(TZ_PATH))
    cmd = [sys.executable, "-B", "-X", "utf8", "-m", "unittest", *modules, "-v"]
    return subprocess.call(cmd, cwd=str(ROOT), env=env)


def run_self_check() -> int:
    print("\n[1/4] 查看 1.0 结项总账...")
    closeout_viewer.show_closeout_summary()

    print("\n[2/4] 跑 Step 10 单元测试 (21 tests)...")
    c1 = run_unit_tests(["development.step10.test_rest_alert_monitor"])
    if c1 != 0:
        return c1

    print("\n[3/4] 跑条件触达概率库自测 (6 tests)...")
    c2 = run_unit_tests(["development.forecast.test_barrier_probability"])
    if c2 != 0:
        return c2

    print("\n[4/4] 只读回放 Day 7 原子封箱库 (NEW_GETS=0)...")
    if alert_replay.DAY7_CAPTURE.is_dir():
        rep = alert_replay.replay_day7()
        print(json.dumps(rep, indent=2, ensure_ascii=False))
    else:
        print("  (跳过：本机未找到 Day 7 本地封箱目录)")

    print("\n✅ 千禧年之盾 1.0 一键自检全部通过！")
    return 0


def interactive_menu() -> int:
    closeout_viewer.show_closeout_summary()
    while True:
        print(
            "\n请选择要执行的功能（输入数字回车）：\n"
            "  [1] 一键自检（结项总账 + Step 10 单测 + 概率库单测 + Day 7 只读回放）\n"
            "  [2] 只读回放 Day 7 封箱库（NEW_GETS=0）\n"
            "  [3] 用 103 万行历史大库算 ETH 24H 条件触达概率示例\n"
            "  [4] 查看 7/7 结项总账\n"
            "  [0] 退出"
        )
        try:
            choice = input("\n> ").strip()
        except EOFError:
            return 0
        if choice == "0":
            return 0
        if choice == "1":
            run_self_check()
        elif choice == "2":
            print(json.dumps(alert_replay.replay_day7(), indent=2, ensure_ascii=False))
        elif choice == "3":
            print(json.dumps(barrier_calc.quick_eth_barrier_demo(), indent=2, ensure_ascii=False))
        elif choice == "4":
            closeout_viewer.show_closeout_summary()
        else:
            print("请输入 0~4 之间的数字。")


def main() -> int:
    ap = argparse.ArgumentParser(description="千禧年之盾 1.0 总入口")
    ap.add_argument("--check", action="store_true", help="非交互执行一键完整自检并退出")
    args = ap.parse_args()
    if args.check:
        return run_self_check()
    return interactive_menu()


if __name__ == "__main__":
    raise SystemExit(main())

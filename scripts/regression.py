"""Run offline regression suites with the current interpreter."""

import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
env = dict(
    os.environ,
    PYTHONPATH=str(root / "src"),
    PYTHONUTF8="1",
    MS_PUBLIC_OKX="0",
    MS_TELEGRAM_ENABLED="0",
    MS_PREVIEW="0",
    MS_BOT_TOKEN="",
    MS_CHAT_ID="",
)


def run(*args):
    subprocess.run([sys.executable, "-B", *args], cwd=root, env=env, check=True)


run("manage.py", "check")
run("manage.py", "makemigrations", "--check", "--dry-run")
run("manage.py", "test", "tests", "--noinput")
run(
    "-m",
    "unittest",
    *[
        "development.forecast.test_barrier_probability",
        "development.forecast.test_p2_math_remediation",
        "development.forecast.test_external_event_quantifier",
        "development.macro_cycle.test_mcsre",
        "development.step08.test_track_c_stress",
        "development.forecast.test_slim_step05_flow_v3",
        "development.step10.test_rest_alert_monitor",
        "development.forecast.test_shadow_forward_ledger",
        "development.step06.test_router",
        "development.step07.test_survival",
        "development.step09.test_v3_a6_evidence",
        "development.step09.test_v3_p1_order_guard",
        "development.step10.test_sentinel",
        "development.regime.test_capital_flow_detector",
        "development.bus.test_bus_v5_causal_migration",
        "development.step08.test_equity",
        "development.step06.test_independent_audit",
        "development.step08.test_independent_audit",
    ],
)

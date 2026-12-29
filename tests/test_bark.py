import copy
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from millenniumshield.workers import bark


def _snap(
    *,
    inst="ETH-USDT-SWAP",
    ccy="ETH",
    m1=0.0,
    m5=0.0,
    m15=0.0,
    m1h=0.0,
    m4h=0.0,
    swap=1600.0,
    spot=1600.0,
    mark=1600.0,
    vol1m=500000.0,
    basis=0.0,
    oi=-1.8,
):
    return {
        "ts": "2026-12-28T05:00:00+08:00",
        "inst": inst,
        "ccy": ccy,
        "swap_px": swap,
        "spot_px": spot,
        "mark_px": mark,
        "vol_1m_quote": vol1m,
        "data_age_sec": 1.0,
        "basis_bps": basis,
        "move_1m_pct": m1,
        "amp_1m_pct": abs(m1),
        "move_5m_pct": m5,
        "amp_5m_pct": abs(m5),
        "move_15m_pct": m15,
        "amp_15m_pct": abs(m15),
        "move_1h_pct": m1h,
        "amp_1h_pct": abs(m1h),
        "move_4h_pct": m4h,
        "amp_4h_pct": abs(m4h),
        "vol_ratio": 2.1,
        "oi_shift_15m_pct": oi,
        "taker_bs": 1.6,
    }


class BarkWorkerTests(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)

    def test_disabled_by_default_makes_no_requests(self):
        with (
            patch.dict(os.environ, {"MS_BARK_ENABLED": "0", "MS_BARK_URL": ""}, clear=False),
            patch.object(bark, "fetch_snapshot") as fetch,
            patch.object(bark, "send_bark_tier") as send,
        ):
            bark.once()
        fetch.assert_not_called()
        send.assert_not_called()

    def test_url_and_price_line_validation(self):
        with self.assertRaises(ValueError):
            bark.validate_endpoint_url("ftp://example.com/key")
        with self.assertRaises(ValueError):
            bark.validate_endpoint_url("https://api.day.app/")
        self.assertEqual(
            bark.validate_endpoint_url("https://api.day.app/demo-key/"),
            "https://api.day.app/demo-key",
        )
        lines = bark.parse_price_lines("ETH>=1650:防守线, BTC<=45000@mark:下沿")
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["inst"], "ETH-USDT-SWAP")
        self.assertFalse(lines[0]["use_mark"])
        self.assertEqual(lines[1]["inst"], "BTC-USDT-SWAP")
        self.assertTrue(lines[1]["use_mark"])
        with self.assertRaises(ValueError):
            bark.parse_price_lines("INVALID_LINE")

    def test_three_tier_escalation_reversal_and_basis_only(self):
        cfg = copy.deepcopy(bark.DEFAULT_CONFIG)
        cfg["bark_base_url"] = "https://api.day.app/demo-key"
        st = {}
        t0 = 1_000_000.0

        # 1. Calm -> 0 alerts
        self.assertEqual(
            bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(m1=0.1)], now_ts_override=t0),
            [],
        )
        # 2. Sudden 1m UP (+0.55%) -> Tier 1
        e1 = bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(m1=0.55)], now_ts_override=t0 + 15)
        self.assertEqual((len(e1), e1[0]["tier"], e1[0]["direction"]), (1, 1, "UP"))
        # 3. Same tier & direction within cooldown -> suppressed
        self.assertEqual(
            bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(m1=0.58)], now_ts_override=t0 + 45),
            [],
        )
        # 4. Escalation to Tier 2 (+0.75%) -> bypasses cooldown
        e2 = bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(m1=0.75)], now_ts_override=t0 + 60)
        self.assertEqual((len(e2), e2[0]["tier"], e2[0]["bypass_reason"]), (1, 2, "ESCALATION_BYPASS"))
        # 5. Reversal to DN (-0.55%) -> bypasses Tier 2 cooldown
        e3 = bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(m1=-0.55)], now_ts_override=t0 + 90)
        self.assertEqual((len(e3), e3[0]["direction"], e3[0]["bypass_reason"]), (1, "DN", "DIRECTION_REVERSAL_BYPASS"))

        # 6. Basis-only trigger on falling price must NOT say 急涨 or trigger reversal bypass
        st2 = {}
        eb = bark.check_once(
            cfg,
            st2,
            dry_run=True,
            injected_snapshots=[_snap(m1=-0.05, m5=-0.1, basis=20.5)],
            now_ts_override=t0 + 200,
        )
        self.assertEqual(len(eb), 1)
        self.assertEqual(eb[0]["direction"], "BASIS_PREM")
        self.assertIn("永续升水偏离", eb[0]["title"])
        self.assertNotIn("急涨", eb[0]["title"])

    def test_single_rail_anomaly_filtered_without_false_panic(self):
        cfg = copy.deepcopy(bark.DEFAULT_CONFIG)
        st = {}
        t0 = 2_000_000.0
        # SWAP spiked to 1650 (+3.1%) on tiny 1m volume while SPOT & MARK stayed flat at 1600
        e = bark.check_once(
            cfg,
            st,
            dry_run=True,
            injected_snapshots=[_snap(m1=3.1, swap=1650.0, spot=1600.0, mark=1600.5, vol1m=12000.0)],
            now_ts_override=t0,
        )
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0]["type"], "SINGLE_RAIL_ANOMALY")
        self.assertEqual(e[0]["tier"], 1)

    def test_price_line_edge_trigger_and_hysteresis_bypasses_cooldown(self):
        cfg = copy.deepcopy(bark.DEFAULT_CONFIG)
        cfg["emergency_price_lines"] = bark.parse_price_lines("ETH>=1650:防守线")
        st = {}
        t0 = 3_000_000.0
        # Put volatility into cooldown first
        bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(m1=0.55, swap=1610.0, spot=1610.0, mark=1610.0)], now_ts_override=t0)
        # Cross 1650 immediately -> Tier 3 price line fires despite vol cooldown
        hit = bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(m1=0.2, swap=1652.0, spot=1652.0, mark=1652.0)], now_ts_override=t0 + 15)
        self.assertEqual((len(hit), hit[0]["type"], hit[0]["tier"]), (1, "PRICE_LINE", 3))
        # Stay above 1650 -> does not re-fire
        self.assertEqual(
            bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(swap=1655.0, spot=1655.0, mark=1655.0)], now_ts_override=t0 + 30),
            [],
        )
        # Drop below hysteresis (1650 * 0.9985 = 1647.525) to re-arm, then cross again -> fires
        bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(swap=1645.0, spot=1645.0, mark=1645.0)], now_ts_override=t0 + 45)
        hit2 = bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap(swap=1651.0, spot=1651.0, mark=1651.0)], now_ts_override=t0 + 60)
        self.assertEqual((len(hit2), hit2[0]["type"]), (1, "PRICE_LINE"))

    @patch.object(bark, "fetch_snapshot")
    def test_offline_failure_and_recovery_alerts(self, fetch):
        cfg = copy.deepcopy(bark.DEFAULT_CONFIG)
        # Only ETH has an injected failure. Keep the other feed deterministic and offline.
        fetch.return_value = _snap(inst="BTC-USDT-SWAP", ccy="BTC")
        cfg["offline_monitor"]["consecutive_failures_to_alert"] = 3
        st = {}
        t0 = 4_000_000.0
        for step in range(2):
            self.assertEqual(
                bark.check_once(cfg, st, dry_run=True, injected_errors={"ETH-USDT-SWAP": "timeout"}, now_ts_override=t0 + step * 15),
                [],
            )
        off = bark.check_once(cfg, st, dry_run=True, injected_errors={"ETH-USDT-SWAP": "timeout"}, now_ts_override=t0 + 30)
        self.assertEqual([c.args[0] for c in fetch.call_args_list], ["BTC-USDT-SWAP"] * 3)
        self.assertEqual((len(off), off[0]["type"], off[0]["tier"]), (1, "MONITOR_OFFLINE", 1))
        rec = bark.check_once(cfg, st, dry_run=True, injected_snapshots=[_snap()], now_ts_override=t0 + 60)
        self.assertEqual((len(rec), rec[0]["type"], rec[0]["tier"]), (1, "MONITOR_RECOVERED", 1))

    def test_burst_and_tier_payloads_and_outage_compensation(self):
        cfg = copy.deepcopy(bark.DEFAULT_CONFIG)
        cfg["bark_base_url"] = "https://api.day.app/secret-test-key"
        cfg["tiers"]["3"]["burst_interval_seconds"] = 0
        calls = []

        def fake_post(url, payload, timeout=8.0):
            calls.append((url, payload))
            return {"code": 200, "message": "success"}

        with (
            self.settings(DATA=self.data_dir),
            patch.object(bark, "_post_bark", side_effect=fake_post),
        ):
            res = bark.send_bark_tier(cfg, 3, "急涨测试", "正文")
            self.assertEqual(res["burst_sent"], 3)
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[0][1]["level"], "critical")
            self.assertEqual(calls[0][1]["volume"], 10)
            self.assertEqual(calls[0][1]["call"], 1)
            self.assertEqual(calls[2][1]["title"], "急涨测试 (3/3)")

        # Outage tracking then recovery compensation
        st = {}
        with (
            self.settings(DATA=self.data_dir),
            patch.object(bark, "send_bark_tier", side_effect=RuntimeError("net")),
        ):
            r1 = bark.dispatch_with_outage_tracking(cfg, st, 1, "T1", "B1", 10.0)
            self.assertTrue(r1["push_failed"])
            self.assertEqual(st["push_outage_missed_count"], 1)

        sent_bodies = []
        with (
            self.settings(DATA=self.data_dir),
            patch.object(
                bark,
                "send_bark_tier",
                side_effect=lambda c, t, ti, bo: sent_bodies.append(bo) or {"tier": t, "burst_sent": 1},
            ),
        ):
            bark.dispatch_with_outage_tracking(cfg, st, 2, "T2", "B2", 20.0)
            self.assertIn("推送已恢复", sent_bodies[0])
            self.assertIsNone(st["push_outage_started_at"])
            self.assertEqual(st["push_outage_missed_count"], 0)

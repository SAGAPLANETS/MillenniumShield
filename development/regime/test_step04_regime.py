"""Offline candidate tests. Fixtures are synthetic, including receipt-shaped
fixtures that exercise provenance checks; they are not market observations.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import random
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from . import step04_adapter as a

c, b, w = a.crypto, a.bus, a.w3
ETH, BTC = c.ASSETS
AT = datetime(2026, 11, 17, 0, 0, tzinfo=timezone.utc)


class GateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db = b.Bus(self.root/'bus.sqlite')
        self.db.initialize()
        self.at = AT
        self.pins = {}
        self.next_key = 0
        transport = patch('http.client.HTTPSConnection',side_effect=AssertionError('NO_NETWORK'))
        self.transport = transport.start()
        self.addCleanup(transport.stop)

    def tearDown(self):
        self.transport.assert_not_called()

    def page(self, inst, period, starts, *, raw_confirm='1', closed=1, poison=False,
             source_type=a.GRADE, forced_at=None, event_delta=0, malformed_future=False):
        """Build receipt-shaped synthetic rows without making any HTTP request."""
        width = c.WIDTH[period]
        receive = forced_at or self.at
        chunks = []
        for i, start in enumerate(starts):
            center = 100 if inst == ETH else 220
            price = center + 2.8*math.sin(c.millis(start)/1000/width/4)
            close = f'{price:.8f}'
            actual_close = ('NaN' if i%2 else '999999') if poison else close
            raw = [str(c.millis(start)),str(center),str(center+4),str(center-4),
                   actual_close,'10','10','1000',raw_confirm]
            chunks.append((start,close,raw))
        body = json.dumps(dict(code='0',data=[p[2] for p in reversed(chunks)])).encode()
        self.next_key += 1
        key = 'fixture-'+str(self.next_key)
        self.pins[key] = b.digest(body)
        with self.db.submit() as tx:
            raw_id = tx.raw(receipt_key=key,source_type=source_type,source='OKX',body=body,
                            sha256=self.pins[key],system_received_at=c.iso(receive),http_status=200,
                            request=dict(host=c.HOST,method='GET',kind='BARS',error=None,
                                         ingest_role='HISTORICAL_IMPORT',
                                         path=a.warmup.target('BARS',inst,period,None),
                                         started_at=c.iso(receive-timedelta(seconds=1))))
            for start,price,raw in chunks:
                end = start+timedelta(seconds=width)
                event = end+timedelta(seconds=event_delta)
                fields = dict(exchange='OKX',instrument=inst,price_basis='TRADE',interval=period,
                              open_at=c.iso(start),close_at=c.iso(end),open=raw[1],high=raw[2],
                              low=raw[3],close=price,volume=raw[5],closed=closed)
                record = '|'.join(('OKX',inst,'BARS',period,c.iso(end)))
                tx.append('market_bars',record_key=record,revision=1,raw_id=raw_id,
                          event_time=c.iso(event),first_published_at=None,
                          system_received_at=c.iso(receive),**fields)
        if malformed_future:
            # The frozen writer rejects future-event corruption. Fault-inject
            # a structurally valid DB row without modifying its schema/triggers
            # or existing evidence, using a distinct bar revision.
            with closing(sqlite3.connect(self.db.path)) as con, con:
                con.execute("""INSERT INTO market_bars
                   (record_key,revision,raw_id,source_type,event_time,first_published_at,
                    system_received_at,exchange,instrument,interval,price_basis,open_at,
                    close_at,open,high,low,close,volume,closed)
                   SELECT record_key,2,raw_id,source_type,?,first_published_at,system_received_at,
                     exchange,instrument,interval,price_basis,open_at,close_at,open,high,low,close,volume,closed
                   FROM market_bars WHERE raw_id=?""",
                   (c.iso(receive+timedelta(seconds=1)),raw_id))
        return raw_id

    def build(self, *, overrides=None):
        for inst in c.ASSETS:
            for period in a.PERIODS:
                opts = dict((overrides or {}).get((inst,period),{}))
                width = c.WIDTH[period]
                end = c.boundary(self.at,period) - opts.pop('lag',0)*width
                starts = [c.when(end-(a.WINDOW-i)*width) for i in range(a.WINDOW)]
                if opts.pop('gap',False):
                    starts.pop(a.WINDOW//2)
                self.page(inst,period,starts,**opts)

    def evaluate(self, **kwargs):
        return a.evaluate(self.db,c.iso(self.at),self.pins,**kwargs)

    def blocked(self, result, reason):
        self.assertEqual(result['gate_status'],'BLOCKED',result.get('reason'))
        self.assertEqual(result['reason'],reason)
        self.assertIsNone(result['features'])
        self.assertIsNone(result['feature_sha256'])
        self.assertEqual(result['PIT_VALID'],0)

    def test_01_future_poison_cannot_change_visible_features(self):
        self.build()
        before = self.evaluate()
        self.assertEqual(before['gate_status'],'DEGRADED')
        for period in a.PERIODS:
            width = c.WIDTH[period]
            end = c.boundary(self.at,period)
            self.page(ETH,period,[c.when(end+i*width) for i in range(10)],
                      poison=True,forced_at=c.when(end+10*width))
        after = self.evaluate()
        for key in ('features','input_bars_sha256','feature_sha256','source_sha256'):
            self.assertEqual(before[key],after[key])

    def test_02a_raw_unconfirmed_is_not_closed(self):
        self.build(overrides={(ETH,'4H'):dict(raw_confirm='0')})
        self.blocked(self.evaluate(),'BLOCKED_RAW_CONFIRM_OR_ROW_MISSING')

    def test_02b_db_unconfirmed_is_not_closed(self):
        self.build(overrides={(ETH,'1D'):dict(closed=0,event_delta=-1)})
        self.blocked(self.evaluate(),'BLOCKED_BAR_NOT_CLOSED_OR_FUTURE')

    def test_02c_future_event_with_visible_receipt_is_blocked(self):
        self.build(overrides={(BTC,'4H'):dict(malformed_future=True)})
        self.blocked(self.evaluate(),'BLOCKED_BAR_NOT_CLOSED_OR_FUTURE')

    def test_02d_future_close_cannot_satisfy_required_window(self):
        self.build(overrides={(ETH,'1D'):dict(gap=True)})
        end = c.boundary(self.at,'1D')
        self.page(ETH,'1D',[c.when(end)],forced_at=c.when(end+86400))
        self.blocked(self.evaluate(),'BLOCKED_BAR_GAP_DETECTED')

    def test_05_middle_gap_cannot_be_replaced(self):
        self.build(overrides={(BTC,'1H'):dict(gap=True)})
        r = self.evaluate()
        self.blocked(r,'BLOCKED_BAR_GAP_DETECTED')
        self.assertEqual(r['blocked_track'],BTC+'|1H')
        p = self.root/'blocked.sqlite'
        self.assertIsNone(a.evaluate_and_store(self.db,p,c.iso(self.at),self.pins)['state_id'])
        self.assertFalse(p.exists())

    def test_07a_optional_missing_and_required_path(self):
        self.build()
        r = self.evaluate(macro_modes={'pce_calendar:PCE':'OPTIONAL'})
        self.assertEqual(r['gate_status'],'DEGRADED')
        self.assertEqual(len(r['features']),6)
        self.assertEqual(r['macro']['features'],{})
        self.blocked(self.evaluate(macro_modes={'pce_calendar:PCE':'REQUIRED'}),
                     'BLOCKED_MACRO_DEPENDENCY')
        with patch.object(a.macro,'evaluate',return_value={'status':'BLIND','features':None}):
            self.blocked(self.evaluate(macro_modes={'treasury:US2Y':'REQUIRED'}),
                         'BLOCKED_MACRO_DEPENDENCY')
        self.pins.pop(next(iter(self.pins)))
        self.blocked(self.evaluate(),'BLOCKED_MISSING_APPROVED_RECEIPT')

    def test_07b_track_blind_does_not_return_cached_features(self):
        self.build()
        self.assertEqual(self.evaluate()['gate_status'],'DEGRADED')
        self.heartbeat(health='ERROR',last_success=None)
        self.blocked(self.evaluate(),'BLOCKED_BAR_TRACK_HEALTH')

    def test_07c_bar_ttl_is_specific_to_period(self):
        self.build(overrides={(ETH,'1H'):dict(lag=2)})
        self.at += timedelta(seconds=180)
        self.assertEqual(self.evaluate()['gate_status'],'DEGRADED')
        self.at += timedelta(seconds=1)
        self.blocked(self.evaluate(),'BLOCKED_BAR_TTL')

    def test_07d_synthetic_source_type_cannot_enter_research_as_received(self):
        self.build(overrides={(ETH,'1H'):dict(source_type=c.MOCK)})
        self.blocked(self.evaluate(),'BLOCKED_SOURCE_IDENTITY')

    def heartbeat(self, *, health='OK', receipt_pin=True, source='OKX',
                  source_type=c.REAL, host=c.HOST, kind='BARS', instrument=ETH,
                  period='1H', last_success=AT, historical=False):
        """Synthetic test receipt shaped like the live BARS collector output."""
        self.next_key += 1
        key = 'heartbeat-'+str(self.next_key)
        now = c.iso(self.at)
        start = c.boundary(self.at,period)-c.WIDTH[period]
        body = json.dumps(dict(code='0',data=[
            [str(start*1000),'100','104','96','100','10','10','1000','1']
        ])).encode()
        sha = b.digest(body)
        if receipt_pin:
            self.pins[key] = sha
        track = ETH+'|BARS|1H'
        with self.db.submit() as tx:
            old = tx.latest('track_heartbeats',track)
            role = dict(ingest_role='HISTORICAL_IMPORT') if historical else {}
            target = a.warmup.target if historical else c.request_path
            rid = tx.raw(receipt_key=key,source_type=source_type,source=source,
                         request=dict(host=host,method='GET',kind=kind,error=None,
                                      bounded_body_complete=True,started_at=now,
                                      path=target('BARS',instrument,period,None),**role),
                         http_status=200,system_received_at=now,sha256=sha,body=body)
            revision = old['revision']+1 if old else 1
            last = c.iso(last_success) if last_success is not None else None
            fields = dict(record_key=track,revision=revision,raw_id=rid,track=track,
                          event_time=now,first_published_at=None,system_received_at=now,
                          market_state='OPEN',health=health,last_success_at=last,ttl_seconds=4500)
            changed_source = old is not None and old['source_type'] != source_type
            if not changed_source:
                tx.append('track_heartbeats',**fields)
            else:
                # The frozen writer already rejects a cross-grade revision.
                with self.assertRaisesRegex(ValueError,'REVISION_SCOPE'):
                    tx.append('track_heartbeats',**fields)
        if changed_source:
            # Fault injection into this disposable fixture only. Exercise the
            # reader's independent boundary for a persisted cross-grade row.
            with closing(sqlite3.connect(self.db.path)) as con, con:
                con.execute("""INSERT INTO track_heartbeats
                    (record_key,revision,raw_id,source_type,event_time,first_published_at,
                     system_received_at,track,market_state,health,last_success_at,ttl_seconds)
                    VALUES (?,?,?,?,?,NULL,?,?,'OPEN',?,?,4500)""",
                    (track,revision,rid,source_type,now,now,track,health,last))
        return key

    def test_07e_unpinned_ok_cannot_cover_blind(self):
        self.build()
        self.heartbeat(health='ERROR',last_success=None)
        self.blocked(self.evaluate(),'BLOCKED_BAR_TRACK_HEALTH')
        self.at += timedelta(seconds=1)
        self.heartbeat(receipt_pin=False,last_success=self.at)
        self.blocked(self.evaluate(),'BLOCKED_BAR_HEARTBEAT_EVIDENCE')

    def test_07f_latest_wrong_source_or_track_cannot_fall_back_to_healthy(self):
        self.build()
        self.heartbeat()
        self.assertEqual(self.evaluate()['gate_status'],'DEGRADED')
        for bad in (dict(source='OTHER'),dict(host='different.invalid'),
                    dict(kind='MARK'),dict(instrument=BTC),dict(period='4H')):
            with self.subTest(bad=bad):
                self.at += timedelta(seconds=1)
                self.heartbeat(**bad)
                self.blocked(self.evaluate(),'BLOCKED_BAR_HEARTBEAT_EVIDENCE')

    def test_07g_approved_matching_heartbeat_can_restore_research_gate(self):
        self.build()
        self.heartbeat(health='ERROR',last_success=None)
        self.blocked(self.evaluate(),'BLOCKED_BAR_TRACK_HEALTH')
        self.at += timedelta(seconds=1)
        key = self.heartbeat()
        self.assertEqual(self.evaluate()['gate_status'],'DEGRADED')
        pin = self.pins.pop(key)
        self.blocked(self.evaluate(),'BLOCKED_BAR_HEARTBEAT_EVIDENCE')
        self.pins[key] = '0'*64
        self.blocked(self.evaluate(),'BLOCKED_BAR_HEARTBEAT_EVIDENCE')
        self.pins[key] = pin
        self.assertEqual(self.evaluate()['gate_status'],'DEGRADED')

    def test_07h_approved_page_does_not_validate_invented_last_success(self):
        self.build()
        self.at += timedelta(seconds=1)
        self.heartbeat(last_success=self.at)
        self.blocked(self.evaluate(),'BLOCKED_BAR_HEARTBEAT_LAST_SUCCESS')

    def test_07i_pinned_synthetic_source_cannot_supply_heartbeat(self):
        self.build()
        self.heartbeat(source_type=c.MOCK)
        self.blocked(self.evaluate(),'BLOCKED_BAR_HEARTBEAT_EVIDENCE')

    def _historical_heartbeat_cannot_recover(self, raw_type):
        self.build()
        # Imported bars are still usable with no heartbeat.
        self.assertEqual(self.evaluate()['gate_status'],'DEGRADED')
        self.heartbeat(health='ERROR',last_success=None)
        self.blocked(self.evaluate(),'BLOCKED_BAR_TRACK_HEALTH')
        self.at += timedelta(seconds=1)
        key = self.heartbeat(source_type=raw_type,historical=True)
        self.assertIn(key,self.pins)
        sidecar = self.root/'must_not_write.sqlite'
        result = a.evaluate_and_store(self.db,sidecar,c.iso(self.at),self.pins)
        self.blocked(result,'BLOCKED_BAR_HEARTBEAT_EVIDENCE')
        self.assertIsNone(result['state_id'])
        self.assertFalse(sidecar.exists())

    def test_07j_pinned_research_import_cannot_cover_real_error(self):
        self._historical_heartbeat_cannot_recover(a.GRADE)

    def test_07k_real_tagged_historical_import_is_not_direct_health(self):
        self._historical_heartbeat_cannot_recover(c.REAL)

    def test_08_old_1h_regression_and_independent_clocks(self):
        self.build()
        # Distinct UTC boundary and path: must not affect UTC+8 daily input.
        self.page(ETH,'1Dutc',[c.when(c.boundary(self.at,'1Dutc')-86400)])
        cfg = w.research_config()
        result = self.evaluate(config=cfg)
        self.assertEqual(result['gate_status'],'DEGRADED')
        self.assertEqual(result['model_sha256'],a.W3_SHA)
        self.assertEqual(sha256(Path(w.__file__).read_bytes()).hexdigest(),a.W3_SHA)
        for inst in c.ASSETS:
            for period in a.PERIODS:
                with self.db.read() as reader:
                    rows = a._series(reader,inst,period,c.iso(self.at),self.at,self.pins)
                f = result['features'][inst+'|'+period]
                hours = c.WIDTH[period]//3600
                close = datetime.fromisoformat(f['last_close_at'])
                self.assertEqual(f['cadence_hours'],hours)
                self.assertEqual(f['vr_horizon_hours'],cfg.vr_q*hours)
                self.assertEqual(close.hour,16 if period=='1D' else 0)
                self.assertEqual(f['window_bars'],152)
                prices = [float(r['close']) for r in rows]
                volumes = [float(r['volume']) for r in rows]
                logs = [math.log(p) for p in prices]
                self.assertEqual(f['features']['vwma'],w.vwma(prices,volumes,cfg.vwma_window))
                self.assertEqual(f['features']['vr'],w.variance_ratio(logs[-cfg.analysis_window:],
                                                                      cfg.vr_q,cfg.variance_floor))
                residuals = [y-math.log(w.vwma(prices[:i+1],volumes[:i+1],cfg.vwma_window)['price'])
                             for i,y in enumerate(logs) if i+1>=cfg.vwma_window]
                self.assertEqual(f['features']['ou'],w.ou_fit(residuals[-cfg.analysis_window:],
                                 min_pairs=cfg.ou_min_pairs,variance_floor=cfg.variance_floor,
                                 phi_margin=cfg.phi_margin,dt_hours=hours))
                mean, cov = logs[0], cfg.kalman_initial_p
                upper = lower = 0.
                for count, y in enumerate(logs[1:],2):
                    k = w.kalman_step(y,mean,cov,cfg.kalman_q,cfg.kalman_r)
                    mean,cov = k['mean_log'],k['p']
                    if count >= cfg.kalman_warmup:
                        alarm = w.cusum_step(k['innovation_z'],upper,lower,cfg.cusum_k,cfg.cusum_h)
                        upper,lower = alarm['next_upper'],alarm['next_lower']
                self.assertEqual(f['features']['kalman']['mean_log'],mean)
                self.assertEqual(f['features']['kalman']['p'],cov)
                self.assertEqual(f['features']['cusum'],alarm)
                if period == '1H':
                    expected = w.analyze([dict(event_time=r['event_time'],available_at=r['system_received_at'],
                                               close=r['close'],volume=r['volume']) for r in rows],
                                         c.iso(self.at),cfg,mode='RESEARCH_DECLARED_AVAILABILITY',
                                         source_grade=a.GRADE)
                    self.assertEqual(f['features'],expected['features'])
                    self.assertEqual(f['classification'],expected['classification'])
                    self.assertEqual(f['legacy_visible_prefix_sha256'],expected['visible_prefix_sha256'])
                else:
                    self.assertIsNone(f['legacy_visible_prefix_sha256'])
                    self.assertEqual(f['classification']['status'],'UNAVAILABLE')
        self.assertNotEqual(result['features'][ETH+'|1H']['features']['vwma']['price'],
                            result['features'][BTC+'|1H']['features']['vwma']['price'])

    def test_09_sidecar_idempotent_append_only_and_bus_unchanged(self):
        self.build()
        p = self.root/'regime_research.sqlite'
        def fingerprint():
            with self.db.read() as reader:
                ddl = [tuple(r) for r in reader.execute(
                    'SELECT name,sql FROM sqlite_schema ORDER BY name')]
                evidence = [tuple(r) for r in reader.execute(
                    'SELECT receipt_key,sha256 FROM raw_payloads ORDER BY receipt_key')]
                self.assertEqual(reader.execute('PRAGMA query_only')[0][0],1)
                self.assertEqual(reader.execute('PRAGMA integrity_check')[0][0],'ok')
                self.assertEqual(reader.execute('PRAGMA foreign_key_check'),[])
                self.assertFalse(any(name=='regime_states' for name,_ in ddl))
                return a._sha(ddl), a._sha(evidence), sha256(self.db.path.read_bytes()).hexdigest()
        before = fingerprint()
        args = (self.db,p,c.iso(self.at),self.pins)
        first,repeat = a.evaluate_and_store(*args),a.evaluate_and_store(*args)
        self.assertEqual(first['state_id'],repeat['state_id'])
        self.assertIsNotNone(first['state_id'])
        self.at += timedelta(seconds=1)
        second = a.evaluate_and_store(self.db,p,c.iso(self.at),self.pins)
        self.assertNotEqual(first['state_id'],second['state_id'])
        with closing(sqlite3.connect(p)) as con:
            self.assertEqual(con.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(con.execute('SELECT count(*) FROM regime_states').fetchone()[0],2)
            payload = con.execute('SELECT payload_json FROM regime_states WHERE state_id=?',
                                  (first['state_id'],)).fetchone()[0]
            self.assertEqual(sha256(payload.encode()).hexdigest(),first['state_id'])
            self.assertEqual(json.loads(payload)['feature_sha256'],first['feature_sha256'])
            with self.assertRaisesRegex(sqlite3.IntegrityError,'APPEND_ONLY'):
                con.execute('UPDATE regime_states SET source_grade=source_grade')
            with self.assertRaisesRegex(sqlite3.IntegrityError,'APPEND_ONLY'):
                con.execute('DELETE FROM regime_states')
        for alias in (self.db.path,Path(str(self.db.path)+'-wal')):
            with self.assertRaisesRegex(a.Blocked,'SIDECAR_ALIASES_BUS'):
                a.evaluate_and_store(self.db,alias,c.iso(self.at),self.pins)
        if os.name != 'nt':
            link = self.root/'alias.sqlite'
            os.link(self.db.path,link)
            with self.assertRaisesRegex(a.Blocked,'SIDECAR_ALIASES_BUS'):
                a.evaluate_and_store(self.db,link,c.iso(self.at),self.pins)
        self.assertEqual(before,fingerprint())


class MathTests(unittest.TestCase):
    def test_03_bad_phi_preserves_legacy_reasons(self):
        cfg = w.research_config()
        for sequence,reason in [
            ([2.**i for i in range(45)],'NON_MEAN_REVERTING_AR1'),
            ([(-1.)**i for i in range(45)],'NON_OU_AR1_NONPOSITIVE_PHI'),
            ([4.]*45,'DEGENERATE_REGRESSOR'),
        ]:
            with self.subTest(reason=reason):
                fit = w.ou_fit(sequence,min_pairs=cfg.ou_min_pairs,variance_floor=cfg.variance_floor,
                               phi_margin=cfg.phi_margin)
                self.assertEqual(fit['reason'],reason)
                self.assertIsNone(fit.get('half_life_hours'))
                self.assertEqual(a.ou_df(sequence,cfg)['status'],'STATIONARITY_UNPROVEN')

    def test_04_zero_denominators_remain_missing(self):
        rows = [dict(open='9',close='9',volume='0')]*152
        out = a._features([dict(r,event_time=c.iso(AT+timedelta(hours=i)),
                               close_at=c.iso(AT+timedelta(hours=i)),
                               system_received_at=c.iso(AT+timedelta(hours=i)))
                           for i,r in enumerate(rows)],'1H',c.iso(AT+timedelta(hours=151)),
                          w.research_config())
        vm = out['features']['vwma']
        self.assertEqual(vm['reason'],'ZERO_TOTAL_VOLUME')
        self.assertIsNone(vm.get('price'))
        for key,reason in (('volume','ZERO_TOTAL_VOLUME'),('semivariance','ZERO_RETURN_ENERGY')):
            self.assertEqual(out['down_share'][key]['reason'],reason)
            self.assertIsNone(out['down_share'][key]['value'])
        self.assertIsNone(out['variance_ratio_diagnostic']['vr_z_robust'])
        r = a.down_share([dict(open='9',close='9',volume='0'),
                          dict(open='6',close='3',volume='2'),
                          dict(open='6',close='9',volume='6')],2)
        self.assertAlmostEqual(r['volume']['value'],.25)
        self.assertAlmostEqual(r['semivariance']['value'],.5)

    def test_06a_random_walk_nominal_diagnostics_not_stationarity_claims(self):
        rng = random.Random(41052)
        cfg = w.research_config()
        df_red = vr_red = 0
        runs = 256
        for _ in range(runs):
            levels = [0.]
            for _ in range(256):
                levels.append(levels[-1]+rng.gauss(0.,1.))
            df = a.ou_df(levels,cfg)
            self.assertEqual(df['status'],'STATIONARITY_UNPROVEN')
            self.assertIsNone(df['critical_value'])
            self.assertIsNone(df['pvalue'])
            # Test-only approximate 5% intercept-only DF and 5% two-sided
            # normal VR thresholds. A loose 15% error ceiling detects gross
            # over-rejection; finite-sample calibration is not certified.
            df_red += df['ou_t_df'] < -2.86
            vr_red += abs(a.vr_robust(levels,4,cfg.variance_floor)['vr_z_robust']) > 1.96
        print(f'Gaussian null diagnostics: DF {df_red}/{runs}; VR {vr_red}/{runs}')
        self.assertLessEqual(df_red/runs,.15)
        self.assertLessEqual(vr_red/runs,.15)

    def test_06b_independent_vr_denominator_numeric_example(self):
        # Four returns (1, -1, 2, -2) give mean zero and energy 10.
        vr = a.vr_robust([0.,1.,0.,2.,0.],2,1e-18)
        # Overlapping 2-return sums (0,1,0); m=3; sample var1=10/3.
        self.assertAlmostEqual(vr['overlap_denominator'],3.)
        self.assertAlmostEqual(vr['vr'],.1)
        self.assertAlmostEqual(vr['variance'],.21)  # (1+4+16)/100.
        self.assertAlmostEqual(vr['vr_z_robust'],-.9/math.sqrt(.21))

    def test_06c_df_t_statistic_has_intercept_and_residual_dof(self):
        from dataclasses import replace
        cfg = replace(w.research_config(),ou_min_pairs=3)
        result = a.ou_df([0.,1.,3.,2.,4.],cfg)
        # x mean=1.5, y mean=2.5, xx=5, xy=2, AR slope=.4, RSS=4.2.
        self.assertAlmostEqual(result['ou_t_df'],-.6/math.sqrt(4.2/2/5))
        self.assertEqual(result['status'],'STATIONARITY_UNPROVEN')


if __name__ == '__main__':
    unittest.main()

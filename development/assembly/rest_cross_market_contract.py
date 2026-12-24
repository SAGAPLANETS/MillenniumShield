"""Step03 as-received interface for later Step04–05 cross-market review."""
from datetime import datetime
import argparse
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from ..collectors import causal_receipts, step03_consumer_gate
from ..collectors.rest_step04_handoff import ensure_market_timezone


RESPONSE_LAGS = ('15m', '1H', '4H', '24H')
RESPONSE_OUTCOMES = ('NO_TRANSMISSION', 'DELAYED_TRANSMISSION', 'OPPOSITE_RESPONSE')
SERIES = {
    'GOLD': ('GOLD', 'SOURCE_NOT_APPROVED'),
    'USD': ('DXY', 'SOURCE_NOT_APPROVED'),
    'TREASURY': ('US2Y/US10Y', 'DAILY_ONLY'),
    'US_EQUITY': ('QQQ/SOXX', 'SOURCE_NOT_APPROVED'),
    'OIL': ('WTI_CUSHING_SPOT', 'DAILY_ONLY_SOURCE_DISABLED'),
    'VOLATILITY': ('VIX_CLOSE', 'DAILY_ONLY_SOURCE_DISABLED'),
    'ECONOMIC_RELEASES': ('CPI/NFP/PCE/FOMC', 'CALENDAR_AND_ACTUAL_SEPARATE'),
}


def readiness(db, as_of, approved_receipts):
    """Pass through reviewed receipts without interpolation or new features."""
    quotes = causal_receipts.as_known(db, 'external_macro', as_of, approved_receipts)
    releases = causal_receipts.as_known(db, 'macro_events', as_of, approved_receipts)
    known = datetime.fromisoformat(causal_receipts.bus.stamp(as_of))
    rows = [row for row in (*quotes,*releases) if row['evidence_role']=='DIRECT_RECEIPT'
            and datetime.fromisoformat(row['system_received_at'])<=known]
    ensure_market_timezone()
    gate = step03_consumer_gate.evaluate(db,as_of,step03_consumer_gate.DEFAULT_MODES,approved_receipts)
    return dict(observations=rows, response_lags=RESPONSE_LAGS, response_outcomes=RESPONSE_OUTCOMES,
                compatibility={group: dict(series=series, limitation=status,
                                            intraday_lag_qualified=False)
                               for group,(series,status) in SERIES.items()},
                joins='OBSERVATION_AND_REAL_RECEIPT_MUST_PRECEDE_DECISION; NATIVE_SESSION_AND_CADENCE_REQUIRED',
                consumer_status=gate['status'], source_status=gate['sources'],
                model_enabled=False, NEW_GETS=0, PIT_VALID=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',type=Path,required=True)
    parser.add_argument('--as-of',required=True)
    parser.add_argument('--reviewed-receipts',type=Path,required=True,help='JSON mapping receipt keys to reviewed SHA256 digests')
    args = parser.parse_args()
    if not args.db.is_file() or not args.reviewed_receipts.is_file():
        parser.error('existing database and receipt map required')
    pins = json.loads(args.reviewed_receipts.read_bytes())
    if not isinstance(pins,dict):
        parser.error('invalid reviewed receipt map')
    wal = args.db.with_name(args.db.name+'-wal')
    if wal.exists() and wal.stat().st_size:
        parser.error('closed, checkpointed database required')
    with TemporaryDirectory() as folder:
        snapshot = Path(folder)/'step03-readiness.sqlite'
        copyfile(args.db,snapshot)
        result = readiness(causal_receipts.bus.Bus(snapshot),args.as_of,pins)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()

"""Additional candidate rails, with the frozen writer and unchanged causal gate."""
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import json
from urllib.parse import urlencode
from uuid import uuid4


EXPANDED = 'expanded'
SUSTAINED = 'sustained'
EXPANDED_SCOPES = (EXPANDED, SUSTAINED)
EXTRA_FROZEN_BARS = ('15m',)
FUNDING = ('PREDICTED_FUNDING', 'SETTLED_FUNDING')
MINUTE_PATH = '/api/v5/market/candles'
MINUTE_LIMIT = 3
MINUTE_HISTORY_LIMIT = 100
MINUTE_HISTORY_ROLE = 'MINUTE_GAP_BACKFILL'


def minute_target(instrument):
    return MINUTE_PATH+'?'+urlencode(dict(instId=instrument, bar='1m', limit=MINUTE_LIMIT))


def minute_history_target(instrument):
    return MINUTE_PATH+'?'+urlencode(
        dict(instId=instrument, bar='1m', limit=MINUTE_HISTORY_LIMIT))


def decode_minute(crypto, body, received, instrument, *, limit=MINUTE_LIMIT):
    need = crypto.need
    packet = json.loads(body, object_pairs_hook=crypto.unique_pairs,
                        parse_constant=lambda _: need(False, 'NONFINITE'))
    need(isinstance(packet, dict) and packet.get('code') == '0', 'OKX_API_ERROR')
    values = packet.get('data')
    need(isinstance(values, list) and 0 < len(values) <= limit, 'EMPTY_OR_BAD_DATA')
    rows = {}
    for row in values:
        need(isinstance(row, list) and len(row) == 9, 'BAR_FIELDS')
        opening = crypto.epoch(row[0])
        end = opening+timedelta(minutes=1)
        need(not (opening.second or opening.microsecond) and opening <= received, 'BAR_ALIGNMENT_OR_CLOCK')
        need(row[8] in ('0', '1'), 'CONFIRM_FIELD')
        o, h, lo, c = map(crypto.bus.number, row[1:5])
        need(0 < lo <= min(o, c) <= max(o, c) <= h and
             all(crypto.bus.number(value) >= 0 for value in row[5:8]), 'OHLCV')
        if row[8] == '0':
            continue
        need(end <= received, 'CLOSED_FROM_FUTURE')
        fields = dict(exchange='OKX', instrument=instrument, interval='1m', price_basis='TRADE',
                      open_at=crypto.iso(opening), close_at=crypto.iso(end), open=row[1], high=row[2],
                      low=row[3], close=row[4], volume=row[5], closed=1)
        need(end not in rows or rows[end] == fields, 'CONFLICTING_RESPONSE_ROWS')
        rows[end] = fields
    return [('market_bars', crypto.iso(t), fields) for t, fields in sorted(rows.items())]


def minute_scan(collector, transport, crypto, instrument, *, backfill=False):
    """Schedule one durable-budget read per minute and instrument."""
    collector.sleep(max(0, collector.next_request-collector.mono()))
    start = collector.clock()
    collector.next_request = collector.mono()+.25
    original_role = transport.ingest_role
    if backfill:
        transport.ingest_role = MINUTE_HISTORY_ROLE
    try:
        status, body, date, error = transport.get('BARS', instrument, '1m', None)
        approval, role = transport.approval, transport.ingest_role
    finally:
        transport.ingest_role = original_role
    received = collector.clock()
    rows = []
    if error is None:
        try:
            crypto.need(status == 200 and len(body) <= crypto.CAP, 'MINUTE_HTTP_OR_BODY_LIMIT')
            remote = parsedate_to_datetime(date)
            crypto.need(remote.tzinfo is not None and abs((remote-received).total_seconds()) <= 15, 'HTTP_DATE_CLOCK')
            crypto.need(start <= received, 'RECEIVE_CLOCK_BACKWARDS')
            limit = MINUTE_HISTORY_LIMIT if backfill else MINUTE_LIMIT
            rows = decode_minute(crypto, body, received, instrument, limit=limit)
        except (KeyError, ValueError, TypeError, OverflowError, AttributeError, RecursionError) as exc:
            error = str(exc)
    target = minute_history_target(instrument) if backfill else minute_target(instrument)
    meta = dict(method='GET', path=target, host=crypto.HOST, kind='BARS',
                started_at=crypto.iso(start), http_date=date, bounded_body_complete=len(body)<=crypto.CAP
                and status is not None and error!='INCOMPLETE_HTTP_BODY', error=error,
                approval_record=approval, ingest_role=role,
                timestamp_field='data[][0] + 1m', volume_field='data[][5] (SWAP contracts)')
    with collector.db.submit() as writer:
        crypto.need(all(mode==collector.mode for mode in writer.source_types('OKX')),
                    'USE_SEPARATE_DATABASE_PER_SOURCE_MODE')
        raw = writer.raw(receipt_key=uuid4().hex, source_type=collector.mode, source='OKX', request=meta,
                         http_status=status, system_received_at=crypto.iso(received),
                         sha256=crypto.bus.digest(body), body=body)
        for table, event, fields in rows:
            key = '|'.join(('OKX', instrument, 'BARS', '1m', event))
            previous = writer.latest(table, key)
            if previous is None or any(previous[k] != v for k, v in fields.items()):
                writer.append(table, record_key=key, revision=previous['revision']+1 if previous else 1,
                              raw_id=raw, event_time=event, first_published_at=None,
                              system_received_at=crypto.iso(received), **fields)
    if not backfill:
        collector.heartbeat(instrument+'|BARS|1m', (raw, received, rows, None, error), 120)
    return dict(raw_id=raw, received_at=crypto.iso(received), closed_count=len(rows), error=error)


def minute_gaps(db, crypto, instrument, as_of):
    """Compare closed minute keys since the first observed candle."""
    end = as_of.replace(second=0, microsecond=0)
    oldest_repairable = end-timedelta(minutes=MINUTE_HISTORY_LIMIT)
    with db.read() as reader:
        rows = reader.execute("""SELECT DISTINCT close_at FROM market_bars WHERE exchange='OKX'
            AND instrument=? AND interval='1m' AND price_basis='TRADE' AND closed=1
            AND close_at<=? ORDER BY close_at""",(instrument,crypto.iso(end)))
    if not rows:
        return []
    previous = datetime.fromisoformat(rows[0][0])
    gaps = []
    for boundary in (*(datetime.fromisoformat(row[0]) for row in rows[1:]), end+timedelta(minutes=1)):
        missing = int((boundary-previous).total_seconds())//60-1
        if missing>0:
            gaps.append(dict(first_missing=crypto.iso(previous+timedelta(minutes=1)),
                             first_after=crypto.iso(boundary), missing=missing,
                             repairable=boundary>oldest_repairable+timedelta(minutes=1)))
        previous = boundary
    return gaps


def fast_clock_details(crypto, raw, receipt):
    """Explain the timestamp check without adjusting either observed clock."""
    try:
        rows = json.loads(raw)['data']
        event = crypto.epoch(rows[0]['ts'])
        observed = crypto.bus.stamp(receipt['received_at'])
        difference = event-datetime.fromisoformat(observed)
        return dict(exchange_event_at=crypto.iso(event), system_received_at=observed,
                    event_minus_receipt_ms=difference.total_seconds()*1000,
                    raw_sha256=receipt['raw_sha256'], http_date=receipt['http_date'])
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return dict(system_received_at=receipt.get('received_at'),
                    raw_sha256=receipt.get('raw_sha256'), event_minus_receipt_ms=None)

"""Stable v1 read-only contract for the three v4 supplemental kinds."""
from dataclasses import dataclass
from decimal import Decimal
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import supplemental as s
from supplemental import bus, crypto

CONTRACT_VERSION=1


@dataclass(frozen=True,kw_only=True)
class Observation:
    kind: str
    record_key: str
    subject: str
    provider: str
    source_type: str
    receipt_key: str
    sha256: str
    evidence_role: str
    revision: int
    event_time: str
    window_start_at: str
    window_end_at: str
    system_received_at: str
    first_published_at: str | None
    methodology: str
    unit: str
    contract_version: int=CONTRACT_VERSION
    pit_valid: int=0


@dataclass(frozen=True,kw_only=True)
class LiquidationSummary(Observation):
    venue_ids: tuple[str,...]
    coverage: str
    long_usd: Decimal
    short_usd: Decimal
    long_share: Decimal | None
    short_share: Decimal | None


@dataclass(frozen=True,kw_only=True)
class ETFNetFlow(Observation):
    fund_ids: tuple[str,...]
    market: str
    net_usd: Decimal


@dataclass(frozen=True,kw_only=True)
class StablecoinSupplyChange(Observation):
    chain_ids: tuple[str,...]
    supply_basis: str
    opening_supply: Decimal
    closing_supply: Decimal
    change_units: Decimal
    change_fraction: Decimal | None


def read_as_of(db,kind,decision_asof,*,subject=None,approved_receipts=None,include_synthetic=False):
    """Latest eligible revision per identity, in deterministic record-key order.

    Research requires reviewed pins; synthetic fixtures require explicit
    opt-in. All returned rows are research or fixture evidence, never live.
    """
    bus.check(kind in s.KINDS,'SUPPLEMENTAL_KIND')
    cutoff=bus.stamp(decision_asof)
    pins={} if approved_receipts is None else approved_receipts
    with db.read() as conn:
        rows=conn.execute("""SELECT d.*, r.source, r.source_type AS raw_type,
                         r.receipt_key, r.sha256, r.body, r.system_received_at AS raw_time
                         FROM supplemental_observations d JOIN raw_payloads r ON d.raw_id=r.id
                         WHERE d.kind=? AND d.system_received_at<=? AND d.event_time<=?
                         AND (? IS NULL OR d.subject=?) ORDER BY d.record_key,d.revision""",
                         (kind,cutoff,cutoff,subject,subject))
    out={}
    for row in rows:
        fixture=row['source_type']==crypto.MOCK
        if not (include_synthetic if fixture else pins.get(row['receipt_key'])==row['sha256']):
            continue
        bus.check(row['provider']==row['source'] and row['source_type']==row['raw_type']
                  and bus.stamp(row['raw_time'])==row['system_received_at']
                  and bus.digest(row['body'])==row['sha256'],'SUPPLEMENTAL_RECEIPT')
        if row['first_published_at'] is not None:
            bus.check(row['event_time']<=bus.stamp(row['first_published_at'])<=row['system_received_at'],
                      'SUPPLEMENTAL_PUBLICATION')
        normalized=s.parse(row['body'],row['system_received_at'])
        bus.check(all(row[k]==v for k,v in normalized.items())
                  and row['event_time']==row['window_end_at'],'SUPPLEMENTAL_PAYLOAD_MISMATCH')
        scope=json.loads(row['scope_json'])
        metrics={k:Decimal(v) if v is not None else None for k,v in json.loads(row['metrics_json']).items()}
        common={k:row[k] for k in ('kind','record_key','subject','provider','source_type','receipt_key','sha256',
                'revision','event_time','window_start_at','window_end_at','system_received_at','first_published_at')}
        common.update(methodology=scope['methodology'],unit=scope['unit'],
                      evidence_role='SYNTHETIC_FIXTURE' if fixture else 'RESEARCH_AS_RECEIVED')
        if kind=='LIQUIDATION_SUMMARY':
            obj=LiquidationSummary(**common,**metrics,venue_ids=tuple(scope['venue_ids']),coverage=scope['coverage'])
        elif kind=='ETF_NET_FLOW':
            obj=ETFNetFlow(**common,**metrics,fund_ids=tuple(scope['fund_ids']),market=scope['market'])
        else:
            obj=StablecoinSupplyChange(**common,**metrics,chain_ids=tuple(scope['chain_ids']),
                                       supply_basis=scope['supply_basis'])
        out[row['record_key']]=obj
    return tuple(out.values())

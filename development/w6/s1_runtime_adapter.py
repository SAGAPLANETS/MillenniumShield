"""Validate S1 snapshots; heartbeats are local process evidence, not market proof."""
import os
from datetime import datetime,timezone
from pathlib import Path

def read(e,root,now):
    path=root/'state.json'
    if not os.path.lexists(path):return None
    p=e.parse(e.read(root,'state.json',131072));b=p['body']
    e.require(set(p)=={'body','sha256'} and e.sha(e.dump(b))==p['sha256'],'SHA256_MISMATCH')
    e.require(b['schema']=='S1_RUNTIME_V1' and b['mode'] in ('SYNTHETIC_REPLAY','REAL_OBSERVED_UNVERIFIED')
        and b['instrument'] in e.ASSETS and e.hexid(b['source_sha256'])
        and b['detector_sha256']=='d1734f64b0642b9a9951965b3cfa9ca49d93344a55529aa9a1d4e3846d9b1b40'
        and b['status'] in ('STARTING','RUNNING','STALE','BLIND','STOPPED','BLOCKED')
        and type(b['cycle']) is int and 0<=b['cycle']<=9 and b['get_count']==b['post_count']==0,
        'RUNTIME_SCHEMA')
    hb=e.clock(b['heartbeat_at'])
    # Observe the clock after the atomic read to avoid rejecting a new publication.
    fresh=e.age(hb,datetime.now(timezone.utc),5)
    success=b['last_success_at']
    if success is not None:e.require(e.clock(success)<=hb,'FUTURE_TIME')
    n=b['notification']
    e.require(n['delivery']=='DELIVERY_UNVERIFIED' and n['sent_count']==0
              and type(n['queue_count']) is int and 0<=n['queue_count']<=500,'UNVERIFIED_DELIVERY_CLAIM')
    live=False
    pid=b['pid']
    e.require(type(pid) is int and 0<pid<2**31,'INVALID_PID')
    # A dead process immediately fails closed; avoid trusting pid alone.
    try:
        fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
        boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        live=fields[0] not in ('Z','X') and b['process_identity']==boot+':'+fields[19]
    except (OSError,IndexError):pass
    state=b['status']
    if state not in ('STOPPED','BLOCKED') and (fresh=='STALE' or not live):
        state='BLIND'
    streams={sym:{k:'NOT_CONFIGURED' for k in ('TRADE','MARK')} for sym in e.ASSETS}
    for k in ('TRADE','MARK'):
        r=b['trade_mark'].get(b['instrument']+':'+k)
        value='NO_DATA'
        if r and b['mode']=='SYNTHETIC_REPLAY':
            t=datetime.fromtimestamp(r['observed_at_ms']/1000,timezone.utc)
            e.require(t<=hb and r['confirm'] in ('0','1'),'FUTURE_TIME')
            value=f"{e.iso(t)} · 回放 / confirm={r['confirm']}"
        streams[b['instrument']][k]=value
    reason=b['last_failure']
    codes={'API_ENVELOPE','BAR_ORDER_GAP_DUPLICATE','UNCONFIRMED_OLD_BAR','OUT_OF_ORDER',
           'STALE_OR_FUTURE_CANDLE','CLOSED_CANDLE_REVISION'}
    alert=b['last_alert']; alerts=[]
    if alert and b['mode']=='SYNTHETIC_REPLAY':
        t=datetime.fromtimestamp(alert['observed_at_ms']/1000,timezone.utc)
        e.require(t<=hb and alert['side'] in ('LONG','SHORT') and alert['kind'] in ('ACTION_ALERT','ESCALATION'),'ALERT_SCHEMA')
        stream=alert['stream']
        e.require(stream in (b['instrument']+':TRADE',b['instrument']+':MARK'),'ALERT_SCHEMA')
        alerts=[dict(at=e.iso(t),stream=stream.rsplit(':',1)[1],side=alert['side'],price='—',confirmation=alert['kind'])]
    return dict(status=b['mode'],running='NOT_VERIFIED',runtime_status=state,blind_state='BLIND' if state=='BLIND' else 'NOT_VERIFIED',
        process_observed=live, reason=reason if isinstance(reason,str) and reason in codes else '',delivery='DELIVERY_UNVERIFIED',
        freshness=fresh,as_of=e.iso(hb),last_success_at=success,cycle=b['cycle'],streams=streams,alerts=alerts,
        configured_instrument=b['instrument'],action_threshold=e.scalar(b['threshold']),notice='REAL_SOURCE_NOT_ADMITTED',
        notification_queue_count=n['queue_count'],origin_assurance='LOCAL_HEARTBEAT_NOT_MARKET_AUTHENTICATION')

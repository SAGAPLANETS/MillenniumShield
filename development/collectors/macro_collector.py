"""Step 03: bounded public macro collection; all observations remain PIT-unverified."""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import date, datetime, time as wall, timedelta, timezone
from decimal import Decimal, localcontext
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import http.client
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

sys.path.insert(0,str(Path(__file__).resolve().parent))
import crypto_collector as crypto
from crypto_collector import bus

UTC = timezone.utc
CAP = 2 * 1024 * 1024
ET_NAME = 'America/New_York'
MONTHS = 'January February March April May June July August September October November December'.split()
MONTH_PATTERN = '|'.join(MONTHS)
PROVIDERS_UNAVAILABLE = {
    'DXY': 'ICE U.S. Dollar Index; authorized machine-readable feed not verified',
    'QQQ': 'Invesco/Nasdaq ETF market price; authorized machine-readable feed not verified',
    'SOXX': 'iShares/Nasdaq ETF market price; authorized machine-readable feed not verified',
    'GOLD': 'IBA/LBMA benchmark; machine-readable access and applicable use terms not verified',
    'CONSENSUS': 'No approved timestamped consensus feed',
}
EQUITY_HOLIDAYS = {
    2026: {'01-01','01-19','02-16','04-03','05-25','06-19','07-03','09-07','11-26','12-25'},
    2027: {'01-01','01-18','02-15','03-26','05-31','06-18','07-05','09-06','11-25','12-24'},
}
EARLY = {'2026-11-27','2026-12-24','2027-11-26'}


def need(condition, code):
    if not condition:
        raise ValueError(code)


def utc(t):
    need(isinstance(t, datetime) and t.utcoffset() is not None, 'ZONED_CLOCK_REQUIRED')
    return t.astimezone(UTC)


def today(now):
    return utc(now).astimezone(ZoneInfo(ET_NAME)).date()


def eastern(d, t=wall(0)):
    return datetime.combine(d, t, ZoneInfo(ET_NAME)).astimezone(UTC)


def stamp(t):
    return bus.stamp(utc(t).isoformat())


def session(now, market):
    et = utc(now).astimezone(ZoneInfo(ET_NAME))
    if market not in ('NASDAQ_CORE','NYSE_CORE'):
        return 'UNKNOWN'
    if et.weekday() >= 5:
        return 'CLOSED'
    if et.year not in EQUITY_HOLIDAYS:
        return 'UNKNOWN'
    if et.date().isoformat()[5:] in EQUITY_HOLIDAYS[et.year]:
        return 'CLOSED'
    end = wall(13 if et.date().isoformat() in EARLY else 16)
    return 'OPEN' if wall(9,30) <= et.time() < end else 'CLOSED'


@dataclass(frozen=True)
class Feed:
    provider: str
    host: str
    path: str
    series: tuple[str, ...]
    transport_ttl: int = 3600
    observation_ttl: int = 5 * 86400
    min_poll: int = 900


FEEDS = {
    'treasury': Feed('U.S. Treasury','home.treasury.gov',
                     '/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value={year}',
                     ('US2Y','US10Y')),
    'vix': Feed('Cboe','cdn.cboe.com','/api/global/us_indices/daily_prices/VIX_History.csv',('VIX',)),
    'wti': Feed('EIA via FRED','fred.stlouisfed.org','/graph/fredgraph.csv?id=DCOILWTICO&cosd={start}',('WTI',)),
    'cpi_calendar': Feed('BLS','www.bls.gov','/schedule/news_release/cpi.htm',('CPI',), observation_ttl=0),
    'nfp_calendar': Feed('BLS','www.bls.gov','/schedule/news_release/empsit.htm',('NFP',), observation_ttl=0),
    'pce_calendar': Feed('BEA','www.bea.gov','/news/schedule/full',('PCE',), observation_ttl=0),
    'fomc_calendar': Feed('Federal Reserve Board','www.federalreserve.gov','/monetarypolicy/fomccalendars.htm',
                          ('FOMC',), observation_ttl=0),
    'fomc_actual': Feed('Federal Reserve Board','www.federalreserve.gov',
                        '/newsevents/pressreleases/monetary{release}a.htm',('FOMC',),
                        observation_ttl=91*86400),
    'cpi_actual': Feed('BLS','api.bls.gov','/publicAPI/v2/timeseries/data/CUSR0000SA0',('CPI',),
                       observation_ttl=45*86400,transport_ttl=5*3600,min_poll=4*3600),
    'nfp_actual': Feed('BLS','api.bls.gov','/publicAPI/v2/timeseries/data/CES0000000001',('NFP',),
                       observation_ttl=45*86400,transport_ttl=5*3600,min_poll=4*3600),
    'pce_actual': Feed('BEA via FRED','fred.stlouisfed.org','/graph/fredgraph.csv?id=PCEPI&cosd={start}',('PCE',),
                       observation_ttl=45*86400),
}
MARKETS = {'QQQ':'NASDAQ_CORE','SOXX':'NASDAQ_CORE'}


def target(key, now, release=None):
    need(key in FEEDS,'SOURCE_NOT_ALLOWLISTED')
    d = today(now)
    f = FEEDS[key]
    need((release is not None)==(key=='fomc_actual'),'FOMC_RELEASE_REQUIRED')
    if release is not None:
        need(type(release) is date and 0<=(d-release).days<=91,'FOMC_RELEASE_OUT_OF_SCOPE')
    return f.host, f.path.format(year=d.year,start=d.replace(day=1)-timedelta(days=120),
                                 release=release.strftime('%Y%m%d') if release else '')


@dataclass(frozen=True)
class Observation:
    series: str
    period: str
    kind: str
    event: datetime
    scheduled: datetime | None = None
    value: str | None = None
    unit: str | None = None
    published: datetime | None = None


class HTML(HTMLParser):
    """Keep rows and Fed meeting class text, without following any links."""
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.rows, self.fed, self.headings, self.words = [], [], [], []
        self.stack, self.row, self.cell = [], None, None
        self.feed(source)
        self.close()

    def handle_starttag(self, tag, attrs):
        classes = dict(attrs).get('class','').split()
        if tag == 'tr':
            self.row = []
        if tag in ('td','th') and self.row is not None:
            self.cell = []
        role = next((c.rsplit('__',1)[-1] for c in classes if c in
                     ('fomc-meeting__month','fomc-meeting__date')), None)
        if role or tag in ('h2','h3','h4'):
            self.stack.append((tag,role or 'heading', []))

    def handle_data(self, data):
        self.words.append(data)
        if self.cell is not None:
            self.cell.append(data)
        if self.stack:
            self.stack[-1][2].append(data)

    def handle_endtag(self, tag):
        if tag in ('td','th') and self.cell is not None and self.row is not None:
            self.row.append(' '.join(' '.join(self.cell).split()))
            self.cell = None
        if tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        if self.stack and self.stack[-1][0] == tag:
            _, role, parts = self.stack.pop()
            value = ' '.join(' '.join(parts).split())
            self.fed.append((role,value))
            if role == 'heading':
                self.headings.append(value)


def calendar_rows(key, raw, now):
    page = HTML(raw.decode('utf-8-sig'))
    series, = FEEDS[key].series
    if key == 'fomc_calendar':
        year = month = None
        for role, value in page.fed:
            if role == 'heading':
                m = re.fullmatch(r'(20\d\d) FOMC Meetings',value)
                if m:
                    year = int(m[1]);month = None
            elif role == 'month':
                # Cross-month or unscheduled rows require explicit provider handling.
                month = MONTHS.index(value)+1 if value in MONTHS else None
            elif year in (today(now).year,today(now).year+1) and month and role == 'date':
                m = re.fullmatch(r'(?:\d{1,2}\s*[-–]\s*)?(\d{1,2})\s*\*?',value)
                if m:
                    d = date(year,month,int(m[1]))
                    yield Observation(series,f'{year}-{month:02d}','SCHEDULE',now,eastern(d,wall(14)))
        return
    for row in page.rows:
        if series == 'PCE':
            m = re.search(r'Personal Income and Outlays,\s*('+MONTH_PATTERN+r')\s+(20\d\d)\b',' '.join(row))
            if not m:
                continue
            s = re.search(r'\b('+MONTH_PATTERN+r')\s+(\d{1,2})(?:,?\s+(20\d\d))?\s+(\d{1,2}:\d\d\s*[AP]M)\b',' '.join(row),re.I)
            need(s,'BEA_SCHEDULE_FORMAT')
            publication_year = int(s[3]) if s[3] else int(m[2])+(MONTHS.index(s[1].title())<MONTHS.index(m[1]))
            d = date(publication_year,MONTHS.index(s[1].title())+1,int(s[2]))
            t = datetime.strptime(s[4].upper(),'%I:%M %p').time()
            period = f'{m[2]}-{MONTHS.index(m[1])+1:02d}'
        else:
            if len(row)<3:
                continue
            m = re.fullmatch(r'('+MONTH_PATTERN+r')\s+(20\d\d)',row[0])
            if not m:
                continue
            release = row[1].replace('.','')
            d = next((datetime.strptime(release,fmt).date() for fmt in
                      ('%b %d, %Y','%B %d, %Y') if _matches(release,fmt)),None)
            need(d,'BLS_SCHEDULE_FORMAT')
            t = datetime.strptime(row[2],'%I:%M %p').time()
            period = f'{m[2]}-{MONTHS.index(m[1])+1:02d}'
        yield Observation(series,period,'SCHEDULE',now,eastern(d,t))


def _matches(value, fmt):
    try:
        datetime.strptime(value,fmt)
        return True
    except ValueError:
        return False


def number(value):
    # 24 integer digits + 18 fraction digits + decimal point + sign from the bus contract.
    need(isinstance(value,str) and 0<len(value)<=44 and
         re.fullmatch(r'[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)',value),'INVALID_NUMBER')
    decimal=Decimal(value)
    # Explicit fixed-point formatting is exact without Decimal.normalize()'s
    # context rounding. Only remove insignificant fractional zeros.
    fixed=format(decimal,'f')
    if '.' in fixed:
        fixed=fixed.rstrip('0').rstrip('.')
    if decimal.is_zero():
        fixed='0'
    bus.number(fixed)
    return fixed


def same_observation_value(left,right):
    """Compare valid decimal spellings without rewriting frozen observations."""
    if left is None or right is None:
        return left is right
    return bus.number(left)==bus.number(right)


def dated_csv(raw, columns, datefmt):
    r = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    need(r.fieldnames and len(r.fieldnames)==len(set(r.fieldnames))
         and all(k in r.fieldnames for k in columns),'CSV_SCHEMA')
    for row in r:
        need(None not in row and all(row[k] is not None for k in columns),'CSV_ROW')
        yield datetime.strptime(row[columns[0]],datefmt).date(), row[columns[1]]


def quotes(key, raw, now):
    if key == 'treasury':
        need(b'<!' not in raw.upper(),'XML_DECLARATION_FORBIDDEN')
        root = ET.fromstring(raw)
        atom = '{http://www.w3.org/2005/Atom}'
        data = '{http://schemas.microsoft.com/ado/2007/08/dataservices}'
        meta = '{http://schemas.microsoft.com/ado/2007/08/dataservices/metadata}'
        need(root.tag == atom+'feed','TREASURY_XML')
        for entry in root.findall(atom+'entry'):
            fields = entry.find(f'{atom}content/{meta}properties')
            need(fields is not None,'TREASURY_FIELDS')
            d = date.fromisoformat(fields.findtext(data+'NEW_DATE')[:10])
            for col, series in (('BC_2YEAR','US2Y'),('BC_10YEAR','US10Y')):
                node = fields.find(data+col)
                need(node is not None,'TREASURY_FIELD_MISSING')
                if node.text is not None:
                    yield quote(series,d,node.text,'PERCENT',now)
        return
    if key == 'vix':
        columns, fmt, series, unit = ('DATE','CLOSE'),'%m/%d/%Y','VIX','INDEX_POINTS'
    else:
        columns, fmt, series, unit = ('observation_date','DCOILWTICO'),'%Y-%m-%d','WTI','USD_PER_BARREL'
    for d,value in dated_csv(raw,columns,fmt):
        if value not in ('','.'):
            yield quote(series,d,value,unit,now)


def quote(series,d,value,unit,now):
    need(d<=today(now),'FUTURE_OBSERVATION')
    # Midnight represents the source's date label, not its publication time.
    return Observation(series,d.isoformat(),'QUOTE',eastern(d),value=number(value),unit=unit)


def actuals(key,raw,now,schedules,release):
    series, = FEEDS[key].series
    if key == 'fomc_actual':
        page=HTML(raw.decode('utf-8-sig'))
        text=' '.join(' '.join(page.words).split())
        date_text=f'{MONTHS[release.month-1]} {release.day}, {release.year}'
        scheduled=next((datetime.fromisoformat(v) for (s,p),v in schedules.items()
                        if s=='FOMC' and datetime.fromisoformat(v).astimezone(ZoneInfo(ET_NAME)).date()==release),None)
        need(scheduled is not None and scheduled<=now and date_text in text and
             'Federal Reserve issues FOMC statement' in text,'FOMC_STATEMENT_IDENTITY')
        n=r'(\d+(?:\.\d+|[- ]\d+/\d+)?)'
        m=re.search(r'target range for the federal funds rate (?:at|to) '+n+r'\s+(?:to|–|-)\s+'+n+r'\s+percent',text,re.I)
        need(m,'FOMC_TARGET_RANGE_NOT_FOUND')
        def percent(v):
            if '/' not in v:
                return Decimal(v)
            whole,num,den=map(Decimal,re.split(r'[- /]',v))
            return whole+num/den
        lo,hi=percent(m[1]),percent(m[2])
        need(0<=lo<=hi<30,'FOMC_TARGET_RANGE_INVALID')
        period=release.strftime('%Y-%m')
        yield Observation('FOMC',period,'ACTUAL',scheduled,scheduled,str(hi),'TARGET_UPPER_PERCENT')
        return
    if key == 'pce_actual':
        points = ((d.strftime('%Y-%m'),v) for d,v in dated_csv(raw,('observation_date','PCEPI'),'%Y-%m-%d'))
        unit = 'INDEX_2017_100_SA'
    else:
        payload = json.loads(raw,object_pairs_hook=crypto.unique_pairs)
        need(payload['status']=='REQUEST_SUCCEEDED','BLS_STATUS')
        records = payload['Results']['series']
        expected = 'CUSR0000SA0' if key=='cpi_actual' else 'CES0000000001'
        need(len(records)==1 and records[0]['seriesID']==expected,'BLS_SERIES_MISMATCH')
        points = ((row['year']+'-'+row['period'][1:],row['value']) for row in records[0]['data']
                  if re.fullmatch(r'M(0[1-9]|1[0-2])',row['period']))
        unit = 'INDEX_1982_84_100_SA' if key=='cpi_actual' else 'THOUSAND_JOBS_SA'
    for period,value in points:
        d = date.fromisoformat(period+'-01')
        need(d<=today(now),'FUTURE_OBSERVATION')
        if value in ('','.','-') or (series,period) not in schedules:
            continue
        scheduled = datetime.fromisoformat(schedules[(series,period)])
        need(scheduled<=now,'ACTUAL_BEFORE_SCHEDULE')
        # The release instant is a lower bound, not proof of publication.
        yield Observation(series,period,'ACTUAL',scheduled,scheduled,number(value),unit)


@dataclass(frozen=True)
class Response:
    status: int | None
    body: bytes = b''
    date_header: str | None = None
    error: str | None = None


class PublicTransport(crypto.PublicTransport):
    """Reuse the execution/proxy gate; macro has its own fixed public GET map."""
    def get(self, key, now, release=None):
        host, path = target(key,now,release)
        conn = http.client.HTTPSConnection(host,443,timeout=6)
        r = None
        body = bytearray()
        try:
            conn.request('GET',path,headers={'Accept-Encoding':'identity','Connection':'close',
                                             'User-Agent':'MillenniumShield-Step03/1'})
            r = conn.getresponse()
            encoding = r.getheader('Content-Encoding','identity')
            if encoding.lower()!='identity':
                return Response(r.status,date_header=r.getheader('Date'),error='ENCODING_NOT_IDENTITY')
            deadline = time.monotonic()+12
            while len(body)<=CAP:
                if time.monotonic() > deadline:
                    return Response(r.status,bytes(body),r.getheader('Date'),'BODY_DEADLINE')
                chunk = r.read1(min(32768,CAP+1-len(body)))
                if not chunk:
                    break
                body.extend(chunk)
            err = ('BODY_LIMIT' if len(body)>CAP else
                   'PARTIAL_BODY' if r.length not in (None,0) else None)
            return Response(r.status,bytes(body),r.getheader('Date'),err)
        except http.client.IncompleteRead as exc:
            body.extend(exc.partial[:CAP+1-len(body)])
            return Response(r.status if r else None,bytes(body),r.getheader('Date') if r else None,'PARTIAL_BODY')
        except (OSError,http.client.HTTPException) as exc:
            return Response(r.status if r else None,bytes(body),r.getheader('Date') if r else None,type(exc).__name__)
        finally:
            conn.close()


def schedule_at(db, asof, source_type):
    with db.read() as r:
        rows = list(bus.as_of(r,'macro_events',stamp(asof)))
    return {(row['series'],row['period']):row['scheduled_at'] for row in rows
            if row['kind']=='SCHEDULE' and row['source_type']==source_type}


def parse(key, raw, now, schedules, release=None):
    if key.endswith('_calendar'):
        source = calendar_rows(key,raw,now)
    elif key.endswith('_actual'):
        source = actuals(key,raw,now,schedules,release)
    else:
        source = quotes(key,raw,now)
    results = {}
    for o in source:
        need(o.series in FEEDS[key].series and o.event<=now,'OBSERVATION_IDENTITY_OR_CLOCK')
        idx = (o.series,o.kind,o.period)
        need(idx not in results or results[idx]==o,'CONFLICTING_DUPLICATE')
        results[idx]=o
    need(results,'NO_COMPATIBLE_OBSERVATIONS')
    return tuple(results.values())


def append_observation(w, raw_id, provider, o, now):
    """For separately approved, verified input, records can also carry publication evidence."""
    table = 'external_macro' if o.kind=='QUOTE' else 'macro_events'
    event = stamp(o.event)
    key = '|'.join(('STEP03',provider,o.series,o.kind,o.period))
    fields = dict(provider=provider,series=o.series,kind=o.kind,value=o.value,unit=o.unit,
                  scheduled_at=stamp(o.scheduled) if o.scheduled else None)
    if table=='macro_events':
        fields['period']=o.period
    publication = stamp(o.published) if o.published else None
    old = w.latest(table,key)
    if old and old['first_published_at']==publication and (o.kind=='SCHEDULE' or old['event_time']==event) and all(same_observation_value(old[k],v) if k=='value' else old[k]==v for k,v in fields.items()):
        return False
    w.append(table,record_key=key,revision=old['revision']+1 if old else 1,raw_id=raw_id,
             event_time=event,first_published_at=publication,system_received_at=stamp(now),**fields)
    return True


class Collector:
    def __init__(self,db,transport,clock=crypto.utcnow,sleep=time.sleep,monotonic=time.monotonic):
        need(transport.mode in (crypto.REAL,crypto.MOCK),'INVALID_SOURCE_MODE')
        self.db,self.transport,self.clock,self.sleep,self.mono = db,transport,clock,sleep,monotonic
        self.next_at = float('-inf')

    def due(self,key,now):
        with self.db.read() as r:
            rows=r.execute("""SELECT system_received_at FROM macro_source_checks WHERE record_key=?
                             ORDER BY revision DESC LIMIT 1""",(key,))
        return not rows or (utc(now)-datetime.fromisoformat(rows[0][0])).total_seconds()>=FEEDS[key].min_poll

    def once(self,key):
        need(key in FEEDS,'SOURCE_NOT_ALLOWLISTED')
        feed = FEEDS[key]
        for attempt in range(1,3):
            self.sleep(max(0,self.next_at-self.mono()))
            started=utc(self.clock())
            release=None
            if key=='fomc_actual':
                dates=[datetime.fromisoformat(v) for (s,_),v in schedule_at(self.db,started,self.transport.mode).items()
                       if s=='FOMC' and v<=stamp(started)]
                if not dates or (today(started)-today(max(dates))).days>91:
                    return dict(feed=key,inserted=0,error='NO_ELIGIBLE_FOMC_SCHEDULE',raw_id=None)
                release=today(max(dates))
            host,path=target(key,started,release)
            self.next_at=self.mono()+1
            try:
                response=self.transport.get(key,started,release)
            except (OSError,http.client.HTTPException) as exc:
                response=Response(None,error=type(exc).__name__)
            received=utc(self.clock())
            error=response.error
            rows=()
            try:
                need(received>=started,'CLOCK_REGRESSION')
                need(error is None,error)
                need(response.status==200,'HTTP_STATUS')
                need(len(response.body)<=CAP,'BODY_LIMIT')
                if self.transport.mode==crypto.REAL:
                    remote=parsedate_to_datetime(response.date_header)
                    need(abs((utc(remote)-received).total_seconds())<=120,'HTTP_DATE_CLOCK')
                schedules=schedule_at(self.db,received,self.transport.mode) if key.endswith('_actual') else {}
                rows=parse(key,response.body,received,schedules,release)
            except (ValueError,TypeError,KeyError,IndexError,ET.ParseError,AttributeError,OverflowError,ArithmeticError) as exc:
                error=error or (str(exc) if type(exc) is ValueError else type(exc).__name__)
            with self.db.submit() as w:
                all_seen=w.source_types(feed.provider)
                need(all(t==self.transport.mode for t in all_seen),'ISOLATE_SOURCE_MODE')
                rid=w.raw(receipt_key=uuid.uuid4().hex,source=feed.provider,source_type=self.transport.mode,
                          request=dict(host=host,path=path,method='GET',start=stamp(started),feed=key,
                                       attempt=attempt,http_date=response.date_header,error=error,
                                       approval_record=getattr(self.transport,'approval',None)),
                          http_status=response.status,system_received_at=stamp(received),
                          sha256=bus.digest(response.body),body=response.body)
            # Raw bytes survive normalization or commit failure.
            try:
                with self.db.submit() as w:
                    count=sum(append_observation(w,rid,feed.provider,o,received) for o in rows) if not error else 0
                    self._check(w,rid,key,received,'ERROR' if error else 'OK')
            except (ValueError,sqlite3.IntegrityError) as exc:
                error=f'NORMALIZATION_TRANSACTION:{exc}'
                with self.db.submit() as w:
                    self._check(w,rid,key,received,'ERROR')
                count=0
            if error is None or attempt==2 or not (response.status is None or response.status==429 or
                                                    500<=response.status<=599):
                return dict(feed=key,inserted=count,error=error,raw_id=rid)
            self.sleep(5)

    def _check(self,w,rid,key,received,result):
        old=w.latest('macro_source_checks',key)
        if old and old['system_received_at']>stamp(received):
            return  # keep raw receipt; never move source state back in time
        last=stamp(received) if result=='OK' else old['last_success_at'] if old else None
        w.append('macro_source_checks',record_key=key,revision=old['revision']+1 if old else 1,raw_id=rid,
                 event_time=stamp(received),first_published_at=None,system_received_at=stamp(received),
                 provider=FEEDS[key].provider,feed=key,result=result,last_success_at=last)


def availability(now, venue, check, last_observation, observation_ttl, transport_ttl):
    market=session(now,venue)
    if check is None:
        return market,'UNAVAILABLE'
    transport_age=(utc(now)-datetime.fromisoformat(check['system_received_at'])).total_seconds()
    if check['result']=='ERROR' or (market!='CLOSED' and transport_age>transport_ttl):
        return market,'BLIND'
    if check['result']!='OK':
        return market,'UNAVAILABLE'
    if market!='CLOSED' and observation_ttl:
        if not last_observation:
            return market,'UNAVAILABLE'
        age=(utc(now)-datetime.fromisoformat(last_observation)).total_seconds()
        if age>observation_ttl:
            return market,'STALE'
    return market,market if market in ('OPEN','CLOSED') else 'UNKNOWN'


def status(db, now):
    with db.read() as r:
        checks = {row['feed']:row for row in bus.as_of(r,'macro_source_checks',stamp(now))}
        quotes = list(bus.as_of(r,'external_macro',stamp(now)))
        events = list(bus.as_of(r,'macro_events',stamp(now)))
    out={}
    for key,feed in FEEDS.items():
        check=checks.get(key)
        for series in feed.series:
            kinds=('ACTUAL',) if key.endswith('_actual') else ('SCHEDULE',) if key.endswith('_calendar') else ('QUOTE',)
            values=[row['event_time'] for row in (*quotes,*events) if row['series']==series
                    and row['provider']==feed.provider and row['kind'] in kinds]
            last=max(values,default=None)
            market,state=availability(now,MARKETS.get(series),check,last,feed.observation_ttl,feed.transport_ttl)
            out[f'{key}:{series}']=dict(market=market,state=state,last_observation_at=last,
                                      checked_at=check['system_received_at'] if check else None,
                                      source_type=check['source_type'] if check else None)
    for series,reason in PROVIDERS_UNAVAILABLE.items():
        out[series]=dict(market=session(now,MARKETS.get(series)),state='UNAVAILABLE',reason=reason)
    return out


def surprise(db, series, period, asof, *, actual_provider, consensus_provider):
    """Only first-release evidence and pre-release consensus; never use revised actuals."""
    at=stamp(asof)
    with db.read() as r:
        rows=r.execute('''SELECT * FROM macro_events WHERE series=? AND system_received_at<=?
                         ORDER BY system_received_at,revision''',(series,at))
    def unavailable(reason):
        return dict(state='UNAVAILABLE',reason=reason)
    actuals={}
    for row in rows:
        if row['kind']=='ACTUAL' and row['provider']==actual_provider:
            actuals.setdefault(row['period'],row)
    current=actuals.get(period)
    if not current or not current['first_published_at']:
        return unavailable('NO_VERIFIED_FIRST_RELEASE')
    def error(a):
        if a['first_published_at'] is None:
            return None
        applicable=[c for c in rows if c['kind']=='EXPECTED' and c['provider']==consensus_provider
                    and c['period']==a['period'] and c['unit']==a['unit']
                    and c['source_type']==a['source_type'] and c['scheduled_at']==a['scheduled_at']
                    and c['system_received_at']<a['first_published_at']]
        if not applicable:
            return None
        return Decimal(a['value'])-Decimal(applicable[-1]['value'])
    err=error(current)
    if err is None:
        return unavailable('NO_PRE_RELEASE_CONSENSUS')
    hist=[error(a) for p,a in actuals.items() if p<period
          and a['source_type']==current['source_type'] and a['unit']==current['unit']
          and a['system_received_at']<current['first_published_at']]
    hist=[x for x in hist if x is not None]
    if len(hist)<12:
        return unavailable('INSUFFICIENT_HISTORICAL_ERRORS')
    with localcontext() as ctx:
        ctx.prec=28
        mean=sum(hist)/len(hist)
        sigma=(sum((x-mean)**2 for x in hist)/(len(hist)-1)).sqrt()
        if not sigma:
            return unavailable('ZERO_HISTORICAL_SIGMA')
        return dict(state='AVAILABLE_RESEARCH',surprise_z=str(err/sigma),sample_size=len(hist),
                    source_type=current['source_type'],pit_valid=0)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('run','status'))
    p.add_argument('--db',type=Path,required=True)
    p.add_argument('--approval-record')
    p.add_argument('--feeds',nargs='+',choices=tuple(FEEDS))
    p.add_argument('--cycles',type=int,default=1)
    a=p.parse_args()
    try:
        db=bus.Bus(a.db)
        if a.action=='status':
            print(json.dumps(dict(sources=status(db,crypto.utcnow()),**crypto.SAFETY),sort_keys=True))
            return 0
        need(a.feeds and len(a.feeds)==len(set(a.feeds)) and 1<=a.cycles<=100,'BOUNDED_RUN_SCOPE')
        t=PublicTransport(a.approval_record)
        db.initialize()
        c=Collector(db,t)
        selected=sorted(a.feeds,key=lambda k:k.endswith('_actual'))
        failed=False
        for n in range(a.cycles):
            if n:
                time.sleep(900)
            for key in selected:
                if not c.due(key,crypto.utcnow()):
                    print(json.dumps(dict(feed=key,status="NOT_DUE")),flush=True)
                    continue
                result=c.once(key)
                print(json.dumps(result),flush=True)
                failed |= result['error'] is not None
        return 1 if failed else 0
    except KeyboardInterrupt:
        return 130
    except (ValueError,sqlite3.Error,OSError) as exc:
        print(str(exc),file=sys.stderr)
        return 2


if __name__=='__main__':
    sys.exit(main())

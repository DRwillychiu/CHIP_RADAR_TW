"""
Module: futures.py - the futures exchange's daily tables for the website (外資期貨、散戶小台、P/C 比、大額交易人、臺指期行情)

2026-12-26: read from the exchange's official OpenAPI. Its own site (www.taifex.com.tw/cht/3/*) answers programs with a Cloudflare
challenge page (HTTP 403) since 12/25, the GitHub runner included. The version before this one then went on with 0 for every number,
and three evening runs wrote those zeros over the good 12/24. The same had happened on 9/17.

  - same numbers: 12/24 equals what had been stored from the site that evening (tests/test_v39811_futures_openapi.py)
  - a day's tables are out from about 06:36 the NEXT morning (asked every 10-20 minutes 12/04-12/18), and there is one day only: the
    evening crawl finds the day before. crawler.fill_futures puts that day into its stored file, whichever run comes first
  - no number is made up: a table that was refused, is not data or is of another day gives nothing - never 0, never an estimate
  - one request a table, GAP seconds apart, none after a refusal; a challenge page is a refusal and is never worked around
  - not in the OpenAPI: the night session by investor (夜盤三大法人) and the calendar spreads
"""
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests

TW_TZ = timezone(timedelta(hours=8))
OPENAPI = 'https://openapi.taifex.com.tw/v1/'
HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; daily-data/1.0)', 'Accept': 'application/json'}
GAP = 6                                             # seconds between two requests

FUTURES = 'MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate'
OPTIONS = 'MarketDataOfMajorInstitutionalTradersDetailsOfCallsAndPutsBytheDate'
LARGE, DAILY, PCR = 'OpenInterestOfLargeTradersFutures', 'DailyMarketReportFut', 'PutCallRatio'
NAMES = {'TXF': '臺股期貨', 'MXF': '小型臺指期貨', 'TMF': '微型臺指期貨', 'TXO': '臺指選擇權'}
WHO = {'自營商': 'dealer', '投信': 'trust', '外資及陸資': 'foreign', '外資': 'foreign'}
ALL, WEEKS = '999999', '666666'                     # all months together, the weekly ones: the site's codes, as in the stored days
CODES = {'999912': ALL}                             # the OpenAPI's own code for all months

_run = {'tables': {}, 'stop': '', 'last': None}     # this process: a table is asked for once


def _table(name: str) -> List[Dict[str, str]]:
    """a table as the source holds it now; [] when it was refused or is not data (nothing more is asked in this run then)"""
    if name in _run['tables'] or _run['stop']:
        return _run['tables'].get(name, [])
    if _run['last'] is not None:
        time.sleep(max(0.0, GAP - (time.monotonic() - _run['last'])))
    rows, why = None, ''
    try:
        r = requests.get(OPENAPI + name, headers=HEADERS, timeout=60)
        rows = r.json() if r.status_code == 200 else None
        if not isinstance(rows, list):
            why = f"HTTP {r.status_code}" + ("（驗證頁）" if r.headers.get('cf-mitigated') else "")
    except (requests.RequestException, ValueError) as x:
        why = type(x).__name__
    _run['last'] = time.monotonic()
    if why:
        _run['stop'] = why
        print(f"    ⚠️ 期交所 OpenAPI {name}：{why}，這一輪不再問")
        return []
    _run['tables'][name] = rows
    return rows


def _rows(name: str, trade_date: str) -> List[Dict[str, str]]:
    return [{k: str('' if v is None else v).strip() for k, v in r.items()} for r in _table(name) if r.get('Date') == trade_date]


def _num(x: str):
    """'1,234' -> 1234, '2.52%' -> 2.52, a missing value ('', '-', 'NULL') -> None"""
    s = x.replace(',', '').rstrip('%')
    if s in ('', '-', 'NULL'):
        return None
    v = float(s)
    return int(v) if v == int(v) else v


def _date_fmt(yyyymmdd: str) -> str:
    return f"{yyyymmdd[:4]}/{yyyymmdd[4:6]}/{yyyymmdd[6:8]}"


def day_held() -> str:
    """the day the source holds now, YYYYMMDD; '' when it was refused"""
    return max((r.get('Date') or '' for r in _table(FUTURES)), default='')


def _positions(r: Dict[str, str]) -> Dict[str, Any]:
    return {'long_trade': _num(r['TradingVolume(Long)']), 'short_trade': _num(r['TradingVolume(Short)']), 'net_trade': _num(r['TradingVolume(Net)']),
            'long_oi': _num(r['OpenInterest(Long)']), 'short_oi': _num(r['OpenInterest(Short)']), 'net_oi': _num(r['OpenInterest(Net)'])}


def fetch_institutional_futures(trade_date: str, commodity: str = 'TXF') -> Dict[str, Any]:
    """三大法人 期貨 (TXF 大台、MXF 小台、TMF 微台) -> {commodity, date, raw_rows, dealer, trust, foreign}; {} unless all three are there"""
    who = {WHO[r['Item']]: {**_positions(r), 'net_oi_amt_kilo': _num(r['ContractValueofOpenInterest(Net)(Thousands)'])}
           for r in _rows(FUTURES, trade_date) if r['ContractCode'] == NAMES[commodity] and r['Item'] in WHO}
    if len(who) < 3 or any(v is None for w in who.values() for v in w.values()):
        return {}
    return {'commodity': commodity, 'date': _date_fmt(trade_date), 'raw_rows': len(who), **who}


def fetch_institutional_options(trade_date: str, commodity: str = 'TXO') -> Dict[str, Any]:
    """三大法人 選擇權買賣權分計 -> {commodity, date, call: {dealer, trust, foreign}, put: {...}}; {} unless all six are there"""
    out = {'call': {}, 'put': {}}
    for r in _rows(OPTIONS, trade_date):
        side = {'CALL': 'call', '買權': 'call', 'PUT': 'put', '賣權': 'put'}.get(r['CallPut'].upper())
        if side and r['ContractCode'] == NAMES[commodity] and r['Item'] in WHO:
            out[side][WHO[r['Item']]] = _positions(r)
    if any(len(x) < 3 or any(v is None for w in x.values() for v in w.values()) for x in out.values()):
        return {}
    return {'commodity': commodity, 'date': _date_fmt(trade_date), **out}


def fetch_top_traders_futures(trade_date: str, contract: str = 'TX') -> Dict[str, Any]:
    """大額交易人 期貨 -> {commodity, date, by_month, nearest_month (all months together), nearest_month_label, current_month, ...}.
    type 0 = the whole market, 1 = 特定法人"""
    months: Dict[str, Dict[str, Any]] = {}
    for r in _rows(LARGE, trade_date):
        kind = {'0': 'all', '1': 'institutional'}.get(r['TypeOfTraders'])
        if r['Contract'] != contract or not kind:
            continue
        m = months.setdefault(CODES.get(r['SettlementMonth'], r['SettlementMonth']), {})
        m.update({f'top5_long_{kind}': _num(r['Top5Buy']), f'top5_short_{kind}': _num(r['Top5Sell']),
                  f'top10_long_{kind}': _num(r['Top10Buy']), f'top10_short_{kind}': _num(r['Top10Sell'])})
        if kind == 'all':
            m['total_oi'] = _num(r['OIOfMarket'])
    if not (months.get(ALL) or {}).get('total_oi'):
        return {}
    out = {'commodity': contract, 'date': _date_fmt(trade_date), 'by_month': months, 'nearest_month': months[ALL], 'nearest_month_label': '全部月份'}
    own = sorted(m for m in months if m not in (ALL, WEEKS))
    if own:
        out.update({'current_month': months[own[0]], 'current_month_label': own[0]})
    return out


def fetch_futures_market_data(trade_date: str) -> Optional[Dict[str, Any]]:
    """臺指期每日行情 (TX, each month, 一般 and 盤後) -> {date, months, summary}; None without rows of that day"""
    months = [{'month': r['ContractMonth(Week)'], 'session': r['TradingSession'], 'open': _num(r['Open']), 'high': _num(r['High']), 'low': _num(r['Low']),
               'close': _num(r['Last']), 'change': _num(r['Change']), 'change_pct': _num(r['%']), 'volume': _num(r['Volume']),
               'settlement': _num(r['SettlementPrice']), 'open_interest': _num(r['OpenInterest']),
               'historical_high': _num(r['HistoricalHigh']), 'historical_low': _num(r['HistoricalLow'])}
              for r in _rows(DAILY, trade_date) if r['Contract'] == 'TX' and '/' not in r['ContractMonth(Week)']]
    day, night = (sorted((m for m in months if m['session'] == s), key=lambda m: m['month']) for s in ('一般', '盤後'))
    if not day:
        return None
    near = day[0]
    s = {'near_month': near['month'], 'near_close': near['close'], 'near_change': near['change'], 'near_change_pct': near['change_pct'],
         'near_volume': near['volume'], 'near_open': near['open'], 'near_high': near['high'], 'near_low': near['low'],
         'near_settlement': near['settlement'], 'near_oi': near['open_interest']}
    if len(day) > 1:
        s.update({'next_month': day[1]['month'], 'next_close': day[1]['close']})
        if near['close'] is not None and day[1]['close'] is not None:
            s['spread_near_next'] = day[1]['close'] - near['close']
    if night:
        s.update({'after_hours_near_month': night[0]['month'], 'after_hours_near_close': night[0]['close'],
                  'after_hours_near_change': night[0]['change'], 'after_hours_near_change_pct': night[0]['change_pct']})
    return {'date': _date_fmt(trade_date), 'months': months, 'summary': s}


def fetch_official_pcr(trade_date: str) -> Optional[Dict[str, Any]]:
    """官方買賣權比 -> {pcr_oi 0.5995, pcr_volume, put_oi, call_oi, put_volume, call_volume, date}; None without that day"""
    for r in _rows(PCR, trade_date):
        v = {k: _num(r[c]) for k, c in (('put_volume', 'PutVolume'), ('call_volume', 'CallVolume'), ('volume', 'PutCallVolumeRatio%'),
                                        ('put_oi', 'PutOI'), ('call_oi', 'CallOI'), ('oi', 'PutCallOIRatio%'))}
        if None not in v.values():
            return {'pcr_oi': round(v['oi'] / 100, 4), 'pcr_volume': round(v['volume'] / 100, 4), 'put_oi': v['put_oi'], 'call_oi': v['call_oi'],
                    'put_volume': v['put_volume'], 'call_volume': v['call_volume'], 'date': _date_fmt(trade_date)}
    return None


def fetch_all_futures_data(trade_date: str) -> Dict[str, Any]:
    """everything of one day for the crawl -> {date, crawled_at, futures, options, top_traders, market_data, summary}, or {} when the
    source does not hold that day (complete) or refused. {} means "no futures data" to every reader of the stored day."""
    futures = {c: fetch_institutional_futures(trade_date, c) for c in ('TXF', 'MXF', 'TMF')}
    if not all(futures.values()):
        held = day_held()
        print(f"  ℹ️ 期交所 OpenAPI 沒有 {trade_date}" + (f"（目前是 {held}，前一個交易日的資料隔天早上才有）" if held else "") + "，這一天先留空")
        return {}
    options, large = fetch_institutional_options(trade_date), fetch_top_traders_futures(trade_date)
    if not options or not large:
        print(f"  ⚠️ 期交所 OpenAPI {trade_date} 的{'選擇權三大法人' if not options else '大額交易人'}不完整，這一天先留空")
        return {}
    pcr, market = fetch_official_pcr(trade_date), fetch_futures_market_data(trade_date)

    net = lambda c, who: futures[c][who]['net_oi']
    call, put, top = options['call']['foreign']['net_oi'], options['put']['foreign']['net_oi'], large['nearest_month']
    total = top['total_oi']
    summary = {
        'foreign_txf_net_oi': net('TXF', 'foreign'), 'foreign_mxf_net_oi': net('MXF', 'foreign'),
        'foreign_equivalent_net_oi': net('TXF', 'foreign') + net('MXF', 'foreign') // 4,          # 小台 4 口 = 大台 1 口
        'retail_mxf_net_oi': -(net('MXF', 'dealer') + net('MXF', 'trust') + net('MXF', 'foreign')),    # 散戶小台 = 三大法人的反向
        'pc_ratio_oi': pcr and pcr['pcr_oi'], 'pcr_source': 'TAIFEX 官方' if pcr else None,
        'foreign_call_net_oi': call, 'foreign_put_net_oi': put, 'foreign_option_sentiment': call - put,
        'top_traders_month': large['nearest_month_label'],
        'top10_long_ratio': round(top['top10_long_all'] / total, 3), 'top10_short_ratio': round(top['top10_short_all'] / total, 3),
        'top10_net_oi': top['top10_long_all'] - top['top10_short_all'], 'top10_long': top['top10_long_all'], 'top10_short': top['top10_short_all'],
        'market_total_oi': total,
    }
    if pcr:
        summary.update({'pc_ratio_volume': pcr['pcr_volume'], 'put_oi_total': pcr['put_oi'], 'call_oi_total': pcr['call_oi']})
    out = {'date': _date_fmt(trade_date), 'crawled_at': datetime.now(TW_TZ).isoformat(), 'futures': futures, 'options': {'TXO': options},
           'top_traders': {'TX': large}, 'summary': summary}
    if market:
        m = market['summary']
        out['market_data'] = market
        summary.update({'near_month_close': m['near_close'], 'near_month_change': m['near_change'], 'near_month_change_pct': m['near_change_pct'],
                        'near_month_volume': m['near_volume'], 'near_month_settlement': m['near_settlement'], 'spread_near_next': m.get('spread_near_next'),
                        'after_hours_near_close': m.get('after_hours_near_close'), 'after_hours_near_change_pct': m.get('after_hours_near_change_pct')})
    return out

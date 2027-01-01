# -*- coding: utf-8 -*-
"""v3.73.0 個股分點買賣超榜 (stock → branches) — 富邦 DJ 當日資料源

動機 (2026-08-04 事故):
  v3.72.x 用 histock 判定「該股全市場買超#1」, 但實測 histock 在 21:39 TW
  仍是 T-1 資料 → 我們 21:17/22:37/23:47 三個排程全部拿到過期資料
  → 時效 guard 正確擋掉 → 但結果是「永遠不會有 highlight」.

解法:
  富邦 DJ zco.djhtm (個股分點進出) 21:17 就有**當日**資料, 且用跟我們
  crawler 相同的分點代號系統 (branches.py 的 9A9S/9227/8888 等).
  → 改用富邦當 primary, histock 降為 fallback.

Endpoint:
  https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco.djhtm?a={stock_code}

HTML 結構 (每 <TR> 10 個 <TD>):
  [0] 買超券商 <a href="...&b={bno}&BHID={parent}">名稱</a>
  [1] 買進(張) [2] 賣出(張) [3] 買超(張) [4] 佔成交比重
  [5] 賣超券商 <a ...>  [6] 買進 [7] 賣出 [8] 賣超 [9] 佔比

  買超側已按「買超張數」desc 排序 → rows[0] = 該股當日買超 #1.

⚠️ 注意: b= 是分點代號 (我們要的), BHID= 是母券商代號.
   e.g. 國泰-敦南 b=8888 BHID=8880 (8880 = 國泰證券總公司)
"""
from __future__ import annotations

import importlib
import re
import sys
import time
import random
from typing import Any, Dict, List, Optional

import requests

from src.core.fubon_pacing import FUBON_MIN_GAP_S, note_request
from src.core.fubon_codec import decode_fubon
from src.core.dj_sites import answer_code  # noqa: E402

FUBON_STOCK_URL = "https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco.djhtm?a={code}"
FUBON_HOME = "https://fubon-ebrokerdj.fbs.com.tw/"

UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
]

# one session per site (Fubon: with its cookie)
_SESSION: Dict[str, requests.Session] = {}
MIRROR_GAP_S = 3.0                                  # project rule: MoneyDJ / mirror >= 3 s
_LOST: Dict[str, int] = {}                          # site -> stocks in a row it did not serve (time-outs, 5xx)
LOST_MAX = 2


def _crawl():
    """the main crawl's module: ONE list of sites (HOSTS) and one record of who refused tonight (REFUSED). crawler.py loads it by its short name"""
    return sys.modules.get("crawler_fetch") or importlib.import_module("src.pipelines.crawler_fetch")


def _get_session(host: str) -> requests.Session:
    if host not in _SESSION:
        s = requests.Session()
        s.headers.update({
            "User-Agent": random.choice(UA_POOL),
            "Referer": f"https://{host}/",
            "Accept-Language": "zh-TW,zh;q=0.9",
        })
        _SESSION[host] = s
        if FUBON_HOME == f"https://{host}/":
            try:
                note_request()
                r = s.get(FUBON_HOME, timeout=10)   # 拿 cookie
                if 400 <= answer_code(r) < 500:
                    _crawl().REFUSED.add(host)
            except Exception:
                pass
    return _SESSION[host]


def reset_session() -> None:
    """測試/重試用: 丟掉現有 session 換新 UA."""
    _SESSION.clear()
    _LOST.clear()


_ROW_RE = re.compile(r"<TR>\s*(<TD class=\"t4t1\".*?)</tr>", re.S | re.I)
_TD_RE = re.compile(r"<TD[^>]*>(.*?)</TD>", re.S | re.I)
# v3.80.30: lettered branch codes are written as UTF-16BE hex in the link
# (16 chars, e.g. 永豐金-匯立); {3,6} silently dropped those rows (2330 on
# 2026-10-07: 15 rows on the page, 13 / 12 parsed).
_BNO_RE = re.compile(r"[?&]b=([0-9A-Za-z]{3,})[&\"]", re.I)


def _decode_bno(raw: str) -> str:
    """'0036003000310064' -> '601d' (the code as branches.py writes it)."""
    if len(raw) >= 8 and len(raw) % 4 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", raw):
        try:
            s = bytes.fromhex(raw).decode("utf-16-be")
            if s.isalnum():
                return s
        except ValueError:
            pass
    return raw
_TAG_RE = re.compile(r"<[^>]+>")
_DATE_RE = re.compile(r"(\d{4}/\d{2}/\d{2})")


def _clean(html: str) -> str:
    return _TAG_RE.sub("", html).replace("&nbsp;", "").strip()


def _to_int(s: str) -> int:
    s = _clean(s).replace(",", "")
    if not s or s in ("-", "--"):
        return 0
    try:
        return int(float(s))
    except ValueError:
        return 0


def parse_fubon_stock_page(html: str, stock_code: str = "") -> Optional[Dict[str, Any]]:
    """解析富邦 zco.djhtm HTML.

    Returns:
      {
        'stock_code': '2330',
        'date': '2026/08/04',              # 頁面標示的資料日
        'buys':  [{'bno','name','buy_lot','sell_lot','net','pct'}, ...],  # 買超 desc
        'sells': [{...}, ...],                                            # 賣超 desc
      }
      或 None (解析失敗)
    """
    if not html:
        return None

    dates = _DATE_RE.findall(html)
    trade_date = dates[0] if dates else ""

    buys: List[Dict[str, Any]] = []
    sells: List[Dict[str, Any]] = []

    for row_html in _ROW_RE.findall(html):
        tds = _TD_RE.findall(row_html)
        if len(tds) < 10:
            continue
        # v3.73.0: bno 從各自的 <TD> 內抽 (不能用整 row findall 再取 index —
        # 買賣側筆數不對稱時, 若買超側為空會把賣超側 bno 誤配給買超側)
        _bm = _BNO_RE.search(tds[0])
        buy_bno = _decode_bno(_bm.group(1)) if _bm else ""
        _sm = _BNO_RE.search(tds[5])
        sell_bno = _decode_bno(_sm.group(1)) if _sm else ""

        buy_name = _clean(tds[0])
        if buy_name and buy_bno:
            buys.append({
                "bno": buy_bno,
                "name": buy_name,
                "buy_lot": _to_int(tds[1]),
                "sell_lot": _to_int(tds[2]),
                "net": _to_int(tds[3]),          # 買超張數 (正)
                "pct": _clean(tds[4]),
            })

        sell_name = _clean(tds[5])
        if sell_name and sell_bno:
            sells.append({
                "bno": sell_bno,
                "name": sell_name,
                "buy_lot": _to_int(tds[6]),
                "sell_lot": _to_int(tds[7]),
                "net": -_to_int(tds[8]),         # 賣超張數 → 存負值統一語意
                "pct": _clean(tds[9]),
            })

    if not buys and not sells:
        return None

    return {
        "stock_code": stock_code,
        "date": trade_date,
        "buys": buys,
        "sells": sells,
        "source": "fubon",
    }


def fetch_stock_branch_ranking(stock_code: str, timeout: int = 15,
                                max_retries: int = 2,
                                delay_range: tuple = (FUBON_MIN_GAP_S, 3.0)) -> Optional[Dict[str, Any]]:
    """抓單一個股的分點買賣超榜 (當日).

    Args:
      stock_code: 股票代號 e.g. '2330'
      timeout: 單次 request timeout 秒
      max_retries: 重試次數
      delay_range: 每次 request 前隨機延遲 (禮貌爬取, 跟 crawler 同標準)

    Returns: parse_fubon_stock_page 的 dict, 或 None
    """
    # 2026-12-30: Fubon refused all evening (HTTP 410), this step knew no other site and the yellow marks were gone. Now it walks the
    # crawl's own list; a 4xx answer drops the site for the whole run and is never asked again.
    crawl = _crawl()
    for host in crawl.HOSTS:
        if host in crawl.REFUSED or _LOST.get(host, 0) >= LOST_MAX:
            continue
        s, fubon = _get_session(host), FUBON_HOME == f"https://{host}/"
        low = FUBON_MIN_GAP_S if fubon else MIRROR_GAP_S
        for attempt in range(max_retries):
            if host in crawl.REFUSED:
                break
            try:
                if delay_range:
                    time.sleep(random.uniform(max(low, delay_range[0]), max(low, delay_range[1])))
                if fubon:
                    note_request()                  # v3.85.6: measured gap
                r = s.get(f"https://{host}/z/zc/zco/zco.djhtm?a={stock_code}", timeout=timeout)
            except Exception:
                r = None
            if r is not None and answer_code(r) == 200:
                _LOST[host] = 0
                # v3.85.8: cp950 always; apparent_encoding guessed per page
                parsed = parse_fubon_stock_page(decode_fubon(r.content), stock_code)
                if parsed:
                    parsed["host"] = host
                return parsed                       # 200 但 parse 不出 → 可能個股冷門無資料, 不重試
            if r is not None and 400 <= answer_code(r) < 500:
                crawl.REFUSED.add(host)
                print(f"\n::warning::{host} answered HTTP {answer_code(r)}: dropped for this run")
            elif attempt < max_retries - 1:
                time.sleep(3)
        else:
            _LOST[host] = _LOST.get(host, 0) + 1
    return None


def get_top_net_buyer(stock_code: str, trade_date: Optional[str] = None,
                      **kwargs) -> Optional[str]:
    """便利函式: 回傳該股當日買超 #1 的分點代號 (bno).

    Args:
      stock_code: 股票代號
      trade_date: YYYYMMDD, 若給則做時效 guard (頁面日期需相符)

    Returns: bno e.g. '9A9S' / None (抓不到、日期不符、或 net<=0)
    """
    data = fetch_stock_branch_ranking(stock_code, **kwargs)
    if not data or not data.get("buys"):
        return None
    if trade_date:
        page_date = (data.get("date") or "").replace("/", "")
        if page_date and page_date != trade_date:
            return None
    top = data["buys"][0]
    if int(top.get("net", 0) or 0) <= 0:
        return None
    return top.get("bno")

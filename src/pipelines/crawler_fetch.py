"""
crawler_fetch.py — 抓取層 (v3.35.0 B1 從 crawler.py 拆出)

TWSE 分點「金額 (c=B) + 張數 (c=E)」雙模式爬取 + merge_rows 合併。
fetch_branch_combined 是 main() 抓 81 分點的唯一入口。

trade_style 判定 (daytrade/partial/overnight) 在 merge_rows 內 —
這是 master_profile 15 標籤體系的最底層資料來源。
"""
import re
import time
import random
import threading
from concurrent.futures import ThreadPoolExecutor

import requests

from src.core.fubon_pacing import FUBON_MIN_GAP_S, FUBON_MAX_GAP_S, note_request
from src.core.fubon_codec import decode_fubon
from src.core.dj_sites import answer_code  # noqa: E402

# ========== 爬蟲參數 ==========

TOP_N = 30                # 每個分點保留的買/賣超前 N 檔
# v3.80.28 (owner 2026-10-08): proven floor = the source audit's 1.1 s gap
# (~100 Fubon pages a round, 4-5 rounds a night, 0 failures) + 0.5 s margin
# the owner required -> never below 1.6 s. Was 2-4 s between branches and
# 1.5-2.5 s between a branch's two pages.
# v3.85.6: the values live in src/core/fubon_pacing.py (one source for every Fubon caller)
DELAY_MIN = FUBON_MIN_GAP_S   # 請求間隔最小秒 (絕不低於此值)
DELAY_MAX = FUBON_MAX_GAP_S   # 請求間隔最大秒
SLOW_FACTOR_MAX = 2.0     # 出錯後停頓加倍 (3.2-4.2 s, 不低於舊值), 整輪維持
COOL_DOWN_EVERY = 10      # 每 N 個分點後長休息
COOL_DOWN_SECONDS = 8

# v3.80.27: counters for the crawl timing annotation (phase_timer.py)
FETCH_STATS = {"requests": 0, "retries": 0, "net_s": 0.0, "sleep_s": 0.0, "slow_factor": 1.0}


def polite_gap():
    """Gap before the next Fubon request: DELAY_MIN..DELAY_MAX, times the slow factor."""
    return random.uniform(DELAY_MIN, DELAY_MAX) * FETCH_STATS["slow_factor"]


def slow_down():
    """v3.80.28: any failed page doubles the gap for the rest of the run."""
    FETCH_STATS["slow_factor"] = min(SLOW_FACTOR_MAX, FETCH_STATS["slow_factor"] * 2)


def pause(seconds):
    """time.sleep that is counted in FETCH_STATS['sleep_s']."""
    FETCH_STATS["sleep_s"] += seconds
    time.sleep(seconds)

URL_TPL = "https://fubon-ebrokerdj.fbs.com.tw/z/zg/zgb/zgb0.djhtm?a={code}&b={code}&c={mode}&d=1"
# v3.80.2: the page names the branch it actually served, e.g. ('9A9G','9A9G','frm').
# 2026-09-25: a plain 9A9g request was served as 9A9G -> used as an identity check.
IDENTITY_RE = re.compile(r"\('([0-9A-Za-z]+)','([0-9A-Za-z]+)','frm'\)")
HOME_URL = "https://fubon-ebrokerdj.fbs.com.tw/"
# 2026-12-16: Fubon timed out all evening while the MoneyDJ mirrors served the same
# zgb0 page (same layout, identity marker and data date). After FAILOVER_AFTER
# consecutive network/5xx failures the rest of the run moves to the next host.
HOSTS = ["fubon-ebrokerdj.fbs.com.tw", "5850web.moneydj.com", "concords.moneydj.com",
         "moneydj.emega.com.tw"]
FAILOVER_AFTER = 2
HOST_STATE = {"i": 0, "fails": 0, "total_fails": 0, "bad_pages": 0, "dead": False}
# a flapping host (fails 1 page in 3, never twice in a row) also moves on after this many failures
FAILOVER_TOTAL = 6
# 12/16 stress test: with every host down a run took ~5 h of timeouts (job limit 75 min, no
# output, no alarm). After DEAD_AFTER failed pages in a row the rest of the run fails fast.
DEAD_AFTER = 8


# 2026-12-16 parallel lanes: each worker thread is pinned to one host (_LANE.host); a pinned
# lane never moves the shared failover state, its failed pages go to the sequential retry pass.
_LANE = threading.local()
LANE_GIVE_UP = 3
# 12/16 23:0x live test: emega answered 403 to a lane -> lanes use these three only; emega stays
# a last-resort failover host. A 403/429 means "stop": that host is dropped for the rest of the run.
LANE_HOSTS = HOSTS[:3]
REFUSED = set()          # a lane whose host fails this many branches in a row hands the rest back


def current_host():
    return getattr(_LANE, "host", None) or HOSTS[HOST_STATE["i"]]


def _pinned():
    return getattr(_LANE, "host", None) is not None


def note_host_result(ok):
    """Count consecutive network/5xx failures; switch to the next host after FAILOVER_AFTER."""
    if _pinned():
        return False
    if ok:
        HOST_STATE["fails"] = 0
        return False
    HOST_STATE["fails"] += 1
    HOST_STATE["total_fails"] += 1
    if ((HOST_STATE["fails"] >= FAILOVER_AFTER or HOST_STATE["total_fails"] >= FAILOVER_TOTAL)
            and HOST_STATE["i"] < len(HOSTS) - 1):
        old = current_host()
        HOST_STATE["i"] += 1
        while HOSTS[HOST_STATE["i"]] in REFUSED and HOST_STATE["i"] < len(HOSTS) - 1:
            HOST_STATE["i"] += 1
        HOST_STATE["fails"] = 0
        HOST_STATE["total_fails"] = 0
        FETCH_STATS["host"] = current_host()
        return True
        print(f"\n::warning::branch pages: {old} failed {FAILOVER_AFTER} times in a row, "
              f"switching to {current_host()}")
    return False


def note_page_result(ok):
    """Circuit breaker: DEAD_AFTER failed pages in a row -> every later page fails at once."""
    if _pinned():
        return
    if ok:
        HOST_STATE["bad_pages"] = 0
        return
    HOST_STATE["bad_pages"] += 1
    if HOST_STATE["bad_pages"] >= DEAD_AFTER and not HOST_STATE["dead"]:
        HOST_STATE["dead"] = True
        FETCH_STATS["dead"] = True
        print(f"\n::error::branch pages: {DEAD_AFTER} pages in a row failed on every host "
              f"(last {current_host()}); the rest of this run is skipped")

UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
]

ROW_PATTERN = re.compile(
    r"<tr>\s*<td[^>]*id=\"oAddCheckbox\"[^>]*>\s*"
    r"(?:"
    r"<SCRIPT[^>]*>\s*<!--\s*GenLink2stk\('(?:AS)?(?P<g_code>\w+)',\s*'(?P<g_name>[^']+)'\)"
    r"|"
    # v3.80.11: code from the link target. The link TEXT is code+name glued
    # together ("00961FT臺灣永續高息" for 00961 FT臺灣永續高息), so reading the
    # code off the text swallowed a name that starts with capital letters.
    r"<a[^>]*Link2Stk\('(?P<l_code>\w+)'\)[^>]*>(?P<l_text>[^<]+)</a>"
    r"|"
    r"<a[^>]*>(?P<a_code>[0-9A-Z]+)(?P<a_name>[^<]+)</a>"      # older pages, no Link2Stk
    r")"
    r".*?"
    r"<td[^>]*>(?P<v1>[\d,]+)</td>\s*"
    r"<td[^>]*>(?P<v2>[\d,]+)</td>\s*"
    r"<td[^>]*>(?P<v3>-?[\d,]+)</td>",
    re.DOTALL,
)



def parse_region(html):
    """解析買超或賣超表格區塊"""
    rows = []
    for m in ROW_PATTERN.finditer(html):
        if m.group('l_code'):
            code = m.group('l_code')
            text = m.group('l_text').strip()
            name = text[len(code):] if text.startswith(code) else text
        else:
            code = m.group('g_code') or m.group('a_code')
            name = m.group('g_name') or m.group('a_name') or ""
        name = name.strip()
        try:
            v1 = int(m.group('v1').replace(",", ""))
            v2 = int(m.group('v2').replace(",", ""))
            v3 = int(m.group('v3').replace(",", ""))
        except ValueError:
            continue
        rows.append({"code": code, "name": name, "v1": v1, "v2": v2, "v3": v3})
    return rows


def fubon_bno(branch_code):
    """v3.80.1: bno as Fubon's own broker list (zbrokerjs) writes it.

    Codes containing a letter are sent UTF-16BE hex encoded (9A9g ->
    0039004100390067). Fubon does not tell letter case apart for the plain
    form: 9A9g (永豐金-內湖) and 9A9G (永豐金-天母) collide, and which branch's
    page comes back depends on what was requested first. Measured 2026-09-25:
    plain 9A9g returned 天母's data; the hex form matched the date-pinned page
    for all 38 lettered codes in WATCHED_BRANCHES. Digit-only codes unchanged.
    """
    if any(ch.isalpha() for ch in branch_code):
        return ''.join(f'{ord(ch):04X}' for ch in branch_code)
    return branch_code


def fetch_branch_mode(branch_code, mode, max_retries=3, top_n=TOP_N):
    """爬取指定分點的指定模式 (mode='B' 金額, mode='E' 張數)
    top_n=None 保留整頁 (v3.80.1: 張數頁給 merge 查表用)"""
    sent = fubon_bno(branch_code)
    if HOST_STATE["dead"] and not _pinned():
        return {"date": None, "buys": [], "sells": [], "error": "skipped: every host failing (circuit breaker)"}
    r = _fetch_branch_mode(sent, branch_code, mode, max_retries, top_n)
    note_page_result(not r.get("error"))
    return r


def _fetch_branch_mode(sent, branch_code, mode, max_retries, top_n):
    last_err = None
    budget, attempt = max_retries, 0
    while attempt < budget:
        if attempt >= max_retries + len(HOSTS) * FAILOVER_AFTER:
            break
        if attempt:
            FETCH_STATS["retries"] += 1
            slow_down()
        host = current_host()
        while host in REFUSED and not _pinned() and HOST_STATE["i"] < len(HOSTS) - 1:
            HOST_STATE["i"] += 1
            host = current_host()
        if host in REFUSED:             # 2027-01-01: with every site refusing, the last one was asked three times for each branch
            last_err = last_err or f"{host} refused earlier in this run"
            break
        url = URL_TPL.format(code=sent, mode=mode).replace(HOSTS[0], host)
        try:
            s = requests.Session()
            s.headers.update({
                "User-Agent": random.choice(UA_POOL),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
                "Accept-Encoding": "gzip, deflate",
                "Referer": f"https://{host}/",
                "Connection": "keep-alive",
            })
            FETCH_STATS["requests"] += 1
            t_req = time.monotonic()
            if host == HOSTS[0]:
                note_request()      # v3.85.6 (Fubon only: the mirrors are other sites): measured gap -> data/fubon_pacing_log.json
            try:
                r = s.get(url, timeout=20)
            finally:
                FETCH_STATS["net_s"] += time.monotonic() - t_req
            # 2026-12-30: Fubon answered 410 (gone), not 403 / 429: asked again three times a page and never left. Every 4xx is a refusal
            if 400 <= answer_code(r) < 500:
                REFUSED.add(host)           # polite-fetch rule: a refusal is never retried
                print(f"\n::warning::{host} answered HTTP {answer_code(r)}: dropped for this run")
                last_err = f"HTTP {answer_code(r)} from {host}"
                if _pinned():
                    break
                note_host_result(False)
                note_host_result(False)     # two strikes at once: move on now
                attempt += 1
                continue
            if answer_code(r) != 200:
                last_err = f"HTTP {answer_code(r)}"
                if answer_code(r) >= 500 and note_host_result(False):
                    budget = max(budget + 1, attempt + 1 + FAILOVER_AFTER)             # a host switch earns this page one more try
                pause(3 + attempt * 3)
                attempt += 1
                continue
            html = decode_fubon(r.content)     # v3.85.8: cp950, not big5 (立碁 8111)
            if len(html) < 5000:
                last_err = f"頁面過小 ({len(html)}b)"
                if note_host_result(False):   # an empty page is a broken host, like a 5xx
                    budget = max(budget + 1, attempt + 1 + FAILOVER_AFTER)
                pause(5 + attempt * 3)
                attempt += 1
                continue
            note_host_result(True)
            
            # v3.80.2: 頁面自報的分點 != 我們要的 → 別的分點的資料, 寧可失敗也不收
            id_m = IDENTITY_RE.search(html)
            if id_m and id_m.group(2) != sent:
                last_err = f"identity mismatch: sent {sent}, page is {id_m.group(2)}"
                pause(3 + attempt * 3)
                attempt += 1
                continue
            identity = "verified" if id_m else "unverified"
            if not id_m:
                print(f"\n::warning::{branch_code} mode {mode}: page has no branch-id marker, identity unverified")

            date_m = re.search(r"資料日期：(\d{8})", html)
            date = date_m.group(1) if date_m else None
            
            buy_idx = html.find("買超</td>")
            sell_idx = html.find("賣超</td>")
            if buy_idx < 0 or sell_idx < 0:
                return {"date": date, "buys": [], "sells": [], "error": None, "identity": identity}
            
            buys = parse_region(html[buy_idx:sell_idx])[:top_n]
            sells = parse_region(html[sell_idx:])[:top_n]
            return {"date": date, "buys": buys, "sells": sells, "error": None, "identity": identity}
        except requests.RequestException as e:
            last_err = f"{host}: {e}"
            if note_host_result(False):
                budget = max(budget + 1, attempt + 1 + FAILOVER_AFTER)
            pause(3 + attempt * 3)
            attempt += 1
        except Exception as e:
            last_err = str(e)
            pause(3 + attempt * 3)
            attempt += 1
    return {"date": None, "buys": [], "sells": [], "error": last_err}


def fetch_branch_combined(branch_code):
    """
    爬取金額+張數雙模式，合併為完整資料
    回傳結構:
    {
        "date": "20260421",
        "buys": [{
            "code": "2454", "name": "聯發科",
            "buy_amt": 213521, "sell_amt": 51477, "net_amt": 162044,  # 仟元
            "buy_lot": 102, "sell_lot": 25, "net_lot": 77,             # 張
            "buy_avg": 2093.34, "sell_avg": 2059.08,                    # 元/股
            "pnl_intraday": -85.66                                       # 萬元 (當日沖銷)
        }, ...],
        "sells": [...],
        "error": None
    }
    """
    # 爬金額模式
    # v3.80.1: 整頁 (約 50 檔/邊) 當查表; 列的集合仍是前 TOP_N (見 merge_rows)
    amt_result = fetch_branch_mode(branch_code, "B", top_n=None)
    if amt_result["error"]:
        return {"date": None, "buys": [], "sells": [], "error": amt_result["error"]}
    
    pause(polite_gap())  # 兩次請求之間的小停頓 (v3.80.28: 1.6-2.1 s)
    
    # 爬張數模式 — v3.80.1: 保留整頁 (約 50 檔/邊). 原本也截在 TOP_N=30,
    # 張數榜第 31~50 名的股票真實張數被丟掉, 再被 crawler.py 用收盤價反推覆蓋
    # (實測 8562 南亞科 真 59 張 → 顯示 58). 整頁只拿來查張數, 列數不變.
    lot_result = fetch_branch_mode(branch_code, "E", top_n=None)
    if lot_result["error"]:
        # 張數爬失敗也可以繼續，只是沒有張數資料 (金額頁已驗證身分)
        print(f"\n::warning::{branch_code} lots page failed ({lot_result['error']}); lots will be estimated")
        lot_result = {"date": None, "buys": [], "sells": [], "error": None, "identity": "failed"}
    
    # 合併策略：聯集（不論在哪個排行）→ 最完整的當日交易紀錄
    # - 只在金額排行的 → 有 amt，lot 為 0（可能是高價股，張數少沒上榜）
    # - 只在張數排行的 → 有 lot，amt 為 0（可能是低價股，金額少沒上榜）
    # - 兩邊都有的 → amt + lot 都完整（可計算 FIFO 損益）
    def merge_rows(amt_rows, lot_rows):
        amt_map = {r["code"]: r for r in amt_rows}   # 整頁: 查金額用
        lot_map = {r["code"]: r for r in lot_rows}   # 整頁: 查張數用
        # 列的集合維持 v3.80.0 以前: 金額前 TOP_N ∪ 張數前 TOP_N
        all_codes = list({r["code"]: None for r in amt_rows[:TOP_N] + lot_rows[:TOP_N]}.keys())  # 保持順序（優先依金額排行）
        
        merged = []
        for code in all_codes:
            ar = amt_map.get(code)
            lr = lot_map.get(code)
            # 名稱以任一為主（一致的）
            name = (ar or lr)["name"]
            
            buy_amt = ar["v1"] if ar else 0
            sell_amt = ar["v2"] if ar else 0
            net_amt = ar["v3"] if ar else 0
            buy_lot = lr["v1"] if lr else 0
            sell_lot = lr["v2"] if lr else 0
            net_lot = lr["v3"] if lr else 0
            
            # 只有張數沒金額時，嘗試用 TWSE 當日成交補金額（未來可擴充）
            # 目前：只有張數沒金額 → 金額=0（暫時），資料標記為 lot_only
            has_amt = ar is not None
            has_lot = lr is not None
            
            # 均價（元/股）= 金額(仟元) / 張數（兩個都有才能算）
            buy_avg = round(buy_amt * 1.0 / buy_lot, 2) if buy_lot > 0 and buy_amt > 0 else 0.0
            sell_avg = round(sell_amt * 1.0 / sell_lot, 2) if sell_lot > 0 and sell_amt > 0 else 0.0
            
            # 當日沖銷損益（只有買均和賣均都有才能算）
            realized_lots = min(buy_lot, sell_lot)
            if realized_lots > 0 and buy_avg > 0 and sell_avg > 0:
                pnl_intraday = round((sell_avg - buy_avg) * realized_lots * 1000 / 10000, 2)
            else:
                pnl_intraday = 0.0
            
            # 交易風格判定 (per stock)
            #   daytrade_ratio = min(買張, 賣張) / max(買張, 賣張)
            #     > 0.7  → daytrade (當沖)
            #     0.3-0.7 → partial (部分當沖+留倉)
            #     < 0.3   → overnight (主要留倉/建倉)
            trade_style = "unknown"
            daytrade_ratio = 0.0
            overnight_lots = 0  # 今日留倉張數（淨買正值代表新留倉）
            overnight_cost_wan = 0.0  # 留倉成本（萬元）
            
            if buy_lot > 0 or sell_lot > 0:
                max_lot = max(buy_lot, sell_lot)
                min_lot = min(buy_lot, sell_lot)
                if max_lot > 0:
                    daytrade_ratio = round(min_lot / max_lot, 3)
                
                if daytrade_ratio >= 0.7:
                    trade_style = "daytrade"
                elif daytrade_ratio >= 0.3:
                    trade_style = "partial"
                else:
                    trade_style = "overnight"
                
                # 今日淨建倉
                if buy_lot > sell_lot:
                    overnight_lots = buy_lot - sell_lot
                    if buy_avg > 0:
                        overnight_cost_wan = round(overnight_lots * buy_avg * 1000 / 10000, 2)
            elif buy_amt > 0 or sell_amt > 0:
                # 只有金額沒有張數（高價股），用金額估算風格
                max_amt = max(buy_amt, sell_amt)
                min_amt = min(buy_amt, sell_amt)
                if max_amt > 0:
                    daytrade_ratio = round(min_amt / max_amt, 3)
                
                if daytrade_ratio >= 0.7:
                    trade_style = "daytrade"
                elif daytrade_ratio >= 0.3:
                    trade_style = "partial"
                else:
                    trade_style = "overnight"
            
            merged.append({
                "code": code, "name": name,
                "buy_amt": buy_amt, "sell_amt": sell_amt, "net_amt": net_amt,
                "buy_lot": buy_lot, "sell_lot": sell_lot, "net_lot": net_lot,
                "buy_avg": buy_avg, "sell_avg": sell_avg,
                "pnl_intraday": pnl_intraday,
                "data_complete": has_amt and has_lot,  # 兩邊都有才能 FIFO
                # v3.80.1: 該股有沒有出現在金額頁 / 張數頁. 有出現 = 數字是真的
                # (張數頁寫 0 = 真的不足 1 張, 例如零股), crawler.py 只對「沒出現」反推
                "amt_listed": has_amt, "lot_listed": has_lot,
                "trade_style": trade_style,
                "daytrade_ratio": daytrade_ratio,
                "overnight_lots": overnight_lots,
                "overnight_cost_wan": overnight_cost_wan,
            })
        return merged
    
    return {
        "date": amt_result["date"] or lot_result["date"],
        "identity": amt_result.get("identity"),   # v3.80.2: 金額頁身分 (verified / unverified)
        "buys": merge_rows(amt_result["buys"], lot_result["buys"]),
        "sells": merge_rows(amt_result["sells"], lot_result["sells"]),
        "error": None,
    }


def _lane(host, codes, out):
    """One host, its share of branches, one request at a time with the usual polite gaps."""
    _LANE.host = host
    bad = 0
    try:
        for j, code in enumerate(codes):
            if bad >= LANE_GIVE_UP or host in REFUSED:
                out[code] = {"date": None, "buys": [], "sells": [], "error": f"lane {host} gave up", "host": host}
                continue
            d = fetch_branch_combined(code)
            d["host"] = host
            out[code] = d
            bad = bad + 1 if d.get("error") else 0
            if j < len(codes) - 1:
                pause(COOL_DOWN_SECONDS if (j + 1) % COOL_DOWN_EVERY == 0 else polite_gap())
    finally:
        _LANE.host = None


def prefetch_parallel(codes, hosts=None):
    """Fetch every branch across the hosts at once (one lane per host, each lane as polite as
    the old single loop). Returns {code: data}; errors are left for the sequential retry pass."""
    hosts = list(hosts or LANE_HOSTS)
    out = {}
    lanes = [(h, codes[k::len(hosts)]) for k, h in enumerate(hosts)]
    with ThreadPoolExecutor(max_workers=len(hosts)) as ex:
        futs = [ex.submit(_lane, h, cs, out) for h, cs in lanes if cs]
        for f in futs:
            f.result()
    # 2026-12-30: Fubon refused, its 38 branches went to the sequential retry pass one by one (347 s in every round) while the other two
    # sites had nothing left to do. What a lane could not fetch is shared out once more between the sites that still answer.
    left = [c for c in codes if out[c].get("error")]
    gave_up = {out[c]["host"] for c in left if "gave up" in str(out[c]["error"])}
    good = [h for h in hosts if h not in REFUSED and h not in gave_up]
    if left and good:
        print(f"  parallel lanes: {len(left)} branches handed over to {len(good)} other site(s)")
        with ThreadPoolExecutor(max_workers=len(good)) as ex:
            for f in [ex.submit(_lane, h, left[k::len(good)], out) for k, h in enumerate(good) if left[k::len(good)]]:
                f.result()
    by_host = {}
    for d in out.values():
        k = (d.get("host"), "ok" if not d.get("error") else "fail")
        by_host[k] = by_host.get(k, 0) + 1
    print(f"  parallel lanes: {sorted(by_host.items(), key=str)}")
    return out


"""
========================================================================
Module: history.py (v3.15.2 新增)
功能:維護 data/stock_history.json,累積每日個股/產業/大盤資料
      供前端畫三線比較圖

資料結構:
  {
    "updated_at": "2026-04-24T20:15:00+08:00",
    "max_days": 30,
    "dates": ["20260421", "20260422", ..., "20260424"],  # 升冪
    "stocks": {
      "2330": {
        "name": "台積電",
        "industry": "半導體業",
        "daily": {
          "20260422": { "close": 758.0, "change_pct": 1.88 },
          ...
        }
      },
      ...
    },
    "industry_avg": {
      "半導體業": {
        "20260422": { "avg_change_pct": 1.2, "count": 202 },
        ...
      }
    },
    "market": {
      "20260422": { "index": 22850.31, "change_pct": 0.85 },
      ...
    }
  }

使用:
  from history import update_history
  update_history(data_dir, trade_date, daily_quotes_map, industry_map)
========================================================================
"""

import json
import re
import time
import requests
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional

from src.core.fubon_codec import is_broken
from src.pipelines.crawler_output import has_futures

TW_TZ = timezone(timedelta(hours=8))

HISTORY_FILE = 'stock_history.json'
MAX_DAYS = 60  # v3.44.0: 30 → 60 配合 master_profile B3 時間衰減 60 天視窗 + 給 margin_maintenance 60 日均價選項

# v3.80.9: 上櫃權證不進 stock_history.
#   TPEx 日收盤 (tpex_mainboard_daily_close_quotes ~10,657 列) 含整批權證:
#   認購 70xxxx~73xxxx、認售尾碼 U (例 72050U). 2026-10-01 實測佔 stocks
#   15,618 / 18,027 筆 (~16.7 MB, 約 7 成), 而 quad_hit_log / master_profiles /
#   daily_trading_signals / multiday_backtest 引用次數為 0 — 純負擔.
#   只比對 6 碼, 不會誤傷 4 碼個股 (7402 等) 與 00 開頭的 ETF/ETN (00981A 等, 有被引用).
WARRANT_CODE_RE = re.compile(r'^7[0-3]\d{3}[0-9A-Z]$')


def is_warrant_code(code: str) -> bool:
    """v3.80.9: 是否為上櫃權證代號 (70xxxx~73xxxx, 含認售尾碼 U)."""
    return bool(WARRANT_CODE_RE.match(code or ''))


def prune_warrants(history: Dict[str, Any]) -> int:
    """v3.80.9: 從 history["stocks"] 移除權證, 回傳移除筆數. 冪等.

    每次 update_history 都跑, 不只靠一次性清理 — v3.80.5 教訓:
    並行的 daily-full 以 `git pull --rebase -X theirs` 推送時會用舊版整段
    覆蓋, 一次性修改可能被蓋回去; 讓每日流程自己清, 下一輪就會再收斂.
    """
    stocks = history.get("stocks") or {}
    drop = [c for c in stocks if is_warrant_code(c)]
    for c in drop:
        del stocks[c]
    return len(drop)

# TWSE 大盤指數 API
# v3.79.5: FMTQIK 升為主要來源, MI_INDEX 降為備援. 見 _fetch_taiex_fmtqik docstring.
TAIEX_URL = 'https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX'
FMTQIK_URL = 'https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={ym}01&response=json'


def _yyyymmdd_to_roc(yyyymmdd: str) -> str:
    """v3.27.3: 西元 → 民國 (TWSE OpenAPI 日期格式)"""
    if not yyyymmdd or len(yyyymmdd) != 8 or not yyyymmdd.isdigit():
        return ""
    y = int(yyyymmdd[:4]) - 1911
    return f"{y:03d}{yyyymmdd[4:]}"


def _fetch_taiex_index(expected_trade_date: str = None,
                       max_retries: int = 2) -> Optional[Dict[str, float]]:
    """
    抓大盤加權指數 + 漲跌%
    TWSE OpenAPI MI_INDEX 每日更新當日各類股指數和大盤

    v3.27.3: 加 expected_trade_date 偵測 stale 資料。MI_INDEX 也屬於 TWSE OpenAPI
    家族,跟 STOCK_DAY_ALL 一樣在 2026-05-11 21:30 觀察到 publish 5/8 舊資料。

    Returns: {"index": 22850.31, "change_pct": 0.85, "quote_date": "1150511"} 或 None
    """
    expected_roc = _yyyymmdd_to_roc(expected_trade_date) if expected_trade_date else ""

    # v3.44.0 後1: safe_fetch + backoff + quota log
    try:
        from safe_fetch import safe_get, RateLimitedError, ResponseTooLargeError
        _has_safe_fetch = True
    except ImportError:
        _has_safe_fetch = False

    for attempt in range(max_retries):
        try:
            if _has_safe_fetch:
                r = safe_get(TAIEX_URL, source_id='TWSE_MI_INDEX',
                              max_retries=2, timeout=20,
                              headers={'User-Agent': 'Mozilla/5.0'})
            else:
                r = requests.get(TAIEX_URL, timeout=20,
                               headers={'User-Agent': 'Mozilla/5.0'})
            if r.status_code != 200:
                print(f"    ⚠️ TAIEX 第 {attempt+1}/{max_retries} 次: HTTP {r.status_code}")
                if attempt < max_retries - 1:
                    time.sleep(5 + attempt * 3)
                continue

            r.encoding = 'utf-8'
            data = json.loads(r.text)

            # v3.27.3: 檢查回傳資料的日期
            # ⚠️ v3.76.0 修: 原本寫 data[0].get('Date') — 但 MI_INDEX 是
            #    **中文欄位名「日期」**, 不是英文 'Date'.
            #    (對照: STOCK_DAY_ALL / TPEx daily 才是英文 'Date', 那兩處寫法正確)
            #    → response_date 永遠是 '', 下面 `and response_date` 短路,
            #      整個 stale guard 自 v3.27.3 起從未執行過一次.
            #    後果: TWSE 尚未更新當日資料時 API 回前一交易日, 我們照樣寫入
            #      history["market"][trade_date], 把昨天的指數貼上今天的標籤.
            #      實測 55 筆 market 有 43 筆 (78%) 慢一天, 且 quote_date 全空.
            #      連帶 temp_history.next_day_change_pct 60 筆中 47 筆記成
            #      「訊號當日」而非「隔日」漲跌 → Q5 命中率評分全部失真.
            response_date = ""
            if isinstance(data, list) and data:
                row0 = data[0]
                response_date = (row0.get('日期') or row0.get('Date') or '').strip()
            if expected_roc and not response_date:
                # v3.76.0: 拿不到日期就不能保證新鮮度 → 寧可不寫, 不寫錯的
                print(f"    ⚠️ TAIEX MI_INDEX 回傳無日期欄位 (keys={list((data[0] if isinstance(data, list) and data else {}).keys())[:6]}) "
                      f"→ 無法驗證新鮮度, 跳過本次更新")
                return None
            if expected_roc and response_date and response_date != expected_roc:
                print(f"    ⚠️ TAIEX MI_INDEX stale: 回傳日期={response_date} ≠ 預期 {expected_roc} "
                      f"(today {expected_trade_date}) → 跳過本次更新,維持上次資料")
                return None

            # MI_INDEX 回傳格式:
            # [{"Date": "1150511", "指數": "發行量加權股價指數", "收盤指數": "...", ...}, ...]
            #
            # v3.43.0 fix: TWSE OpenAPI「漲跌百分比」一律是絕對值, 由「漲跌」
            # ('+' / '-') 決定符號。但歷史觀察到 sign 欄位偶爾空白或非預期值
            # → 30 天 stock_history.market 全部為正 (5/14 index 下跌 524 點卻
            #   stored chg_pct=+1.25%) → C2 backtest 撞 strong_bull false regime
            # 改: 不信 sign 欄位, 回傳 raw_pct + raw_sign, 由 update_history
            #     拿前日 index 自己算 signed pct (index diff 是事實)
            for row in data:
                name = row.get('指數', '').strip()
                if name == '發行量加權股價指數' or '加權' in name:
                    close_str = row.get('收盤指數', '').replace(',', '').strip()
                    pct_str = row.get('漲跌百分比', '').strip()
                    sign = row.get('漲跌', '').strip()
                    try:
                        close = float(close_str) if close_str else 0
                        raw_pct = float(pct_str) if pct_str else 0
                        # raw 不應用 sign (保留供 fallback)
                        # 真正的 signed pct 留給 update_history 從 index diff 算
                        signed_pct_from_api = raw_pct if sign != '-' else -raw_pct
                        return {
                            "index": close,
                            "change_pct": round(signed_pct_from_api, 2),  # API fallback
                            "raw_pct_abs": round(raw_pct, 2),              # 絕對值 (供查證)
                            "raw_sign": sign,                              # 原始 sign
                            "quote_date": response_date,  # v3.27.3
                        }
                    except ValueError:
                        pass
        except Exception as e:
            print(f"    ⚠️ TAIEX 第 {attempt+1}/{max_retries} 次: {e}")
            if attempt < max_retries - 1:
                time.sleep(5)

    return None


def _fetch_taiex_fmtqik(trade_date: str, timeout: int = 25) -> Optional[Dict[str, float]]:
    """v3.79.5: 用 TWSE FMTQIK (盤後日成交統計) 抓指定交易日的加權指數.

    為什麼把 FMTQIK 升為主要來源 (2026-09-22 稽核):
      v3.76.0 修好 MI_INDEX 的 stale guard 之後, 問題從「寫入錯誤資料」
      變成「幾乎沒有資料」— 60 個交易日有 15 天 (25%) 缺大盤, 且 8/31 起
      幾乎全缺. 實測原因: 爬蟲時段 (延遲後約 TW 01:00-04:00) 去打 MI_INDEX,
      它回的還是前一交易日, guard 正確擋下 → 該日就沒有大盤資料.
      (實測 2026-09-22 23:30 呼叫仍回 1150921.)

      FMTQIK 則是逐月回傳「已公布的每個交易日」, 同一時點實測已含 20260922
      (收盤 47,800.17). 它也是 v3.76.0 backfill script 用來修復 55 筆歷史
      資料的來源, 可靠性已驗證過.

    回傳欄位刻意與 _fetch_taiex_index 對齊, 讓 update_history 不必分支:
      {"index": 47800.17, "change_pct": 0.17, "quote_date": "1150922",
       "source_api": "fmtqik"}

    change_pct 用 FMTQIK 自己的「漲跌點數」÷ 前收算, 但 update_history
    仍會用前一交易日 index 重算並覆蓋 (延續 v3.43.0「不信 API sign」原則).

    Returns: dict 或 None (該月抓不到 / 該日尚未公布)
    """
    ym = trade_date[:6]
    try:
        from safe_fetch import safe_get
        r = safe_get(FMTQIK_URL.format(ym=ym), source_id='TWSE_FMTQIK',
                     max_retries=2, timeout=timeout,
                     headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'zh-TW'})
    except ImportError:
        r = requests.get(FMTQIK_URL.format(ym=ym), timeout=timeout,
                         headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'zh-TW'})
    except Exception as e:
        print(f"    ⚠️ FMTQIK 抓取失敗: {type(e).__name__}: {e}")
        return None
    try:
        j = r.json()
    except Exception:
        return None
    if j.get('stat') != 'OK':
        print(f"    ⚠️ FMTQIK stat={j.get('stat')}")
        return None

    # data row: [日期(民國), 成交股數, 成交金額, 成交筆數, 加權指數, 漲跌點數]
    for row in (j.get('data') or []):
        try:
            parts = str(row[0]).split('/')
            if len(parts) != 3:
                continue
            d = f"{int(parts[0]) + 1911}{parts[1]}{parts[2]}"
            if d != trade_date:
                continue
            close = float(str(row[4]).replace(',', ''))
            chg_pts = float(str(row[5]).replace(',', '').replace('+', ''))
            prev_close = close - chg_pts
            pct = round(chg_pts / prev_close * 100, 2) if prev_close else 0.0
            return {
                "index": close,
                "change_pct": pct,
                "raw_pct_abs": abs(pct),
                "raw_sign": '-' if chg_pts < 0 else '+',
                "quote_date": f"{parts[0]}{parts[1]}{parts[2]}",
                "source_api": "fmtqik",
            }
        except (ValueError, IndexError, TypeError):
            continue
    print(f"    ⚠️ FMTQIK 該月資料無 {trade_date} (可能尚未公布)")
    return None


def _fetch_fmtqik_month(ym: str, timeout: int = 25) -> Dict[str, float]:
    """v3.80.5: 抓 FMTQIK 一整個月 → {YYYYMMDD: 加權指數}. 失敗回 {}."""
    try:
        try:
            from safe_fetch import safe_get
            r = safe_get(FMTQIK_URL.format(ym=ym), source_id='TWSE_FMTQIK',
                         max_retries=2, timeout=timeout,
                         headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'zh-TW'})
        except ImportError:
            r = requests.get(FMTQIK_URL.format(ym=ym), timeout=timeout,
                             headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'zh-TW'})
        j = r.json()
    except Exception as e:
        print(f"    ⚠️ FMTQIK {ym} 抓取失敗: {type(e).__name__}")
        return {}
    if j.get('stat') != 'OK':
        return {}
    out = {}
    for row in (j.get('data') or []):
        try:
            p = str(row[0]).split('/')
            out[f"{int(p[0]) + 1911}{p[1]}{p[2]}"] = float(str(row[4]).replace(',', ''))
        except (ValueError, IndexError, TypeError):
            continue
    return out


def _prev_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[4:])
    return f"{y - 1}12" if m == 1 else f"{y}{m - 1:02d}"


def heal_market_gaps(history: Dict[str, Any], upto: str,
                     fetch_month=None) -> List[str]:
    """v3.80.5: 大盤缺口自我修復 — 每次 update_history 都跑, 冪等.

    為什麼需要 (2026-10-01 稽核):
      v3.79.5 (09/22 23:45) 用 FMTQIK 把 8/31~9/21 的 15 天缺口補到 60/60,
      **13 分鐘後就被蓋掉**: 一個 23:35 啟動的 daily-full 先 checkout 了回補前
      的版本, 跑完 push 衝突時走 `git pull --rebase --strategy-option=theirs`,
      衝突區塊一律採用 runner 自己的版本 → 回補的 14 天整段消失, 之後 9 天
      沒有人發現 (heartbeat 只檢查日期錯位與「最新一筆」落後, 不看中間缺口).

      教訓: 一次性的手動回補, 在「多個排程會同時寫同一個檔」的環境裡不可靠.
      只有讓**每日流程自己檢查並補缺口**, 才能保證最終一致 —
      就算哪次又被 race 蓋掉, 下一次排程也會再補回來.

    做法:
      缺口 = history["dates"] (有個股資料的交易日, 上限 upto) 中, market 沒有的日子
      無缺口 → 立即返回, 不打任何網路 (正常日零成本)
      有缺口 → 抓涵蓋月份的 FMTQIK (含前一個月, 供第一天算漲跌幅),
               補 index + quote_date, change_pct 以**官方前一交易日**重算.
      另外, 缺口後第一個既有交易日的 change_pct 也要重算 —
      它當初是對著「缺口前更早的一天」算的 (v3.79.5 實例: 09/10 正負號被翻轉).

    Returns: 被補上的日期清單
    """
    market = history.setdefault("market", {})
    gaps = sorted(d for d in history.get("dates", [])
                  if d <= upto and d not in market)
    if not gaps:
        return []

    fetch_month = fetch_month or _fetch_fmtqik_month
    months = {d[:6] for d in gaps}
    months |= {_prev_month(m) for m in months}
    off: Dict[str, float] = {}
    for ym in sorted(months):
        off.update(fetch_month(ym))
    if not off:
        print(f"  ⚠️ [大盤自我修復] {len(gaps)} 天缺口, 但 FMTQIK 取不到資料 — 下次排程再試")
        return []

    od = sorted(off)
    healed: List[str] = []
    touched = set()
    for d in gaps:
        if d not in off:
            continue                      # 官方也沒有 (非交易日或尚未公布)
        i = od.index(d)
        prev = off[od[i - 1]] if i > 0 else None
        market[d] = {
            "index": off[d],
            "change_pct": round((off[d] - prev) / prev * 100, 2) if prev else None,
            "quote_date": f"{int(d[:4]) - 1911}{d[4:]}",
            "change_pct_source": "fmtqik_self_heal_v3.80.5",
        }
        healed.append(d)
        touched.add(d)
        # 缺口後第一個既有交易日: 它的 change_pct 當初對著錯的前一日算
        if i + 1 < len(od):
            nd = od[i + 1]
            if nd in market and nd not in gaps:
                touched.add(nd)

    for d in touched - set(healed):
        i = od.index(d)
        if i == 0:
            continue
        prev = off[od[i - 1]]
        new_pct = round((off[d] - prev) / prev * 100, 2)
        old_pct = (market[d] or {}).get("change_pct")
        if old_pct is None or abs(old_pct - new_pct) >= 0.02:
            market[d]["change_pct"] = new_pct
            market[d]["change_pct_source"] = "fmtqik_post_gap_recalc_v3.80.5"
            print(f"    ↻ {d} change_pct {old_pct} → {new_pct} (缺口後錨點校正)")

    if healed:
        print(f"  🩹 [大盤自我修復] 補回 {len(healed)} 天: {healed}")
    still = [d for d in gaps if d not in healed]
    if still:
        print(f"  ⚠️ [大盤自我修復] 仍缺 {len(still)} 天 (FMTQIK 尚無): {still}")
    return healed


def _load_history(history_path: Path) -> Dict[str, Any]:
    """讀取現有 history,不存在則回傳空結構"""
    if not history_path.exists():
        return {
            "updated_at": None,
            "max_days": MAX_DAYS,
            "dates": [],
            "stocks": {},
            "industry_avg": {},
            "market": {},
            "futures": {},  # v3.17.1: 期貨歷史累積
        }
    try:
        with open(history_path, encoding='utf-8') as f:
            h = json.load(f)
            # 向後相容: 沒 futures 欄位則加上
            if "futures" not in h:
                h["futures"] = {}
            return h
    except Exception as e:
        print(f"  ⚠️ history 讀取失敗: {e}, 建立新檔")
        return {
            "updated_at": None,
            "max_days": MAX_DAYS,
            "dates": [],
            "stocks": {},
            "industry_avg": {},
            "market": {},
            "futures": {},
        }


def _prune_old_data(history: Dict[str, Any], max_days: int = MAX_DAYS) -> None:
    """清除超過 max_days 的舊資料"""
    dates = sorted(history.get("dates", []))
    if len(dates) <= max_days:
        return
    
    keep_dates = set(dates[-max_days:])
    removed = len(dates) - len(keep_dates)
    
    # 更新 dates
    history["dates"] = sorted(keep_dates)
    
    # 清每檔 stock 的 daily
    for code, stock in history.get("stocks", {}).items():
        stock["daily"] = {d: v for d, v in stock.get("daily", {}).items() if d in keep_dates}
    
    # 清 industry_avg
    for ind, avg_data in history.get("industry_avg", {}).items():
        history["industry_avg"][ind] = {d: v for d, v in avg_data.items() if d in keep_dates}
    
    # 清 market
    history["market"] = {d: v for d, v in history.get("market", {}).items() if d in keep_dates}
    
    # v3.17.1: 清 futures
    if "futures" in history:
        history["futures"] = {d: v for d, v in history["futures"].items() if d in keep_dates}
    
    print(f"  🗑️ 清除 {removed} 天舊資料")


def update_history(
    data_dir: Path,
    trade_date: str,
    daily_quotes_map: Dict[str, Dict[str, Any]],
    industry_map: Dict[str, Any],
    branches_results: Optional[list] = None,
    margin_all: Optional[Dict[str, Dict[str, Any]]] = None,
    official_names: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    更新歷史資料檔,注入當日個股收盤、產業平均、大盤指數
    
    Args:
        data_dir: 資料目錄
        trade_date: YYYYMMDD
        daily_quotes_map: {code: {close, change_pct, ...}}
        industry_map: industry_classifier 的對照表
        branches_results: 分點爬蟲結果 (拿 stock_name 用)
        margin_all: v3.74.1 融資融券 {code: {margin_balance, ...}}
                    → 每日存 margin_balance, 累積 30 天後可改用
                      「融資餘額加權成本」取代單純均價 (更貼近真實建倉成本)
    
    Returns:
        更新後的 history 物件
    """
    print(f"\n[歷史累積] 更新 {trade_date} 歷史資料...")
    
    history_path = data_dir / HISTORY_FILE
    history = _load_history(history_path)

    # 0. v3.80.9: 清掉既有的權證 (冪等, 正常日為 0 筆)
    pruned_warrants = prune_warrants(history)
    if pruned_warrants:
        print(f"  🗑️ [v3.80.9] 移除 {pruned_warrants} 檔既有權證")

    # 1. 建立股票代號 → 名稱的 map (從 branches_results 或 quotes)
    name_map = {}
    if branches_results:
        for br in branches_results:
            for s in (br.get("buys", []) + br.get("sells", [])):
                code = s.get("code", "").strip()
                name = s.get("name", "").strip()
                if code and name:
                    name_map[code] = name
    
    # 2. 更新每檔個股的當日資料
    # v3.70.5 ROLLBACK 個股 stale guard (v3.70.4)
    #   原因: 經 TWSE STOCK_DAY 官方 API 驗證, 6/22 鴻海/台達電/華通 flat close 是 LEGIT.
    #         intraday 有波動但收盤剛好 = 前一交易日, 為合法現象 (psychological/technical level anchoring).
    #         僅 5.3% 跨股全 flat = 真實 noise floor, 非 API bug.
    #   保留 v3.27.3 + v3.45.0 fetcher level stale 偵測 (TWSE response_date 比對) — 那才是真 stale.
    stock2ind = industry_map.get("stock_industry", {})
    added_stocks = 0
    skipped_warrants = 0
    for code, quote in daily_quotes_map.items():
        if is_warrant_code(code):   # v3.80.9
            skipped_warrants += 1
            continue
        close = quote.get("close", 0)
        change_pct = quote.get("change_pct", 0)
        if not close:
            continue

        if code not in history["stocks"]:
            history["stocks"][code] = {
                "name": name_map.get(code, ""),
                "industry": stock2ind.get(code, ""),
                "daily": {},
            }
            added_stocks += 1

        # 補名稱(若之前沒有或是亂碼, 這次有乾淨的) - v3.85.8 亂碼也換
        cur_name = history["stocks"][code].get("name")
        if (not cur_name or is_broken(cur_name)) and name_map.get(code) and not is_broken(name_map[code]):
            history["stocks"][code]["name"] = name_map[code]
        # 補產業(若之前沒有但這次有)
        if not history["stocks"][code].get("industry") and stock2ind.get(code):
            history["stocks"][code]["industry"] = stock2ind[code]

        rec_day = {
            "close": round(close, 2),
            "change_pct": round(change_pct, 2),
        }
        # v3.74.1: 累積融資餘額 (張) — 為「融資餘額加權成本」鋪路
        # 現行 estimated_cost = 近 30 日單純均價, 假設融資均勻分布於 30 天;
        # 實際上融資常集中在特定幾天建倉, 該假設會產生偏差
        # (實測誤差中位數 6pp, >20pp 佔 11%).
        # 有了每日餘額後可算: Σ(close × Δbalance) / Σ(Δbalance) — 真正的加權成本.
        if margin_all:
            mb = (margin_all.get(code) or {}).get("margin_balance")
            if mb is not None:
                rec_day["margin_balance"] = int(mb)
        history["stocks"][code]["daily"][trade_date] = rec_day
    
    print(f"  ✓ 累積 {len(daily_quotes_map) - skipped_warrants} 檔個股 ({added_stocks} 檔新增, "
          f"略過 {skipped_warrants} 檔權證)")

    # v3.85.8: stocks not traded tonight keep a broken name forever unless fixed here
    fixed_names = 0
    for code, st in history["stocks"].items():
        good = (official_names or {}).get(code)
        if is_broken(st.get("name")) and good and not is_broken(good):
            st["name"] = good
            fixed_names += 1
    if fixed_names:
        print(f"  ✓ [v3.85.8] 修正 {fixed_names} 個亂碼股名")
    
    # 3. 計算產業平均漲跌
    industry_stats = {}  # industry -> [change_pcts]
    for code, quote in daily_quotes_map.items():
        ind = stock2ind.get(code)
        if not ind or ind.startswith("未知"):
            continue
        change_pct = quote.get("change_pct", 0)
        industry_stats.setdefault(ind, []).append(change_pct)
    
    for ind, pcts in industry_stats.items():
        if len(pcts) < 3:
            continue
        avg = sum(pcts) / len(pcts)
        if ind not in history["industry_avg"]:
            history["industry_avg"][ind] = {}
        history["industry_avg"][ind][trade_date] = {
            "avg_change_pct": round(avg, 3),
            "count": len(pcts),
        }
    print(f"  ✓ 運算 {len(industry_stats)} 個產業平均")
    
    # 4. 抓大盤指數
    #   v3.27.3: 傳 trade_date 偵測 stale
    #   v3.79.5: FMTQIK 主 / MI_INDEX 備援. v3.76.0 修好 guard 後,
    #     MI_INDEX 在爬蟲時段多半還沒更新 → guard 擋下 → 25% 交易日沒有大盤.
    #     FMTQIK 同時點已有當日資料, 故改為優先.
    print(f"  [大盤] 抓取 TWSE 加權指數 (FMTQIK 優先)...")
    taiex = _fetch_taiex_fmtqik(trade_date)
    if taiex:
        print(f"    ✓ FMTQIK 命中 {trade_date}")
    else:
        print(f"    → FMTQIK 無資料, 退回 MI_INDEX")
        taiex = _fetch_taiex_index(expected_trade_date=trade_date)
    if taiex:
        # v3.43.0 fix: 用前日 index 自己算 signed change_pct (絕對事實)
        # v3.45.0 (運4): 若 index 跟前日完全相同 (兜底排程在 TWSE 還沒更新前跑) →
        #          不寫入 history, 等下次排程拿到新資料 (避免污染 backtester regime)
        prev_dates = sorted(d for d in history.get("market", {}) if d < trade_date)
        api_pct = taiex.get('change_pct', 0)
        verified_pct = None
        skip_due_to_stale = False
        if prev_dates:
            prev_date = prev_dates[-1]
            prev_index = (history["market"].get(prev_date) or {}).get('index')
            cur_index = taiex.get('index')
            if prev_index and cur_index and prev_index > 0:
                # 運4 (v3.45.0): index 完全相同 → 嫌疑 TWSE 還沒更新 (兜底跑太早)
                if cur_index == prev_index:
                    print(f"  ⚠️ [運4 stale] 今日 index ({cur_index}) 跟前日 ({prev_date}) "
                          f"完全相同 → 嫌疑 TWSE OpenAPI 尚未更新, 不寫 history.market[{trade_date}] "
                          f"(等兜底排程下次跑)")
                    skip_due_to_stale = True
                else:
                    # 真實 signed change_pct = (today - yesterday) / yesterday × 100
                    verified_pct = round((cur_index - prev_index) / prev_index * 100, 2)
                    # 若 API sign 跟事實不符, 用 verified 取代
                    if abs(verified_pct - api_pct) > 0.05:   # 0.05% 容差
                        print(f"  ⚠️ [v3.43.0 fix] TAIEX API change_pct={api_pct:+.2f}% "
                              f"vs index-diff verified={verified_pct:+.2f}% "
                              f"(prev_idx={prev_index} cur_idx={cur_index}) → 採用 verified")
                        taiex['change_pct'] = verified_pct
                        taiex['change_pct_source'] = 'index_diff_verified'
                        taiex['change_pct_api_original'] = api_pct
                    else:
                        taiex['change_pct_source'] = 'api_confirmed'
        if not skip_due_to_stale:
            if 'change_pct_source' not in taiex:
                taiex['change_pct_source'] = 'api_only'   # 無前日可比 (首日)
            history["market"][trade_date] = taiex
            print(f"  ✓ 大盤 {taiex['index']} ({taiex['change_pct']:+.2f}%) "
                  f"[source={taiex['change_pct_source']}]")
    else:
        print(f"  ⚠️ 大盤指數抓取失敗或 stale,跳過本次 (保留前次資料)")
    
    # 5. 更新 dates 清單
    if trade_date not in history["dates"]:
        history["dates"].append(trade_date)
        history["dates"].sort()

    # 5b. v3.80.5 大盤缺口自我修復 (無缺口時零成本, 不打網路)
    try:
        history["market_healed_last_run"] = heal_market_gaps(history, upto=trade_date)
    except Exception as _he:
        print(f"  ⚠️ [大盤自我修復] 失敗 (不影響主流程): {type(_he).__name__}: {_he}")
    
    # 6. 清除過舊資料
    _prune_old_data(history, MAX_DAYS)
    
    # 7. 寫回
    history["updated_at"] = datetime.now(TW_TZ).isoformat()
    history["max_days"] = MAX_DAYS
    
    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=1)
    
    size_kb = history_path.stat().st_size / 1024
    print(f"  ✓ 寫入 {history_path.name} ({size_kb:.1f} KB, 保留 {len(history['dates'])} 天)")
    
    return history


def update_futures_history(
    data_dir: Path,
    trade_date: str,
    futures_data: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """
    v3.17.1: 累積期貨歷史資料 (給前端 Modal 圖表用)
    """
    if not has_futures(futures_data):        # 2026-12-26: a day without a reading never goes over one that is stored
        print(f"  ⚠️ {trade_date} 沒有期貨資料,跳過歷史累積")
        return None
    
    print(f"\n[期貨歷史] 累積 {trade_date} 期貨指標...")
    
    history_path = data_dir / HISTORY_FILE
    history = _load_history(history_path)
    
    s = futures_data.get('summary', {})
    f = futures_data.get('futures', {})
    
    # 抽取關鍵指標
    futures_snapshot = {
        # 外資期貨
        'foreign_txf_net_oi': s.get('foreign_txf_net_oi', 0),
        'foreign_mxf_net_oi': s.get('foreign_mxf_net_oi', 0),
        'foreign_equivalent_net_oi': s.get('foreign_equivalent_net_oi', 0),
        # 散戶
        'retail_mxf_net_oi': s.get('retail_mxf_net_oi', 0),
        # 選擇權
        'pc_ratio_oi': s.get('pc_ratio_oi'),
        'foreign_call_net_oi': s.get('foreign_call_net_oi', 0),
        'foreign_put_net_oi': s.get('foreign_put_net_oi', 0),
        'foreign_option_sentiment': s.get('foreign_option_sentiment', 0),
        # 十大交易人
        'top10_long_ratio': s.get('top10_long_ratio'),
        'top10_short_ratio': s.get('top10_short_ratio'),
        'top10_net_oi': s.get('top10_net_oi', 0),
        # 三大商品 三法人淨 OI
        'txf_dealer_net': f.get('TXF', {}).get('dealer', {}).get('net_oi', 0),
        'txf_trust_net': f.get('TXF', {}).get('trust', {}).get('net_oi', 0),
        'mxf_dealer_net': f.get('MXF', {}).get('dealer', {}).get('net_oi', 0),
        'mxf_trust_net': f.get('MXF', {}).get('trust', {}).get('net_oi', 0),
        # TMF 微型台指 (v3.17.1)
        'tmf_dealer_net': f.get('TMF', {}).get('dealer', {}).get('net_oi', 0),
        'tmf_trust_net': f.get('TMF', {}).get('trust', {}).get('net_oi', 0),
        'tmf_foreign_net': f.get('TMF', {}).get('foreign', {}).get('net_oi', 0),
    }
    
    history.setdefault("futures", {})[trade_date] = futures_snapshot
    
    if trade_date not in history["dates"]:
        history["dates"].append(trade_date)
        history["dates"].sort()
    
    _prune_old_data(history, MAX_DAYS)
    
    history["updated_at"] = datetime.now(TW_TZ).isoformat()
    
    with open(history_path, "w", encoding="utf-8") as f_out:
        json.dump(history, f_out, ensure_ascii=False, indent=1)
    
    fut_days = len(history.get("futures", {}))
    print(f"  ✓ 期貨歷史累積 {fut_days} 天 (最近 30 天)")
    print(f"     外資等效大台: {futures_snapshot['foreign_equivalent_net_oi']:+,} 口")
    pc = futures_snapshot.get('pc_ratio_oi')
    print(f"     P/C Ratio: {pc if pc is not None else '—'}")
    
    return history


# ════════════════════════════════════════════════════════════════════
#  CLI 測試
# ════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    print("🧪 history.py 獨立測試 - 僅測試大盤抓取")
    taiex = _fetch_taiex_index()
    if taiex:
        print(f"✅ 大盤指數: {taiex}")
    else:
        print("❌ 大盤指數抓取失敗")

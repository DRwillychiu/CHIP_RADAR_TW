# -*- coding: utf-8 -*-
"""v3.74.0 公司行動 (Corporate Actions) 抓取 + 股價還原因子

動機 (2026-08-21 用戶回報):
  寶雅 5904 於 20260810 做 1:10 股票分割 (面額變更), 但 stock_history.json
  存的是**未還原**收盤價 (20260729=720 → 20260810=79.2).
  margin_maintenance 用「近 30 天收盤均價」當融資成本, 窗口跨過分割日 →
  均價 475.4 (720 元時代與 79 元時代混算) →
  維持率 = 74.5 / (475.4 × 0.6) = 26% → 誤判為「❌ 斷頭區」
  實際約 157% (健康). 全市場掃描: 131 檔窗內有跳空, 46 檔風險分級被算錯.

  用戶會依維持率警示調整部位 → 假警報會直接造成錯誤決策.

來源與規則 (定義: docs/specs/SHARE_EVENTS_SPEC.md):
  官方七張表 (OFFICIAL): 除權 / 減資 / 面額變更, 上市上櫃各一張, 加 ETF 分割, 每張都有「事件前收盤價」和「事件後參考價」.
    純現金股利不列, 現金增資也不還原: 持有人的股數沒變. 上櫃除權表直接寫每仟股配幾股;
    上市除權表沒有, 用「減除股利參考價」(不含認股權的價值; 同一天也配息的, 會多含現金那一段).
  推估 (只在有官方表沒回應時): 相鄰兩個交易日 |漲跌| > 11% (超出 ±10% 漲跌停) ⇒ 視為公司行動.

2026-12-25 查出舊版錯在哪 (負責人「8932股票分割，或者股權稀釋，這種絕對也必須要完整抓取以及定義清楚」):
  1. 網址用 date=, 官方只回當天那一天 → 三個月只抓到 1 筆 (改 startDate / endDate)
  2. TWT49U 的日期是「115年01月06日」, 舊的解析不認得 → 上市除權全部丟掉
  3. 上櫃其實有面額變更表 (pvChgRslt), 舊版寫「未開放」而用猜的
  4. 兩個收盤中間缺了幾天, 也被當成一天的跳空 → 371 筆推估有 348 筆是假的, 近 30 個交易日 214 檔的均價被錯誤還原

還原因子語意:
  factor = 事件前價格 ÷ 事件後價格   (寶雅 ≈ 9.09, 真實分割比 10)
  還原: adjusted_close = raw_close ÷ factor   (把事件前價格拉到事件後尺度)

輸出 data/corporate_actions.json:
  {"updated_at": ISO, "actions": {code: [{date, type, factor, confidence, ...}]}}
"""
from __future__ import annotations

import re
import json
import time
from collections import Counter
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import requests

TW_TZ = timezone(timedelta(hours=8))
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"),
    "Accept-Language": "zh-TW,zh;q=0.9",
}

_TWSE, _TPEX = "https://www.twse.com.tw/rwd/zh/", "https://www.tpex.org.tw/www/zh-tw/bulletin/"
_SPAN = "?startDate={a}&endDate={b}&response=json"
# (來源, 網址, 類型, 「權/息」、事件前收盤價、事件後參考價 (上櫃除權: 每仟股無償配股) 各在第幾欄); 每張表的前兩欄都是 日期 / 代號
OFFICIAL = (
    ("TWSE_TWT49U", _TWSE + "exRight/TWT49U" + _SPAN, "exright", 6, 3, 10),
    ("TPEX_exDailyQ", _TPEX + "exDailyQ" + _SPAN, "exright", 8, 3, 14),
    ("TWSE_TWTAUU", _TWSE + "reducation/TWTAUU" + _SPAN, "reduction_or_parvalue", None, 3, 4),
    ("TPEX_revivt", _TPEX + "revivt" + _SPAN, "reduction_or_parvalue", None, 3, 4),
    ("TWSE_TWTB8U", _TWSE + "change/TWTB8U" + _SPAN, "reduction_or_parvalue", None, 3, 4),
    ("TPEX_pvChgRslt", _TPEX + "pvChgRslt" + _SPAN, "reduction_or_parvalue", None, 3, 4),
    ("TWSE_TWTCAU", _TWSE + "split/TWTCAU" + _SPAN, "reduction_or_parvalue", None, 4, 5),
)
GAP_SECONDS = 3            # 兩次請求之間 (上市上櫃輪流問, 同一來源約 6 秒)

# 超出漲跌停極限 → 必為公司行動 (台股 ±10%, 留 1% 緩衝給資料誤差)
LIMIT_MOVE_PCT = 11.0
# 事件後至少要幾天才足以重算均價
MIN_POST_DAYS = 5


def _f(x) -> Optional[float]:
    """字串轉 float (去逗號/空白), 失敗回 None."""
    if x is None:
        return None
    s = str(x).replace(",", "").replace("&nbsp;", "").strip()
    if not s or s in ("-", "--", "0", "0.00"):
        return None
    try:
        v = float(s)
        return v if v > 0 else None
    except ValueError:
        return None


def _roc_to_ad(s: str) -> Optional[str]:
    """民國日期 115/08/24, 1150824 或 115年08月24日 → 20260824."""
    if not s:
        return None
    s = re.sub("[年月]", "/", str(s).strip()).rstrip("日")
    m = re.match(r"^(\d{2,3})[/-](\d{1,2})[/-](\d{1,2})$", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    elif re.fullmatch(r"\d{7}", s):
        y, mo, d = int(s[:3]), int(s[3:5]), int(s[5:7])
    else:
        return None
    return f"{y + 1911:04d}{mo:02d}{d:02d}"


def _get_json(url: str, timeout: int = 25, retries: int = 2) -> Optional[Any]:
    for a in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
                return r.json()
        except Exception:
            pass
        if a < retries - 1:
            time.sleep(2 + a * 2)
    return None


# ══════════════════════════════════════════════════════════════════
#  官方來源
# ══════════════════════════════════════════════════════════════════

def fetch_official(start: str, end: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    """七張官方表 start..end (YYYYMMDD) → (事件, 沒有回應的來源). 沒有事件的表也算有回應."""
    out: List[Dict[str, Any]] = []
    silent: List[str] = []
    for source, url, kind, col, was, ref in OFFICIAL:
        sep = "/" if source.startswith("TPEX") else ""
        a, b = (f"{d[:4]}{sep}{d[4:6]}{sep}{d[6:]}" for d in (start, end))
        j = _get_json(url.format(a=a, b=b))
        time.sleep(GAP_SECONDS)
        if not isinstance(j, dict):
            silent.append(source)
            continue
        for row in (j.get("tables") or [j])[0].get("data") or []:
            if len(row) <= ref or (col is not None and "權" not in str(row[col])):
                continue
            d, code, pre, x = _roc_to_ad(row[0]), str(row[1]).strip(), _f(row[was]), _f(row[ref])
            f = 0 if not (pre and x) else 1 + x / 1000 if source == "TPEX_exDailyQ" else pre / x
            if d and code and f and abs(f - 1) >= 0.002:
                out.append({"code": code, "date": d, "type": kind, "pre_price": pre, "post_price": round(pre / f, 4),
                            "factor": round(f, 6), "confidence": "official", "source": source})
    return out, silent


# ══════════════════════════════════════════════════════════════════
#  自我偵測 (官方表沒回應時才用)
# ══════════════════════════════════════════════════════════════════

def detect_from_price_series(daily: Dict[str, Dict[str, Any]],
                              limit_pct: float = LIMIT_MOVE_PCT,
                              market_days: Optional[List[str]] = None
                              ) -> List[Dict[str, Any]]:
    """從單一個股的 daily{date:{close}} 偵測公司行動跳空.

    market_days: 全市場的交易日. 有給時, 兩個收盤要是相鄰的交易日才算 (中間缺資料時是好幾天的漲跌, 不是跳空).

    單日 |漲跌| > limit_pct (預設 11%, 超出台股 ±10% 極限) ⇒ 必為公司行動.
    factor = 前一日收盤 / 當日收盤 (殘差 = 當日真實漲跌, 上限 ±10%)
    """
    dates = sorted(daily.keys())
    closes = [(d, (daily[d] or {}).get("close")) for d in dates]
    closes = [(d, float(c)) for d, c in closes if c and float(c) > 0]
    raw: List[Dict[str, Any]] = []
    at = {d: n for n, d in enumerate(market_days or [])}
    for i in range(1, len(closes)):
        (d_prev, prev), (d_cur, cur) = closes[i - 1], closes[i]
        if at and at.get(d_cur, -1) - at.get(d_prev, -9) != 1:
            continue
        if prev <= 0:
            continue
        move = (cur - prev) / prev * 100
        if abs(move) <= limit_pct:
            continue
        raw.append({
            "date": d_cur, "type": "detected_gap", "idx": i,
            "pre_price": round(prev, 4), "post_price": round(cur, 4),
            "factor": round(prev / cur, 6), "confidence": "inferred",
            "raw_move_pct": round(move, 2), "source": "price_series",
        })

    # v3.74.0 spike 過濾: 單日資料錯誤會產生「一去一回」兩筆偽行動
    #   e.g. 瑞儀 6176: 102.0 → 10.0 → 102.85  (20260602 收盤漏一位數)
    #   特徵: 相鄰兩筆偵測的 factor 互為倒數 (f1 × f2 ≈ 1) 且 index 相差 1
    # 公司行動不會隔天就反向還原, 故此模式必為壞資料 → 兩筆都剔除.
    bad_idx = set()
    drop = set()
    for a, b in zip(raw, raw[1:]):
        if b["idx"] - a["idx"] != 1:
            continue
        prod = a["factor"] * b["factor"]
        if 0.85 <= prod <= 1.15:          # 互為倒數 (容忍當日真實漲跌 ±10%)
            drop.add(a["date"]); drop.add(b["date"])
            bad_idx.add(a["date"])        # 中間那天 (a 的 date) 就是壞值
    out = [{k: v for k, v in a.items() if k != "idx"}
           for a in raw if a["date"] not in drop]
    for a in out:
        a["bad_data_dates"] = []
    if out and bad_idx:
        out[0]["bad_data_dates"] = sorted(bad_idx)
    return out


def detect_bad_price_days(daily: Dict[str, Dict[str, Any]],
                           limit_pct: float = LIMIT_MOVE_PCT) -> List[str]:
    """回傳「單日資料錯誤」的日期 list (一去一回的中間那天)."""
    dates = sorted(daily.keys())
    closes = [(d, (daily[d] or {}).get("close")) for d in dates]
    closes = [(d, float(c)) for d, c in closes if c and float(c) > 0]
    bad: List[str] = []
    for i in range(1, len(closes) - 1):
        p, c, n = closes[i - 1][1], closes[i][1], closes[i + 1][1]
        if p <= 0 or c <= 0:
            continue
        m1 = (c - p) / p * 100
        m2 = (n - c) / c * 100
        if abs(m1) > limit_pct and abs(m2) > limit_pct:
            if 0.85 <= (p / c) * (c / n) <= 1.15:   # = p/n ≈ 1 → 一去一回
                bad.append(closes[i][0])
    return bad


# ══════════════════════════════════════════════════════════════════
#  合併 + 還原
# ══════════════════════════════════════════════════════════════════

def build_action_map(stock_history: Optional[Dict[str, Any]] = None,
                      months: int = 3,
                      include_official: bool = True) -> Dict[str, Any]:
    """組出 {code: [action, ...]} — 官方表; 只有當中有表沒回應時, 才用自我偵測補 (stats.silent 寫是哪幾張).

    同一 (code, date) 若官方與偵測都有, 保留官方 (factor 較精確).
    """
    actions: Dict[str, List[Dict[str, Any]]] = {}
    stats = {"official": 0, "inferred": 0, "merged_dup": 0}

    def _add(code: str, a: Dict[str, Any]):
        lst = actions.setdefault(code, [])
        for ex in lst:
            if ex["date"] == a["date"]:
                # 已有同日 → 官方勝出
                if ex["confidence"] != "official" and a["confidence"] == "official":
                    lst[lst.index(ex)] = a
                stats["merged_dup"] += 1
                return
        lst.append(a)
        stats[a["confidence"] if a["confidence"] in stats else "inferred"] += 1

    silent = [x[0] for x in OFFICIAL]
    if include_official:
        now = datetime.now(TW_TZ)
        m = now.year * 12 + now.month - months          # 含本月共 months 個月; 收盤資料更早就從它的第一天問 (近 30 個收盤有缺日子, 會往回拉)
        oldest = min((min(r["daily"]) for r in ((stock_history or {}).get("stocks") or {}).values() if r.get("daily")), default="99999999")
        events, silent = fetch_official(min(f"{m // 12}{m % 12 + 1:02d}01", oldest), f"{now:%Y%m%d}")
        for a in events:
            _add(a.pop("code"), a)
        stats["silent"] = silent

    if stock_history and silent:
        seen = Counter(d for rec in (stock_history.get("stocks") or {}).values() for d in rec.get("daily") or {})
        days = sorted(d for d, n in seen.items() if n >= max(seen.values()) / 5)       # 全市場交易日
        for code, rec in (stock_history.get("stocks") or {}).items():
            if not re.fullmatch(r"\d{4}[A-Z]?", str(code)):
                continue   # 略過權證/ETF 等
            for a in detect_from_price_series(rec.get("daily") or {}, market_days=days):
                _add(code, a)

    for lst in actions.values():
        lst.sort(key=lambda x: x["date"])
    return {
        "updated_at": datetime.now(TW_TZ).isoformat(),
        "actions": actions,
        "stats": stats,
    }


def adjust_closes(daily: Dict[str, Dict[str, Any]],
                   code_actions: List[Dict[str, Any]]) -> Dict[str, float]:
    """把 raw close 還原到「最新尺度」.

    事件日 D 的 factor f ⇒ D 之前 (不含 D) 的所有 close 都要 ÷ f.
    多個事件則累乘 (由新到舊逐次套用).

    Returns: {date: adjusted_close}
    """
    out = {d: float((v or {}).get("close") or 0) for d, v in (daily or {}).items()}
    out = {d: c for d, c in out.items() if c > 0}
    if not code_actions:
        return out
    for a in sorted(code_actions, key=lambda x: x["date"], reverse=True):
        f = float(a.get("factor") or 0)
        if f <= 0:
            continue
        d0 = a["date"]
        for d in list(out.keys()):
            if d < d0:
                out[d] = out[d] / f
    return out


def latest_action_within(code_actions: List[Dict[str, Any]],
                          window_dates: List[str]) -> Optional[Dict[str, Any]]:
    """回傳落在 window_dates 範圍內、最近的一次公司行動 (無則 None)."""
    if not code_actions or not window_dates:
        return None
    lo, hi = min(window_dates), max(window_dates)
    inside = [a for a in code_actions if lo <= a["date"] <= hi]
    return max(inside, key=lambda x: x["date"]) if inside else None

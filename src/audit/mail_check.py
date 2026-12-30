"""Independent check of the nightly mail and its Excel, before the mail goes out (owner 2026-12-31: the Excel must never be wrong).

source_audit compares the numbers of the day sheet with the broker pages. Nobody looked at the rest: which stocks are listed, the first
three sheets, and the text of the mail - three parts of that text were wrong for months. Here every line and every list is worked out again
from the stored day with code of its own (nothing from excel_report but the names of the tracked masters), and

  a line that differs, or that no rule here knows, is taken out of the mail and named,
  data/audit/mail_check_latest.json tells mail_round what to write into the first line and the subject.
"""
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

OUT = Path("audit") / "mail_check_latest.json"
REMOVED = "（這一行核對不符，已拿掉）"
SIZE = {"8563": 20}                   # rows per branch on the day sheet; all others 10; limit-up blocks list every stock
LIMIT_UP_MASTER = "蔣承翰"


def _json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def flat(branches):
    """{(master, branch): {code: row}} - every stock of a branch once."""
    out = {}
    for b in branches:
        if "code" not in b:
            continue
        d = out.setdefault((b.get("master"), b.get("code")), {})
        for s in (b.get("buys") or []) + (b.get("sells") or []):
            d.setdefault(s["code"], {**s, "branch": b.get("name")})
    return out


def _v(s, k):
    return s.get(k) or 0


def _net(s):
    return _v(s, "buy_amt") - _v(s, "sell_amt")


def consensus(cells):
    """[(code, name, number of masters, sum, (largest branch, its net))], biggest sum first; at least 10 masters buy more than they sell."""
    who, total, name, top = defaultdict(set), Counter(), {}, {}
    for (m, b), rows in cells.items():
        for c, s in rows.items():
            n = _net(s)
            if n > 0 and not c.startswith("00"):
                who[c].add(m)
                total[c] += n
                name.setdefault(c, s.get("name"))
                if c not in top or (n, ) > (top[c][1], ) or (n == top[c][1] and b < top[c][2]):
                    top[c] = (s["branch"], n, b)
    return [(c, name[c], len(who[c]), total[c], top[c]) for c in sorted((c for c in who if len(who[c]) >= 10), key=lambda c: (-total[c], -len(who[c])))]


def pool(cells):
    one = {(b, c): s for (m, b), rows in cells.items() for c, s in rows.items()}
    return sum(_v(s, "buy_amt") for s in one.values()) / 1e5, sum(_v(s, "sell_amt") for s in one.values()) / 1e5


def wanted(master, branch, rows):
    """The stocks the day sheet must list for a branch, in order."""
    ok = [s for s in rows.values() if not s["code"].startswith("00") and (s.get("market_type") or "").lower() not in SKIP_TYPES
          and (_v(s, "net_amt") > 0 or _v(s, "net_lot") > 0)]
    if master == LIMIT_UP_MASTER:
        return [s["code"] for s in sorted((s for s in ok if s.get("is_limit_up")), key=lambda s: -_v(s, "buy_amt"))]
    return [s["code"] for s in sorted(ok, key=lambda s: -_v(s, "buy_amt"))][:SIZE.get(branch, 10)]


SKIP_TYPES = {"etf", "etf_active"}


def sheet_blocks(ws):
    """[(master, branch code, [stock codes])] as printed."""
    out, m = [], None
    for a, _, c, t in ws.iter_rows(max_col=4, values_only=True):
        if a and str(a) != "高手" and "⚠" not in str(a):
            m = str(a)
        if c and re.fullmatch(r"[0-9A-Za-z]{4}", str(c)):
            out.append((m, str(c), []))
        g = re.search(r"\((\w+)\)$", str(t or ""))
        if g and out:
            out[-1][2].append(g.group(1))
    return out


def shared(branches, cells, tracked):
    """cells plus the blocks of a branch that belongs to a second or third master as well (co_masters): the day sheet lists it under each."""
    out = {k: v for k, v in cells.items() if k[0] in tracked}
    for b in branches:
        for m in b.get("co_masters") or []:
            if m in tracked:
                out[(m, b["code"])] = cells[(b.get("master"), b["code"])]
    return out


def check_workbook(wb, day, cells, blocks, moved):
    """[problem] - the list of every branch, the consensus sheet, the pinned sheet, the transfer sheet."""
    bad, seen = [], set()
    for m, b, got in sheet_blocks(wb[day]):
        key = (m, b)
        if key not in blocks:
            bad.append(f"{m} {b}：當天資料裡沒有這個分點")
            continue
        seen.add(key)
        exp = wanted(m, b, blocks[key])
        if got != exp:
            lost, more = [c for c in exp if c not in got], [c for c in got if c not in exp]
            same = {c: _v(blocks[key][c], "buy_amt") for c in set(got) & set(blocks[key])}
            tie = not lost and not more and [same[c] for c in got] == sorted(same.values(), reverse=True)
            if not tie:
                bad.append(f"{m} {b}：少列 {lost or '無'}、多列 {more or '無'}")
    bad += [f"{m} {b}：整個分點沒列" for (m, b), rows in blocks.items() if (m, b) not in seen and rows]
    con = consensus(cells)
    ws = next((wb[n] for n in wb.sheetnames if "Dashboard" in n), None)
    got = [] if ws is None else [(str(r[2]), r[3], r[4]) for r in ws.iter_rows(min_col=2, max_col=7, values_only=True) if re.fullmatch(r"\d{4}\w?", str(r[2] or "")) and str(r[0]).isdigit()]
    exp = [(c, t[0], round(t[1] / 10)) for c, _, _, _, t in con]
    if sorted(got) != sorted(exp):
        bad.append(f"共識頁不符：{sorted(set(map(str, got)) ^ set(map(str, exp)))[:4]}")
    ws = next((wb[n] for n in wb.sheetnames if "Pinned" in n), None)
    if ws is not None:
        got = [(str(r[1]), r[3], r[4]) for r in ws.iter_rows(min_col=2, max_col=7, values_only=True) if str(r[0]).isdigit() and r[1]]
        exp = [(c, round(a / 10), l) for c, _, a, l in pinned(cells)[:10]]
        if got != exp:
            bad.append(f"大牌分析師頁不符：{sorted(set(map(str, got)) ^ set(map(str, exp)))[:4]}")
    ws = next((wb[n] for n in wb.sheetnames if "匯撥" in n), None)
    if ws is not None:
        name = {}
        for (m, b), rows in cells.items():
            for c, s in rows.items():
                name.setdefault(s["branch"], {})[c] = _v(s, "net_lot")
        for r in ws.iter_rows(min_row=10, max_row=40, min_col=2, max_col=6, values_only=True):
            if not re.fullmatch(r"\d{4}", str(r[1] or "")):
                break
            for shown, br in zip(r[2:5], ("元大-館前", "元大-內湖", "統一-內湖")):
                real = name.get(br, {}).get(str(r[1]), moved.get((br, str(r[1]))))      # not in the branch's top list: its own page was asked
                if (0 if shown in ("—", None) else shown) != (real or 0):
                    bad.append(f"焦家匯撥 {r[1]} {br}：表上 {shown}、資料 {real}")
    return bad


def pinned(cells, master="大牌分析師"):
    amt, lot, name = Counter(), Counter(), {}
    for (m, b), rows in cells.items():
        if m == master:
            for c, s in rows.items():
                if not c.startswith("00") and _net(s) > 0:
                    amt[c] += _v(s, "buy_amt")
                    lot[c] += _v(s, "buy_lot")
                    name[c] = s.get("name")
    return [(c, name[c], amt[c], lot[c]) for c in sorted(amt, key=lambda c: (-amt[c], c))]


def next_open(day, holidays):
    d = dt.datetime.strptime(day, "%Y%m%d")
    while True:
        d += dt.timedelta(days=1)
        s = d.strftime("%Y%m%d")
        if s[:4] not in holidays:
            raise ValueError(f"no holiday table for {s[:4]}")
        if d.weekday() < 5 and s not in holidays[s[:4]]["closed"]:
            return s


def expected_lines(data, day, cells, history):
    """{section: set of allowed lines}; a section's lines must all be in it, and every line in `must` has to be there."""
    con, must, may = consensus(cells), [f"📋 Chip Radar · {day[:4]}/{day[4:6]}/{day[6:]}"], set()
    sig = _json(data / "daily_signal.json")
    md = sig.get("market_direction") or {}
    if str(sig.get("date")) == day:
        w = round(sum(x.get("weight") or 0 for x in md.get("contributing") or []), 2)
        d = md.get("direction") or "—"
        fits = abs(w - (md.get("net_weight") or 0)) < 0.011 and not (d == "偏多" and w <= 0) and not (d == "偏空" and w >= 0)
        if fits:
            must.append(f"{ {'偏多': '↑', '偏空': '↓'}.get(d, '↕')} {d} (強度 {md.get('net_weight'):+.2f})")
    must += [f"{n} ({c}) · {k} 大戶" for c, n, k, _, _ in con[:5]]
    hist = _json(data / "stock_history.json")
    st, dates = hist.get("stocks") or {}, hist.get("dates") or []
    ind = Counter((st.get(c) or {}).get("industry") or "其他" for c, *_ in con)
    top = [n for _, n in ind.most_common(3)]
    may |= {f"{i} · {n} 檔 ({n / len(con) * 100:.0f}%)" for i, n in ind.items() if n in top}
    codes = {c for c, *_ in con}
    must += [f"{n} ({c}) · {round(a / 10):,} 萬{' (★共識)' if c in codes else ''}" for c, n, a, _ in pinned(cells)[:3]]
    if day in dates and dates.index(day) >= 3 and md.get("direction") == "偏多":
        p3 = dates[dates.index(day) - 3]
        for c, n, k, _, _ in con:
            q = (st.get(c) or {}).get("daily") or {}
            a, b = (q.get(day) or {}).get("close"), (q.get(p3) or {}).get("close")
            if a and b and 0 <= (a / b - 1) * 100 <= 8:
                may.add(f"⚠️ {n} ({c}) · {k} 大戶")
    nxt = next_open(day, {k: v for k, v in _json(data / "twse_holidays.json").items() if k != "_doc"})
    must.append(f"🚫 下一個交易日 {int(nxt[4:6])}/{int(nxt[6:])} 避開")
    off, att = _json(data / "avoid_official.json"), _json(data / "disposal_attstock.json")
    fresh = lambda x: str(x.get("fetched_at") or "")[:10].replace("-", "") >= day
    late = str(att.get("fetched_at") or "")[:10] if att and not fresh(att) else ""
    off, att = off if fresh(off) else {}, att if fresh(att) else {}
    err = off.get("errors") if off else {"官方名單": 1}
    def now(rows):                      # a stock can have two periods that overlap: the earlier start says since when
        got = {}
        for x in rows or []:
            if x["start"] <= nxt <= x["end"] and x["start"] < got.get(x["code"], {"start": "9"})["start"]:
                got[x["code"]] = x
        return got
    a, b = now(off.get("disposal")), now(att.get("periods"))
    ex = sorted({x["code"] for x in off.get("ex") or [] if x["date"] == nxt})
    if ex:
        must.append(f"除權息 {len(ex)} 檔 ({' / '.join(ex)})")
    a_ok, b_ok = not any("處置" in k or k == "官方名單" for k in err), bool(att.get("periods"))
    sure = sorted(set(a) & set(b)) if a_ok and b_ok else sorted(a) if a_ok else []
    one = sorted(set(a) ^ set(b)) if a_ok and b_ok else [] if a_ok else sorted(set(a) | set(b))
    allx = {**b, **a}
    if sure:
        must.append(f"處置中 {len(sure)} 檔 ({' / '.join(sure)})")
        new = [c for c in sure if allx[c]["start"] == nxt]
        if new:
            must.append(f"當天起新處置 {len(new)} 檔：" + "、".join(f"{allx[c]['name']} ({c})" for c in new))
    if one:
        must.append(f"待確認 {len(one)} 檔 ({' / '.join(one)})：只有一個來源列為處置")
    if late:
        must.append(f"第二個處置來源未更新 (最後 {late})，只用官方名單" if a_ok else f"處置股資料未更新 (最後 {late}), 今日不列")
    if att.get("codes_in_disposal") and not b_ok and not a_ok:
        old = att["codes_in_disposal"]
        must.append(f"處置中 {len(old)} 檔 ({' / '.join(old)})")
    pend = [c for c in att.get("codes_pending_1d") or [] if c not in allx]
    if pend:
        must.append(f"明日恐處置 {len(pend)} 檔 ({' / '.join(pend)})")
    miss = list(err) + ([] if a_ok or b_ok else ["處置名單"])
    if miss:
        must.append(f"⚠️ 沒抓到：{'、'.join(miss)}，以上可能不完整")
    buy, sell = pool(cells)
    side = lambda v: f"{'淨買' if v >= 0 else '淨賣'} {abs(v):.0f} 億"
    must.append(f"{side(buy - sell)}（買 {buy:.0f}、賣 {sell:.0f}）")
    if history:
        d0, y = history[0]
        must.append(f"前一個交易日 {int(d0[4:6])}/{int(d0[6:])} {side(y)}；前 {len(history)} 日平均 {side(sum(v for _, v in history) / len(history))}")
    return must, may


FIXED = {"🌡️ 今日籌碼偏向", "描述非預測 · 實測對明日方向無優勢 (Δ+0.0pp)", "🎯 強共識買超 Top 5", "📊 共識集中產業", "📌 大牌分析師 買超股中買進金額前 3",
         "⚠️ Mild_up watch (反向參考)", "(舊研究只有 12 筆：命中 41.7%、平均 -0.72%，別追)", "(今日無強共識)", "📊 追蹤池方向", "沒有除權息，也沒有處置股",
         "(前幾天的資料讀不到，不比較)"}
QUAD_HEAD = re.compile(r"^⭐ Quad 命中 \((實測待累積|實測 [\d.]+% n=\d+)\)$")


def check_text(text, must, may, consensus_lines):
    """(text without the lines that differ, [line taken out], [line that is missing])."""
    left, out, wrong = Counter(must), [], []
    for ln in text.splitlines():
        s = re.sub(r"^(⭐⭐|⭐|🎯|[①②③④⑤])\s(?=.* 大戶$)", "", ln.strip())
        if left[s] > 0:
            left[s] -= 1
        elif not s or s in FIXED or s in may or QUAD_HEAD.match(s) or (s in consensus_lines and re.match(r"^(⭐⭐|🎯) ", ln)):
            pass
        else:
            wrong.append(ln.strip())
            ln = REMOVED
        out.append(ln)
    return "\n".join(out), wrong, [k for k, n in left.items() if n > 0]


def moved_lots(data, day):
    """{(branch, stock): net lots} of the day from the pages kept for the transfer sheet."""
    out = {}
    for code, name in (("984K", "元大-館前"), ("989N", "元大-內湖"), ("585b", "統一-內湖")):
        page = ((_json(data / "transfer_watch_cache.json").get("pages") or {}).get(code) or {}).get(day) or {}
        for c, x in (page.get("rows") or {}).items():
            if x and x.get("lots"):
                out[(name, c)] = x["lots"][0] - x["lots"][1]
    return out


def run(data_dir, day, branches, tracked, history):
    """Check, rewrite reports/mobile_summary.txt without the wrong lines, write the result. Returns the result."""
    from openpyxl import load_workbook
    data = Path(data_dir)
    txt = data / "reports" / "mobile_summary.txt"
    res = {"trade_date": day, "checked_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds"),
           "wrong_lines": [], "missing_lines": [], "workbook": [], "lines": 0, "branches": 0, "status": "error", "error": ""}
    try:
        cells = flat([b for b in branches if b.get("master") in tracked])
        blocks = shared(branches, flat(branches), tracked)
        res["branches"] = len(blocks)
        wb = load_workbook(str(data / "reports" / "latest.xlsx"))
        newest = max(n for n in wb.sheetnames if re.fullmatch(r"\d{8}", n))
        res["workbook"] = [f"最新的日表是 {newest}，不是 {day}"] if newest != day else check_workbook(wb, day, cells, blocks, moved_lots(data, day))
        must, may = expected_lines(data, day, cells, history)
        text = txt.read_text(encoding="utf-8")
        new, res["wrong_lines"], res["missing_lines"] = check_text(text, must, may, {f"{n} ({c}) · {k} 大戶" for c, n, k, _, _ in consensus(cells)})
        res["lines"] = sum(1 for x in text.splitlines() if x.strip())
        if res["wrong_lines"]:
            txt.write_text(new.rstrip("\n") + "\n", encoding="utf-8")
        res["status"] = "wrong" if res["wrong_lines"] or res["missing_lines"] or res["workbook"] else "ok"
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"[:300]
    (data / OUT).parent.mkdir(parents=True, exist_ok=True)
    (data / OUT).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return res


def verdict(res, day):
    """(words for the first line of the mail, tag for the subject). Counts only: the line passes through a shell command of the workflow."""
    if not res or res.get("trade_date") != day or res.get("status") not in ("ok", "wrong"):
        return "⚠️ 名單和內文今天沒有核對", " · ⚠️名單沒核對"
    if res["status"] == "ok":
        return f"✅ 名單和內文核對過：{res['branches']} 個分點、內文 {res['lines']} 行，全部相符", ""
    book, wrong, lost = len(res["workbook"]), len(res["wrong_lines"]), len(res["missing_lines"])
    parts = [f"Excel {book} 處不符"] * bool(book) + [f"內文 {wrong} 行不符，已拿掉"] * bool(wrong) + [f"內文少 {lost} 行"] * bool(lost)
    return "🚨 " + "、".join(parts), f" · 🚨{'Excel' if book else '內文'}核對不符"

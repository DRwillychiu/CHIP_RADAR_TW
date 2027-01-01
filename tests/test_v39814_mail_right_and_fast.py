"""2026-12-31 owner: 「12/31之後的excel強勢籌碼絕對不可以出錯，就算出問題，絕對要在10分鐘內解決問題，20分鐘內完整更新成功」.
The 12/30 mail had three wrong parts nobody checked: the pool's net buying (19 instead of 84), a sentence that called yesterday's value a
change, and a list to avoid that belonged to the day already over. And a round spent most of its time waiting.
    python tests/test_v39814_mail_right_and_fast.py"""
import copy
import json
import os
import random
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
import src  # noqa: E402,F401

import yaml  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from scripts import mail_round as R  # noqa: E402
from scripts import source_audit as SA  # noqa: E402
from src.audit import mail_check as C  # noqa: E402
from src.exports import excel_report as X  # noqa: E402
from src.exports import mail_facts as F  # noqa: E402
from src.fetchers import avoid_official as O  # noqa: E402
from src.pipelines import early_fetch as E  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(name)


DAY, NEXT = "20261230", "20261231"

print("A. 官方名單")
P_TWSE = ["編號", "公布日期", "證券代號", "證券名稱", "累計", "處置條件", "處置起迄時間"]
P_TPEX = ["編號", "公布日期", "證券代號", "證券名稱", "累計", "處置起訖時間", "處置原因"]
# one answer per address, in the shape each site really sends (12/31); the two addresses of 上櫃處置 hold the same list
rows = {"上市處置": [{"stat": "OK", "fields": P_TWSE, "data": [[1, "115/12/29", "5388", "中磊", 1, "連續三次", "115/12/30～116/01/08"], [2, "115/12/28", "054455", "權證", 1, "x", "壞的"]]}],
        "上櫃處置": [{"stat": "ok", "tables": [{"fields": P_TPEX, "data": [[1, "115/12/30", "5353", "台林(../../mainboard/listed/company-detail.html?code=5353)", 2, "115/12/31~116/01/07", "x"],
                                                                 [1, "115/12/29", "53887", "中磊七", 1, "壞的", "x"]]}]},
                 [{"SecuritiesCompanyCode": "5353", "CompanyName": "台林", "DispositionPeriod": "1151231~1160107"}]],
        "上市除權息": [{"stat": "OK", "fields": ["除權除息日期", "股票代號", "名稱", "除權息"], "data": [["115年12月31日", "6885", "全福生技", "權"]]}],
        "上櫃除權息": [[{"SecuritiesCompanyCode": "6763", "CompanyName": "綠界科技*", "ExRrightsExDividendDate": "1151231", "ExRrightsExDividend": "除息"}]]}


class Ans:
    def __init__(self, code, body):
        self.status_code, self.body = code, body

    def json(self):
        return self.body


def whose(url):
    """(source, which of its addresses) of a request; the dates in the address are filled in by collect()."""
    return next((n, i) for n, urls in O.SOURCES for i, u in enumerate(urls) if url.split("?")[0] == u.split("?")[0])


def site(bad=()):
    return lambda url: Ans(410 if whose(url)[0] in bad else 200, rows[whose(url)[0]][whose(url)[1]])


waits = []
doc = O.collect(site(), waits.append)
check("四份名單都讀得到，民國日期換成西元，跨年正確", [(r["code"], r["start"], r["end"]) for r in doc["disposal"]] == [("5388", "20261230", "20270108"), ("5353", "20261231", "20270107")]
      and [r["name"] for r in doc["disposal"]] == ["中磊", "台林"]
      and [(r["code"], r["date"]) for r in doc["ex"]] == [("6885", NEXT), ("6763", NEXT)] and not doc["errors"], doc)
check("同一個網站兩次請求隔 6 秒左右", len(waits) == 2 and all(5.5 < w <= 6 for w in waits), waits)
doc2 = O.collect(site({"上櫃處置"}), lambda s: None)
check("被拒絕的來源寫進 errors，不當成沒有", list(doc2["errors"]) == ["上櫃處置"] and "410" in doc2["errors"]["上櫃處置"])
bad = copy.deepcopy(rows)
rows["上市處置"][0]["data"][0][6] = "看不懂"
check("看不懂的日期不會默默少一檔", "上市處置" in O.collect(site(), lambda s: None)["errors"])
rows["上市處置"][0].update(data=[], stat="OK")
check("空的表不當成「沒有人被處置」", "上市處置" in O.collect(site(), lambda s: None)["errors"])
rows["上市處置"][0].update(bad["上市處置"][0], stat="很抱歉，沒有符合條件的資料!")
check("網站回的不是 OK 就算沒抓到", "上市處置" in O.collect(site(), lambda s: None)["errors"])
rows.update(bad)
check("兩個網址的名單讀出來一樣", [[(r["code"], r["name"], r["start"], r["end"]) for r in O.parse("上櫃處置", d)] for d in rows["上櫃處置"]] == [[("5353", "台林", NEXT, "20270107")]] * 2)
u = [x for n, urls in O.SOURCES if n == "上市處置" for x in urls]
check("12/31 重現：證交所開放資料慢一天，當天公告的 6541 不在裡面，所以只用官網、不拿它當備援", len(u) == 1 and "www.twse.com.tw" in u[0] and "openapi.twse" not in str(O.SOURCES))
addr = []
O.collect(lambda x: (addr.append(x), site()(x))[1], lambda s: None)
span = [x for x in addr if "punish" in x][0]
today = O.dt.datetime.now(O.TW)
check("問的期間從今天到三週後，還沒開始的處置也在內", f"startDate={today:%Y%m%d}" in span and f"endDate={today + O.dt.timedelta(days=21):%Y%m%d}" in span and not any("{" in x for x in addr), addr)


def flaky(name, times, err=O.requests.ReadTimeout):
    """The site, but `name` does not answer the first `times` requests; .asked = every request in order."""
    ok, left = site(), [times]

    def get(url):
        n, i = whose(url)
        get.asked.append(n)
        get.address.append(i)
        if n == name and left[0] > 0:
            left[0] -= 1
            raise err("no answer")
        return ok(url)
    get.asked, get.address = [], []
    return get


g = flaky("上櫃處置", 1)
got = O.collect(g, lambda s: None)
check("12/31 21:28 重現：櫃買處置逾時一次，換第二個網址就有，其他三份不重抓", not got["errors"] and not got["unanswered"] and sorted(r["code"] for r in got["disposal"]) == ["5353", "5388"]
      and [i for n, i in zip(g.asked, g.address) if n == "上櫃處置"] == [0, 1] and len(g.asked) == 5, (g.asked, got["errors"]))
g = flaky("上櫃處置", 99)
got = O.collect(g, lambda s: None)
check("一直不回：問三次就停，寫進 errors，記成「沒回」", g.asked.count("上櫃處置") == 3 and list(got["errors"]) == ["上櫃處置"] and got["unanswered"] == ["上櫃處置"], g.asked)
g2 = site({"上櫃處置"})
seen = []
ref = O.collect(lambda u: (seen.append(u), g2(u))[1], lambda s: None)
check("被拒絕（410）只問一次，不重試", len(seen) == 4 and list(ref["errors"]) == ["上櫃處置"] and not ref["unanswered"], len(seen))
with mock.patch.object(O, "STOP_AFTER_S", -1):
    g = flaky("上市處置", 99)
    O.collect(g, lambda s: None)
check("超過時間上限就不再試，不拖住整輪", g.asked.count("上市處置") == 1, g.asked)
box = Path(tempfile.mkdtemp())
O.refresh(box, get=flaky("上櫃處置", 99), sleep=lambda s: None)
g = flaky("上櫃處置", 0)
O.complete(box, get=g, sleep=lambda s: None)
late = json.loads((box / O.FILE).read_text(encoding="utf-8"))
check("寫信前補問：只問缺的那一份，接著換另一個網址，補進同一個檔", g.asked == ["上櫃處置"] and g.address == [1] and not late["errors"] and sorted(r["code"] for r in late["disposal"]) == ["5353", "5388"] and len(late["ex"]) == 2, g.asked)
g = flaky("上櫃處置", 0)
O.complete(box, get=g, sleep=lambda s: None)
check("沒有缺就一次都不問", g.asked == [])
O.refresh(box, get=flaky("上櫃處置", 99), sleep=lambda s: None)
at = O.dt.datetime.fromisoformat(json.loads((box / O.FILE).read_text(encoding="utf-8"))["fetched_at"])
check("第三輪跨過午夜還認得是這一輪的檔；昨晚的檔不算", O.gaps(box, at + O.dt.timedelta(minutes=40)) == (["上櫃處置"], ["上櫃處置"]) and O.gaps(box, at + O.dt.timedelta(hours=20)) == ([], [])
      and O.gaps(box / "none") == ([], []))

print("B. 產生端 × 核對端")
tmp = Path(tempfile.mkdtemp())
data = tmp / "data"
(data / "reports").mkdir(parents=True)
shutil.copy2(ROOT / "data" / "twse_holidays.json", data / "twse_holidays.json")
rnd = random.Random(7)
STOCKS = [(str(2300 + i), f"測試{i}") for i in range(60)]


def day_branches(seed):
    r, out, done = random.Random(seed), [], {}
    for m in X.MASTER_MAPPING:
        for code, name in m["branches"]:
            if code in done:
                done[code]["co_masters"].append(m["name"])
                continue
            picks = r.sample(STOCKS, 34)
            rows_ = []
            for i, (c, n) in enumerate(picks):
                buy, sell = r.randint(100, 90000), r.randint(100, 90000)
                if i < 17:
                    buy += 40000
                rows_.append({"code": c, "name": n, "buy_amt": buy, "sell_amt": sell, "net_amt": buy - sell, "buy_lot": buy // 100, "sell_lot": sell // 100,
                              "net_lot": buy // 100 - sell // 100, "is_limit_up": int(c) % 3 == 0, "market_type": "listed"})
            b = {"master": m["name"], "code": code, "name": name, "co_masters": [], "error": None,
                 "buys": [x for x in rows_ if x["net_amt"] > 0] + rows_[-2:], "sells": [x for x in rows_ if x["net_amt"] <= 0]}
            done[code] = b
            out.append(b)
    return out


days = ["20261230", "20261229", "20261228", "20261224", "20261223", "20261222"]
for i, d in enumerate(days):
    folder = data if i < 4 else data / "archive"
    folder.mkdir(exist_ok=True)
    (folder / f"{d}.json").write_text(json.dumps({"branches": day_branches(i)}, ensure_ascii=False), encoding="utf-8")
(data / "index.json").write_text(json.dumps({"dates": days, "latest": DAY}), encoding="utf-8")
(data / "daily_signal.json").write_text(json.dumps({"date": DAY, "market_direction": {"direction": "偏多", "net_weight": 0.22, "contributing": [{"weight": 0.22, "reason": "x"}]}}), encoding="utf-8")
hist = {"dates": sorted(days), "stocks": {c: {"industry": ["半導體業", "電子零組件業", "其他電子業", "光電業"][int(c) % 4],
        "daily": {d: {"close": 100 + (int(c) % 9 if d == DAY else 0)} for d in days}} for c, _ in STOCKS}}
(data / "stock_history.json").write_text(json.dumps(hist, ensure_ascii=False), encoding="utf-8")
branches = day_branches(0)
X.remember_top_buyers(DAY, {c: "9227" for c, _ in STOCKS})
NOW = "2026-12-30T21:30:00+08:00"
good_off = {**doc, "fetched_at": NOW}
good_att = {"fetched_at": NOW, "codes_in_disposal": ["5388"], "codes_pending_1d": ["6541"], "count_in_disposal": 1, "count_pending_1d": 1,
            "periods": [{"code": "5388", "name": "中磊", "start": "20261230", "end": "20270108"}, {"code": "5353", "name": "台林", "start": NEXT, "end": "20270107"}]}
OFF = {"官方齊全": good_off, "官方缺上櫃處置": {**doc2, "fetched_at": NOW}, "官方是昨天的": {**good_off, "fetched_at": "2026-12-29T21:30:00+08:00"}, "沒有官方檔": None,
       "官方缺除權息": {**good_off, "ex": [], "errors": {"上市除權息": "x", "上櫃除權息": "x"}}}
ATT = {"第二來源齊全": good_att, "第二來源多一檔": {**good_att, "periods": good_att["periods"] + [{"code": "9103", "name": "美德", "start": "20261230", "end": "20270106"}]},
       "第二來源過期": {**good_att, "fetched_at": "2026-12-28T21:30:00+08:00"}, "舊格式沒有起訖日": {k: v for k, v in good_att.items() if k != "periods"}, "沒有第二來源": None}


def put(name, d):
    p = data / name
    p.unlink(missing_ok=True)
    if d is not None:
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def build(workbook=False):
    xl = data / "reports" / "chip_radar_2026-12.xlsx"
    if workbook:
        X._update_monthly_workbook(xl, branches, DAY, transfer_fetch=False)
        shutil.copy2(xl, data / "reports" / "latest.xlsx")
        return
    from openpyxl import Workbook
    ws = Workbook().active
    X.build_mobile_summary_sheet(ws, branches, DAY, data)
    (data / "reports" / "mobile_summary.txt").write_text(X.mobile_summary_text(ws), encoding="utf-8")


def verify():
    return C.run(data, DAY, branches, X.TRACKED_MASTERS, F.pool_history(data, DAY, X.TRACKED_MASTERS))


text = lambda: (data / "reports" / "mobile_summary.txt").read_text(encoding="utf-8")
put("avoid_official.json", good_off)
put("disposal_attstock.json", good_att)
build(workbook=True)
res = verify()
check("正常的一晚：名單和內文全部相符", res["status"] == "ok" and res["branches"] == sum(len(m["branches"]) for m in X.MASTER_MAPPING) and res["lines"] > 20, res)
T = text()
buy = sum(s["buy_amt"] for b in branches for s in {x["code"]: x for x in b["buys"] + b["sells"]}.values()) / 1e5
sell = sum(s["sell_amt"] for b in branches for s in {x["code"]: x for x in b["buys"] + b["sells"]}.values()) / 1e5
check("追蹤池：買和賣用同一群股票算（舊算法少算淨賣股的買進）", f"{'淨買' if buy >= sell else '淨賣'} {abs(buy - sell):.0f} 億（買 {buy:.0f}、賣 {sell:.0f}）" in T)
check("前一日寫成前一日的值，沒有「比昨 +25 擴空」這種句子", "前一個交易日 12/29 淨" in T and "擴空" not in T and "比昨" not in T)
check("避開清單是下一個交易日的，含當天才生效的處置和上櫃除權息", "下一個交易日 12/31 避開" in T and "處置中 2 檔 (5353 / 5388)" in T and "當天起新處置 1 檔：台林 (5353)" in T
      and "除權息 2 檔 (6763 / 6885)" in T, T)
check("跨年：12/31 的信列 1/4", F.next_day("20261231") == "20270104" and C.next_open("20261231", {k: v for k, v in C._json(data / "twse_holidays.json").items() if k != "_doc"}) == "20270104")
combos = 0
for on, o in OFF.items():
    for an, a in ATT.items():
        put("avoid_official.json", o)
        put("disposal_attstock.json", a)
        build()
        before = text()
        r = verify()
        combos += 1
        if r["status"] != "ok" or text() != before:
            check(f"{on} × {an}：兩端一致", False, {k: r[k] for k in ("wrong_lines", "missing_lines", "error")})
        if ("沒抓到" in before) != (on != "官方齊全"):
            check(f"{on} × {an}：缺來源要講、不缺不講", False, before[-400:])
check(f"來源好壞 {combos} 種組合，產生端和核對端句句相同", combos == 25)
put("avoid_official.json", good_off)
put("disposal_attstock.json", ATT["第二來源多一檔"])
build()
check("只有一個來源列的處置股標待確認", "待確認 1 檔 (9103)：只有一個來源列為處置" in text() and "處置中 2 檔 (5353 / 5388)" in text())
put("avoid_official.json", OFF["官方缺上櫃處置"])
put("disposal_attstock.json", good_att)
build()
check("缺一份官方清單：兩邊都列的照樣是確定，只有缺的那個市場待確認", "處置中 1 檔 (5388)" in text() and "待確認 1 檔 (5353)：只有一個來源列為處置" in text() and "沒抓到：上櫃處置" in text(), text()[-400:])
put("avoid_official.json", good_off)
build()

print("C. 故意弄錯，一定要抓到")
clean = text()
for name, a, b in (("金額改掉", "淨買", "淨賣") if "淨買" in clean else ("金額改掉", "淨賣", "淨買"), ("處置少一檔", "處置中 2 檔 (5353 / 5388)", "處置中 1 檔 (5388)"),
                   ("多一行沒人認得的字", "📊 追蹤池方向", "明天會漲\n📊 追蹤池方向"), ("大戶數改掉", " 大戶", "9 大戶")):
    (data / "reports" / "mobile_summary.txt").write_text(clean.replace(a, b, 1), encoding="utf-8")
    r = verify()
    after = text()
    check(f"內文{name}：抓到、拿掉那一行", r["status"] == "wrong" and r["wrong_lines"] and C.REMOVED in after and all(w not in after.splitlines() for w in r["wrong_lines"]), r)
(data / "reports" / "mobile_summary.txt").write_text(clean.replace("除權息 2 檔 (6763 / 6885)\n", ""), encoding="utf-8")
check("內文少一行：抓到", verify()["missing_lines"] == ["除權息 2 檔 (6763 / 6885)"])
(data / "reports" / "mobile_summary.txt").write_text(clean, encoding="utf-8")
latest = data / "reports" / "latest.xlsx"
keep = latest.read_bytes()


def spoil(fn):
    wb = load_workbook(str(latest))
    fn(wb)
    wb.save(str(latest))
    r = verify()
    latest.write_bytes(keep)
    return r


def swap(ws):
    rows_ = [r for r in range(1, ws.max_row + 1) if str(ws.cell(r, 4).value or "").endswith(")")]
    ws.cell(rows_[0], 4).value = "別檔(9999)"


def drop(ws):
    r = next(r for r in range(1, ws.max_row + 1) if str(ws.cell(r, 4).value or "").endswith(")"))
    ws.cell(r, 4).value = None


check("Excel 名單換掉一檔：抓到", spoil(lambda wb: swap(wb[DAY]))["workbook"])
check("Excel 名單少一檔：抓到", spoil(lambda wb: drop(wb[DAY]))["workbook"])
dash = next(n for n in load_workbook(str(latest)).sheetnames if "Dashboard" in n)


def lead(wb):
    ws = wb[dash]
    r = next(r for r in range(1, ws.max_row + 1) if str(ws.cell(r, 2).value).isdigit() and str(ws.cell(r, 4).value or "")[:4].isdigit())
    ws.cell(r, 6).value = (ws.cell(r, 6).value or 0) + 5


check("共識頁金額差 5 萬：抓到", spoil(lead)["workbook"])
check("最新日表是別天：抓到", spoil(lambda wb: setattr(wb[DAY], "title", "20261231"))["workbook"])
latest.unlink()
r = verify()
check("沒有 Excel：狀態是 error，不會變成相符", r["status"] == "error" and "沒有核對" in C.verdict(r, DAY)[0])
latest.write_bytes(keep)

print("D. 寄信與自動重跑")
ok = {"trade_date": DAY, "status": "ok", "workbook": [], "wrong_lines": [], "missing_lines": [], "branches": 51, "lines": 31}
wrong = {**ok, "status": "wrong", "workbook": ["民哥 9B25：少列 ['2330']、多列 無"]}
line = {**ok, "status": "wrong", "wrong_lines": ["x"]}


def night(res, day=DAY, session=DAY, audit="ok", failed=0, again=False):
    out = R.with_check({"send": True, "round": 1, "line": "🔁 第 1 輪", "tag": " · 第1輪"}, res, day, audit)
    return R.with_repair(out, res, day, session, audit, failed, again)


o = night(ok)
check("全部相符：照寄、不重跑、主旨不加字", not o["again"] and not o["hold"] and o["tag"] == " · 第1輪" and "✅ 名單和內文核對過：51 個分點" in o["line"], o)
o = night(wrong)
check("Excel 名單錯：先不寄、立刻重跑", o["again"] and o["hold"] and "🚨Excel核對不符" in o["tag"])
check("股票和分點名稱不進第一行（那一行會經過雲端的指令列）", "2330" not in o["line"] and "民哥" not in o["line"])
o = night(ok, audit="mismatch")
check("數字和來源不符：先不寄、立刻重跑", o["again"] and o["hold"] and "數字和來源不符" in o["tag"])
o = night(line)
check("內文錯：那一行已拿掉，照寄並註明", not o["hold"] and "已拿掉" in o["line"] and "內文核對不符" in o["tag"])
o = night(ok, failed=3)
check("有分點沒抓到：照寄（有標），同時重跑", o["again"] and not o["hold"])
o = night(ok, day="20261229")
check("只有昨天的資料：先不寄、立刻重跑、主旨寫 12/30沒抓到", o["again"] and o["hold"] and "12/30沒抓到" in o["tag"] and "舊資料" in o["line"], o)
o = night({})
check("核對沒跑完：不知道對不對，先不寄、重跑", o["again"] and o["hold"] and "沒核對" in o["tag"])
o = R.with_repair({"line": "x", "tag": ""}, ok, DAY, DAY, "ok", 0, False, (["上櫃處置"], ["上櫃處置"]))
check("避開清單補問後還是缺：照寄、主旨標明、立刻重跑", o["again"] and not o["hold"] and "避開清單不完整" in o["tag"], o)
o = R.with_repair({"line": "x", "tag": ""}, ok, DAY, DAY, "ok", 0, False, (["上櫃處置"], []))
check("避開清單是被拒絕的：標明，但不重跑（再問也一樣）", not o["again"] and "避開清單不完整" in o["tag"], o)
o = night(wrong, again=True)
check("重跑那一輪一定寄，也不會再叫一輪", not o["again"] and not o["hold"] and "🚨" in o["tag"])
led = tmp / "led.json"
base = {"round": 1, "rows": 9, "hash": "h", "audit": "ok"}
nowt = R.datetime(2026, 12, 31, 2, 0)
one = lambda r: R.decide({"trade_date": DAY, "rounds": [r], "branches": {}}, DAY, 9, "h", {}, "schedule", False, nowt)[1]["send"]
check("扣住的信沒寄出：下一輪內容相同也要寄；真的寄過的才跳過", one({**base, "mailed": False, "held": True}) and not one({**base, "mailed": True}))
from scripts import light_verify as LV  # noqa: E402
tim = {"runs": [{"trade_date": DAY, "crawl": {"success": 112, "fail": 0}}]}
lv = lambda r: LV.eligibility(DAY, {"trade_date": DAY, "rounds": [r]}, tim)[0]
check("清晨自動檢查看到扣住的信：不可當成今天已完成", lv(base) and not lv({**base, "held": True}))
with mock.patch.object(R, "DEFAULT_XLSX", latest), mock.patch.object(R, "with_repair", lambda out, *a: {**out, "again": True, "hold": True}):
    R.main(["--event", "workflow_dispatch", "--xlsx", str(latest), "--state", str(led)])
last = json.loads(led.read_text(encoding="utf-8"))["rounds"][-1]
check("紀錄檔寫的是扣住，不是已寄", last["mailed"] is False and last["held"] is True, last)
wf = yaml.safe_load((ROOT / ".github" / "workflows" / "daily-full.yml").read_text(encoding="utf-8"))
steps = {s.get("name"): s for s in wf["jobs"]["crawl"]["steps"]}
names = list(steps)
rep, com, crash = steps["Start the repair round"], steps["Commit and push data"]["run"], steps["Start the repair round after a crash"]
check("重跑步驟在寄信前；只在 main、只叫一次", names.index("Mail round") < names.index("Start the repair round") < names.index("Commit and push data")
      and "again == 'true'" in rep["if"] and "TEST_RUN != 'true'" in rep["if"] and "-f again=true" in rep["run"] and rep["continue-on-error"] is True)
check("重跑真的啟動了才扣住信", com.index('steps.round.outputs.hold }}" = "true" ] && [ "${{ steps.again.outputs.started }}" = "true"') < com.index("send_mail=${SEND:-true}"))
check("步驟當掉也會重跑，但重跑輪不再重跑", "failure()" in crash["if"] and "inputs.again != 'true'" in crash["if"] and "started != 'true'" in crash["if"])
check("有啟動新一輪的權限；抓取步驟 30 分鐘上限", wf["jobs"]["crawl"]["permissions"]["actions"] == "write" and steps["Run full crawler"]["timeout-minutes"] == 30)
check("排隊的那一輪用開跑當時的 main（不是啟動當時的）", steps["Checkout repo"]["with"]["ref"] == "${{ github.ref == 'refs/heads/main' && 'main' || github.ref }}")
check("again 有接到 mail_round", '--again "${{ inputs.again }}"' in steps["Mail round"]["run"] and "again" in wf[True]["workflow_dispatch"]["inputs"])

print("E. 同時抓、不重抓")
from src.fetchers import institutional as I  # noqa: E402
from src.fetchers import margin as G  # noqa: E402

asked, busy, clash = [], {}, []


def src_fn(name, host, ret, sec=0.05):
    def f(*a, **k):
        if busy.get(host):
            clash.append(name)
        busy[host] = True
        asked.append(name)
        time.sleep(sec)
        busy[host] = False
        return ret
    return f


MG = {"data": {"2330": {}}, "verification": {"verified": True, "data_date": DAY}}
Q = {str(i): {"source": "twse"} for i in range(1000, 3100)}
with mock.patch.object(I, "fetch_twse_t86", src_fn("t86", "twse", {"2330": {"n": 1}})), mock.patch.object(I, "fetch_twse_daily_quotes", src_fn("tq", "twse", Q)), \
        mock.patch.object(I, "fetch_tpex_3insti", src_fn("3i", "tpex", {"5388": {"n": 2}})), mock.patch.object(I, "fetch_tpex_daily_quotes", src_fn("oq", "tpex", {"5388": {"source": "tpex"}})), \
        mock.patch.object(G, "fetch_all_margin", src_fn("mg", "twse", MG)), mock.patch.object(I.time, "sleep", lambda s: None):
    E.start(DAY, lambda d: {"2330": 100.0}, pause=lambda s: None)
    insti, quotes = I.fetch_all_public_data(DAY, priority_codes=["2330"], prev_close_map={})
    check("分點頁同時抓好的資料直接拿來用，每個來源只問一次，同站不重疊", sorted(asked) == ["3i", "mg", "oq", "t86", "tq"] and not clash and len(insti) == 2 and len(quotes) == 2101, (asked, clash))
    check("融資確認是當天的才用", E.take_margin(DAY) == MG)
    asked.clear()
    I.fetch_all_public_data(DAY, priority_codes=["2330"], prev_close_map={})
    check("用過一次就沒有了，之後照常抓", sorted(asked) == ["3i", "oq", "t86", "tq"], asked)
    asked.clear()
    E.start("20261229", lambda d: {}, pause=lambda s: None)
    I.fetch_all_public_data(DAY, priority_codes=["2330"], prev_close_map={})
    check("提早抓的是別天：不用，重新抓", sorted(asked) == ["3i", "3i", "mg", "oq", "oq", "t86", "t86", "tq", "tq"], asked)
with mock.patch.object(G, "fetch_all_margin", lambda verify_date=True: {**MG, "verification": {"verified": True, "data_date": "20261229"}}), \
        mock.patch.object(I, "fetch_twse_t86", mock.Mock(side_effect=OSError("down"))), mock.patch.object(I, "fetch_twse_daily_quotes", lambda **k: {}), \
        mock.patch.object(I, "fetch_tpex_3insti", lambda: {}), mock.patch.object(I, "fetch_tpex_daily_quotes", lambda **k: {}):
    E.start(DAY, lambda d: {}, pause=lambda s: None)
    check("融資還是昨天的：不用；抓失敗的來源留給原本的步驟", E.take_margin(DAY) is None and E.take("twse_insti", DAY) is E.NONE)
E._JOB.update(thread=None, day=None, got={})

n = {"n": 0}


def never(*a, **k):
    n["n"] += 1
    return None


with mock.patch("src.fetchers.stock_branch_ranking.fetch_stock_branch_ranking", never), mock.patch("src.audit.histock_branch_audit.fetch_histock_branch", never):
    got = X._fetch_histock_top_buyer("2300", {}, trade_date=DAY)
    check("漲停主買分點：抓過的不重抓", got == "9227" and n["n"] == 0)
    X._fetch_histock_top_buyer("2300", {}, trade_date="20261231")
    check("換一天就要重新問", n["n"] == 2, n)

order = []
X.BEFORE_ASKING.append(lambda: order.append("等比對"))
with mock.patch("src.fetchers.stock_branch_ranking.fetch_stock_branch_ranking", lambda *a, **k: order.append("問")), \
        mock.patch("src.audit.histock_branch_audit.fetch_histock_branch", lambda *a, **k: order.append("問")):
    X._fetch_histock_top_buyer("2300", {}, trade_date=DAY)
    quiet = list(order)
    X._fetch_histock_top_buyer("9998", {}, trade_date=DAY)
    X._fetch_histock_top_buyer("9999", {}, trade_date=DAY)
check("要補問主買分點前，先等背景比對結束，只等一次；不用問就不等", not quiet and order[0] == "等比對" and order.count("等比對") == 1 and "問" in order, order)
import master_profile as MP  # noqa: E402
reads = {"n": 0}
real_loads = json.load


def counting(f, *a, **k):
    reads["n"] += 1
    return real_loads(f, *a, **k)


H = tmp / "hist"
H.mkdir()
for d in days[:3]:
    (H / f"{d}.json").write_text(json.dumps({"data": {"d": d, "branches": []}}), encoding="utf-8")
with mock.patch.object(MP.json, "load", counting):
    a = MP.load_history(str(H), None, "pw")
    first = reads["n"]
    b = MP.load_history(str(H), None, "pw")
    second = reads["n"] - first
    time.sleep(0.02)
    (H / f"{DAY}.json").write_text(json.dumps({"data": {"d": "new", "branches": [1]}}), encoding="utf-8")
    c = MP.load_history(str(H), None, "pw")
day_reads = lambda k: k
check("歷史檔第二次不再讀；改過的那天會重讀", second < first and [x["date"] for x in a] == [x["date"] for x in b] == sorted(days[:3]) and c[-1]["data"]["d"] == "new", (first, second))

print("F. 來源比對提早在背景跑")
aud = tmp / "audit"
aud.mkdir()
SA.EARLY_XLSX, SA.EARLY_OUT, SA.EARLY_PID = aud / "e.xlsx", aud / "e.json", aud / "e.pid"


def early(status="ok", other=None, out=True, alive=False):
    shutil.copy2(other or latest, SA.EARLY_XLSX)
    SA.EARLY_PID.write_text("123", encoding="utf-8")
    SA.EARLY_OUT.unlink(missing_ok=True)
    if out:
        SA.EARLY_OUT.write_text(json.dumps({"trade_date": DAY, "status": status}), encoding="utf-8")
    killed = []
    clock = iter(range(0, 10000, 50))
    with mock.patch.object(SA, "_alive", lambda pid: alive), mock.patch.object(SA.os, "kill", lambda p, s: killed.append(p)):
        return SA.early_result(latest, sleep=lambda s: None, clock=lambda: next(clock)), killed


r, k = early()
check("最後的 Excel 日表沒變：直接用", r and r["status"] == "ok" and r["early"] is True)
other = tmp / "other.xlsx"
wb = load_workbook(str(latest))
row = next(r_ for r_ in range(1, wb[DAY].max_row + 1) if str(wb[DAY].cell(r_, 4).value or "").endswith(")"))
wb[DAY].cell(row, 7).value = 1
wb.save(str(other))
check("日表有一格不同：不用，重新比對", early(other=other)[0] is None)
check("提早那次沒比完整：不用，重新比對", early("incomplete")[0] is None and early("error")[0] is None)
r, k = early(out=False, alive=True)
check("到時間還沒跑完：先停掉它再自己比對（同站不同時問兩個）", r is None and k == [123])
EP, naps = SA.EARLY_PID, []
EP.write_text("123", encoding="utf-8")
SA.EARLY_OUT.unlink(missing_ok=True)
with mock.patch.object(SA, "_alive", lambda pid: len(naps) < 3):
    SA.wait_early(sleep=naps.append, clock=lambda: 0)
check("等背景比對：跑完就走，結果留給後面的步驟", len(naps) == 3 and EP.exists(), naps)
EP.unlink()
check("沒有提早跑過：照原本的做", SA.early_result(latest) is None)
src_txt = (ROOT / "crawler.py").read_text(encoding="utf-8")
check("爬蟲：分點頁之前先啟動官方資料；日表寫好後啟動比對", src_txt.index("_early_official_data(data_dir)\n    _pre") > 0 and src_txt.index("_start_source_audit()\n    _post_build") > src_txt.index("_tm.phase('Excel日報')"))

shutil.rmtree(tmp, ignore_errors=True)
print("\nALL PASS" if not fails else f"\nFAILED {len(fails)}: {fails}")
sys.exit(1 if fails else 0)

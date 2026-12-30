"""2026-12-30 owner: 「我發現漲停排名沒有完整標示」. Two faults: the yellow marks (the day's biggest net buyer) asked only Fubon, which refused all
evening, and a branch with 13 limit-up stocks was cut at 10 rows without a word.
    python tests/test_v39813_limitup_marks.py"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from openpyxl import Workbook  # noqa: E402

from src.exports import excel_report as X  # noqa: E402
from src.fetchers import stock_branch_ranking as S  # noqa: E402
from scripts import mail_round as M  # noqa: E402

fails = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)


PAGE = ('<html>資料日期 2026/12/30<TR><TD class="t4t1"><a href="x?a=3014&b=9227&BHID=9200">凱基-城中</a></TD><TD>4,138</TD><TD>2,052</TD>'
        '<TD>2,086</TD><TD>9%</TD><TD class="t4t1"><a href="x?a=3014&b=8888&BHID=8880">別家</a></TD><TD>1</TD><TD>500</TD><TD>499</TD>'
        '<TD>2%</TD></tr></html>').encode("cp950")


class Answer:
    def __init__(self, code):
        self.status_code, self.content = code, PAGE


class Site:
    """answers = {host: HTTP code, or None = time-out}; every request is written down"""
    def __init__(self, answers):
        self.answers, self.asked, self.headers = answers, [], {}

    def get(self, url, timeout=None):
        host = url.split("/")[2]
        self.asked.append(host)
        if self.answers[host] is None:
            raise OSError("timed out")
        return Answer(self.answers[host])


def night(answers, stocks):
    crawl = S._crawl()
    crawl.REFUSED.clear()
    S.reset_session()
    site = Site(answers)
    old = S.requests.Session, S.time.sleep, S.note_request
    S.requests.Session, S.time.sleep, S.note_request = (lambda: site), (lambda s: gaps.append(s)), (lambda: None)
    gaps = []
    try:
        got = [S.fetch_stock_branch_ranking(c) for c in stocks]
    finally:
        S.requests.Session, S.time.sleep, S.note_request = old
        crawl.REFUSED.clear()
        S.reset_session()
    return got, site.asked, gaps


FUBON, UNI, CONCORDS, EMEGA = S._crawl().HOSTS
got, asked, gaps = night({FUBON: 410, UNI: 200, CONCORDS: 200, EMEGA: 403}, ["3014", "7765", "2480"])
check("Fubon refuses: every stock still gets its biggest buyer from the next site", [g and g["buys"][0]["bno"] for g in got] == ["9227"] * 3)
check("the site that refused was asked exactly once", asked.count(FUBON) == 1 and asked.count(UNI) == 3)
check("the next site is asked no faster than every 3 seconds", min(gaps) >= 3.0)
got, asked, _ = night({FUBON: 410, UNI: None, CONCORDS: 200, EMEGA: 403}, ["3014", "7765", "2480", "3691"])
check("a site that times out hands over, and after two stocks it is left alone", all(got) and asked.count(UNI) == 4 and asked.count(CONCORDS) == 4)
got, asked, _ = night({FUBON: 410, UNI: 403, CONCORDS: 429, EMEGA: 403}, ["3014", "7765"])
check("every site refuses: no answer, and nobody is asked a second time", got == [None, None] and len(asked) == 4)

BRANCHES = [b for m in X.MASTER_MAPPING if m["name"] == "蔣承翰" for b, _ in m["branches"]]


def stock(code, amt, limit=True):
    return {"code": code, "name": "S" + code, "buy_lot": 100, "sell_lot": 0, "buy_amt": amt, "sell_amt": 0, "net_amt": amt, "net_lot": 100, "is_limit_up": limit}


def sheet(n, stats, index):
    data = [{"code": BRANCHES[0], "buys": [stock(str(3000 + i), 9000 - i) for i in range(n)] + [stock("2330", 99999, False)], "sells": []},
            {"code": BRANCHES[1], "buys": [stock("6690", 500)], "sells": []},
            {"code": "9666", "buys": [stock(str(4000 + i), 9000 - i) for i in range(20)], "sells": []}]
    wb = Workbook()
    ws = wb.active
    ws.title = "20261230"
    X.build_day_sheet(ws, data, "20261230", precomputed_top_buyer=index, precomputed_stats=stats)
    out, branch = {}, None
    for r in range(1, ws.max_row + 1):
        branch = ws.cell(r, 3).value or branch
        d = str(ws.cell(r, 4).value or "")
        if d.endswith(")"):
            out.setdefault(branch, []).append((d[-5:-1], ws.cell(r, 4).fill.fgColor.rgb == "FFFFFF00"))
    return wb, out


full = {"attempted": 14, "success": 14, "fubon_success": 14}
wb, rows = sheet(13, full, {"3000": BRANCHES[0], "3012": BRANCHES[0], "6690": BRANCHES[0]})
check("13 limit-up stocks bought: all 13 are listed, none is cut", [c for c, _ in rows[BRANCHES[0]]] == [str(3000 + i) for i in range(13)])
check("the marks sit on the right rows, the 13th included", [c for c, y in rows[BRANCHES[0]] if y] == ["3000", "3012"])
check("the next branch keeps its own row, without a mark that belongs to another branch", rows[BRANCHES[1]] == [("6690", False)])
check("every other ranking still shows 10", len(rows["9666"]) == 10)
few = sheet(4, full, {})[0]["20261230"]
size = lambda ws: next(r.size["rows"] for r in ws.merged_cells.ranges if r.min_col == 3 and ws.cell(r.min_row, 3).value == BRANCHES[0])
check("with fewer than 10 the block keeps its 10 rows; with 13 it has 13", (size(few), size(wb["20261230"])) == (10, 13))

with tempfile.TemporaryDirectory() as t:
    f = Path(t) / "x.xlsx"

    def gap(stats):
        sheet(3, stats, {})[0].save(f)
        return M.marks_gap(f)
    check("all looked up: the mail says nothing", gap(full) == "")
    check("none looked up: the mail says 19 and 0", "19 檔只查到 0 檔" in gap({"attempted": 19, "success": 0, "fetch_fail": 19}))
    check("some looked up: the mail says 19 and 5", "19 檔只查到 5 檔" in gap({"attempted": 19, "success": 5, "fetch_fail": 14}))
    out = M.with_marks({"line": "第 2 輪", "tag": " · 第2輪"}, f)
    check("the round line is kept, the subject names the gap", out["line"].startswith("第 2 輪") and out["tag"] == " · 第2輪 · 漲停黃底未標完")
src = (ROOT / "scripts" / "mail_round.py").read_text(encoding="utf-8")
check("the mail really uses it", "with_gap(with_marks(out, args.xlsx), timing, trade_date)" in src)

print("RESULT", "FAIL" if fails else "PASS")
sys.exit(1 if fails else 0)

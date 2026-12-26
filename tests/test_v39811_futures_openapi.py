"""2026-12-26 the futures exchange's site refuses programs since 12/25; the version before wrote 0 for every number and three evening runs put
those zeros over the good 12/24 (the same on 9/17). src/fetchers/futures.py reads the official OpenAPI now, which holds one day only, from the
next morning on. Pinned: a real day's numbers; a refusal or another day leaves nothing behind (never 0) and is asked for once; the day that
is out goes into its own stored file, whichever run comes first."""
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import src  # noqa: E402,F401 - puts src/* on the path, as the crawl does

import crawler as C  # noqa: E402

F, H, DAY, NEXT = C.futures, C.hist_mod, "20261224", "20261228"
ROWS = json.loads((ROOT / "tests" / "fixtures" / "taifex_openapi_20261224.json").read_text(encoding="utf-8"))      # official answers of 12/26
STORED = {"foreign_txf_net_oi": -99484, "foreign_equivalent_net_oi": -99138, "retail_mxf_net_oi": 5099, "pc_ratio_oi": 0.5995,      # the site on
          "foreign_option_sentiment": 13503, "top10_net_oi": 14343}                                                                 # that evening
ZERO = {"summary": {"foreign_equivalent_net_oi": 0, "foreign_txf_net_oi": 0, "pc_ratio_oi": None}}
bad = []


def check(name, ok, detail=""):
    print(("  ✅ " if ok else "  ❌ ") + name + ("" if ok else f"  {detail}"))
    if not ok:
        bad.append(name)


class Answer:
    def __init__(self, code, body):
        self.status_code, self.body, self.headers = code, body, {} if code == 200 else {"cf-mitigated": "challenge"}

    def json(self):
        if self.status_code != 200:
            raise ValueError("a page, not data")
        return self.body


class Web:
    """the source: which tables were asked for, how long the program waited, .code to refuse"""
    def __init__(self):
        self.asked, self.slept, self.code = [], [], 200

    def get(self, url, headers=None, timeout=None):
        assert url.startswith("https://openapi.taifex.com.tw/v1/") and timeout
        self.asked.append(url.rsplit("/", 1)[1])
        return Answer(self.code, ROWS[self.asked[-1]])

    def again(self, code=200):                       # a new run of the program
        self.asked, self.code = [], code
        F._run.update(tables={}, stop="", last=None)


def save(folder, day, futures_data):
    doc = {"encrypted": True, "trade_date": day, "data": C.encrypt_data(json.dumps({"trade_date": day, "futures_data": futures_data, "x": 1}), "pw")}
    (folder / f"{day}.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def main(web, tmp):
    stored = lambda day: C.stored_day(tmp, day, "pw")[1]
    history = lambda: json.loads((tmp / "stock_history.json").read_text(encoding="utf-8"))["futures"]
    web.again()
    d = F.fetch_all_futures_data(DAY)
    H.update_futures_history(tmp, DAY, d)
    good = history()
    check("12/24 的數字和網站當晚存的相同", {k: good[DAY][k] for k in STORED} == STORED, good[DAY])
    check("行情、微台、全部月份都在", d["summary"]["near_month_close"] == 38306 and d["summary"]["top_traders_month"] == "全部月份"
          and d["futures"]["TMF"]["foreign"]["net_oi"], d["summary"])
    check("一張表問一次，間隔至少 5 秒", len(web.asked) == len(set(web.asked)) == 5 and len(web.slept) == 4 and F.GAP >= 5, (web.asked, web.slept))

    web.again()
    check("還不是那一天的資料：留空，只問一張表", F.fetch_all_futures_data(NEXT) == {} and len(web.asked) == 1, web.asked)
    save(tmp, NEXT, {})
    for code in (403, 429, 503):
        web.again(code)
        check(f"被拒絕（{code}）：留空、只問一次就停", C.futures_of(tmp, NEXT, "pw") == {} and len(web.asked) == 1, web.asked)
    for nothing in ({}, None, ZERO):
        H.update_futures_history(tmp, DAY, nothing)
    check("沒抓到的一天（含失敗寫成的 0）不會蓋掉歷史裡的好資料", history() == good and not H.has_futures(ZERO), history())

    save(tmp, DAY, ZERO)                             # what the website held after the three runs of 12/25
    latest = save(tmp, NEXT, {})
    (tmp / "latest.json").write_text(json.dumps(latest), encoding="utf-8")
    web.again()
    check("12/28 晚上抓 12/28：還沒公布，留空", C.futures_of(tmp, NEXT, "pw") == {})
    check("同一輪把 12/24 補進它自己的檔，其他內容不變", stored(DAY)["futures_data"]["summary"]["foreign_equivalent_net_oi"] == -99138 and stored(DAY)["x"] == 1)
    check("最新一天的檔和歷史不會被塞進別天的數字", json.loads((tmp / "latest.json").read_text(encoding="utf-8")) == latest and NEXT not in history())
    before = (tmp / f"{DAY}.json").read_bytes()
    check("已經有數字的一天不再改寫", C.fill_futures(tmp, "pw") == "" and (tmp / f"{DAY}.json").read_bytes() == before)

    (tmp / "latest.json").write_text(json.dumps(save(tmp, DAY, {})), encoding="utf-8")
    web.again()
    check("早上那一輪：那天還是最新一天，latest.json 一起補", C.fill_futures(tmp, "pw") == DAY
          and (tmp / "latest.json").read_text(encoding="utf-8") == (tmp / f"{DAY}.json").read_text(encoding="utf-8"))
    web.again(403)
    check("同一天重抓又被拒絕：保留已經有的數字", C.futures_of(tmp, DAY, "pw")["summary"]["foreign_equivalent_net_oi"] == -99138)


if __name__ == "__main__":
    w = Web()
    with tempfile.TemporaryDirectory() as t, mock.patch.object(F.requests, "get", w.get), mock.patch.object(F.time, "sleep", w.slept.append):
        main(w, Path(t))
    print(f"  整體: {'✅ ALL PASS' if not bad else '❌ HAS FAIL'}")
    sys.exit(1 if bad else 0)

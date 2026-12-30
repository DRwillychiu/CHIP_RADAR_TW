"""2026-12-16: Fubon timed out all evening; the crawler must move to a mirror host (offline, mocked)."""
import sys
from pathlib import Path
from unittest import mock

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import requests
import src.pipelines.crawler_fetch as C

fails = []


def check(label, ok, detail=""):
    print(f"  {'✅' if ok else '❌'} {label}" + (f"  ({detail})" if detail else ""))
    if not ok:
        fails.append(label)


def page(code):
    return ("x" * 6000 + f"('{code}','{code}','frm') 資料日期：20261216"
            "<td>買超</td><td>賣超</td>").encode("cp950")
seen = []


class Resp:
    status_code = 200

    def __init__(self, url):
        self.content = page(url.split("a=")[1].split("&")[0])


def fake_get(self, url, timeout=20):
    seen.append(url)
    if "fubon-ebrokerdj" in url:
        raise requests.ReadTimeout("read timed out")
    return Resp(url)


C.HOST_STATE.update(i=0, fails=0, total_fails=0, bad_pages=0, dead=False)
with mock.patch.object(requests.Session, "get", fake_get), mock.patch.object(C, "pause", lambda s: None), \
        mock.patch.object(C, "note_request", lambda: None):
    r = C.fetch_branch_mode("9200", "B")
    check("Fubon 連續逾時 2 次後改用備援主機", C.current_host() == "5850web.moneydj.com", C.current_host())
    check("備援主機的頁面照常解析（日期、身分）", r["date"] == "20261216" and r.get("identity") == "verified", r)
    check("同一輪後續請求不再打 Fubon", "moneydj" in seen[-1] and sum("fubon" in u for u in seen) == 2, seen)
    n = len(seen)
    C.fetch_branch_mode("9201", "E")
    check("切換後下一個分點直接用備援", len(seen) == n + 1 and "moneydj" in seen[-1], seen[n:])

# every host down: the circuit breaker must stop the run early instead of ~5 h of timeouts
C.HOST_STATE.update(i=0, fails=0, total_fails=0, bad_pages=0, dead=False)
seen.clear()


def all_down(self, url, timeout=20):
    seen.append(url)
    raise requests.ReadTimeout("down")


with mock.patch.object(requests.Session, "get", all_down), mock.patch.object(C, "pause", lambda s: None), \
        mock.patch.object(C, "note_request", lambda: None):
    for i in range(112):
        C.fetch_branch_mode(str(9200 + i), "B")
    check("四個網站全掛：熔斷後不再送請求（< 40 次）", C.HOST_STATE["dead"] and len(seen) < 40, len(seen))

# 2026-12-30: Fubon answered HTTP 410 (gone) with an empty body from 19:30 on: neither 403 / 429 (host dropped) nor 5xx (next host), so
# the lane's share came back as errors and the retry pass asked Fubon again until the circuit breaker skipped the rest
import crawler as MAIN  # noqa: E402


class Gone:
    status_code, content = 410, b""


def fubon_gone(self, url, timeout=20):
    seen.append(url)
    return Gone() if "fubon-ebrokerdj" in url else Resp(url)


C.HOST_STATE.update(i=0, fails=0, total_fails=0, bad_pages=0, dead=False)
C.REFUSED.clear()
seen.clear()
codes = [str(9200 + i) for i in range(90)]
with mock.patch.object(requests.Session, "get", fubon_gone), mock.patch.object(C, "pause", lambda s: None), \
        mock.patch.object(C, "note_request", lambda: None), mock.patch.object(MAIN, "_classify_stocks", lambda d, f: None):
    got = C.prefetch_parallel(codes)
    # 2026-12-31: the other two sites take the refused share over in the same parallel pass (one by one it took 347 s in every round)
    first = [c for c in codes if got[c].get("error")]
    took = {got[c]["host"] for c in codes[0::3]}
    check("富邦回 410：它那一份當場由其他兩站同時接手，第一輪就不缺", not first and took == set(C.LANE_HOSTS[1:]), f"缺 {len(first)}，接手的站 {sorted(took)}")
    # the retry pass still has to cope with a share that comes back as errors
    for c in codes[0::3]:
        got[c] = {"date": None, "buys": [], "sells": [], "error": "lane gave up", "host": C.LANE_HOSTS[0]}
    first = sum(1 for c in codes if got[c].get("error"))
    left = [{"code": c, "master": "", "name": c, **got[c]} for c in codes]
    row = {"buys": [{"code": "2330"}], "sells": []}                 # the fake pages hold no rows; the pass asks for some
    MAIN.retry_failed_branches(left, lambda c: (lambda d: d if d.get("error") else {**d, **row})(C.fetch_branch_combined(c)),
                               None, pause=0, sleep_fn=lambda s: None)
    still = [r["code"] for r in left if r.get("error")]
    fubon = sum("fubon-ebrokerdj" in u for u in seen)
    check("富邦回 410：它那一份由其他站補齊，沒有分點缺資料", first > 0 and not still and not C.HOST_STATE["dead"],
          f"第一輪缺 {first}，最後缺 {len(still)}，熔斷 {C.HOST_STATE['dead']}")
    check("富邦回 410 後不再一直問它（最多 2 次）", fubon <= 2, fubon)
C.REFUSED.clear()

C.HOST_STATE.update(i=0, fails=0, total_fails=0, bad_pages=0, dead=False)
print("\n  整體: " + ("✅ ALL PASS" if not fails else "❌ HAS FAIL"))
sys.exit(1 if fails else 0)

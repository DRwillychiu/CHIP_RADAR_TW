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

C.HOST_STATE.update(i=0, fails=0, total_fails=0, bad_pages=0, dead=False)
print("\n  整體: " + ("✅ ALL PASS" if not fails else "❌ HAS FAIL"))
sys.exit(1 if fails else 0)

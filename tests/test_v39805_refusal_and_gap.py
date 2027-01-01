"""v3.98.05 2026-12-30: Fubon answered 410 all evening. Offline, no request.

What went wrong that night and must not come back:
  A. only 403 / 429 / 5xx counted as a refusal, so a 410 was asked again and again (43 copies of the same check)
  B. the source audit asked the refusing site twice for every page and ran out of its 8 minutes
  C. 38 of 112 branches were missing, the workbook shows them as empty rows, and the mail looked like a normal one
"""
import importlib.util
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import src  # noqa: F401,E402
from src.audit import source_audit as sa  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")
all_pass = True


def check(label, ok, detail=""):
    global all_pass
    print(f"  {'✅' if ok else '❌'} {label}" + (f"  ({detail})" if detail else ""))
    all_pass = all_pass and bool(ok)


print("A. 沒有任何抓取程式只認 403 / 429")
NARROW = re.compile(r"(?:status(?:_code)?|answer_code\(\w+\))\s*(?:in|==)\s*\(?\s*(?:403|429)\b")
# answers of our own Telegram bot (429 carries retry_after), the backoff of the official open-data client, the one-off live check
ALLOWED = {"scripts/tg_inbox.py", "scripts/tg_send.py", "src/fetchers/safe_fetch.py", "scripts/system_check.py"}
narrow = []
for base in ("scripts", "src"):
    for f in sorted((ROOT / base).rglob("*.py")):
        rel = f.relative_to(ROOT).as_posix()
        if rel in ALLOWED:
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if NARROW.search(line) and not line.lstrip().startswith("for "):       # a self-test looping over codes
                narrow.append(f"{rel}:{i}")
check("每一支都是 4xx、5xx 就停", not narrow, ", ".join(narrow[:6]))
check("這個檢查抓得到舊寫法", NARROW.search("if r.status_code in (403, 429) or r.status_code >= 500:") is not None and NARROW.search("if answer_code(r) in (403, 429):") is not None)

print("B. 來源比對：被拒絕的站只問一次，其他站輪流")


class Clock:
    t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def page(url):
    bno = re.search(r"[?&]b=([^&]+)", url).group(1)
    return ("<html>" + " " * 6000 + f"<script>var x='{bno}';</script>資料日期：20261230 買超</td> 賣超</td></html>")


real_parse = sa.parse_fubon_page
sa.parse_fubon_page = lambda html, sent, day: {"buy": [], "sell": []}
try:
    for refused in ("fubon-ebrokerdj.fbs.com.tw", "fubon-ebrokerdj.fbs.com.tw " + sa.MIRRORS[0]):
        clock, asked = Clock(), []

        def get(url, headers, timeout):
            host = url.split("/")[2]
            asked.append((clock.t, host))
            clock.t += 0.7
            return (410, "") if host in refused.split() else (200, page(url))

        pacer = sa._Pacer(clock.sleep, clock, sa.BUDGET_S)
        done = 0
        for k in range(56):
            try:
                sa.fetch_branch_pages("9600", "20261230", get, pacer)
                done += 1
            except sa.SourceError:
                pass
        n = len(refused.split())
        for h in refused.split():
            check(f"{h.split('.')[0]} 回 410 後不再問", sum(x == h for _, x in asked) == 1, str(sum(x == h for _, x in asked)))
        gaps = [b[0] - a[0] for h in sa.MIRRORS for a, b in zip([x for x in asked if x[1] == h], [x for x in asked if x[1] == h][1:])]
        check("每個備用站兩次之間 ≥ 3 秒", min(gaps) >= sa.MIRROR_GAP_S - 1e-9, f"{min(gaps):.1f}")
        if n == 1:
            check("56 個分點在時間內全部比對完", done == 56 and clock.t < sa.BUDGET_S, f"{done} 個、{clock.t:.0f} 秒")
finally:
    sa.parse_fubon_page = real_parse

print("C. 有分點沒抓到，信的標題和第一行都要講")
spec = importlib.util.spec_from_file_location("mail_round", ROOT / "scripts" / "mail_round.py")
mr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mr)
doc = {"runs": [{"trade_date": "20261229", "crawl": {"success": 111, "fail": 0, "empty": 1}},
                {"trade_date": "20261230", "crawl": {"success": 73, "fail": 38, "empty": 1}}]}
out = mr.with_gap({"send": True, "round": 1, "line": "🔁 第 1 輪（21:55）：332 列", "tag": " · 第1輪"}, doc, "20261230")
check("標題寫缺幾個", "缺38個分點" in out["tag"] and "第1輪" in out["tag"], out["tag"])
check("第一行先講不完整", out["line"].startswith("🚨") and "38" in out["line"] and "112" in out["line"] and "\n" not in out["line"], out["line"])
full = {"send": True, "round": 1, "line": "x", "tag": "y"}
check("沒有缺就不改", mr.with_gap(dict(full), doc, "20261229") == full)
none = mr.with_gap(dict(full), {"runs": []}, "20261230")
check("沒有抓取紀錄時不能裝作完整", "沒有抓取紀錄" in none["line"], none["line"])

print("\n  整體: " + ("✅ ALL PASS" if all_pass else "❌ 有項目未過"))
sys.exit(0 if all_pass else 1)

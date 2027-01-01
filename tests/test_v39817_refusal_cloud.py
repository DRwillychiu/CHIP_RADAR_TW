"""2027-01-01 20:59 (laptop): a broker site's firewall refused 67 pages with status 200 ("Request Rejected"); only the status was looked at, so the site was
asked on and the refusals were saved as pages. The cloud programs read the same sites. Offline: every site refuses that way."""
import contextlib
import datetime as dt
import io
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import requests  # noqa: E402

import scripts.cloud_radar as R  # noqa: E402
import src.audit.source_audit as A  # noqa: E402
import src.fetchers.stock_branch_ranking as B  # noqa: E402
import src.pipelines.crawler_fetch as C  # noqa: E402
from src.core.dj_sites import answer_code  # noqa: E402

REFUSED = ("<html><head><title>Request Rejected</title></head><body>The requested URL was rejected. Please consult with your administrator."
           "<br><br>Your support ID is: 1</body></html>")
ans = lambda code, body: mock.Mock(status_code=code, content=body.encode("cp950"))
fails = []


def check(label, ok, detail=""):
    print(f"  {'✅' if ok else '❌'} {label}" + (f"  ({detail})" if not ok else ""))
    if not ok:
        fails.append(label)


def against(call):
    """every request is refused with status 200 -> (result, hosts asked)"""
    asked = []

    def one(method, url, **k):
        asked.append(url.split("/")[2])
        return ans(200, REFUSED)
    with mock.patch.object(requests.Session, "get", lambda self, url, **k: one("GET", url)), mock.patch.object(requests, "request", one), \
            mock.patch("time.sleep", lambda s: None), contextlib.redirect_stdout(io.StringIO()):
        return call(), asked


check("answer_code: a refusal is 403, a page 200, a 503 stays 503", [answer_code(ans(200, REFUSED)), answer_code(ans(200, "x" * 9000)), answer_code(ans(503, REFUSED))] == [403, 200, 503])

C.HOST_STATE.update(i=0, fails=0, total_fails=0, bad_pages=0, dead=False)
C.REFUSED.clear()
with mock.patch.object(C, "pause", lambda s: None), mock.patch.object(C, "note_request", lambda: None):
    _, asked = against(lambda: [C.fetch_branch_mode(b, "B") for b in ("9200", "9201", "9202")])
check("crawler: a site that refused is never asked again, the last one included", asked and len(asked) == len(set(asked)), asked)

C.REFUSED.clear()
B.reset_session()
with mock.patch.object(B, "note_request", lambda: None):
    _, asked = against(lambda: [B.fetch_stock_branch_ranking(c) for c in ("2330", "2317")])
check("stock pages: a site that refused is never asked again", asked and len(asked) == len(set(asked)), asked)
C.REFUSED.clear()

with mock.patch.object(A, "_session", mock.Mock(get=lambda *a, **k: ans(200, REFUSED))):
    check("source audit sees 403", A.http_get("u", {}, 1)[0] == 403)

# the cloud branch job: a refused page used to be "branch identity mismatch", the site stayed in the round for every further pair
day = dt.date(2026, 12, 31)
items = [[str(1101 + i), "9800", "9800", "x"] for i in range(6)]
saved = {}


def job():
    try:
        R.branches(R.Client(), day)
    except R.Halt as x:
        return str(x)


with tempfile.TemporaryDirectory() as d, mock.patch.object(R, "CACHE", Path(d)), mock.patch.object(R, "note_request", lambda: None), \
        mock.patch.object(R, "load", lambda name: {"items": items, "version": 1} if name in ("candidate", "input") else {}), \
        mock.patch.object(R, "save", lambda name, v: saved.update({name: v})):
    why, asked = against(job)
check("cloud branch job: the first refusal ends it like a 403", why == "HTTP 403" and len(asked) == 1, (why, asked))
check("cloud branch job: nothing was taken as data, the site is on the blocked list", not saved["partial"]["data"] and saved["partial"]["blocked"] == asked, saved)

blind = [f.relative_to(ROOT).as_posix() for b in ("scripts", "src") for f in (ROOT / b).rglob("*.py")
         if "decode_fubon(r" in (t := f.read_text(encoding="utf-8", errors="replace")) and "answer_code(" not in t]
check("no program that reads an answer of these sites goes without the check", not blind, blind)
print(f"{len(fails)} failed" if fails else "all passed")
sys.exit(1 if fails else 0)

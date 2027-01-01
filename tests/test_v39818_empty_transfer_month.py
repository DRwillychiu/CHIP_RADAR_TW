"""2027-01-02 00:16: the cloud check failed with "invalid transfer response": on the first days of a month nobody has declared a transfer yet, and MOPS
answers 無持股轉讓之情形 instead of the table or 查無. It is an answer (no declaration), not an error. Offline."""
import contextlib
import io
import sys
from pathlib import Path
from unittest import mock

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import fetch_insider_people as F  # noqa: E402
from src.fetchers import insider_monthly as M  # noqa: E402

EMPTY = ("<html><head><title>公開資訊觀測站</title></head><body><div id=\"div01\"><form name='fm' action='/mops/web/ajax_t56sb21'>"
         "<br><h4 align='center'><font color='red'>無持股轉讓之情形</font></h4></form></div></body></html>").encode("utf-8")
ERROR = "<html><head><title>公開資訊觀測站</title></head><body>系統忙碌中</body></html>".encode("utf-8")
fails = []


def check(label, ok):
    print(f"  {'✅' if ok else '❌'} {label}")
    if not ok:
        fails.append(label)


check("the empty month is an answer", F.page_ok(EMPTY, True))
check("it holds no declaration", M.parse_t56sb21(EMPTY.decode("utf-8")) == [])
check("another page without a table is still an error", not F.page_ok(ERROR, True) and not F.page_ok(b"<html>502 Bad Gateway</html>", True))
check("it is no answer to the person pages", not F.page_ok(EMPTY))
if (ROOT / "scripts" / "cloud_radar.py").exists():      # the cloud programs are on main only
    import scripts.cloud_radar as R

    def run(body):
        saved = {}
        with mock.patch.object(R, "save", lambda n, v: saved.update({n: v})), contextlib.redirect_stdout(io.StringIO()):
            try:
                R.declarations(mock.Mock(ask=lambda *a, **k: body), "20270104")
            except R.Halt as x:
                return str(x), saved
        return None, saved
    why, saved = run(EMPTY)
    check("cloud: the day is done, both markets with no declaration", why is None and saved["declarations"]["markets"] == {"sii": [], "otc": []})
    check("cloud: an error page still stops and saves nothing", run(ERROR) == ("invalid transfer response", {}))
print(f"{len(fails)} failed" if fails else "all passed")
sys.exit(1 if fails else 0)

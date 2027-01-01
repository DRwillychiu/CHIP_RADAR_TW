"""2026-12-24 owner 「我認為要提高抓取效率，同時準備預備的抓取資料來源」: the brokers' sites that serve the same MoneyDJ branch pages, and the shared
list that lets several of them work on one job without asking for a page twice.

Checked 12/24 14:1x against pages we already had: honsec, capital and cathay gave the same ranking page (2317) and the same 482 days of one
branch (3305); each stands on its own network and has no robots rules. Not used: kgieworld.moneydj.com (the same pages, MoneyDJ's own
network), pscnetinvest / entrust.moneydj.com (the SAME machine as uni and concords: asking there only loads that machine more),
jsjustweb.jihsun.com.tw (the domain has lapsed and now belongs to somebody else), capital.moneydj.com (404).
One request at a time per site, never faster than its gap; 403 / 429 / 5xx ends the site for that run (owner's rules)."""
import time
from pathlib import Path

from src.core.fubon_pacing import FUBON_MIN_GAP_S

SITES = {                                            # name: (host, seconds from request to request)
    "fubon": ("fubon-ebrokerdj.fbs.com.tw", FUBON_MIN_GAP_S),
    "mirror": ("stockchannelnew.sinotrade.com.tw", 3.0),
    "third": ("newjust.masterlink.com.tw", 3.0),
    "uni": ("5850web.moneydj.com", 3.0),
    "concords": ("concords.moneydj.com", 3.0),
    "honsec": ("just.honsec.com.tw", 3.0),
    "capital": ("stock.capital.com.tw", 3.0),
    "cathay": ("djinfo.cathaysec.com.tw", 3.0),
    "emega": ("moneydj.emega.com.tw", 4.0),          # answered 503 on 13 runs since 10/15 (the others in outages only): kept in reserve
}


# 2027-01-01 20:59 cathay's firewall refused 67 pages with status 200 and this text; only the status was looked at, so the host was asked 67 times
# and the refusals were saved as pages. A refusal page counts as a 403: the site is not asked again in that run
REFUSAL = ("Request Rejected", "The requested URL was rejected")
REFUSED_MSG = "HTTP 403 refusal page (sent with status 200)"


def refusal_page(text):
    return any(x in text for x in REFUSAL)


def answer_code(r):
    """the status of an answer, 403 when the body is a firewall's refusal page. Every program that asks these sites reads the status here, so its own
    way of stopping at a 403 also stops it at a refusal sent with 200 (owner 2027-01-01 「權證等其他抓取程式也加上拒絕頁檢驗」)."""
    body = getattr(r, "content", b"")
    return 403 if r.status_code < 400 and isinstance(body, bytes) and any(x.encode() in body[:4000] for x in REFUSAL) else r.status_code


def claim(folder, name, stale=None):
    """True = this page is ours to ask for, False = another site has it. One empty file per page, made by whoever comes first; one older than
    `stale` seconds belongs to a run that died and is taken over."""
    f = Path(folder) / name
    try:
        f.open("x").close()
        return True
    except FileExistsError:
        try:
            if stale is None or time.time() - f.stat().st_mtime < stale:
                return False
            f.touch()
            return True
        except OSError:
            return False


def give_back(folder, name):
    """the site that claimed it was refused: another one may have it."""
    (Path(folder) / name).unlink(missing_ok=True)

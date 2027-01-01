"""Official lists for "avoid on the next trading day" (owner 2026-12-31: the nightly mail must be right).

Until 12/30 the mail listed the ex-dividend stocks and disposals of the day that was already over, without TPEx ex-dividends.
Four public lists -> data/avoid_official.json:
  {fetched_at, disposal: [{code, name, start, end, market}], ex: [{code, name, date, kind, market}], errors: {source: why}, unanswered: [source],
   asked: [[source, address, seconds, result]]}
A source that fails is named in errors; the mail then says the list is incomplete instead of showing a short list as the whole one.
2026-12-31, two faults in the first real mails, both of the open-data files (openapi):
  - the TPEx disposal file did not answer the cloud within 30 s at 21:28 and at 22:46 (0.2 s from the office at the same time) -> the page of the
    TPEx website is asked first, the open-data file is the second address of the same list; an answer that never arrived is asked for again here
    and once more by complete() just before the mail text is written. A refusal (any HTTP code but 200) is never asked again.
  - the TWSE files are a day behind: 6541, announced 12/31 for 1/4, was not in it at 22:46 -> the TWSE website only, no stale second address.
"""
import datetime as dt
import json
import re
import time
from pathlib import Path

import requests

TW = dt.timezone(dt.timedelta(hours=8))
FILE = "avoid_official.json"
AHEAD_DAYS = 21                     # announced periods up to here; longer than any holiday of the exchange
# {a} {b}: today and AHEAD_DAYS later. More than one address: asked in turn, both hold the same list (compared 2026-12-31: 10 of 10 the same)
SOURCES = (("上市處置", ("https://www.twse.com.tw/rwd/zh/announcement/punish?response=json&startDate={a:%Y%m%d}&endDate={b:%Y%m%d}",)),
           ("上櫃處置", ("https://www.tpex.org.tw/www/zh-tw/bulletin/disposal?startDate={a:%Y/%m/%d}&endDate={b:%Y/%m/%d}&response=json",
                     "https://www.tpex.org.tw/openapi/v1/tpex_disposal_information")),
           ("上市除權息", ("https://www.twse.com.tw/rwd/zh/exRight/TWT48U?response=json",)),
           ("上櫃除權息", ("https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost",)))
SAME_SITE_GAP_S = 6.0
TRIES, STOP_AFTER_S = 3, 150         # both sites down: no new try after 150 s
NO_ANSWER = (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError)
SHARE = re.compile(r"^(\d{4}|\d{4}[A-Z]|00\d{2,4}[A-Z]?|91\d{4})$")      # shares, ETFs, TDRs; no warrants, no convertible bonds
COLUMNS = {"處置": ("證券代號", "證券名稱", "處置起"), "除權息": ("股票代號", "名稱", "除權除息日期", "除權息")}


def roc(s):
    """'1151231', '115/12/31', '115年12月31日' -> '20261231'; anything else -> ''."""
    t = re.sub(r"\D", "", str(s or ""))
    return f"{int(t[:-4]) + 1911}{t[-4:]}" if len(t) in (6, 7) else ""


def period(s):
    p = [roc(x) for x in re.split("[~～]", str(s or ""))]
    return (p[0], p[1]) if len(p) == 2 and all(p) else None


def records(name, doc):
    """The answer of either address -> [(code, name, period or day, kind)]. Raises when it is not the table we know."""
    if isinstance(doc, list):                                    # open data of TPEx
        when = "DispositionPeriod" if name.endswith("處置") else "ExRrightsExDividendDate"
        out = [(x["SecuritiesCompanyCode"], x["CompanyName"], x[when], x.get("ExRrightsExDividend")) for x in doc]
    else:                                                        # a table of the website
        if str(doc.get("stat")).lower() != "ok":
            raise RuntimeError(f"stat {doc.get('stat')!r}"[:80])
        t = doc["tables"][0] if "tables" in doc else doc
        want = COLUMNS["處置" if name.endswith("處置") else "除權息"]
        at = [next(i for i, f in enumerate(t["fields"]) if (f.startswith(w) if w == "處置起" else f == w)) for w in want]
        out = [tuple([r[i] for i in at] + [None])[:4] for r in t["data"]]
    if not out:
        raise RuntimeError("no rows")
    return out


def parse(name, doc):
    """One source -> our rows. A row that cannot be read raises: a silently shorter list is the fault this file repairs."""
    out = []
    for code, title, when, kind in records(name, doc):
        code = str(code).strip()
        if not SHARE.match(code):
            continue
        base = {"code": code, "name": re.sub(r"\(\.\./.*$", "", str(title)).strip(), "market": name[:2]}
        if name.endswith("處置"):
            p = period(when)
            if not p:
                raise ValueError(f"{name} {code}: period {when!r}")
            out.append({**base, "start": p[0], "end": p[1]})
        else:
            day = roc(when)
            if not day:
                raise ValueError(f"{name} {code}: no date")
            out.append({**base, "date": day, "kind": str(kind).strip()})
    return out


def collect(get=None, sleep=time.sleep, doc=None, tries=TRIES):
    """doc: what an earlier call wrote; then only its unanswered sources are asked."""
    get = get or (lambda url: requests.get(url, timeout=(10, 30), headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}))
    now = dt.datetime.now(TW)
    doc = doc or {"fetched_at": now.isoformat(timespec="seconds"), "disposal": [], "ex": [], "errors": {}, "unanswered": [n for n, _ in SOURCES], "asked": []}
    last, began = {}, time.monotonic()
    for turn in range(tries):
        for name, urls in SOURCES:
            if name not in doc["unanswered"] or (turn and time.monotonic() - began > STOP_AFTER_S):
                continue
            which = sum(a[0] == name for a in doc["asked"]) % len(urls)      # the next address each time, also in complete()
            url = urls[which].format(a=now, b=now + dt.timedelta(days=AHEAD_DAYS))
            host = url.split("/")[2]
            if host in last:
                sleep(max(0.0, SAME_SITE_GAP_S - (time.monotonic() - last[host])))
            t0 = time.monotonic()
            try:
                r = get(url)
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                doc["disposal" if name.endswith("處置") else "ex"] += parse(name, r.json())
                doc["errors"].pop(name, None)
                doc["unanswered"].remove(name)
                result = "ok"
            except NO_ANSWER as e:
                doc["errors"][name] = result = f"{type(e).__name__}: {e}"[:160]
            except Exception as e:
                doc["errors"][name] = result = f"{type(e).__name__}: {e}"[:160]
                doc["unanswered"].remove(name)
            last[host] = time.monotonic()
            doc["asked"].append([name, which, round(last[host] - t0, 1), result.split(":")[0]])
    return doc


def refresh(data_dir, **kw):
    doc = collect(**kw)
    (Path(data_dir) / FILE).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"[avoid] disposal {len(doc['disposal'])}, ex-dividend {len(doc['ex'])}, errors {doc['errors'] or 'none'}, asked {doc['asked']}")
    return doc


def gaps(data_dir, now=None):
    """(sources missing in this round's file, those of them worth asking again); a file older than 6 hours is not of this round: ([], []).
    By age and not by date: the 23:47 round ends after midnight."""
    try:
        doc = json.loads((Path(data_dir) / FILE).read_text(encoding="utf-8"))
        old = (now or dt.datetime.now(TW)) - dt.datetime.fromisoformat(doc["fetched_at"]) > dt.timedelta(hours=6)
    except (OSError, ValueError, KeyError, TypeError):
        return [], []
    if old:
        return [], []
    return list(doc.get("errors") or {}), list(doc.get("unanswered") or [])


def complete(data_dir, **kw):
    """The last chance before the mail text is written, about a minute after refresh(). No request when nothing is open."""
    if gaps(data_dir)[1]:
        refresh(data_dir, doc=json.loads((Path(data_dir) / FILE).read_text(encoding="utf-8")), tries=2, **kw)

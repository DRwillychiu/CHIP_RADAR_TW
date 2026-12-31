"""Official lists for "avoid on the next trading day" (owner 2026-12-31: the nightly mail must be right).

Until 12/30 the mail listed the ex-dividend stocks and disposals of the day that was already over, without TPEx ex-dividends.
Four public OpenAPI files, one request each -> data/avoid_official.json:
  {fetched_at, disposal: [{code, name, start, end, market}], ex: [{code, name, date, kind, market}], errors: {source: why}, unanswered: [source]}
A source that fails is named in errors; the mail then says the list is incomplete instead of showing a short list as the whole one.
2026-12-31 21:28 TPEx did not answer within 30 s, five minutes later it did in 0.2 s, and the mail had 13 unsure stocks instead of one. So an
answer that never arrived (unanswered) is asked for again: twice here, and once more by complete() just before the mail text is written. A
refusal (any HTTP code but 200) is never asked again.
"""
import datetime as dt
import json
import re
import time
from pathlib import Path

import requests

TW = dt.timezone(dt.timedelta(hours=8))
FILE = "avoid_official.json"
SOURCES = (("上市處置", "https://openapi.twse.com.tw/v1/announcement/punish"),
           ("上櫃處置", "https://www.tpex.org.tw/openapi/v1/tpex_disposal_information"),
           ("上市除權息", "https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL"),
           ("上櫃除權息", "https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost"))
SAME_SITE_GAP_S = 6.0
TRIES, STOP_AFTER_S = 3, 90          # both sites down: no new try after 90 s
NO_ANSWER = (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError)
SHARE = re.compile(r"^(\d{4}|\d{4}[A-Z]|00\d{2,4}[A-Z]?|91\d{4})$")      # shares, ETFs, TDRs; no warrants, no convertible bonds


def roc(s):
    """'1151231', '115/12/31' -> '20261231'; anything else -> ''."""
    t = re.sub(r"\D", "", str(s or ""))
    return f"{int(t[:-4]) + 1911}{t[-4:]}" if len(t) in (6, 7) else ""


def period(s):
    p = [roc(x) for x in re.split("[~～]", str(s or ""))]
    return (p[0], p[1]) if len(p) == 2 and all(p) else None


def parse(name, rows):
    """Rows of one source -> our rows. A row that cannot be read raises: a silently shorter list is the fault this file repairs."""
    out, twse = [], name.startswith("上市")
    for x in rows:
        code = str(x["Code" if twse else "SecuritiesCompanyCode"]).strip()
        if not SHARE.match(code):
            continue
        base = {"code": code, "name": str(x["Name" if twse else "CompanyName"]).strip(), "market": name[:2]}
        if name.endswith("處置"):
            p = period(x["DispositionPeriod"])
            if not p:
                raise ValueError(f"{name} {code}: period {x['DispositionPeriod']!r}")
            out.append({**base, "start": p[0], "end": p[1]})
        else:
            day = roc(x["Date" if twse else "ExRrightsExDividendDate"])
            if not day:
                raise ValueError(f"{name} {code}: no date")
            out.append({**base, "date": day, "kind": str(x["Exdividend" if twse else "ExRrightsExDividend"]).strip()})
    return out


def collect(get=None, sleep=time.sleep, doc=None, tries=TRIES):
    """doc: what an earlier call wrote; then only its unanswered sources are asked."""
    get = get or (lambda url: requests.get(url, timeout=(10, 20), headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}))
    doc = doc or {"fetched_at": dt.datetime.now(TW).isoformat(timespec="seconds"), "disposal": [], "ex": [], "errors": {}, "unanswered": [n for n, _ in SOURCES]}
    last, began = {}, time.monotonic()
    for turn in range(tries):
        for name, url in SOURCES:
            if name not in doc["unanswered"] or (turn and time.monotonic() - began > STOP_AFTER_S):
                continue
            host = url.split("/")[2]
            if host in last:
                sleep(max(0.0, SAME_SITE_GAP_S - (time.monotonic() - last[host])))
            try:
                r = get(url)
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                rows = r.json()
                if not isinstance(rows, list) or not rows:
                    raise RuntimeError("no rows")
                doc["disposal" if name.endswith("處置") else "ex"] += parse(name, rows)
                doc["errors"].pop(name, None)
                doc["unanswered"].remove(name)
            except NO_ANSWER as e:
                doc["errors"][name] = f"{type(e).__name__}: {e}"[:160]
            except Exception as e:
                doc["errors"][name] = f"{type(e).__name__}: {e}"[:160]
                doc["unanswered"].remove(name)
            last[host] = time.monotonic()
    return doc


def refresh(data_dir, **kw):
    doc = collect(**kw)
    (Path(data_dir) / FILE).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"[avoid] disposal {len(doc['disposal'])}, ex-dividend {len(doc['ex'])}, errors {doc['errors'] or 'none'}")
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
        refresh(data_dir, doc=json.loads((Path(data_dir) / FILE).read_text(encoding="utf-8")), tries=1, **kw)

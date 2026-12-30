"""Official lists for "avoid on the next trading day" (owner 2026-12-31: the nightly mail must be right).

Until 12/30 the mail listed the ex-dividend stocks and disposals of the day that was already over, without TPEx ex-dividends.
Four public OpenAPI files, one request each -> data/avoid_official.json:
  {fetched_at, disposal: [{code, name, start, end, market}], ex: [{code, name, date, kind, market}], errors: {source: why}}
A source that fails is named in errors; the mail then says the list is incomplete instead of showing a short list as the whole one.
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


def collect(get=None, sleep=time.sleep):
    get = get or (lambda url: requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}))
    doc, last = {"fetched_at": dt.datetime.now(TW).isoformat(timespec="seconds"), "disposal": [], "ex": [], "errors": {}}, {}
    for name, url in SOURCES:
        host = url.split("/")[2]
        if host in last:
            sleep(max(0.0, SAME_SITE_GAP_S - (time.monotonic() - last[host])))
        try:
            r = get(url)
            last[host] = time.monotonic()
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            rows = r.json()
            if not isinstance(rows, list) or not rows:
                raise RuntimeError("no rows")
            doc["disposal" if name.endswith("處置") else "ex"] += parse(name, rows)
        except Exception as e:
            last[host] = time.monotonic()
            doc["errors"][name] = f"{type(e).__name__}: {e}"[:160]
    return doc


def refresh(data_dir):
    doc = collect()
    (Path(data_dir) / FILE).write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"[avoid] disposal {len(doc['disposal'])}, ex-dividend {len(doc['ex'])}, errors {doc['errors'] or 'none'}")
    return doc

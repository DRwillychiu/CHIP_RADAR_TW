"""Numbers and lists of the nightly mail that are not on the day sheet (owner 2026-12-31: the mail must be right).

pool_buy_sell  buy and sell of the tracked branches, every (branch, stock) once. The old formula took the buys of net-bought stocks only
               but the sells of all of them: 2026-12-30 showed +19 while buys 356 - sells 271 = +84 (100 million TWD).
pool_history   the same number for the days before, from the day files. The stored series (timeseries.json) has the old formula and
               cannot be compared with the new one.
avoid          what to avoid on the NEXT trading day; the mail arrives after the close, today's list is of no use any more.
"""
import datetime as dt
import json
import os
from pathlib import Path


def _read(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def pool_buy_sell(branches):
    seen, buy, sell = set(), 0, 0
    for b in branches:
        for s in (b.get("buys") or []) + (b.get("sells") or []):
            key = (b.get("code"), s.get("code"))
            if key not in seen:
                seen.add(key)
                buy += s.get("buy_amt") or 0
                sell += s.get("sell_amt") or 0
    return buy, sell


def load_day(data_dir, day):
    """The branches of one stored day, or None (no file, no password)."""
    from src.core.quarantine import filter_day
    from src.pipelines.crawler_output import decrypt_data
    root, pw = Path(data_dir), os.environ.get("CHIP_RADAR_PASSWORD", "")
    enc = _read(root / f"{day}.json") or _read(root / "archive" / f"{day}.json")      # the crawler moves days older than a week
    if not enc:
        return None
    if "branches" in enc:
        return filter_day(enc, day)["branches"]
    if not pw or "data" not in enc:
        return None
    return filter_day(json.loads(decrypt_data(enc["data"], pw, iterations=enc.get("iterations"))), day)["branches"]


def pool_history(data_dir, trade_date, tracked, n=5):
    """[(day, net in 100 million TWD)] of the n stored days before trade_date, newest first; [] unless all n can be read."""
    days = sorted((d for d in (_read(Path(data_dir) / "index.json") or {}).get("dates") or [] if d < trade_date), reverse=True)[:n]
    out = []
    for d in days:
        branches = load_day(data_dir, d)
        if branches is None:
            return []
        buy, sell = pool_buy_sell([b for b in branches if b.get("master") in tracked])
        out.append((d, (buy - sell) / 1e5))
    return out if len(out) == n else []


def next_day(trade_date):
    from src.core.trading_calendar import next_scheduled_trading_day
    return next_scheduled_trading_day(dt.datetime.strptime(trade_date, "%Y%m%d").date()).strftime("%Y%m%d")


def avoid(data_dir, trade_date, attstock):
    """attstock: tonight's data/disposal_attstock.json (the caller drops an old one) or None.
    {day, ex: [row], disposal: [row], new: [row], single: [row], missing: [text], official: bool}; single = named by one of the two sources
    only; official = an official disposal list of tonight is there. 2026-12-31: one of the two official lists (TWSE, TPEx) missing must not
    turn the stocks into unsure ones that the other list and the second source both name."""
    day, off = next_day(trade_date), _read(Path(data_dir) / "avoid_official.json") or {}
    if str(off.get("fetched_at") or "")[:10].replace("-", "") < trade_date:
        off = {"errors": {"官方名單": "not of tonight"}}
    errors = off.get("errors") or {}
    # latest start first, so that the earliest one stays: two periods of a stock can overlap, and only the first makes it a new disposal
    live = lambda rows: {r["code"]: r for r in sorted(rows or [], key=lambda r: r["start"], reverse=True) if r["start"] <= day <= r["end"]}
    a, b = live(off.get("disposal")), live((attstock or {}).get("periods"))
    have_a, have_b = "官方名單" not in errors and sum("處置" in k for k in errors) < 2, bool((attstock or {}).get("periods"))
    both = {**b, **a}
    single = [c for c in both if (c in a) != (c in b)] if have_b else []
    rows = lambda codes: [both[c] for c in sorted(codes)]
    ex = {r["code"]: r for r in off.get("ex") or [] if r["date"] == day}
    missing = [k for k in errors] + ([] if have_a or have_b else ["處置名單"])
    return {"day": day, "ex": [ex[c] for c in sorted(ex)], "disposal": rows(c for c in both if c not in single),
            "new": rows(c for c in both if c not in single and both[c]["start"] == day), "single": rows(single), "missing": missing, "official": have_a}

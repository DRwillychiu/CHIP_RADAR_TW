"""Official data of the evening, fetched while the branch pages are being fetched (owner 2026-12-31: a round must be faster).

TWSE / TPEx and the broker sites are different sites, yet the crawl asked for the official tables only after the last branch page: 45-85 s
of waiting on a normal evening, 240-450 s in the 21:17 round of 12/29 and 12/30. The same functions run here in one background thread, in
the same order, with the same pauses, once each; fetch_all_public_data() and the margin stage then take the result instead of asking again.

The day is a guess (today's session). A result is handed out only for the trade date the branch pages turned out to have.
"""
import threading
import time

NONE = object()
_JOB = {"thread": None, "day": None, "got": {}}


def start(day, prev_close, pause=time.sleep):
    """day 'YYYYMMDD'; prev_close: function(day) -> {code: close of the day before}. Never raises, never blocks."""
    from src.fetchers import institutional as ins
    from src.fetchers import margin
    got = {}

    def run(key, fn):
        try:
            got[key] = fn()
        except Exception as e:                      # nothing stored -> the normal stage asks for it at its own time
            print(f"  [early] {key}: {type(e).__name__}: {e}")

    def site(first, second):
        run(*first)
        pause(5)
        run(*second)

    def work():
        try:
            prev = prev_close(day)
        except Exception as e:
            print(f"  [early] previous closes: {type(e).__name__}: {e} -> no early quotes")
            return
        t0 = time.monotonic()
        two = [threading.Thread(target=site, daemon=True, args=a) for a in (
            (("twse_insti", lambda: ins.fetch_twse_t86(day)),
             ("twse_quotes", lambda: ins.fetch_twse_daily_quotes(expected_trade_date=day, prev_close_map=prev))),
            (("tpex_insti", lambda: ins.fetch_tpex_3insti()),
             ("tpex_quotes", lambda: ins.fetch_tpex_daily_quotes(expected_trade_date=day, prev_close_map=prev))))]
        for t in two:
            t.start()
        for t in two:
            t.join()
        pause(5)
        run("margin", lambda: margin.fetch_all_margin(verify_date=True))
        print(f"  [early] official data ready after {time.monotonic() - t0:.0f} s: {', '.join(sorted(got))}")

    _JOB.update(day=day, got=got, thread=threading.Thread(target=work, daemon=True, name="early-fetch"))
    _JOB["thread"].start()


def take(key, day):
    """The early result for `day`, or NONE. Waits for the background thread: asking a site twice at the same time is not allowed."""
    t = _JOB["thread"]
    if t is not None:
        t.join()
    return _JOB["got"].pop(key, NONE) if _JOB["day"] == day else NONE


def take_margin(day):
    """Early margin table, only when it was checked to be of `day`: TWSE publishes it around 21:00-21:30, an early copy can be yesterday's."""
    got = take("margin", day)
    ver = (got.get("verification") or {}) if got is not NONE and got else {}
    return got if got is not NONE and got.get("data") and ver.get("verified") and ver.get("data_date") == day else None

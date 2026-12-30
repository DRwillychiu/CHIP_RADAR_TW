"""v3.80.15 source audit CLI - Excel day sheet vs the original Fubon pages.

Runs in daily-full.yml after the last Excel regen. Audits the newest 8-digit
day sheet of data/reports/latest.xlsx (trade date = sheet name) with
src/audit/source_audit.py and writes data/audit/source_audit_latest.json:
  {trade_date, checked_at, status: ok|mismatch|incomplete|error, rows,
   verdicts{REAL, LOT_EST, AMT_EST, MISMATCH, UNVERIFIED}, mismatches[<=50],
   unverified_branches[], error, ...}
Prints GitHub annotations and, under Actions, writes status=<status> to
$GITHUB_OUTPUT. Always exits 0: the audit must never break the nightly run.

Usage:
  python scripts/source_audit.py                 # audit the newest day sheet
  python scripts/source_audit.py --sheet 20261002
  python scripts/source_audit.py --email-line    # one line for the daily mail
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_XLSX = ROOT / "data" / "reports" / "latest.xlsx"
DEFAULT_OUT = ROOT / "data" / "audit" / "source_audit_latest.json"
DEFAULT_INDEX = ROOT / "data" / "index.json"
FALLBACK_LINE = "⚠️ 來源比對：今天沒有跑完"
# 2026-12-31: the comparison takes 170 s and nothing before the mail needs its result, so the crawler starts it in the background as soon as
# the day sheet exists. The audit step then only checks that the final workbook shows the same rows.
EARLY_XLSX = DEFAULT_OUT.with_name("source_audit_early.xlsx")
EARLY_OUT = DEFAULT_OUT.with_name("source_audit_early.json")
EARLY_PID = DEFAULT_OUT.with_name("source_audit_early.pid")
EARLY_WAIT_S = 240


def _utf8_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass


def _esc(s):
    """GitHub workflow-command escaping for the message part."""
    return str(s).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def email_line_from_files(out_path, index_path):
    try:
        from src.audit.source_audit import email_line
        idx = _read_json(index_path) or {}
        return email_line(_read_json(out_path), idx.get("latest"))
    except Exception:
        return FALLBACK_LINE


def annotate(doc):
    td = doc.get("trade_date") or "?"
    v = doc.get("verdicts") or {}
    st = doc.get("status")
    n_bad = doc.get("mismatch_total", 0)
    n_unv = v.get("UNVERIFIED", 0)
    n_br = len(doc.get("unverified_branches") or [])
    if st == "mismatch":
        msg = f"{td} 有 {n_bad} 列與富邦原始頁不符 (data/audit/source_audit_latest.json)"
        print(f"::error title=來源比對不符::{_esc(msg)}")
    elif st == "incomplete":
        # v3.80.18: name every reason (10/06 said "0 個分點抓不到原始頁" when the
        # real cause was the TPEx close source)
        why = []
        if n_br:
            why.append(f"{n_br} 個分點抓不到原始頁")
        if doc.get("unverified_rows_close"):
            why.append(f"{doc['unverified_rows_close']} 列缺官方收盤價: "
                       + "; ".join(doc.get("close_errors") or ["?"]))
        msg = f"{td} 未比對 {n_unv} 列 ({' | '.join(why) or '原因不明'})"
        print(f"::warning title=來源比對未完成::{_esc(msg)}")
    elif st == "error":
        print(f"::warning title=來源比對出錯::{_esc(doc.get('error') or 'unknown error')}")
    else:
        msg = f"{td} {doc.get('rows', 0)} 列全部相符"
        print(f"::notice title=來源比對::{_esc(msg)}")


def write_output(status):
    gh = os.environ.get("GITHUB_OUTPUT")
    if not gh:
        return
    try:
        with open(gh, "a", encoding="utf-8") as f:
            f.write(f"status={status}\n")
    except Exception:
        pass


def start_early():
    """Compare a copy of the workbook in a process of its own; it outlives the crawler step, so it must not hold the step's output."""
    import shutil
    import subprocess
    EARLY_OUT.parent.mkdir(parents=True, exist_ok=True)
    EARLY_OUT.unlink(missing_ok=True)
    shutil.copy2(DEFAULT_XLSX, EARLY_XLSX)
    with open(EARLY_OUT.with_suffix(".log"), "w", encoding="utf-8") as log:
        p = subprocess.Popen([sys.executable, "-u", str(Path(__file__).resolve()), "--early"], cwd=str(ROOT), stdin=subprocess.DEVNULL,
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    EARLY_PID.write_text(str(p.pid), encoding="utf-8")
    print(f"[source audit] started early in the background (pid {p.pid})")


def _alive(pid):
    if os.name == "nt":                     # rehearsal on Windows: os.kill(pid, 0) would end the process there
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, pid)
        if not h:
            return False
        running = k.WaitForSingleObject(h, 0) == 0x102
        k.CloseHandle(h)
        return running
    try:
        os.kill(pid, 0)
        return "Z" not in Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[-1].split()[0]
    except (OSError, ValueError, IndexError):
        return False


def wait_early(wait_s=EARLY_WAIT_S, sleep=None, clock=None):
    """Before another step asks the branch sites itself: let the background comparison finish first (one request at a time per site)."""
    import time
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    if not EARLY_PID.exists():
        return
    end, pid = clock() + wait_s, int(EARLY_PID.read_text(encoding="utf-8") or 0)
    while not EARLY_OUT.exists() and _alive(pid) and clock() < end:
        sleep(2)


def early_result(xlsx, wait_s=EARLY_WAIT_S, sleep=None, clock=None):
    """The result of the background comparison if it is complete and `xlsx` shows exactly the rows it compared, else None (compare now)."""
    import time
    from openpyxl import load_workbook
    from src.audit.source_audit import newest_day_sheet, parse_day_sheet
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    if not EARLY_PID.exists():
        return None
    end, pid = clock() + wait_s, int(EARLY_PID.read_text(encoding="utf-8") or 0)
    EARLY_PID.unlink()
    while not EARLY_OUT.exists() and _alive(pid) and clock() < end:
        sleep(2)
    if _alive(pid) and not EARLY_OUT.exists():         # still asking the sites: two at a time is not allowed
        os.kill(pid, 15)
        print("[source audit] the early comparison did not finish in time -> stopped, comparing now")
        return None
    doc = _read_json(EARLY_OUT) or {}
    if doc.get("status") not in ("ok", "mismatch"):
        return None

    def day(path):
        wb = load_workbook(str(path), read_only=True, data_only=True)
        try:
            name = newest_day_sheet(wb.sheetnames)
            return name, parse_day_sheet(wb[name])
        finally:
            wb.close()

    if day(xlsx) != day(EARLY_XLSX):
        print("[source audit] the day sheet changed since the early comparison -> comparing now")
        return None
    return {**doc, "xlsx": str(xlsx), "early": True}


def main(argv=None):
    _utf8_stdout()
    p = argparse.ArgumentParser(description="Excel day sheet vs Fubon source pages")
    p.add_argument("--xlsx", default=str(DEFAULT_XLSX))
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.add_argument("--index", default=str(DEFAULT_INDEX))
    p.add_argument("--sheet", default=None, help="day sheet to audit (default: newest)")
    p.add_argument("--budget", type=float, default=None, help="time budget in seconds")
    p.add_argument("--email-line", action="store_true", help="print the one-line mail summary")
    p.add_argument("--early", action="store_true", help="internal: the background comparison started by start_early()")
    try:
        args = p.parse_args(argv)
    except SystemExit:
        return 0
    if args.early:
        from src.audit import source_audit as sa
        doc = sa.run_audit(str(EARLY_XLSX))
        tmp = EARLY_OUT.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, EARLY_OUT)
        return 0

    if args.email_line:
        print(email_line_from_files(args.out, args.index))
        return 0

    status = "error"
    try:
        from src.audit import source_audit as sa
        doc = None
        if not args.sheet and Path(args.xlsx) == DEFAULT_XLSX:
            try:
                doc = early_result(args.xlsx)
            except Exception as e:
                print(f"[source audit] early result not usable: {type(e).__name__}: {e}")
        early = bool(doc)
        doc = doc or sa.run_audit(args.xlsx, sheet=args.sheet,
                                  budget_s=args.budget if args.budget else sa.BUDGET_S)
        status = doc.get("status", "error")
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        v = doc.get("verdicts") or {}
        print(f"[source audit] status={status} rows={doc.get('rows')} "
              + " ".join(f"{k}={v.get(k, 0)}" for k in sa.VERDICTS)
              + f" elapsed={doc.get('elapsed_s')}s -> {out}")
        for m in doc.get("mismatches") or []:
            print(f"  MISMATCH row {m['row']} {m['master']} {m['bno']} {m['stock']}: "
                  f"excel {m['excel']} expected {m['expected']} source {m['source']} | {m['reason']}")
        for b in doc.get("unverified_branches") or []:
            print(f"  UNVERIFIED {b['bno']} {b['master']} ({b['rows']} rows): {b['reason']}")
        if doc.get("error"):
            print(f"  error: {doc['error']}")
        annotate(doc)
        # v3.85.6: measured Fubon gaps of the audit -> data/fubon_pacing_log.json (weekly check)
        from src.core.fubon_pacing import append_log
        if not early:
            append_log("source_audit")
    except Exception as e:
        print(f"::warning title=來源比對出錯::{_esc(f'{type(e).__name__}: {e}')}")
    write_output(status)
    return 0


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:      # always exit 0 (KeyboardInterrupt included)
        print(f"::warning title=來源比對出錯::{_esc(f'{type(e).__name__}: {e}')}")
    sys.exit(0)

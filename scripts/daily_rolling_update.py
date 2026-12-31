"""v3.70.0 Phase 3.2 rolling update.

daily-full.yml 在 crawler.py 完成後執行此 script, 達成:
  1. 重 bootstrap phase32_backtest.json (新增今日 → 新樣本進入滾動統計)
  2. 重 regen 今日 Excel (Dashboard 的 alpha sub-banner / quad 命中狀態抓最新)

之所以要 regen Excel:
  crawler.py 內呼叫 excel_report.generate_excel_report 時, phase32_backtest.json
  是「昨日 snapshot」(crawler 還沒重算今日 quad). 等本 script 重 bootstrap 後,
  再 regen 一次 Excel 才能讓今日 dashboard 顯示最新滾動 hit rate.

執行順序 (workflow):
  1. crawler.py (fetch + initial Excel)
  2. daily_rolling_update.py (本 script — refresh backtest + hit log + contribution + regen Excel)
  3. extract_mobile_summary_text.py (萃取 email body)
  4. Commit + push + email

steps:
  Step 1: re-bootstrap phase32_backtest.json (滾動 alpha 統計)
  Step 2: update quad_hit_log.json (實戰 hit 追蹤)
  Step 3: regen Excel (Dashboard 抓最新 backtest + hit 數字)
"""
import json, os, sys, shutil, subprocess
from pathlib import Path

sys.stdout.reconfigure(encoding='utf-8')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 1. 抓最新交易日
with open(ROOT / 'data' / 'index.json', 'r', encoding='utf-8') as f:
    idx = json.load(f)
target_date = idx.get('latest')
if not target_date:
    print("X No latest date in data/index.json")
    sys.exit(1)
print(f"== Rolling update target_date: {target_date} ==")

def _run_script(rel_path, step_label):
    print()
    print(f"{step_label}: {rel_path}")
    result = subprocess.run(
        [sys.executable, str(ROOT / rel_path)],
        capture_output=True, env=os.environ
    )
    if result.returncode != 0:
        print(f"X {rel_path} failed (exit={result.returncode})")
        if result.stderr:
            try: print(result.stderr.decode('utf-8', errors='replace')[-500:])
            except: pass
        return False
    try:
        out_str = result.stdout.decode('utf-8', errors='replace') if result.stdout else ''
        print('\n'.join(out_str.strip().split('\n')[-6:]))
    except Exception as e:
        print(f"  (stdout decode skip: {e})")
    return True


# 2. Re-bootstrap phase32_backtest.json (滾動 alpha 統計)
# 3. Update quad_hit_log.json (實戰 hit 追蹤)
# 2026-12-31: neither reads what the other writes, both spend ~55 s reading the same day files -> at the same time
from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor(max_workers=2) as _ex:
    _boot = _ex.submit(_run_script, 'scripts/bootstrap_phase32_e_anomaly.py', 'Step 1/4')
    _quad = _ex.submit(_run_script, 'scripts/update_quad_hit_log.py', 'Step 2/4')
if not _boot.result():
    sys.exit(1)
if not _quad.result():
    print("  ! quad hit log failed (繼續)")   # 非 critical, 不阻擋

# 3b. v3.75.0: 重算 master_contribution.json (LOO 貢獻度 + 動態 premium tier)
# 原本只在 weekly-loop-audit (週日) 跑, 但 Excel 每天讀它決定 ⭐⭐ premium 標記
# → 名單最多會過期 6 天. quad_hit_log 剛更新完, 這裡順手重算才會同步.
if not _run_script('scripts/analyze_master_contribution.py', 'Step 3/4'):
    print("  ! master contribution failed (繼續, Excel 會退回不標 premium)")

# 4. Re-regen Excel
print()
print("Step 4/4: regen Excel with refreshed backtest + hit log + contribution")
from src.pipelines.crawler_output import decrypt_data
from src.exports.excel_report import _update_monthly_workbook, refresh_premium_masters, remember_top_buyers
from src.core.quarantine import filter_day
# v3.75.0: contribution 剛重算 → 強制刷新 premium 名單 cache, 否則 Excel 拿到舊值
_prem = refresh_premium_masters(ROOT / 'data')
print(f"  premium tier (實測動態): {sorted(_prem) if _prem else '(無人達標)'}")

password = os.environ.get('CHIP_RADAR_PASSWORD', '')
if not password:
    print("X CHIP_RADAR_PASSWORD not set"); sys.exit(1)

src = ROOT / 'data' / f'{target_date}.json'
if not src.exists():
    src = ROOT / 'data' / 'archive' / f'{target_date}.json'
    if not src.exists():
        print(f"X data file not found: {target_date}")
        sys.exit(1)
print(f"  Reading: {src}")

with open(src, 'r', encoding='utf-8') as f:
    enc = json.load(f)
plain = decrypt_data(enc['data'], password, iterations=enc.get('iterations'))
data = json.loads(plain)
data = filter_day(data, target_date)  # v3.80.3: skip quarantined branch-days (data/quarantine.json)

month_str = f"{target_date[:4]}-{target_date[4:6]}"
mp = ROOT / 'data' / 'reports' / f'chip_radar_{month_str}.xlsx'
lp = ROOT / 'data' / 'reports' / 'latest.xlsx'
# v3.80.21: final regen = second build of the night -> no Fubon fetch for the
# transfer-watch sheet (the crawler's build already cached what it fetched)
print(f"  biggest buyers known from the crawl: {remember_top_buyers(target_date, (data.get('limit_up_summary') or {}).get('sniper_top_buyer_index'))}")
from scripts.source_audit import wait_early
from src.exports import excel_report as _xr
_xr.BEFORE_ASKING.append(wait_early)       # a buyer the crawl did not get is asked for only after the background comparison is through
try:                                       # 2026-12-31: an official list that did not answer is asked for once more, the mail text is written next
    from src.fetchers.avoid_official import complete
    complete(ROOT / 'data')
except Exception as _e:
    print(f"  ! official avoid lists not completed ({type(_e).__name__}: {_e})")
_update_monthly_workbook(mp, data['branches'], target_date, transfer_fetch=False)
shutil.copy2(str(mp), str(lp))
print(f"  Regen OK: {mp.name} + latest.xlsx")
# 2026-12-31 owner: the Excel must never be wrong - every list and every line of the mail worked out a second time before it goes out
from src.audit.mail_check import run as _mail_check
from src.exports.excel_report import TRACKED_MASTERS
from src.exports.mail_facts import pool_history
_mc = _mail_check(ROOT / 'data', target_date, data['branches'], TRACKED_MASTERS, pool_history(ROOT / 'data', target_date, TRACKED_MASTERS))
print(f"  Mail check: {_mc['status']} | branches {_mc['branches']}, lines {_mc['lines']} | {_mc['workbook']} {_mc['wrong_lines']} {_mc['missing_lines']} {_mc['error']}")
# v3.85.6: any Fubon request made by this regen (zco) -> data/fubon_pacing_log.json
from src.core.fubon_pacing import append_log as _pacing_log
_pacing_log("rolling_excel", str(ROOT / 'data' / 'fubon_pacing_log.json'))
print()
print(f"== Rolling update DONE ==")

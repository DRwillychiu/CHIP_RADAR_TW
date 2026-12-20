# Workflow Health Report — 2026-12-20

> 自動產生 (weekly cron) 過去 7 天 12 workflows 成功率

| Workflow | File | Runs | Success | Fail | Success % |
|---|---|---|---|---|---|
| 🔴 Workflows Health Monitor | `workflow-health.yml` | 2 | 1 | 0 | 50.0% |
| 🔴 0. Tests (every push) | `tests.yml` | 6 | 4 | 2 | 66.7% |
| 🟡 1. Daily Full Crawl (21:17) | `daily-full.yml` | 28 | 23 | 1 | 82.1% |
| ✅ pages-build-deployment | `pages-build-deployment` | 46 | 44 | 0 | 95.7% |
| ✅ Fubon Pacing Weekly Check | `fubon-pacing-weekly.yml` | 2 | 2 | 0 | 100.0% |
| ✅ 5. Data Heartbeat (資料新鮮度告警) | `heartbeat.yml` | 14 | 14 | 0 | 100.0% |
| ✅ 8. Intraday Settlement First Look (13:35 TW) | `intraday-settlement.yml` | 5 | 5 | 0 | 100.0% |
| ✅ 3. Keepalive (Anti 60-day disable) | `keepalive.yml` | 1 | 1 | 0 | 100.0% |
| ✅ 2. Margin Refresh (Multi-Layer Defense) | `margin-refresh.yml` | 42 | 42 | 0 | 100.0% |
| ✅ 7. Pre-Market Alert (08:50 TW) | `pre-market-alert.yml` | 5 | 5 | 0 | 100.0% |
| ✅ 4. Security Audit (Weekly) | `security-audit.yml` | 1 | 1 | 0 | 100.0% |
| ✅ 9. Settlement Tracking (D-3 ~ D+1, 3x/day) | `settlement-tracking.yml` | 7 | 7 | 0 | 100.0% |
| ✅ 6. TDCC Weekly Holdings (集保大戶週頻) | `tdcc-weekly.yml` | 3 | 3 | 0 | 100.0% |
| ✅ Weekly LOOP Audit (Phase 3.4 + 3.5) | `weekly-loop-audit.yml` | 2 | 2 | 0 | 100.0% |
| ✅ 10. Weekly Summary (本週最後交易日 14:30 TW) | `weekly-summary.yml` | 5 | 5 | 0 | 100.0% |

## ⚠️ Unhealthy Workflows (fail rate > 30%)

- **0. Tests (every push)**: 2/6 fail (33.3%)

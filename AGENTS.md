# Chip Radar TW — 代理契約

繁體中文回報。程式識別字維持英文。Willy 用 Windows，時區 Asia/Taipei。

本檔與 `CLAUDE.md` 必須逐字相同。`python scripts/check_guardrails.py` 會比對，不一樣就失敗。

## 這是什麼

台股分點籌碼觀察站。正式爬蟲、寄信、排程在 GitHub Actions，主機釘死 `ubuntu-24.04`。改程式的完成標準在 Windows 測試，不在正式爬蟲那台機器。

## 完成的定義

三件都要有，缺一不算做完：

1. 執行 `python tests/run_all.py`，退出碼 0。回報要附這行指令，以及輸出最後的 `Summary:` 那一行。只寫「測試通過」不算。
2. GitHub Actions 工作流程「0. Tests (every push)」裡，`windows-latest` 那一職是綠的。只有 `ubuntu-24.04` 綠，不算完成。
3. 打開 `git diff`，確認沒有策略參數、下單路徑、`.env`、金鑰。

Windows 也可以在專案根目錄執行 `verify.cmd`，它做的就是第 1 件。

## 不准做

- 不要下單。不要改下單、實盤開關，也不要改 `scripts/trading_gate.py` 的交易日判斷。
- 不要改 `config/algo_params.yaml`，也不要改策略門檻或回測參數。這種改動會改變結果，先寫進 `缺點.md`，等 Willy 決定。
- 不要讀、寫、提交 `.env`、API key、token、密碼。密碼只從環境變數 `CHIP_RADAR_PASSWORD` 來。
- 不要改 `crawler.py` 的 `"version"` 字串。那會寫進每日產出。版號目前對不齊，數字在 `缺點.md`。

## 改完要看的產物

- `git diff`
- `python tests/run_all.py` 的 `Summary:` 行
- Actions 裡 `windows-latest` 的日誌網址

## 不要拿來當現況的舊檔

`docs/CONTINUATION_GUIDE.md`、`docs/memory.md`、`docs/ONBOARDING.md` 裡的版號與路徑已經過期。以本檔和 `python tests/run_all.py` 為準。已知缺口寫在 `缺點.md`。

## 共用規則（所有 AI 同一套）

- 全域規則只有一份，正本是 ops-state 的 `kit/01_全域_CLAUDE.md`（https://github.com/DRwillychiu/ops-state/blob/main/kit/01_全域_CLAUDE.md）。Claude Code、Codex、Gemini 在筆電分別讀 `~/.claude/CLAUDE.md`、`~/.codex/AGENTS.md`、`~/.gemini/GEMINI.md`，內容同源。
- 本檔只寫這個 repo 專屬的完成條件與禁區，不複製全域規則。兩邊衝突時，採較嚴格的一條。

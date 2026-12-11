# Chip Radar 老闆版 Excel 日報

由 `excel_report.py` v3.26 自動生成,模仿手動版「分點觀察」格式。

## 最新檔案

- [**latest.xlsx**](./latest.xlsx) — 多 sheet, 最近 30 個交易日
  - 每個 sheet 命名 = `YYYYMMDD`,開啟時顯示最新一日

## 結構

- 15 位高手 / 51 個分點 slot (含跨高手共用分點)
- 每分點固定 10 列 (不足以空白填補)
- 12 欄: 高手 / 分點 / 代號 / 標的 / 買進(張) / 賣出(張) / 買進(萬元) / 賣出(萬元) / 淨買差(萬元) / 買均 / 賣均 / 損益(萬)
- L 欄公式: `=F*(K-J)` (賣出張數 × (賣均-買均)),負值紅字

## v3.30.5 風格分流規則 (僅蔣承翰用漲停法)

Excel 抓取法依 master 切換:

| Master | Top N 資料源 |
|---|---|
| ⭐ 蔣承翰 (隔日沖) | **今日漲停股 by 買進金額** (漲跌幅 ≥ 9.5%) |
| 其餘所有 master | 全部個股 by 買進金額 (淨買超 Top N) |

蔣承翰今天若沒搶任何漲停股 → 整列空白 (不 fallback,維持風格純度)。
(v3.26~v3.30.4 原為所有隔日沖/當沖 master 都用漲停法;v3.30.5 依使用者要求縮為僅蔣承翰)

## 每日歷史

近 8 個交易日 (共 8 個檔案):

| 日期 | 檔案 | 大小 |
|------|------|------|
| 2026-12 | [chip_radar_2026-12.xlsx](./chip_radar_2026-12.xlsx) | 375.7 KB |
| 2026-11 | [chip_radar_2026-11.xlsx](./chip_radar_2026-11.xlsx) | 856.3 KB |
| 2026-10 | [chip_radar_2026-10.xlsx](./chip_radar_2026-10.xlsx) | 776.2 KB |
| 2026-09 | [chip_radar_2026-09.xlsx](./chip_radar_2026-09.xlsx) | 728.0 KB |
| 2026-08 | [chip_radar_2026-08.xlsx](./chip_radar_2026-08.xlsx) | 757.6 KB |
| 2026-07 | [chip_radar_2026-07.xlsx](./chip_radar_2026-07.xlsx) | 780.6 KB |
| 2026-06 | [chip_radar_2026-06.xlsx](./chip_radar_2026-06.xlsx) | 743.7 KB |
| 2026-05 | [chip_radar_2026-05.xlsx](./chip_radar_2026-05.xlsx) | 865.2 KB |

---

*Updated: 2026-12-11 13:38*
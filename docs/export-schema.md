# 导出 schema 说明（P9.4 / L4）

`python -m review_tool export` 把本机 SQLite 中的结构化复盘导出为 CSV 或 JSON，便于外部分析。

> **敏感信息**：导出可能含睡眠、体重、饮食、习惯、承诺、实验等个人数据。默认输出目录在 `local/exports/`（gitignore）。**勿**把导出文件提交到公开仓库或直接粘贴给第三方模型。

## 文件一览

| 产物 | 说明 |
| --- | --- |
| `daily_reviews.csv` / JSON 键 | 日复盘主表（字段见 `storage` 的 `COLUMNS` / `schema.sql`；含 v18 `sleep_efficiency_pct` / `bedtime_dev_min`） |
| `personal_tracks.csv` | 个人打卡明细 |
| `adherence.csv` | 按规范项聚合依从率 |
| `data_sources.csv` | 客观字段来源标记（表存在时） |
| `app_usage.csv` | 屏幕应用分钟（表存在时） |
| `experiments.csv` | 行为实验（表存在时） |
| `_schema.json` | 本说明的机器可读指针 |
| `dailylumen.json` | `--format json` 时的单文件打包（含 `_schema`） |

## 口径

- CSV 使用 **utf-8-sig**（Excel 可直接打开）。
- 可选表在旧库尚未迁移时**跳过**，不报错。
- 数字与判定仍以库内字段为准；导出不做二次评分。

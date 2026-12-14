# `local/` — 本机工作区（远程仅占位）

本目录是 DailyLumen **未跟踪内容的唯一父目录**。

- **远程 git**：只应看到本 `README.md` 与 `.gitkeep`（空文件夹占位）。
- **本机**：按需写入复盘 md、截图、`reviews.db`、`exports/`、备份、缓存、**`.env`** 等。
- **`.gitignore`**：`local/**` 全部忽略，仅反白本文件与 `.gitkeep`。

常用子目录（均不入库）：

| 路径 | 用途 |
| --- | --- |
| `samples/` | 真实设备截图样例（如 `mi-fitness/`），仅本机分析；测试请用 `tests/fixtures/` 合成数据 |
| `import/` | 通用导入收件箱；成功 → `processed/`，失败 → `failed/`（附 `.error.txt`） |
| `app_categories.json` / `redact_terms.txt` | 个人应用分类与 LLM 脱敏词表 |

请勿把真实 API Key、日记正文或数据库写进本 README。
换机步骤见 `docs/迁移指南.md`；`local/` 归一见 `docs/隐私与配置归一路线图.md`（M45–M50 ✅）。
能力现状 / Web 看板见 `docs/能力图谱.md`、`docs/Web看板路线图.md`。

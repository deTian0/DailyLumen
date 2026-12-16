# 学习路径助手（Learning Path，代号 LP）可执行待办计划

> **状态**：全量可执行版（拆分为 **核心部分 LP-C0～C11** 与 **非核心部分 LP-N1～N6**），供 Cursor 按 `.cursor/rules/dailylumen.mdc` 顺序自主实施。
> **对齐基线**：DailyLumen `v1.112.0`（1683 passed，覆盖率门槛 83%，已有 L1 脱敏与发送预览、B19 Web 设计变量、`learning_logs` / `review_queue` / `tutor` / `integrations/weread`）。
> **与 [第三轮迭代](第三轮迭代-试运行与学习路径-待办计划.md) 的衔接**：核心部分（LP-C0～C11）**零数据库迁移**，可独立推进；非核心部分仅 `LP-N2`（卡片级间隔重复）需新增迁移，**排在第三轮 R1（迁移 018）之后**，避免迁移号冲突。

---

## 0. 执行规则（Cursor 必读）

1. 开工前读 `.cursor/rules/dailylumen.mdc`、`.workbuddy/skills/dailylumen-conventions/SKILL.md`、`docs/设计说明.md`。
2. **一个任务一个 commit**，提交信息 `type(scope): 描述 (LP-xx)`；完成后把 `[ ]` 改为 `[x]` 并追加 `(commit 哈希)`。
3. **每个任务 DoD**：
   - `.\.venv\Scripts\python.exe -m ruff check .` 无告警；
   - `mypy` 范围内 0 错误；
   - `.\.venv\Scripts\python.exe -m pytest -q` 全绿，覆盖率不低于 83%（新增 `core` 模块 ≥95%）；
   - `tests/architecture` 架构守卫与隐私守卫通过；
   - 前端改动执行 `cd web && npm test && npm run build` 并提交更新后的 `web/dist`（首屏 JS 预算 ≤260 KB，遵循 B19 token 与 WCAG AA）；
   - 对外行为变更同步 `README.md` 与 `docs/设计说明.md`。
4. **不可逆操作先停下问用户**：`git push`、`git tag`、改版本号、删 `local/` 下文件。
5. **跳过规则**：遇到依赖用户输入的任务（如 `LP-C3` 试点主题尚未指定），记录到 §6「待决策」后**跳过并继续下一个任务**，不要停下空等。

---

## 1. 目标、边界与继承约束

- **解决什么**：补齐「目标 → 知识地图 → 选材核实 → 课程体系 → 学习计划 → 单课循环 → 进度/节奏追踪 → 周检/月考/结业」闭环，与现有 `learning_logs` / `tutor` / Web 学习页共用数据源。
- **不做**：
  - 不做提醒/推送/催促；进度与节奏仅中性展示，不写「落后/警告」，不进 `doctor` 告警与收工红绿灯；
  - 不进四维评分（独立指标区，G5）；
  - 不自建静态课程库/题库（选课由 AI 按 Skill 现选并联网核实）；
  - 不做手机端；不爬取付费课程内容。
- **架构与权威约束**：
  - **md 是内容与进度权威**：课程体系、勾选框、笔记与卡片正文以 `local/学习路径/` 下的 md 为准；数据库不存课程大纲，核心版不改 schema；
  - **四层架构**：`core`（零 I/O）← `storage` ← `pipeline` ← `reports` ← `api`；
  - **隐私**：真实路径在 `local/`（gitignore）；测试只用合成夹具；发往第三方模型前必走 L1 脱敏与发送预览。

---

## 2. 文件规范（权威数据契约）

根目录可配：`local/.env` 的 `DAILYLUMEN_LEARNING_PATHS_DIR`（默认 `local/学习路径`）。

```
local/学习路径/
├── README.md                          # 所有路径一览
└── <主题目录>/
    ├── 00-目标与画像.md                # 立项访谈结论、目标级别、实测周投入
    ├── 01-知识地图.md                  # 模块清单 + 先修 mermaid + 每模块核心问题
    ├── 02-课程体系.md                  # ★ 代码唯一解析的进度权威文件
    ├── 03-学习计划.md                  # 周次表、缓冲周、月考日期、里程碑
    ├── 选材表.md                       # 出处、版本、链接、核实日期、替代方案
    ├── 周检.md                         # 每周追加一段，只增不改
    ├── 笔记/
    │   └── M01-U02-xxx.md             # 单课笔记（含费曼复述与 ## 卡片 段）
    └── 检验/
        ├── 2027-01-月考.md            # 月考题目、作答、评分与薄弱点
        └── 结业.md                    # 2000 字综述或讲授复盘
```

**`02-课程体系.md` 语法（标准库手写解析，禁引 PyYAML）**：
```markdown
---
path: econ-macro
label: 宏观经济学
aliases: [宏观, 宏观经济, 宏观经济学]
status: active                         # active | paused | done | dropped
start: 2026-12-16
target_end: 2027-06-30
weekly_hours: 4
---

## M01 国民收入核算 ｜ 先修：无
- [x] U01 GDP 是什么与三种算法 ｜ 1.5h ｜ 曼昆 Ch23
- [ ] U02 名义与实际 GDP ｜ 1h ｜ 曼昆 Ch23
- [ ] U03 CPI 与通胀度量 ｜ 1.5h ｜ 曼昆 Ch24 ⟲

## M02 长期增长 ｜ 先修：M01
- [ ] U01 生产率与增长源泉 ｜ 2h ｜ 曼昆 Ch25

## E1 选修：中国经济视角 ｜ 先修：M02 ｜ 选修
- [ ] U01 ...
```
- 模块行：`## <模块号> <名称> ｜ 先修：<模块号列表|无> [｜ 选修]`（全角/半角 `｜`/`|`、`：`/`:` 均兼容）。
- 单元行：`- [x|X| ] <单元号> <名称> ｜ <预计时长> ｜ <材料出处> [⟲]`；时长支持 `1.5h` / `90min` / `1小时30分`。
- **永不抛异常**：缺字段取缺省，错行收集到 `warnings`（含行号与原因）。
- **与每日复盘衔接**：复盘 md「附录 · 学习记录」格式不变（`- 主题：宏观经济学｜时长：60min｜来源：course｜产出：M01-U02 笔记+卡片`），`ingest` 合并路径 `label + aliases` 归类到 `path` 主键（静态 `LEARNING_TOPICS` 冲突优先）。

---

## 3. 核心部分（Core：LP-C0 ～ LP-C11）

> **目标**：零 DB 迁移，跑通「Skill 工作流 + 模板 + 解析器 + 目录扫描 + ingest 衔接 + CLI + tutor/steward + 只读 API + Web 只读卡片」完整闭环。

### 3.1 规范、Skill 与模板

- [x] **LP-C0 文档口径落库** (commit 493799a)
  - 在 `docs/设计说明.md` 新增「学习路径（LP）」小节：说明权威归属（进度归 `02-课程体系.md`、时长归 `learning_logs`）、独立指标区不进四维、不催不告警原则、文件目录规范。
  - 验收：文档链接与格式检查通过，全量测试通过。

- [x] **LP-C1 编写 Skill：`.workbuddy/skills/learning-path/SKILL.md`** (commit 2d12a42)
  - 包含 YAML front matter（`name: learning-path`、`description` 与触发词：学习路径、课程体系、学习计划、系统学习、周检、月考、结业）。
  - 写清 8 步通用工作流：
    1. 立项访谈（≤6 问，每次 1–2 个；四级目标 L1 通识 30–50h / L2 入门 80–150h / L3 扎实 200–400h / L4 专业仅给建议；读 `daily_reviews.learn_h` 近 4 周实测均值，**排期按实测八成**；进行中路径上限建议 ≤2 条）；
    2. 领域地图（5–8 主干 + 0–3 选修、先修 DAG、每模块一句「学完能回答什么问题」、注明参考教材/名校大纲）；
    3. 选材与核实（主教材 > 公开课 > 入门读物 > 辅助；每模块 1 主 + 至多 1 辅；**必须联网核实**版本/译者/讲者/链接，查不到标「未核实」、严禁编造；顺查微信读书上架情况；每份写替代方案）；
    4. 体系与计划（单元 45–120min；每 4 周 1 缓冲周；月考放每月最后学习周；落盘后跑 `path check`）；
    5. 单课六步循环（问题先行 5m → 输入 → 费曼复述 10–15m → 提炼卡片 3–5 张 → 联系现实 5m → 勾选与复盘记录 2m）；
    6. 周检（读 `tutor --paths` + 本周笔记，按节奏比 `≥0.9 / 0.7–0.9 / 0.5–0.7 / <0.5` 调整，允许 `paused`）；
    7. 月考（10 题：4 概念辨析 + 4 应用分析 + 1 跨模块 + 1 开放论述；薄弱单元标 `⟲`）；
    8. 结业（2000 字综述或向他人讲授复盘；`status: done`；给出下一步方向）。
  - 验收：`.gitignore` 白名单保留该文件；无本机绝对路径与隐私内容。

- [x] **LP-C2 模板骨架：`templates/learning-path/`** (commit 4b7c095)
  - 新建 9 个模板文件（UTF-8 LF，仅占位内容，无隐私）：
    - `00-目标与画像.md`、`01-知识地图.md`、`02-课程体系.md`、`03-学习计划.md`、`选材表.md`、`周检.md`、`笔记/单元笔记模板.md`、`检验/月考模板.md`、`检验/结业模板.md`。
  - 其中 `02-课程体系.md` 模板严格符合 §2 语法，可直接通过后续 `path check`。

- [x] **LP-C3 试点验证（依赖待决策 D1）**（跳过：D1 未指定）
  - 用用户指定的首个主题完整走一遍立项→选材→体系→计划，产出放 `local/学习路径/<主题>/`（不入库），据摩擦修订 Skill。
  - **若 D1 尚未指定，按 §0 规则跳过本项，直接继续 LP-C4**。

### 3.2 核心代码接入

- [x] **LP-C4 纯计算解析引擎：`review_tool/core/curriculum.py`** (commit 30cdeb5)
  - 严禁 I/O（不得 import `os/pathlib/sqlite3/shutil/subprocess/glob`），`as_of` 必须显式传参。
  - 实现纯函数：
    - `parse_curriculum(text: str) -> dict`：返回 `{meta, modules, warnings}`；
    - `progress(cur: dict) -> dict`：`{units_done, units_total, hours_done, hours_total, pct, core_pct, core_done, core_total}`；
    - `next_units(cur: dict, n: int = 3) -> list[dict]`：先修全完成的模块中按序取前 `n` 个未完成单元，含 `redo=True`（`⟲`）者优先；
    - `expected_hours(meta: dict, as_of: str, hours_total: float | None = None) -> float`；
    - `pace(cur: dict, as_of: str, actual_hours: float | None = None) -> dict`：返回 `{expected_h, done_h, actual_h, ratio, label}`，`label ∈ {"正常", "略慢", "偏慢", "暂停中", "已完成", "已放弃", "未开始"}`（中性文案）；
    - `catalog_entry(meta: dict) -> dict | None`：生成 `{"key", "label", "aliases"}`；
    - `validate_curriculum(cur: dict, *, static_keys: set[str] | None = None) -> list[dict]`：校验必填 meta、循环先修、未知先修、重复单元号、与静态主题冲突。
  - 测试：`tests/core/test_curriculum.py`，覆盖正常/容错/全半角/时长格式/先修 DAG/循环先修/跨年日期/暂停与完成状态，**单模块覆盖率 ≥95%**。

- [x] **LP-C5 路径配置与目录扫描：`settings.py` + `review_tool/pipeline/paths.py`** (commit d072dfd)
  - `review_tool/settings.py` 新增 `learning_paths_dir: str`（env `DAILYLUMEN_LEARNING_PATHS_DIR`，默认 `local/学习路径`，纳入相对路径归一化与敏感字段清单检查）；`review_tool/config.py` 导出 `LEARNING_PATHS_DIR`。
  - 新建 `review_tool/pipeline/paths.py`：
    - `load_paths(root=None) -> list[dict]`：扫描子目录中的 `02-课程体系.md`（根目录不存在返回 `[]`，不报错）；
    - `load_path(key: str, root=None) -> dict | None`；
    - `topic_catalog(root=None) -> list[dict]`：返回所有路径的目录条目；
    - `merged_learning_topics(root=None) -> list[dict]`：合并 `LEARNING_TOPICS` 与 `topic_catalog`（**静态目录优先**，同 key 或同 alias 不覆盖静态项）；
    - `scaffold_path(label: str, key: str, *, root=None, templates_dir=None) -> str`：从 `templates/learning-path/` 复制骨架并填好 `path`/`label`/`start`，目标目录已存在时抛 `FileExistsError` 拒绝覆盖。
  - 测试：`tests/pipeline/test_paths.py`（全用 `tempfile.TemporaryDirectory` 合成夹具）。

- [x] **LP-C6 复盘记录衔接：`pipeline/parse.py` & `pipeline/ingest.py`** (commit f5d56bb)
  - `parse_learning_section` 调用处传入 `merged_learning_topics()`（可透传可选参数以保持向后兼容与单测隔离）。
  - 测试：补 `tests/pipeline/test_ingest.py` 用例，验证路径别名命中 → 落库 `topic_key = path`、与静态主题冲突时静态优先、无路径目录时行为与历史完全一致。

- [x] **LP-C7 CLI 命令集：`review_tool/reports/path.py` + `__main__.py`** (commit b07f009)
  - 注册子命令 `path`：
    - `path list [--json]`：列出所有路径状态、进度、主干占比、节奏、下一课；
    - `path show <key> [--json]`：模块树、每模块进度、先修关系、下一课、格式提示；
    - `path next [<key>] [--n 3] [--json]`：输出进行中路径的下一课；
    - `path check [<key>] [--json]`：校验所有或指定路径，有 error/warning 列表，存在 error 时返回退出码 1；
    - `path new <label> --key <key> [--json]`：生成骨架目录（已存在返回非 0，不覆盖）。
  - 测试：`tests/reports/test_path_cli.py`；同步 `README.md` 命令表及现有 CLI 命令列表测试。

- [x] **LP-C8 报告接入：`reports/tutor.py` + `reports/steward.py`** (commit ae6b5c3)
  - `tutor.collect()` 新增 `include_paths: bool = True`、`paths_dir=None`，返回 `paths` 列表（每条含进度、节奏、下一课、本周 `learning_logs` 对应 `topic_key` 实际时长、warnings）。
  - `tutor.render()` 新增「学习路径」段（无路径时不占位或简短提示；中性文案，不写「警告/落后」）。
  - `tutor` CLI 支持 `--paths` / `--no-paths`（默认开启，可由 `LEARNING_WEEK_RULES["paths_enabled"]` 控制）。
  - `steward.py` 周段附一行路径摘要（不触网）。
  - 测试：扩充 `tests/reports/test_learning.py` 与 `tests/reports/test_steward.py`（文本与 `--json` 对拍）。

- [x] **LP-C9 只读 API：`api/life_queries.py` + `api/routes_life.py`** (commit 960ce62)
  - `life_queries.tutor()` 响应自然带上 `paths`（只读、不重建队列）。
  - 新增 `life_queries.paths(conn, as_of=None)` 与 `life_queries.path_detail(conn, key, as_of=None)`。
  - `routes_life.py` 注册只读路由 `GET /api/paths` 与 `GET /api/paths/{key}`（不存在返回 404）。
  - 测试：扩充 `tests/api/test_life_api.py`（对拍 CLI、锁只读库字节不变、404 校验）。

- [x] **LP-C10 Web 只读路径卡片：`web/src/components/PathCard.jsx` + `web/src/pages/Life.jsx`** (commit a8cc71e)
  - 在「生活管家 → 学习」页顶部展示路径卡片列表：名称、状态标签、进度条（含主干占比）、节奏标签、下一课、本周计划/实际时长；点击展开只读模块树（显示先修与 `⟲` 标记）。
  - 遵守 B19 设计变量（三套主题对比度 ≥ WCAG AA）、首屏 JS 预算 ≤260 KB。
  - 测试：新增前端单测，运行 `npm test && npm run build` 并提交 `web/dist`。

- [x] **LP-C11 核心版收尾** (commit 3f6a745)
  - 全量回归：`ruff`、`mypy`、`pytest`（覆盖率 ≥83%）、`tests/architecture`、前端测试与构建。
  - 更新 `docs/设计说明.md` 变更日志与 `README.md` 学习路径说明。
  - **版本号升级与 tag 先问用户，不擅自修改**。

---

## 4. 非核心部分（Non-Core：LP-N1 ～ LP-N6）

> **前提**：核心部分（LP-C0～C11）验收通过后再开始。以下模块解耦，可按顺序或挑需要的做。

- [x] **LP-N1 Web 受控勾选单元（写操作）** · `911f2ce`
  - `core/curriculum.py` 新增纯函数 `toggle_unit_line(text, module_id, unit_id, *, done=None, redo=None) -> tuple[str, dict]`（仅单行精准替换，其余字节完全不变）。
  - 新建 `review_tool/api/writes/paths.py`，接入现有写操作开关（`--enable-write`）：写前走 B1 备份 `02-课程体系.md` → 写入 → 用 `parse_curriculum` 回读校验（失败自动回滚）。
  - `api/routes_write.py` 新增 `POST /api/paths/{key}/toggle`（支持 `dry_run=true` 返回行级 diff）。
  - Web `PathCard.jsx` 在 `health.readonly === false` 时显示可勾选框与 `⟲` 切换按钮。
  - 测试：只读模式 403、写前备份、回读校验与失败回滚、单行无副作用、前端单测与构建。

- [ ] **LP-N2 卡片级间隔重复系统（唯一 DB 迁移，排在 R1 迁移 018 之后）**（**暂跳过**：当前 `SCHEMA_VERSION=17`，第三轮 R1 `018_sleep_efficiency_regularity` 未落地；按计划不得抢占 018。待 R1 完成后顺延为 019 再做。）
  - **权威边界**：卡片正文（问/答）归 `笔记/*.md` 的 `## 卡片` 段；复习状态（`stage/due_date/streak/lapses`）归数据库，删卡自动归档不丢历史。
  - **数据库迁移**（`019_learning_cards`，按落地时序顺延）：
    - `learning_cards(card_key PRIMARY KEY, path_key, unit_id, question, answer, source_file, stage, due_date, last_reviewed, streak, lapses, archived, updated_at)`
    - `card_reviews(id INTEGER PRIMARY KEY AUTOINCREMENT, card_key, reviewed_at, rating, prev_stage, next_stage)`
    - 同步 `schema.sql`、`storage/schema_defs.py`、`migrations/registry.py`；遵守 B2 规范（备份 → 事务 → `integrity_check` / `foreign_key_check`，支持 `--dry-run`）。
  - **模块**：
    - `core/cards.py`（零 I/O）：解析 `## 卡片` 段生成稳定 `card_key`（`path_key:unit_id:hash8`）；间隔 `[1, 3, 7, 16, 30]`；评「会」升 1 档、「模糊」不变、「不会」回退至 0 档；
    - `storage/cards_repo.py`：CRUD、到期查询、写入 `card_reviews`；
    - `pipeline/cards_sync.py`：扫描路径 `笔记/*.md` 同步卡片入库；
    - CLI：`path cards sync [<key>]`、`path cards due [<key>] [--json]`、`path cards review [<key>] [--limit 5]`；
    - API & Web：`GET /api/paths/{key}/cards/due`（只读）、`POST /api/cards/{card_key}/review`（写模式翻卡评分）。
  - 测试：`reviews.example.db` 升级与幂等、`--dry-run` 不改库、`core/cards.py` 覆盖率 ≥95%、API 与前端测。

- [x] **LP-N3 微信读书划线自动归档** · `5773c26`
  - `core/weread_archive.py`（零 I/O，与 curriculum 并列）纯函数：解析 `选材表.md` 书名映射、格式化带 `<!-- weread:<id> -->` 幂等去重标记的摘录块。
  - 新建 `review_tool/pipeline/weread_archive.py`：复用 `integrations/weread` 拉取划线 → 匹配到路径 `笔记/微信读书摘录-<书名>.md` 或对应单元笔记 `## 微信读书摘录` 段；默认 `--dry-run` 预览新增条数，加 `--apply` 先备份再幂等追加，**绝不覆写手写段落**；鉴权/网络失败 soft-fail（rc=0 段内提示）。
  - CLI：`path sync-weread <key> [--apply] [--json]`。
  - 测试：mock 微信读书返回，验证重复运行 0 新增、手写内容零改动、异常 soft-fail。

- [x] **LP-N4 AI 辅助月考出题与周检草稿** · `07aa3cb`
  - 新建 `review_tool/reports/path_ai.py`：
    - `path quiz <key> --month YYYY-MM [--preview|--apply]`：汇总当月已完成单元笔记 → 生成 10 题月考草稿到 `检验/YYYY-MM-月考.md`（带待人审头，已存在不覆盖）；
    - `path review-draft <key> [--preview|--apply]`：汇总本周 `tutor --paths` 进度与笔记「没搞懂的」→ 生成周检草稿 → `--apply` 确认后追加到 `周检.md`。
  - 双模式严格守界：`workbuddy` 模式输出结构化素材包供宿主 AI 接手；`deepseek`（OpenAI 兼容 API）模式复用 L1 接入层，**外发前必经脱敏 + `--preview`；CLI `--apply` 外发另须 `--yes-send`**。
  - 测试：脱敏回归测试（隐私不外泄）、mock LLM 契约测试、`--preview` 零写盘。

- [x] **LP-N5 投入校准、未归类提示与看板增强** · `4dee1b9`
  - `tutor.py` 路径段末附「本周未归类学习主题」提示，便于补充 `aliases`。
  - `path stats <key> [--json]`：统计「已完成单元预计总时长 vs `learning_logs` 实际总时长」，输出个人估算系数，反哺后续排期。
  - Web `Life.jsx` 学习路径区增加状态筛选（进行中 / 暂停 / 已完成）与单路径只读详情抽屉（知识地图摘要、选材表、近期周检）。
  - 测试：纯计算单测、`tutor` 对拍、前端单测与构建。

- [x] **LP-N6 非核心版收尾** (commit 6c7a207)
  - 全量回归测试（`ruff` / `mypy` / `pytest` / 覆盖率 ≥83% / 架构与隐私守卫 / `web/dist`）。
  - 更新 `docs/设计说明.md`（含迁移记录、写操作清单、AI 边界）与 `README.md`；**改版本号与 tag 先问用户**。

---

## 5. 依赖与推荐执行顺序

- **核心链路**：`LP-C0` → `LP-C1` → `LP-C2` →（`LP-C3` 若已定 D1，否则跳过）→ `LP-C4` → `LP-C5` → `LP-C6` → `LP-C7` → `LP-C8` → `LP-C9` → `LP-C10` → `LP-C11`
- **非核心链路**：`LP-N1` → `LP-N2`（需在 R1 迁移 018 后）→ `LP-N3` → `LP-N4` → `LP-N5` → `LP-N6`

---

## 6. 待决策

| 编号 | 问题 | 默认口径 | 状态 |
|---|---|---|---|
| **D1** | 第一个试点主题与目标级别（供 `LP-C3`） | 由用户指定（如「经济学 L2 入门」） | 未答 → 已跳过 LP-C3 |
| **D2** | 同时进行中的路径上限 | 最多 2 条 | 采用默认 |
| **D3** | 核心版后非核心的执行顺序 | 按 LP-N1 → N2 → N3 → N4 → N5 → N6 | 采用默认 |
| **D4** | 版本号升级与打 tag | 阶段收尾后先问用户再改 | 采用默认 |

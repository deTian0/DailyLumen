# review_tool — 包级说明（速查）

> 每日复盘数据管道：`md → 解析 → 评分 → SQLite → 周/月分析 / 体检 / 导出`。
> 本文件是**包内速查**；使用说明见仓库根目录 [`README.md`](../README.md)，
> 完整规则（评分口径、统计口径、字段含义、设计要点、变更日志）见 [`docs/设计说明.md`](../docs/设计说明.md)。

## 分层架构

依赖只能自上而下，由 `tests/architecture/test_architecture.py` 用 ast 强制（破坏分层 → CI 红）：

```
reports   ->  pipeline  ->  storage  ->  core
(读库产出)    (md <-> 库)   (SQLite)   (纯规则)
```

- **`core/` 领域层**：零 I/O —— 禁止 `sqlite3` / `os` / `pathlib` 等，可脱离库与文件系统单独测试。
- **`storage/` 持久化层**：`import sqlite3` **只允许出现在这里**，SQLite 是唯一出入口。
- **`pipeline/` 数据流转层**：复盘 md ↔ 库（解析 / 入库 / 回写 / 转换 / 生成 / 导出）
  ＋ 外部素材源（ClickUp / 练练健身 → 素材简报，只读）与受控回写（``clickup-push`` / ``clickup-habit`` / ``clickup-task``；默认 dry-run）。
- **`reports/` 产出层**：读库生成面向人的结果（分析 / 体检 / 熔断 / AI 上下文 / 分数维护）。
- 包根的 **`config.py`**（门面）+ **`settings.py`**（凭据 / 环境差异）是可配置层；
  **`__main__.py`** 是纯路由。个人参数与业务规则仍改 `config.py`；API Key 只进 `.env`。

## 模块地图

### 包根
| 模块 | 职责 |
| --- | --- |
| `settings.py` | Pydantic Settings（M46）：默认读 `local/.env` + env 覆盖 + 类型校验 |
| `config.py` | 门面：路径 + `PROFILE` / `PERSONAL_ITEMS` / `HABITS` / `FOOD_LIB` / `KS_DEFAULTS` / `SCORE_THRESHOLDS` / `BODYWEIGHT_MOVES` / `TRAINING_MOVES` / `COACH_RULES` |
| `schema.sql` | 建表语句（含 CHECK 约束），与 `reviews*.db` 同在包根 |
| `__init__.py` | 包公共 API（对外唯一契约，`__all__`） |
| `__main__.py` | **纯路由**：只派发子命令，参数由各模块自己解析（单一来源，杜绝静默丢参） |

### core/ —— 领域层（零 I/O）
| 模块 | 职责 |
| --- | --- |
| `util.py` | 时间与数值转换（`clock_to_minutes` / `to_int` / `to_float` / `slugify`） |
| `tracks.py` | 打卡项归一化：自由文本 → 规范 `track_key` / `item_key`；共用 `normalize_item` |
| `bodyweight.py` | 徒手训练折算：描述里的动作 → 运动分钟（段落门控 + 上下限） |
| `body.py` | 体征纯规则：BMI / 分档 / 7 日均 / 周变化 / 距目标 / 外推周数（零 I/O） |
| `training.py` | 训练明细行解析 + 合计 + 推荐规则纯函数（零 I/O） |
| `habits.py` | 行为习惯：归一化 / 依从率 / streak / 断更（零 I/O；与 tracks 隔离） |
| `nutrition.py` | 营养缺口：宏量判定（与 ai_review 同源）/ 贪心组合 / 三餐结构 / 极端值（零 I/O） |
| `learning.py` | 学习主题归一化 + 间隔重复队列推算（零 I/O；队列可从 logs 重建） |
| `nutrition_items.py` | 食物明细：附录表格解析 + 餐次归一化 + 合计 / 分组（零 I/O；v9 / M25） |
| `promises.py` | 承诺：改进点 / 明日 Top 3 解析 + 约束抽取（`60min`/`≤70g`/`23:30 前`）+ 桶分类 + **显式放弃判定**（零 I/O；v10 / M29，v1.37.0 加 `declined`） |
| `clickup_done.py` | ClickUp 任务名解析：`姓名-工时-描述` → owner（=下发人）/ minutes / subject；**整表都是本人执行记录**（`is_self` 恒 True，不看 assignee 也不排姓名前缀；零 I/O；v11 / M30，v1.37.1 修正） |
| `score.py` | 四维评分规则（健康加权子项；工作/学习/生活时长分档） |

### storage/ —— 持久化层
| 模块 | 职责 |
| --- | --- |
| `db.py` | SQLite 读写 + `PRAGMA user_version` 增量迁移 + `prune_personal_tracks` + 体征 / 训练 / `upsert_habit_log` / `load_habit_logs` |

### pipeline/ —— 数据流转层（md ↔ 库）
| 模块 | 职责 |
| --- | --- |
| `parse.py` | md → 结构化 dict（兼容 ```` ```data ```` 块 / HTML 注释块 / 纯文本散落三种格式）；体征 → `_body_metrics`；训练明细 → `_training`；`has_tracks_section` 供打卡对账判断权威性 |
| `ingest.py` | 扫描 / 解析 / 折算 / 补零 / 评分 / 入库；体征 → `body_metrics`；训练 → `training_sessions` / `training_items` |
| `sync_docs.py` | 把库里的四维分回写到复盘 md（附录数据块 + 「六、四维评分」表） |
| `import_history.py` | 语雀历史复盘 → 标准格式转换（输出到 `每日复盘/复盘/YYYY-MM/`） |
| `new_day.py` | 生成当天复盘文件（写入 `每日复盘/复盘/YYYY-MM/`）；**默认关闭**，见 `config.FEATURES` |
| `clickup.py` | **ClickUp → 素材简报**（按 `date_closed` 归日；`--with-habits` 附习惯段并同步 `habit_logs`） |
| `habit_sync.py` | **ClickUp 习惯 → habit_logs**（唯一 ClickUp→库写方向；幂等；不改写已有 done） |
| `clickup_sync.py` | **复盘入库 → 勾「每日复盘总结」**（默认 dry-run；`--apply` 真写 + GET 回读） |
| `clickup_habit.py` | **受控代勾习惯**（v1.83.0 / B15：仅 `lianlian`「练练健身」；默认 dry-run；**不**写 `habit_logs` / 训练表） |
| `clickup_task.py` | **偶发建任务 / 改状态 / 评论**（v1.60.0 / I2；默认 dry-run；不写 `habit_logs`） |
| `clickup_pull.py` | **ClickUp 已完成任务 → `clickup_done` 快照**（按整天替换；离线可查；v1.37.0） |
| `keepstrong.py` | 练练健身客户端（读 + 受控写）；M20 起 records 只留 `completed` |
| `keepstrong_render.py` | 练练记录 → 素材 md（纯函数、零 I/O） |
| `keepstrong_sync.py` | 练练 → 复盘 md（幂等标记块 + `训练日:`/`体重_kg`）+ 可选 ingest |
| `export.py` | 导出 CSV / JSON（含依从率表） |
| `mirror.py` | **local/ 未追踪文件 → 目标目录镜像**（默认 dry-run；manifest+hash 守护同步删除；`.env` 永不镜像） |
| `streak.py`（reports） | 正向连续：复盘 / 训练 / 打卡 |

### reports/ —— 产出层
| 模块 | 职责 |
| --- | --- |
| `analyze.py` | 周 / 月聚合报告（含补剂依从率 + **行为习惯依从率分栏** + 训练结构） |
| `body.py` | 体征趋势：最新值 + BMI + 7 日均 + 周变化 + 距目标（`--json`） |
| `coach.py` | 训练教练建议：达标 / 渐进 / 恢复 / 部位轮换（每条带依据；`--json`） |
| `habits.py` | 行为习惯报告：依从率 / streak / 断更；`--sync` 调 `habit_sync` |
| `nutrition.py` | 营养缺口报告：当日/近窗缺口 + FOOD_LIB ≤3 种具体动作 + **当日食物明细下钻**（`--json`；v1.35.0） |
| `promises.py` | 承诺对账：次日证据型判定（兑现 / 未兑现 / **明写不设** / 无法判定 / 次日未记录），兑现率只算可判定子集；工作旁证另列（`--json`；v1.37.0） |
| `clickup_done.py` | 某天 ClickUp 完成了什么（写复盘时的「今日事实」；离线读快照，不联网；整表都是本人执行记录，姓名位=下发人；v1.37.0，口径 v1.37.1 修正） |
| `tutor.py` | 学习/复习报告：今日待复习 + 本周主题/投入/产出物（`--json`） |
| `steward.py` | 总管家编排：`--slot morning\|evening\|week`（只调用既有模块，数字可溯源） |
| `chart.py` | 离线 SVG：默认四维趋势；`--type body|training|nutrition|all`（目标带 / 柱状 / 双轴） |
| `correlate.py` | 跨维关联：睡眠/训练/体重/热量/学习；样本不足 10 仅观察；相关≠因果 |
| `search.py` | 全文检索：`local/search.db` FTS5；CLI `search` / `--rebuild` |
| `themes.py` | 近窗卡点：关键词频 + `PROMISE_BUCKETS`；可选 LLM 润色走统一接入层 |
| `doctor.py` | 数据体检：schema / 对账 / 熔断 / 体征 / **R3 习惯隔离** / **习惯断更** / **承诺覆盖**（后三项建议性） |
| `fuse.py` | 熔断检测：低分双条件（绝对+相对基线，v1.38.0）+ 近 7 日 vs 前 28 日均值漂移 |
| `ai_review.py` | 「AI 评价与建议」的确定性上下文（当日事实 + 7 日均值 + 命中规则；宏量判定复用 core.nutrition） |
| `recompute.py` | 按当前规则重算库中四维 / 系统分（默认只试算，`--apply` 落库） |

## 命令行速查

```bash
python -m review_tool version                       # 版本
python -m review_tool new-day [YYYY-MM-DD] [--force]   # 生成当天文件 → 复盘/YYYY-MM/
python -m review_tool ingest [文件] [--overwrite] [--prune-tracks] [--allow-ai-draft]  # 默认跳过未定稿
python -m review_tool week [周号] [--json] [--polish]  # 周报；--polish 仅叙述润色（deepseek）
python -m review_tool week-done [ISO周] [--json]       # 本周做成了什么（ClickUp + 三件事）
python -m review_tool month [YYYYMM] [--json] [--deep] [--polish] # 月报；--deep = 深评素材
python -m review_tool ai-context YYYY-MM-DD            # AI 上下文（当日 + 7 日趋势 + 关注点；纯本地）
python -m review_tool llm-day --image 图 [--image …] --date 日 [--kind …] [--review] [--write] [--archive-inbox] [--diff]
python -m review_tool llm-finalize YYYY-MM-DD [--write]   # 定稿；写前数据块+七、AI 并排 diff
python -m review_tool inbox-archive --date 日 --file 图 [--write]  # 收件箱→已处理/日/（优先移动）
python -m review_tool llm-review YYYY-MM-DD [--write] [--diff]  # DeepSeek→「七、AI」草稿（默认 dry-run；仅 deepseek）
python -m review_tool llm-vision --image 图 --date 日 [--kind diet|sleep|screen] [--write] [--diff]
python -m review_tool import-history [--check] [--src 目录]   # 旧格式转换（--check 仅预览）
python -m review_tool clickup [YYYY-MM-DD] [--out 目录] [--stdout] [--list ID] [--with-habits]
python -m review_tool clickup-push [YYYY-MM-DD] [--apply]   # 勾「每日复盘总结」（默认 dry-run）
python -m review_tool clickup-habit --habit lianlian [--date D] [--apply]  # B15 代勾「练练健身」（默认 dry-run）
python -m review_tool clickup-task --create|--status|--comment … [--apply]  # 偶发写任务（默认 dry-run）
python -m review_tool clickup-pull [--days N]               # 已完成任务 → clickup_done 快照
python -m review_tool clickup-done 2026-10-20               # 那天完成了什么（写复盘用）
python -m review_tool keepstrong [--date D] [--write] [--ingest]
python -m review_tool doctor                           # 体检 + 收工摘要 + 今日红绿灯
python -m review_tool day-help [日] [--mode …]         # 一日三步 + 可复制命令（按 mode）
python -m review_tool finalize [--date D] [--apply]    # 入库分数收口（≠ llm-finalize）
python -m review_tool body [--json]                    # 体征趋势（BMI / 均线 / 距目标）
python -m review_tool coach [YYYY-MM-DD] [--json]      # 训练教练建议（达标 / 渐进 / 恢复 / 轮换）
python -m review_tool habits [--json] [--sync ...]     # 行为习惯报告 / ClickUp→habit_logs
python -m review_tool daily-pull [--date D] [--apply]  # 夜间采集拉齐（会打网；默认 dry-run）
python -m review_tool promise-draft / three-things-draft / improve-draft [--date D]
python -m review_tool nutrition [YYYY-MM-DD] [--json]  # 营养缺口 + FOOD_LIB 建议
python -m review_tool promises [起始] [结束] [--json]  # 承诺对账
python -m review_tool tutor [YYYY-MM-DD] [--json]      # 学习/复习队列
python -m review_tool steward --slot morning|evening|week […]  # 总管家编排
python -m review_tool fuse                             # 熔断检测（有绝对熔断时 exit=1）
python -m review_tool sync-docs [--check]              # 库中分数回写到 md（--check 仅报告）
python -m review_tool recompute-scores [--apply]       # 按规则重算四维/系统分（默认试算）
python -m review_tool export [--format csv|json] [--out 目录] [--stdout]
python -m review_tool mirror [--apply] [--src 目录] [--target 目录] [--no-prune] [--force]  # local → vault 镜像（默认 dry-run）
python -m review_tool stats [--json]                   # 一键统计（文档取数）
python -m review_tool chart [--type body|training|nutrition|all] [--out 目录] [--stdout]
python -m review_tool correlate [--json] [--min-samples N]   # 跨维关联（样本不足 10 仅观察）
python -m review_tool search [--rebuild | <关键词>] [--from D] [--to D] [--json]
python -m review_tool themes [--days N] [--end D] [--json] [--polish]  # 近窗卡点主题
python -m review_tool serve [--host …] [--port …] [--enable-write]  # Web 看板（需 web extra + DAILYLUMEN_WEB_KEY）
python -m review_tool version
# 权威列表：python -m review_tool -h（当前 54 子命令；new-day 默认关闭）
```

## 目录约定

```
每日复盘/
├── 复盘/YYYY-MM/     # 标准复盘源（ingest 只扫这里）——日复盘 + 周/月总结
├── 收件箱/           # 晨间素材 / 真实截图投放，不参与 ingest
├── 草稿箱/           # AI / 候选未定稿，不参与 ingest（v1.56.1）
└── 历史源复盘/        # 旧格式源归档，不参与 ingest（需先 import-history 转换）
```

## 数据与安全

- `reviews.db` 是**唯一数据源**（含个人数据，勿提交）；`reviews.example.db` 是空库模板
  （与当前 schema 同版，见 `tests/storage/test_example_db.py` 守卫）。
- **分数单一权威（v1.4.0 起）**：库为准、md 由 `sync-docs` 渲染。改评分规则后跑
  `recompute-scores --apply && sync-docs` 全库统一；`doctor` 的 `[分数一致性]` 段
  会点名「库值与字段重算不符」的行。upsert 仍用 `COALESCE`，防止空值刷掉已有数据。
- 改 schema 必须走迁移流程：**备份 → 副本验证 → 快照逐列 diff → 落真库**
  （流程与零依赖比对脚本见 `~/.workbuddy/skills/sqlite-safe-migration`）。
- 迁移完毕后跑 `doctor`：`md↔DB` 对账为 0、结论「数据健康」才算通过。
- **打卡对账**：`upsert_personal_track` 只增不删，源文本规范 ID 变化会留下陈旧键
  （同一剂量被重复计入依从率）。`doctor` 的 `[打卡对账]` 会报出来，
  清理用 `ingest --prune-tracks`（默认关闭；仅当打卡章节确实解析到才删）。

## 测试与代码风格

```bash
python -m unittest discover -s tests -t .   # 全量（测试数以跑为准）；业务测不另引第三方
ruff check .                                # 静态检查（CI 同款）
```


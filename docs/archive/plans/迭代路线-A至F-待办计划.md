# DailyLumen 迭代待办计划(A–F 全量)

> 生成于 2026-12-14。交给执行模型按本文逐项完成。上一份计划见 [优化检查清单与待办计划.md](优化检查清单与待办计划.md)(T19、T22 未完成,已并入本文 A2、A3)。
> 基线:1365 测试通过 / 2 skipped,覆盖率 80%(门槛 78%),Vitest 119 通过,首屏 JS 245 KB,mypy 剩余 56 处错误(主要在 `config.py`)。

## 0. 执行规则(必读)
1. **开工前**先读 `.cursor/rules/dailylumen.mdc`、`CONTRIBUTING.md`、`docs/设计说明.md`,遵守分层(core · storage · pipeline · reports · api · integrations)和 `tests/architecture` 守卫。
2. **一次只做一个任务(一个编号)**:一个任务 = 一个 commit(含测试与文档)。不要跨任务混提交。提交信息格式 `type(scope): 描述 (编号)`。
3. **每个任务的验收(DoD)**,全部满足才能打勾:
   - `ruff check .` 无告警;`pytest -q` 全绿;覆盖率不低于当前门槛;
   - 前端改动:`cd web; npm test; npm run build` 通过,并提交更新后的 `web/dist`(`test_web_dist.py` 守护);
   - 新行为有测试;对外行为变更需更新 `README.md` / `docs/设计说明.md` 变更日志;
   - 涉及写盘或 schema:先备份,写后回读校验(参考 safe-write / sqlite-safe-migration 约定)。
4. **隐私红线**:不得提交 `local/**`、`.env`、真实复盘内容、token;测试一律使用合成数据。
5. **不确定就停**:遇到本文没有覆盖的产品决策,记录到文末「待决策」并跳过该任务,不要自行拍板。
6. 命令需要在**沙盒外/本机真实环境**中运行(使用 `.venv`,uv 管理)。
7. 完成后把 `[ ]` 改为 `[x]`,并在任务后追加 `(commit 哈希 / 版本号)`。

## 1. 建议顺序
A → B1/B2 → B3–B5 → C1 → C2–C4 → C6 → D1/D2 → D3–D6 → E → C5/C7 → F。
(质量与数据安全先行;产品功能其后;开源就绪最后。)

---

## 阶段 A:收尾与质量加固
- [x] A1 mypy 收敛:把 `review_tool/config.py` 的宽字典类型改为 `TypedDict` 或 pydantic 模型,清零当前 56 处错误;CI 增加 `mypy` 步骤(范围 `core/` + `storage/` + `config.py`),并保持 0 错误。(`4bff5a5`)
  - 验收:`mypy` 在上述范围 0 错误;CI 新增步骤通过。
- [x] A2 补齐缺失的返回值标注(约 82 个函数);启用 ruff `ANN` 规则中的 `ANN201/ANN202`(公共/私有函数返回值),存量用一次性修复,新增违规 CI 失败。(`178aaaa`)
- [x] A3 前端接入 ESLint + Prettier(`web/`),配置 React/Hooks 规则;修复存量告警(可分批,禁止大范围改动业务逻辑);CI `web` job 加 `npm run lint`。(`e2a230a`)
- [x] A4 测试质量抽查:对 `reports/` 与 `pipeline/` 中覆盖率 <70% 的模块列清单,补针对性断言(重点是边界、空数据、跨年周);用 `mutmut` 或手工变异抽样 3 个核心函数(评分、streak、promises),验证测试能抓到变异,输出报告到 `docs/plans/`。(`adfec3e`)
- [x] A5 覆盖率门槛上调到 82%(先补测试,再改 CI 的 `--fail-under`);此后每个阶段结束若覆盖率升高则同步上调。(`a43d31e`)
- [x] A6 拆分大文件(行为不变,靠现有测试守护,保持对外导入路径兼容):
  - [x] A6.1 `reports/analyze.py`(尤其 `render_week_md`)按 section 拆分 (`a95d243`)
  - [x] A6.2 `config.py` 按领域拆分子模块 (`b6226db`)
  - [x] A6.3 `pipeline/keepstrong.py`(`_parse`、`main`) (`f4badf6`)
  - [x] A6.4 `pipeline/vision_intake.py`(`run_vision_intake`)、`reports/monthly.py`(`build_month_deep`) (`2d6f592`)
  - 目标:函数 ≤80 行,文件 ≤800 行。

## 阶段 B:数据可靠性
- [x] B1 自动备份与恢复: (`30fa48d`)
  - 每次写库前(CLI 与 API 写路径统一在 `storage/db.py` 的写入入口)做 SQLite `backup` 快照到 `local/backups/`,文件名含时间戳与触发来源;
  - 保留策略可配置(默认最近 14 份 + 每周 1 份),自动清理;
  - 新增 CLI:`backup`(手动)、`restore <file>`(恢复前先再备份当前库,并要求确认标志);
  - 验收:测试覆盖备份生成、保留清理、恢复后数据一致、备份目录被 `.gitignore` 覆盖。
- [x] B2 迁移规范化:引入 `schema_version` 表与有序迁移脚本目录;每次迁移 = 升级前备份(复用 B1)+ 事务执行 + 升级后校验(`PRAGMA integrity_check`、`foreign_key_check`);提供 `migrate --dry-run`;补迁移测试(从旧版本示例库升级,见 `review_tool/reviews.example.db`)。(`6c56ac5`)
- [x] B3 `doctor` 数据一致性检查:孤儿记录、日期断档、评分与原文不一致、重复键;每项给出严重级别和可复制的修复命令;支持 `doctor --fix`(仅修复可安全自动修复项,其余只提示)。(`68fa17e`)
- [x] B4 复盘 Markdown ↔ 数据库校验:检测 md 被手改后未重新入库(或相反),CLI 输出差异;Web 看板在对应日期显示「md 与库不一致」提示(只读,不自动覆盖)。(`7529d1b`)
- [x] B5 并发写保护:梳理 Web 与 CLI 同时写库的场景,统一 `busy_timeout` 与重试,补并发测试(多线程/多进程写同一库不丢数据、不死锁)。

## 阶段 C:洞察与智能
- [x] C1 周期复盘自动草稿:每周一生成「上周数据 + 趋势 + 承诺兑现」草稿(落盘到 local 下的周总结目录,沿用现有周总结格式),可选 LLM 润色(复用 `report_polish` 与 `llm_contract`);提供 CLI `week --draft` 与 Web 入口;草稿须标注"待确认",不得自动覆盖已存在的正式总结。(`7e35f75`)
- [x] C2 承诺闭环:承诺连续 N 天(可配置,默认 3)未兑现时,在 `doctor`/Web 今日页给出提醒,并建议缩小目标的具体方案(规则生成,可选 LLM 补充);提示可被用户忽略并记录。(`485bb1d`)
- [x] C3 相关性洞察:在现有 `correlate` 基础上支持滞后相关(lag 0–3 天);输出必须包含样本量与置信度提示,样本不足(默认 <21 天)时明确显示"数据不足",禁止下因果结论;Web 分析页展示。(`e299ed1`)
- [x] C4 异常检测:对体重、训练量、完成率按个人滚动基线(如 28 天均值±k·σ,k 可配置)标出异常点;在 `doctor --brief`、Web 今日页和周报中呈现;含误报抑制(数据点少时不报)。(`9fc0c83`)
- [x] C5 季度/年度回顾:自动汇总里程碑、最长连续天数、最大进步项,生成离线静态 HTML(单文件,无外链),CLI `review-year <年>` / `review-quarter`;使用合成数据做快照测试。(`a3ce3a7`)
- [x] C6 LLM 契约版本化:为每个提示词与输出 schema 加版本号,记录到 `llm_runlog`;建立回归样例集 `tests/fixtures/llm/`(输入 + 期望的结构化字段,使用桩/录制响应,不真实调用);换模型或改提示词必须过回归。(`62000d2`)
- [x] C7 本地模型备选:在 `integrations/` 新增兼容 OpenAI 接口的本地客户端(Ollama 等,地址/模型走配置),与 DeepSeek 通过统一接口切换;配置项加入 `.env.example`;隐私开关:标记为敏感的字段只允许走本地模型;失败时降级为不使用 LLM,不得阻塞主流程。

## 阶段 D:体验与交付
- [x] D1 PWA:`manifest` + Service Worker(静态资源缓存、离线时只读已缓存数据并显示离线提示、写操作排队重放需谨慎:首版仅提示"离线不可写");图标与主题色;Lighthouse PWA 项通过。(`ec793c5`)
- [x] D2 快速录入:新增 API/CLI/Web 输入框,一句话("今天跑了5公里,睡了7小时")→ 解析为结构化字段,**先展示预览让用户确认再写入**;优先规则解析,可选 LLM 兜底;补解析样例测试(含歧义、缺字段)。(`9a49e56`)
- [x] D3 提醒:每日到设定时间若当日复盘未提交,发送提醒(Windows 系统通知,可选 ClickUp 评论);提醒时间、开关走配置;提供 `remind` 命令便于计划任务调用,并给出 Windows 任务计划程序的配置说明。(`081f683`)
- [x] D4 暗色模式与无障碍:`prefers-color-scheme` + 手动切换并持久化;对比度达 WCAG AA;键盘可达所有交互;尊重 `prefers-reduced-motion`;图表配色在暗色下可读。(`b8a4312`)
- [x] D5 一键启动/安装:把 `start.bat` 改为基于 `uv run` 的跨平台脚本(保留 `start.bat` 兼容入口,新增 `start.sh`);首次运行自检(缺 `.env`、缺 db 时给出引导);文档补充安装步骤。(`3dc105c`)
- [x] D6 导出:周报/月报导出可打印 HTML 与 PDF(优先用浏览器打印样式 + 无新增重依赖的方案;若需新增依赖须在 `pyproject` 的 optional extra 中声明)。(`b25dabb`)

## 阶段 E:可观测性与性能
- [x] E1 结构化日志:统一日志格式(JSON 可选)、请求 ID 贯穿 API;ClickUp / DeepSeek / 微信读书 / KeepStrong 调用记录耗时与成败;日志不得包含 token 与复盘正文。(`df6a733`)
- [x] E2 集成健壮性:所有外部调用统一超时预算、指数退避重试、熔断(连续失败暂停一段时间);`doctor` 展示各集成最近状态(扩展 `integrations/last_error.py`);补降级测试(外部不可用时主流程仍可用)。(`1bfe686`)
- [x] E3 查询性能:为 `queries.py` / `analyze.py` 热点查询建基准(用合成的 2 年数据量),检查缺失索引与 N+1;优化后给出前后耗时对比并记录到 `docs/plans/`。(`58252ba`)
- [x] E4 缓存与前端预算:API 响应缓存加明确失效策略(写入后失效);CI 增加 bundle 体积预算检查(首屏 JS ≤ 260 KB,echarts 块单独预算);超限则 CI 失败。

## 阶段 F:开源就绪(以 `docs/开源前隐私擦除计划.md` 为准)
- [x] F1 CI 加 gitleaks 密钥扫描;编写并验证 git 历史中无敏感内容的检查脚本(只检查与报告,**不得自行改写 git 历史**,改写需用户确认)。(`6ffce4b`)
- [x] F2 审计 `tests/fixtures` 与 `docs/`:全部为合成/脱敏数据,不含真实姓名、体重、地点、token;新增测试守卫常见敏感模式。(`b563eb5`)
- [x] F3 文档:英文版 `README.en.md`、完善 `CONTRIBUTING.md`、`.github/ISSUE_TEMPLATE/` 与 PR 模板。(`0a3c8b0`)
- [x] F4 发布流程:打 tag 时 GitHub Actions 自动生成 changelog 与发布包(sdist/wheel + `web/dist`),版本号与 `pyproject.toml` 一致性由测试守护。

---

## 2. 待决策(执行模型遇到时记录,不要自行拍板)
- 是否真的开源(影响阶段 F 的启动时间)。
- C7 本地模型的默认选型与敏感字段清单。
- D3 提醒的渠道优先级(系统通知 / ClickUp / 其他)。
- D1 离线写入是否需要排队重放。

## 3. 进度记录
| 阶段 | 完成日期 | 版本 | 覆盖率 | 备注 |
|---|---|---|---|---|
| A | 2026-12-14 | v1.110.0 | 82% | A1–A6 全部完成 |
| B | 2026-12-14 | v1.110.0 | 83% | B1–B5 全部完成（`95433b5`） |
| C | 2026-12-14 | v1.110.0 | 83%+ | C1–C7 全部完成 |
| D | 2026-12-14 | v1.110.0 | 83%+ | D1–D6 全部完成 |
| E | 2026-12-14 | v1.110.0 | 83%+ | E1–E4 全部完成 |
| F | 2026-12-14 | v1.110.0 | 83%+ | F1–F4 全部完成 |

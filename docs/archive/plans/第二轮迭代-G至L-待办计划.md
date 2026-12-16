# DailyLumen 第二轮迭代待办计划(G–L)

> 生成于 2026-12-14。上一轮 A–F 已全部完成,见 [迭代路线-A至F-待办计划.md](迭代路线-A至F-待办计划.md)。
> 本轮目标:**让每日客观数据(饮食、手机使用、睡眠、运动)的采集更可靠、更省事**,并补上"从记录到改变"的闭环。

## 0. 已定产品决策(不得推翻;不确定的记录到文末「待决策」)
| 项 | 决策 |
|---|---|
| 使用场景 | 仅在**电脑**上复盘和记录;**不做**手机端写入、PWA 离线写入、排队重放 |
| 提醒 | **不做**任何提醒/通知配置,全靠自觉(已有 `remind` 命令保留但不再扩展) |
| 本地模型 | 不使用。LLM 只走两种模式:**WorkBuddy(宿主读图/分析)** 与 **第三方模型 API(OpenAI 兼容接口)**。C7 的客户端定位为"通用 OpenAI 兼容接入层",地址/模型走配置 |
| 开源 | 当前不开源,但**所有设计按开源标准做隐私脱敏**:不提交任何真实数据/截图/token;发送给第三方模型的内容须有脱敏与预览开关 |
| 小米手环 | **小米运动健康(Mi Fitness)+ Xiaomi Watch 5**。无公开 API/MCP。**每日走截图(方案 C)**;**补充走导出文件(A:官方导出包 / B:Health Connect 导出)的通用目录导入**;**不做 D**(模拟登录/抓取私有接口,有账号与合规风险) |

## 1. 执行规则(必读)
1. 开工前读 `.cursor/rules/dailylumen.mdc`、`CONTRIBUTING.md`、`docs/设计说明.md`、`docs/隐私与配置归一路线图.md`,遵守分层与 `tests/architecture` 守卫。
2. 一次只做一个任务编号,一个任务一个 commit(含测试与文档),提交信息 `type(scope): 描述 (编号)`。
3. 每个任务验收(DoD):`ruff check .` 无告警、mypy 范围内 0 错误、`pytest -q` 全绿、覆盖率不低于当前门槛(83%,可只升不降)、前端改动 `npm test && npm run build` 并提交更新后的 `web/dist`、对外行为变更更新 README/设计说明变更日志。
4. **隐私红线**:`local/**` 已被 git 忽略,真实截图只存在于 `local/samples/mi-fitness/`(见 §2),**严禁**复制进 `tests/`、`docs/` 或任何入库路径;测试夹具必须用**合成数据/合成截图**(自己画的或纯文本模拟)。
5. 写库/写 md 前先备份(复用 B1),写后回读校验;沿用现有"**只写 md 数据块、不直写库、人审后 ingest**"的原则,除非任务明确改变此原则并经「待决策」确认。
6. 命令需在本机真实环境(`.venv`,uv)运行。完成后把 `[ ]` 改为 `[x]` 并追加 `(commit 哈希)`。

## 2. 截图样例分析(设计依据)
真实样例已放在 `local/samples/mi-fitness/`(不入库):
- `sleep-2026-12-02.jpg` / `sleep-2026-12-03.jpg` / `sleep-2026-12-04.jpg`:小米运动健康「睡眠 → 日」页
- `screen-daily-2026-12-11.jpg`:系统「屏幕使用时长统计 → 日」页
- `screen-app-limit-list.jpg`:系统「应用使用限制」页(按应用的使用时长列表)

### 2.1 睡眠页(Mi Fitness)可抽取字段
| 页面字段(示例) | 对应库字段 | 备注 |
|---|---|---|
| 顶部日期 `2026年12月2日` | 日期 | **这是醒来日**(睡眠发生在前一晚到该日早晨)。入库日期规则须与现有 `sleep_h` 的口径一致,先读 `docs/设计说明.md` 确认,不一致则记入待决策 |
| 睡眠总时长 `6小时4分钟` | `sleep_h` = 6.07 | 页面还有「略低/偏低」标签,可存为备注 |
| 入睡时间 `01:22`(标签:过晚/偏晚) | `bedtime` | 凌晨入睡要保持跨午夜语义,与现有 `bedtime` 约定一致 |
| 深睡占比 `20%` | `deep_sleep_pct` | |
| 清醒次数 `2次` | `awake_count` | |
| 睡眠质量分 `61`(及"高于28%同龄用户") | `sleep_quality` | 同龄百分位可忽略 |
| 睡眠效率 `89%`、入睡规律性 `晚15分钟/早41分钟(较不规律)` | (暂无字段) | 见 G3,作为可选扩展,先存入 `source_meta` 而非新增列 |
| 「全天睡眠」大字总时长 + `数据来源: Xiaomi Watch 5` | 校验用 | 与顶部总时长交叉校验;数据来源写入来源标记 |
| 起床时间 `wake_time` | 页面首屏**没有**(需滚动到睡眠阶段图) | 允许缺失;可由 入睡时间 + 总时长 粗估,但**必须标注为估算**,不得当作实测 |
- 版式差异:12/2 有「清醒」图例,12/3、12/4 没有(当晚无清醒);「清醒次数 0次」与此一致,可用作交叉校验。
- 页面可能出现「略低/偏低/过晚/偏晚/较不规律」等**状态标签**和**可变文案**("昨晚睡眠质量一般…"),抽取时忽略自然语言文案,只取结构化数值。

### 2.2 屏幕使用页可抽取字段
- `screen-daily`:日期 `12月11日`(**无年份**,需结合上下文/截图日期补全,跨年要特别处理)、总时长 `9小时38分钟`、较前日差值 `减少1小时30分钟`、24 小时分布柱状图、下方按应用列表(微信 2小时53分钟、王者荣耀 2小时、QQ 1小时5分钟…)。→ `phone_h` = 9.63。
- `screen-app-limit-list`:按应用的时长列表(无日期,通常是**当天截至截图时刻**的累计,**不是全天**)。
- 注意:**当天未结束时截的图是不完整的**(`screen-app-limit-list` 状态栏 11:13,总量必然偏小)。必须在入库前提示"可能为不完整当日数据"。
- 当前库只有 `phone_h`(总时长)一个字段;按应用的时长有分析价值(例如"短视频/游戏占比"),需要新的数据结构(见 I3)。
- **隐私**:应用名列表属于敏感信息,默认只入库本地,发送给第三方模型前须经脱敏开关(见 L1)。

---

## 阶段 G:落地验收与发版
- [x] G1 实机走查上一轮新增功能的关键路径,产出缺陷清单到 `docs/plans/G1-走查报告.md`:备份/恢复、迁移 `--dry-run`、`doctor --fix`、周报草稿、承诺提醒、异常检测、快速录入预览、年度回顾、结构化日志。每项记录"预期/实际/是否缺陷"。**只记录,发现的缺陷在本任务内逐个修复并各自提交**。
- [x] G2 新机器冷启动演练:在干净目录 `git clone` → `uv sync` → `start.bat` → 访问看板 → 跑一遍 ingest/doctor;记录并修复文档和脚本问题。（文档/脚本对齐见 `docs/plans/G2-冷启动笔记.md`；完整空机 clone 建议发版前再跑）
- [x] G3 升版本号(`pyproject.toml`、README、设计说明变更日志、`版本一致性测试`)→ **v1.111.0**（`f4217d4`，四处对齐含 `uv.lock`）。本地 tag `v1.111.0` 已推送；main 已推至 `origin`（`4b7ba3a`）。F4 产物核验可另做。
- [x] G4 清理上一轮遗留:确认 `local/` 之外无任何真实数据、`scripts` 里的 git 历史审计在当前仓库通过(只报告,不改历史)。（`docs/plans/G4-隐私审计.md`）

## 阶段 H:行为改进闭环(从记录到改变)
- [x] H1 「下周实验」:周报草稿末尾基于异常/相关性/承诺未兑现,**最多推荐 1–3 个实验**(如"入睡时间提前到 24:30 前"),每个有明确指标、目标值、评估周期;用户确认后写入 `promises`(或新表,先读 promises 现有结构并复用),**不得自动生效**。 → P7.1–P7.3 / experiments 表
- [x] H2 实验评估:下周周报自动对比实验前后指标(含样本量与"数据不足"门槛,沿用 C3 的 21 天样本门槛思想,不足则只给描述不下结论),输出"有效/无明显变化/数据不足"。 → P7.1 evaluate + P7.3
- [x] H3 最小可行降级:状态差(如睡眠 <6h 或评分低)时,在今日页建议当日"最小目标集"(规则生成,可配置),用户可一键采纳;采纳与否记录用于后续评估。 → P7.4 minimal_plan
- [x] H4 习惯叠加/替代建议:对连续未达成的习惯给出规则型建议(拆小、换时段、绑定已稳定习惯),可选 LLM 补充文案(走统一接入层,见 L1)。 → P7.4 habit_advice

## 阶段 I:客观数据采集可靠性(本轮重点)

### I1 截图抽取"字段模板 + 校验 + 预览再入库"
- [x] I1.1 **定义抽取模板**(在 `core/llm_contract.py` 或新模块 `core/vision_templates.py`,按 §2 的字段表): → P0.2/P3.* vision_templates
  - 模板类型:`mi_sleep_day`、`screen_time_day`、`screen_time_app_list`、(饮食沿用现有 `diet`);
  - 每个字段声明:类型、单位、取值范围、是否必填、是否允许"估算"、来源标记。
  - 保持 `KIND_FIELD_ALLOWLIST` 兼容,`--kind` 新增 `mi-sleep`/`screen-day`/`screen-apps`,`auto` 时先做版式分类。
- [x] I1.2 **版式识别**:对图片先判定属于哪类页面(睡眠日页/周页/月页、屏幕使用日页、应用列表页、饮食 App 页、其它);周/月页**拒绝按日入库**并提示用户换成"日"页;无法识别则明确报"无法识别",不得猜测。 → P3.2
- [x] I1.3 **数值合理性校验**(纯规则,放 `core/`,可单测): → P0.4 vision_validate
  - 范围:`0 < sleep_h ≤ 14`,`deep_sleep_pct ∈ [0,100]`,`sleep_quality ∈ [0,100]`,`phone_h ∈ [0,24]`;
  - 一致性:顶部总时长 = 「全天睡眠」大字总时长;`awake_count==0` 与图例无「清醒」不矛盾;`单位换算`(小时+分钟→小时,四舍五入规则固定并测试);
  - 跨日校验:睡眠日期不得晚于截图日期;屏幕使用日期无年份时按"最近一个不晚于截图日的该月日"补全并标注;
  - 异常标记:总时长 <3h 或 >12h、屏幕使用 >16h 标记 `suspicious`,必须人工确认;
  - 不完整数据:应用列表页或当日未结束的屏幕使用,标记 `partial=true`,入库前强提示。
  - 校验结果分级:`ok / warn / reject`;`reject` 不可入库。
- [x] I1.4 **预览再入库**:抽取结果先展示"字段 / 抽取值 / 校验状态 / 来源图片",用户在 Web(`VisionDay` 页面,现有粘贴/拖拽入口已具备)或 CLI `--diff` 确认后才写入;允许逐字段修改;与已有值冲突时显示差异并默认**不覆盖**已有的手填值。 → P3.3–P3.6
- [x] I1.5 **多图/重复处理**:同一天同类截图重复上传按"后者覆盖前者但保留历史"处理,冲突写入 `conflicts`(沿用现有 `later_wins` 策略);按图片内容哈希去重,避免重复入库。 → P3.4
- [x] I1.6 **WorkBuddy 与第三方 API 两种读图路径统一产出同一份结构化 JSON**,之后共用同一套校验与预览;`workbuddy` 模式下由宿主读图并通过现有 `ingest`/写入接口提交结构化 JSON,仍走校验。 → P3.4 --from-json
- [x] I1.7 **测试**:用**合成图或合成的模型返回 JSON**(不得用 §2 的真实截图)覆盖:正常、字段缺失、单位异常、跨午夜、无年份日期、周页误传、重复图、`partial`、冲突。目标:`vision_intake` 与新模板模块覆盖率 ≥90%。 → P3.7

### I2 通用文件导入(导入目录监听)
- [x] I2.1 约定目录 `local/import/`(已被 `local/**` 忽略);子目录 `processed/`(成功)、`failed/`(失败,附 `.error.txt`)。 → P4.4
- [x] I2.2 **解析器插件接口**(`review_tool/integrations/importers/`):`class Importer: name; sniff(path)->bool; parse(path)->Iterable[Record]`;`Record` 含 日期、字段名、值、单位、**来源标记**(`screenshot | export_file | manual`)、来源文件名/哈希。新增设备 = 新增一个解析器 + 一个夹具,不改核心。 → P4.1
- [x] I2.3 **第一批解析器**: → P4.2/P4.3
  - `mi_fitness_export`:小米账号隐私中心导出包(CSV,如聚合健身数据/睡眠/步数记录)。**首版先实现"自动识别表头 + 容错映射"**,字段名以真实导出包为准;如手头无真实导出包,先按公开资料写**可配置的列映射**并在文档注明"待用真实包校验",**不得编造列名当作事实**;
  - `health_connect_csv`:通用 CSV(日期 + 指标列)的可配置映射;
  - 步数、睡眠、心率(日均/静息)、运动记录为目标指标。
- [x] I2.4 **导入命令与监听**:CLI `import [--watch] [--dir local/import]`:默认单次扫描;`--watch` 轮询目录(无新增重依赖,用标准库轮询,间隔可配置);所有解析结果先生成**导入预览**(新增/更新/冲突/跳过),默认需确认,`--yes` 才自动写入。 → P4.4–P4.6
- [x] I2.5 **去重与冲突策略**:以 (日期, 指标, 来源) 为键;同日同指标多来源时按优先级(`手填 > 导出文件 > 截图`,可配置),被覆盖的值保留在来源历史里;重复导入同一文件(哈希相同)直接跳过。 → P4.5
- [x] I2.6 **数据来源标记落库**:新增 `data_sources`(或在现有结构中新增 `source`/`source_meta` 列,**先读 `docs/设计说明.md` 与 B2 迁移规范,走正式迁移 + 备份 + 校验**),记录每个客观字段的来源、导入时间、置信度、是否估算/partial;Web 日详情页展示来源徽标。 → P1.2 data_sources
- [x] I2.7 **步数与运动字段**:确认现有 schema 是否已有 `steps`/运动时长列(`daily_reviews`/`training_sessions`);没有则按 I2.6 的迁移规范新增并更新契约、`doctor`、报告;**新增前先在「待决策」确认字段口径**。 → P1.4 steps (016)
- [x] I2.8 `doctor` 增加"数据完整性视图":近 14 天每个客观指标的来源与缺失日,提示"哪天缺睡眠/屏幕使用/步数",并给出补录入口(不做推送提醒)。 → P4.8

### I3 屏幕使用的按应用明细
- [x] I3.1 新增表(经迁移规范)`app_usage(date, app_name, minutes, category, source, partial)`;应用分类(社交/视频/游戏/阅读/工具/其它)用**可配置映射表**(`local/` 下的用户配置,仓库只带通用示例,**不得内置个人应用清单**)。 → P1.3/P5.1
- [x] I3.2 由 `screen-apps` 模板抽取列表(总量与各应用之和做合理性校验:列表和 ≤ 总时长;列表不完整时标 `partial`);写入采用预览确认。 → P5.1
- [x] I3.3 报告与看板:周/月"手机使用结构"(各类别占比、Top N 应用趋势),与睡眠/完成率做 C3 的滞后相关(同样遵守样本门槛)。 → P5.2/P5.3
- [x] I3.4 与现有"微信读书"时长对比:阅读类应用时长作为学习投入的参考,**仅展示,不改评分口径**。 → P5.4

### I4 饮食截图
- [x] I4.1 对饮食 App 截图沿用现有 `diet` 流程,但接入 I1.3 的校验与 I1.4 的预览;补充热量/营养合理性范围(单餐热量、蛋白质上限等,配置化)。用户的饮食 App 截图样例本轮**暂未提供**,先按现有契约字段(`DIET_FIELDS`)实现,待样例到位再微调模板(记录到待决策)。 → P6.1

## 阶段 J:智能升级
- [x] J1 **追问式录入**:基于"今天已有哪些客观字段缺失",生成需要补的最少问题清单(如"今天还缺屏幕使用时长,请上传截图或手填"),在 Web 今日页与 CLI 展示;不依赖提醒/推送。 → P8.1
- [x] J2 **历史语义检索**:先用 SQLite FTS5 对复盘 md 与关键文本字段建索引(`search` 命令与 Web 搜索框),支持日期/类别过滤;索引放在 `local/`,可随时重建;**不引入向量库**,是否需要语义向量记入待决策。 → P8.2
- [x] J3 **跨月主题聚类(轻量版)**:基于关键词频与时间窗口输出"近 90 天反复出现的卡点 Top N",规则/统计实现,可选 LLM 润色(统一接入层)。 → P8.3
- [x] J4 LLM 输出回归样例补充:为 I1 的结构化抽取与 H1 的实验推荐增加 `tests/fixtures/llm/` 回归样例(沿用 C6 机制)。 → P3.7 + experiments fixtures

## 阶段 K:取消
- 手机端写入、PWA 离线写入/排队重放、提醒渠道扩展:**本轮全部不做**。

## 阶段 L:隐私、LLM 接入层与长期维护
- [x] L1 **LLM 统一接入层与脱敏**: → P2.* + P9.1
  - 抽象 `LLMProvider`(`workbuddy` / `openai_compatible`),DeepSeek 作为 openai_compatible 的一个预设;配置项:`base_url`、`model`、`api_key`(只允许来自 `local/.env`)、超时、重试(复用 E2 熔断);
  - **发送前脱敏**:可配置规则(姓名、手机号、邮箱、地点、应用名清单、体重等数值可选模糊化),默认开启;
  - **发送内容预览**:任何走第三方 API 的调用支持 `--show-payload`/Web 预览,用户确认后才发送(可配置为"信任后不再询问");
  - `llm_runlog` 记录 provider、模型、契约版本,**不记录**原文与密钥;
  - 测试用桩(stub)provider,不真实联网。
- [x] L2 **开源标准隐私审计**:扩展 F2 守卫:禁止入库内容出现 `local/samples` 的文件、真实应用名清单、截图文件(`tests/`、`docs/` 下的 `.jpg/.png` 白名单仅限 `docs/prototypes` 现有原型图);`.gitignore` 增补 `local/import/`、`local/samples/` 的显式说明;CI 的 gitleaks 之外加"二进制图片入库白名单"测试。(P9.2)
- [x] L3 **备份加密(可选开关)**:备份文件可用口令加密(标准库不足时使用 `cryptography` 作为 optional extra,声明在 `pyproject`);口令不落盘;提供 `backup --encrypt`/`restore` 解密流程与测试。 → P9.3
- [x] L4 **开放格式导出**:`export --format json|csv`(全部结构化数据,含来源标记),并附 `schema` 说明文档,避免数据被锁死;导出前提示包含敏感信息。 → P9.4
- [x] L5 依赖升级回归保护:Dependabot PR 自动跑全套(CI 已有),补一份"升级检查清单"到 `CONTRIBUTING.md`;每季度项目健康检查脚本(ruff/mypy/覆盖率/依赖漏洞/包体积)。 → P9.5

---

## 3. 建议顺序
G1 → G2 → **I1(截图可靠性,最优先体现价值)** → I2.1–I2.6(导入框架与来源标记) → I2.7/I2.8 → I3 → I4 → G3(发版) → L1 → H1–H4 → J1–J4 → L2–L5。
(I1 与 I2.6 涉及 schema 迁移,务必先备份并走 B2 迁移规范。)

## 4. 待决策(已全部拍板 · 2026-12-15)
- [x] **睡眠入库日期口径** → **醒来日**。以"日报日期"为准:23 日的日报 = 22 日晚入睡到 23 日醒来的那一觉。Mi Fitness 睡眠页顶部日期本身就是醒来日,**无需换算**。`bedtime` 沿用库内现有约定(距 00:00 的分钟数),跨午夜的入睡时间(如 23:30 属前一日晚)不得因此改日期。
- [x] **步数/运动时长** → 新增 `daily_reviews.steps`(迁移 016);运动时长暂不另列。
- [x] **Mi Fitness 官方导出包真实列名** → 仍待脱敏样例(P4.3 骨架已落地);用户目前**只用截图**,导出包通道降为"备用",不阻塞。
- [x] **饮食 App 截图样例** → 仍待提供(P6.1 已按现有契约实现);不阻塞。
- [x] **语义向量检索** → **不需要**。J2 保持 FTS5 关键词检索,不再规划向量方案。
- [x] **导入冲突优先级** → 同意默认 `手填 > 导出文件 > 截图`。说明:用户目前只用截图,该规则暂时只在"手填 vs 截图"时生效。
- [x] **睡眠效率、入睡规律性** → **升为正式字段**(第三轮 R1 实施,迁移 018):`sleep_efficiency_pct`(0–100)、`bedtime_dev_min`(有符号分钟,晚为正、早为负)。同步更新契约、模板、校验、报告与 Web。
- [x] 迁移号冲突 → 已落地为 013/014/015(2026-12-14 确认)。

## 5. 进度记录
| 阶段 | 完成日期 | 版本 | 覆盖率 | 备注 |
|---|---|---|---|---|
| G | 2026-12-15 | v1.112.0 | 门槛 83%(实测见第三轮 R0) | G1–G4 完成;**未打 tag** |
| H | 2026-12-15 | v1.112.0 | 同上 | H1–H4 完成 |
| I | 2026-12-15 | v1.112.0 | 同上 | I1–I4 完成;P4.3 导出包解析器为骨架,待样例 |
| J | 2026-12-15 | v1.112.0 | 同上 | J1–J4 完成;不做向量检索 |
| L | 2026-12-15 | v1.112.0 | 同上 | L1–L5 完成 |
| 验证 | 2026-12-15 | v1.112.0 | — | 用户本机:`ruff` 全通过;`pytest` 1683 passed / 2 skipped / 1 warning(httpx2 弃用提示) |
---|---|---|---|---|
| G | | | | |
| H | | | | |
| I | | | | |
| J | | | | |
| L | | | | |

---

# 附录 A:代码结构设计(执行前必读)

> 所有新增文件必须遵守 `tests/architecture/test_architecture.py` 的分层规则,违反则 CI 红:
> - `core`:**零 I/O**(禁止 `os/pathlib/sqlite3/shutil/subprocess/glob`),只做纯计算、校验、数据类;不得依赖其他层。
> - `storage`:**唯一允许 `import sqlite3`** 的层(含 `storage/migrations/`)。
> - `integrations`:第三方/外部网关与设备解析器(HTTP、文件格式细节);只能依赖 `core`。
> - `pipeline`:数据流转(md ↔ 库、目录扫描、文件移动),可用 core + storage + integrations。
> - `reports`:产出层,可用全部下层。
> - `api`:HTTP 薄壳,只编排不写业务;**pydantic 只允许出现在 `api/` 与包根 `settings.py`**。
> - 依赖方向只能向下:`api → reports → pipeline → integrations/storage → core`。

## A1. 新增/改动文件地图

```
review_tool/
├─ core/                                  # 纯计算,零 I/O
│  ├─ vision_templates.py        [新] 字段模板声明(FieldSpec/TemplateSpec) + 三个模板常量
│  ├─ vision_validate.py         [新] 数值合理性校验(范围/一致性/跨日/partial),返回 ValidationReport
│  ├─ vision_parse.py            [新] 把"原始文本/模型 JSON"归一为 Record 列表(时长→小时、日期补年份)
│  ├─ records.py                 [新] Record / SourceKind / Confidence 数据类(所有导入通道共用)
│  ├─ source_priority.py         [新] 冲突合并(手填 > 导出文件 > 截图),纯函数
│  ├─ privacy_redact.py          [新] 发送前脱敏规则(正则 + 词表 + 数值模糊化),纯函数
│  ├─ app_category.py            [新] 应用名 → 类别映射(映射表由调用方传入,core 不读文件)
│  ├─ experiments.py             [新] H1/H2:实验推荐与前后对比的纯逻辑
│  ├─ minimal_plan.py            [新] H3:最小可行降级规则
│  ├─ habit_advice.py            [新] H4:规则型习惯建议
│  ├─ missing_fields.py          [新] J1:缺失字段 → 最少追问清单
│  ├─ llm_contract.py            [改] 引入模板声明;KIND_FIELD_ALLOWLIST 兼容保留
│  └─ llm_mode.py                [改] 增加 provider 枚举(workbuddy / openai_compatible)
├─ storage/
│  ├─ migrations/registry.py     [改] 追加迁移 004+(见 A3)
│  ├─ schema_defs.py / schema.sql[改] 新表与新列的 DDL(与迁移一一对应)
│  ├─ source_repo.py             [新] data_sources / import_log 读写(唯一 SQL 出入口)
│  ├─ app_usage_repo.py          [新] app_usage 读写与聚合查询
│  ├─ experiments_repo.py        [新] 实验记录读写(若复用 promises 则仅薄封装)
│  └─ search_index.py            [新] FTS5 建表/重建/查询
├─ integrations/
│  ├─ llm/                       [新] 统一接入层(把 local_llm.py 与 deepseek 客户端收敛)
│  │   ├─ base.py                    LLMProvider 协议、Request/Response 数据类
│  │   ├─ openai_compatible.py       通用 OpenAI 兼容客户端(DeepSeek 为预设)
│  │   ├─ workbuddy.py               宿主读图通道的"提交结构化 JSON"适配
│  │   ├─ stub.py                    测试桩
│  │   └─ factory.py                 按配置构造 provider(含脱敏/预览钩子)
│  ├─ local_llm.py               [改] 保留为兼容薄封装,内部转调 llm/openai_compatible
│  └─ importers/                 [新] 设备/文件解析器插件
│      ├─ base.py                    Importer 协议(name / sniff / parse)
│      ├─ registry.py                解析器注册与自动嗅探
│      ├─ mi_fitness_export.py       小米官方导出包 CSV(列名映射可配置)
│      ├─ health_connect_csv.py      通用 CSV(列映射配置)
│      └─ generic_json.py            通用 JSON 记录文件
├─ pipeline/
│  ├─ vision_intake.py           [改] 瘦身:读图→provider→core.vision_parse→validate→预览/写 md
│  ├─ vision_classify.py         [新] 版式识别(调用 provider,返回 page_kind + 置信度)
│  ├─ vision_preview.py          [新] 生成预览结构(字段/值/校验状态/来源图/冲突)
│  ├─ import_dir.py              [新] 扫描 local/import、哈希去重、processed/failed 搬运
│  ├─ import_apply.py            [新] 预览 → 确认 → 经 storage 写入 + 来源标记
│  ├─ md_data_block.py           [新] 只写 md 数据块的工具(从 vision_intake 抽出,复用 B1 备份)
│  ├─ search_index.py            [新] 复盘 md → FTS5 索引构建
│  └─ llm_runlog.py              [改] 记录 provider/模型/契约版本,不记原文与密钥
├─ reports/
│  ├─ week_experiments.py        [新] 周报草稿追加"下周实验"与"上周实验评估"
│  ├─ phone_structure.py         [新] 手机使用结构(类别占比/Top N)
│  ├─ data_completeness.py       [新] doctor 的"近 14 天数据完整性视图"
│  ├─ themes.py                  [新] J3 卡点聚类
│  ├─ search.py                  [新] J2 search 命令实现
│  ├─ export_data.py             [新] L4 json/csv 导出
│  ├─ correlate.py / analyze.py  [改] 接入 phone 类别、实验指标
│  └─ doctor*.py                 [改] 接入完整性视图与来源徽标数据
├─ api/
│  ├─ routes_intake.py           [新] 预览/确认/导入相关只读与预览接口(pydantic 模型在此)
│  ├─ writes/vision.py           [改] 确认写入前强制走校验与预览令牌
│  ├─ writes/import_files.py     [新] 导入确认写入动作(登记到写操作注册表)
│  ├─ writes/experiments.py      [新] 采纳实验/最小目标集(H1/H3)
│  └─ routes_search.py           [新] 搜索接口
├─ __main__.py                   [改] ROUTES 新增:import / search / export / backup --encrypt 参数 等
└─ settings.py / config.py       [改] 新配置项(见 A4);保持 pydantic 仅在 settings.py

web/src/
├─ components/
│  ├─ VisionDay.jsx              [改] 拆为"上传区 + 预览表 + 冲突面板"三个子组件
│  ├─ IntakePreviewTable.jsx     [新] 字段/抽取值/校验徽标/来源图,逐字段可编辑
│  ├─ SourceBadge.jsx            [新] 截图/导出/手填 来源徽标
│  ├─ ImportPanel.jsx            [新] 导入预览与确认
│  ├─ MissingFieldsCard.jsx      [新] J1 追问卡片
│  ├─ ExperimentCard.jsx         [新] H1/H2/H3 采纳与评估
│  └─ PayloadPreviewModal.jsx    [新] L1 发送内容预览(脱敏后)
├─ pages/
│  ├─ Today.jsx                  [改] 挂载 MissingFieldsCard / ExperimentCard
│  ├─ Doctor.jsx                 [改] 数据完整性视图
│  ├─ Analytics.jsx              [改] 手机使用结构图
│  └─ Search.jsx                 [新] J2
└─ lib/
   ├─ intakeApi.js               [新] 预览/确认/导入接口封装(含缓存失效,沿用 E4 机制)
   └─ validationLabels.js        [新] ok/warn/reject 文案与配色(满足 WCAG AA)

tests/
├─ core/test_vision_templates.py, test_vision_validate.py, test_vision_parse.py,
│       test_source_priority.py, test_privacy_redact.py, test_app_category.py,
│       test_experiments.py, test_minimal_plan.py, test_missing_fields.py
├─ storage/test_source_repo.py, test_app_usage_repo.py, test_search_index.py, test_migrations_004_plus.py
├─ integrations/test_llm_providers.py, test_importers_*.py
├─ pipeline/test_vision_classify.py, test_vision_preview.py, test_import_dir.py, test_import_apply.py
├─ reports/test_week_experiments.py, test_phone_structure.py, test_data_completeness.py, test_search.py
├─ api/test_intake_api.py, test_write_import.py
├─ architecture/test_repo_layout.py  [改] 新增:图片入库白名单、local/samples 不得被引用
└─ fixtures/
   ├─ vision/   合成 JSON(模型返回)与合成示意图(自绘,禁用真实截图)
   ├─ importers/ 合成 CSV/JSON
   └─ llm/      回归样例(沿用 C6 机制)
```

## A2. 核心数据流

```mermaid
flowchart LR
  subgraph 输入
    S[截图 PNG/JPG]
    F[导出文件 CSV/JSON<br/>local/import/]
    M[手填 md 数据块]
  end
  S --> C[pipeline.vision_classify<br/>版式识别]
  C --> P[integrations.llm provider<br/>workbuddy / openai_compatible<br/>发送前脱敏 + 预览]
  P --> VP[core.vision_parse<br/>归一为 Record]
  F --> IM[integrations.importers<br/>sniff + parse]
  IM --> VP2[Record 列表]
  VP --> V[core.vision_validate<br/>范围/一致性/跨日/partial]
  VP2 --> V
  V --> PV[pipeline.vision_preview / import_apply 预览<br/>ok / warn / reject]
  PV -->|用户确认| W[写入]
  W --> MD[pipeline.md_data_block<br/>只写 md 数据块]
  MD -->|人审后| ING[ingest → 库]
  W --> SRC[storage.source_repo<br/>来源/置信度/estimated/partial]
  W --> AU[storage.app_usage_repo<br/>按应用明细]
  M --> ING
```

要点:
1. **截图与导出文件最终都变成同一种 `Record`**,共用校验、预览、冲突合并与来源标记;新增设备只加一个 importer。
2. **写入原则不变**:截图通道**只写 md 数据块**(人审后 `ingest`);导出文件通道的 `import_apply` 经 `storage` 写入 `data_sources` 与明细,**客观字段进入 `daily_reviews` 的方式**须先在「待决策」确认(是走 md 数据块再 ingest,还是直写库)。默认选**同样写 md 数据块**,以保持"md 为权威源"的现有约定。
3. `reject` 级校验结果在 **API 与 CLI 两侧都不可绕过**(服务端强制,不只靠前端)。

## A3. 数据模型与迁移(必须走 B2 迁移规范:备份 → 事务 → integrity_check)

| 迁移号 | 名称 | 内容 |
|---|---|---|
| 004 | `004_data_sources` | 新表 `data_sources(...)`（**落地编号 013**，因仓库已有 001–012） |
| 005 | `005_import_log` | 新表 `import_log(...)`（**落地编号 014**） |
| 006 | `006_app_usage` | 新表 `app_usage(...)`（**落地编号 015**） |
| 007 | `007_steps_activity`(**视 I2.7 待决策结果**) | `daily_reviews` 新增 `steps`、`active_min` 等列(先确认现有列) |
| 008 | `008_experiments`(**若 H1 不复用 promises**) | `experiments(id, title, metric, target, start_date, end_date, status, result_json)` |
| 009 | `009_fts_index`(可选) | FTS5 虚拟表放在**单独的可重建索引库文件**(`local/search.db`),**不进主库迁移**,避免污染主库 |

要求:每个迁移带"从旧版本示例库升级"的测试;`schema.sql` / `schema_defs.py` / `registry.py` 三处同步;所有 `CHECK` 约束与现有风格一致(范围约束)。

## A4. 新增配置项(`settings.py`,pydantic;示例写入 `.env.example`,密钥只放 `local/.env`)

| 配置 | 默认 | 说明 |
|---|---|---|
| `LLM_PROVIDER` | `workbuddy` | `workbuddy` / `openai_compatible` |
| `LLM_BASE_URL` / `LLM_MODEL` / `LLM_API_KEY` | 空 | 仅 openai_compatible;key 只来自 `local/.env`;**兼容旧 DeepSeek 变量**,不破坏现有配置 |
| `LLM_REDACT_ENABLED` | `true` | 发送前脱敏 |
| `LLM_REDACT_TERMS_FILE` | `local/redact_terms.txt` | 用户自维护的脱敏词表(不入库) |
| `LLM_CONFIRM_PAYLOAD` | `true` | 发送前展示 payload 预览 |
| `IMPORT_DIR` | `local/import` | 导入目录 |
| `IMPORT_POLL_SECONDS` | `5` | `--watch` 轮询间隔 |
| `SOURCE_PRIORITY` | `manual,export_file,screenshot` | 冲突优先级 |
| `APP_CATEGORY_FILE` | `local/app_categories.json` | 应用分类映射(个人文件,不入库) |
| `VISION_SLEEP_DATE_MODE` | 待决策后定 | `wake_day` / `sleep_day` |
| `EXPERIMENT_MAX_ACTIVE` | `3` | 同时进行的实验上限 |

## A5. 关键接口与数据类(签名约定,实现时保持稳定)

```python
# core/records.py
class SourceKind(str, Enum): SCREENSHOT="screenshot"; EXPORT_FILE="export_file"; MANUAL="manual"
@dataclass(frozen=True)
class Record:
    date: str                  # YYYY-MM-DD
    field: str                 # 契约字段名,如 sleep_h / bedtime / phone_h / steps
    value: float | int | str
    unit: str | None
    source_kind: SourceKind
    source_name: str           # 如 "Xiaomi Watch 5" / 文件名
    confidence: float          # 0..1
    is_estimated: bool = False
    is_partial: bool = False

# core/vision_templates.py
@dataclass(frozen=True)
class FieldSpec: name; type; unit; min; max; required; allow_estimate
@dataclass(frozen=True)
class TemplateSpec: kind; fields: tuple[FieldSpec, ...]; page_markers: tuple[str, ...]

# core/vision_validate.py
class Level(str, Enum): OK="ok"; WARN="warn"; REJECT="reject"
@dataclass(frozen=True)
class Finding: field: str; level: Level; code: str; message: str
@dataclass(frozen=True)
class ValidationReport: findings: tuple[Finding, ...]; @property level -> Level
def validate_records(records, template, *, shot_date, today, existing=None) -> ValidationReport

# integrations/importers/base.py
class Importer(Protocol):
    name: str
    def sniff(self, path: Path, head: bytes) -> bool: ...
    def parse(self, path: Path) -> Iterable[Record]: ...

# integrations/llm/base.py
class LLMProvider(Protocol):
    def extract_from_images(self, images, *, template, system) -> dict: ...   # 返回结构化 JSON
    def complete(self, messages, *, redact: bool = True) -> str: ...
```

HTTP 接口(`api/routes_intake.py` + `api/writes/*`,沿用现有写操作注册表与 `X-Request-Id`):
- `POST /api/intake/preview`:上传图片/或提交结构化 JSON → 返回预览结构(**不写任何东西**,返回一次性 `preview_token`)
- `POST /api/intake/confirm`(写操作):携带 `preview_token` 与用户编辑后的字段 → **服务端重新校验**,`reject` 拒绝;写 md 数据块 + 来源标记
- `GET  /api/import/preview` / `POST /api/import/confirm`
- `GET  /api/data/completeness?days=14`
- `GET  /api/search?q=`

CLI(`__main__.py` 的 `ROUTES` 新增):`import [--watch] [--dir] [--yes] [--dry-run]`、`search <q>`、`export --format json|csv`、`llm-vision` 新增 `--kind mi-sleep|screen-day|screen-apps` 与 `--show-payload`。

---

# 附录 B:代码任务拆分(执行单元)

> 粒度:**一个"代码任务"= 一个 commit**,可独立评审与回滚。每个任务给出:文件、要点、测试、验收。
> 依赖关系写在"前置"。上方 §G–L 的需求条目(如 I1.3)对应本附录的代码任务编号 `P*`。

## B1. 地基(无业务风险,先做)
- [x] **P0.1 `core/records.py`**(对应 I2.2)。新增 `SourceKind`、`Record`、`Confidence` 约束;测试:不可变性、字段校验。前置:无。 (`9f0c211`)
- [x] **P0.2 `core/vision_templates.py`**(I1.1)。声明 `FieldSpec/TemplateSpec`,常量 `MI_SLEEP_DAY`、`SCREEN_TIME_DAY`、`SCREEN_TIME_APP_LIST`;字段表严格按 §2;保持 `llm_contract.KIND_FIELD_ALLOWLIST` 兼容(加测试断言旧键不变)。前置:P0.1。 (`a73e34b`)
- [x] **P0.3 `core/vision_parse.py`**(I1.1/I1.3)。纯函数:`parse_duration_cn("6小时4分钟")→6.0667`、`parse_duration_cn("2小时")`、`parse_hhmm`、`complete_year(month, day, shot_date)`、`normalize_model_json(raw, template)→list[Record]`。测试:全部样例文案变体、跨年(1 月截 12 月日期)、缺分钟/缺小时、全角/半角、异常输入。前置:P0.1–P0.2。 (`4064dec`)
- [x] **P0.4 `core/vision_validate.py`**(I1.3)。`validate_records`:范围、顶部总时长=全天睡眠总时长、`awake_count==0` 与图例一致、睡眠日期不晚于截图日、`partial` 判定(应用列表页或截图当日时间早于 20:00 的屏幕使用)、`suspicious` 阈值;输出 `ValidationReport`。测试参数化覆盖 ok/warn/reject 每条规则;目标覆盖率 ≥95%。前置:P0.2–P0.3。 (`3b8b0df`)
- [x] **P0.5 `core/source_priority.py`**(I2.5)。`merge(existing, incoming, priority)→(chosen, history)`;测试:三来源排列组合、同来源后写覆盖、保留被覆盖历史。前置:P0.1。 (`dc8893d`)
- [x] **P0.6 `core/privacy_redact.py`**(L1)。`redact(text, rules)`:手机号/邮箱/身份证号正则、词表替换、数值模糊化(按位数取整);幂等且可逆映射**不**保留;测试含中文边界与误伤用例。前置:无。 (`7ed2d3b`)
- [x] **P0.7 `core/app_category.py`**(I3.1)。`categorize(app_name, mapping)→category`,未命中返回 `"其它"`;映射由调用方传入。前置:无。 (`55f9279`)

## B2. 数据层(迁移,务必先备份)
- [x] **P1.1 迁移 004/005/006**(I2.6/I3.1)。改 `schema.sql`、`schema_defs.py`、`migrations/registry.py`;测试 `test_migrations_004_plus.py`:从 `reviews.example.db` 升级成功、`integrity_check`、重复执行幂等、`--dry-run` 不改库。前置:无(与 P0 并行)。 (`f0d7b49`)
- [x] **P1.2 `storage/source_repo.py`**。`upsert_sources(records)`、`get_sources(date)`、`is_file_imported(hash)`、`log_import(...)`;SQL 仅在 storage;测试:去重、事务回滚、并发(沿用 B5 的写事务)。前置:P1.1。 (`660aaa1`)
- [x] **P1.3 `storage/app_usage_repo.py`**。`replace_app_usage(date, rows, source_kind)`、`range_summary(start, end, by="category")`;测试:partial 不覆盖完整数据、聚合正确。前置:P1.1。 (`6daac75`)
- [x] **P1.4 迁移 016_steps**(I2.7)。新增 `daily_reviews.steps`（计划编号 007 → 落地 **016**）；parse/completeness 已接。前置:待决策已拍板。 (`6dfed99`)

## B3. LLM 统一接入层(L1)
- [x] **P2.1 `integrations/llm/base.py` + `stub.py`**。协议与数据类、桩 provider;测试:桩可注入。前置:P0.6。 (`a336fce`)
- [x] **P2.2 `integrations/llm/openai_compatible.py`**。收敛现有 `local_llm.py` 与 DeepSeek 客户端的共性(HTTP、重试、熔断沿用 E2);DeepSeek 作为预设;**不改变现有 CLI 行为**(回归测试 `test_deepseek*`、`test_local_llm*` 必须仍通过)。前置:P2.1。 (`2e9ce8e`)
- [x] **P2.3 `integrations/llm/workbuddy.py` + `factory.py`**。workbuddy 通道仅接收宿主提交的结构化 JSON(不联网);factory 根据 `LLM_PROVIDER` 构造,串入脱敏与 payload 预览钩子;测试:provider 切换、预览拒绝时不发送、runlog 不含原文。前置:P2.2、P0.6。 (`4e3c126`)
- [x] **P2.4 `pipeline/llm_runlog.py` 改造**:记录 provider/模型/契约版本。前置:P2.3。 (`6ff100a`)

## B4. 截图通道(I1)
- [x] **P3.1 `pipeline/md_data_block.py`**。从 `vision_intake.py` 抽出"读/改/写 md 数据块 + 差异 + 备份 + 回读校验"为独立可测模块;`vision_intake` 行为不变(现有测试全绿)。前置:无。 (`d354f05`)
- [x] **P3.2 `pipeline/vision_classify.py`**(I1.2)。调用 provider 判定 `page_kind ∈ {mi_sleep_day, mi_sleep_week, mi_sleep_month, screen_day, screen_apps, diet, unknown}` + 置信度;周/月/unknown 直接 `reject`;测试用桩 provider 的合成返回。前置:P2.1、P0.2。 (`7530aa1`)
- [x] **P3.3 `pipeline/vision_preview.py`**(I1.4)。组合 classify→extract→parse→validate→冲突检测(对照已有 md 值与 `source_priority`),产出预览结构与 `preview_token`(进程内/临时文件,带过期时间);**不落库不写 md**。前置:P3.2、P0.3–P0.5。 (`51d62ee`)
- [x] **P3.4 改造 `pipeline/vision_intake.py`**(I1.5/I1.6)。接入模板/校验/预览;图片内容哈希去重;`--kind` 新值;`--show-payload`;多图 `later_wins` 保持并写 `conflicts`;`workbuddy` 模式接受结构化 JSON 输入(`--from-json`)走同一校验;`--write` 之前必须过 `reject` 闸门。前置:P3.1、P3.3、P2.3。 (`e91aa00`)
- [x] **P3.5 API:`routes_intake.py` + `writes/vision.py` 改造**。`/api/intake/preview`、`/api/intake/confirm`(服务端重校验、令牌一次性);pydantic 模型只放 api 层;测试:`reject` 无法确认、令牌过期/重复使用、冲突默认不覆盖。前置:P3.3。 (`7d457a5`)
- [x] **P3.6 Web:`IntakePreviewTable.jsx` / `SourceBadge.jsx` / `VisionDay.jsx` 拆分**。预览表逐字段可编辑、校验徽标(ok/warn/reject 含文字而非仅颜色)、冲突面板、`partial` 强提示;Vitest 覆盖交互;`npm run build` 并提交 `web/dist`。前置:P3.5。 (`aebaf8f`)
- [x] **P3.7 回归与覆盖**(I1.7):合成夹具 `tests/fixtures/vision/`;`vision_intake` 与新模块覆盖率 ≥90%;补充 `tests/fixtures/llm/` 回归样例(J4)。前置:P3.4。 (`c0427ed`)

## B5. 文件导入通道(I2)
- [x] **P4.1 `integrations/importers/base.py` + `registry.py`**。协议、注册、`sniff` 自动选择;测试:无匹配时报"无法识别"并移入 `failed/`。前置:P0.1。 (`6148ae5`)
- [x] **P4.2 `generic_json.py` + `health_connect_csv.py`**。列映射读自配置(不硬编码个人设备列名);测试用合成 CSV/JSON(含 BOM、中文表头、日期格式变体、缺列)。前置:P4.1。 (`21dbc69`)
- [x] **P4.3 `mi_fitness_export.py`**。**先实现可配置列映射 + 表头自动识别**,默认映射仅放"公开资料可确认"的列,并在模块 docstring 写明"待用真实导出包校验";获得脱敏样例后再补正式映射与夹具(见待决策)。前置:P4.1。 (`d7e8c06`)
- [x] **P4.4 `pipeline/import_dir.py`**。扫描 `local/import/`、计算文件哈希、查 `import_log` 去重、移动到 `processed/`/`failed/` 并写 `.error.txt`;`--watch` 用标准库轮询;测试:重复文件跳过、半写入文件(大小变化中)延后处理、权限错误不崩溃。前置:P4.1、P1.2。 (`0419d93`)
- [x] **P4.5 `pipeline/import_apply.py`**(I2.4/I2.5)。Record 列表 → 校验(复用 P0.4,`shot_date` 用文件内日期)→ 与现有值按优先级合并 → 生成导入预览 → 确认后写 md 数据块 + `data_sources`;`--yes` 才跳过确认。前置:P4.4、P0.5、P3.1。 (`8835e0c`)
- [x] **P4.6 CLI `import` 与 API `import_files`**:`__main__.py` 的 `ROUTES` 新增;`api/writes/import_files.py` 登记写操作;测试:`--dry-run`、`--yes`、冲突。前置:P4.5。 (`0e9a45d`)
- [x] **P4.7 Web:`ImportPanel.jsx`**。展示预览(新增/更新/冲突/跳过)并确认。前置:P4.6。 (`b8aa4f4`)
- [x] **P4.8 `reports/data_completeness.py` + Doctor 视图**(I2.8):近 14 天各指标来源与缺失日;`doctor --brief` 摘要一行。前置:P1.2。 (`ea6bdd6`)

## B6. 屏幕使用明细(I3)
- [x] **P5.1 `screen_apps` 提取与落库**:`vision_intake` 的 `screen-apps` 分支 → `Record` 之外携带应用行;经 `app_usage_repo` 写入;校验"各应用之和 ≤ 总时长";`partial` 不覆盖完整数据。前置:P1.3、P3.4。 (`1aebaf5`)
- [x] **P5.2 `reports/phone_structure.py`**(I3.3):类别占比、Top N 趋势;接入周/月报与 `correlate`(沿用样本门槛)。前置:P5.1、P0.7。 (`dbfea51`)
- [x] **P5.3 Web:Analytics 手机使用结构图**(echarts 按需引入,守住 E4 的包体积预算)。前置:P5.2。 (`c6ce53c`)
- [x] **P5.4(可选)** 与微信读书时长并列展示(I3.4),不改评分口径。前置:P5.2。 (`83708de`) — 阅读类 app_usage vs learn_h 展示；Weread 无日分钟。

## B7. 饮食(I4)
- [x] **P6.1** 饮食模板接入校验与预览:范围配置化(单餐热量、蛋白质上限);沿用现有 `DIET_FIELDS`;待样例到位再调。前置:P3.4。 (`57b0c01`)

## B8. 行为闭环(H)
- [x] **P7.1 `core/experiments.py`**:`recommend(signals, history)→≤3 个实验`、`evaluate(before, after, min_days)→有效/无明显变化/数据不足`;纯函数,测试含样本不足与方向相反情形。前置:无。 (`a0cc6b5`)
- [x] **P7.2 `storage/experiments_repo.py` + 迁移 017_experiments**（不复用 promises）。前置:P7.1、待决策已拍板。 (`8dd653b`)
- [x] **P7.3 `reports/week_experiments.py`** 接入周报草稿(C1);草稿标注"待确认",不覆盖正式总结。前置:P7.1–P7.2。 (`4b55cb0`)
- [x] **P7.4 `core/minimal_plan.py` + `core/habit_advice.py`**(H3/H4)及 API `writes/experiments.py`(采纳动作)。前置:P7.1。 (`1ab1c97`)
- [x] **P7.5 Web:`ExperimentCard.jsx`** 挂载到 Today。前置:P7.3–P7.4。 (`96edda5`)

## B9. 智能与检索(J)
- [x] **P8.1 `core/missing_fields.py` + `MissingFieldsCard.jsx`**(J1):由 `data_completeness` 驱动,不推送、只展示。前置:P4.8。 (`a836784`)
- [x] **P8.2 `storage/search_index.py` + `pipeline/search_index.py` + `reports/search.py` + CLI `search` + `Search.jsx`**(J2):索引在 `local/search.db`,可重建;测试中文分词与日期过滤(FTS5 `unicode61`/`trigram` 择优并在文档说明)。前置:无。 (`e5729e0`)
- [x] **P8.3 `reports/themes.py`**(J3):关键词频 + 时间窗口,输出 Top N 卡点;LLM 润色可选且走统一接入层。前置:P8.2。 (`b23f1b7`)

## B10. 隐私与长期维护(L)
- [x] **P9.1 Web `PayloadPreviewModal.jsx` + API payload 预览接口**:发送前展示脱敏后内容并确认。前置:P2.3。 (`fb5f6b0`)
- [x] **P9.2 `tests/architecture/test_repo_layout.py` 扩展**(L2):入库图片白名单、禁止引用 `local/samples`、禁止个人应用名清单入库;`.gitignore` 增补说明。前置:无(**建议最早做**)。 (`d3d96fe`)
- [x] **P9.3 备份加密**(L3):`backup --encrypt`/`restore` 解密,`cryptography` 放 optional extra;口令不落盘;测试加解密往返与错误口令。前置:无。 (777ac08)
- [x] **P9.4 `reports/export_data.py` + CLI `export`**(L4)与 schema 说明文档。前置:P1.2。 (29c5bf4)
- [x] **P9.5 健康检查脚本**(L5):`scripts/health_check.py` 汇总 ruff/mypy/覆盖率/依赖漏洞/包体积。前置:无。 (a28cfbc)

## B11. 发版
- [x] **P10.1 G1/G2/G3**:走查、冷启动演练、升版本。前置:B4、B5 完成。（G1/G2/G4 完成；G3 bump `f4217d4` + tag/push `v1.111.0` 完成；v1.112.0 bump `d2ee491` 未打 tag）

## B12. 推荐提交顺序(依赖已排好)
```
P9.2 → P0.1 → P0.2 → P0.3 → P0.4 → P0.5 → P0.6 → P0.7
→ P1.1 → P1.2 → P1.3
→ P2.1 → P2.2 → P2.3 → P2.4
→ P3.1 → P3.2 → P3.3 → P3.4 → P3.5 → P3.6 → P3.7          ← 截图通道可用(第一个可交付里程碑)
→ P4.1 → P4.2 → P4.4 → P4.5 → P4.6 → P4.7 → P4.8 → P4.3   ← 导入通道可用(第二个里程碑;P4.3 等真实样例)
→ P5.1 → P5.2 → P5.3 → P6.1
→ P10.1(发版 v1.111.0)
→ P7.1 → P7.2 → P7.3 → P7.4 → P7.5
→ P8.1 → P8.2 → P8.3 → P9.1 → P9.3 → P9.4 → P9.5
```

## B13. 每个代码任务的提交清单(模板)
1. 先写测试(红)→ 实现(绿)→ 重构。
2. `ruff check .` / `mypy`(core、storage 范围)/ `pytest -q` / 架构测试全绿。
3. 涉及 schema:走 B2 迁移,附升级测试,**先备份**。
4. 涉及前端:`npm test && npm run build`,提交 `web/dist`,体积不超预算(首屏 ≤260 KB)。
5. 更新 `docs/设计说明.md` 变更日志;新增 CLI/API 需更新 README 命令计数与 `test_cli` 的帮助快照。
6. 隐私自查:`git diff --cached` 中无 `local/`、真实截图、个人应用名、token。
7. 提交信息:`type(scope): 描述 (P编号)`,并回填本文 `[x]` 与 commit 哈希。

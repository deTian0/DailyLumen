---
name: clickup-tracking
description: ClickUp 是 DailyLumen 的「行为跟踪执行层」。本 skill 定义 ClickUp 空间结构与 list ID 速查、凭据与命令行入口、ClickUp 数据 → 复盘素材的映射口径、日期归属规则（用 date_closed 而非 due_date，含「次日早上补勾」回拨）、以及「两套打卡体系不许混」的边界。触发词：ClickUp、行为跟踪、习惯同步、日常事务、年度目标、阅读体系、cu.bat、clickup_client、从 ClickUp 拉记录出复盘。
agent_created: true
---

# ClickUp 行为跟踪 ↔ DailyLumen 复盘

> **分工先记死**：**ClickUp = 执行层**（我今天干了什么、有哪些待办）；
> **DailyLumen = 评价层**（这一天值几分、要不要熔断）。
> 素材供给仍是 ClickUp → 复盘；另有一条**受控回写**（复盘库 → 勾「每日复盘总结」）。
> ClickUp **不直接决定任何分数**。
>
> **并列数据源（v1.21.0）**：运动走「练练健身」API（`python -m review_tool keepstrong`，
> 只读 → 收件箱），与 ClickUp **互不替代**；两者都是输入通道，须先落 md 再 ingest（G1）。

## 0. 三条边界（先看这个）

**① ClickUp 不参与评分。** 四维分只由 `config.SCORE_THRESHOLDS` 规则 + 复盘 md 的数据块决定。
ClickUp 只提供「当日行为证据」，是否写进 md 由复盘流程判断。

**② 两套打卡体系，绝对不许混（R3）。**

| 体系 | 载体 | 内容 | 落到哪 |
| --- | --- | --- | --- |
| **个人打卡项** | 复盘 md「一、日常打卡」的 `- [x]` 勾选 | **补剂 / 护肤**（定义在 `config.PERSONAL_ITEMS`） | `personal_tracks` 表，可算依从率 |
| **ClickUp 习惯** | ClickUp「习惯与打卡」list | **行为习惯**（阅读 / 健身 / 背单词…） | **`habit_logs`**（v1.15.0 / M11）；与补剂表**永不合并** |

⛔ 别因为 ClickUp 勾了「每日阅读 30 分钟」就往 md 的「一、日常打卡」补一行 ——
那不属于补剂/护肤，会污染依从率，`doctor [打卡对账]` / `[习惯隔离 R3]` 会立刻报出来。

**③ 日期看 `date_closed`，不看 `due_date`（有且仅有「次日早上补勾」一处例外）。**
`due_date` 是**计划日**，`date_closed` 才是**实际完成时刻**。
统计「某天完成了什么」按 `date_closed` 落在目标日（东八区）过滤 —— 用 `due_date` 会把
「今天做完的昨天到期任务」判成昨天，把「今天到期但明天才做」判成今天。

**例外（v1.12.0）：次日早上补勾回拨。** 实际用法是「**当天做完、次日早上一起勾**」，
纯按 `date_closed` 会把前一天做的系统性记到第二天（实例：10-14 做的 3 条在 10-15
08:41/08:46 才勾）。规则在 `config.CLICKUP_REBATE`，三条**同时**满足才回拨：

| 条件 | 默认值 |
| --- | --- |
| ① 完成时刻早于当日 `morning_hour` 点 | 12:00 |
| ② 有 `due_date`，且日期 = 完成日 − N 天（`1 ≤ N ≤ lookback_days`） | 1 天 |
| ③ 归到该 `due_date` 那天（素材里标「完成 10-15 08:41 → 归 10-14 · 次日补勾」） | — |

⛔ **别放宽**：2026-10-13 迁移时整批关闭的 100+ 条历史任务 `due` 散在 6–9 月，
只看 ① 会把它们全拉回几个月前。宁可少归一天。
想关掉回拨：`morning_hour` 或 `lookback_days` 设 0。

**④ 口述事项必须落 ClickUp，历史补录打标记（2026-12-23）。** 对话里新增 / 报完成的待办，
一律在「日常事务」建对应任务并设 `due_date`（报完成直接 `complete`），⛔ 不许只在对话里
回一句「记上了 / 无需同步」—— 否则执行层与复盘叙事脱节。
事后补录历史口述时，ClickUp API **不支持回填 `date_closed`**（实测 `PUT` 返回 200 但服务端忽略），
任务名统一加 `CLICKUP_BACKFILL_PREFIX`（`"[补录 "`）+ description 注明实际完成日与来源 md；
`select_completed` 会排除带该前缀的任务，不污染补录当天的「当日完成」证据。

---

## 1. 凭据与入口（两套工具，勿混）

| 工具 | 落点 | 干什么 | 何时用 |
| --- | --- | --- | --- |
| **仓库 Client / CLI** | `review_tool.integrations.clickup` + `python -m review_tool clickup*` | 复盘管道：素材 / 习惯 sync / 勾「每日复盘总结」/ 偶发建任务评论 | **日常复盘首选** |
| **本机 cu.bat** | `~/.workbuddy/clickup-tools/`（`clickup_client.py`） | 通用 ClickUp：tree / 批量建任务 / 跨 list 迁移 / 归档 | 管道没覆盖的临时操作 |

- **凭据**：优先 `local/.env` 的 `CLICKUP_API_KEY` / `CLICKUP_TEAM_ID`；
  兼容回退 `~/.workbuddy/mcp.json` → `mcpServers.clickup.env.*`。
  🔴 **token 绝不写进本仓库任何文件**。
- **Workspace / Team ID**：`9014643172`（Detian's Workspace）——
  注意 token 里那串 `156108067` 是**用户 ID，不是 Team ID**。
- **本机 cu.bat**：解释器写在同目录 `python_path.txt`；只用标准库。
  ⛔ **不删、不迁进仓库**；与仓库 Client **并存**，边界见上表。
- **通用 API / 踩坑清单**见用户级 skill `clickup-api-bulk-tasks`。
  仓库侧踩坑指针：`docs/练练健身-API参考.md`（练练）+ 本文 §6（ClickUp）。
- **关集成**：`INTEGRATION_CLICKUP_ENABLED=false` → 相关 CLI 不发网；
  独立部署见 [`docs/独立部署.md`](../../../docs/独立部署.md)。

---

## 2. 空间结构速查（2026-10-13 重组后）

| 层级 | 名称 | ID | 形态 |
| --- | --- | --- | --- |
| Space | ls 的空间 | `90142766516` | — |
| Folder 生活 | 日常事务 | `<CLICKUP_LIST_ID>` | 每日流水 + **学习进度/读书进度**（v1.24.0 起原「成长」文件夹两 list 已并入：成长课 42 条 + 书单 60 条；课程靠任务名「成长课/主课/书名」分类） |
| Folder 生活 | 习惯与打卡 | `<CLICKUP_LIST_ID>` | 6 条长期习惯（**2026-11-09 起「寻找并调整好习惯」已 archive 暂停，活跃 5 条**），见下 |
| 顶层 | 工作 | `<CLICKUP_LIST_ID>` | **工时 / 工单记录**（形如「TeammateA-2h-修复…」，含请假工时）；**v1.11.0 起默认日采** |
| 顶层 | 项目孵化 | `<CLICKUP_LIST_ID>` | 想法 / 待孵化 |
| 顶层 | 2026 年度目标 | `<CLICKUP_LIST_ID>` | 12 个 Flag（父任务「计划-2026Flag」+ 11 子任务） |
| Folder 生活 | **每日填充卡**（v1.108.0） | `CLICKUP_LIST_FILLIN`（本机 `.env`） | 主观填报：精力/心情/三时长/一句话总结；任务名形如「填充卡 2026-12-07」，description 用 `key: value`。**独立 list，不进 `CLICKUP_DAILY_IDS`** |
| Space | 个人 | `90144434151` | 空 |

> ⚠️ **list 清单有两处，改要一起改**：本文是**口径与语义**的来源；代码侧的采集清单在
> `review_tool/config.py` 的 `CLICKUP_LISTS`（`clickup` 子命令按它取数，`daily=True` 为默认每日来源）。
> 新增 / 归档 list 时两处同步，否则「文档里有、命令不采」或反过来。
> ⚠️ **填充卡是第三处**（`config.LIST_FILLIN` ← `.env` 的 `CLICKUP_LIST_FILLIN`）：它**刻意不进**
> `CLICKUP_LISTS`，由 `clickup` 命令单独拉、单独渲染成「主观填充卡」段。

**「习惯与打卡」6 条**：每日阅读 30 分钟 / 练练健身 / 整理随手记app数据 / 每日复盘总结 /
墨墨背单词app / 寻找一些个人提升的好习惯，然后调整自己。

**已归档**（`PUT /list/{id} {"archived":true}`，可 Unarchive 还原，不占侧栏）：
日常 `<CLICKUP_LIST_ID>`、任务 `<CLICKUP_LIST_ID>`、想法 `<CLICKUP_LIST_ID>`、旧成长课 `<CLICKUP_LIST_ID>`。
⚠️ 读归档 list 的任务要传 **`archived=false`**（传 `true` 会返回空数组，看着像数据全丢）。

---

## 3. 映射口径：ClickUp → 复盘

| ClickUp 来源 | 能证明什么 | 落到复盘的位置 | 流向 |
| --- | --- | --- | --- |
| 日常事务 · 当日完成项 | 今天具体做了什么 | 「二、今日三件事」的素材候选 | 只读 |
| 习惯与打卡 · 完成情况 | 长期习惯的连续性 | `habit_logs`（依从率 / streak / 断更）+ 素材佐证 | **ClickUp → 库**（v1.15.0） |
| 成长课 · 14周计划 | 学习进度 | `学习投入_h` 的证据；可进 `learning_logs`（md 附录） | 只读素材 |
| 阅读与学习 | 读书进度 | `学习投入_h` 的证据；可进 `learning_logs`（md 附录） | 只读素材 |
| 工作 · 当日完成项 | 当天工作产出（工时 / 工单） | 「二、今日三件事」工作栏 / `深度工作_h` 的证据 | 只读 |
| 项目孵化 | 副业想法推进 | 同上（默认不采，按需 `--list <CLICKUP_LIST_ID>`） | 只读 |
| 2026 年度目标 | 长期方向 | 「四、明日 Top 3」的对照锚点 | 只读 |
| **每日填充卡**（v1.108.0） | 用户当日主观填报（精力/心情/三时长/一句话总结），按任务名日期归日 | 「主观填充卡」段 → 回填 md 数据块对应字段 | **只读素材**：⛔ 不进「当日完成」合计、⛔ 不直接入库、⛔ 不参与评分 |

**四条受控写方向（互不干扰）**

| 方向 | 命令 | 写什么 |
| --- | --- | --- |
| **库 → ClickUp**（v1.7.0） | `clickup-push` | 只勾「每日复盘总结」元任务 |
| **ClickUp → 库**（v1.15.0 · **唯一**） | `habits --sync` / `clickup --with-habits` | 6 条习惯 → `habit_logs` 快照（幂等；不改写已有 `done`） |
| **人手偶发写任务**（v1.60.0 / I2） | `clickup-task` | 建任务 / 改状态 / 评论；默认 dry-run，`--apply` 才写；**不写** `habit_logs`、不参与四维 |
| **代勾习惯**（v1.83.0 / B15） | `clickup-habit` | 只勾「练练健身」（`lianlian`）；默认 dry-run；**不**写 `habit_logs` / 训练表（入库仍走 sync） |

库 → ClickUp 通道：复盘已入库后，用项目命令把「习惯与打卡」里的**每日复盘总结**
元任务标完成 —— **只写这一条**，不碰其它任务。`clickup-task` **不能替代** `clickup-push`。
B15 代勾「练练健身」是**另一条**窄通道（习惯 Continuity），≠ 训练明细入库，也**不能**替代 `habits --sync`。⛔ 禁止静默自动勾；⛔ 禁止用 ClickUp 反推 `training_*` / 四维分；Web 同源动作 `clickup_habit`（plan→confirm）。

```bash
python -m review_tool clickup-push 2026-10-12            # 默认 dry-run，只打印
python -m review_tool clickup-push 2026-10-12 --apply    # 真写 + GET 回读
python -m review_tool clickup-habit --habit lianlian --date 2026-11-08   # 预览代勾
python -m review_tool clickup-habit --habit lianlian --date 2026-11-08 --apply
python -m review_tool clickup-task --create "买菜" --list <ID>   # dry-run
python -m review_tool clickup-task --create "买菜" --list <ID> --apply
```

| 冲突规则 | 内容 |
| --- | --- |
| 权威方向 | **复盘（库）为权威 → ClickUp 为下游**。永远不由 ClickUp 反推复盘 |
| 写谁 | 只写 `config.CLICKUP_REVIEW_TASK`（默认 list `<CLICKUP_LIST_ID>` + 名「每日复盘总结」） |
| 幂等 | 已 complete / closed → 跳过 |
| 默认安全 | 默认 dry-run；显式 `--apply` 才真写 |
| 失败保守 | PUT 后 GET 回读；不符重试一次，仍失败则非 0 退出（不信状态码） |

**复盘向偶发写**（I2 · 默认 dry-run，`--apply` 才写；**不写** `habit_logs`、不参与四维）：

```bash
python -m review_tool clickup-task --create "买菜" [--list ID] [--apply]
python -m review_tool clickup-task --status <task_id> complete [--apply]
python -m review_tool clickup-task --comment <task_id> "备注" [--apply]
```

与 `clickup-push`（只勾「每日复盘总结」）**互不替代**。批量跨 list / 自定义字段批量
仍用本机 `cu.bat` / 用户级 skill。写操作后一律 `GET` 回读确认。

---

## 4. 取「某天完成了什么」（复盘时的标准动作）

**首选：直接跑项目自带命令**（v1.6.0 起，取数已代码化 —— 别再手写脚本）：

```bash
python -m review_tool clickup 2026-10-13            # 落 每日复盘/收件箱/clickup-素材-2026-10-13.md
python -m review_tool clickup 2026-10-13 --stdout   # 只看不落文件
python -m review_tool clickup --list <CLICKUP_LIST_ID>   # 换一批 list（可重复，也可逗号分隔）
```

v1.8.1 起素材简报除「当日完成 / 当日到期未完成」外，还带 **进行中 / 逾期 /
跨天未闭合**（便于写明日 Top 3）。仍只读、不落库、不参与评分。

- 默认采 `config.CLICKUP_DAILY_IDS`（日常事务 + 习惯与打卡 + **工作**）；改范围改 `config.CLICKUP_LISTS`。
  ⚠️ **v1.11.0 前「工作」是 `daily=False`** —— 导致 10-13（9 条）/ 10-14（2 条）等工作记录
  整批缺席每日素材，复盘「工作」栏只能靠用户自报。看到「当日完成 0 条」先怀疑采集范围，再怀疑数据。
- 它**已经替你处理**了四个坑：按 `date_closed` 归日（东八区）+「次日早上补勾」回拨、
  带 `include_closed=true`、按 id 去重 **+ 翻页**（单页 100，不翻页会静默漏）。
  ⚠️ 素材里的「当日完成」可能**大于**当日 `date_closed` 的条数 —— 多出来的是回拨进来的，
  条目标了「次日补勾」，表头下方也有 `其中 N 条为「次日早上补勾」回拨` 一行。
- 产出是**素材**（落 `收件箱/`，不参与 ingest 扫描），**不是**复盘成品；同一分钟 ≥10 条完成
  时素材会自带「疑似批量改状态」提示，别把那数字读成「一口气干了 N 件事」。
- 退出码：`0` 成功 / `1` 取数失败（网络 / 认证）/ `2` 用法或凭据问题。

**临时查别的维度**（命令没覆盖的）才手写脚本，但下面这条口径必须守死：
先拉全量（**必须带 `include_closed=true`**，否则已完成任务全漏），
再按「归属日」落在目标日过滤（**归日别自己重写** —— 直接复用
`review_tool.pipeline.clickup.completion_day`，它已含「次日早上补勾」回拨），最后按 list 分组。

```python
import json, datetime, urllib.request, os
from review_tool.pipeline.clickup import completion_day   # 归日（含回拨），别自己实现

KEY = json.load(open(os.path.expanduser('~/.workbuddy/mcp.json'), encoding='utf-8-sig')) \
          ['mcpServers']['clickup']['env']['CLICKUP_API_KEY']
TZ = datetime.timezone(datetime.timedelta(hours=8))
DAY = '2026-10-14'          # 目标日

def day_of(ms):             # ClickUp 的毫秒时间戳 -> 东八区日期串
    return datetime.datetime.fromtimestamp(int(ms) / 1000, TZ).strftime('%Y-%m-%d')

def get(path):
    r = urllib.request.Request('https://api.clickup.com/api/v2' + path)
    r.add_header('Authorization', KEY)
    with urllib.request.urlopen(r, timeout=60) as resp:
        return json.loads(resp.read().decode('utf-8'))

for lid in ['<CLICKUP_LIST_ID>', '<CLICKUP_LIST_ID>', '<CLICKUP_LIST_ID>']:   # 日常事务 / 习惯与打卡 / 工作
    ts = get('/list/%s/task?subtasks=true&include_closed=true&page=0' % lid).get('tasks', [])
    hit = [t for t in ts if t.get('date_closed') and completion_day(t) == DAY]
    print('== list %s  当日完成 %d 条 ==' % (lid, len(hit)))
    for t in hit:
        print('  -', t['name'])
```

---

## 5. 常用命令

```bash
# ① 复盘取数（首选，走项目自带管道；素材不参与评分）
cd <仓库根> && python -m review_tool clickup 2026-10-13          # → 收件箱/clickup-素材-<日期>.md
python -m review_tool clickup --stdout                           # 只看不落文件（默认今天）
python -m review_tool clickup --with-habits                      # 素材附习惯段 + 同步 habit_logs
python -m review_tool clickup --no-fillin                        # 不拉主观填充卡段

# ①a 主观填充卡（v1.108.0）：建当日空模板卡 → 用户在 ClickUp 填 → 上面 clickup 自动拉
python -m review_tool clickup-fillin 2026-12-07                  # 默认 dry-run
python -m review_tool clickup-fillin 2026-12-07 --apply          # 真写；幂等，已存在则跳过不覆盖

# ①b 只同步习惯快照（ClickUp → habit_logs）
python -m review_tool habits --sync 2026-10-15                   # 写库
python -m review_tool habits --sync --dry-run                    # 只打印
python -m review_tool habits                                     # 依从率 / streak / 断更报告

# ② 复盘完成后回写元任务（默认 dry-run；--apply 才真写）
python -m review_tool clickup-push 2026-10-12                    # 预览
python -m review_tool clickup-push 2026-10-12 --apply            # 勾「每日复盘总结」

# ②b 复盘向偶发写（建任务/改状态/评论；默认 dry-run；不写 habit_logs）
python -m review_tool clickup-task --create "买菜" --list <CLICKUP_LIST_ID> --apply
python -m review_tool clickup-task --status <task_id> complete --apply

# ③ 本机 cu.bat（通用工具；非复盘管道）
PY=$(cat ~/.workbuddy/clickup-tools/python_path.txt)
CLI=~/.workbuddy/clickup-tools/clickup_client.py
$PY $CLI whoami                      # 确认连得上（认证失败 = token 失效/已轮换）
$PY $CLI tree                        # 整个工作区结构
$PY $CLI ls <CLICKUP_LIST_ID> --all       # 看某个 list（--all = 含已完成）
$PY $CLI show <task_id>              # 单条任务详情
$PY $CLI add <CLICKUP_LIST_ID> "任务名" --due 2026-10-20 --tags 生活 --priority 3
$PY $CLI done <task_id>              # 标完成（写后会回读 status）
$PY $CLI archive <list_id>           # 归档 list（可 Unarchive 还原）
```

---

## 6. 坑（复盘场景高发的几条）

| 坑 | 表现 | 处理 |
| --- | --- | --- |
| 拉不到已完成任务 | 只拿到几条，看着像「今天什么都没干」 | 必须带 `include_closed=true`；`subtasks=true` 分页会**重复返回**，按 `id` 去重 |
| 用 `due_date` 判完成日 | 今天的完成项被算到昨天 / 明天 | 用 `date_closed`；仅「次日早上补勾」按 `config.CLICKUP_REBATE` 回拨 |
| 手写脚本漏掉回拨 | 自己拉的清单与 `python -m review_tool clickup` 对不上（差的就是次日补勾的几条） | 手写脚本要复用 `review_tool.pipeline.clickup.completion_day(t)`，别自己重写归日 |
| 归档 list 返回空 | 以为数据全丢 | 传 `archived=false`（不是 `true`） |
| 写操作 200 但没生效 | 移动类字段被静默忽略 | **一律 GET 回读确认**，不信状态码 |
| 限流 | 免费版 100 次/分 | 批量间隔 0.25s |
| 中文标签名进 URL 崩 | `UnicodeEncodeError` | 路径里的自定义名过 `urllib.parse.quote()` |
| 日期传字符串 | `{"err":"Date invalid","ECODE":"INPUT_006"}` | 一律 Unix **毫秒整数** |

---

## 7. 安全

- `pk_` token **长期有效、能读写整个 Workspace**。本机副本在 `~/.workbuddy/mcp.json`（明文）。
  - 一旦出现在对话 / 截图 / 公开文件里 → 到 ClickUp 后台 `Settings → Apps` 重新生成，
    然后更新 mcp.json（两台机器要**一起换**，否则一台 401）。
  - 迁移包（含明文 key 的 zip / 文件夹）装完即删。
- 本 skill 及其所在仓库**不含 token**；引用凭据一律走 `~/.workbuddy/mcp.json`。

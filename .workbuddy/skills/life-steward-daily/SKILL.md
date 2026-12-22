---
name: life-steward-daily
description: DailyLumen 总管家三段 SOP —— 晨间 brief、夜间复盘编排、周度六段合一报告。适用于「早上好 / 今天怎么安排」「把今天复盘弄一下」「出周报」这类请求。触发词：早上好、今天怎么安排、晨间 brief、夜间复盘、出周报、总管家、steward。
agent_created: true
---

# 总管家日常编排（晨间 / 夜间 / 周度）

> v1.18.0 / M14。编排层是**入口**，不是新算法：数字一律来自既有 CLI / 模块，
> 本 skill 只规定**何时跑什么、按什么顺序说**。
> 项目口径见 `dailylumen-conventions`；夜间素材→成品见 `daily-review-intake`。
>
> ⛔ **不新增定时任务**。一切按用户开口触发。

## 统一命令

```bash
# 在仓库根；使用已安装本项目的 Python ≥3.10
python -m review_tool steward --slot morning [YYYY-MM-DD] [--todo "…"]…
python -m review_tool steward --slot evening [YYYY-MM-DD]
python -m review_tool steward --slot week [ISO周|YYYY-MM-DD]
# 结构化：加 --json
```

每个数字块都带 `source=…`，可对照同名 CLI 复核。

---

## 段 A · 晨间 brief

**触发**：用户说「早上好 / 今天怎么安排 / 晨间 brief」。

**步骤**

1. 跑 `steward --slot morning`（默认锚点 = 库内最近一天；可显式给今天日期）。
2. 待办 Top 3：先 `clickup --stdout` 取「进行中」，再用  
   `steward --slot morning --todo "…" --todo "…" --todo "…"` 注入；  
   或在回复里直接摘 clickup 前 3 条（**不要编造任务**）。
3. 按输出四段口头复述给用户：
   - 昨日四维 + 熔断（`fuse` 同源）
   - 今日训练课（M21：默认**不判断**今天练不练，不把星期说成休息日；要课名先
     `keepstrong --type plan`，再用 `steward --slot morning --plan 课名`。
     本周完成课次来自 `coach`；`TRAINING_PLAN` 为空时不判加量）
   - 饮食目标（`PROFILE.macro_targets` / `nutrition`）
   - 待办 Top 3

**禁止**：自己算分、自己估缺口、自己发明课表。

---

## 段 B · 夜间复盘

**触发**：用户投递截图 / 文档 / 文字简报，或说「把今天复盘弄一下 / 睡前复盘」。

### 微信读书凭据与拉取约定（共享规范）

- **凭据来源**：统一从本仓库 `local/.env` 的 `WEREAD_API_KEY` 读取（`local/.env` 已 gitignore；若缺失才回退系统环境变量 `WEREAD_API_KEY`）。所有在本工作区运行的智能体（WorkBuddy 及其他 Agent）均从此处读取，**严禁将 Key 写入任何 git 跟踪文件**。
- **日采入口（只读）**：`python scripts/weread_daily.py [YYYY-MM-DD]`（可加 `--json`），拉取当日微信读书阅读时长与活跃书目，作为学习素材补充（不直接改四维分）。

### 快速模式：睡前 1 分钟极简口述复盘（手机 WorkBuddy 首选）

**触发**：用户发来「当天截图（睡眠 / 饮食 / 屏幕）+ 一段自然口语化文字/语音」（不再要求用户手填「每日填充卡」表单）。

**口语化输入 → 复盘字段映射规则**（用户没提到的项一律留空，**严禁脑补或反问追填表单**）：

| 口语表达示例 | 落盘位置 | 解析规则 |
| --- | --- | --- |
| 「补剂全吃了」「早上吃了、中午晚上忘了」「今天没吃补剂」 | `一、日常打卡` 对应补剂项 | 明确说吃了才勾 `[x]`，漏了/没提就留空，不补打卡 |
| 「精力还行 / 累瘫了 / 状态不错」「心情挺好 / 一般 / 有点烦」 | 数据块 `精力` / `心情` | 归一为档位：精力 `高/中/低`，心情 `好/一般/差`（可带简短括号说明） |
| 「专心干活 4 小时」「看书/上课 1 小时」「健身加陪家人 1.5 小时」 | `五、时间投入` + 数据块三时长 | 转为小数小时；⚠️ 打游戏 / 刷短视频属于被动消遣，**不计入** `生活投入_h` |
| 「看了《葡萄成熟时》20 页」「看了积极心理学第 1 讲」「今天搞定了 XX」 | `二、今日三件事` + `附录·学习记录` + `一句话总结` | 实体书与成长课按实际提到的落盘，不硬凑 3 条 |
| 附带的睡眠 / 饮食 / 屏幕截图 | 走 `daily-review-intake` 识图落 md | 按醒来日归属，体脂无图留空勿伪造 |

**自动拉取与收尾闭环（用户发完一条后自动串完，不打断）**：

1. **拉微信读书**：`python scripts/weread_daily.py <归属日>`，将当日微信读书时长与书目并入学习素材 / `附录·学习记录`（若当日 >0 分钟）。
2. **拉练练健身 + ClickUp**：`python -m review_tool daily-pull --date <归属日> --apply`（一键完成练练落 md + ClickUp 习惯快照 + ingest）。
3. **合并口述与截图入库**：将口语解析结果与截图数据写入当日复盘 md → `python -m review_tool ingest`。
4. **代勾 ClickUp**：
   - `python -m review_tool clickup-push <归属日> --apply`（勾掉「每日复盘总结」）。
   - 若当日有练练训练记录，按 `clickup-tracking` 规则执行或提示 `clickup-habit --habit lianlian --date <归属日> --apply`。
5. **手机端极简收工回执**（控制在 3–5 行内，不刷屏）：只汇报「已落盘内容（口述+截图） / 自动同步结果（练练+微信读书+ClickUp） / 如有缺项仅一句提示」，让用户直接睡觉。

### 标准步骤（完整核对模式）

1. 跑 `steward --slot evening [归属日]` 看清单（确认日是否已在库）。
2. **整段交给** skill **`daily-review-intake`**（本 skill 不重复其细则）。
3. 回填指引（与 intake 章节对齐，命令见 evening 输出）：
   - 体征 → intake §3.5 → `body`
   - 训练 → intake §3.6 → `keepstrong --date <被复盘日> --write --ingest`
   - 饮食 → intake §3.6 → `nutrition`
   - 学习 → intake §3.7 → `tutor`（微信读书可先跑 `python scripts/weread_daily.py <归属日>`）
   - ⚡ **偷懒通道（v1.39.0 / M33）**：`daily-pull --date <归属日> --apply`
     一条命令跑完「练练落 md + 习惯快照 + 全量 ingest」，默认 dry-run 可先看计划。
     **仅夜间用**（会打网：练练 + ClickUp）；它不替代上面的字段级回填，
     只保证「链路不会因为忘跑命令而静默缺数」。
4. 收尾：`doctor`（写「七、AI 评价」前看熔断段）；再 `ingest` 兜底 summary；
   最后按 intake §6.1 跑 `clickup-push <日期> --apply` 勾掉元任务。

**禁止**：只进库不落 md；手改四维分；把 ClickUp 习惯勾进「一、日常打卡」。

---

## 段 C · 周度报告

**触发**：用户说「出周报 / 这周怎么样 / 周度总览」。

**步骤**

1. 跑 `steward --slot week <ISO周>`（或给周内某日，由日期推 ISO 周）。
2. 按六段向用户汇报（均可溯源）：

| 段 | 溯源 CLI / 模块 |
| --- | --- |
| 四维 | `week` / `analyze.collect` |
| 体征 | `body` |
| 训练 | `coach` + 周 `training_structure` |
| 饮食 | `nutrition` + 周宏量 |
| 习惯 | `habits` |
| 学习 | `tutor` |

3. 若要落盘结构化周总结骨架：另跑 `week <N> --write`（叙事段仍手写；与 M8 口径一致）。
4. 极值 / 「连续 N 周垫底」等断言**必须脚本复算**，禁止抄旧周报数字。
5. 🔴 **建议段必挂 `life-decision-guide`**（2026-10-30 用户拍板，写死）：对本周投入产出最差项 /
   「连续垫底」维度，先查《高性价比人生指南》条目再给动作——注明第几节第几条，
   书里没写的明说没写，常识单独标注；四样分开算不互相折算，不同口径不排序。
   **纯只读、不参与评分**；月报同理（见 `dailylumen-conventions` §4）。

---

## 与既有资产的边界

| 事 | 谁负责 |
| --- | --- |
| 评分 / 熔断 / 权威归属 | `dailylumen-conventions` |
| 素材 → 当日成品复盘 | `daily-review-intake` |
| ClickUp 归日 / 两套打卡隔离 | `clickup-tracking` |
| 三段编排入口 | **本 skill** + CLI `steward` |

编排输出里若某段为空，如实说「库中无记录 / 请先 ingest」，**不要填默认分**。

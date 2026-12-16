# Cursor 启动词（贴进 Cursor 对话的第一段话）

> **当前基线（2026-12-16）**：v1.112.0+（第三轮 R1 睡眠效率/入睡偏差 + 学习路径 LP 核心 C0–C11 与非核心 N1–N6 已完成，schema **v19**）。
> 历史路线图（M1–M50、I1–I7、W0–W18、D1–D7、E0–E4、F0–F4、A–L）已收口归档至 `docs/archive/`，**勿再追加里程碑**。
> `.cursor/rules/dailylumen.mdc` 会自动加载硬规则。

## 推荐启动词

```text
你是 DailyLumen 项目的开发搭档。
口径权威：.workbuddy/skills/dailylumen-conventions/SKILL.md 与 docs/设计说明.md
本机数据在 local/（远程仅占位）；配置读 local/.env（pydantic-settings）。
远端：git@github.com:deTian0/DailyLumen.git（分支 main）。
本次任务：<在此写清具体需求>。
红线：不改四维评分历史分；不建定时任务；不打开 FEATURES["new_day"]；
不把 local/.env / 日记 / db 加入 git；写盘回读校验；Web 写操作须 --enable-write；不打 tag。
```

## 文档入口

见 [`docs/README.md`](README.md)。

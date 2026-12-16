# 小清单:httpx2 警告 · 覆盖率检查

> 2026-12-15。基线:`ruff` 全通过;`pytest` 1683 passed / 2 skipped / 1 warning。

## 1. httpx2 弃用警告
警告原文:`StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`(来自 `fastapi/testclient.py`)。只影响**测试**,不影响运行。

- [ ] S1 **先查证再动手**:确认 `httpx2` 在 PyPI 上的真实包名/版本,以及当前 `fastapi==0.162.0`、`starlette` 版本是否已推荐它;**查不到权威说明则不改**,只在 `pyproject.toml` 的 pytest 配置里加 `filterwarnings` 精确忽略这一条并写注释"待上游稳定后迁移"。
- [ ] S2 若可迁移:`pyproject.toml` 的 `dev` 依赖组把 `httpx==0.28.1` 换成/加上 `httpx2==<锁定版本>`,同步 `uv.lock`、`.github/workflows/ci.yml` 里写死的 `"httpx==0.28.1"`(CI 有 2 处 pip install)、`requirements.txt`(若含)。
- [ ] S3 `uv sync --group dev --extra web` → `pytest -q`,确认 1683 passed 不变且警告消失;`tests/api` 里若直接 `import httpx` 需逐个确认。
- [ ] S4 单独一个 commit:`chore(deps): migrate test client to httpx2 (S1-S3)`;失败则回滚,改走 S1 的"精确忽略"方案。

## 2. 覆盖率检查(本机)
CI 的覆盖率门槛为 `--fail-under=83`。

```powershell
.\.venv\Scripts\python.exe -m coverage run -m pytest -q
.\.venv\Scripts\python.exe -m coverage report -m --omit="tests/*" | Select-Object -Last 40
.\.venv\Scripts\python.exe -m coverage report --omit="tests/*" --fail-under=83
```
- [ ] C1 记录总覆盖率到 `docs/plans/第三轮迭代-试运行与学习路径-待办计划.md` 的"R0 基线"。
- [ ] C2 列出覆盖率 <70% 的模块(尤其本轮新增:`vision_intake`、`import_apply`、`import_dir`、`mi_fitness_export`、`data_completeness`、`themes`、`search`),**只记录不立刻补**,试运行中发现缺陷的模块优先补。
- [ ] C3 若实测明显高于 83%(如 ≥86%),把门槛上调到"实测 −2%",防止回退;若低于 83% 则先补测试,不降门槛。
- [ ] C4 补充:2 个 skipped 测试的原因记录一行(平台/外部依赖),确认不是被遗忘的失败。

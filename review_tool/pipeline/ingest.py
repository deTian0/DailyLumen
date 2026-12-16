"""入库：扫描每日复盘目录 -> 解析 -> 补全四维评分 -> 写入 SQLite。

用法:
    python -m review_tool ingest                # 入库「每日复盘/」全部 .md
    python -m review_tool ingest 路径.md        # 只入库指定文件
    python -m review_tool ingest --overwrite    # 整行覆盖（默认只补空、不擦已有值）
    python -m review_tool ingest --prune-tracks # 顺带清理源 md 已无的陈旧打卡行
    python -m review_tool ingest --mirror       # 从镜像目录读（MIRROR_DIR/每日复盘）

扫描范围：``每日复盘/`` 递归，但**跳过** 收件箱（原始素材）、草稿箱
（AI / 候选未定稿）与历史源复盘（语雀旧格式归档，需先经 import-history
转成标准格式）。

含「草稿 / 待人审」或 ``<!-- dailylumen:llm-pending-review -->`` 的 md
**默认跳过**（防误吞未定稿）；``--allow-ai-draft`` 可强制入库。

运动时长：字段为空时，会由「二、今日三件事」的描述折算补全（见 bodyweight 模块），
并在输出里标注「由描述折算」，来源记入 ``exercise_src`` 列。

**训练日未记录按 0 计**（v1.3.2 口径，用户拍板）：折算也没有命中时，
训练日的 ``exercise_min`` 记 0、来源记 ``zero`` —— 「没填」即「没练」，
计入达成分母的「未达标」，不再保留「未记录」豁免态。非训练日不填。

**打卡对账**（v1.4.2）：``upsert_personal_track`` 只增不删，源文本的规范 ID 变化
（如 Move Free 由裸 ``movefree`` 变成 ``movefree@noon`` + ``movefree@evening``）
会让旧键永久留在库里、同一剂量被重复计入依从率。``--prune-tracks`` 按
「一、日常打卡」的解析结果做权威集合删除（章节缺失则跳过，见 parse.has_tracks_section）。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

from ..config import (
    ARCHIVE_SRC_DIR,
    DRAFTS_DIR,
    INBOX_DIR,
    INPUT_DIR,
    MIRROR_INPUT_DIR,
    PROFILE,
)
from ..core.ai_draft import is_ai_draft_pending
from ..core.promises import classify as classify_promise
from ..core.score import compute_scores, system_score_from
from ..storage.db import (
    count,
    count_nutrition_days,
    count_promise_days,
    open_db,
    prune_personal_tracks,
    rebuild_review_queue,
    replace_nutrition_items,
    replace_promises,
    upsert,
    upsert_body_metrics,
    upsert_learning_log,
    upsert_personal_track,
    upsert_training,
)
from .parse import parse_text

# 扫描时跳过的子目录（原始素材 / AI 草稿箱 / 旧格式归档，都不属于定稿复盘）
SKIP_DIRS = (
    os.path.basename(INBOX_DIR),
    os.path.basename(DRAFTS_DIR),
    os.path.basename(ARCHIVE_SRC_DIR),
)


def fill_training_day(row: dict) -> bool:
    """training_day 为空时按 config.PROFILE['training_weekdays'] 兜底。

    避免「缺失」的天数静默从 `WHERE training_day=1` 过滤中消失。
    返回是否发生了兜底填充。
    """
    if row.get("training_day") is not None or not row.get("date"):
        return False
    try:
        wd = datetime.strptime(row["date"], "%Y-%m-%d").weekday()
    except ValueError:
        return False
    row["training_day"] = 1 if wd in PROFILE["training_weekdays"] else 0
    return True


def fill_exercise_zero(row: dict) -> bool:
    """训练日运动未记录时按口径记 0（v1.3.2，用户拍板）。

    「没填」即「没练」：exercise_min 记 0、来源记 'zero'，计入达成分母的
    未达标，不再保留「未记录」态 —— 否则训练日达标率分母永远存疑。
    折算（bodyweight.estimate）优先于本兜底；非训练日不动（运动不是当天预期）。
    返回是否发生了兜底填充。
    """
    if row.get("training_day") != 1 or row.get("exercise_min") is not None:
        return False
    row["exercise_min"] = 0
    row["exercise_src"] = "zero"
    return True


def ingest_path(
    conn,
    path: str,
    *,
    overwrite: bool = False,
    prune_tracks: bool = False,
    allow_ai_draft: bool = False,
    log=None,
    _commit: bool = True,
    _rebuild_queue: bool = True,
    learning_topics: list[dict] | None = None,
    learning_paths_root: str | None = None,
) -> dict | None:
    """解析单个 md 文件并 upsert 入库。

    成功返回解析出的行 dict（含 ``exercise_src`` 等派生字段），失败返回 None。
    返回值可直接当布尔用（truthy 即成功）。

    ``prune_tracks``：写入打卡后，把该日期下**源 md 已无对应文本**的打卡行删掉
    （见 ``db.prune_personal_tracks``）。仅当「一、日常打卡」章节确实解析到了才
    执行 —— 否则解析失败会被误判成「当天没有这些项」。默认关闭。

    ``allow_ai_draft``：默认 False。含「草稿 / 待人审」等标记时跳过，
    避免 LLM 未人审内容被误 ingest；True 时强制入库。

    ``learning_topics`` / ``learning_paths_root``：透传给 ``parse_text``，
    便于单测隔离学习路径目录；默认合并静态主题与路径 aliases。
    """
    _emit = log or print
    try:
        with open(path, encoding="utf-8") as f:
            raw_md = f.read()
    except OSError as e:
        _emit(f"  [跳过] {os.path.basename(path)}: 无法读取 ({e})")
        return None
    if is_ai_draft_pending(raw_md) and not allow_ai_draft:
        _emit(
            f"  [跳过·未定稿] {os.path.basename(path)}: 含 AI 草稿/待人审标记；"
            "人审去掉标记后再 ingest，或加 --allow-ai-draft"
        )
        return None
    row = parse_text(
        raw_md,
        learning_topics=learning_topics,
        learning_paths_root=learning_paths_root,
    )
    row["raw_path"] = path
    if not row.get("date"):
        _emit(f"  [跳过] {os.path.basename(path)}: 未解析到日期")
        return None
    # 训练日兜底（缺失才填，不覆盖手填）
    fill_training_day(row)
    # 训练日运动未记录按 0 计（折算优先，见 fill_exercise_zero）
    fill_exercise_zero(row)
    # 自动补全缺失的四维评分（只补 None，不覆盖手填）
    compute_scores(row)
    # 重算系统分（四维补齐后）
    row["system_score"] = system_score_from(row)
    upsert(conn, row, overwrite=overwrite)
    # 写入个人定制打卡（补剂/护肤等），独立于通用评分表，不计入四维评分
    tracks = row.get("_personal_tracks", [])
    for category, track_key, item_key, item_label, done in tracks:
        upsert_personal_track(
            conn, row["date"], track_key, category, item_key, item_label, done
        )
    if prune_tracks and row.get("_tracks_section"):
        stale = prune_personal_tracks(conn, row["date"], {t[1] for t in tracks})
        if stale:
            row["_pruned_tracks"] = stale
            _emit(f"  [打卡对账] {row['date']} 删除 {len(stale)} 条源 md 已无的陈旧打卡: "
                  + ", ".join(stale))
    # 体征侧车 → body_metrics（不写 daily_reviews；独立指标区，不参与四维）
    body = row.get("_body_metrics")
    if body and any(body.get(k) is not None
                    for k in ("weight_kg", "body_fat_pct", "waist_cm")):
        payload = {
            "date": row["date"],
            "weight_kg": body.get("weight_kg"),
            "body_fat_pct": body.get("body_fat_pct"),
            "waist_cm": body.get("waist_cm"),
            "src": body.get("src") or "manual",
            "note": body.get("note"),
        }
        upsert_body_metrics(conn, payload, overwrite=overwrite)
    # 训练明细 → training_sessions / training_items（独立指标区；R2：
    # exercise_min 派生已在 parse 完成，此处只落两表）
    training = row.get("_training")
    if training is not None:
        session = {
            "date": row["date"],
            "session_key": training.get("session_key") or "main",
            "plan_name": training.get("plan_name"),
            "src": training.get("src"),
            "total_min": training.get("total_min"),
            "note": training.get("note"),
        }
        upsert_training(
            conn, session, training.get("items") or [], overwrite=overwrite
        )
    # 学习记录 → learning_logs + 重建 review_queue（独立指标区；G5）
    learning = row.get("_learning")
    if learning is not None:
        for item in learning:
            upsert_learning_log(
                conn,
                {
                    "date": row["date"],
                    "topic_key": item["topic_key"],
                    "topic": item.get("topic") or item["topic_key"],
                    "minutes": item.get("minutes"),
                    "src": item.get("src"),
                    "artifact": item.get("artifact"),
                },
                overwrite=overwrite,
            )
        if _rebuild_queue:
            rebuild_review_queue(conn)
    # 食物明细 → nutrition_items（独立指标区；不参与四维 G5）
    # 权威是源 md：章节存在即整体替换该日明细（先删后插）——
    # 没有天然主键，只能靠「该日 = md 里那张表」保证可重建与幂等。
    nutrition_items = row.get("_nutrition_items")
    if nutrition_items is not None:
        row["_nutrition_replaced"] = replace_nutrition_items(
            conn, row["date"], nutrition_items
        )
    # 承诺 → promises（独立指标区；不参与四维 G5）
    # 权威是源 md：只替换 md 里**出现过的** kind，缺失的 kind 不动库。
    # bucket 在这里算好再落库（core 零 I/O，storage 也不该 import core）。
    promises = row.get("_promises")
    if promises is not None:
        by_kind = {
            kind: [{"text": t, "bucket": classify_promise(t)} for t in texts]
            for kind, texts in promises.items()
        }
        row["_promises_replaced"] = replace_promises(conn, row["date"], by_kind)
    if _commit:
        conn.commit()
    return row


def _report_row(label: str, row: dict) -> None:
    """打印一条入库结果；运动时长若来自描述折算则显式标注。"""
    if row.get("exercise_src") == "derived":
        print(f"  [入库] {label}  ↳ 运动 {row['exercise_min']}min 由描述折算")
    else:
        print(f"  [入库] {label}")
    replaced = row.get("_nutrition_replaced")
    if replaced and replaced.get("inserted"):
        print(f"       ↳ 食物明细 {replaced['inserted']} 项")


def iter_markdown(input_dir: str) -> list[str]:
    """递归收集 input_dir 下所有 .md（含子目录，如 复盘/YYYY-MM/）。

    跳过收件箱与历史源复盘目录。
    """
    result: list[str] = []
    for root, _dirs, files in os.walk(input_dir):
        rel = os.path.relpath(root, input_dir)
        parts = rel.split(os.sep)
        if any(part in SKIP_DIRS for part in parts):
            continue
        for f in sorted(files):
            if f.endswith(".md"):
                result.append(os.path.join(root, f))
    return sorted(result)


def ingest_all(
    conn,
    input_dir: str = INPUT_DIR,
    *,
    overwrite: bool = False,
    prune_tracks: bool = False,
    allow_ai_draft: bool = False,
) -> int:
    """递归扫描 input_dir 下所有 .md 入库，返回成功条数。"""
    paths = iter_markdown(input_dir)
    ok = 0
    derived = 0
    saw_learning = False
    for p in paths:
        if not os.path.exists(p):
            continue
        row = ingest_path(
            conn,
            p,
            overwrite=overwrite,
            prune_tracks=prune_tracks,
            allow_ai_draft=allow_ai_draft,
            _commit=False,
            _rebuild_queue=False,
        )
        if row is None:
            continue
        ok += 1
        if row.get("_learning") is not None:
            saw_learning = True
        if row.get("exercise_src") == "derived":
            derived += 1
        _report_row(os.path.relpath(p, input_dir), row)
    if saw_learning:
        rebuild_review_queue(conn)
    conn.commit()
    if derived:
        print(f"  其中 {derived} 天的运动时长由「三件事」描述折算（见 config.BODYWEIGHT_MOVES）")
    return ok


def resolve_input_dir(argv: list[str]) -> str:
    """按 argv 决定复盘扫描根：``--mirror`` → 镜像目录，否则 local（默认）。"""
    return MIRROR_INPUT_DIR if "--mirror" in argv else INPUT_DIR


_KNOWN_FLAGS = frozenset({
    "--overwrite", "--force", "--prune-tracks", "--allow-ai-draft", "--mirror",
})


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    unknown = [a for a in argv if a.startswith("--") and a not in _KNOWN_FLAGS]
    if unknown:
        print(f"ingest: 未知参数: {' '.join(unknown)}", file=sys.stderr)
        return 2
    overwrite = "--overwrite" in argv or "--force" in argv
    prune_tracks = "--prune-tracks" in argv
    allow_ai_draft = "--allow-ai-draft" in argv
    input_dir = resolve_input_dir(argv)
    if "--mirror" in argv and not os.path.isdir(input_dir):
        print(f"  [提示] 镜像目录不存在: {input_dir}（先跑 `mirror --apply`）")
    args = [a for a in argv if not a.startswith("--")]

    with open_db(init=True, backup_source="ingest") as conn:
        before = count(conn)
        before_tracks = conn.execute("SELECT COUNT(*) FROM personal_tracks").fetchone()[0]

        if args:
            ok = 0
            for p in args:
                if not os.path.exists(p):
                    print(f"  [缺失] {p}")
                    continue
                row = ingest_path(
                    conn,
                    p,
                    overwrite=overwrite,
                    prune_tracks=prune_tracks,
                    allow_ai_draft=allow_ai_draft,
                )
                if row is not None:
                    ok += 1
                    _report_row(os.path.basename(p), row)
        else:
            ok = ingest_all(
                conn,
                input_dir,
                overwrite=overwrite,
                prune_tracks=prune_tracks,
                allow_ai_draft=allow_ai_draft,
            )

        after = count(conn)
        mode = "（整行覆盖模式）" if overwrite else "（保护模式：只补空值）"
        print(f"\n完成: 本次入库 {ok} 条, 数据库共 {after} 条 (新增/更新 {after - before})"
              f" {mode}")
        tracks = conn.execute("SELECT COUNT(*) FROM personal_tracks").fetchone()[0]
        line = f"个人打卡记录: {tracks} 条"
        if prune_tracks and tracks != before_tracks:
            line += f"（打卡对账删除 {before_tracks - tracks} 条陈旧项）"
        print(line)
        days = count_nutrition_days(conn)
        if days:
            print(f"食物明细: {days} 天有明细（不参与四维评分）")
        pdays = count_promise_days(conn)
        if pdays:
            ptotal = conn.execute("SELECT COUNT(*) FROM promises").fetchone()[0]
            print(f"承诺: {pdays} 天 {ptotal} 条（不参与四维评分）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

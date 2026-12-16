"""读图日流程（FR-I2 / W11 + P3.5）：上传/收件箱/结构化 JSON → 校验预览 → 写 md 数据块（不写库）。

双轨：
- ``plan_vision`` / ``confirm(vision)``：旧 Web 写流程（``/api/write/vision/*``）。
- ``intake_preview`` / ``confirm_intake_preview``：新 ``preview_token`` 流（``/api/intake/*``）。
"""
from __future__ import annotations

import datetime
import os
from typing import Any

from ..queries import QueryError, _check_date
from .base import TokenStore, plan_out, quote_arg, register, sha_file
from .review_md import check_unchanged, ingest_cli, md_path

MAX_IMAGES = 6
MAX_IMAGE_BYTES = 8 * 1024 * 1024
_IMAGE_MAGIC = ((b"\x89PNG\r\n\x1a\n", ".png"), (b"\xff\xd8\xff", ".jpg"))
_VISION_KINDS = (
    "auto", "diet", "sleep", "screen",
    "mi-sleep", "screen-day", "screen-apps",
)
_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}

# Record.field（英文）→ md 契约中文键（写盘用）
_EN_TO_CN: dict[str, str] = {
    "diet_kcal": "饮食热量_kcal",
    "carbs_g": "碳水_g",
    "fat_g": "脂肪_g",
    "protein_g": "蛋白质_g",
    "sleep_h": "睡眠时长_h",
    "sleep_quality": "睡眠质量",
    "bedtime": "入睡时间",
    "wake_time": "起床时间",
    "deep_sleep_pct": "深睡比例",
    "awake_count": "清醒次数",
    "sleep_efficiency_pct": "睡眠效率_pct",
    "bedtime_dev_min": "入睡偏差_min",
    "phone_h": "手机屏幕_h",
    "weight_kg": "体重_kg",
}


def _sniff_ext(raw: bytes) -> str | None:
    """按文件头判类型（不信扩展名 / 客户端 MIME）：仅 PNG / JPEG / WebP。"""
    for magic, ext in _IMAGE_MAGIC:
        if raw.startswith(magic):
            return ext
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    return None


def _decode_upload(item: dict[str, Any]) -> bytes:
    import base64
    import binascii

    data = str(item.get("data") or "")
    if "," in data and data.startswith("data:"):
        data = data.split(",", 1)[1]
    if len(data) > MAX_IMAGE_BYTES * 4 // 3 + 16:
        raise QueryError(413, "image_too_large", f"单张图片不得超过 {MAX_IMAGE_BYTES // 1024 // 1024} MB")
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as e:
        raise QueryError(422, "invalid_image", "图片数据不是合法的 base64") from e
    if len(raw) > MAX_IMAGE_BYTES:
        raise QueryError(413, "image_too_large", f"单张图片不得超过 {MAX_IMAGE_BYTES // 1024 // 1024} MB")
    if not raw or _sniff_ext(raw) is None:
        raise QueryError(415, "invalid_image", "只支持 PNG / JPEG / WebP 截图")
    return raw


def _inbox_file(name: str) -> str:
    """收件箱顶层图片：只收文件名（拒绝分隔符 / ..），并再用 realpath 兜底。"""
    from ...config import INBOX_DIR

    n = (name or "").strip()
    if not n or n != os.path.basename(n) or n in (".", "..") or "/" in n or "\\" in n:
        raise QueryError(422, "path_forbidden", "收件箱文件只能传文件名")
    root = os.path.realpath(INBOX_DIR)
    p = os.path.realpath(os.path.join(root, n))
    if os.path.dirname(p) != root:
        raise QueryError(422, "path_forbidden", "只允许 收件箱/ 顶层文件")
    if not os.path.isfile(p):
        raise QueryError(404, "inbox_missing", f"收件箱里找不到 {n}")
    if os.path.getsize(p) > MAX_IMAGE_BYTES:
        raise QueryError(413, "image_too_large", f"{n} 超过 {MAX_IMAGE_BYTES // 1024 // 1024} MB")
    with open(p, "rb") as f:
        if _sniff_ext(f.read(16)) is None:
            raise QueryError(415, "invalid_image", f"{n} 不是 PNG / JPEG / WebP")
    return p


def inbox_image(name: str) -> tuple[str, str]:
    """W12 缩略图：复用 ``_inbox_file`` 的防穿越 + 大小 + magic 校验；media type 按文件头定。"""
    p = _inbox_file(name)
    with open(p, "rb") as f:
        ext = _sniff_ext(f.read(16))
    return p, _MEDIA[ext or ".png"]


def list_inbox() -> dict[str, Any]:
    """收件箱顶层图片清单（只读；``已处理/`` 不列）。"""
    from ...config import INBOX_DIR

    items = []
    if os.path.isdir(INBOX_DIR):
        for n in sorted(os.listdir(INBOX_DIR)):
            p = os.path.join(INBOX_DIR, n)
            if os.path.isfile(p) and os.path.splitext(n)[1].lower() in (".png", ".jpg", ".jpeg", ".webp"):
                st = os.stat(p)
                items.append({"name": n, "size": st.st_size,
                              "mtime": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="minutes")})
    return {"items": items}


def plan_vision(tokens: TokenStore, day: str, *, kind: str = "auto",
                uploads: list[dict[str, Any]] | None = None, inbox: list[str] | None = None,
                client=None, mode: str | None = None) -> dict[str, Any]:
    """= ``llm-vision --image ... --date DAY``（dry-run）：读图 → 字段 + 冲突 + 数据块差异。

    上传图写到临时目录，**预览结束即删除**（无论成败）；token 里只存字段，不存图片。
    ``--write`` 前经 ``preview.can_confirm`` reject 闸门（与 CLI P3.4 一致）。
    """
    import shutil
    import tempfile

    from ...pipeline.deepseek import DeepSeekCredError, DeepSeekError, DeepSeekModeError
    from ...pipeline.vision_intake import run_vision_intake
    from ..ai_queries import _GATE_MSG, ai_status

    day = _check_date(day)
    if kind not in _VISION_KINDS:
        raise QueryError(
            422, "invalid_param",
            "kind 只能是 auto / diet / sleep / screen / mi-sleep / screen-day / screen-apps",
        )
    st = ai_status()
    eff_mode = mode or st["mode"]
    if eff_mode != "deepseek":  # 门禁在任何 I/O 之前：不落临时文件、不触网
        raise QueryError(409, "mode_gated", _GATE_MSG)
    if mode is None and not st["allowed"]:
        raise QueryError(409, "ai_disabled", st["reason"] or "AI 未开启")
    uploads, inbox = list(uploads or []), list(inbox or [])
    if not uploads and not inbox:
        raise QueryError(422, "invalid_param", "至少上传一张截图或选一张收件箱图片")
    if len(uploads) + len(inbox) > MAX_IMAGES:
        raise QueryError(422, "too_many_images", f"一次最多 {MAX_IMAGES} 张")
    inbox_paths = [_inbox_file(n) for n in inbox]
    decoded = [_decode_upload(u) for u in uploads]  # 先全部校验，再落临时文件
    md = md_path(day)

    tmp = tempfile.mkdtemp(prefix="dl-vision-")
    try:
        paths, labels = [], []
        for i, raw in enumerate(decoded):
            p = os.path.join(tmp, f"up{i + 1}{_sniff_ext(raw)}")
            with open(p, "wb") as f:
                f.write(raw)
            paths.append(p)
            labels.append(str(uploads[i].get("name") or f"上传图 {i + 1}")[:80])
        paths += inbox_paths
        labels += [os.path.basename(p) for p in inbox_paths]
        label_of = dict(zip(paths, labels, strict=True))
        try:
            res = run_vision_intake(paths, day, md_path=md, write=False, client=client,
                                    mode=eff_mode, skip_runlog=True, kind=kind)
        except DeepSeekModeError as e:
            raise QueryError(409, "mode_gated", _GATE_MSG) from e
        except DeepSeekCredError as e:
            raise QueryError(503, "ai_cred", "DeepSeek 凭据缺失或失效，请检查 local/.env") from e
        except (DeepSeekError, OSError) as e:
            raise QueryError(502, "ai_upstream", "读图调用失败（限流 / 网络 / 上游错误），请稍后重试") from e
        except ValueError as e:
            raise QueryError(502, "ai_parse", "模型返回无法解析为字段，请换图或重试") from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)  # 临时文件用后即清（成功 / 失败都清）

    fields = res["fields"]
    validation = res.get("preview") or {}
    preview = {
        "date": day, "kind": res["kind"], "fields": fields,
        "classification": res["classification"],
        "conflicts": res["conflicts"], "merge_strategy": res.get("merge_strategy"),
        "failed_images": [{"image": label_of.get(x["path"], "?"), "error": x["error"]}
                          for x in res["failed_images"]],
        "ok_images": [label_of.get(p, "?") for p in res.get("ok_images") or []],
        "changed": res["changed"], "diff_lines": res["diff_lines"],
        "inbox": [os.path.basename(p) for p in inbox_paths],
        "validation_level": validation.get("level") or res.get("validation_level"),
        "can_confirm": validation.get("can_confirm", True),
        "findings": validation.get("findings") or [],
        "preview_token": validation.get("preview_token"),
    }
    imgs = " ".join(f"--image {quote_arg(lb)}" for lb in labels)
    return plan_out(tokens, "vision", {"date": day, "md": md, "md_sha": sha_file(md),
                                       "fields": fields,
                                       "can_confirm": preview["can_confirm"],
                                       "validation_level": preview["validation_level"]},
                    preview=preview,
                    cli=f"python -m review_tool llm-vision {imgs} --date {day} --kind {kind} --write")


@register("vision")
def _apply_vision(p: dict[str, Any]) -> dict[str, Any]:
    from ...pipeline.md_data_block import write_data_block_fields

    if p.get("can_confirm") is False:
        raise QueryError(
            422, "validation_reject",
            f"校验为 {p.get('validation_level') or 'reject'}，拒绝写入（reject 闸门）",
        )
    check_unchanged(p)
    w = write_data_block_fields(p["md"], p["fields"])  # 自带写后回读；只动 md
    return {"written": w["written"], "diff_lines": w["diff_lines"], "pending_review": True,
            "next": f"数据块已写入 md（带待人审标记）；人审定稿后再入库：{ingest_cli(p['date'])}"}


def _existing_contract_fields(day: str) -> dict[str, object]:
    """从当日 md 数据块抽出非空契约字段，供冲突检测；无 md 时返回空。"""
    from ...core.llm_contract import CONTRACT_DATA_FIELDS
    from ...pipeline.md_data_block import extract_data_block_body
    from ...reports.llm_review import review_md_path

    path = review_md_path(day)
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        body = extract_data_block_body(f.read())
    out: dict[str, object] = {}
    for ln in body.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        for key in CONTRACT_DATA_FIELDS:
            prefix = key + ":"
            if s.startswith(prefix):
                val = s[len(prefix):].strip()
                if val != "":
                    out[key] = val
                break
    return out


def _records_to_contract_fields(records: list[Any]) -> dict[str, Any]:
    from ...core.llm_contract import CONTRACT_DATA_FIELDS, normalize_contract_fields

    raw: dict[str, Any] = {}
    for r in records:
        if getattr(r, "field", None) in (None, "date"):
            continue
        cn = _EN_TO_CN.get(r.field, r.field)
        raw[cn] = r.value
    fields = normalize_contract_fields(raw)
    fields.pop("_unknown", None)
    return {k: v for k, v in fields.items() if k in CONTRACT_DATA_FIELDS}


def _fields_dict_to_contract(fields: dict[str, Any]) -> dict[str, Any]:
    from ...core.llm_contract import CONTRACT_DATA_FIELDS, normalize_contract_fields

    mapped = {}
    for k, v in fields.items():
        mapped[_EN_TO_CN.get(k, k)] = v
    out = normalize_contract_fields(mapped)
    out.pop("_unknown", None)
    return {k: v for k, v in out.items() if k in CONTRACT_DATA_FIELDS and v not in (None, "")}


def intake_preview(
    *,
    day: str,
    kind: str = "auto",
    uploads: list[dict[str, Any]] | None = None,
    inbox: list[str] | None = None,
    structured: dict[str, Any] | None = None,
    shot_date: str | None = None,
    shot_hour: int | None = None,
    client=None,
    mode: str | None = None,
) -> dict[str, Any]:
    """``POST /api/intake/preview``：产出 ``preview_token``，不写 md / 不写库。

    - ``structured`` 非空：workbuddy / 宿主 JSON，可跳过 deepseek 门禁。
    - 仅图片：仍要求 deepseek（与 ``plan_vision`` 一致）。
    """
    import shutil
    import tempfile

    from ...integrations.llm.stub import StubLLMProvider
    from ...pipeline.deepseek import DeepSeekCredError, DeepSeekError, DeepSeekModeError
    from ...pipeline.vision_intake import (
        dedupe_images_by_hash,
        infer_preview_kind,
        normalize_vision_kind,
        run_vision_intake,
    )
    from ...pipeline.vision_preview import build_preview
    from ..ai_queries import _GATE_MSG, ai_status

    day = _check_date(day)
    try:
        kind = normalize_vision_kind(kind) if kind else "auto"
    except ValueError as e:
        raise QueryError(422, "invalid_param", str(e)) from e

    uploads, inbox = list(uploads or []), list(inbox or [])
    if structured is None and not uploads and not inbox:
        raise QueryError(422, "invalid_param", "至少提供 structured JSON，或上传/收件箱图片")
    if len(uploads) + len(inbox) > MAX_IMAGES:
        raise QueryError(422, "too_many_images", f"一次最多 {MAX_IMAGES} 张")

    existing = _existing_contract_fields(day)
    _CN_TO_EN = {v: k for k, v in _EN_TO_CN.items()}
    existing_en: dict[str, object] = {
        _CN_TO_EN.get(ck, ck): cv for ck, cv in existing.items()
    }

    if structured is not None:
        preview_kind = infer_preview_kind(kind, structured)
        preview = build_preview(
            StubLLMProvider(structured=structured),
            [],
            day=day,
            kind=preview_kind,
            structured=structured,
            existing=existing_en or None,
            shot_date=shot_date or day,
            shot_hour=shot_hour,
        )
        preview["day"] = day
        return preview

    st = ai_status()
    eff_mode = mode or st["mode"]
    if eff_mode != "deepseek":
        raise QueryError(409, "mode_gated", _GATE_MSG)
    if mode is None and not st["allowed"]:
        raise QueryError(409, "ai_disabled", st["reason"] or "AI 未开启")

    inbox_paths = [_inbox_file(n) for n in inbox]
    decoded = [_decode_upload(u) for u in uploads]

    tmp = tempfile.mkdtemp(prefix="dl-intake-")
    try:
        paths: list[str] = []
        for i, raw in enumerate(decoded):
            p = os.path.join(tmp, f"up{i + 1}{_sniff_ext(raw)}")
            with open(p, "wb") as f:
                f.write(raw)
            paths.append(p)
        paths += inbox_paths
        paths, _skipped = dedupe_images_by_hash(paths)
        try:
            res = run_vision_intake(
                paths, day, md_path=md_path(day), write=False,
                client=client, mode=eff_mode, skip_runlog=True, kind=kind,
                require_validation=False,
            )
        except DeepSeekModeError as e:
            raise QueryError(409, "mode_gated", _GATE_MSG) from e
        except DeepSeekCredError as e:
            raise QueryError(503, "ai_cred", "DeepSeek 凭据缺失或失效，请检查 local/.env") from e
        except (DeepSeekError, OSError) as e:
            raise QueryError(502, "ai_upstream", "读图调用失败（限流 / 网络 / 上游错误），请稍后重试") from e
        except ValueError as e:
            raise QueryError(502, "ai_parse", str(e)[:200]) from e
        preview = res.get("preview") or {}
        if not preview.get("preview_token"):
            preview_kind = infer_preview_kind(kind, res["fields"])
            preview = build_preview(
                StubLLMProvider(structured=res["fields"]),
                [],
                day=day,
                kind=preview_kind,
                structured=res["fields"],
                existing=existing_en or None,
                shot_date=shot_date or day,
                shot_hour=shot_hour,
            )
        elif existing_en:
            # run_vision_intake 预览未带 existing；补一次冲突检测
            preview_kind = infer_preview_kind(kind, res["fields"])
            preview = build_preview(
                StubLLMProvider(structured=res["fields"]),
                [],
                day=day,
                kind=preview_kind,
                structured=res["fields"],
                existing=existing_en,
                shot_date=shot_date or day,
                shot_hour=shot_hour,
            )
        preview["day"] = day
        preview["fields"] = res["fields"]
        preview["merge_strategy"] = res.get("merge_strategy")
        return preview
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def confirm_intake_preview(
    *,
    preview_token: str,
    fields: dict[str, Any] | None = None,
    override_conflicts: list[str] | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """``POST /api/intake/confirm``：一次性消费 token，服务端重校验后写 md（+ 可选 app_usage）。"""
    from ...core.vision_validate import Level
    from ...integrations.llm.stub import StubLLMProvider
    from ...pipeline.md_data_block import write_data_block_fields
    from ...pipeline.vision_intake import infer_preview_kind
    from ...pipeline.vision_preview import build_preview, consume_preview, peek_preview

    del override_conflicts  # 默认不覆盖手填；后续可按字段放行
    bundle = peek_preview(preview_token)
    if bundle is None:
        raise QueryError(409, "token_invalid", "preview_token 无效、已过期或已使用，请重新预览")

    day = bundle.day
    page_kind = bundle.page_kind
    # 用户编辑优先；否则用预览 records
    if fields is not None:
        write_fields = _fields_dict_to_contract(fields)
        structured_for_revalidate = dict(fields)
    else:
        write_fields = _records_to_contract_fields(bundle.records)
        structured_for_revalidate = dict(bundle.raw_fields) or dict(write_fields)

    existing = _existing_contract_fields(day)
    _CN_TO_EN = {v: k for k, v in _EN_TO_CN.items()}
    existing_en = {_CN_TO_EN.get(k, k): v for k, v in existing.items()}

    # 默认不覆盖手填：写盘时剔除仍冲突且未放行的字段
    for c in bundle.conflicts:
        field = c.get("field")
        if not field:
            continue
        cn = _EN_TO_CN.get(field, field)
        if cn in write_fields and field in existing_en:
            write_fields.pop(cn, None)

    kind_hint = {
        "mi_sleep_day": "mi-sleep",
        "screen_day": "screen-day",
        "screen_apps": "screen-apps",
        "diet": "diet",
    }.get(page_kind, "auto")
    preview_kind = infer_preview_kind(kind_hint, structured_for_revalidate)
    recheck = build_preview(
        StubLLMProvider(structured=structured_for_revalidate),
        [],
        day=day,
        kind=preview_kind if preview_kind != "auto" else kind_hint,
        structured=structured_for_revalidate,
        existing=existing_en or None,
    )
    if recheck.get("level") == Level.REJECT.value or not recheck.get("can_confirm", False):
        raise QueryError(
            422, "validation_reject",
            "服务端重校验为 reject，拒绝写入: "
            + "; ".join(f["message"] for f in recheck.get("findings") or []),
        )

    # 校验通过后再消费令牌（失败可重试同一 token）
    taken = consume_preview(preview_token)
    if taken is None:
        raise QueryError(409, "token_invalid", "preview_token 无效、已过期或已使用，请重新预览")

    path = md_path(day)
    if not os.path.isfile(path):
        raise QueryError(404, "md_missing", f"找不到复盘 md：{path}")

    app_usage_result: dict[str, Any] | None = None
    app_rows = list(getattr(taken, "app_rows", None) or recheck.get("app_rows") or [])
    if page_kind == "screen_apps" and app_rows and db_path:
        from ...core.app_category import categorize
        from ...pipeline.app_categories import load_app_category_mapping
        from ...storage.app_usage_repo import replace_app_usage
        from ...storage.db import init_db

        mapping = load_app_category_mapping()
        rows = [
            {
                "app_name": r["app_name"],
                "minutes": r["minutes"],
                "category": categorize(r["app_name"], mapping),
                "is_partial": bool(r.get("is_partial", True)),
            }
            for r in app_rows
        ]
        conn = init_db(db_path)
        try:
            app_usage_result = replace_app_usage(conn, day, rows, "screenshot")
            conn.commit()
        finally:
            conn.close()

    if not write_fields and not (app_usage_result and app_usage_result.get("inserted")):
        return {
            "written": False, "changed": False, "day": day, "page_kind": page_kind,
            "level": recheck.get("level"), "fields": {},
            "diff_lines": [], "pending_review": False,
            "app_usage": app_usage_result,
            "next": "无字段可写（可能全部与手填冲突且默认保留手填）",
        }
    w: dict[str, Any] = {"written": False, "changed": False, "diff_lines": []}
    if write_fields:
        w = write_data_block_fields(path, write_fields)
    next_msg = (
        f"数据块已写入 md（带待人审标记）；人审定稿后再入库：{ingest_cli(day)}"
        if w.get("written") else "内容未变或无可写字段"
    )
    if app_usage_result:
        next_msg += (
            f"；app_usage inserted={app_usage_result.get('inserted', 0)} "
            f"skipped={app_usage_result.get('skipped', 0)}"
        )
    return {
        "written": bool(w.get("written")) or bool(
            app_usage_result and app_usage_result.get("inserted")
        ),
        "changed": bool(w.get("changed")),
        "day": day,
        "page_kind": page_kind,
        "level": recheck.get("level"),
        "fields": write_fields,
        "diff_lines": w.get("diff_lines") or [],
        "pending_review": bool(w.get("written")),
        "app_usage": app_usage_result,
        "next": next_msg,
    }


def plan_inbox_archive(tokens: TokenStore, day: str, files: list[str]) -> dict[str, Any]:
    """= ``inbox-archive --date DAY --file ...``（dry-run）：移到 收件箱/已处理/DAY/。"""
    from ...config import INBOX_DIR
    from ...pipeline.inbox_archive import archive_inbox_files

    day = _check_date(day)
    if not files or len(files) > 50:
        raise QueryError(422, "invalid_param", "请给 1–50 个要归档的文件")
    paths = [_inbox_file(n) for n in files]
    inbox = os.path.realpath(INBOX_DIR)  # 与 _inbox_file 同一根，避免两处常量不同步
    res = archive_inbox_files(paths, day, inbox_dir=inbox, write=False)
    preview = {"date": day, "dest": os.path.relpath(res["dest_dir"], os.path.dirname(res["inbox_dir"])),
               "planned": [{"src": os.path.basename(x["src"]), "dest": os.path.basename(x["dest"])}
                           for x in res["planned"]],
               "skipped": [{"file": os.path.basename(x["path"]), "reason": x["reason"]}
                           for x in res["skipped"]]}
    args = " ".join(f"--file {quote_arg(p)}" for p in paths)
    return plan_out(tokens, "inbox_archive", {"date": day, "paths": paths, "inbox": inbox},
                    preview=preview,
                    cli=f"python -m review_tool inbox-archive --date {day} {args} --write")


@register("inbox_archive")
def _apply_inbox_archive(p: dict[str, Any]) -> dict[str, Any]:
    from ...pipeline.inbox_archive import archive_inbox_files

    res = archive_inbox_files(p["paths"], p["date"], inbox_dir=p["inbox"],
                              write=True)  # 移动后自校验 dest 在 / src 不在
    if not res["moved"] and p["paths"]:
        raise QueryError(409, "stale_plan", "收件箱文件在预览后已被移走或改动，请重新预览")
    return {"written": len(res["moved"]), "moved": [os.path.basename(x["dest"]) for x in res["moved"]],
            "skipped": [os.path.basename(x["path"]) for x in res["skipped"]]}

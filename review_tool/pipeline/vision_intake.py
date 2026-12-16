"""llm-vision：DeepSeek 读图 → 契约字段 → 写入当日 md 数据块。

输入：一张或多张图片 + 日期 → Vision → ``llm_contract`` 归一合并 → **只写**复盘 md
的 ```data``` 契约字段（缺字段留空合法）。⛔ 不直写库；人审后 ``ingest``。

多图合并策略（v1.56.0）：**逐张读图 → 后图非空覆盖先图**；同键不同值记
``conflicts``（strategy=later_wins）。部分图失败时合并已成功字段并记录
``failed_images``，只要至少一张成功即继续。

体脂：``体脂率`` 可选；图上无体脂 / 无设备时省略，⛔ 禁止臆造。

仅 ``DAILYLUMEN_LLM_MODE=deepseek``；``workbuddy`` 拒绝并提示宿主读图。
默认 dry-run；``--write`` 落盘；``--diff`` 预览数据块将变更行。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..config import WEEKDAY_CN
from ..core.llm_contract import (
    CONTRACT_DATA_FIELDS,
    DIET_FIELDS,
    OPTIONAL_CONTRACT_FIELDS,
    SLEEP_FIELDS,
    classify_contract_fields,
    merge_contract_field_dicts,
    merge_data_block_fields,
    parse_model_structured,
)
from ..core.llm_mode import LLM_MODE_DEEPSEEK, LLM_MODE_WORKBUDDY, normalize_llm_mode
from ..integrations.llm.stub import StubLLMProvider
from .deepseek import (
    Client,
    DeepSeekCredError,
    DeepSeekError,
    DeepSeekModeError,
    assistant_text,
    get_llm_mode,
    image_file_to_data_url,
)
from .keepstrong_sync import review_md_path
from .llm_runlog import write_llm_last_run
from .md_data_block import (
    data_block_diff_lines,
    extract_data_block_body,
    write_data_block_fields,
)
from .vision_preview import build_preview

USAGE = (
    "llm-vision --image PATH [--image PATH ...] --date YYYY-MM-DD "
    "[--kind auto|diet|sleep|screen|mi-sleep|screen-day|screen-apps] "
    "[--from-json PATH] [--show-payload] "
    "[--write] [--dry-run] [--diff] [--stdout] [--md PATH]"
)

_OPTIONAL_HINT = "、".join(sorted(OPTIONAL_CONTRACT_FIELDS))

VISION_KINDS = (
    "auto", "diet", "sleep", "screen",
    "mi-sleep", "screen-day", "screen-apps",
)

# 分类型只关注这些键，降低串字段（auto = 全量契约）
# 旧键 sleep/screen 保留；新键映射到扩展字段
KIND_FIELD_ALLOWLIST: dict[str, tuple[str, ...]] = {
    "auto": CONTRACT_DATA_FIELDS,
    "diet": DIET_FIELDS + ("体重_kg",),  # 薄荷偶带体重
    "sleep": SLEEP_FIELDS,
    "screen": ("手机屏幕_h",),
    "mi-sleep": SLEEP_FIELDS + (
        "起床时间", "深睡比例", "清醒次数", "睡眠效率_pct", "入睡偏差_min",
    ),
    "screen-day": ("手机屏幕_h",),
    "screen-apps": ("手机屏幕_h", "app_usage"),
}


def _vision_system_for(kind: str) -> str:
    keys = KIND_FIELD_ALLOWLIST.get(kind) or CONTRACT_DATA_FIELDS
    focus = {
        "diet": "本图是饮食类（薄荷/Boohee 等）：只抽热量与宏量/三餐；"
                "不要写睡眠或屏幕字段。",
        "sleep": "本图是睡眠类：只抽睡眠时长/质量/入睡；不要写饮食或屏幕。",
        "screen": "本图是屏幕使用时长类：只抽手机屏幕_h（XhYm→小数小时）；"
                  "不要写饮食或睡眠。",
        "auto": "常见图源：薄荷→饮食；睡眠 App→睡眠；屏幕时长→手机屏幕_h。",
    }.get(kind, "")
    return (
        "你是 DailyLumen 读图助手。从截图抽取客观数字，只输出一个 JSON object。"
        f"本任务 kind={kind}。{focus}"
        "键优先用下列中文契约名（没有的键省略，⛔ 不要估算凑数，"
        "⛔ 不要输出名单以外的字段）："
        + "、".join(keys)
        + "。也可用英文别名 diet_kcal / carbs_g / fat_g / protein_g / "
        "sleep_h / sleep_quality / bedtime / phone_h / weight_kg 等。"
        f"可选字段（{_OPTIONAL_HINT}）看不清或图上没有就省略；"
        "尤其「体脂率」：无体脂秤读数时**不要写、不要估算、不要编造**。"
        "看不清的字段不要写。不要其它说明文字；不要把推理过程当正文。"
    )


def _vision_user_one_for(kind: str) -> str:
    hint = {
        "diet": "这是饮食截图。只输出饮食相关 JSON 字段。",
        "sleep": "这是睡眠截图。只输出睡眠相关 JSON 字段。",
        "screen": "这是屏幕使用时长截图。只输出手机屏幕_h。",
        "auto": "复盘相关截图（饮食 / 睡眠 / 屏幕 / 体重等）。",
    }.get(kind, "复盘相关截图。")
    return (
        f"{hint} 抽出能辨认的数值，输出 JSON object；"
        "看不清的不要写、不要估算；无体脂读数不要输出体脂率。只输出 JSON。"
    )


VISION_SYSTEM = _vision_system_for("auto")
VISION_USER_ONE = _vision_user_one_for("auto")

VISION_USER_MULTI = (
    "下面有多张复盘相关截图（薄荷饮食 / 睡眠 / 屏幕 / 体重等）。"
    "合并所有能辨认的数值，输出**一个** JSON object；"
    "同一字段以最清晰可读的值为准；看不清的不要写、不要估算；"
    "无体脂读数则不要输出体脂率。只输出 JSON。"
)


def normalize_vision_kind(kind: str | None) -> str:
    k = (kind or "auto").strip().lower()
    if k not in VISION_KINDS:
        raise ValueError(
            f"--kind 应为 {' / '.join(VISION_KINDS)}，收到: {kind}"
        )
    return k


def image_content_hash(path: str) -> str:
    """图片内容 SHA-256（去重用）。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def dedupe_images_by_hash(paths: Sequence[str]) -> tuple[list[str], list[dict[str, str]]]:
    """按内容哈希去重，保留首次出现；返回 (保留列表, 跳过记录)。"""
    seen: dict[str, str] = {}
    kept: list[str] = []
    skipped: list[dict[str, str]] = []
    for p in paths:
        digest = image_content_hash(p)
        if digest in seen:
            skipped.append({"path": p, "duplicate_of": seen[digest], "hash": digest})
            continue
        seen[digest] = p
        kept.append(p)
    return kept, skipped


def infer_preview_kind(kind: str, fields: Mapping[str, Any]) -> str:
    """auto 时按字段启发式选预览模板；显式 kind 原样返回。

    mi-sleep 模板必填 bedtime：仅有 ``睡眠时长_h`` 时不选它，避免 legacy
    auto 多图合并（饮食+睡眠时长）被 reject 闸门误伤。
    """
    if kind != "auto":
        return kind
    keys = set(fields)
    has_sleep = bool(keys & {"睡眠时长_h", "sleep_h"})
    has_bedtime = bool(keys & {"入睡时间", "bedtime"})
    has_phone = bool(keys & {"手机屏幕_h", "phone_h"})
    has_apps = bool(keys & {"app_usage"})
    has_diet = bool(keys & {"饮食热量_kcal", "diet_kcal", "碳水_g", "carbs_g"})
    if has_sleep and has_bedtime:
        return "mi-sleep"
    if has_apps:
        return "screen-apps"
    if has_phone and not has_diet:
        return "screen-day"
    if has_diet:
        return "diet"
    if has_phone:
        return "screen-day"
    return "diet"


def filter_fields_for_kind(
    fields: dict[str, Any], kind: str
) -> dict[str, Any]:
    """按 kind 白名单裁剪，减少串字段落盘。"""
    k = normalize_vision_kind(kind)
    if k == "auto":
        return fields
    allow = set(KIND_FIELD_ALLOWLIST[k]) | {"_unknown"}
    return {key: val for key, val in fields.items() if key in allow}


def _normalize_images(image_path: str | Sequence[str]) -> list[str]:
    if isinstance(image_path, str):
        paths = [image_path]
    else:
        paths = [str(p) for p in image_path]
    if not paths:
        raise ValueError("至少提供一张 --image")
    return paths


def _vision_one(
    c: Client,
    data_url: str,
    *,
    system: str = VISION_SYSTEM,
    user: str = VISION_USER_ONE,
    kind: str = "auto",
) -> tuple[dict[str, Any], str]:
    """单图 Vision → (归一字段, raw text)。"""
    resp = c.vision_completions(
        user,
        data_url,
        system=system,
        temperature=0,
        max_tokens=768,
        detail="high",
    )
    text = assistant_text(resp)
    if not (text or "").strip():
        raise ValueError("空文本，无法解析结构化 JSON")
    fields, _ = parse_model_structured(text)
    fields = filter_fields_for_kind(fields, kind)
    return fields, text


def extract_fields_from_images(
    data_urls: list[str],
    image_paths: list[str],
    *,
    client: Client,
    kind: str = "auto",
) -> dict[str, Any]:
    """多图读字段：逐张调用 → 后图覆盖合并；记录冲突与失败。

    返回 dict 含::

        fields, classification, raw_text, conflicts, failed_images,
        ok_images, merge_strategy, kind
    """
    assert len(data_urls) == len(image_paths)
    kind = normalize_vision_kind(kind)
    system = _vision_system_for(kind)
    user_one = _vision_user_one_for(kind)
    conflicts: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    parts: list[dict[str, Any]] = []
    last_text = ""
    ok_paths: list[str] = []

    if len(data_urls) == 1:
        fields, text = _vision_one(
            client, data_urls[0], system=system, user=user_one, kind=kind,
        )
        return {
            "fields": fields,
            "classification": classify_contract_fields(fields),
            "raw_text": text,
            "conflicts": [],
            "failed_images": [],
            "ok_images": list(image_paths),
            "merge_strategy": "single",
            "kind": kind,
        }

    # 多图：逐张（可追踪后图覆盖冲突）；部分失败可恢复
    for url, path in zip(data_urls, image_paths, strict=False):
        try:
            f, last_text = _vision_one(
                client, url, system=system, user=user_one, kind=kind,
            )
            parts.append(f)
            ok_paths.append(path)
        except (DeepSeekError, ValueError, OSError) as e:
            failed.append({
                "path": path,
                "error": f"{type(e).__name__}: {str(e)[:160]}",
            })

    if not parts:
        detail = "; ".join(f"{x['path']}: {x['error']}" for x in failed[:3])
        raise DeepSeekError(
            f"全部 {len(image_paths)} 张图读图失败"
            + (f"（{detail}）" if detail else "")
        )

    fields = merge_contract_field_dicts(*parts, conflicts=conflicts)
    fields = filter_fields_for_kind(fields, kind)
    return {
        "fields": fields,
        "classification": classify_contract_fields(fields),
        "raw_text": last_text,
        "conflicts": conflicts,
        "failed_images": failed,
        "ok_images": ok_paths,
        "merge_strategy": "later_wins",
        "kind": kind,
    }


def _preview_md_diff(path: str, clean: dict[str, Any], result: dict[str, Any]) -> None:
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        original = f.read()
    result["before_block"] = extract_data_block_body(original)
    preview = merge_data_block_fields(original, clean)
    result["after_block"] = extract_data_block_body(preview)
    result["diff_lines"] = data_block_diff_lines(result["before_block"], result["after_block"])
    result["changed"] = preview.replace("\r\n", "\n") != original.replace("\r\n", "\n")


def _log_vision_run(
    *, skip: bool, log_path: str | None, mode: str, day: str,
    image_count: int, ok: bool, kind: str = "auto", **extra: Any,
) -> None:
    if skip:
        return
    from ..core.llm_contract import contract_meta

    meta = contract_meta(f"vision_{kind}")
    try:
        write_llm_last_run(
            {
                "command": "llm-vision", "mode": mode, "ok": ok, "day": day,
                "image_count": image_count, **meta, **extra,
            },
            path=log_path,
        )
    except OSError:
        pass


def run_vision_intake(
    image_path: str | Sequence[str],
    day: str,
    *,
    md_path: str | None = None,
    write: bool = False,
    client: Client | None = None,
    mode: str | None = None,
    image_loader: Callable[[str], str] | None = None,
    log_path: str | None = None,
    skip_runlog: bool = False,
    kind: str = "auto",
    from_json: str | Mapping[str, Any] | None = None,
    show_payload: bool = False,
    require_validation: bool = True,
) -> dict[str, Any]:
    """图片（可多张）→ Vision → 契约字段合并 → 可选写入 md 数据块。

    ``from_json``：workbuddy / 宿主提交的结构化 JSON（路径或 dict），走同一套
    预览校验；``require_validation`` 为真时 ``reject`` 级结果禁止 ``write``。
    """
    m = normalize_llm_mode(mode) if mode is not None else get_llm_mode()
    images = _normalize_images(image_path) if image_path else []
    kind = normalize_vision_kind(kind)
    log_kw: dict[str, Any] = {
        "skip": skip_runlog, "log_path": log_path, "mode": m,
        "day": day, "image_count": len(images),
    }

    # --from-json：不强制 deepseek，走 preview 校验
    structured: dict[str, Any] | None = None
    if from_json is not None:
        if isinstance(from_json, Mapping):
            structured = dict(from_json)
        else:
            with open(str(from_json), encoding="utf-8") as f:
                structured = json.load(f)
            if not isinstance(structured, dict):
                raise ValueError("--from-json 须为 JSON object")

    skipped_dupes: list[dict[str, str]] = []
    if images:
        images, skipped_dupes = dedupe_images_by_hash(images)
        log_kw["image_count"] = len(images)

    if structured is not None:
        preview_kind = infer_preview_kind(kind, structured)
        preview = build_preview(
            StubLLMProvider(structured=structured),
            [],
            day=day,
            kind=preview_kind,
            structured=structured,
        )
        if show_payload:
            preview["payload_preview"] = structured
        if write and require_validation and not preview.get("can_confirm", False):
            raise ValueError(
                f"校验为 {preview.get('level')}，拒绝写入（reject 闸门）"
            )
        write_fields = {
            k: v for k, v in structured.items()
            if k in CONTRACT_DATA_FIELDS and v not in (None, "")
        }
        path = md_path or review_md_path(day)
        try:
            wd = "星期" + WEEKDAY_CN[datetime.date.fromisoformat(day).weekday()]
        except ValueError:
            wd = ""
        classification = classify_contract_fields(write_fields)
        result = {
            "day": day, "weekday": wd, "mode": m, "kind": kind,
            "images": list(images), "image": images[0] if images else "",
            "md_path": path, "fields": write_fields, "classification": classification,
            "raw_text": "", "conflicts": preview.get("conflicts") or [],
            "failed_images": [], "ok_images": [], "merge_strategy": "from_json",
            "written": False, "changed": False, "before_block": "",
            "after_block": "", "diff_lines": [],
            "preview": preview, "skipped_duplicates": skipped_dupes,
            "validation_level": preview.get("level"),
        }
        _preview_md_diff(path, write_fields, result)
        if write:
            if not os.path.isfile(path):
                raise FileNotFoundError(f"找不到复盘 md：{path}")
            w = write_data_block_fields(path, write_fields)
            result["changed"] = w["changed"]
            if w["written"]:
                result.update({
                    "written": True, "pending_review": True,
                    "before_block": w["before_block"],
                    "after_block": w["after_block"],
                    "diff_lines": w["diff_lines"],
                })
        _log_vision_run(
            **log_kw, ok=True, written=bool(result["written"]),
            changed=bool(result["changed"]),
            filled_fields=classification.get("filled", [])[:20],
            missing_fields=classification.get("missing", [])[:20],
            provider="workbuddy" if m == LLM_MODE_WORKBUDDY else "stub",
            model="from-json",
        )
        return result

    if m != LLM_MODE_DEEPSEEK:
        _log_vision_run(**log_kw, ok=False, error_kind="mode", error_summary=f"mode={m} 禁止调 DeepSeek")
        raise DeepSeekModeError(
            f"当前 DAILYLUMEN_LLM_MODE={m!r}，llm-vision 仅在 {LLM_MODE_DEEPSEEK!r} 模式下调用读图 API。"
            f"\nworkbuddy 模式请由宿主按 skill `daily-review-intake` §3.5–3.6 读图后手写/代写 md 数据块，再 ingest。"
            f"或使用 --from-json 提交结构化 JSON；"
            f"或设 DAILYLUMEN_LLM_MODE={LLM_MODE_DEEPSEEK}）；{LLM_MODE_WORKBUDDY!r}=宿主代劳，仓库不调外部模型。"
        )
    for p in images:
        if not os.path.isfile(p):
            _log_vision_run(**log_kw, ok=False, error_kind="file", error_summary=f"找不到图片: {p}")
            raise FileNotFoundError(f"找不到图片: {p}")

    loader = image_loader or image_file_to_data_url
    data_urls = [loader(p) for p in images]
    if show_payload:
        # 仅展示将发送的元信息，不含 data URL 原文
        print(json.dumps({
            "provider": "deepseek",
            "kind": kind,
            "image_count": len(images),
            "image_hashes": [image_content_hash(p) for p in images],
        }, ensure_ascii=False, indent=2))
    c = client or Client(mode=m)
    # 旧 kind 白名单裁剪仍用 sleep/screen；新 kind 映射到最近旧键做 extract
    extract_kind = {
        "mi-sleep": "sleep",
        "screen-day": "screen",
        "screen-apps": "screen",
    }.get(kind, kind)
    try:
        extracted = extract_fields_from_images(data_urls, images, client=c, kind=extract_kind)
    except (DeepSeekCredError, DeepSeekModeError, DeepSeekError) as e:
        _log_vision_run(**log_kw, ok=False, error_kind=type(e).__name__, error_summary=str(e)[:200])
        raise
    except ValueError as e:
        _log_vision_run(**log_kw, ok=False, error_kind="parse", error_summary=str(e)[:200])
        raise

    clean = {k: v for k, v in extracted["fields"].items() if k != "_unknown"}
    if "体脂率" in clean and clean["体脂率"] in (None, ""):
        del clean["体脂率"]

    # 校验闸门：用 preview 对结构化结果再验一次
    preview_kind = infer_preview_kind(kind, clean)
    preview = build_preview(
        StubLLMProvider(structured=clean),
        [],
        day=day,
        kind=preview_kind,
        structured=clean,
    )
    if write and require_validation and not preview.get("can_confirm", False):
        raise ValueError(
            f"校验为 {preview.get('level')}，拒绝写入（reject 闸门）: "
            + "; ".join(f["message"] for f in preview.get("findings") or [])
        )

    path = md_path or review_md_path(day)
    try:
        wd = "星期" + WEEKDAY_CN[datetime.date.fromisoformat(day).weekday()]
    except ValueError:
        wd = ""
    classification = extracted["classification"]
    conflicts, failed_images = extracted["conflicts"], extracted["failed_images"]
    result = {
        "day": day, "weekday": wd, "mode": m, "kind": kind,
        "images": list(images), "image": images[0], "md_path": path,
        "fields": clean, "classification": classification, "raw_text": extracted["raw_text"],
        "conflicts": conflicts, "failed_images": failed_images,
        "ok_images": extracted.get("ok_images") or [], "merge_strategy": extracted.get("merge_strategy"),
        "written": False, "changed": False, "before_block": "", "after_block": "", "diff_lines": [],
        "preview": preview, "skipped_duplicates": skipped_dupes,
        "validation_level": preview.get("level"),
    }
    _preview_md_diff(path, clean, result)

    if write:
        if not os.path.isfile(path):
            _log_vision_run(**log_kw, ok=False, error_kind="file", error_summary=f"找不到复盘 md：{path}")
            raise FileNotFoundError(f"找不到复盘 md：{path}")
        # app_usage 不进 md 合同字段；仅 phone_h 等可写数据块
        md_fields = {k: v for k, v in clean.items() if k != "app_usage"}
        w = write_data_block_fields(path, md_fields)
        result["changed"] = w["changed"]
        if w["written"]:
            result.update({"written": True, "pending_review": True, "before_block": w["before_block"],
                           "after_block": w["after_block"], "diff_lines": w["diff_lines"]})
        # P5.1：screen-apps 确认后写 app_usage（partial 不覆盖完整，由 repo 守卫）
        app_rows = list(preview.get("app_rows") or [])
        if preview_kind == "screen-apps" and app_rows:
            from ..config import DB_PATH
            from ..core.app_category import categorize
            from ..storage.app_usage_repo import replace_app_usage
            from ..storage.db import init_db
            from .app_categories import load_app_category_mapping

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
            conn = init_db(DB_PATH)
            try:
                result["app_usage"] = replace_app_usage(conn, day, rows, "screenshot")
                conn.commit()
            finally:
                conn.close()
    _log_vision_run(
        **log_kw, ok=True, written=bool(result["written"]), changed=bool(result["changed"]),
        filled_fields=classification["filled"], missing_fields=classification["missing"][:20],
        optional_missing=classification.get("optional_missing", [])[:10],
        conflict_count=len(conflicts), failed_image_count=len(failed_images),
        provider="deepseek", model=getattr(c, "model", ""),
    )
    return result


def _take_arg(argv: list[str], i: int, flag: str, err: str) -> tuple[str, int]:
    if argv[i].startswith(flag + "="):
        return argv[i].split("=", 1)[1], i
    if i + 1 >= len(argv):
        raise ValueError(err)
    return argv[i + 1], i + 1


def _parse(argv: list[str]) -> dict[str, Any]:
    images: list[str] = []
    day: str | None = None
    write = dry_run = to_stdout = show_diff = show_payload = False
    md_path: str | None = None
    from_json: str | None = None
    kind = "auto"
    i = 0
    while i < len(argv):
        a = argv[i]
        flag = a.split("=", 1)[0]
        if flag == "--image":
            val, i = _take_arg(argv, i, "--image", "--image 需要跟路径")
            images.append(val)
        elif flag == "--date":
            day, i = _take_arg(argv, i, "--date", "--date 需要跟日期")
        elif flag == "--kind":
            kind, i = _take_arg(
                argv, i, "--kind",
                "--kind 需要跟 auto|diet|sleep|screen|mi-sleep|screen-day|screen-apps",
            )
        elif flag == "--md":
            md_path, i = _take_arg(argv, i, "--md", "--md 需要跟路径")
        elif flag == "--from-json":
            from_json, i = _take_arg(argv, i, "--from-json", "--from-json 需要跟路径")
        elif a == "--write":
            write = True
        elif a == "--dry-run":
            dry_run = True
        elif a == "--diff":
            show_diff = True
        elif a == "--stdout":
            to_stdout = True
        elif a == "--show-payload":
            show_payload = True
        elif a in ("-h", "--help"):
            raise SystemExit(USAGE)
        else:
            raise ValueError(f"未知参数: {a}\n{USAGE}")
        i += 1
    if day is None:
        raise ValueError(f"必须提供 --date\n{USAGE}")
    if not images and not from_json:
        raise ValueError(f"必须提供 --image 或 --from-json\n{USAGE}")
    if write and dry_run:
        raise ValueError("--write 与 --dry-run 互斥")
    try:
        datetime.date.fromisoformat(day)
    except ValueError as e:
        raise ValueError(f"日期格式应为 YYYY-MM-DD，收到: {day}") from e
    # 默认 dry-run（与历史行为一致）：未显式 --write 时 dry_run=True
    if dry_run or not write:
        write_flag, dry_flag = False, True
    else:
        write_flag, dry_flag = True, False
    return {
        "images": images,
        "day": day,
        "write": write_flag,
        "dry_run": dry_flag,
        "stdout": to_stdout or dry_flag,
        "diff": show_diff or dry_flag or write_flag,
        "md_path": md_path,
        "kind": normalize_vision_kind(kind),
        "from_json": from_json,
        "show_payload": show_payload,
    }


def _print_vision_output(result: dict[str, Any], opts: dict[str, Any]) -> None:
    filled = result["classification"]["filled"]
    missing = result["classification"]["missing"]
    opt_miss = result["classification"].get("optional_missing") or []
    n_img = len(result.get("images") or [result.get("image")])
    conflicts, failed = result.get("conflicts") or [], result.get("failed_images") or []
    if opts["stdout"]:
        print(json.dumps(result["fields"], ensure_ascii=False, indent=2))
        print(f"# images={n_img} filled={len(filled)} missing={len(missing)} optional_missing={len(opt_miss)} conflicts={len(conflicts)} failed={len(failed)}")
    if conflicts:
        print("--- 多图字段冲突（后图覆盖）---")
        for c in conflicts:
            print(f"  {c['key']}: {c['was']} → {c['now']} ({c['strategy']})")
    if failed:
        print("--- 读图失败文件（已跳过，其余已合并）---")
        for f in failed:
            print(f"  {f['path']}: {f['error']}")
    if opts.get("diff"):
        if result.get("diff_lines"):
            print("--- 数据块将写入差异 ---")
            for ln in result["diff_lines"]:
                print(ln)
        else:
            print("--- 数据块无明显契约字段变更 ---")
    if opts["dry_run"]:
        print(f"[dry-run] 未写盘；目标 md: {result['md_path']}；{n_img} 张图；已识别 {len(filled)} 项")
        if filled:
            print("  将写入: " + ", ".join(filled))
        if "体脂率" in opt_miss:
            print("  体脂率：未识别（可选；无设备/无读数时跳过，勿伪造）")
        print("确认后加 --write；写盘会戳 pending 标记，ingest 默认跳过至人审去掉标记。")
    elif result["written"]:
        print(f"已写入数据块字段 ({len(filled)}): {result['md_path']}")
        print("已戳 <!-- dailylumen:llm-pending-review -->；人审去掉标记后再 ingest（本命令不写库）。")
    else:
        print(f"无新字段可写或内容未变: {result['md_path']}")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {USAGE}")
        print("DeepSeek Vision：截图（可多张）→ 契约字段合并 → 写当日 md 数据块；默认 dry-run。")
        print("多图：后图非空覆盖先图；冲突记入结果 conflicts；部分失败可合并成功图。")
        print("--kind auto|diet|sleep|screen|mi-sleep|screen-day|screen-apps：分模板读图（默认 auto）。")
        print("--from-json PATH：宿主结构化 JSON 走同一校验；--write 前 reject 闸门拒绝入库。")
        print("体脂率可选：无读数勿编造。仅 mode=deepseek；workbuddy 走宿主读图。⛔ 不直写库。")
        print("--write 前默认展示数据块 diff；可显式 --diff。")
        return 0
    try:
        opts = _parse(argv)
    except ValueError as e:
        print(f"参数错误: {e}", file=sys.stderr)
        print(f"用法: python -m review_tool {USAGE}", file=sys.stderr)
        return 2
    try:
        result = run_vision_intake(
            opts["images"], opts["day"], md_path=opts["md_path"],
            write=opts["write"], kind=opts["kind"],
            from_json=opts.get("from_json"),
            show_payload=bool(opts.get("show_payload")),
        )
    except (DeepSeekModeError, DeepSeekCredError) as e:
        print(str(e), file=sys.stderr)
        return 2
    except DeepSeekError as e:
        print(f"DeepSeek 调用失败: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"契约解析失败: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"写盘失败: {e}", file=sys.stderr)
        return 1
    _print_vision_output(result, opts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

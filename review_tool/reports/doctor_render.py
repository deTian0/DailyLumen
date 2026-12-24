"""体检结果渲染（CLI 文本 + Web 结构化卡片；从 reports/doctor.py 拆出，T11）。"""
from __future__ import annotations

import sys

from ..config import FUSE_RULES, get_llm_mode
from ..core.body import WEEK_SPIKE_KG

_MARK_UNICODE = {
    "ok": "✓",
    "warn": "⚠️",
    "crit": "✗",
    "up": "▲",
    "down": "▼",
}
_MARK_ASCII = {
    "ok": "[OK]",
    "warn": "[!]",
    "crit": "[x]",
    "up": "^",
    "down": "v",
}


def _encoding_supports(encoding: str | None, sample: str) -> bool:
    """``encoding`` 能否安全 encode ``sample``（None / 未知视为不安全）。"""
    if not encoding:
        return False
    try:
        sample.encode(encoding)
        return True
    except (LookupError, UnicodeEncodeError):
        return False


def marks_for_encoding(encoding: str | None = None) -> dict[str, str]:
    """按编码选择 OK/警告等标记；默认读 ``sys.stdout.encoding``。"""
    enc = encoding if encoding is not None else getattr(sys.stdout, "encoding", None)
    # 任一必需符号不可编码 → 整套降级（避免混用半套 Unicode）
    if all(_encoding_supports(enc, ch) for ch in _MARK_UNICODE.values()):
        return dict(_MARK_UNICODE)
    return dict(_MARK_ASCII)


def render(result: dict, *, encoding: str | None = None) -> str:
    """把体检结果渲染成可读文本。

    ``encoding``：控台编码；默认读 ``sys.stdout.encoding``。若无法安全输出
    ✓ / ⚠️ 等符号，整套降级为 ``[OK]`` / ``[!]`` / ``[x]``（Windows GBK 控台）。
    """
    m = marks_for_encoding(encoding)
    ok, warn, crit, up, down = m["ok"], m["warn"], m["crit"], m["up"], m["down"]
    L: list[str] = []

    L.append("=" * 52)
    L.append("DailyLumen 体检报告")
    L.append("=" * 52)

    L.append("")
    L.append("[第三方集成]")
    try:
        from ..config import INTEGRATIONS
        from ..integrations.flags import is_enabled as _integ_on
        from ..integrations.last_error import (
            default_last_error_path,
            read_last_error,
        )
        any_on = False
        for name in ("clickup", "keepstrong", "deepseek", "weread"):
            on = _integ_on(name) if name in INTEGRATIONS else True
            any_on = any_on or on
            mark = ok if on else warn
            L.append(f"  {mark} {name}: {'开' if on else '关'}"
                     + ("" if on else "（CLI 不发网；见 INTEGRATION_*_ENABLED；"
                                     "关断时勿把缺素材当库病）"))
        last_err = read_last_error()
        err_path = default_last_error_path()
        if last_err and last_err.get("ok") is False:
            integ = last_err.get("integration") or "?"
            # 该集成已关：只提示开关态，不把 last-error 当「缺数据」假阳性
            integ_on = _integ_on(integ) if integ in INTEGRATIONS else True
            if integ_on:
                L.append(
                    f"  {warn} 最近失败 : {integ} · "
                    f"{last_err.get('command') or ''} · "
                    f"{last_err.get('error_kind') or '?'}"
                    + (
                        f" · HTTP {last_err.get('http_code')}"
                        if last_err.get("http_code") is not None
                        else ""
                    )
                )
                if last_err.get("error_summary"):
                    L.append(f"  失败摘要   : {last_err.get('error_summary')}")
                if last_err.get("hint"):
                    L.append(f"  → {last_err.get('hint')}")
            else:
                L.append(
                    f"  {ok} 最近失败指针已忽略（{integ} 已关；"
                    f"见 {err_path}）"
                )
        elif any_on:
            L.append(f"  最近失败   : （无 {err_path}）")
    except Exception as e:  # 兜底：体检自身不因开关段失败
        L.append(f"  {warn} 集成开关读取失败: {type(e).__name__}")

    L.append("")
    L.append("[LLM 模式]")
    from .doctor import llm_observability

    llm = result.get("llm") or llm_observability()
    _llm = llm.get("mode") or get_llm_mode()
    L.append(
        f"  当前 mode : {_llm}"
        "（互斥；workbuddy=宿主代劳 / deepseek=仓库调 API）"
    )
    if _llm == "deepseek":
        L.append(
            f"  DEEPSEEK_API_KEY : {llm.get('key_hint', '未配置')}"
            "（仅显示是否已配置，永不打印密钥）"
        )
        L.append(
            "  deepseek CLI : llm-day（多图+可选 --review）或 llm-vision / llm-review；"
            "支持 --diff；默认 dry-run；体脂率可选勿伪造；"
            "写盘带草稿/pending 标记，ingest 默认跳过至人审"
        )
    else:
        L.append(
            "  workbuddy   : 读图 / 写评价走宿主 + daily-review-intake / "
            "llm-host-contract；勿调 llm-review / llm-vision"
        )
        L.append("  说明       : 无 WorkBuddy HTTP API；勿在仓库内调宿主 SDK")
    last = llm.get("last_run")
    if last:
        ok_mark = ok if last.get("ok") else warn
        L.append(
            f"  最近运行   : {ok_mark} {last.get('command')} · "
            f"day={last.get('day')} · ok={last.get('ok')} · "
            f"{last.get('ts', '')}"
        )
        if last.get("ok") is False and last.get("error_summary"):
            L.append(f"  失败摘要   : {last.get('error_kind')}: "
                     f"{last.get('error_summary')}")
        miss = last.get("missing_fields") or []
        if miss:
            L.append("  契约缺字段 : " + ", ".join(miss[:10])
                     + ("…" if len(miss) > 10 else "")
                     + "（留空合法，勿估算）")
    else:
        L.append(f"  最近运行   : （无 {llm.get('last_run_path', 'local/llm_last_run.json')}）")
    for tip in llm.get("advice") or []:
        L.append(f"  → {tip}")
    L.append(
        "  草稿/定稿 : 「七、AI」含「草稿 / 待人审」或文件头 "
        "<!-- dailylumen:llm-pending-review --> 时，"
        "ingest 默认跳过；人审后 "
        "python -m review_tool llm-finalize <日> --write。"
        "收件箱归档：llm-day --archive-inbox 或 inbox-archive。"
        "可选目录 local/每日复盘/草稿箱/（永不扫描）"
    )

    L.append("")
    L.append("[数据库]")
    v_ok = result["schema_version"] == result["schema_expected"]
    if v_ok:
        L.append(f"  schema 版本 : {result['schema_version']} {ok}")
    else:
        L.append(f"  schema 版本 : {result['schema_version']}"
                 f" {warn} 期望 {result['schema_expected']}")
    L.append(f"  完整性检查  : {result['integrity']}")
    L.append(f"  复盘记录    : {result['rows']} 条")
    L.append(f"  打卡记录    : {result['tracks']} 条")

    L.append("")
    L.append("[新鲜度]")
    stale = result["stale_days"]
    if stale is None:
        L.append(f"  {warn} 库中没有任何记录")
    else:
        flag = ok if stale <= 1 else f"{warn} 已有 {stale} 天未补录"
        L.append(f"  最新复盘    : {result['latest_date']}（距今 {stale} 天）{flag}")
        # 新鲜度是**建议性**的：CI 里历史库必然「过期」，但数据本身没问题，
        # 故不让它影响结论/退出码（与 is_healthy 保持一致）。

    L.append("")
    L.append("[历史断更]")
    gaps = result.get("history_gaps") or []
    if gaps:
        total_missing = sum(g["missing"] for g in gaps)
        L.append(f"  {warn} 共 {len(gaps)} 处断更 / 共缺 {total_missing} 天"
                 "（建议性，不影响数据健康）:")
        for g in gaps:
            L.append(f"    - {g['prev']} → {g['next']}（缺 {g['missing']} 天）")
    else:
        L.append(f"  {ok} 相邻入库日连续，无历史空洞")

    L.append("")
    L.append("[文件 <-> 数据库对账]")
    if result["not_ingested"]:
        L.append(f"  {warn} 有 md 但未入库 ({len(result['not_ingested'])} 天): "
                 + ", ".join(result["not_ingested"][:8]))
        L.append("     → 运行 python -m review_tool ingest")
    if result["orphan_in_db"]:
        L.append(f"  {warn} 库中有记录但找不到源文件 ({len(result['orphan_in_db'])} 天): "
                 + ", ".join(result["orphan_in_db"][:8]))
    if not result["not_ingested"] and not result["orphan_in_db"]:
        L.append(f"  {ok} md 与数据库日期集合完全一致")

    if result["archive_only"]:
        L.append("")
        L.append("[旧格式归档]")
        L.append(f"  {len(result['archive_only'])} 天的数据源只在「历史源复盘」（语雀原始格式）: "
                 + ", ".join(result["archive_only"][:8]))
        L.append("     → 建议升级为标准格式：")
        L.append("       python -m review_tool import-history --src local/每日复盘/历史源复盘")

    L.append("")
    L.append("[数据完整度]")
    pct = result["completeness"] * 100
    L.append(f"  核心字段完整度: {pct:.1f}%")
    if result["missing_fields"]:
        L.append("  缺失 TOP（字段×天数）:")
        for col, n in result["missing_fields"][:8]:
            L.append(f"    - {col:16s} {n} 天")
    else:
        L.append(f"  {ok} 无缺失")

    dc = result.get("data_completeness") or {}
    if dc:
        L.append("")
        L.append("[近14天客观指标来源]")
        L.append(f"  窗口 {dc.get('start')} → {dc.get('end')}")
        for metric in dc.get("metrics") or []:
            miss = metric.get("missing_days") or []
            if miss:
                sample = ", ".join(miss[:5]) + ("…" if len(miss) > 5 else "")
                L.append(
                    f"  {warn} {metric.get('label', metric.get('field'))}: "
                    f"缺 {len(miss)} 日（{sample}）"
                )
            else:
                L.append(f"  {ok} {metric.get('label', metric.get('field'))}: 窗口内均有")
        L.append("     → 补录：读图 / 文件导入（Web 复盘 · 上下文）")

    L.append("")
    L.append("[打卡归一化]")
    if result["unnormalized_tracks"]:
        L.append(f"  {warn} 有 {len(result['unnormalized_tracks'])} 类未收敛到规范项:")
        for key, n in result["unnormalized_tracks"][:8]:
            L.append(f"    - {key} × {n}")
        L.append("     → 在 config.PERSONAL_ITEMS 中补 alias 后重跑 ingest")
    else:
        L.append(f"  {ok} 全部打卡已归一化到规范项")

    L.append("")
    L.append("[运动时长来源]")
    es = result["exercise_sources"]
    L.append(f"  填报 {es['recorded']} 天｜描述折算 {es['derived']} 天"
             f"｜训练日未记录按 0 计 {es.get('zero', 0)} 天｜未记录 {es['missing']} 天")
    if es.get("zero"):
        L.append("     · 训练日未记录按 0 计（v1.3.2 口径）：没填即没练，计入未达标")
    if es["derived"]:
        L.append("     · 折算规则见 config.BODYWEIGHT_MOVES：「三件事」里提到动作即自动计入")
        L.append("     · 想自己控制某天：在数据块填 `运动时长_min`（字段优先，不叠加）")

    L.append("")
    L.append("[训练日口径]")
    notes = result["training_day_drift"]
    missing = [(d, w) for d, w in notes if w == "缺失"]
    differ = [(d, w) for d, w in notes if w != "缺失"]
    if missing:
        L.append(f"  提示: {len(missing)} 天 training_day 缺失:")
        for d, why in missing[:8]:
            L.append(f"    - {d}: {why}")
    if differ:
        L.append(
            f"  提示: {len(differ)} 天与离线兜底不同（非故障）:"
        )
        for d, why in differ[:8]:
            L.append(f"    - {d}: {why}")
    if not missing and not differ:
        L.append(f"  {ok} training_day 均已填写，且与离线兜底一致")

    L.append("")
    L.append("[分数一致性]")
    drift = result.get("score_drift") or []
    if drift:
        L.append(f"  {warn} {len(drift)} 处库值与「按字段重算」不符"
                 "（手填覆盖 / 规则变更后未重算）:")
        for it in drift[:8]:
            L.append(f"    - {it['date']} {it['dim']}: "
                     f"库 {it['stored']} → 重算 {it['recomputed']}")
        if len(drift) > 8:
            L.append(f"    … 其余 {len(drift) - 8} 处省略")
        L.append("     → 以字段为准时一键收口：")
        L.append("       python -m review_tool finalize --apply")
        L.append("       （或指定日：python -m review_tool finalize --date D --apply）")
    else:
        L.append(f"  {ok} 库中四维 / 系统分与字段重算完全一致")

    L.append("")
    L.append("[打卡对账]")
    stale = result.get("stale_tracks") or []
    if stale:
        by_key: dict[str, int] = {}
        for it in stale:
            by_key[it["track_key"]] = by_key.get(it["track_key"], 0) + 1
        detail = "、".join(f"{k}×{n}" for k, n in
                           sorted(by_key.items(), key=lambda x: -x[1])[:6])
        L.append(f"  {warn} {len(stale)} 条打卡在源 md 中找不到对应文本（陈旧/重复）: {detail}")
        L.append("     · 会让同一剂量被重复计入依从率")
        L.append("     → 以源 md 为准清理: python -m review_tool ingest --prune-tracks")
    else:
        L.append(f"  {ok} 每条打卡都能在源 md 找到对应勾选")

    L.append("")
    L.append("[打卡依从率]")
    cliff = result.get("track_adherence_cliff")
    if not cliff:
        L.append(f"  {ok} 近周与基线窗口尚无足够打卡行，跳过骤降检测")
    elif cliff["triggered"]:
        L.append(
            f"  {warn} 近 {cliff['recent_days']} 日完成率 "
            f"{cliff['recent_rate'] * 100:.1f}% "
            f"（{cliff['recent_done']}/{cliff['recent_n']}）"
            f"相对此前 {cliff['baseline_days']} 日 "
            f"{cliff['baseline_rate'] * 100:.1f}% "
            f"（{cliff['baseline_done']}/{cliff['baseline_n']}）"
            f"骤降 {cliff['delta'] * 100:.1f}pp"
            f"（阈值 ≥{cliff['drop'] * 100:.0f}pp；建议性，不影响数据健康）"
        )
        L.append(
            f"     · 窗口: {cliff['recent_start']}..{cliff['recent_end']}"
            f" vs {cliff['baseline_start']}..{cliff['baseline_end']}"
        )
        L.append("     · 打卡权威在源 md「一、日常打卡」；未勾选勿批量改历史")
    else:
        L.append(
            f"  {ok} 近 {cliff['recent_days']} 日完成率 "
            f"{cliff['recent_rate'] * 100:.1f}% "
            f"相对基线 {cliff['baseline_rate'] * 100:.1f}% "
            f"（降幅 {cliff['delta'] * 100:.1f}pp，未达阈值）"
        )

    L.append("")
    L.append("[承诺覆盖]")
    pc = result.get("promise_coverage") or {}
    declined_days = pc.get("declined_days") or 0
    if not pc.get("reviewed"):
        L.append(f"  {ok} 近 {pc.get('days', 30)} 天没有入库复盘，跳过")
    elif not pc.get("with_promises") and not declined_days:
        L.append(
            f"  {warn} 近 {pc['days']} 天有 {pc['reviewed']} 天复盘，"
            "但一条改进点 / 明日 Top 3 都没写（建议性，不影响数据健康）"
        )
        L.append("     · 想让它可核对，写成 `脂肪≤70g`、`23:30 前`、`60min` 这种形式")
        L.append("     · 今天确实不想设？写 `- 今天不设` —— 那是决定，不是欠账")
    else:
        line = (
            f"  {ok} 近 {pc['days']} 天有 {pc['reviewed']} 天复盘，"
            f"{pc['with_promises']} 天写了承诺"
            f"（改进点 {pc['improvement']} / 明日 Top 3 {pc['plan']}）"
        )
        if declined_days:
            line += f" · {declined_days} 天明写「今天不设」"
        L.append(line)
        if declined_days and declined_days == pc["reviewed"] - pc.get("missing", 0):
            L.append(
                f"     · {warn} 这段时间**每天都是「今天不设」** —— "
                "这个仪式对当前生活没有抓手，比留白更值得看一眼"
            )
        if pc.get("missing"):
            L.append(
                f"     · 另 {pc['missing']} 天**空着**（写「空 / 忘记了」也算空着）；"
                "想核对就写具体数字，不想设就写「今天不设」"
            )
            L.append("     · 对账口径见 `python -m review_tool promises`")

    L.append("")
    L.append("[体征]")
    body = result.get("body") or {}
    if not body.get("count"):
        L.append(
            f"  {ok} 尚无体征记录（建议性；可填 体重_kg；"
            "体脂率无设备可跳过，勿伪造）"
        )
    else:
        stale_b = body.get("stale_days")
        latest_b = body.get("latest_date")
        if stale_b is None:
            L.append(f"  {warn} 有体征行但无最新日期")
        elif stale_b <= 7:
            L.append(f"  {ok} 最新体征 {latest_b}（距今 {stale_b} 天）"
                     f" · 共 {body['count']} 条")
        else:
            L.append(f"  {warn} 最新体征 {latest_b}（距今 {stale_b} 天）"
                     f" · 共 {body['count']} 条"
                     "（建议性，不影响数据健康）")
        spikes = body.get("spikes") or []
        thr = body.get("spike_threshold", WEEK_SPIKE_KG)
        if spikes:
            L.append(f"  {warn} {len(spikes)} 处体重单周波动"
                     f" ≥{thr}kg（建议性，不影响数据健康）:")
            for sp in spikes[:5]:
                ctx = (sp.get("context") or {}).get("note") or ""
                extra = f"；{ctx}" if ctx else ""
                L.append(f"    - {sp['prev']} → {sp['next']}"
                         f"（{sp['span_days']} 天）{sp['delta']:+.2f} kg{extra}")
            if len(spikes) > 5:
                L.append(f"    … 其余 {len(spikes) - 5} 处省略")

    L.append("")
    L.append("[习惯隔离 R3]")
    overlap = result.get("habit_track_overlap") or []
    if overlap:
        L.append(
            f"  {crit} habit_key ∩ item_key 有交集（禁止合并）: "
            + "、".join(overlap)
        )
        L.append("     → 检查 config.HABITS / PERSONAL_ITEMS，清理误写入的行")
    else:
        L.append(f"  {ok} habit_logs 与 personal_tracks 的 key 无交集")

    L.append("")
    L.append("[习惯断更]")
    hg = result.get("habit_gaps") or {}
    gaps = hg.get("gaps") or []
    if hg.get("empty"):
        L.append(f"  {ok} 尚无习惯日志（建议性；跑 `clickup --with-habits` "
                 "或 `habits --sync` 同步后生效）")
    elif not gaps:
        L.append(f"  {ok} 无触发 alert_days 的习惯断更"
                 f"（锚点 {hg.get('as_of') or '—'}；建议性）")
    else:
        L.append(
            f"  {warn} {len(gaps)} 项习惯断更"
            f"（锚点 {hg.get('as_of')}；建议性，不影响数据健康）:"
        )
        for g in gaps[:6]:
            L.append(
                f"    - {g['habit_key']}（{g.get('label', '')}）"
                f"连续 {g['gap_days']} 天未完成（阈值 {g['alert_days']}）"
            )
        if len(gaps) > 6:
            L.append(f"    … 其余 {len(gaps) - 6} 项省略")

    L.append("")
    L.append("[习惯鲜度]")
    hf = result.get("habit_freshness") or {}
    if hf.get("empty"):
        L.append(f"  {warn} habit_logs 为空或无最新日（建议性）→ "
                 "`habits --sync` 或区间回填 "
                 "`habits --sync YYYY-MM-DD YYYY-MM-DD`")
    elif hf.get("stale"):
        L.append(
            f"  {warn} habit_logs 最新 {hf.get('habit_latest')} 落后复盘最新 "
            f"{hf.get('review_latest')} 共 {hf.get('lag')} 天"
            f"（阈值 ≥{hf.get('threshold')}；建议性）"
        )
        L.append("     → 区间回填: python -m review_tool habits --sync "
                 f"{hf.get('habit_latest')} {hf.get('review_latest')}")
    else:
        L.append(
            f"  {ok} habit_logs 最新 {hf.get('habit_latest') or '—'} "
            f"与复盘最新 {hf.get('review_latest') or '—'} 对齐"
            f"（落后 {hf.get('lag') if hf.get('lag') is not None else '—'} 天"
            f" < {hf.get('threshold')}；建议性）"
        )

    if result["inbox_files"]:
        L.append("")
        pend, done = result["inbox_pending"], result["inbox_consumed"]
        if pend:
            L.append(f"{warn} [收件箱] {len(pend)} 个待处理素材"
                     f"（共 {result['inbox_files']} 个，已消化 {done}）")
            for name in pend[:6]:
                L.append(f"    - {name}")
            if len(pend) > 6:
                L.append(f"    … 其余 {len(pend) - 6} 项省略")
        else:
            L.append(f"[收件箱] {result['inbox_files']} 个素材均已消化"
                     "（对应日期已入库，原文按规约留档）")

    fuse = result.get("fuse")
    if fuse and fuse.get("as_of"):
        L.append("")
        L.append("[熔断检测]")
        if fuse["absolute"]:
            for it in fuse["absolute"]:
                flag = crit if not it["long_run"] else warn
                tail = " · 长期低位" if it["long_run"] else ""
                base = f"，基线 {it['baseline']}" if it.get("baseline") is not None else ""
                L.append(f"  {flag} {it['label']}：连续 {it['run']} 天 < {fuse['threshold']}"
                         f"且低于基线（自 {it['since']} 起{base}）{tail}")
            long_runs = [it["label"] for it in fuse["absolute"] if it["long_run"]]
            if long_runs:
                L.append(f"     · {'、'.join(long_runs)} 已连续超过 "
                         f"{FUSE_RULES['long_run_days']} 天，绝对阈值失去分辨力"
                         " → 看下面的相对基线")
        else:
            L.append(f"  {ok} 无维度触发熔断")
        moved = [d for d in fuse.get("drift", []) if d["moved"]]
        if moved:
            L.append(f"  [相对基线] 近 {FUSE_RULES['recent_days']} 日 vs 之前 "
                     f"{FUSE_RULES['baseline_days']} 日，变化明显的维度:")
            for d in moved:
                arrow = up if d["delta"] > 0 else down
                L.append(f"     {d['label']} {d['baseline']} → {d['recent']}  "
                         f"{arrow} {d['delta']:+.2f}")
        elif fuse.get("drift"):
            L.append("  [相对基线] 各维度均无明显漂移")
        L.append("     → 详情: python -m review_tool fuse")

    L.append("")
    L.append("[独立指标]")
    ind = result.get("independent") or {}
    any_alert = False
    w = ind.get("weight")
    if w:
        any_alert = True
        L.append(f"  {warn} 体重：{w.get('note')}（{w.get('date')}；建议性）")
    else:
        L.append(f"  {ok} 体重：目标带内或样本不足（建议性）")
    if ind.get("habit_stale"):
        any_alert = True
        hf = ind.get("habit_freshness") or {}
        if hf.get("empty"):
            L.append(f"  {warn} 习惯：habit_logs 空/未同步（建议性）")
        else:
            L.append(
                f"  {warn} 习惯：鲜度落后 {hf.get('lag')} 天"
                f"（{hf.get('habit_latest')} → 复盘 {hf.get('review_latest')}；建议性）"
            )
    else:
        L.append(f"  {ok} 习惯：鲜度对齐（建议性）")
    ta = ind.get("training_absence") or {}
    if ta.get("alert"):
        any_alert = True
        days = ta.get("days") or []
        span = f"{days[0]}…{days[-1]}" if days else "—"
        L.append(
            f"  {warn} 训练：连续缺席 {ta.get('streak')} 天"
            f"（{span}；阈值 ≥{ta.get('threshold')}；建议性）"
        )
    else:
        L.append(
            f"  {ok} 训练：无连续缺席告警"
            f"（streak {ta.get('streak', 0)}；建议性）"
        )
    if not any_alert:
        L.append("  （独立指标均未触发；不参与 fuse / is_healthy）")

    L.append("")
    L.append("[今日能否收工]")
    ready = result.get("day_ready") or {}
    from .day_close import render_day_ready_line

    if ready:
        mark = {
            "green": ok,
            "yellow": warn,
            "red": crit,
        }.get(ready.get("light"), warn)
        L.append(f"  {mark} {render_day_ready_line(ready)}")
        L.append(
            f"  对象日: {ready.get('day')}；"
            f"定稿={'否' if ready.get('pending_draft') else '是'}；"
            f"入库={'是' if ready.get('ingested') else '否'}；"
            f"收件箱待归档={'是' if ready.get('inbox_pending') else '否'}"
        )
        L.append(
            "  健康叙事关注: 饮食 + 睡眠 + 运动"
            "（体重按周记、体脂可选，缺测不拉红）"
        )
    else:
        L.append(f"  {warn} （无 day_ready）")

    consistency = result.get("consistency") or []
    if consistency:
        L.append("")
        L.append("[数据一致性检查]")
        for item in consistency:
            sev = item.get("severity", "warn")
            mark = crit if sev == "error" else warn
            auto_hint = "（可自动修复）" if item.get("auto_fixable") else "（仅提示）"
            L.append(
                f"  {mark} [{sev}] {item['title']}: {item['count']} 处{auto_hint}"
                f" → `{item['fix_cmd']}`"
            )

    anoms = (result.get("anomalies") or {}).get("anomalies") or []
    if anoms:
        L.append("")
        L.append(f"[个人滚动基线异常波动]（建议性，近 7 天 {len(anoms)} 处）")
        for a in anoms[:8]:
            arrow = "偏高" if a["direction"] == "high" else "偏低"
            L.append(
                f"  {warn} {a['date']} {a['label']}={a['value']}{a['unit']}"
                f"（{arrow}，28d均值 {a['mean']}{a['unit']}±{a['std']}，z={a['z']:+.2f}）"
            )

    p_alerts = result.get("promise_miss_streaks") or []
    if p_alerts:
        L.append("")
        L.append(f"[承诺连续未兑现提醒]（建议性，共 {len(p_alerts)} 项）")
        for a in p_alerts:
            L.append(f"  {warn} [{a['label']}] 连续 {a['streak']} 天未兑现（截至 {a['latest_missed']}）")
            L.append(f"      建议缩小目标: {a['suggestion']}")

    md_drift = result.get("md_db_drift") or []
    if md_drift:
        L.append("")
        L.append(f"[Markdown ↔ 数据库不一致]（只读检测，{len(md_drift)} 天）")
        for item in md_drift[:10]:
            fields_s = "、".join(
                f"{d['field']}(md={d['md']} vs db={d['db']})"
                for d in item["diffs"][:4]
            )
            L.append(f"  {warn} {item['date']}: {fields_s} → `{item['fix_cmd']}`")

    L.append("")
    L.append("-" * 52)
    # 结论与退出码共用 is_healthy —— 只有一套口径，不会出现「结论说有问题、退出码说没问题」
    L.append("结论: " + (f"{ok} 数据健康" if is_healthy(result)
                        else f"{warn} 存在待处理项，见上方标记"))
    return "\n".join(L)


def is_healthy(result: dict) -> bool:
    """是否为「健康」状态（用于退出码 / CI）—— 也是渲染结论的**唯一口径**。

    以下都不算故障，只在报告里提示：

    - ``training_day`` 与星期约定不符：可能只是临时调整训练日，属合理的个人差异；
    - 新鲜度（距上次复盘超过 1 天）：属「该补录了」的建议，CI 里历史库必然过期；
    - 历史断更（相邻入库日空洞）：属可见性提示，不代表库坏了；
    - 分数一致性 / 打卡对账 / 熔断 / 打卡依从率骤降 / 体征 / 习惯断更 / 习惯鲜度：
      手填覆盖合法、陈旧打卡由 ``--prune-tracks`` 处理、熔断与依从率与体征与习惯
      属「人生指标」告警，都不代表数据本身坏了。

    真正算故障的是：库损坏、schema 版本不符、md 与库的日期集合对不上、库里一条记录
    都没有、``habit_logs`` 与 ``personal_tracks`` 的 key 交叉（R3）。
    """
    return (
        result["integrity"] == "ok"
        and result["schema_version"] == result["schema_expected"]
        and result["rows"] > 0
        and not result["not_ingested"]
        and not result["orphan_in_db"]
        and not (result.get("habit_track_overlap") or [])
    )


def summarize(result: dict) -> dict:
    """把 ``diagnose`` 结果收成 Web 卡片列表（R1：状态口径复用 ``is_healthy`` / ``render``）。

    返回 ``{healthy, conclusion, items:[{id,title,status,count,summary,advice,affects_health}]}``。
    ``status`` ∈ ``ok|warn|crit``；影响健康的分项与 ``is_healthy`` 六闸完全对齐。
    """
    healthy = is_healthy(result)
    items: list[dict] = []

    def _add(item_id: str, title: str, status: str, *, count=None,
             summary: str = "", advice: str | None = None,
             affects_health: bool = False) -> None:
        items.append({
            "id": item_id,
            "title": title,
            "status": status,
            "count": count,
            "summary": summary,
            "advice": advice,
            "affects_health": affects_health,
        })

    # ---- 影响 is_healthy 的六闸 ----
    integ_ok = result["integrity"] == "ok"
    _add(
        "integrity", "库完整性",
        "ok" if integ_ok else "crit",
        summary=str(result["integrity"]),
        advice=None if integ_ok else "库损坏，先备份再排查",
        affects_health=True,
    )
    schema_ok = result["schema_version"] == result["schema_expected"]
    _add(
        "schema", "schema 版本",
        "ok" if schema_ok else "crit",
        count=result["schema_version"],
        summary=(
            f"v{result['schema_version']}"
            if schema_ok
            else f"v{result['schema_version']}（期望 v{result['schema_expected']}）"
        ),
        advice=None if schema_ok else "跑迁移 / 核对 SCHEMA_VERSION",
        affects_health=True,
    )
    rows_ok = result["rows"] > 0
    _add(
        "rows", "复盘记录",
        "ok" if rows_ok else "crit",
        count=result["rows"],
        summary=f"{result['rows']} 条",
        advice=None if rows_ok else "库为空：先 ingest 标准复盘 md",
        affects_health=True,
    )
    not_ing = result.get("not_ingested") or []
    _add(
        "not_ingested", "md 未入库",
        "ok" if not not_ing else "warn",
        count=len(not_ing),
        summary=("无" if not not_ing
                 else f"{len(not_ing)} 天有 md 未入库"),
        advice=None if not not_ing else "python -m review_tool ingest",
        affects_health=True,
    )
    orphans = result.get("orphan_in_db") or []
    _add(
        "orphan_in_db", "库孤儿记录",
        "ok" if not orphans else "warn",
        count=len(orphans),
        summary=("无" if not orphans
                 else f"{len(orphans)} 天在库但找不到源 md"),
        advice=None if not orphans else "核对源文件或清理孤儿行",
        affects_health=True,
    )
    overlap = result.get("habit_track_overlap") or []
    _add(
        "habit_track_overlap", "习惯隔离 R3",
        "ok" if not overlap else "crit",
        count=len(overlap),
        summary=("habit_logs ∩ personal_tracks 无交集"
                 if not overlap
                 else "、".join(overlap)),
        advice=None if not overlap else "检查 HABITS / PERSONAL_ITEMS，清理误写入",
        affects_health=True,
    )

    # ---- 建议性分项（与 render 结论标签对齐，不进 is_healthy）----
    stale = result.get("stale_days")
    if stale is None:
        _add("freshness", "新鲜度", "warn",
             summary="库中无最新复盘日", advice="补录或 ingest")
    else:
        _add("freshness", "新鲜度",
             "ok" if stale <= 1 else "warn",
             count=stale,
             summary=f"最新 {result.get('latest_date')}（距今 {stale} 天）",
             advice=None if stale <= 1 else "建议补录最近复盘")

    gaps = result.get("history_gaps") or []
    gap_days = sum(g.get("missing", 0) for g in gaps)
    _add("history_gaps", "历史断更",
         "ok" if not gaps else "warn",
         count=len(gaps),
         summary=("相邻入库日连续"
                  if not gaps
                  else f"{len(gaps)} 处断更 / 缺 {gap_days} 天"),
         advice=None if not gaps else "建议性提示，不代表库坏了")

    miss = result.get("missing_fields") or []
    pct = round((result.get("completeness") or 0) * 100, 1)
    _add("completeness", "数据完整度",
         "ok" if not miss else "warn",
         count=len(miss),
         summary=f"核心字段 {pct}%",
         advice=None if not miss else "补齐缺失字段后重新 ingest")

    dc = result.get("data_completeness") or {}
    dc_miss = int(dc.get("total_missing") or 0)
    _add(
        "data_completeness", "近14天指标来源",
        "ok" if dc and dc_miss == 0 else "warn",
        count=dc_miss,
        summary=(dc.get("brief_line") or "未计算"),
        advice=None if dc_miss == 0 else "去复盘页读图 / 文件导入补录",
        affects_health=False,
    )

    drift = result.get("score_drift") or []
    _add("score_drift", "分数一致性",
         "ok" if not drift else "warn",
         count=len(drift),
         summary=("库分与字段重算一致"
                  if not drift
                  else f"{len(drift)} 处不一致"),
         advice=None if not drift else "python -m review_tool finalize --apply")

    stale_tr = result.get("stale_tracks") or []
    _add("stale_tracks", "打卡对账",
         "ok" if not stale_tr else "warn",
         count=len(stale_tr),
         summary=("打卡均可在源 md 找到"
                  if not stale_tr
                  else f"{len(stale_tr)} 条陈旧/重复"),
         advice=None if not stale_tr else "ingest --prune-tracks")

    cliff = result.get("track_adherence_cliff")
    if not cliff:
        _add("track_adherence", "打卡依从率", "ok",
             summary="窗口样本不足，跳过骤降检测")
    elif cliff.get("triggered"):
        _add("track_adherence", "打卡依从率", "warn",
             summary=(
                 f"近 {cliff['recent_days']} 日 "
                 f"{cliff['recent_rate'] * 100:.1f}% "
                 f"相对基线骤降 {cliff['delta'] * 100:.1f}pp"
             ),
             advice="建议性；打卡权威在源 md")
    else:
        _add("track_adherence", "打卡依从率", "ok",
             summary=(
                 f"近 {cliff['recent_days']} 日 "
                 f"{cliff['recent_rate'] * 100:.1f}%（未达骤降阈值）"
             ))

    pend = result.get("inbox_pending") or []
    if result.get("inbox_files"):
        _add("inbox", "收件箱",
             "ok" if not pend else "warn",
             count=len(pend),
             summary=(
                 f"共 {result['inbox_files']} 个，"
                 + ("均已消化" if not pend else f"待处理 {len(pend)}")
             ),
             advice=None if not pend else "整理素材 → 草稿/定稿 → ingest → 归档")

    # D3：习惯鲜度（建议性；diagnose 已算 habit_freshness，此处只透出，不进 is_healthy）
    hf = result.get("habit_freshness") or {}
    if hf.get("empty"):
        _add(
            "habit_freshness", "习惯鲜度",
            "warn",
            summary="habit_logs 为空或无最新日（建议性）",
            advice="生活管家 · 习惯 → 预览同步；或 CLI `habits --sync`",
            affects_health=False,
        )
    elif hf.get("stale"):
        _add(
            "habit_freshness", "习惯鲜度",
            "warn",
            count=hf.get("lag"),
            summary=(
                f"habit_logs 最新 {hf.get('habit_latest')} 落后复盘最新 "
                f"{hf.get('review_latest')} 共 {hf.get('lag')} 天"
                f"（阈值 ≥{hf.get('threshold')}；建议性）"
            ),
            advice=(
                "生活管家 · 习惯 → 预览同步；区间回填："
                f"`habits --sync {hf.get('habit_latest')} {hf.get('review_latest')}`"
            ),
            affects_health=False,
        )
    else:
        _add(
            "habit_freshness", "习惯鲜度",
            "ok",
            count=hf.get("lag"),
            summary=(
                f"habit_logs 最新 {hf.get('habit_latest') or '—'} "
                f"与复盘最新 {hf.get('review_latest') or '—'} 对齐"
                f"（落后 {hf.get('lag') if hf.get('lag') is not None else '—'} 天"
                f" < {hf.get('threshold')}；建议性）"
            ),
            affects_health=False,
        )

    fuse = result.get("fuse") or {}
    abs_f = fuse.get("absolute") or []
    if fuse.get("as_of"):
        if not abs_f:
            _add("fuse", "熔断检测", "ok", summary="无维度触发熔断",
                 advice="详情: python -m review_tool fuse")
        else:
            active = [it for it in abs_f if not it.get("long_run")]
            _add("fuse", "熔断检测",
                 "crit" if active else "warn",
                 count=len(abs_f),
                 summary=f"{len(abs_f)} 维触发（长期低位不算绝对熔断态）",
                 advice="详情: python -m review_tool fuse")

    anoms = (result.get("anomalies") or {}).get("anomalies") or []
    if anoms:
        bits = "、".join(f"{a['date']} {a['label']}({a['value']}{a['unit']})" for a in anoms[:3])
        _add(
            "anomalies",
            "滚动基线异常波动",
            "warn",
            count=len(anoms),
            summary=f"{bits} 偏离个人 28 天基线",
            advice="结合当日作息与训练安排复核，样本点少时已自动抑制误报",
            affects_health=False,
        )

    p_alerts = result.get("promise_miss_streaks") or []
    if p_alerts:
        first = p_alerts[0]
        labels = "、".join(f"{a['label']}({a['streak']}天)" for a in p_alerts[:4])
        _add(
            "promise_miss_streaks",
            "承诺连续未兑现",
            "warn",
            count=len(p_alerts),
            summary=f"{labels} 连续未兑现",
            advice=first["suggestion"],
            affects_health=False,
        )

    md_drift = result.get("md_db_drift") or []
    if md_drift:
        dates_s = "、".join(it["date"] for it in md_drift[:5])
        more = f" 等 {len(md_drift)} 天" if len(md_drift) > 5 else ""
        _add(
            "md_db_drift",
            "md 与库不一致",
            "warn",
            count=len(md_drift),
            summary=f"{dates_s}{more} 复盘 md 与数据库字段存在差异（只读提示，不自动覆盖）",
            advice="确认以 md 为准后执行 `python -m review_tool ingest <路径> --overwrite`",
            affects_health=False,
        )

    ready = result.get("day_ready") or {}
    if ready:
        light = ready.get("light") or "yellow"
        status = {"green": "ok", "yellow": "warn", "red": "crit"}.get(light, "warn")
        from .day_close import render_day_ready_line
        _add("day_ready", "今日能否收工", status,
             summary=render_day_ready_line(ready),
             advice=f"对象日 {ready.get('day')}")

    fh = result.get("finance_health") or {}
    if fh.get("available"):
        if fh.get("import_stale"):
            _add(
                "finance_import_stale",
                "财务账本导入鲜度",
                "warn",
                count=fh.get("import_days_ago"),
                summary=f"距上次随手记导入已 {fh.get('import_days_ago')} 天（上次 {fh.get('last_imported_at')}；建议性）",
                advice="前往随手记导出 .xlsx 后在财务看板上传更新",
                affects_health=False,
            )
        if fh.get("snapshot_missing"):
            _add(
                "finance_snapshot_missing",
                "月末余额快照缺失",
                "warn",
                summary=f"{fh.get('last_complete_month')} 尚未录入账户余额快照（建议性）",
                advice="在财务看板「净资产与预算」录入月末快照，维持应急金曲线",
                affects_health=False,
            )
        if fh.get("completeness_low"):
            _add(
                "finance_completeness_low",
                "近 30 天记账完整度",
                "warn",
                count=fh.get("active_days_30"),
                summary=f"近 30 天仅有 {fh.get('active_days_30')} 天有流水（{fh.get('completeness_pct_30')}% < 70%；建议性）",
                advice="检查是否漏记小额支出或尚未导入最新账本",
                affects_health=False,
            )

    return {
        "healthy": healthy,
        "conclusion": "数据健康" if healthy else "存在待处理项，见上方标记",
        "items": items,
    }

"""卡片级间隔重复纯规则（LP-N2）。

零 I/O：禁止 sqlite3 / os / pathlib。卡片正文权威在路径 ``笔记/*.md``
的 ``## 卡片`` 段；本模块只做解析、稳定 ``card_key``、间隔与评分状态转移。

卡片段格式（对齐 ``templates/learning-path/笔记/单元笔记模板.md``）
--------------------------------------------------------------------
::

    ## 卡片

    ### 卡片 1

    - **问**：……
    - **答**：……

``card_key`` = ``{path_key}:{unit_id}:{hash8}``，其中 ``hash8`` 为问句规范化
后 SHA-1 的前 8 位十六进制（稳定、与答案无关，改答不换主键）。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from typing import Any

# 卡片 SRS 间隔（天）；与 topic 级 SPACED_REPEAT 独立，多一档 30 天
CARD_INTERVALS: list[int] = [1, 3, 7, 16, 30]

RATING_KNOW = "会"
RATING_FUZZY = "模糊"
RATING_DONT = "不会"
RATINGS = frozenset({RATING_KNOW, RATING_FUZZY, RATING_DONT})

_SECTION_RE = re.compile(
    r"^##\s*卡片\s*$\n(.*?)(?=^##\s|\Z)",
    re.M | re.S,
)
# ### 卡片 N / ### Card 1 / ### 1
_CARD_HEAD_RE = re.compile(
    r"^###\s*(?:卡片|Card)?\s*\d*\s*$",
    re.M | re.I,
)
_QA_LINE_RE = re.compile(
    r"^[ \t]*[-*+][ \t]*\*\*(?P<label>问|答|Q|A)\*\*[ \t]*[:：][ \t]*(?P<val>.*)$",
    re.M | re.I,
)
# 文件名里抽单元 id：M01-U02 / U02 / m1-u3
_UNIT_FROM_NAME_RE = re.compile(
    r"(?P<id>[Mm]\d+[\-_]?[Uu]\d+[A-Za-z0-9]*|[Uu]\d+[A-Za-z0-9]*)",
)
_WS_RE = re.compile(r"\s+")


def normalize_question(text: str) -> str:
    """问句规范化：去首尾空白、折叠内部空白。"""
    return _WS_RE.sub(" ", str(text or "").strip())


def hash8(question: str) -> str:
    """问句 → 8 位稳定哈希。"""
    q = normalize_question(question)
    return hashlib.sha1(q.encode("utf-8")).hexdigest()[:8]


def make_card_key(path_key: str, unit_id: str, question: str) -> str:
    """稳定主键 ``path_key:unit_id:hash8``。"""
    pk = str(path_key or "").strip() or "unknown"
    uid = str(unit_id or "").strip() or "unknown"
    return f"{pk}:{uid}:{hash8(question)}"


def unit_id_from_filename(name: str) -> str:
    """从笔记文件名推断单元 id；找不到返回空串。"""
    base = str(name or "").rsplit("/", 1)[-1]
    base = base.rsplit("\\", 1)[-1]
    m = _UNIT_FROM_NAME_RE.search(base)
    if not m:
        return ""
    raw = m.group("id")
    # 统一成 M01-U02 风格（保留数字，补连字符）
    raw = raw.replace("_", "-")
    m2 = re.match(r"^[Mm](\d+)[\-]?[Uu](\d+)(.*)$", raw)
    if m2:
        return f"M{int(m2.group(1)):02d}-U{int(m2.group(2)):02d}{m2.group(3)}"
    m3 = re.match(r"^[Uu](\d+)(.*)$", raw)
    if m3:
        return f"U{int(m3.group(1)):02d}{m3.group(2)}"
    return raw


def section_body(text: str) -> str:
    """取 ``## 卡片`` 正文；找不到返回空串。"""
    m = _SECTION_RE.search(text or "")
    return m.group(1) if m else ""


def _split_card_blocks(body: str) -> list[str]:
    """按 ``### 卡片 N`` 切块；无子标题时整段当一块。"""
    body = body or ""
    matches = list(_CARD_HEAD_RE.finditer(body))
    if not matches:
        stripped = body.strip()
        return [stripped] if stripped else []
    blocks: list[str] = []
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        chunk = body[start:end].strip()
        if chunk:
            blocks.append(chunk)
    return blocks


def _parse_qa(block: str) -> tuple[str, str] | None:
    """从一块正文抽问/答；缺问则丢弃。"""
    q = ""
    a = ""
    for m in _QA_LINE_RE.finditer(block or ""):
        label = m.group("label").lower()
        val = (m.group("val") or "").strip()
        if label in {"问", "q"}:
            q = val
        elif label in {"答", "a"}:
            a = val
    q = normalize_question(q)
    if not q:
        return None
    return q, str(a or "").strip()


def parse_cards_section(
    text: str,
    *,
    path_key: str,
    unit_id: str,
    source_file: str = "",
) -> list[dict[str, Any]]:
    """解析 ``## 卡片`` → 卡片 dict 列表（不含复习状态）。

    每项含 ``card_key / path_key / unit_id / question / answer / source_file``。
    永不抛异常；缺段或空卡返回 ``[]``。
    """
    body = section_body(text)
    if not body.strip():
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for block in _split_card_blocks(body):
        qa = _parse_qa(block)
        if qa is None:
            continue
        question, answer = qa
        key = make_card_key(path_key, unit_id, question)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "card_key": key,
            "path_key": str(path_key or "").strip() or "unknown",
            "unit_id": str(unit_id or "").strip() or "unknown",
            "question": question,
            "answer": answer,
            "source_file": str(source_file or ""),
        })
    return out


def parse_note_cards(
    text: str,
    *,
    path_key: str,
    source_file: str,
    unit_id: str | None = None,
) -> list[dict[str, Any]]:
    """解析单份笔记；``unit_id`` 缺省时从 ``source_file`` 文件名推断。"""
    uid = unit_id if unit_id is not None else unit_id_from_filename(source_file)
    return parse_cards_section(
        text,
        path_key=path_key,
        unit_id=uid or "unknown",
        source_file=source_file,
    )


def intervals() -> list[int]:
    """返回卡片间隔天数副本。"""
    return list(CARD_INTERVALS)


def clamp_stage(stage: int) -> int:
    """将 stage 夹到 ``[0, len(intervals)-1]``。"""
    iv = CARD_INTERVALS
    if not iv:
        return 0
    return min(max(int(stage), 0), len(iv) - 1)


def interval_days(stage: int) -> int:
    """当前档位对应的间隔天数。"""
    iv = CARD_INTERVALS
    return iv[clamp_stage(stage)]


def due_from(reviewed_on: str, stage: int) -> str:
    """``reviewed_on + intervals[stage]`` → ``YYYY-MM-DD``。"""
    day = str(reviewed_on or "").strip()[:10]
    base = datetime.strptime(day, "%Y-%m-%d")
    return (base + timedelta(days=interval_days(stage))).strftime("%Y-%m-%d")


def next_stage(prev_stage: int, rating: str) -> int:
    """评分 → 下一档：会升 1、模糊不变、不会回 0。"""
    r = str(rating or "").strip()
    if r not in RATINGS:
        raise ValueError(f"非法 rating: {rating}（须为 会/模糊/不会）")
    prev = clamp_stage(prev_stage)
    if r == RATING_DONT:
        return 0
    if r == RATING_FUZZY:
        return prev
    # 会：升 1，封顶
    return clamp_stage(prev + 1)


def apply_rating(
    state: dict[str, Any],
    rating: str,
    *,
    reviewed_on: str,
) -> dict[str, Any]:
    """纯函数：根据评分生成新复习状态（不改入参）。

    ``state`` 需含 ``stage``；可选 ``streak`` / ``lapses``。
    返回 ``{stage, due_date, last_reviewed, streak, lapses, prev_stage, next_stage, rating}``。
    """
    prev = clamp_stage(int(state.get("stage") or 0))
    nxt = next_stage(prev, rating)
    streak = int(state.get("streak") or 0)
    lapses = int(state.get("lapses") or 0)
    r = str(rating).strip()
    if r == RATING_KNOW:
        streak = streak + 1
    elif r == RATING_DONT:
        streak = 0
        lapses = lapses + 1
    # 模糊：streak / lapses 不变
    day = str(reviewed_on or "").strip()[:10]
    return {
        "stage": nxt,
        "due_date": due_from(day, nxt),
        "last_reviewed": day,
        "streak": streak,
        "lapses": lapses,
        "prev_stage": prev,
        "next_stage": nxt,
        "rating": r,
    }


def initial_state(*, as_of: str) -> dict[str, Any]:
    """新卡默认状态：stage=0，当日到期。"""
    day = str(as_of or "").strip()[:10]
    return {
        "stage": 0,
        "due_date": day,
        "last_reviewed": None,
        "streak": 0,
        "lapses": 0,
        "archived": 0,
    }

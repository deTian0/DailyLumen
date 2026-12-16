"""仓库布局守卫：`.gitignore` 白名单规则 + 项目级 skill 完整性。

背景（v1.4.3）：项目级 skill 是可复用的**方法资产**，必须跟代码一起入库。
`.gitignore` 曾用整目录规则 `.workbuddy/` —— 它把目录本身也排除了，
git 因此不再向下遍历，后续的 `!.workbuddy/skills/` 白名单会**静默失效**
（不报错、不警告，只是文件不入库）。本测试把这条规则钉死，
防止有人日后「顺手清理」.gitignore 时改回去。
"""

import os
import re
import unittest

from tests import REPO_ROOT

ROOT = REPO_ROOT
GITIGNORE = os.path.join(ROOT, ".gitignore")
SKILLS_DIR = os.path.join(ROOT, ".workbuddy", "skills")


def _patterns() -> list[str]:
    """读出 `.gitignore` 里的有效规则（去空行、去注释）。"""
    with open(GITIGNORE, encoding="utf-8") as f:
        lines = f.read().splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]


class TestGitignoreWhitelist(unittest.TestCase):
    def test_no_bare_workbuddy_dir_rule(self):
        """不许出现裸的 `.workbuddy/` —— 它会让 skills 白名单静默失效。"""
        self.assertNotIn(".workbuddy/", _patterns(),
                         "`.workbuddy/` 会排除目录本身，导致白名单失效；应为 `.workbuddy/*`")

    def test_contents_excluded_but_skills_whitelisted(self):
        pats = _patterns()
        self.assertIn(".workbuddy/*", pats)
        self.assertIn("!.workbuddy/skills/", pats)

    def test_private_dirs_stay_ignored(self):
        """隐私兜底：memory / backup / automations 不得被白名单放进来。"""
        negated = [p for p in _patterns() if p.startswith("!")]
        for private in ("memory", "backup", "automations"):
            self.assertFalse(
                any(p.startswith(f"!.workbuddy/{private}") for p in negated),
                f".workbuddy/{private}/ 不应被白名单放行",
            )
        # skills 白名单 + 仓库根 .env.example（M16）+ local/ 占位（M45）
        # + CI 非密钥个人参数夹具（v1.88.1，抵消 *.env）
        allowed = {
            "!.workbuddy/skills/",
            "!.workbuddy/skills/**",
            "!.env.example",
            "!local/.gitkeep",
            "!local/README.md",
            "!tests/fixtures/ci.env",
        }
        self.assertEqual(set(negated), allowed,
                         "白名单只应放行 skills/、.env.example、local 占位、ci.env")

    def test_local_parent_dir_ignored_with_placeholders(self):
        """M45：local/** 全忽略，仅反白 .gitkeep + README.md。"""
        pats = _patterns()
        self.assertIn("local/**", pats)
        self.assertIn("!local/.gitkeep", pats)
        self.assertIn("!local/README.md", pats)
        self.assertIn(".idea/", pats)
        self.assertIn("/每日复盘/", pats)


# ---------------------------------------------------------------------------
# L2 / P9.2：入库图片白名单 + 禁止依赖真实样例路径 + 禁止个人应用清单入库
# ---------------------------------------------------------------------------
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

# 允许跟踪的图片（相对仓库根、正斜杠）。新增合成夹具时必须显式加入本集合。
_TRACKED_IMAGE_ALLOWLIST = frozenset({
    "docs/prototypes/ref-neumorphic-dashboard.png",
    "docs/prototypes/web-dashboard-neu-prototype.jpg",
    "docs/prototypes/web-dashboard-neu-v2.jpg",
    "tests/fixtures/smoke_nutrition_label.png",
})

# 源码中禁止出现的真实样例路径片段（文档 / 计划 md 可讨论该目录）
_FORBIDDEN_SAMPLE_PATH_RE = re.compile(
    r"local[/\\]+samples(?:[/\\]|$)|samples[/\\]+mi-fitness",
    re.IGNORECASE,
)

# 个人映射类文件名：仓库不得跟踪（示例应放 docs/ 或 .env.example 说明）
_FORBIDDEN_PERSONAL_BASENAMES = frozenset({
    "app_categories.json",
    "redact_terms.txt",
})

_SOURCE_CODE_EXTS = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}

# 本守卫文件自身需要写出被禁路径字符串，故排除
_SAMPLE_PATH_SCAN_EXCLUDE = frozenset({
    "tests/architecture/test_repo_layout.py",
    "tests/architecture/test_privacy_guard.py",
})


def _tracked_files() -> list[str]:
    """用 git ls-files 列出已跟踪路径（正斜杠）；无 git 时回退为空。"""
    import subprocess

    try:
        out = subprocess.check_output(
            ["git", "-C", ROOT, "ls-files", "-z"],
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    return [p.replace("\\", "/") for p in out.decode("utf-8", "replace").split("\0") if p]


class TestTrackedImageWhitelist(unittest.TestCase):
    def test_tracked_images_are_allowlisted(self):
        """tests/ 与 docs/ 下入库图片必须在白名单；禁止把真实截图塞进仓库。"""
        tracked = _tracked_files()
        self.assertTrue(tracked, "git ls-files 应返回已跟踪文件（本测试依赖 git）")
        offenders: list[str] = []
        for rel in tracked:
            ext = os.path.splitext(rel)[1].lower()
            if ext not in _IMAGE_EXTS:
                continue
            # 仅约束 tests/ 与 docs/（web/node_modules 等不入库；其它层一般不应有图）
            if not (rel.startswith("tests/") or rel.startswith("docs/")):
                # 仓库根或其它路径若出现图片也一律要求进白名单
                if rel not in _TRACKED_IMAGE_ALLOWLIST:
                    offenders.append(rel)
                continue
            if rel not in _TRACKED_IMAGE_ALLOWLIST:
                offenders.append(rel)
        self.assertEqual(
            offenders,
            [],
            "发现未白名单的入库图片（合成夹具请先加入 "
            "tests/architecture/test_repo_layout.py::_TRACKED_IMAGE_ALLOWLIST）:\n  "
            + "\n  ".join(offenders),
        )

    def test_allowlist_entries_exist_when_tracked(self):
        """白名单里的路径若已被跟踪则文件必须存在；未跟踪的条目允许预留。"""
        tracked = set(_tracked_files())
        missing = [
            p for p in sorted(_TRACKED_IMAGE_ALLOWLIST)
            if p in tracked and not os.path.isfile(os.path.join(ROOT, p.replace("/", os.sep)))
        ]
        self.assertEqual(missing, [], f"白名单图片已跟踪但磁盘缺失: {missing}")


class TestNoRealSamplePathReferences(unittest.TestCase):
    def test_source_code_does_not_reference_local_samples(self):
        """业务/测试源码不得依赖 local/samples（真实截图只在本机，不入库）。"""
        hits: list[str] = []
        for rel in _tracked_files():
            if rel in _SAMPLE_PATH_SCAN_EXCLUDE:
                continue
            ext = os.path.splitext(rel)[1].lower()
            if ext not in _SOURCE_CODE_EXTS:
                continue
            fp = os.path.join(ROOT, rel.replace("/", os.sep))
            try:
                with open(fp, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            if _FORBIDDEN_SAMPLE_PATH_RE.search(text):
                hits.append(rel)
        self.assertEqual(
            hits,
            [],
            "源码引用了 local/samples 或 mi-fitness 真实样例路径，请改用 tests/fixtures 合成数据:\n  "
            + "\n  ".join(hits),
        )


class TestNoPersonalAppListsTracked(unittest.TestCase):
    def test_personal_mapping_files_not_tracked(self):
        """个人应用分类 / 脱敏词表不得入库（放 local/，仓库只带通用示例说明）。"""
        offenders = [
            rel for rel in _tracked_files()
            if os.path.basename(rel).lower() in _FORBIDDEN_PERSONAL_BASENAMES
        ]
        self.assertEqual(
            offenders,
            [],
            "个人映射文件被跟踪，应移入 local/ 并确保已被 gitignore:\n  "
            + "\n  ".join(offenders),
        )

    def test_gitignore_documents_samples_and_import(self):
        """.gitignore 须显式说明 local/samples 与 local/import（即便已被 local/** 覆盖）。"""
        with open(GITIGNORE, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("local/samples", text)
        self.assertIn("local/import", text)


class TestProjectSkills(unittest.TestCase):
    def _skill_dirs(self) -> list[str]:
        if not os.path.isdir(SKILLS_DIR):
            return []
        return sorted(
            d for d in os.listdir(SKILLS_DIR)
            if os.path.isdir(os.path.join(SKILLS_DIR, d))
        )

    def test_skills_dir_is_tracked_and_nonempty(self):
        """项目级 skills 目录必须存在且至少有一个 skill。"""
        self.assertTrue(os.path.isdir(SKILLS_DIR), "缺少 .workbuddy/skills/")
        self.assertTrue(self._skill_dirs(), ".workbuddy/skills/ 下没有任何 skill")

    # M14 起必须入 git 的编排 skill（白名单目录内；缺了 = 换机丢 SOP）
    REQUIRED_SKILLS = (
        "dailylumen-conventions",
        "daily-review-intake",
        "doc-corpus-normalize",
        "clickup-tracking",
        "life-steward-daily",
        "life-decision-guide",
        "learning-path",
    )

    def test_required_skills_present(self):
        """关键项目级 skill 不得缺席（含 M14 life-steward-daily）。"""
        present = set(self._skill_dirs())
        missing = [n for n in self.REQUIRED_SKILLS if n not in present]
        self.assertEqual(missing, [], f"缺 skill: {missing}")

    def test_every_skill_has_valid_frontmatter(self):
        """每个项目级 skill 都要有可被加载器识别的 frontmatter。"""
        for name in self._skill_dirs():
            path = os.path.join(SKILLS_DIR, name, "SKILL.md")
            self.assertTrue(os.path.isfile(path), f"{name}: 缺 SKILL.md")
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertTrue(text.startswith("---"), f"{name}: 缺 frontmatter 起始 ---")
            block = text.split("---", 2)[1]
            for field in ("name", "description"):
                self.assertRegex(block, rf"(?m)^{field}:\s*\S+", f"{name}: 缺 {field}")
            self.assertRegex(block, r"(?m)^agent_created:\s*true",
                             f"{name}: 缺 agent_created: true（否则无法被 skill 管理器改）")
            # name 字段应与目录名一致，避免加载器按目录找不到
            m = re.search(r"(?m)^name:\s*(\S+)", block)
            self.assertEqual(m.group(1), name, f"{name}: frontmatter 的 name 与目录名不一致")


if __name__ == "__main__":
    unittest.main()

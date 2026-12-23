# SPDX-License-Identifier: MIT
"""文档链接校验：确保文档之间的相对链接与锚点都能真正打开。"""

import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCUMENTS = [
    ROOT / "AGENTS.md",
    ROOT / "README.md",
    ROOT / "TODO.md",
    *sorted((ROOT / "Docs").rglob("*.md")),
]

LINK = re.compile(r"\]\(([^)\s]+)\)")
BLOB = re.compile(
    r"https://github\.com/[^/\s\"']+/NeoJiYuTrainerHost/blob/[^/\s\"']+/([^\s)\"']+)"
)
HEADING = re.compile(r"#{1,6}\s+(.*)")

_heading_cache: dict[Path, set[str]] = {}


def anchor_of(heading):
    """按 GitHub 的规则把标题转成锚点：小写、去标点、空格改连字符。"""
    text = heading.strip().lower()
    text = re.sub(r"[`*_]", "", text)
    text = re.sub(r"[^\w\u4e00-\u9fff\- ]", "", text)
    return text.replace(" ", "-").strip("-")


def anchors(path):
    """取出一个文档里的全部标题锚点，结果缓存避免重复解析。"""
    resolved = path.resolve()
    if resolved not in _heading_cache:
        found = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            match = HEADING.match(line)
            if match:
                found.add(anchor_of(match.group(1)))
        _heading_cache[resolved] = found
    return _heading_cache[resolved]


def relative_target(document, href):
    """把文档里的相对链接还原成实际路径，外部链接返回 None。"""
    if href.startswith(("http://", "https://", "mailto:")):
        return None
    target = href.partition("#")[0]
    if not target:
        return document
    return (document.parent / target).resolve()


def lexical_reference(document, href):
    """按链接原始拼写返回相对仓库根目录的路径，不访问磁盘。

    大小写校验不能用 ``resolve()``：Windows 会把它规范成磁盘真实名称。
    """
    if href.startswith(("http://", "https://", "mailto:")):
        return None
    target = href.partition("#")[0]
    if not target:
        return None
    candidate = Path(os.path.normpath(document.parent / target))
    try:
        return candidate.relative_to(ROOT).as_posix()
    except ValueError:
        return None


def tracked_paths():
    """列出仓库里受 Git 跟踪的文件与目录的相对路径。

    用 ``git ls-files`` 而不是遍历工作区：``Build/``、``Output/`` 与缓存
    都被 .gitignore 排除，遍历会把它们也算成“存在的链接目标”，文档指向
    本地生成物时测试反而发现不了。
    """
    if _path_cache:
        return sorted(_path_cache)
    try:
        completed = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        )
        entries = completed.stdout.decode("utf-8", "replace").split("\0")
    except OSError, subprocess.CalledProcessError:
        entries = []
    for relative in entries:
        if not relative:
            continue
        _path_cache.add(relative)
        parent = Path(relative).parent
        while parent != Path("."):
            _path_cache.add(parent.as_posix())
            parent = parent.parent
    if not _path_cache:
        # 没有 git（例如源码压缩包）时退回文件系统遍历，至少保证文档可读。
        for path in ROOT.rglob("*"):
            if ".venv" in path.parts or ".git" in path.parts:
                continue
            try:
                _path_cache.add(path.relative_to(ROOT).as_posix())
            except ValueError:
                continue
    return sorted(_path_cache)


_path_cache: set[str] = set()


class DocumentLinkTests(unittest.TestCase):
    def test_relative_links_point_to_existing_files(self):
        missing = []
        for document in DOCUMENTS:
            for href in LINK.findall(document.read_text(encoding="utf-8")):
                target = relative_target(document, href)
                if target is None or target.exists():
                    continue
                missing.append(f"{document.relative_to(ROOT)} -> {href}")
        self.assertEqual(missing, [], "以下相对链接指向的文件不存在")

    def test_anchor_links_resolve_to_a_heading(self):
        dangling = []
        for document in DOCUMENTS:
            for href in LINK.findall(document.read_text(encoding="utf-8")):
                if "#" not in href:
                    continue
                target = relative_target(document, href)
                if target is None:
                    continue
                if not target.exists():
                    continue
                anchor = href.partition("#")[2]
                if anchor not in anchors(target):
                    dangling.append(f"{document.relative_to(ROOT)} -> {href}")
        self.assertEqual(dangling, [], "以下链接的锚点没有对应标题")

    def test_relative_links_match_path_casing(self):
        known = {path.lower(): path for path in tracked_paths()}
        wrong = []
        for document in DOCUMENTS:
            for href in LINK.findall(document.read_text(encoding="utf-8")):
                relative = lexical_reference(document, href)
                if relative is None:
                    continue
                actual = known.get(relative.lower())
                if actual is not None and actual != relative:
                    wrong.append(f"{document.relative_to(ROOT)} -> {href}")
        self.assertEqual(wrong, [], "以下链接的大小写与磁盘上的路径不一致")

    def test_casing_check_detects_wrong_case(self):
        document = ROOT / "Docs" / "Dev" / "Structure.md"
        relative = lexical_reference(document, "style.md")
        self.assertEqual(relative, "Docs/Dev/style.md")
        known = {path.lower(): path for path in tracked_paths()}
        self.assertNotEqual(known.get(relative.lower()), relative)
        self.assertIsNone(lexical_reference(document, "../../../outside.md"))


class RepositoryUrlTests(unittest.TestCase):
    def test_repository_urls_point_to_existing_paths(self):
        """README 与关于页里的 GitHub 链接要指向真实路径，大小写也要一致。"""
        known = set(tracked_paths())
        broken = []
        for path in sorted(ROOT.rglob("*.py")) + DOCUMENTS:
            if ".venv" in path.parts or "Build" in path.parts:
                continue
            for match in BLOB.finditer(path.read_text(encoding="utf-8")):
                target = match.group(1).partition("#")[0].rstrip("/")
                if target not in known:
                    broken.append(f"{path.relative_to(ROOT)} -> {target}")
        self.assertEqual(broken, [], "以下仓库链接指向的文件不存在或大小写不符")

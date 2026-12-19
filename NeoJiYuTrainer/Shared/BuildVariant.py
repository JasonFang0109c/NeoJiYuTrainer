# SPDX-License-Identifier: MIT
"""构建变体与产物形态：正常/调试版本，完整/纯命令行/纯界面形态。

打包脚本把变体名写进 ``variant.txt``、产物形态写进 ``edition.txt`` 打进产物，
运行时由本模块读取；源码运行没有这些文件，一律按正常版本、完整形态处理。
"""

import sys
from pathlib import Path

VARIANT_FILE_NAME = "variant.txt"
EDITION_FILE_NAME = "edition.txt"
RELEASE = "release"
DEBUG = "debug"
FULL = "full"
CLI = "cli"
GUI = "gui"
EDITIONS = (FULL, CLI, GUI)


def _bundled_text(file_name):
    """读取打包目录中的标记文件；不存在时返回空字符串。"""
    bundle_root = getattr(sys, "_MEIPASS", None)
    if not bundle_root:
        return ""
    try:
        return (
            (Path(bundle_root) / file_name)
            .read_text(encoding="utf-8")
            .strip()
            .casefold()
        )
    except OSError:
        return ""


def build_variant():
    """返回当前产物的构建变体。

    Returns:
        str: ``debug`` 或 ``release``；读不到标记时按 ``release`` 处理。
    """
    return DEBUG if _bundled_text(VARIANT_FILE_NAME) == DEBUG else RELEASE


def build_edition():
    """返回当前产物的形态。

    Returns:
        str: ``full``、``cli`` 或 ``gui``；读不到标记时按 ``full`` 处理。
    """
    edition = _bundled_text(EDITION_FILE_NAME)
    return edition if edition in EDITIONS else FULL


VARIANT = build_variant()
IS_DEBUG = VARIANT == DEBUG
EDITION = build_edition()
IS_CLI_EDITION = EDITION == CLI
IS_GUI_EDITION = EDITION == GUI

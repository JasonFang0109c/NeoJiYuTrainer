# SPDX-License-Identifier: MIT
"""输出源码仓库或当前 EXE 随附的许可文本。"""

import sys
from argparse import Action
from pathlib import Path


def _license_text():
    """按相对路径标注每份许可，并把随附组件说明放在开头。"""
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle is None:
        root = Path(__file__).resolve().parents[2]
        notices = root / "Pack" / "Packaging" / "Licenses"
        files = [
            root / "LICENSE",
            root / "NeoJiYuTrainer" / "LICENSE",
            root / "NeoJiYuTrainerHooks" / "COPYING-Mhook.txt",
            root
            / "NeoJiYuTrainer"
            / "Resources"
            / "Native"
            / "LICENSE-JiYuTrainer.txt",
            *sorted(path for path in notices.iterdir() if path.is_file()),
        ]
        heading = (
            "源码仓库许可文件。各发行版的完整随附许可请运行对应 EXE 的 --licenses。"
        )
    else:
        root = Path(bundle) / "Licenses"
        runtime = root / "Runtime.md"
        files = [
            runtime,
            *sorted(
                path for path in root.rglob("*") if path.is_file() and path != runtime
            ),
        ]
        heading = "本发行版的许可证和版权声明"

    sections = [heading + "\n"]
    for file in files:
        content = file.read_text(encoding="utf-8-sig")
        sections.append(f"--- {file.relative_to(root).as_posix()} ---\n{content}")
    return "\n".join(sections)


class LicensesAction(Action):
    """在解析根级选项时显示许可，沿用帮助和版本号的退出流程。"""

    def __call__(self, parser, namespace, values, option_string=None):
        try:
            text = _license_text()
        except (OSError, UnicodeError) as error:
            parser.exit(1, f"无法读取许可证文件：{error}\n")
        output = sys.stdout
        # 重定向到文件时保留许可原文中的全部字符，不受终端代码页影响。
        if not output.isatty() and hasattr(output, "buffer"):
            output.buffer.write(text.encode("utf-8"))
        else:
            output.write(text)
        parser.exit()

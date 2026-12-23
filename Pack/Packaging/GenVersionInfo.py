# SPDX-License-Identifier: MIT
"""生成 PyInstaller 使用的 Windows 版本资源文件。

由 Pack/Build.ps1 调用，使 EXE 属性中显示版本号。
用法：python Pack/Packaging/GenVersionInfo.py <版本号> <输出路径> [full|cli]
"""

import sys
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

PRODUCT_NAME = "Class management by Mythware Student Side Program"
INTERNAL_NAME = "NeoJiYuTrainer"
LEGAL_COPYRIGHT = {
    "full": "Copyright (C) 2026 JasonFang0109c. Licensed under GPL-3.0-or-later.",
    "cli": "Copyright (C) 2026 JasonFang0109c. Licensed under MIT.",
}
ORIGINAL_FILENAMES = {
    "full": INTERNAL_NAME + ".exe",
    "cli": "NeoJiYuTrainer_Cli.exe",
}


def numeric_parts(version):
    """把版本号的核心段转换为四个整数；预发布与构建后缀不参与。"""
    core = version.split("-", 1)[0].split("+", 1)[0]
    parts = [int(value) for value in core.split(".")]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def build_version_info(version, edition="full"):
    """构造包含版本号的 VSVersionInfo 对象；许可与原始文件名随形态区分。"""
    if edition not in LEGAL_COPYRIGHT:
        raise ValueError("未知产物形态：%s" % edition)
    numbers = numeric_parts(version)
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            StringFileInfo(
                [
                    StringTable(
                        "080404b0",
                        [
                            StringStruct("FileDescription", PRODUCT_NAME),
                            StringStruct("FileVersion", version),
                            StringStruct("InternalName", INTERNAL_NAME),
                            StringStruct("LegalCopyright", LEGAL_COPYRIGHT[edition]),
                            StringStruct(
                                "OriginalFilename", ORIGINAL_FILENAMES[edition]
                            ),
                            StringStruct("ProductName", PRODUCT_NAME),
                            StringStruct("ProductVersion", version),
                        ],
                    )
                ]
            ),
            VarFileInfo([VarStruct("Translation", [0x0804, 1200])]),
        ],
    )


def write_version_info(path, version, edition="full"):
    """把版本资源写入指定路径。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(build_version_info(version, edition)), encoding="utf-8")
    return target


def main(argv):
    if len(argv) not in (3, 4):
        print(
            "用法：python Pack/Packaging/GenVersionInfo.py <版本号> <输出路径> [full|cli]",
            file=sys.stderr,
        )
        return 2
    edition = argv[3] if len(argv) == 4 else "full"
    target = write_version_info(argv[2], argv[1], edition)
    print("已生成版本资源：%s（版本 %s）" % (target, argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

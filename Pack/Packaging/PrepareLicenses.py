# SPDX-License-Identifier: MIT
"""整理 EXE 内嵌的许可原文。"""

import argparse
import platform
import sys
from importlib.metadata import distribution
from pathlib import Path
from shutil import copyfile

ROOT = Path(__file__).resolve().parents[2]
NOTICES = Path(__file__).with_name("Licenses")
# 打包时排除了 rich 的 Markdown 与语法高亮分支，对应的 pygments、
# markdown-it-py 与 mdurl 不随 EXE 分发，许可快照也不再收集。
COMMON_PACKAGES = (
    "PyInstaller",
    "pyinstaller-hooks-contrib",
    "rich",
)
FULL_PACKAGES = (
    "darkdetect",
    "PySide6-Fluent-Widgets",
    "PySideSix-Frameless-Window",
    "pywin32",
)
LICENSE_NAMES = ("authors", "copying", "copyright", "license", "notice")
PYWIN32_LICENSES = ("com/License.txt", "win32/License.txt")


def copy_notice(source: Path, target: Path) -> None:
    """保持发布副本与许可原文一致。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    copyfile(source, target)


def copy_package_notices(name: str, destination: Path) -> None:
    """从已安装发行包的 RECORD 查找许可证和版权声明。"""
    package = distribution(name)
    output = destination / "PythonPackages" / name
    licenses = []
    for file in package.files or ():
        if not file.parts[0].endswith(".dist-info"):
            continue
        if not file.name.casefold().startswith(LICENSE_NAMES):
            continue
        relative = Path(*file.parts[1:])
        if relative.parts[0] == "licenses":
            relative = Path(*relative.parts[1:])
        if name == "pywin32" and relative.as_posix() not in PYWIN32_LICENSES:
            continue
        licenses.append((package.locate_file(file), output / relative))
    if not licenses:
        raise FileNotFoundError(f"{name} {package.version} 缺少许可证文件")
    for source, target in licenses:
        copy_notice(source, target)


def copy_python_license(destination: Path) -> None:
    """优先保留解释器安装包实际附带的许可及第三方声明。"""
    base = Path(sys.base_prefix)
    version = platform.python_version()
    candidates = (
        base / "LICENSE.txt",
        base / "LICENSE",
        NOTICES / f"CPython-{version}.txt",
    )
    for file in candidates:
        if file.is_file():
            copy_notice(file, destination / "CPython.txt")
            break
    else:
        raise FileNotFoundError(f"未找到 Python {version} 的许可证文件")
    for file in sorted(base.glob("LICENSE.*.txt")):
        copy_notice(file, destination / "CPython" / file.name)
    licenses = base / "licenses"
    for file in sorted(licenses.rglob("*")):
        if file.is_file():
            copy_notice(file, destination / "CPython" / file.relative_to(licenses))


def prepare_edition(destination: Path, edition: str) -> None:
    """按打包形态整理第一方许可、运行库声明及对应源码说明。"""
    full = edition == "full"
    sources = ROOT / "NeoJiYuTrainer" / "Resources" / "Native"
    copy_notice(ROOT / "NeoJiYuTrainer" / "LICENSE", destination / "Project-MIT.txt")
    copy_notice(sources / "LICENSE-JiYuTrainer.txt", destination / "JiYuTrainer.txt")
    copy_notice(
        ROOT / "NeoJiYuTrainerHooks" / "COPYING-Mhook.txt", destination / "Mhook.txt"
    )
    copy_notice(NOTICES / "Rust.txt", destination / "Rust.txt")
    copy_notice(NOTICES / "OpenSSL.txt", destination / "OpenSSL.txt")
    copy_notice(NOTICES / "Runtime.md", destination / "Runtime.md")
    copy_python_license(destination)
    packages = COMMON_PACKAGES
    if full:
        packages += FULL_PACKAGES
        copy_notice(ROOT / "LICENSE", destination / "GPLv3.txt")
        pyside = distribution("PySide6")
        copy_notice(NOTICES / f"Qt-{pyside.version}.txt", destination / "Qt.txt")
        copy_notice(NOTICES / "Sources.md", destination / "Sources.md")
    for package in packages:
        copy_package_notices(package, destination)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("editions", nargs="+", choices=("full", "cli"))
    args = parser.parse_args()

    for edition in args.editions:
        prepare_edition(args.directory / edition, edition)


if __name__ == "__main__":
    main()

# -*- mode: python ; coding: utf-8 -*-
# SPDX-License-Identifier: MIT

import os
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata


root = Path(SPECPATH).parent.parent
icon = root / "Build" / "Assets" / "app.ico"
build_time = root / "Build" / "Assets" / "build_time.txt"
version_file = root / "Build" / "Assets" / "version.txt"
version_info = root / "Build" / "Assets" / "version_info.txt"
variant_file = root / "Build" / "Assets" / "variant.txt"
edition_file = root / "Build" / "Assets" / "edition.txt"
# 构建脚本通过环境变量声明日志变体、产物形态与产物名：
# full 同时含 CLI/GUI，cli 只含命令行且不含 Qt，gui 只含界面且不含命令行入口。
variant = os.environ.get("JY_BUILD_VARIANT", "release").strip().lower()
edition = os.environ.get("JY_BUILD_EDITION", "full").strip().lower()
if edition not in ("full", "cli", "gui"):
    edition = "full"
is_cli = edition == "cli"
is_gui = edition == "gui"
base_names = {
    "full": "NeoJiYuTrainer",
    "cli": "NeoJiYuTrainer_Cli",
    "gui": "NeoJiYuTrainer_Gui",
}
default_name = base_names[edition] + ("_debug" if variant == "debug" else "")
exe_name = os.environ.get("JY_BUILD_NAME", "").strip() or default_name
entry_scripts = {
    "full": root / "NeoJiYuTrainer" / "__main__.py",
    "cli": root / "NeoJiYuTrainer" / "Start" / "CliEntry.py",
    "gui": root / "NeoJiYuTrainerUI" / "Gui" / "__main__.py",
}
entry_script = entry_scripts[edition]

datas = [
    (str(root / "NeoJiYuTrainer" / "Resources" / "Native" / name), "NeoJiYuTrainer/Resources/Native")
    for name in (
        "GuardX64.dll",
        "GuardX86.dll",
        "NeoJiYuTrainerNetX64.dll",
        "NeoJiYuTrainerNetX86.dll",
        "NeoJiYuTrainerHostX64.dll",
        "NeoJiYuTrainerHostX86.dll",
        "NeoJiYuTrainerInject32.exe",
        "LICENSE-JiYuTrainer.txt",
    )
]
datas += [
    (
        str(root / "NeoJiYuTrainer" / "Resources" / "Native" / "Driver" / "JiYuGuardDriver.sys"),
        "NeoJiYuTrainer/Resources/Native/Driver",
    )
]
if not is_cli:
    datas.append(
        (str(root / "NeoJiYuTrainer" / "Resources" / "Icons" / "App.svg"), "NeoJiYuTrainer/Resources/Icons")
    )
for required_asset in (build_time, version_file, variant_file, edition_file):
    if not required_asset.is_file():
        raise SystemExit(f"缺少构建元数据：{required_asset}（请通过 Pack/Build.ps1 构建）")
if variant_file.read_text(encoding="utf-8").strip().casefold() != variant:
    raise SystemExit(f"variant.txt 与 JY_BUILD_VARIANT 不一致：{variant_file}")
if edition_file.read_text(encoding="utf-8").strip().casefold() != edition:
    raise SystemExit(f"edition.txt 与 JY_BUILD_EDITION 不一致：{edition_file}")
datas += [
    (str(build_time), "."),
    (str(version_file), "."),
    (str(variant_file), "."),
    (str(edition_file), "."),
]
if not is_cli:
    datas += copy_metadata("PySide6")
    datas += copy_metadata("PySide6-Fluent-Widgets")

excludes = [
    # 组件库的亚克力控件要 [full] 里的 scipy/numpy/Pillow/colorthief，
    # 本项目窗口材质由 DWM 绘制，不使用这些控件。排除 image_utils 后，
    # acrylic_label 的 try/except 会把 isAcrylicAvailable 置为 False。
    "qfluentwidgets.common.image_utils",
    # Windows 版只用 Windows 检测器，排除 macOS ctypes 模块。
    "darkdetect._mac_detect",
]
if is_cli:
    # 纯 CLI 产物不携带界面与 Qt 运行时。
    excludes += [
        "NeoJiYuTrainerUI",
        "PySide6",
        "shiboken6",
        "qfluentwidgets",
        "qframelesswindow",
    ]
elif is_gui:
    # 纯 GUI 产物不携带命令行入口、参数解析与各功能 Cli 模块。
    excludes += [
        "NeoJiYuTrainer.Start.Cli",
        "NeoJiYuTrainer.Start.CliEntry",
        "NeoJiYuTrainer.Start.Console",
        "NeoJiYuTrainer.Start.Parser",
        "NeoJiYuTrainer.Start.Service",
        "NeoJiYuTrainer.Shared.Logs.Cli",
        "NeoJiYuTrainer.Features.Classroom.Cli",
        "NeoJiYuTrainer.Features.Command.Cli",
        "NeoJiYuTrainer.Features.Debug.Cli",
        "NeoJiYuTrainer.Features.Device.Cli",
        "NeoJiYuTrainer.Features.Files.Cli",
        "NeoJiYuTrainer.Features.Logs.Cli",
        "NeoJiYuTrainer.Features.Message.Cli",
        "NeoJiYuTrainer.Features.Names.Cli",
        "NeoJiYuTrainer.Features.Scan.Cli",
        "NeoJiYuTrainer.Features.Send.Cli",
        "NeoJiYuTrainer.Features.Settings.Cli",
        "NeoJiYuTrainer.Features.Shell.Cli",
        "NeoJiYuTrainer.Features.Student.Cli",
    ]

a = Analysis(
    [str(entry_script)],
    pathex=[str(root)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pure_names = {
    entry[0] if isinstance(entry, (tuple, list)) else str(entry) for entry in a.pure
}
if is_cli:
    leaked = sorted(
        name
        for name in pure_names
        if name == "NeoJiYuTrainerUI"
        or name.startswith("NeoJiYuTrainerUI.")
        or name.startswith(("PySide6", "shiboken6", "qfluentwidgets", "qframelesswindow"))
    )
    if leaked:
        raise SystemExit("纯 CLI 构建混入界面模块：" + ", ".join(leaked[:8]))
elif is_gui:
    leaked = sorted(
        name
        for name in pure_names
        if name in ("NeoJiYuTrainer.Start.Service", "NeoJiYuTrainer.Start.CliEntry")
        or name.startswith("NeoJiYuTrainer.Start.Cli")
        or name.startswith("NeoJiYuTrainer.Start.Parser")
        or name.startswith("NeoJiYuTrainer.Start.Console")
        or (
            name.startswith("NeoJiYuTrainer.Features.")
            and name.endswith(".Cli")
        )
        or name == "NeoJiYuTrainer.Shared.Logs.Cli"
    )
    if leaked:
        raise SystemExit("纯 GUI 构建混入命令行模块：" + ", ".join(leaked[:8]))
# 用不上的 Qt 组件：软件 OpenGL 渲染器、QML/Quick 运行时、PDF 模块、
# 虚拟键盘，以及只服务于这些模块的插件。界面只用 Widgets，运行期不会
# 加载 QML，也不会显示 PDF。
QT_UNUSED_BINARIES = {
    "opengl32sw.dll",
    "qt6opengl.dll",
    "qt6openglwidgets.dll",
    "qt6pdf.dll",
    "qt6pdfquick.dll",
    "qt6pdfwidgets.dll",
    "qt6qml.dll",
    "qt6qmlmeta.dll",
    "qt6qmlmodels.dll",
    "qt6qmlworkerscript.dll",
    "qt6quick.dll",
    "qt6quickcontrols2.dll",
    "qt6quickparticles.dll",
    "qt6quickshapes.dll",
    "qt6quicktemplates2.dll",
    "qt6virtualkeyboard.dll",
}
QT_UNUSED_PLUGINS = {
    "qdirect2d.dll",
    "qgif.dll",
    "qicns.dll",
    "qminimal.dll",
    "qoffscreen.dll",
    "qpdf.dll",
    "qtga.dll",
    "qtiff.dll",
    "qtuiotouchplugin.dll",
    "qtvirtualkeyboardplugin.dll",
    "qwebp.dll",
}
# Build hosts can expose incompatible ICU DLLs (for example via Poppler).
# PySide6 uses the Windows system ICU DLL; keep unrelated PATH copies out.
ICU_UNUSED = {"icuuc.dll", "icuin.dll", "icudt78.dll", "icuio78.dll"}


def _is_qt_translation(name):
    """判断是否为 Qt 自带翻译文件，这些文件运行期不会被加载。"""
    parts = Path(name).parts
    return "translations" in parts and Path(name).suffix.casefold() == ".qm"


a.binaries = [
    entry
    for entry in a.binaries
    if Path(entry[0]).name.casefold() not in ICU_UNUSED
    and Path(entry[0]).name.casefold() not in QT_UNUSED_BINARIES
    and Path(entry[0]).name.casefold() not in QT_UNUSED_PLUGINS
    and not _is_qt_translation(entry[0])
]
# Qt 翻译由 PyInstaller 的 Qt hook 放进 datas，同样按路径过滤掉。
a.datas = [entry for entry in a.datas if not _is_qt_translation(entry[0])]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=exe_name,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # 完整版与纯 GUI 版使用窗口化子系统，双击不创建控制台窗口；带参数运行时
    # 由 Console.py 把输出接回调用方的控制台。纯 CLI 版直接使用控制台子系统。
    console=is_cli,
    # 不随程序启动请求管理员权限，避免终端启动时另开提升的控制台；
    # 需要管理员权限的操作由用户自行以管理员身份运行，或由目标程序清单触发 UAC，
    # 不再自动启动隐藏助手。
    uac_admin=False,
    icon=str(icon) if icon.exists() else None,
    version=str(version_info) if version_info.exists() else None,
)

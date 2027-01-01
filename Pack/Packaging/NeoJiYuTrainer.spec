# -*- mode: python ; coding: utf-8 -*-
# SPDX-License-Identifier: MIT

import os
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

# pefile 每次关闭 PE 文件都会调用全堆 gc.collect()。PyInstaller 到依赖分类阶段
# 才关闭它，此时 Qt 钩子与 PE 扫描已经付出代价。提前调用其内部开关，失败时保持默认。
try:
    from PyInstaller.depend import bindepend

    bindepend._no_op_pefile_gc()
except (ImportError, AttributeError):
    pass


root = Path(SPECPATH).parent.parent
icon = root / "NeoJiYuTrainer" / "Resources" / "Icons" / "App.ico"
# 界面按逻辑尺寸从这些 PNG 取图标；1024px 只供 README 展示，不随 EXE 打包。
ICON_SIZES = (
    16,
    20,
    24,
    30,
    32,
    36,
    40,
    48,
    60,
    64,
    72,
    80,
    96,
    128,
    256,
    512,
)
assets_dir = root / "Build" / "Assets"
# 并发构建时各目标在独立目录存放可变的变体标记、形态标记与版本资源，
# 许可、构建时间与版本号仍由全部目标共用。
target_assets_dir = Path(os.environ.get("JY_BUILD_ASSET_DIR", str(assets_dir)))
build_time = assets_dir / "build_time.txt"
version_file = assets_dir / "version.txt"
version_info = target_assets_dir / "version_info.txt"
variant_file = target_assets_dir / "variant.txt"
edition_file = target_assets_dir / "edition.txt"
# 构建脚本通过环境变量声明日志变体、产物形态与产物名：
# full 同时含 CLI/GUI，cli 只含命令行且不含 Qt。
variant = os.environ.get("JY_BUILD_VARIANT", "release").strip().lower()
edition = os.environ.get("JY_BUILD_EDITION", "full").strip().lower()
if edition not in ("full", "cli"):
    edition = "full"
is_cli = edition == "cli"
license_directory = assets_dir / "Licenses" / edition
base_names = {
    "full": "NeoJiYuTrainer",
    "cli": "NeoJiYuTrainer_Cli",
}
default_name = base_names[edition] + ("_debug" if variant == "debug" else "")
exe_name = os.environ.get("JY_BUILD_NAME", "").strip() or default_name
entry_scripts = {
    "full": root / "NeoJiYuTrainer" / "__main__.py",
    "cli": root / "NeoJiYuTrainer" / "Start" / "CliEntry.py",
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
if not is_cli:
    datas += [
        (
            str(root / "NeoJiYuTrainer" / "Resources" / "Icons" / f"App-{size}.png"),
            "NeoJiYuTrainer/Resources/Icons",
        )
        for size in ICON_SIZES
    ]
if not icon.is_file():
    raise SystemExit(f"缺少图标文件：{icon}")
for required_asset in (build_time, version_file, variant_file, edition_file):
    if not required_asset.is_file():
        raise SystemExit(f"缺少构建元数据：{required_asset}（请通过 Pack/Build.ps1 构建）")
if variant_file.read_text(encoding="utf-8").strip().casefold() != variant:
    raise SystemExit(f"variant.txt 与 JY_BUILD_VARIANT 不一致：{variant_file}")
if edition_file.read_text(encoding="utf-8").strip().casefold() != edition:
    raise SystemExit(f"edition.txt 与 JY_BUILD_EDITION 不一致：{edition_file}")
if not (license_directory / "Project-MIT.txt").is_file():
    raise SystemExit(f"缺少 {edition} 发布许可文件（请通过 Pack/Build.ps1 构建）")
datas += [
    (str(build_time), "."),
    (str(version_file), "."),
    (str(variant_file), "."),
    (str(edition_file), "."),
    (str(license_directory), "Licenses"),
]
if not is_cli:
    datas += copy_metadata("PySide6")
    datas += copy_metadata("PySide6-Fluent-Widgets")

excludes = [
    # 组件库的亚克力控件要 [full] 里的 scipy/numpy/Pillow/colorthief，
    # 本项目窗口材质由 DWM 绘制，不使用这些控件。排除 image_utils 后，
    # acrylic_label 的 try/except 会把 isAcrylicAvailable 置为 False。
    "qfluentwidgets.common.image_utils",
    # 命令行只使用 rich 的文字、表格、面板与进度条；异常排版、语法高亮、
    # Markdown 和日志适配器仅由函数内或 __main__ 示例的惰性导入进入依赖图，
    # 连同其依赖 pygments 与 markdown-it-py 一起排除，省去数百个未用模块。
    "pygments",
    "rich.traceback",
    "rich.syntax",
    "rich.markdown",
    "rich.logging",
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
# 项目只用 hashlib 做 SHA 校验，运行期不使用 HTTPS/FTP/XML-RPC/XML SAX。
# pathlib 仅在 from_uri 惰性导入 urllib.request；http.client 对 ssl 使用
# try/except ImportError；multiprocessing.connection 仅在 XmlListener/XmlClient
# 中惰性导入 xmlrpc；排除这些模块与对应扩展后面向运行期无功能影响。
# http.server -> http.client 仍需要 email 解析头字段，因此保留全部 email 模块。
excludes += [
    "ssl",
    "urllib.request",
    "urllib.error",
    "urllib.response",
    "http.cookiejar",
    "ftplib",
    "netrc",
    "xml",
    "xml.parsers",
    "xml.parsers.expat",
    "xml.sax",
    "xmlrpc",
    "xmlrpc.client",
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
    optimize=2,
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
# 用不上的 Qt 组件：软件 OpenGL 渲染器、QML/Quick 运行时、PDF 模块、
# 虚拟键盘，以及只服务于这些模块的插件。界面只用 Widgets，运行期不会
# 加载 QML，也不会显示 PDF。qmodernwindowsstyle.dll 提供 Windows 11
# 默认样式，缺少它 Qt 会退回旧样式，因此保留。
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
    # 项目只显示 PNG/SVG/ICO，不加载 JPEG/WBMP 图片。
    "qjpeg.dll",
    "qwbmp.dll",
    # QtNetwork 只用于 QLocalServer 单实例，没有 TLS/HTTPS；本机
    # QSslSocket 的 OpenSSL 后端插件与 schannel/cert-only 均不加载。
    "qopensslbackend.dll",
    "qschannelbackend.dll",
    "qcertonlybackend.dll",
}
# Python 仅 hashlib 需要自带的 libcrypto-3.dll；libssl 与 Qt hook 从构建机
# PATH 误收集的 x64 OpenSSL 副本（以及 _ssl/pyexpat 扩展）都不需要。
UNUSED_OPENSSL_BINARIES = {
    "libcrypto-3-x64.dll",
    "libssl-3-x64.dll",
    "libssl-3.dll",
}
UNUSED_PYTHON_EXTENSIONS = {
    "_ssl.pyd",
    "pyexpat.pyd",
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
    and Path(entry[0]).name.casefold() not in UNUSED_OPENSSL_BINARIES
    and Path(entry[0]).name.casefold() not in UNUSED_PYTHON_EXTENSIONS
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
    # 完整版使用窗口化子系统，双击不创建控制台窗口；带参数运行时由
    # Console.py 把输出接回调用方的控制台。纯 CLI 版直接使用控制台子系统。
    console=is_cli,
    # 不随程序启动请求管理员权限，避免终端启动时另开提升的控制台；
    # 需要管理员权限的操作由用户自行以管理员身份运行，或由目标程序清单触发 UAC，
    # 不再自动启动隐藏助手。
    uac_admin=False,
    icon=str(icon),
    version=str(version_info) if version_info.exists() else None,
)

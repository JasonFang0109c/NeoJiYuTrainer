# 第三方组件源码与重建说明

发布页的“本次构建的项目源码”链接指向对应 EXE 的完整 Git 提交归档，其中包括项目源码、依赖锁文件、EXE 打包脚本和原生组件的构建脚本。完整版同时使用以下上游源码。

| 组件 | 对应源码 |
| --- | --- |
| Qt 6.12.1 | [Qt 官方源码归档](https://download.qt.io/archive/qt/6.12/6.12.1/single/qt-everywhere-src-6.12.1.tar.xz) |
| PySide6、Shiboken 6.12.1 | [Qt for Python 官方源码归档](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz) |
| PySide6-Fluent-Widgets 1.11.3 | [PyPI 源码包](https://pypi.org/project/PySide6-Fluent-Widgets/1.11.3/#files)及[对应提交的源文件](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/d6f5a01f7f3fe285c6900e476349467810267839) |
| PySideSix-Frameless-Window 0.8.2 | [PyPI 源码包](https://pypi.org/project/PySideSix-Frameless-Window/0.8.2/#files)及[对应提交的源文件](https://github.com/zhiyiYo/PyQt-Frameless-Window/tree/fc00919f4915c91a2b6320a8ae7eb1d977ca4f57) |
| CPython 3.14.10 | [Python 官方源码](https://www.python.org/downloads/release/python-31410/) |
| OpenSSL 3.5.9 | [OpenSSL 官方源码](https://github.com/openssl/openssl/tree/openssl-3.5.9) |
| PyInstaller 6.22.3 | [引导程序与构建工具源码](https://github.com/pyinstaller/pyinstaller/tree/v6.22.3) |

在 Windows 上解压项目源码，安装 uv 后在项目根目录执行 `uv sync --locked --no-dev`。要使用自己修改的 LGPL 组件，可在同步后用接口兼容的构建替换 `.venv` 中对应的 Qt、PySide6、Shiboken 或 `qframelesswindow` 包，再执行 `powershell -ExecutionPolicy Bypass -File .\Pack\Build.ps1 -Edition full`，重新组合并运行修改后的库。完整步骤见源码中的 `Docs/Dev/Build.md`。

其余 Python 依赖的版本和上游源码包地址见项目源码中的 `uv.lock`。原生组件的 Rust 依赖版本见两个 `Cargo.lock` 文件，各 crate 的源码入口见同目录的 [Rust.txt](Rust.txt)。Mhook、DisasmLib 的源码及原版权声明随项目源码一起提供。

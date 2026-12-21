# SPDX-License-Identifier: MIT
"""静态资源定位；源码目录与打包目录使用相同的相对路径。"""

import hashlib
import os
import sys
import tempfile
from pathlib import Path


def resource_path(*parts):
    """返回资源的绝对路径，不创建目录或访问用户运行数据。

    Args:
        parts: 相对于 NeoJiYuTrainer/Resources 的路径片段。

    Returns:
        Path: 源码或解包目录中的资源路径。
    """
    bundle_root = getattr(sys, "_MEIPASS", None)
    root = (
        Path(bundle_root) / "NeoJiYuTrainer" / "Resources"
        if bundle_root
        else Path(__file__).resolve().parents[1] / "Resources"
    )
    return root.joinpath(*parts)


def persistent_resource_path(*parts):
    """为会被其他进程加载的打包资源返回可长期访问的副本。"""
    source = resource_path(*parts)
    if not getattr(sys, "frozen", False):
        return source

    content = source.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    executable_directory = Path(sys.executable).resolve().parent
    destination = executable_directory / "NativeCache" / digest / source.name
    if destination.is_file():
        return destination

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent,
            prefix=".resource-",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            temporary_file.write(content)
        os.replace(temporary_path, destination)
    except OSError:
        if not destination.is_file():
            raise
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    return destination

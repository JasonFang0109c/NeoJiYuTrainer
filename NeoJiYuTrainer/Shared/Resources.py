# SPDX-License-Identifier: MIT
"""静态资源定位；源码目录与打包目录使用相同的相对路径。"""

import hashlib
import os
import sys
import tempfile
from pathlib import Path

from NeoJiYuTrainer.Shared.Paths import DATA_DIRECTORY_NAME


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


def _resource_directory_digest(directory):
    """按文件名与内容计算资源目录摘要，相邻文件变化也会换新缓存目录。"""
    digest = hashlib.sha256()
    for path in sorted(item for item in directory.iterdir() if item.is_file()):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def persistent_resource_directory(*parts):
    """为会被其他进程加载的打包资源目录返回可长期访问的副本。

    宿主与 32 位注入器按传入 DLL 的同目录查找相邻组件，必须整批复制，
    不能只复制被点名的那一个文件。

    Args:
        parts: 相对于 NeoJiYuTrainer/Resources 的目录路径片段。

    Returns:
        Path: 源码目录，或打包运行时位于可执行文件同级 Data 目录下的缓存目录。
    """
    source = resource_path(*parts)
    if not getattr(sys, "frozen", False):
        return source

    entries = sorted(item for item in source.iterdir() if item.is_file())
    destination = (
        Path(sys.executable).resolve().parent
        / DATA_DIRECTORY_NAME
        / "NativeCache"
        / _resource_directory_digest(source)
    )
    if all((destination / path.name).is_file() for path in entries):
        return destination

    destination.mkdir(parents=True, exist_ok=True)
    for path in entries:
        target = destination / path.name
        if target.is_file():
            continue
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=destination,
                prefix=".resource-",
                delete=False,
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(path.read_bytes())
            os.replace(temporary_path, target)
            temporary_path = None
        except OSError:
            if not target.is_file():
                raise
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
    return destination


def persistent_resource_path(*parts):
    """为会被其他进程加载的打包资源返回可长期访问的副本。"""
    source = resource_path(*parts)
    if not getattr(sys, "frozen", False):
        return source
    return persistent_resource_directory(*parts[:-1]) / source.name

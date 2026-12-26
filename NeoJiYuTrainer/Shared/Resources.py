# SPDX-License-Identifier: MIT
"""静态资源定位；源码目录与打包目录使用相同的相对路径。"""

import atexit
import hashlib
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from NeoJiYuTrainer.Shared.Paths import DATA_DIRECTORY_NAME
from NeoJiYuTrainer.Shared.Version import runtime_version

NATIVE_CACHE_PREFIX = "NativeCache-"
_NATIVE_CACHE_EXCLUDED_FILES = frozenset({"LICENSE-JiYuTrainer.txt"})
_VERSIONED_CACHE_NAME = re.compile(r"NativeCache-v\d+\.\d+\.\d+[0-9A-Za-z.+-]*")
_DIGEST_CACHE_NAME = re.compile(r"NativeCache-[0-9a-fA-F]{64}")
_COMMIT_SUFFIX = re.compile(r"-[0-9a-fA-F]{7}$")
_TRACKED_CACHES: dict[Path, Path] = {}
_CLEANUP_REGISTERED = False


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


def _cache_entries(directory):
    """列出需要复制到缓存的原生资源文件，排除仅供许可展示的文件。"""
    return sorted(
        item
        for item in directory.iterdir()
        if item.is_file() and item.name not in _NATIVE_CACHE_EXCLUDED_FILES
    )


def _resource_directory_digest(directory):
    """按文件名与内容计算资源目录摘要，相邻文件变化也会换新缓存目录。"""
    digest = hashlib.sha256()
    for path in _cache_entries(directory):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def _drop_excluded_cache_files(directory):
    """删除旧缓存中不应保留的随附文件；删除失败时跳过。"""
    for name in _NATIVE_CACHE_EXCLUDED_FILES:
        try:
            (directory / name).unlink(missing_ok=True)
        except OSError:
            continue


def _file_matches(left, right):
    """判断两个文件内容是否一致；读取失败按不一致处理。"""
    try:
        return (
            left.is_file()
            and left.stat().st_size == right.stat().st_size
            and left.read_bytes() == right.read_bytes()
        )
    except OSError:
        return False


def _cache_matches(directory, entries):
    """判断缓存目录是否已完整包含源目录的同一批文件。"""
    return all(_file_matches(directory / path.name, path) for path in entries)


def _cache_directory_name(version, digest):
    """生成可读的缓存目录名：NativeCache-v<显示版本>，缺少提交后缀时补内容短哈希。"""
    text = str(version).strip().removeprefix("v")
    text = re.sub(r"[^0-9A-Za-z._-]", "-", text) or "unknown"
    name = f"{NATIVE_CACHE_PREFIX}v{text}"
    if not _COMMIT_SUFFIX.search(text):
        name = f"{name}-{digest[:7]}"
    return name


def _cache_destination(parent, version, digest, entries):
    """选择缓存目录；同名目录内容不一致时使用带内容短哈希的目录。"""
    name = _cache_directory_name(version, digest)
    destination = parent / name
    if not destination.exists() or _cache_matches(destination, entries):
        return destination
    suffixed = parent / f"{name}-{digest[:7]}"
    if not suffixed.exists() or _cache_matches(suffixed, entries):
        return suffixed
    return parent / f"{NATIVE_CACHE_PREFIX}{digest}"


def _cleanup_cache_directories(parent, current):
    """删除当前目录之外的本程序旧缓存目录；占用或删除失败时跳过。"""
    try:
        entries = list(parent.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry == current or not entry.is_dir():
            continue
        if not (
            _VERSIONED_CACHE_NAME.fullmatch(entry.name)
            or _DIGEST_CACHE_NAME.fullmatch(entry.name)
        ):
            continue
        try:
            shutil.rmtree(entry)
        except OSError:
            continue


def _register_exit_cleanup(parent, current):
    """记录当前缓存目录，并在进程正常退出时清理其他旧目录。"""
    global _CLEANUP_REGISTERED
    _TRACKED_CACHES[parent] = current
    if not _CLEANUP_REGISTERED:
        atexit.register(_cleanup_tracked_caches)
        _CLEANUP_REGISTERED = True


def _cleanup_tracked_caches():
    """退出清理入口：保留本次使用的缓存目录，删除其余旧缓存。"""
    for parent, current in list(_TRACKED_CACHES.items()):
        _cleanup_cache_directories(parent, current)


def _cache_layout(source):
    """返回原生资源文件清单、数据目录和当前缓存目录。"""
    entries = _cache_entries(source)
    digest = _resource_directory_digest(source)
    parent = Path(sys.executable).resolve().parent / DATA_DIRECTORY_NAME
    destination = _cache_destination(parent, runtime_version(), digest, entries)
    return entries, parent, destination


def persistent_resource_directory(*parts):
    """为会被其他进程加载的打包资源目录返回可长期访问的副本。

    宿主与 32 位注入器按传入 DLL 的同目录查找相邻组件，必须整批复制，
    不能只复制被点名的那一个文件。打包后的缓存目录直接位于 Data 下，
    名称为 ``NativeCache-v<显示版本>``，正式版另补内容短哈希；启动和
    退出时都会清理不属于当前版本的旧缓存目录。

    Args:
        parts: 相对于 NeoJiYuTrainer/Resources 的目录路径片段。

    Returns:
        Path: 源码目录，或打包运行时位于可执行文件同级 Data 目录下的缓存目录。
    """

    source = resource_path(*parts)
    if not getattr(sys, "frozen", False):
        return source

    entries, parent, destination = _cache_layout(source)
    _cleanup_cache_directories(parent, destination)
    _register_exit_cleanup(parent, destination)
    _drop_excluded_cache_files(destination)
    if _cache_matches(destination, entries):
        return destination

    destination.mkdir(parents=True, exist_ok=True)
    for path in entries:
        target = destination / path.name
        if _file_matches(target, path):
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
            if not _file_matches(target, path):
                raise
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
    return destination


def cleanup_native_cache():
    """启动时清理旧缓存目录并登记退出清理；不创建缓存副本。"""
    if not getattr(sys, "frozen", False):
        return
    try:
        _entries, parent, destination = _cache_layout(resource_path("Native"))
    except OSError:
        return
    _cleanup_cache_directories(parent, destination)
    _register_exit_cleanup(parent, destination)
    _drop_excluded_cache_files(destination)


def persistent_resource_path(*parts):
    """为会被其他进程加载的打包资源返回可长期访问的副本。"""
    source = resource_path(*parts)
    if not getattr(sys, "frozen", False):
        return source
    return persistent_resource_directory(*parts[:-1]) / source.name

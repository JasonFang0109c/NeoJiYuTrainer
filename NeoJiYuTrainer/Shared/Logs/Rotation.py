# SPDX-License-Identifier: MIT
"""日志文件轮转：单个文件超过上限后改名成 ``-old1.log``，旧备份依次后移。

备份从新到旧命名为 ``-old1.log``、``-old2.log``……数字越大越旧，最多保留
``LOG_BACKUP_COUNT`` 份。每次轮转丢弃最旧的一份，避免长期运行占满磁盘。
"""

from pathlib import Path

# 5 MB 足够放几十万行普通记录；保留 5 份备份，连同当前文件约 30 MB 上限。
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 5


def backup_path(path, index=1):
    """返回第 ``index`` 份旧日志的路径，例如 ``Runtime.log`` → ``Runtime-old1.log``。

    Args:
        path: 当前日志文件路径。
        index: 备份序号，从 1 开始，数字越大越旧。

    Returns:
        Path: 备份文件路径。
    """
    path = Path(path)
    return path.with_name("%s-old%d.log" % (path.stem, index))


def backup_paths(path):
    """按从新到旧返回全部备份路径。"""
    return [backup_path(path, index) for index in range(1, LOG_BACKUP_COUNT + 1)]


def rotate_if_needed(path, force=False):
    """在文件超过上限时把它移到 ``<文件名>-old1.log``。

    调用方必须先关闭自己持有的写入句柄；旧备份依次后移一位，最旧的一份
    丢弃。轮转失败（例如文件仍被其他实例占用）时保持原文件不动，由调用方
    继续追加。

    Args:
        path: 日志文件路径。
        force: 为真时不看大小直接轮转，供测试使用。

    Returns:
        bool: 发生轮转返回 True。
    """
    if path is None:
        return False
    path = Path(path)
    if not force:
        try:
            if path.stat().st_size < LOG_MAX_BYTES:
                return False
        except OSError:
            return False
    try:
        backup_path(path, LOG_BACKUP_COUNT).unlink(missing_ok=True)
        for index in range(LOG_BACKUP_COUNT - 1, 0, -1):
            previous = backup_path(path, index)
            if previous.exists():
                previous.replace(backup_path(path, index + 1))
        path.replace(backup_path(path, 1))
    except OSError:
        return False
    return True

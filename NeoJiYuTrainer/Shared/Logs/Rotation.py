"""日志文件轮转：单个文件超过上限后改名为 ``.1``，新文件从空开始。"""

from pathlib import Path

# 5 MB 足够放几十万行普通记录；只保留一个备份，避免长期运行占满学生机磁盘。
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_SUFFIX = ".1"


def rotate_if_needed(path, force=False):
    """在文件超过上限时把它移到 ``<文件名>.1``。

    调用方必须先关闭自己持有的写入句柄；轮转失败（例如文件仍被其他实例
    占用）时保持原文件不动，由调用方继续追加。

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
    backup = Path(str(path) + LOG_BACKUP_SUFFIX)
    try:
        backup.unlink(missing_ok=True)
        path.replace(backup)
    except OSError:
        return False
    return True

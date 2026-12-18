# SPDX-License-Identifier: MIT
"""核心模块的轻量日志出口。

网络、文件、终端、扫描等业务代码不直接依赖界面或命令行日志对象：这里只
保存一个回调，界面启动后把它接到 ``LogStore``，命令行接到 ``CliLog``。阈值
由接收方决定：界面可以按设置页动态调整，命令行按构建变体固定；没有接收方
时直接返回。
"""

import sys
import threading
import traceback
from contextlib import suppress

_sink = None
_lock = threading.Lock()


def set_sink(sink):
    """设置日志接收方；传 ``None`` 关闭输出。

    Args:
        sink: 接收 ``(level, category, message, details, logger_name,
            line_number)`` 六个参数的可调用对象。
    """
    global _sink
    with _lock:
        _sink = sink


def clear_sink(sink):
    """仅在当前接收方仍是 ``sink`` 时解除，避免误关别的日志库。"""
    global _sink
    with _lock:
        if _sink == sink:
            _sink = None


def emit(level, category, message, details="", skip=2):
    """向接收方写一条记录。

    Args:
        level: ``DEBUG``、``INFO``、``WARNING`` 或 ``ERROR``。
        category: 功能分类，与界面日志的分类一致。
        message: 日志正文。
        details: 附加上下文。
        skip: 计算调用位置时跳过的栈帧数。
    """
    sink = _sink
    if sink is None:
        return
    try:
        frame = sys._getframe(skip)
        logger_name = "%s.%s" % (
            frame.f_globals.get("__name__", "NeoJiYuTrainer"),
            frame.f_code.co_name,
        )
        line_number = frame.f_lineno
    except AttributeError, ValueError:
        logger_name, line_number = "NeoJiYuTrainer", 0
    with suppress(Exception):
        sink(level, category, message, details, logger_name, line_number)


def debug(category, message, details=""):
    """记录调试细节：目标、端口、轮次、耗时与中间结果。"""
    emit("DEBUG", category, message, details, skip=2)


def info(category, message, details=""):
    """记录关键节点：任务开始、完成与结果。"""
    emit("INFO", category, message, details, skip=2)


def warning(category, message, details=""):
    """记录可恢复的问题：目标未响应、通道不可用。"""
    emit("WARNING", category, message, details, skip=2)


def error(category, message, details=""):
    """记录失败：任务异常结束。"""
    emit("ERROR", category, message, details, skip=2)


def exception(category, message, error=None, details=""):
    """记录失败并附带异常堆栈，便于仅凭日志定位异常类型与出错位置。

    Args:
        category: 功能分类。
        message: 失败摘要。
        error: 捕获到的异常对象；为空时取当前线程正在处理的异常。
        details: 附加上下文，写在堆栈之前。
    """
    if error is None:
        error = sys.exc_info()[1]
    if error is not None:
        trace = "".join(
            traceback.format_exception(type(error), error, error.__traceback__)
        ).rstrip()
    else:
        trace = traceback.format_exc().rstrip()
        if trace == "NoneType: None":
            trace = ""
    text = str(details or "").rstrip()
    if trace:
        text = ("%s\n%s" % (text, trace)) if text else trace
    emit("ERROR", category, message, text, skip=2)

# SPDX-License-Identifier: MIT
"""消息输入读取。"""

import sys


def read_message(arguments):
    """读取消息文本：优先使用 `--msg`，其次读取 `--msg-file`（`-` 表示标准输入）。"""
    message = getattr(arguments, "msg", None)
    if message is not None:
        return message
    msg_file = getattr(arguments, "msg_file", None)
    if msg_file is None:
        return ""
    if msg_file == "-":
        stream = sys.stdin
        if stream is None:
            raise ValueError("当前没有标准输入，无法读取消息")
        buffer = getattr(stream, "buffer", None)
        if buffer is not None:
            try:
                data = buffer.read()
            except OSError as error:
                raise ValueError("读取标准输入失败：%s" % error) from error
            try:
                return data.decode("utf-8-sig")
            except UnicodeDecodeError as error:
                raise ValueError("标准输入不是有效的 UTF-8 文本") from error
        try:
            return stream.read()
        except (AttributeError, OSError, UnicodeError) as error:
            raise ValueError("读取标准输入失败：%s" % error) from error
    with open(msg_file, encoding="utf-8-sig", newline="") as message_file:
        return message_file.read()

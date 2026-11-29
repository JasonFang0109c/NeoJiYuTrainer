"""注入 DLL 窗口通道的单元测试。

这里只验证桌面端这一侧的打包与解析：结构体布局必须与
``NeoJiYuTrainerHooks/NeoJiYuTrainerHooks.h`` 一致，导出调用的名字与开关位不能写错。
真正的窗口枚举与修改在有学生端的机器上才会发生。
"""

import ctypes
import unittest
from unittest import mock

from NeoJiYuTrainer.Features.Classroom import Windows as windows


def _fake_channel(pid=42):
    """造一个不碰真实共享内存的通道对象。"""
    channel = object.__new__(windows.WindowChannel)
    channel.pid = pid
    channel.name = windows.window_channel_name(pid)
    channel.handle = None
    channel.close = lambda: None
    channel.buffer = ctypes.create_string_buffer(windows.WINDOW_SHARED_SIZE)
    channel.view = ctypes.addressof(channel.buffer)
    channel.header = ctypes.cast(
        channel.view, ctypes.POINTER(windows._WindowHeader)
    ).contents
    return channel


def _write_record(channel, index, **fields):
    record = windows._WindowRecord()
    record.hwnd = fields.get("hwnd", 0x1000 + index)
    record.title = fields.get("title", "屏幕广播窗口")
    record.kind = fields.get("kind", 1)
    record.visible = int(fields.get("visible", True))
    record.fullscreen = int(fields.get("fullscreen", False))
    record.topmost = int(fields.get("topmost", False))
    record.sizable = int(fields.get("sizable", True))
    ctypes.memmove(
        channel.view + windows.WINDOW_HEADER_SIZE + index * windows.WINDOW_RECORD_SIZE,
        ctypes.byref(record),
        windows.WINDOW_RECORD_SIZE,
    )


class LayoutTests(unittest.TestCase):
    def test_record_layout_matches_the_c_header(self):
        self.assertEqual(windows.WINDOW_RECORD_SIZE, 288)
        self.assertEqual(windows._WindowRecord.hwnd.offset, 0, "hwnd 必须是第一个字段")
        self.assertEqual(windows._WindowRecord.title.offset, 8)
        self.assertEqual(windows._WindowRecord.kind.offset, 264)
        self.assertEqual(windows._WindowRecord.sizable.offset, 280)

    def test_header_and_shared_size_match_the_c_header(self):
        self.assertEqual(ctypes.sizeof(windows._WindowHeader), 28)
        self.assertEqual(windows.WINDOW_HEADER_SIZE, 28)
        self.assertEqual(
            windows.WINDOW_SHARED_SIZE,
            28 + 32 * windows.WINDOW_RECORD_SIZE,
        )

    def test_channel_name_uses_local_namespace(self):
        self.assertEqual(
            windows.window_channel_name(1234), "Local\\JiyuGuardWindow_1234"
        )
        self.assertEqual(windows.window_channel_name("42"), "Local\\JiyuGuardWindow_42")


class ChannelTests(unittest.TestCase):
    def test_options_and_switches_are_written_as_zero_or_one(self):
        channel = _fake_channel()
        channel.set_options(True, False, False)
        channel.set_topmost(True)
        channel.set_fake_full(False)
        self.assertEqual(channel.header.allow_top, 1)
        self.assertEqual(channel.header.hide_black, 0)
        self.assertEqual(channel.header.include_fullscreen, 0)
        self.assertEqual(channel.header.topmost, 1)
        self.assertEqual(channel.header.fake_full, 0)

    def test_records_reads_kind_names_and_flags(self):
        channel = _fake_channel()
        _write_record(channel, 0, hwnd=0x11, kind=1, fullscreen=True, topmost=True)
        _write_record(channel, 1, hwnd=0x22, title="BlackScreen Window", kind=2)
        _write_record(channel, 2, hwnd=0x33, kind=3)
        channel.header.count = 3
        items = channel.records()
        self.assertEqual([item["hwnd"] for item in items], [0x11, 0x22, 0x33])
        self.assertEqual(
            [item["kind"] for item in items],
            [windows.KIND_BROADCAST, windows.KIND_BLACK, windows.KIND_FULLSCREEN],
        )
        self.assertTrue(items[0]["fullscreen"])
        self.assertTrue(items[0]["topmost"])
        self.assertEqual(items[1]["title"], "BlackScreen Window")
        self.assertTrue(all(item["pid"] == 42 for item in items))

    def test_records_clamps_count_to_the_capacity(self):
        channel = _fake_channel()
        channel.header.count = 99
        self.assertEqual(len(channel.records()), windows.WINDOW_RECORD_LIMIT)

    def test_records_handles_a_negative_count(self):
        channel = _fake_channel()
        channel.header.count = -1
        self.assertEqual(channel.records(), [])

    def test_unknown_kind_falls_back_to_empty_string(self):
        channel = _fake_channel()
        _write_record(channel, 0, kind=9)
        channel.header.count = 1
        self.assertEqual(channel.records()[0]["kind"], "")


class ExportTests(unittest.TestCase):
    def test_dll_snapshot_writes_options_then_calls_refresh(self):
        channel = _fake_channel()
        session = mock.Mock()
        with (
            mock.patch.object(windows, "WindowChannel", return_value=channel),
            mock.patch.object(windows, "call_export", return_value=2) as call,
        ):
            result = windows.dll_snapshot(session, 42, True, False)
        call.assert_called_once_with(session, "JiyuWindowRefresh")
        self.assertEqual(channel.header.allow_top, 1)
        self.assertEqual(result, [])

    def test_dll_repair_returns_the_change_count(self):
        channel = _fake_channel()
        session = mock.Mock()
        with (
            mock.patch.object(windows, "WindowChannel", return_value=channel),
            mock.patch.object(windows, "call_export", return_value=3) as call,
        ):
            changed = windows.dll_repair(session, 42, False, True)
        call.assert_called_once_with(session, "JiyuWindowRepair")
        self.assertEqual(changed, 3)
        self.assertEqual(channel.header.hide_black, 1)

    def test_dll_set_topmost_and_fake_full_use_their_switches(self):
        channel = _fake_channel()
        session = mock.Mock()
        with (
            mock.patch.object(windows, "WindowChannel", return_value=channel),
            mock.patch.object(windows, "call_export", return_value=1) as call,
        ):
            windows.dll_set_topmost(session, 42, True, True, True)
            self.assertEqual(channel.header.topmost, 1)
            windows.dll_set_fake_full(session, 42, False, True, True)
            self.assertEqual(channel.header.fake_full, 0)
        self.assertEqual(
            [item.args[1] for item in call.call_args_list],
            ["JiyuWindowSetTopmost", "JiyuWindowSetFakeFull"],
        )

    def test_call_export_uses_the_session_remote_process(self):
        session = mock.Mock()
        session.module = 0x400000
        session.dll_path = "GuardX64.dll"
        session.process.call_export.return_value = 5
        self.assertEqual(windows.call_export(session, "JiyuWindowRepair"), 5)
        session.process.call_export.assert_called_once_with(
            0x400000, "GuardX64.dll", "JiyuWindowRepair"
        )


if __name__ == "__main__":
    unittest.main()

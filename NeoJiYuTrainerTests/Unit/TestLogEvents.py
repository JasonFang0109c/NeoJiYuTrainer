# SPDX-License-Identifier: MIT
"""Structured log event, file storage, retention and compatibility tests."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.Shared.Logs import Events, Files, Reader


def _record(factory, message, *, level="INFO", category="测试", **fields):
    return factory.create(level, category, message, **fields)


class EventFactoryTests(unittest.TestCase):
    def test_record_has_stable_fields_and_utc_timestamp(self):
        factory = Events.EventFactory("gui")
        record = _record(factory, "你好", event="test.created")

        self.assertEqual(record["v"], 1)
        self.assertEqual(record["source"], "gui")
        self.assertEqual(record["pid"], os.getpid())
        self.assertRegex(record["ts"], r"Z$")
        self.assertEqual(record["seq"], 1)
        self.assertEqual(record["event"], "test.created")
        self.assertEqual(_record(factory, "另一个")["seq"], 2)

    def test_levels_and_legacy_markers_are_normalized(self):
        for incoming, expected in (
            ("D", "DEBUG"),
            ("I", "INFO"),
            ("W", "WARNING"),
            ("E", "ERROR"),
        ):
            self.assertEqual(Events.normalize_level(incoming), expected)

    def test_render_text_includes_details_error_and_attributes(self):
        factory = Events.EventFactory("gui")
        record = factory.create(
            "ERROR",
            "测试",
            "操作失败",
            "额外详情",
            event="test.failed",
            attrs={"code": 7},
            error={"type": "ValueError", "stacktrace": "ValueError: bad"},
        )

        rendered = Events.render_text(record)
        self.assertIn("操作失败", rendered)
        self.assertIn("额外详情", rendered)
        self.assertIn("ValueError: bad", rendered)
        self.assertIn('"code": 7', rendered)


class JsonlWriterTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def _writer(self, source="gui", pid=None):
        factory = Events.EventFactory(source)
        if pid is not None:
            factory.pid = pid
        return Files.EventWriter(self.directory, source, factory=factory)

    def test_writer_uses_pid_name_utf8_without_bom_and_one_json_value_per_line(self):
        writer = self._writer(pid=4321)
        self.addCleanup(writer.close)
        record = writer.factory.create(
            "INFO", "测试", '中文、引号 " 与换行', "第一行\n第二行"
        )

        self.assertEqual(writer.path.name, "Runtime-4321.jsonl")
        self.assertTrue(writer.append(record))
        data = writer.path.read_bytes()
        self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
        lines = data.decode("utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        parsed = json.loads(lines[0])
        self.assertEqual(parsed["message"], record["message"])
        self.assertEqual(parsed["details"], "第一行\n第二行")

    def test_writer_truncates_oversized_records_and_marks_them(self):
        writer = self._writer()
        self.addCleanup(writer.close)
        record = writer.factory.create("ERROR", "测试", "失败", "x" * 100_000)

        self.assertTrue(writer.append(record))
        line = writer.path.read_bytes().splitlines()[0]
        self.assertLessEqual(len(line) + 1, Files.MAX_RECORD_BYTES)
        parsed = json.loads(line)
        self.assertTrue(parsed["truncated"])

    def test_same_process_source_file_has_one_exclusive_writer(self):
        first = self._writer("net")
        second = self._writer("net")
        self.addCleanup(first.close)
        self.addCleanup(second.close)

        self.assertTrue(first.locked)
        self.assertFalse(second.locked)
        first.close()
        replacement = self._writer("net")
        self.addCleanup(replacement.close)
        self.assertTrue(replacement.locked)

    def test_rotation_happens_before_append_and_keeps_five_backups(self):
        writer = self._writer("cli")
        self.addCleanup(writer.close)
        with patch.object(Files, "LOG_MAX_BYTES", 1):
            first = writer.factory.create("INFO", "测试", "一")
            second = writer.factory.create("INFO", "测试", "二")
            self.assertTrue(writer.append(first))
            self.assertTrue(writer.append(second))

        backup = self.directory / (writer.path.stem + "-old1.jsonl")
        self.assertTrue(backup.is_file())
        self.assertEqual(
            json.loads(backup.read_text(encoding="utf-8").splitlines()[0])["message"],
            "一",
        )
        self.assertEqual(
            json.loads(writer.path.read_text(encoding="utf-8").splitlines()[0])[
                "message"
            ],
            "二",
        )

    def test_retention_removes_only_inactive_new_format_groups(self):
        old = self.directory / "Runtime-12345.jsonl"
        old.write_text("{}\n", encoding="utf-8")
        writer = self._writer("net")
        self.addCleanup(writer.close)

        with patch.object(Files, "LOG_DIRECTORY_MAX_BYTES", 1):
            self.assertTrue(
                writer.append(writer.factory.create("INFO", "测试", "活动文件"))
            )

        self.assertFalse(old.exists())
        self.assertTrue(writer.path.is_file())

    def test_remove_preserves_unrelated_temp_and_unreadable_bytes(self):
        writer = self._writer()
        self.addCleanup(writer.close)
        record = writer.factory.create("ERROR", "测试", "选中记录")
        self.assertTrue(writer.append(record))
        unrelated = writer.path.with_name(writer.path.name + ".tmp")
        unrelated.write_bytes(b"do not overwrite")
        malformed = b'{"pid":"broken"}\r\n\xff\r\n{"partial":'
        with writer.path.open("ab") as stream:
            stream.write(malformed)
        self.assertEqual(writer.remove([Events.record_key(record)]), 1)
        self.assertEqual(writer.path.read_bytes(), malformed)
        self.assertEqual(unrelated.read_bytes(), b"do not overwrite")

    def test_unrelated_jsonl_does_not_trigger_log_reclamation(self):
        inactive = self.directory / "Runtime-12345.jsonl"
        inactive.write_bytes(b"{}\n")
        (self.directory / "report.jsonl").write_bytes(b"x" * 4096)
        writer = self._writer("cli")
        self.addCleanup(writer.close)
        with patch.object(Files, "LOG_DIRECTORY_MAX_BYTES", 2048):
            self.assertTrue(
                writer.append(writer.factory.create("INFO", "测试", "当前"))
            )
        self.assertEqual(inactive.read_bytes(), b"{}\n")

    def test_log_file_alias_does_not_modify_an_unrelated_document(self):
        writer = self._writer()
        self.addCleanup(writer.close)
        other = self.directory / "document.txt"
        other.write_bytes(b"private document")
        try:
            writer.path.hardlink_to(other)
        except OSError as error:
            self.skipTest(str(error))
        row = writer.factory.create("INFO", "测试", "诊断")
        self.assertFalse(writer.append(row))
        self.assertEqual(other.read_bytes(), b"private document")

    def test_retention_skips_a_file_replaced_between_scan_and_lock(self):
        closed = self.directory / "Runtime-123.jsonl"
        closed.write_bytes(b"original")
        writer = self._writer("cli")
        self.addCleanup(writer.close)
        real_lock = Files.LogFileLock

        def acquire(path, **options):
            if path == closed:
                closed.write_bytes(b"new run, not part of the snapshot")
            return real_lock(path, **options)

        with (
            patch.object(Files, "LOG_DIRECTORY_MAX_BYTES", 1),
            patch.object(Files, "LogFileLock", side_effect=acquire),
        ):
            self.assertTrue(
                writer.append(writer.factory.create("INFO", "测试", "当前"))
            )
        self.assertEqual(closed.read_bytes(), b"new run, not part of the snapshot")

    def test_invalid_export_text_keeps_existing_file(self):
        target = self.directory / "report.txt"
        target.write_bytes(b"prior")
        with self.assertRaises(UnicodeError):
            Files.save_export(self.directory, target, "\ud800")
        self.assertEqual(target.read_bytes(), b"prior")

    def test_export_rejects_protected_names_and_preserves_contents(self):
        for name in (
            "Runtime-12.jsonl",
            "Fatal-12.log",
            "Cli-9-old1.jsonl",
            "Net-3.jsonl.lock",
            "existing.jsonl",
            "Pending.txt",
        ):
            with self.subTest(name=name):
                target = self.directory / name
                target.write_bytes(b"unchanged")
                with self.assertRaises(PermissionError):
                    Files.save_export(self.directory, target, "new content")
                self.assertEqual(target.read_bytes(), b"unchanged")

    def test_mutation_rejects_broad_sources_and_preserves_user_files(self):
        data = self.directory / "Runtime-142.jsonl"
        data.write_bytes(b"original")
        for name in ("all", "fatal", "unknown"):
            with self.subTest(source=name), self.assertRaises(ValueError):
                Files.mutate_group(self.directory, name, "clear")
        self.assertEqual(data.read_bytes(), b"original")

    def test_rotation_failure_preserves_oldest_backup_if_previous_is_busy(self):
        writer = self._writer()
        self.addCleanup(writer.close)
        paths = Files._family_files(writer.path)
        for index, path in enumerate(paths):
            path.write_bytes(str(index).encode())
        with (
            patch.object(Files, "LOG_MAX_BYTES", 1),
            patch.object(Path, "replace", side_effect=PermissionError),
        ):
            self.assertFalse(
                writer.append(writer.factory.create("INFO", "测试", "不能写"))
            )
        self.assertEqual(
            [p.read_bytes() for p in paths], [str(i).encode() for i in range(6)]
        )


class LogReaderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def test_bad_optional_fields_and_deep_json_do_not_break_other_rows(self):
        path = self.directory / "Runtime-12.jsonl"
        path.write_text(
            '{"thread_id":"bad","line_number":{},"pid":1e500,"message":"脏字段"}\n'
            + "[" * 2000
            + "]" * 2000
            + "\n"
            + '{"message":"后续有效记录","logger_name":"sample","line_number":32}\n',
            encoding="utf-8",
        )
        records = list(Reader.iter_records(self.directory, "gui"))
        self.assertEqual(
            [item["message"] for item in records], ["脏字段", "后续有效记录"]
        )
        self.assertEqual(records[0]["thread_id"], 0)
        self.assertEqual(records[0]["line_number"], 0)
        self.assertEqual(records[0]["pid"], 12)
        self.assertIn(":32", Events.render_text(records[1]))

    def test_reads_all_legacy_native_sources_and_old_backups_read_only(self):
        sources = {
            "Runtime.log": (
                "2026-01-01 00:00:00.000 [1] [MainThread] WARNING "
                "NeoJiYuTrainer.Test:1 - [设置] GUI旧记录\n"
                "    旧详情\n"
            ),
            "Cli.log": (
                "2026-01-01 00:00:01.000 [2] [MainThread] ERROR "
                "NeoJiYuTrainer.Test:2 - [命令行] CLI旧记录\n"
            ),
            "Host.log": "[2026-01-01 00:00:02.000] [W] Host旧记录\n",
            "Net.log": "[2026-01-01 00:00:03.000] [7] [E] Net旧记录\n",
            "Guard-8.log": "2026-01-01 00:00:04.000 [8] [I] Guard旧记录\r\n",
            "Runtime-old1.log": (
                "2026-01-01 00:00:05.000 [1] [MainThread] INFO "
                "NeoJiYuTrainer.Test:3 - [设置] 备份旧记录\n"
            ),
        }
        for filename, text in sources.items():
            (self.directory / filename).write_text(text, encoding="utf-8")

        current_only = list(Reader.iter_records(self.directory, "all"))
        self.assertNotIn(
            "备份旧记录", " ".join(record["message"] for record in current_only)
        )

        before = {path.name: path.read_bytes() for path in self.directory.iterdir()}
        with_backups = list(
            Reader.iter_records(self.directory, "all", include_backups=True)
        )
        messages = {record["message"] for record in with_backups}
        self.assertTrue(
            {
                "GUI旧记录",
                "CLI旧记录",
                "Host旧记录",
                "Net旧记录",
                "Guard旧记录",
                "备份旧记录",
            }.issubset(messages)
        )
        levels = {record["source"]: record["level"] for record in with_backups}
        self.assertEqual(levels["host"], "WARNING")
        self.assertEqual(levels["net"], "ERROR")
        self.assertEqual(levels["guard"], "INFO")
        gui_record = next(
            record for record in with_backups if record["message"] == "GUI旧记录"
        )
        self.assertIn("旧详情", gui_record["details"])
        self.assertEqual(
            before, {path.name: path.read_bytes() for path in self.directory.iterdir()}
        )

    def test_reads_old_line_json_and_text_mixed_in_one_legacy_file(self):
        path = self.directory / "Runtime.log"
        early_json = {
            "time": "2026-01-01T00:00:00+00:00",
            "category": "设置",
            "level": "INFO",
            "message": "旧JSON行",
            "pid": 9,
        }
        text = (
            json.dumps(early_json, ensure_ascii=False)
            + "\n"
            + "2026-01-01 00:00:01.000 [1] [MainThread] ERROR "
            + "NeoJiYuTrainer.Test:1 - [设置] 旧文本行\n"
        )
        path.write_text(text, encoding="utf-8")

        records = list(Reader.iter_records(self.directory, "gui"))
        self.assertEqual(
            {record["message"] for record in records}, {"旧JSON行", "旧文本行"}
        )
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_skips_partial_jsonl_tail_and_ignores_fatal_startup_only_file(self):
        writer = Files.EventWriter(self.directory, "host")
        self.addCleanup(writer.close)
        self.assertTrue(
            writer.append(writer.factory.create("INFO", "宿主", "有效记录"))
        )
        writer.close()
        with writer.path.open("ab") as handle:
            handle.write(b'{"v":1,"partial":')
        fatal = self.directory / "Fatal-12345.log"
        fatal.write_text(
            "===== 进程启动 2026-01-01T00:00:00+00:00 pid=12345 run_id=test =====\n",
            encoding="utf-8",
        )

        records = list(Reader.iter_records(self.directory, "all"))
        self.assertEqual([record["message"] for record in records], ["有效记录"])

    def test_fatal_source_only_exposes_real_fault_markers(self):
        fatal = self.directory / "Fatal-12345.log"
        fatal.write_text(
            "===== 进程启动 2026-01-01T00:00:00+00:00 pid=12345 run_id=run-a =====\n"
            "Fatal Python error: synthetic fault\nStack frame\n",
            encoding="utf-8",
        )

        records = list(Reader.iter_records(self.directory, "fatal"))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["pid"], 12345)
        self.assertEqual(records[0]["run_id"], "run-a")
        self.assertEqual(records[0]["level"], "ERROR")
        self.assertIn("Stack frame", records[0]["details"])

    def test_recent_records_keeps_only_chronologically_latest_records(self):
        writer = Files.EventWriter(self.directory, "cli")
        self.addCleanup(writer.close)
        for index in range(10):
            record = writer.factory.create("INFO", "测试", "记录%d" % index)
            record["ts"] = "2026-01-01T00:00:%02d.000Z" % index
            self.assertTrue(writer.append(record))
        writer.close()

        records = Reader.recent_records(self.directory, "cli", limit=3)
        self.assertEqual(
            [record["message"] for record in records], ["记录7", "记录8", "记录9"]
        )

    def test_mutation_skips_active_group_and_clears_closed_jsonl(self):
        writer = Files.EventWriter(self.directory, "cli")
        record = writer.factory.create("INFO", "命令行", "待清理")
        self.assertTrue(writer.append(record))

        changed, skipped = Files.mutate_group(self.directory, "cli", "clear")
        self.assertEqual(changed, 0)
        self.assertEqual(skipped, (str(os.getpid()),))
        self.assertTrue(writer.path.exists())

        writer.close()
        changed, skipped = Files.mutate_group(self.directory, "cli", "clear")
        self.assertEqual(changed, 1)
        self.assertEqual(skipped, ())
        self.assertFalse(writer.path.exists())


if __name__ == "__main__":
    unittest.main()

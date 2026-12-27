# SPDX-License-Identifier: MIT
"""核心模块日志出口与等级规范化测试。"""

import json
import tempfile
import unittest
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.Shared.Logs import Levels, Rotation, Runtime
from NeoJiYuTrainer.Shared.Settings import SettingsStore


class LevelTests(unittest.TestCase):
    def test_aliases_are_normalized(self):
        self.assertEqual(Levels.normalize("warn"), "WARNING")
        self.assertEqual(Levels.normalize("ERR"), "ERROR")
        self.assertEqual(Levels.normalize("trace"), "DEBUG")

    def test_unknown_level_raises(self):
        with self.assertRaises(ValueError):
            Levels.normalize("LOUD")

    def test_normal_build_defaults_to_info_and_debug_build_is_forced(self):
        if Levels.FORCED_LEVEL:
            self.assertEqual(Levels.configured_minimum_level("unused"), "DEBUG")
        else:
            with tempfile.TemporaryDirectory() as directory:
                self.assertEqual(Levels.configured_minimum_level(directory), "INFO")

    def test_configured_level_is_read_from_shared_settings(self):
        if Levels.FORCED_LEVEL:
            self.skipTest("调试版本固定为 DEBUG")
        with tempfile.TemporaryDirectory() as directory:
            settings = SettingsStore(Path(directory) / "NeoJiYuTrainer.ini")
            settings.set_value("core/app/log_level", "ERROR")
            settings.sync()
            self.assertEqual(Levels.configured_minimum_level(directory), "ERROR")


class RuntimeTests(unittest.TestCase):
    def tearDown(self):
        Runtime.set_sink(None)

    def test_messages_reach_the_sink_with_caller_location(self):
        received = []
        Runtime.set_sink(
            lambda level, category, message, details, name, line: received.append(
                (level, category, message, details, name, line)
            )
        )
        Runtime.warning("测试", "hello", "details")
        self.assertEqual(received[0][:4], ("WARNING", "测试", "hello", "details"))
        self.assertIn(
            "test_messages_reach_the_sink_with_caller_location", received[0][4]
        )
        self.assertGreater(received[0][5], 0)

    def test_exception_appends_traceback_to_details(self):
        received = []
        Runtime.set_sink(
            lambda level, category, message, details, name, line: received.append(
                (level, category, message, details, name)
            )
        )
        try:
            raise ValueError("boom")
        except ValueError as error:
            Runtime.exception("测试", "操作失败", error, "上下文")

        self.assertEqual(received[0][0], "ERROR")
        self.assertEqual(received[0][1], "测试")
        self.assertEqual(received[0][2], "操作失败")
        self.assertIn("上下文", received[0][3])
        self.assertIn("ValueError: boom", received[0][3])
        self.assertIn("test_exception_appends_traceback_to_details", received[0][3])

    def test_without_sink_does_nothing(self):
        Runtime.set_sink(None)
        Runtime.info("测试", "dropped")

    def test_sink_decides_threshold_instead_of_static_level(self):
        received = []
        Runtime.set_sink(lambda level, *args: received.append(level))
        # 静态默认等级不决定运行时接收器的等级，界面可以动态改为 INFO，
        # 核心模块的 INFO 记录仍应交给接收方。
        Runtime.info("测试", "visible")
        self.assertEqual(received, ["INFO"])


class CliLogTests(unittest.TestCase):
    def tearDown(self):
        cli_log.configure(None)

    def test_explicit_location_is_written(self):
        with tempfile.TemporaryDirectory() as directory:
            logger = cli_log.configure(Path(directory), minimum_level="INFO")
            record = logger.log("WARNING", "测试", "消息", "详情", "pkg.mod.func", 42)
            path = logger.path
            logger.close()
            written = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(record["source"], "cli")
        self.assertEqual(written["level"], "WARNING")
        self.assertEqual(written["logger_name"], "pkg.mod.func")
        self.assertEqual(written["line_number"], 42)
        self.assertEqual(written["category"], "测试")
        self.assertEqual(written["message"], "消息")
        self.assertEqual(written["details"], "详情")

    def test_cli_writer_filters_using_configured_level(self):
        logger = cli_log.configure(None, minimum_level="WARNING")
        self.assertIsNone(logger.info("not written", "测试"))
        self.assertIsNotNone(logger.warning("written", "测试"))

    def test_unknown_level_raises_instead_of_silent_debug(self):
        logger = cli_log.configure(None)
        with self.assertRaises(ValueError):
            logger.log("LOUD", "测试", "消息")


class RotationTests(unittest.TestCase):
    def test_rotates_when_file_exceeds_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Runtime.log"
            path.write_bytes(b"x" * (Rotation.LOG_MAX_BYTES + 1))
            self.assertTrue(Rotation.rotate_if_needed(path))
            self.assertFalse(path.exists())
            self.assertTrue((Path(directory) / "Runtime-old1.log").exists())

    def test_keeps_small_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Runtime.log"
            path.write_text("small", encoding="utf-8")
            self.assertFalse(Rotation.rotate_if_needed(path))
            self.assertTrue(path.exists())

    def test_backups_shift_and_keep_five(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Runtime.log"
            path.write_text("current", encoding="utf-8")
            names = ["one", "two", "three", "four", "five"]
            for index, text in enumerate(names, start=1):
                (Path(directory) / ("Runtime-old%d.log" % index)).write_text(
                    text, encoding="utf-8"
                )
            self.assertTrue(Rotation.rotate_if_needed(path, force=True))
            expected = ["current", *names[:4]]
            for index, text in enumerate(expected, start=1):
                self.assertEqual(
                    (Path(directory) / ("Runtime-old%d.log" % index)).read_text(
                        encoding="utf-8"
                    ),
                    text,
                )
            self.assertFalse((Path(directory) / "Runtime-old6.log").exists())

    def test_backup_paths_are_newest_first(self):
        paths = [path.name for path in Rotation.backup_paths(Path("Cli.log"))]
        self.assertEqual(
            paths,
            [
                "Cli-old1.log",
                "Cli-old2.log",
                "Cli-old3.log",
                "Cli-old4.log",
                "Cli-old5.log",
            ],
        )


if __name__ == "__main__":
    unittest.main()

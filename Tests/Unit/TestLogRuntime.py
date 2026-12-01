"""核心模块日志出口与等级规范化测试。"""

import tempfile
import unittest
from pathlib import Path

from NeoJiYuTrainer.Shared.Logs import Cli as cli_log
from NeoJiYuTrainer.Shared.Logs import Levels, Runtime


class LevelTests(unittest.TestCase):
    def test_aliases_are_normalized(self):
        self.assertEqual(Levels.normalize("warn"), "WARNING")
        self.assertEqual(Levels.normalize("ERR"), "ERROR")
        self.assertEqual(Levels.normalize("trace"), "DEBUG")

    def test_unknown_level_raises(self):
        with self.assertRaises(ValueError):
            Levels.normalize("LOUD")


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

    def test_without_sink_does_nothing(self):
        Runtime.set_sink(None)
        Runtime.info("测试", "dropped")


class CliLogTests(unittest.TestCase):
    def tearDown(self):
        cli_log.configure(None)

    def test_explicit_location_is_written(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cli.log"
            logger = cli_log.configure(path)
            logger.log("WARNING", "测试", "消息", "详情", "pkg.mod.func", 42)
            logger.close()
            text = path.read_text(encoding="utf-8")
        self.assertIn("pkg.mod.func:42", text)
        self.assertIn("[测试] 消息", text)
        self.assertIn("详情", text)

    def test_unknown_level_raises_instead_of_silent_debug(self):
        logger = cli_log.configure(None)
        with self.assertRaises(ValueError):
            logger.log("LOUD", "测试", "消息")


if __name__ == "__main__":
    unittest.main()

# SPDX-License-Identifier: MIT
"""原生网络日志等级热更新绑定测试。"""

import unittest
from unittest.mock import Mock, patch

from NeoJiYuTrainer.System.Net import Native


class NetLogConfigTests(unittest.TestCase):
    def test_unloaded_library_uses_saved_level_when_loaded(self):
        with patch.object(Native, "_library", None):
            self.assertTrue(Native.set_log_level(2))

    def test_loaded_jsonl_library_receives_new_level(self):
        setter = Mock(return_value=1)
        library = Mock(JiyuNetSetLogLevel=setter)
        with patch.object(Native, "_library", library):
            self.assertTrue(Native.set_log_level(3))
        setter.assert_called_once_with(3)

    def test_legacy_library_without_level_export_reports_unsupported(self):
        with patch.object(Native, "_library", object()):
            self.assertFalse(Native.set_log_level(1))


if __name__ == "__main__":
    unittest.main()

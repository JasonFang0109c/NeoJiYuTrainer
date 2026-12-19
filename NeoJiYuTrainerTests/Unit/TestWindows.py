# SPDX-License-Identifier: MIT
"""按模块组织的离线回归测试。"""

import NeoJiYuTrainer.System.Windows.Process.Command as windows_command
from NeoJiYuTrainerTests.Fixtures.Offline import OfflineCase


class WindowsTests(OfflineCase):
    def test_windows_output_decoding_supports_utf8_and_gbk(self):
        self.assertEqual(
            windows_command._decode_windows_output("规则已更新".encode("utf-8")),
            "规则已更新",
        )
        self.assertEqual(
            windows_command._decode_windows_output("服务已在运行".encode("gbk")),
            "服务已在运行",
        )

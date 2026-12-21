# SPDX-License-Identifier: MIT
"""设备备注校验与 INI 往返测试。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.Features.Names import Service as names
from NeoJiYuTrainer.Features.Settings.Service import portable_settings


class DeviceAliasTests(unittest.TestCase):
    def setUp(self):
        build = Path("Build")
        build.mkdir(exist_ok=True)
        directory = tempfile.TemporaryDirectory(dir=build, prefix="names_")
        self.addCleanup(directory.cleanup)
        self.data_dir = Path(directory.name)
        self.settings = portable_settings(self.data_dir)
        self.service = names.DeviceAliasService(settings=self.settings)

    def test_comment_prefixes_are_rejected(self):
        # INI 解析会把 # 与 ; 开头的行当注释，写进去也读不回来。
        for name in ("#备注", ";备注"):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ValueError, "不能以 # 或 ; 开头"),
            ):
                self.service.add(name, "10.0.0.1")

    def test_equal_sign_and_ip_names_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "等号"):
            self.service.add("a=b", "10.0.0.1")
        with self.assertRaisesRegex(ValueError, "IP 地址"):
            self.service.add("10.0.0.1", "10.0.0.2")

    def test_range_address_is_kept_and_single_address_is_normalized(self):
        self.service.add("机房范围", "10.0.0.1-10")
        self.service.add("单机", " 10.0.0.1 ")
        self.assertEqual(self.service.match("机房范围"), ("机房范围", "10.0.0.1-10"))
        self.assertEqual(self.service.match("单机"), ("单机", "10.0.0.1"))

    def test_address_validation_does_not_expand_the_range(self):
        with patch.object(
            names.system_net_targets, "get_ip", side_effect=AssertionError("不应展开")
        ):
            self.service.add("机房范围", "10.0.0.1-254")
        self.assertEqual(self.service.match("机房范围")[1], "10.0.0.1-254")

    def test_aliases_survive_a_reload(self):
        self.service.add("讲台机", "10.0.0.5")
        reloaded = names.DeviceAliasService(settings=portable_settings(self.data_dir))
        self.assertEqual(reloaded.match("讲台机"), ("讲台机", "10.0.0.5"))

    def test_missing_network_library_does_not_crash_on_load(self):
        self.settings.set_value(
            names.DeviceAliasService.SETTINGS_KEY, {"旧机": "10.0.0.8"}
        )
        self.settings.sync()
        with patch.object(
            names.system_net_targets,
            "count_targets",
            side_effect=OSError("缺少原生网络库"),
        ):
            service = names.DeviceAliasService(
                settings=portable_settings(self.data_dir)
            )
        self.assertTrue(service.readonly)
        self.assertIn("缺少原生网络库", service.load_error)
        self.assertEqual(service.items(), [])


if __name__ == "__main__":
    unittest.main()

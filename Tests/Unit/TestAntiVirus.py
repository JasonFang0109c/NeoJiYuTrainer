"""杀软检测的回归测试：只看进程名，不触碰真实系统。"""

import unittest
from unittest import mock

from NeoJiYuTrainer.System.Windows import AntiVirus


def _processes(*names):
    """按 ``list_processes`` 的形态造进程列表。"""
    return [
        {"pid": index + 1, "name": name, "path": ""} for index, name in enumerate(names)
    ]


class DetectTests(unittest.TestCase):
    """验证进程名到产品名的匹配。"""

    def test_detects_known_products(self):
        products = AntiVirus.detect(_processes("360tray.exe", "explorer.exe"))
        self.assertEqual(products, ["360 安全卫士"])

    def test_ignores_unknown_processes(self):
        self.assertEqual(AntiVirus.detect(_processes("explorer.exe", "code.exe")), [])

    def test_merges_processes_of_the_same_product(self):
        products = AntiVirus.detect(
            _processes("360tray.exe", "zhudongfangyu.exe", "360sd.exe")
        )
        self.assertEqual(products, ["360 安全卫士", "360 杀毒"])

    def test_matching_is_case_insensitive(self):
        self.assertEqual(AntiVirus.detect(_processes("Hrsword.exe")), ["火绒安全"])

    def test_skips_entries_without_names(self):
        processes = [{"pid": 1}, {"pid": 2, "name": ""}, {"pid": 3, "name": None}]
        self.assertEqual(AntiVirus.detect(processes), [])

    def test_without_processes_enumerates_the_system(self):
        with mock.patch.object(
            AntiVirus, "list_processes", return_value=_processes("QQPCTray.exe")
        ) as enumerate_processes:
            self.assertEqual(AntiVirus.detect(), ["腾讯电脑管家"])
        enumerate_processes.assert_called_once_with(include_path=False)

    def test_non_windows_returns_nothing(self):
        with mock.patch.object(AntiVirus.sys, "platform", "linux"):
            self.assertEqual(AntiVirus.detect(), [])


class SummaryTests(unittest.TestCase):
    """验证提示文案的拼接与截断。"""

    def test_empty_list_gives_empty_text(self):
        self.assertEqual(AntiVirus.summary([]), "")

    def test_joins_products(self):
        self.assertEqual(
            AntiVirus.summary(["360 安全卫士", "火绒安全"]), "360 安全卫士、火绒安全"
        )

    def test_truncates_long_lists(self):
        products = ["A", "B", "C", "D", "E"]
        self.assertEqual(AntiVirus.summary(products), "A、B、C 等 5 款")

    def test_exactly_at_the_limit_is_not_truncated(self):
        products = ["A", "B", "C"]
        self.assertEqual(AntiVirus.summary(products), "A、B、C")


class DriverAllowedTests(unittest.TestCase):
    """验证驱动放行判断。"""

    def test_allows_driver_without_antivirus(self):
        self.assertTrue(AntiVirus.driver_allowed(_processes("explorer.exe")))

    def test_blocks_driver_with_antivirus(self):
        self.assertFalse(AntiVirus.driver_allowed(_processes("usysdiag.exe")))


class KnownProcessTableTests(unittest.TestCase):
    """表本身的约束：键一律小写，值不为空。"""

    def test_keys_are_lowercase_exe_names(self):
        for name in AntiVirus.KNOWN_PROCESSES:
            self.assertEqual(name, name.casefold())
            self.assertTrue(name.endswith(".exe"))

    def test_products_are_not_empty(self):
        for product in AntiVirus.KNOWN_PROCESSES.values():
            self.assertTrue(product.strip())


if __name__ == "__main__":
    unittest.main()

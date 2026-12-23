# SPDX-License-Identifier: MIT
"""全局热键解析测试。"""

import unittest

from NeoJiYuTrainer.System.Windows.Hotkey import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    format_hotkey,
    pack_code,
    parse_hotkey,
)


class HotkeyTests(unittest.TestCase):
    def test_parse_combination(self):
        parsed = parse_hotkey("Ctrl+Alt+H")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.modifiers, MOD_CONTROL | MOD_ALT)
        self.assertEqual(parsed.virtual_key, ord("H"))

    def test_parse_function_key_and_spaces(self):
        parsed = parse_hotkey(" Ctrl + Shift + F12 ")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.virtual_key, 0x7B)

    def test_blank_and_invalid_are_disabled(self):
        self.assertIsNone(parse_hotkey(""))
        self.assertIsNone(parse_hotkey("Ctrl+"))
        self.assertIsNone(parse_hotkey("Ctrl+Unknown"))
        self.assertIsNone(parse_hotkey("0"))
        self.assertIsNone(parse_hotkey("²"))
        self.assertIsNone(parse_hotkey("①"))

    def test_single_key_without_modifiers_is_accepted(self):
        for text in ("F11", "122"):
            with self.subTest(text=text):
                parsed = parse_hotkey(text)
                self.assertIsNotNone(parsed)
                self.assertEqual(parsed.modifiers, 0)
                self.assertEqual(parsed.virtual_key, 0x7A)
        self.assertIsNone(parse_hotkey("0x0"))

    def test_format_hotkey_normalizes_legacy_codes(self):
        self.assertEqual(format_hotkey("1604"), "Ctrl+Alt+D")
        self.assertEqual(format_hotkey(" Ctrl + alt + h "), "Ctrl+Alt+H")
        self.assertEqual(format_hotkey("122"), "F11")
        self.assertEqual(format_hotkey("Ctrl+"), "Ctrl+")
        self.assertEqual(format_hotkey(""), "")


class PackCodeTests(unittest.TestCase):
    def test_packs_modifiers_above_virtual_key(self) -> None:
        """上游编码：高字节是 HOTKEYF 修饰位，低字节是虚拟键码。"""
        self.assertEqual(pack_code(MOD_CONTROL | MOD_ALT, 0x44), 0x0644)
        self.assertEqual(pack_code(MOD_CONTROL | MOD_ALT, 0x46), 0x0646)
        self.assertEqual(pack_code(MOD_SHIFT, 0x70), 0x0170)
        self.assertEqual(pack_code(0, 0x41), 0x0041)


if __name__ == "__main__":
    unittest.main()

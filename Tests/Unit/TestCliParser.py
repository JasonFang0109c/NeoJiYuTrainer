"""命令行解析测试：分组子命令是唯一支持的调用语法。"""

import unittest

from NeoJiYuTrainer.Start import Parser as cli_parser


class GroupParserTests(unittest.TestCase):
    def test_groups_match_gui_sidebar(self):
        self.assertEqual(
            list(cli_parser.GROUPS),
            ["classroom", "remote", "names", "logs", "settings", "debug"],
        )
        self.assertEqual(
            list(cli_parser.COMMANDS["remote"]),
            ["message", "file", "device", "command", "shell", "scan"],
        )
        self.assertEqual(
            list(cli_parser.COMMANDS["classroom"]),
            ["student", "window", "guard", "password"],
        )

    def test_every_command_has_a_parser(self):
        group = cli_parser.build_group_parser()
        choices = group._subparsers._group_actions[0].choices
        for name, commands in cli_parser.COMMANDS.items():
            sub = choices[name]._subparsers._group_actions[0].choices
            # endstudent 是分组命令别名，不作为正式命令重复列出。
            self.assertEqual({item for item in sub if item in commands}, set(commands))

    def test_message_command_keeps_shared_fields(self):
        arguments = cli_parser.build_group_parser().parse_args(
            ["remote", "message", "-ip", "10.0.0.1", "-msg", "通知"]
        )
        self.assertEqual(arguments.group, "remote")
        self.assertEqual(arguments.command, "message")
        self.assertEqual(arguments.ip, "10.0.0.1")
        self.assertEqual(arguments.msg, "通知")
        self.assertEqual(arguments.p, 4705)
        self.assertEqual(arguments.l, 1)
        self.assertEqual(arguments.t, 22)

    def test_device_command_maps_flags_to_extra_field(self):
        parser = cli_parser.build_group_parser()
        self.assertEqual(
            parser.parse_args(["remote", "device", "-ip", "10.0.0.1", "--shutdown"]).e,
            "s",
        )
        self.assertEqual(
            parser.parse_args(["remote", "device", "-ip", "10.0.0.1", "--reboot"]).e,
            "r",
        )
        self.assertEqual(
            parser.parse_args(["remote", "device", "-ip", "10.0.0.1", "--logoff"]).e,
            "l",
        )
        self.assertEqual(
            parser.parse_args(
                ["remote", "device", "-ip", "10.0.0.1", "--bluescreen"]
            ).e,
            "b",
        )
        device = parser.parse_args(
            ["remote", "device", "-ip", "10.0.0.1", "--reboot", "-l", "3", "-t", "5"]
        )
        self.assertEqual(device.l, 3)
        self.assertEqual(device.t, 5)

    def test_classroom_group_lists_stops_and_starts_student(self):
        parser = cli_parser.build_group_parser()
        stop = parser.parse_args(["classroom", "student"])
        self.assertTrue(stop.endstudent)
        self.assertFalse(stop.start_student)
        self.assertIsNone(stop.pid)
        self.assertFalse(stop.list)
        listing = parser.parse_args(["classroom", "student", "--list"])
        self.assertTrue(listing.list)
        single = parser.parse_args(["classroom", "student", "--pid", "17600"])
        self.assertEqual(single.pid, [17600])
        self.assertIsNone(single.ip)
        started = parser.parse_args(
            ["classroom", "student", "--start", "--exe", "C:/x/StudentMain.exe"]
        )
        self.assertTrue(started.start_student)
        self.assertEqual(started.student_exe, "C:/x/StudentMain.exe")
        self.assertTrue(
            parser.parse_args(["classroom", "endstudent"]).endstudent,
        )

    def test_classroom_window_and_guard_options_parse(self):
        parser = cli_parser.build_group_parser()
        window = parser.parse_args(["classroom", "window", "--repair", "--json"])
        self.assertTrue(window.repair)
        self.assertTrue(window.json)
        fake = parser.parse_args(["classroom", "window", "--fake-full"])
        self.assertTrue(fake.fake_full)
        top = parser.parse_args(["classroom", "window", "--no-topmost"])
        self.assertFalse(top.topmost)
        guard = parser.parse_args(
            ["classroom", "guard", "--start", "--block-close", "off", "--json"]
        )
        self.assertTrue(guard.start)
        self.assertEqual(guard.block_close, "off")
        self.assertTrue(guard.json)
        password = parser.parse_args(["classroom", "password", "--force-knock"])
        self.assertTrue(password.force_knock)

    def test_names_logs_settings_groups_parse(self):
        parser = cli_parser.build_group_parser()
        added = parser.parse_args(["names", "add", "讲台机", "10.0.0.5"])
        self.assertEqual(added.name, "讲台机")
        self.assertEqual(added.address, "10.0.0.5")
        tail = parser.parse_args(["logs", "tail", "-n", "10", "--level", "ERROR"])
        self.assertEqual(tail.limit, 10)
        self.assertEqual(tail.level, "ERROR")
        setting = parser.parse_args(
            ["settings", "set", "--kill-mode", "kernel", "--auto-guard", "on"]
        )
        self.assertEqual(setting.kill_mode, "kernel")
        self.assertEqual(setting.auto_guard, "on")
        appearance = parser.parse_args(
            ["settings", "appearance", "--accent", "orange", "--top-most", "on"]
        )
        self.assertEqual(appearance.accent, "orange")
        self.assertEqual(appearance.top_most, "on")
        hotkey = parser.parse_args(
            ["settings", "hotkey", "--show-hide", "Ctrl+Alt+H", "--fake-full", ""]
        )
        self.assertEqual(hotkey.show_hide, "Ctrl+Alt+H")
        self.assertEqual(hotkey.fake_full, "")
        level = parser.parse_args(["settings", "log-level", "ERROR"])
        self.assertEqual(level.level, "ERROR")
        driver = parser.parse_args(["settings", "driver", "--kill", "1234"])
        self.assertEqual(driver.kill, 1234)
        clear_data = parser.parse_args(["settings", "clear-data", "--yes"])
        self.assertTrue(clear_data.yes)
        clear = parser.parse_args(["logs", "clear", "--yes"])
        self.assertTrue(clear.yes)
        delete = parser.parse_args(["logs", "delete", "--level", "ERROR", "--yes"])
        self.assertEqual(delete.level, "ERROR")

    def test_debug_group_parses_all_commands(self):
        parser = cli_parser.build_group_parser()
        kill = parser.parse_args(["debug", "kill", "1234", "--force"])
        self.assertEqual(kill.command, "kill")
        self.assertEqual(kill.pid, 1234)
        self.assertTrue(kill.force)
        kernel = parser.parse_args(["debug", "kill", "1234", "--kernel"])
        self.assertTrue(kernel.kernel)
        findps = parser.parse_args(["debug", "findps", "StudentMain.exe"])
        self.assertEqual(findps.process_name, "StudentMain.exe")
        sst = parser.parse_args(["debug", "sst", "60"])
        self.assertEqual(sst.seconds, 60)
        self.assertTrue(parser.parse_args(["debug", "sst", "--cancel"]).cancel)
        self.assertTrue(
            parser.parse_args(["debug", "jypasswd", "--force-knock"]).force_knock
        )
        for name in (
            "killst",
            "rerunst",
            "ss",
            "ckend",
            "uj",
            "sss",
            "ssr",
            "unloaddrv",
            "floaddrv",
            "fuljydrv",
            "unload-netfilter",
            "attack",
            "config",
            "version",
            "whereisi",
            "testupdate",
            "crash",
            "hide",
            "exit",
            "help",
        ):
            with self.subTest(name=name):
                self.assertEqual(parser.parse_args(["debug", name]).command, name)

    def test_legacy_flat_syntax_is_rejected(self):
        parser = cli_parser.build_group_parser()
        for arguments in (
            ["-ip", "10.0.0.1", "-msg", "通知"],
            ["--start-student"],
            ["-e", "r"],
        ):
            with self.subTest(arguments=arguments), self.assertRaises(SystemExit):
                parser.parse_args(arguments)


if __name__ == "__main__":
    unittest.main()

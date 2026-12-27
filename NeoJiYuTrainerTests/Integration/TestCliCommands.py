# SPDX-License-Identifier: MIT
"""按模块组织的离线回归测试。"""

import io
import json
import os
import shutil
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

import NeoJiYuTrainer.Packets.Constants as constants
import NeoJiYuTrainer.Packets.Elevated as packets_elevated
import NeoJiYuTrainer.Shared.Logs.Cli as cli_log
from NeoJiYuTrainer.Features.Command import Cli as command_cli
from NeoJiYuTrainer.Features.Files import Cli as files_cli
from NeoJiYuTrainer.Features.Send import Cli as send_cli
from NeoJiYuTrainer.Features.Shell import Cli as shell_cli
from NeoJiYuTrainer.Shared.Logs.Files import active_path
from NeoJiYuTrainer.Start import Cli as cli
from NeoJiYuTrainer.Start.Parser import build_group_parser
from NeoJiYuTrainerTests.Fixtures.Offline import OfflineCase


class CliCommandsTests(OfflineCase):
    def setUp(self):
        # 日志初始化不能迁移或创建仓库里的真实 Data/Log，启动特权也不能
        # 真的去打开本进程令牌。
        self.enterContext(patch.object(cli, "migrate_legacy_logs", return_value=None))
        self.enterContext(
            patch.object(cli.Privileges, "enable_startup_privileges", return_value={})
        )

    def test_cli_dispatches_new_groups(self):
        cases = (
            ("names", "list", "names_cli"),
            ("logs", "tail", "logs_cli"),
            ("settings", "show", "settings_cli"),
        )
        for group, command, module_name in cases:
            with self.subTest(group=group):
                arguments = SimpleNamespace(group=group, command=command, ip=None)
                with patch.object(
                    getattr(cli, module_name), "run_command", return_value=7
                ) as runner:
                    self.assertEqual(cli.run_from_cmd(arguments), 7)
                runner.assert_called_once_with(arguments)

    def test_endstudent_alias_dispatches_to_student_handler(self):
        arguments = SimpleNamespace(group="classroom", command="endstudent", ip=None)
        with patch.object(
            cli.student_cli, "run_student_command", return_value=4
        ) as run:
            self.assertEqual(cli.run_from_cmd(arguments), 4)
        run.assert_called_once_with(arguments)

    def test_cli_resolves_device_alias_before_dispatch(self):
        arguments = SimpleNamespace(group="names", command="list", ip="讲台机")
        alias = SimpleNamespace(resolve=lambda value: "10.0.0.5")
        with (
            patch.object(cli, "DeviceAliasService", return_value=alias),
            patch.object(cli.names_cli, "run_command", return_value=0),
        ):
            cli.run_from_cmd(arguments)
        self.assertEqual(arguments.ip, "10.0.0.5")

    def test_shell_success_returns_zero_exit_code(self):
        server = SimpleNamespace(
            address="127.0.0.1",
            port=50000,
            http_port=50001,
            command=lambda: "connect",
            callback_host=lambda: "127.0.0.1",
            start=lambda: None,
            close=lambda: None,
        )
        arguments = SimpleNamespace(ip="127.0.0.1", p=4705)
        with (
            patch.object(shell_cli, "ShellServer", return_value=server),
            patch.object(shell_cli, "send_command"),
            patch.object(shell_cli, "relay_shell"),
            patch.object(shell_cli.cli_log.LOG, "info"),
            redirect_stdout(io.StringIO()),
        ):
            result = shell_cli.run_shell(arguments)
        self.assertEqual(result, 0)
        self.assertNotIsInstance(result, bool)

    def test_cli_device_actions_reuse_fixed_templates(self):
        parser = build_group_parser()
        for action, key in (("--reboot", "-r"), ("--shutdown", "-s")):
            with self.subTest(action=action):
                arguments = parser.parse_args(
                    ["remote", "device", "-ip", "192.168.1.10", action]
                )
                packets = send_cli.create_send_packets(arguments)
                self.assertEqual(packets, [constants.basicCMD[key]])

        arguments = parser.parse_args(
            ["remote", "device", "-ip", "192.168.1.10", "--logoff"]
        )
        packets = send_cli.create_send_packets(arguments)
        self.assertEqual(self.command_text(packets[0]), constants.LOGOFF_COMMAND)

        # 蓝屏会真起本机 HTTP 服务，先放开网络守卫。
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        arguments = parser.parse_args(
            ["remote", "device", "-ip", "192.168.1.10", "--bluescreen"]
        )
        packets = send_cli.create_send_packets(arguments)
        # 蓝屏只下发一条取回脚本的命令。
        self.assertEqual(len(packets), 1)
        command = self.command_text(packets[0])
        self.assertIn("DownloadString", command)
        self.assertRegex(command, r"/bs-[A-Za-z0-9_-]+\.ps1")

    def test_file_transfer_cli_reports_multiple_targets(self):
        result = {
            "name": "report.pdf",
            "size": 10,
            "target": "192.168.1.1-2",
            "targets": ["192.168.1.1", "192.168.1.2"],
            "transferred": ["192.168.1.1", "192.168.1.2"],
            "listen_ip": "192.168.1.20",
            "port": None,
        }
        arguments = SimpleNamespace(
            ip="192.168.1.1-2",
            p=4705,
            file=["report.pdf"],
            file_ip=None,
            file_timeout=120,
        )
        buffer = io.StringIO()
        with (
            patch.object(files_cli, "transfer_file", return_value=result),
            redirect_stdout(buffer),
        ):
            self.assertEqual(files_cli.run_file_transfer(arguments), 0)
        self.assertIn("2 个目标桌面", buffer.getvalue())

    def test_file_transfer_cli_parser_and_dispatch(self):
        parser = build_group_parser()
        args = parser.parse_args(
            [
                "remote",
                "file",
                "-ip",
                "192.168.1.10",
                "--file",
                "report.pdf",
                "--file-ip",
                "192.168.1.20",
                "--file-timeout",
                "30",
            ]
        )
        self.assertEqual(args.file, ["report.pdf"])
        self.assertEqual(args.file_ip, "192.168.1.20")
        self.assertEqual(args.file_timeout, 30)
        with self.assertRaises(SystemExit):
            parser.parse_args(
                [
                    "remote",
                    "file",
                    "-ip",
                    "192.168.1.10",
                    "--file",
                    "report.pdf",
                    "-msg",
                    "通知",
                ]
            )

    def test_file_option_accepts_multiple_paths(self):
        parser = build_group_parser()
        args = parser.parse_args(
            [
                "remote",
                "file",
                "-ip",
                "192.168.1.10",
                "--file",
                "a.txt",
                "文件夹",
                "b.bin",
            ]
        )
        self.assertEqual(args.file, ["a.txt", "文件夹", "b.bin"])

    def test_cli_log_follows_build_variant_level(self):
        # 正常版配置门槛可为 WARNING；低于门槛的事件不落盘。
        log_directory = self.test_root / "cli-log"
        shutil.rmtree(log_directory, ignore_errors=True)
        log = cli_log.configure(log_directory, minimum_level="WARNING")
        try:
            log.debug("调试细节", "测试", "附加：值")
            log.info("关键节点", "测试")
            log.warning("参数不合法", "测试", "附加：值")
            log_path = log.path
        finally:
            cli_log.close()
        records = [
            json.loads(line)
            for line in log_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(log_path.name, "Cli-%d.jsonl" % os.getpid())
        self.assertEqual([record["level"] for record in records], ["WARNING"])
        self.assertEqual(records[0]["message"], "参数不合法")
        self.assertEqual(records[0]["details"], "附加：值")
        self.assertIsNone(log._writer)

    def test_cli_main_writes_log_next_to_data_directory(self):
        log_directory = self.test_root / "cli-main"
        log_path = active_path(log_directory, "cli", os.getpid())
        shutil.rmtree(log_directory, ignore_errors=True)
        outcome = SimpleNamespace(deliveries=[], failed=[])
        buffer = io.StringIO()
        with (
            patch.object(
                cli,
                "portable_log_path",
                return_value=log_directory / ("Runtime-%d.jsonl" % os.getpid()),
            ),
            patch.object(cli, "configured_minimum_level", return_value="DEBUG"),
            patch.object(send_cli, "send_tracked", return_value=outcome),
            redirect_stdout(buffer),
        ):
            code = cli.main(
                ["remote", "message", "-ip", "192.168.1.10", "-msg", "通知"]
            )
        self.assertEqual(code, 0)
        records = [
            json.loads(line)
            for line in log_path.read_text(encoding="utf-8").splitlines()
        ]
        text = "\n".join(
            record["message"] + "\n" + record.get("details", "") for record in records
        )
        self.assertIn("命令行启动", text)
        self.assertIn("命令行参数", text)
        self.assertIn("target=192.168.1.10", text)
        self.assertIn("message=已提供", text)
        self.assertNotIn("通知", text)
        self.assertIn("开始发送", text)
        self.assertIn("命令行结束", text)

    def test_command_text_is_not_written_to_cli_log(self):
        secret_command = "cmd.exe /c echo secret-token"
        log_directory = self.test_root / "cli-command"
        log_path = active_path(log_directory, "cli", os.getpid())
        outcome = SimpleNamespace(deliveries=[], failed=[])
        with (
            patch.object(
                cli,
                "portable_log_path",
                return_value=log_directory / ("Runtime-%d.jsonl" % os.getpid()),
            ),
            patch.object(cli, "configured_minimum_level", return_value="DEBUG"),
            patch.object(send_cli, "send_tracked", return_value=outcome),
            # 命令改由托管脚本下发，这里只验证日志，不真起服务与等待。
            patch.object(
                command_cli, "elevated_packets", return_value=[constants.basicCMD["-c"]]
            ),
            patch.object(packets_elevated, "wait_for_elevated", return_value=True),
            redirect_stdout(io.StringIO()),
        ):
            code = cli.main(
                ["remote", "command", "-ip", "192.168.1.10", "-c", secret_command]
            )
        self.assertEqual(code, 0)
        records = [
            json.loads(line)
            for line in log_path.read_text(encoding="utf-8").splitlines()
        ]
        text = "\n".join(
            record["message"] + "\n" + record.get("details", "") for record in records
        )
        self.assertIn("命令字符数", text)
        self.assertNotIn(secret_command, text)

        for arguments in (["-h"], ["--version"]):
            with (
                patch.object(cli, "portable_log_path") as log_path,
                redirect_stdout(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                cli.main(arguments)
            log_path.assert_not_called()

    def test_cli_file_transfer_forwards_every_path(self):
        result = {
            "name": "2 个文件",
            "size": 12,
            "target": "192.168.1.10",
            "targets": ["192.168.1.10"],
            "transferred": ["192.168.1.10"],
            "listen_ip": "192.168.1.20",
            "port": 50000,
            "files": ["包/a.txt", "单.txt"],
            "file_count": 2,
        }
        log_directory = self.test_root / "cli-multi"
        log_path = active_path(log_directory, "cli", os.getpid())
        shutil.rmtree(log_directory, ignore_errors=True)
        buffer = io.StringIO()
        with (
            patch.object(
                cli,
                "portable_log_path",
                return_value=log_directory / ("Runtime-%d.jsonl" % os.getpid()),
            ),
            patch.object(cli, "configured_minimum_level", return_value="DEBUG"),
            patch.object(files_cli, "transfer_file", return_value=result) as transfer,
            redirect_stdout(buffer),
        ):
            code = cli.main(
                [
                    "remote",
                    "file",
                    "-ip",
                    "192.168.1.10",
                    "--file",
                    "包",
                    "单.txt",
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(transfer.call_args.kwargs["paths"], ["包", "单.txt"])
        self.assertIn("文件已传送", buffer.getvalue())
        records = [
            json.loads(line)
            for line in log_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertIn(
            "文件传送参数", "\n".join(record["message"] for record in records)
        )

    def test_send_cli_range_prescan_applies_to_message_command_device(self):
        for command in ("message", "command", "device"):
            with self.subTest(command=command):
                arguments = SimpleNamespace(
                    ip="192.168.1.1-3", p=4705, l=1, t=22, command=command
                )
                captured = {}

                def fake_scan(
                    start,
                    end,
                    progress=None,
                    cancel=None,
                    on_host=None,
                    captured=captured,
                ):
                    captured["range"] = (start, end)
                    if progress is not None:
                        progress(3, 3)
                    return {"hosts": [{"ip": "192.168.1.2", "mac": "AA"}], "total": 3}

                def fake_send(
                    send_list,
                    target_ip,
                    port,
                    loops,
                    interval,
                    report=None,
                    cancel_event=None,
                    hosts=None,
                    captured=captured,
                ):
                    captured["hosts"] = hosts
                    captured["target"] = target_ip
                    item = SimpleNamespace(
                        host="192.168.1.2",
                        ok=True,
                        state=SimpleNamespace(text="已发送"),
                        sent=len(send_list),
                    )
                    return SimpleNamespace(deliveries=[item], failed=[])

                buffer = io.StringIO()
                with (
                    patch.object(
                        send_cli.scan_service, "scan", side_effect=fake_scan
                    ) as scan,
                    patch.object(send_cli, "create_send_packets", return_value=[[1]]),
                    patch.object(
                        send_cli, "send_tracked", side_effect=fake_send
                    ) as send,
                    redirect_stdout(buffer),
                ):
                    code = send_cli.run_send(arguments)
                self.assertEqual(code, 0)
                scan.assert_called_once()
                self.assertEqual(captured["range"], ("192.168.1.1", "192.168.1.3"))
                self.assertEqual(captured["hosts"], ["192.168.1.2"])
                self.assertEqual(captured["target"], "192.168.1.1-3")
                send.assert_called_once()
                self.assertIn("范围内发现 1 台在线主机", buffer.getvalue())
                self.assertIn("[成功] 192.168.1.2", buffer.getvalue())

    def test_send_cli_range_without_online_hosts_does_not_send(self):
        arguments = SimpleNamespace(
            ip="192.168.1.1-3", p=4705, l=1, t=22, command="message"
        )
        with (
            patch.object(
                send_cli.scan_service,
                "scan",
                return_value={"hosts": [], "total": 3},
            ),
            patch.object(send_cli, "create_send_packets") as create,
            patch.object(send_cli, "send_tracked") as send,
            self.assertRaisesRegex(RuntimeError, "没有发现.*在线主机"),
            redirect_stdout(io.StringIO()),
        ):
            send_cli.run_send(arguments)
        create.assert_not_called()
        send.assert_not_called()

    def test_send_cli_parser_keeps_existing_options(self):
        parser = build_group_parser()
        args = parser.parse_args(
            [
                "remote",
                "message",
                "-ip",
                "192.168.1.10",
                "-p",
                "4705",
                "-msg",
                "通知",
                "-l",
                "2",
                "-t",
                "3",
            ]
        )
        self.assertEqual(args.msg, "通知")
        self.assertEqual(args.l, 2)
        self.assertEqual(args.t, 3)
        with self.assertRaises(SystemExit):
            parser.parse_args(["remote", "device", "-ip", "192.168.1.10", "--unknown"])

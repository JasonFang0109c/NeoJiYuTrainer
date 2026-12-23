# SPDX-License-Identifier: MIT
"""按模块组织的离线回归测试。"""

import inspect
import os
import re
import shutil
import urllib.request
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import patch

import NeoJiYuTrainer.Features.Files.Service as files_service
import NeoJiYuTrainer.Packets.Constants as constants
from NeoJiYuTrainerTests.Fixtures.Offline import OfflineCase


def _download(url):
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.read()


class FilesTests(OfflineCase):
    def _bootstrap_script(self, packet):
        """解码文件传送首条报文里的引导脚本地址并取回脚本文本。"""
        command = self.command_text(packet)
        match = re.search(r'-o "%TEMP%\\jyt-[^"]+\.cmd" "([^"]+)"', command)
        self.assertIsNotNone(match, command)
        return _download(match.group(1)).decode("utf-8-sig")

    @staticmethod
    def _single_file_url(script):
        """从单文件引导脚本中取出文件下载地址。"""
        return script.split('curl.exe -fsSL --noproxy "*" --retry 2 -o "%PART%" "', 1)[
            1
        ].split('"', 1)[0]

    def _fake_send(
        self,
        *,
        payload=None,
        skip=None,
        sent=None,
        on_script=None,
        fetch_script=True,
        before_fetch=None,
    ):
        """构造假发送回调：取回脚本并核对单文件载荷，可跳过目标或记录发送。"""

        def fake_send(
            packets, target, port, loops, interval, report=None, cancel_event=None
        ):
            if skip is not None and skip(target):
                return 1
            if sent is not None:
                sent.append((packets, target, port, loops, interval))
            if before_fetch is not None:
                before_fetch(target)
            script = self._bootstrap_script(packets[0]) if fetch_script else None
            if payload is not None:
                self.assertEqual(_download(self._single_file_url(script)), payload)
            if on_script is not None:
                on_script(target, script)
            return 1

        return fake_send

    @staticmethod
    def _fake_range_scan(alive_hosts):
        """构造范围预扫描结果，避免测试真正发出 ARP 探测。"""

        calls = []

        def fake_scan(start=None, end=None, progress=None, cancel=None, on_host=None):
            calls.append((start, end))
            if progress is not None:
                progress(len(alive_hosts), len(alive_hosts))
            return {
                "hosts": [
                    {"ip": host, "mac": "AA-BB-CC-DD-EE-FF"} for host in alive_hosts
                ],
                "total": int(str(end).rsplit(".", 1)[1])
                - int(str(start).rsplit(".", 1)[1])
                + 1
                if start and end
                else len(alive_hosts),
            }

        fake_scan.calls = calls
        return fake_scan

    def test_default_transfer_concurrency_is_64(self):
        self.assertEqual(files_service.TRANSFER_CONCURRENCY, 64)
        signature = inspect.signature(files_service.transfer_file)
        self.assertEqual(signature.parameters["concurrency"].default, 64)

    def test_file_transfer_validation(self):
        directory = self.test_root / "validation"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "测试 文件.txt"
            source.write_bytes(b"hello")
            result = files_service.validate_file_transfer(
                "192.168.1.10", 4705, str(source)
            )
            self.assertEqual(result, source.resolve())
            self.assertEqual(
                files_service.validate_file_transfer(
                    "192.168.1.1-2", 4705, str(source)
                ),
                source.resolve(),
            )
            self.assertEqual(
                files_service.validate_file_transfer(
                    "192.168.1.0/24", 4705, str(source)
                ),
                source.resolve(),
            )
            with self.assertRaisesRegex(ValueError, "IP 格式错误"):
                files_service.validate_file_transfer(
                    "192.168.1.10-1", 4705, str(source)
                )
            with self.assertRaisesRegex(ValueError, "文件不存在"):
                files_service.validate_file_transfer(
                    "192.168.1.10", 4705, str(source) + ".missing"
                )
            with self.assertRaisesRegex(ValueError, "文件"):
                files_service.validate_file_transfer(
                    "192.168.1.10", 4705, str(directory)
                )
            with self.assertRaisesRegex(ValueError, "端口"):
                files_service.validate_file_transfer("192.168.1.10", 0, str(source))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_native_truncated_source_reports_partial_download(self):
        # 原生文件服务在传送期间发现源文件变小时返回错误码 3，界面必须给出
        # “只收到部分内容”的专门提示，而不是笼统的下载中断。
        directory = self.test_root / "truncated"
        directory.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        source = directory / "payload.bin"
        source.write_bytes(b"x" * 1000)

        class _FakeNativeServer:
            port = 12345

            @staticmethod
            def status():
                return {
                    "requested_stage": 2,
                    "bytes": 400,
                    "error": 3,
                    "served_count": 0,
                }

            @staticmethod
            def close():
                pass

        with patch(
            "NeoJiYuTrainer.System.Net.Native.file_server_create",
            return_value=_FakeNativeServer(),
        ):
            server = files_service.FileTransferServer([(source, "payload.bin", 1000)])
        self.assertFalse(server.poll_native())
        self.assertEqual(server.error, "文件源在传送期间被截短，目标只收到部分内容")
        self.assertTrue(server.downloaded.is_set())

    def test_native_read_error_reports_source_failure(self):
        directory = self.test_root / "read-error"
        directory.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        source = directory / "payload.bin"
        source.write_bytes(b"x" * 1000)

        class _FakeNativeServer:
            port = 12345

            @staticmethod
            def status():
                return {
                    "requested_stage": 2,
                    "bytes": 400,
                    "error": 5,
                    "served_count": 0,
                }

            @staticmethod
            def close():
                pass

        with patch(
            "NeoJiYuTrainer.System.Net.Native.file_server_create",
            return_value=_FakeNativeServer(),
        ):
            server = files_service.FileTransferServer([(source, "payload.bin", 1000)])
        self.assertFalse(server.poll_native())
        self.assertEqual(server.error, "文件源读取失败：读取源文件时出错")
        self.assertTrue(server.downloaded.is_set())

    def test_native_completion_overrides_earlier_retry_error(self):
        # curl --retry 成功后 served_count 已完整，之前的瞬时错误码不应再判失败。
        directory = self.test_root / "retry-success"
        directory.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        source = directory / "payload.bin"
        source.write_bytes(b"x" * 1000)

        class _FakeNativeServer:
            port = 12345

            @staticmethod
            def status():
                return {
                    "requested_stage": 2,
                    "bytes": 1000,
                    "error": 2,
                    "served_count": 1,
                }

            @staticmethod
            def close():
                pass

        with patch(
            "NeoJiYuTrainer.System.Net.Native.file_server_create",
            return_value=_FakeNativeServer(),
        ):
            server = files_service.FileTransferServer([(source, "payload.bin", 1000)])
        self.assertFalse(server.poll_native())
        self.assertEqual(server.error, "")
        self.assertTrue(server.downloaded.is_set())

    def test_file_transfer_supports_multiple_targets(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "multi-target"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            payload = b"multi-mode-payload"
            source.write_bytes(payload)
            reported = []
            sent = []

            scan = self._fake_range_scan(["192.168.1.1", "192.168.1.2", "192.168.1.3"])
            with (
                patch.object(
                    files_service.scan_service.scanner, "scan", side_effect=scan
                ),
                patch.object(
                    files_service,
                    "send",
                    side_effect=self._fake_send(payload=payload, sent=sent),
                ),
            ):
                result = files_service.transfer_file(
                    "192.168.1.1-3",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=5,
                    report=reported.append,
                )
            sent_hosts = sorted(item[1] for item in sent)
            expected = ["192.168.1.1", "192.168.1.2", "192.168.1.3"]
            self.assertEqual(scan.calls, [("192.168.1.1", "192.168.1.3")])
            self.assertEqual(sent_hosts, expected)
            self.assertEqual(result["targets"], expected)
            self.assertEqual(result["transferred"], expected)
            self.assertIsNone(result["port"])
            self.assertTrue(any("全部 3 个目标" in message for message in reported))
            self.assertTrue(
                any("目标 2/3（192.168.1.2）" in message for message in reported)
            )
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_file_transfer_continues_after_one_target_fails(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "multi-failure"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            source.write_bytes(b"partial-payload")
            sent = []

            with (
                patch.object(
                    files_service.scan_service.scanner,
                    "scan",
                    side_effect=self._fake_range_scan(["192.168.1.1", "192.168.1.2"]),
                ),
                patch.object(
                    files_service,
                    "send",
                    side_effect=self._fake_send(
                        payload=b"partial-payload",
                        skip=lambda target: target.endswith(".1"),
                        sent=sent,
                    ),
                ),
                self.assertRaisesRegex(RuntimeError, "完成 1/2 个目标") as failure,
            ):
                files_service.transfer_file(
                    "192.168.1.1-2",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=0.2,
                    attempts=1,
                    retry_delay=0,
                )
            self.assertIn("192.168.1.1", str(failure.exception))
            self.assertEqual([item[1] for item in sent], ["192.168.1.2"])
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_file_transfer_range_prescan_skips_offline_hosts(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "range-prescan"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            payload = b"range-payload"
            source.write_bytes(payload)
            sent = []
            reported = []
            scan = self._fake_range_scan(["192.168.1.2", "192.168.1.4"])
            with (
                patch.object(
                    files_service.scan_service.scanner, "scan", side_effect=scan
                ),
                patch.object(
                    files_service,
                    "send",
                    side_effect=self._fake_send(payload=payload, sent=sent),
                ),
            ):
                result = files_service.transfer_file(
                    "192.168.1.1-4",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=5,
                    report=reported.append,
                )
            self.assertEqual(scan.calls, [("192.168.1.1", "192.168.1.4")])
            self.assertEqual(
                sorted(item[1] for item in sent), ["192.168.1.2", "192.168.1.4"]
            )
            self.assertEqual(result["targets"], ["192.168.1.2", "192.168.1.4"])
            self.assertEqual(result["transferred"], ["192.168.1.2", "192.168.1.4"])
            self.assertTrue(any("先扫描范围内在线主机" in m for m in reported))
            self.assertTrue(any("范围内发现 2 台在线主机" in m for m in reported))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_file_transfer_range_without_online_hosts_does_not_send(self):
        directory = self.test_root / "range-empty"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            source.write_bytes(b"empty-range")
            scan = self._fake_range_scan([])
            reported = []
            with (
                patch.object(
                    files_service.scan_service.scanner, "scan", side_effect=scan
                ),
                patch.object(files_service, "send") as sender,
                self.assertRaisesRegex(RuntimeError, "没有发现.*在线主机"),
            ):
                files_service.transfer_file(
                    "192.168.1.1-4",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=5,
                    report=reported.append,
                )
            sender.assert_not_called()
            self.assertTrue(any("先扫描范围内在线主机" in m for m in reported))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_file_transfer_runs_targets_concurrently(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "concurrent"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            payload = b"concurrent-payload"
            source.write_bytes(payload)
            barrier = Barrier(2, timeout=5)
            with (
                patch.object(
                    files_service.scan_service.scanner,
                    "scan",
                    side_effect=self._fake_range_scan(["192.168.1.1", "192.168.1.2"]),
                ),
                patch.object(
                    files_service,
                    "send",
                    side_effect=self._fake_send(
                        payload=payload, before_fetch=lambda target: barrier.wait()
                    ),
                ),
            ):
                result = files_service.transfer_file(
                    "192.168.1.1-2",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=5,
                    concurrency=2,
                )
            # 两个目标必须同时在发送命令；若逐个串行，第一个线程会在栅栏超时失败。
            self.assertEqual(result["transferred"], ["192.168.1.1", "192.168.1.2"])
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_collect_transfer_items_expands_folders(self):
        directory = self.test_root / "collect"
        shutil.rmtree(directory, ignore_errors=True)
        (directory / "包" / "子目录").mkdir(parents=True)
        try:
            (directory / "包" / "a.txt").write_text("a", encoding="utf-8")
            (directory / "包" / "子目录" / "b.bin").write_bytes(b"bb")
            (directory / "单.txt").write_text("c", encoding="utf-8")
            items = files_service.collect_transfer_items(
                [directory / "包", directory / "单.txt", directory / "包" / "a.txt"]
            )
            relatives = [relative for _, relative, _ in items]
            self.assertEqual(
                relatives, ["包/a.txt", "包/子目录/b.bin", "单.txt", "a.txt"]
            )
            self.assertEqual([size for _, _, size in items], [1, 2, 1, 1])
            with self.assertRaisesRegex(ValueError, "文件夹中没有可传送的文件"):
                empty = directory / "空"
                empty.mkdir()
                files_service.collect_transfer_items([empty])
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_collect_transfer_items_rejects_conflicting_target_paths(self):
        directory = self.test_root / "conflict"
        shutil.rmtree(directory, ignore_errors=True)
        try:
            for name in ("A", "B"):
                (directory / name).mkdir(parents=True)
                (directory / name / "同名.txt").write_text(name, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "同一个目标路径"):
                files_service.collect_transfer_items(
                    [directory / "A" / "同名.txt", directory / "B" / "同名.txt"]
                )
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_relative_folder_paths_keep_top_level_name_without_traversal(self):
        directory = self.test_root / "relative"
        folder = directory / "包"
        (folder / "子").mkdir(parents=True)
        try:
            (folder / "子" / "a.txt").write_text("a", encoding="utf-8")
            previous = os.getcwd()
            folder_abs = folder.resolve()
            os.chdir(folder_abs)
            try:
                for raw in (".", os.path.join(str(folder_abs), "子", "..")):
                    items = files_service.collect_transfer_items([raw])
                    self.assertEqual([rel for _, rel, _ in items], ["包/子/a.txt"])
                parent_items = files_service.collect_transfer_items([".."])
                self.assertEqual(
                    [rel for _, rel, _ in parent_items],
                    ["relative/包/子/a.txt"],
                )
            finally:
                os.chdir(previous)
            with self.assertRaisesRegex(ValueError, "非法分段"):
                files_service.build_items_bootstrap_script(
                    [("../evil.txt", 1)], ["http://127.0.0.1:1/f/t"]
                )
            with self.assertRaisesRegex(ValueError, "非法分段"):
                files_service.normalize_transfer_items(
                    [(str(folder / "子" / "a.txt"), "../evil.txt")]
                )
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_format_size_boundaries_promote_unit_before_rounding(self):
        cases = {
            0: "0 B",
            1023: "1023 B",
            1024: "1.0 KiB",
            1536: "1.5 KiB",
            1024**2 - 1: "1.0 MiB",
            1024**2: "1.0 MiB",
            1024**3 - 1: "1.0 GiB",
        }
        for size, expected in cases.items():
            with self.subTest(size=size):
                self.assertEqual(files_service.format_size(size), expected)

    def test_file_server_sends_size_snapshot_when_source_grows(self):
        # 运行日志在传送期间持续追加；原生与 Python 回退都必须按开始传送时的
        # 大小快照发送，目标端引导脚本的精确大小校验才能通过。
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "snapshot-grow"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "Runtime.log"
            payload = b"snapshot-"
            source.write_bytes(payload)
            server = files_service.FileTransferServer(
                [(source, "Data/Log/Runtime.log", len(payload))],
                bind_host="127.0.0.1",
            )
            self.addCleanup(server.stop)
            server.bootstrap_script = "bootstrap"
            server.start()
            with source.open("ab") as handle:
                handle.write(b"appended-after-start")
            with urllib.request.urlopen(
                server.file_url("127.0.0.1"), timeout=5
            ) as response:
                self.assertEqual(int(response.headers["Content-Length"]), len(payload))
                self.assertEqual(response.read(), payload)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_bootstrap_script_restores_folder_structure(self):
        script = files_service.build_items_bootstrap_script(
            [("素材/说明.txt", 3), ("素材/第二章/示例.docx", 5)],
            ["http://192.168.1.10:1/f/t", "http://192.168.1.10:1/f/t/1"],
            desktop_dir=r"C:\Users\测试\Desktop",
        )
        self.assertIn('if not exist "%DESKTOP%\\素材" mkdir', script)
        self.assertIn('if not exist "%DESKTOP%\\素材\\第二章" mkdir', script)
        self.assertIn('set "TARGET=%DESKTOP%\\素材\\第二章\\示例.docx"', script)
        self.assertEqual(script.count("curl.exe"), 2)
        with self.assertRaisesRegex(ValueError, "不一致"):
            files_service.build_items_bootstrap_script([("a.txt", 1)], [])

    def test_file_transfer_serves_multiple_selected_files(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "multi-file"
        shutil.rmtree(directory, ignore_errors=True)
        (directory / "资料" / "子").mkdir(parents=True)
        try:
            (directory / "资料" / "a.txt").write_text("aaa", encoding="utf-8")
            (directory / "资料" / "子" / "b.txt").write_text("bbbb", encoding="utf-8")
            payloads = {}
            reported = []

            def collect_payloads(target, script):
                for line in script.splitlines():
                    if not line.startswith("curl.exe"):
                        continue
                    file_url = line.split('-o "%PART%" "', 1)[1].rstrip('"')
                    payloads[file_url.rsplit("/", 1)[-1]] = _download(file_url)

            items = files_service.collect_transfer_items([directory / "资料"])
            with patch.object(
                files_service,
                "send",
                side_effect=self._fake_send(on_script=collect_payloads),
            ):
                result = files_service.transfer_file(
                    "192.168.1.10",
                    4705,
                    None,
                    listen_ip="127.0.0.1",
                    timeout=5,
                    report=reported.append,
                    items=[(str(path), relative) for path, relative, _ in items],
                )
            self.assertEqual(sorted(payloads.values()), [b"aaa", b"bbbb"])
            self.assertEqual(result["file_count"], 2)
            self.assertEqual(result["files"], ["资料/a.txt", "资料/子/b.txt"])
            self.assertEqual(result["size"], 7)
            self.assertEqual(result["name"], "2 个文件")
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_listen_ip_must_be_unicast(self):
        for value in ("0.0.0.0", "255.255.255.255", "224.0.0.1", "240.0.0.1"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "单播"):
                files_service.validate_listen_ip(value)
        self.assertEqual(files_service.validate_listen_ip("127.0.0.1"), "127.0.0.1")

    def test_iter_files_treats_zero_inode_entries_by_path(self):
        directory = self.test_root / "zero-inode"
        (directory / "sub").mkdir(parents=True, exist_ok=True)
        (directory / "a.txt").write_text("a", encoding="utf-8")
        (directory / "sub" / "b.txt").write_text("b", encoding="utf-8")
        original_stat = type(directory).stat

        def fake_stat(path, *args, **kwargs):
            info = original_stat(path, *args, **kwargs)
            return SimpleNamespace(
                st_mode=info.st_mode,
                st_size=info.st_size,
                st_dev=0,
                st_ino=0,
            )

        with patch.object(type(directory), "stat", fake_stat):
            items = files_service.collect_transfer_items([directory])
        self.assertEqual(
            sorted(relative for _path, relative, _size in items),
            ["zero-inode/a.txt", "zero-inode/sub/b.txt"],
        )

    def test_fallback_target_write_error_waits_for_retry(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "fallback-write"
        directory.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        source = directory / "payload.bin"
        source.write_bytes(b"data")

        class FakeRequest:
            client_address = ("127.0.0.1", 50000)

            class wfile:
                @staticmethod
                def write(_data):
                    raise OSError("connection reset")

            @staticmethod
            def send_response(_code):
                pass

            @staticmethod
            def send_header(_key, _value):
                pass

            @staticmethod
            def end_headers():
                pass

        with (
            patch(
                "NeoJiYuTrainer.System.Net.Native.file_server_create",
                return_value=None,
            ),
            patch.object(files_service, "ERROR_GRACE_SECONDS", 0.15),
        ):
            server = files_service.FileTransferServer([(source, "payload.bin", 4)])
            self.addCleanup(server.close)
            server._send_file(FakeRequest(), 0)
            self.assertFalse(server.downloaded.is_set())
            self.assertTrue(server.downloaded.wait(1))
        self.assertIn("目标下载中断", server.error)

    def test_file_transfer_script_name_is_unique_per_token(self):
        first = files_service.build_transfer_command(
            "http://192.168.1.10:54321/b/tokenA"
        )
        second = files_service.build_transfer_command(
            "http://192.168.1.10:54321/b/tokenB"
        )
        self.assertNotEqual(first, second)
        self.assertIn("%TEMP%\\jyt-kenA.cmd", first)
        self.assertIn("%TEMP%\\jyt-kenB.cmd", second)

    def test_file_transfer_command_and_bootstrap_script(self):
        command = files_service.build_transfer_command(
            "http://192.168.1.10:54321/b/token"
        )
        self.assertIn("cmd /c curl ", command)
        self.assertNotIn("powershell", command.lower())
        self.assertIn("http://192.168.1.10:54321/b/token", command)
        self.assertLessEqual(
            len(command.encode("utf-16le")) // 2, constants.COMMAND_MAX_BYTES // 2
        )
        with self.assertRaisesRegex(ValueError, "报文容量"):
            files_service.build_transfer_command("http://" + "a" * 400)
        script = files_service.build_bootstrap_script(
            "http://192.168.1.10:54321/f/token",
            "报告 100% O'Brien.txt",
            12,
            desktop_dir=r"C:\Users\测试\Desktop",
        )
        self.assertIn("curl.exe", script)
        self.assertIn("报告 100%% O'Brien.txt", script)
        self.assertIn('set "DESKTOP=C:\\Users\\测试\\Desktop"', script)
        self.assertIn('"%%~zA"=="12"', script)
        self.assertNotIn("powershell", script.lower())

    def test_file_transfer_retries_udp_command_until_target_requests_file(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "retry"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            source.write_bytes(b"retry-payload")
            sends = []
            server_holder = []

            def retry_on_second_send(target, script):
                if len(sends) == 2:
                    server = server_holder[0]
                    with urllib.request.urlopen(
                        server.file_url("127.0.0.1"), timeout=5
                    ) as response:
                        self.assertEqual(response.read(), b"retry-payload")

            original_init = files_service.FileTransferServer.__init__

            def capture_server(server, *args, **kwargs):
                original_init(server, *args, **kwargs)
                server_holder.append(server)

            with (
                patch.object(
                    files_service,
                    "send",
                    side_effect=self._fake_send(
                        sent=sends,
                        on_script=retry_on_second_send,
                        fetch_script=False,
                    ),
                ),
                patch.object(
                    files_service.FileTransferServer, "__init__", capture_server
                ),
            ):
                files_service.transfer_file(
                    "192.168.1.10",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=5,
                    attempts="3",
                    retry_delay="0.01",
                )
            self.assertEqual(len(sends), 2)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_file_transfer_timeout_reports_connection_stage(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "timeout-stage"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            source.write_bytes(b"data")
            with (
                patch.object(files_service, "send", return_value=1),
                self.assertRaisesRegex(
                    RuntimeError,
                    "等待目标访问文件服务超时：目标未访问文件服务.*发送端 IP",
                ) as captured,
            ):
                files_service.transfer_file(
                    "192.168.1.10",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=0.2,
                    attempts=1,
                )
            self.assertIn("本机防火墙允许该程序入站", str(captured.exception))
            self.assertNotIn("本机防火墙已放行", str(captured.exception))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_file_transfer_retry_log_uses_actual_wait(self):
        # 最后一次下发不再单独等待 retry_delay，日志不能仍写固定等待秒数。
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "retry-log"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            source.write_bytes(b"data")
            records = []

            def record(category, message, details=""):
                records.append((message, details))

            with (
                patch.object(files_service.runtime, "debug", side_effect=record),
                patch.object(files_service, "send", return_value=1),
                self.assertRaisesRegex(RuntimeError, "等待目标访问文件服务超时"),
            ):
                files_service.transfer_file(
                    "192.168.1.10",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=0.2,
                    attempts=3,
                    retry_delay=0.5,
                )
            timeouts = [
                details
                for message, details in records
                if message == "等待目标响应命令超时"
            ]
            self.assertEqual(len(timeouts), 2)
            self.assertIn("第 1/3 次；0.5 秒", timeouts[0])
            self.assertIn("第 2/3 次；0.5 秒", timeouts[1])
            last = [
                details
                for message, details in records
                if message == "最后一次下发后未立即响应"
            ]
            self.assertEqual(last, ["目标：192.168.1.10；第 3/3 次"])
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_file_transfer_uses_http_server_and_sends_command(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "server"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            payload = b"file-payload" * 100
            source.write_bytes(payload)
            reported = []
            desktop = directory / "desktop"
            desktop.mkdir()
            sent = []

            with patch.object(
                files_service,
                "send",
                side_effect=self._fake_send(payload=payload, sent=sent),
            ):
                result = files_service.transfer_file(
                    "192.168.1.10",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=5,
                    report=reported.append,
                    desktop_dir=str(desktop),
                )
            self.assertEqual(result["name"], "payload.bin")
            self.assertEqual(result["size"], len(payload))
            self.assertEqual(sent[0][1:], ("192.168.1.10", 4705, 1, 0))
            self.assertTrue(any("下载文件" in message for message in reported))
            self.assertTrue(any("目标已下载文件" in message for message in reported))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_file_transfer_timeout_and_cancellation(self):
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        directory = self.test_root / "timeout"
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        try:
            source = directory / "payload.bin"
            source.write_bytes(b"data")
            with (
                patch.object(files_service, "send", return_value=1),
                self.assertRaisesRegex(RuntimeError, "超时"),
            ):
                files_service.transfer_file(
                    "192.168.1.10",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=0.2,
                )
            stopped = Event()
            stopped.set()
            with self.assertRaisesRegex(RuntimeError, "操作已取消"):
                files_service.transfer_file(
                    "192.168.1.10",
                    4705,
                    str(source),
                    listen_ip="127.0.0.1",
                    timeout=1,
                    cancel_event=stopped,
                )
        finally:
            shutil.rmtree(directory, ignore_errors=True)

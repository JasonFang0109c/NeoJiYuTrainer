# SPDX-License-Identifier: MIT
"""按模块组织的离线回归测试。"""

import socket
from threading import Event
from unittest.mock import MagicMock, call, patch

import NeoJiYuTrainer.Features.Send.Data as send_data
import NeoJiYuTrainer.Features.Send.Service as send_service
import NeoJiYuTrainer.Packets.BlueScreen as blue_screen
import NeoJiYuTrainer.Packets.Codec as codec
import NeoJiYuTrainer.Packets.Constants as constants
import NeoJiYuTrainer.Packets.Elevated as elevated
import NeoJiYuTrainer.System.Net.Data as net_data
import NeoJiYuTrainer.System.Net.Reachability as reachability
import NeoJiYuTrainer.System.Net.Udp as udp
from NeoJiYuTrainerTests.Fixtures.Offline import OfflineCase


class SendTests(OfflineCase):
    def setUp(self):
        # 这些用例验证 Python 回退实现；原生路径由专门的用例覆盖。
        super().setUp()
        patcher = patch.object(udp.native, "send_tracked", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_options_validation(self):
        good = send_data.SendOptions("192.168.1.10", message="通知")
        send_service.validate_options(good)
        send_service.validate_options(send_data.SendOptions("192.168.1.10", extra="l"))
        bad_cases = [
            send_data.SendOptions("", message="通知"),
            send_data.SendOptions("bad-address", message="通知"),
            send_data.SendOptions("192.168.1.10"),
            send_data.SendOptions("192.168.1.10", port=0, message="通知"),
            send_data.SendOptions("192.168.1.10", loops=0, message="通知"),
            send_data.SendOptions("192.168.1.10", interval=-1, message="通知"),
            send_data.SendOptions("192.168.1.10", message="通知", extra="nc"),
        ]
        for options in bad_cases:
            with self.subTest(options=options), self.assertRaises(ValueError):
                send_service.validate_options(options)

    def test_packet_preparation(self):
        options = send_data.SendOptions("192.168.1.10", message="a" * 449)
        packets = send_service.prepare_packets(options)
        self.assertEqual(len(packets), 2)
        self.assertEqual(
            self.message_text(packets[0]) + self.message_text(packets[1]), "a" * 449
        )

        options.extra = "s"
        packets = send_service.prepare_packets(options)
        self.assertIsNot(packets[-1], constants.basicCMD["-s"])

        packets = send_service.prepare_packets(
            send_data.SendOptions("192.168.1.10", extra="l")
        )
        self.assertEqual(len(packets), 1)
        self.assertEqual(self.command_text(packets[0]), constants.LOGOFF_COMMAND)

        # 蓝屏会真起本机 HTTP 服务，先放开网络守卫。
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        packets = send_service.prepare_packets(
            send_data.SendOptions("192.168.1.10", extra="b")
        )
        # 蓝屏脚本由本机 HTTP 托管，只发一条让目标取回执行的命令。
        self.assertEqual(len(packets), 1)
        command = self.command_text(packets[0])
        self.assertIn("DownloadString", command)
        self.assertRegex(command, r"/bs-[A-Za-z0-9_-]+\.ps1")

    def test_command_uses_hosted_script(self):
        # 命令正文不进报文，改由本机 HTTP 托管脚本注册 SYSTEM 计划任务。
        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        packets = send_service.prepare_packets(
            send_data.SendOptions("127.0.0.1", command="whoami")
        )
        self.assertEqual(len(packets), 1)
        command = self.command_text(packets[0])
        self.assertIn("DownloadString", command)
        self.assertRegex(command, r"/e-[A-Za-z0-9_-]+\.ps1")
        # 命令超过命令通道容量也能发：正文只经脚本下发。
        long_command = "cmd /c echo " + "a" * 500
        packets = send_service.prepare_packets(
            send_data.SendOptions("127.0.0.1", command=long_command)
        )
        self.assertEqual(len(packets), 1)

    def test_gui_send_uses_bytes_and_shared_transport(self):
        options = send_data.SendOptions(
            "192.168.1.10", message="a" * 700, loops=2, interval=0
        )
        first = MagicMock()
        second = MagicMock()
        packets = [
            bytes(codec.pkg_sendlist("-msg", chunk))
            for chunk in codec.split_message(options.message)
        ]
        with (
            patch.object(udp, "get_ip", return_value=["模拟目标甲", "模拟目标乙"]),
            patch.object(socket, "socket", side_effect=[first, second]),
            patch.object(
                udp,
                "ping_hosts",
                return_value={"模拟目标甲": True, "模拟目标乙": True},
            ),
        ):
            outcome = send_service.execute_send_report(options)
        self.assertEqual(outcome.sent, len(packets) * 4)
        # 每个目标各自建连接，轮询两轮后各发一遍完整报文序列。
        for client, host in ((first, "模拟目标甲"), (second, "模拟目标乙")):
            self.assertEqual(client.connect.call_args, call((host, 4705)))
            self.assertEqual(
                client.send.call_args_list,
                [call(packet) for _ in range(2) for packet in packets],
            )
            client.close.assert_called_once()
        self.assertEqual(len(outcome.deliveries), 2)
        self.assertTrue(all(item.ok for item in outcome.deliveries))

    def test_range_prescan_filters_online_targets(self):
        options = send_data.SendOptions("192.168.1.1-3", message="通知")
        reports = []
        captured = {}

        def fake_scan(start, end, progress=None, cancel=None, on_host=None):
            captured["range"] = (start, end)
            if progress is not None:
                progress(3, 3)
            return {"hosts": [{"ip": "192.168.1.2", "mac": "AA"}], "total": 3}

        def fake_send(
            packets,
            target_ip,
            port=4705,
            loops=1,
            interval=22,
            report=None,
            cancel_event=None,
            hosts=None,
        ):
            captured["hosts"] = hosts
            captured["target"] = target_ip
            return net_data.SendOutcome(
                sent=len(packets),
                deliveries=(
                    net_data.Delivery(
                        "192.168.1.2", len(packets), net_data.DeliveryState.DELIVERED
                    ),
                ),
            )

        with (
            patch.object(send_service, "send_tracked", side_effect=fake_send),
            patch.object(
                send_service.scan_service, "scan", side_effect=fake_scan
            ) as scan,
        ):
            outcome = send_service.execute_send_report(options, reports.append)
        self.assertEqual(captured["range"], ("192.168.1.1", "192.168.1.3"))
        self.assertEqual(captured["hosts"], ["192.168.1.2"])
        self.assertEqual(captured["target"], "192.168.1.1-3")
        self.assertEqual(len(outcome.deliveries), 1)
        scan.assert_called_once()
        self.assertTrue(any("先扫描范围内在线主机" in m for m in reports))
        self.assertTrue(any("范围内发现 1 台在线主机" in m for m in reports))
        self.assertTrue(any("目标数量：1，报文数量：1" in m for m in reports))

    def test_range_prescan_applies_to_command_and_device_targets(self):
        for options in (
            send_data.SendOptions("192.168.1.1-3", command="whoami"),
            send_data.SendOptions("192.168.1.1-3", extra="r"),
        ):
            with self.subTest(options=options):

                def fake_scan(start, end, progress=None, cancel=None, on_host=None):
                    return {"hosts": [{"ip": "192.168.1.2", "mac": "AA"}], "total": 3}

                captured = {}

                def fake_send(
                    packets,
                    target_ip,
                    port=4705,
                    loops=1,
                    interval=22,
                    report=None,
                    cancel_event=None,
                    hosts=None,
                    captured=captured,
                ):
                    captured["hosts"] = hosts
                    return net_data.SendOutcome(sent=1, deliveries=())

                with (
                    patch.object(send_service, "prepare_packets", return_value=[[1]]),
                    patch.object(send_service, "send_tracked", side_effect=fake_send),
                    patch.object(
                        send_service.scan_service, "scan", side_effect=fake_scan
                    ),
                ):
                    send_service.execute_send_report(options)
                self.assertEqual(captured["hosts"], ["192.168.1.2"])

    def test_range_without_online_hosts_does_not_prepare_or_send(self):
        options = send_data.SendOptions("192.168.1.1-3", message="通知")
        with (
            patch.object(
                send_service.scan_service,
                "scan",
                return_value={"hosts": [], "total": 3},
            ),
            patch.object(send_service, "prepare_packets") as prepare,
            patch.object(send_service, "send_tracked") as send,
            self.assertRaisesRegex(RuntimeError, "没有发现.*在线主机"),
        ):
            send_service.execute_send_report(options)
        prepare.assert_not_called()
        send.assert_not_called()

    def test_single_target_does_not_scan_or_pass_explicit_hosts(self):
        options = send_data.SendOptions("192.168.1.10", message="通知")
        with (
            patch.object(send_service.scan_service, "scan") as scan,
            patch.object(
                send_service,
                "send_tracked",
                return_value=net_data.SendOutcome(sent=0, deliveries=()),
            ) as send,
        ):
            send_service.execute_send_report(options)
        scan.assert_not_called()
        self.assertNotIn("hosts", send.call_args.kwargs)

    def test_cancellation_before_send_opens_no_socket(self):
        stopped = Event()
        stopped.set()
        options = send_data.SendOptions(
            "192.168.1.10", message="通知", cancel_event=stopped
        )
        with (
            patch.object(udp, "get_ip", return_value=["模拟目标"]),
            patch.object(udp.native, "send") as sender,
            self.assertRaisesRegex(RuntimeError, "操作已取消"),
        ):
            send_service.execute_send(options)
        sender.assert_not_called()

    def test_cancellation_interrupts_long_interval(self):
        stopped = Event()
        options = send_data.SendOptions(
            "192.168.1.10", message="通知", loops=2, interval=3600, cancel_event=stopped
        )
        fake_socket = MagicMock()
        fake_socket.__enter__.return_value = fake_socket

        def report(message):
            if "轮已发送" in message:
                stopped.set()

        with (
            patch.object(udp, "get_ip", return_value=["模拟目标"]),
            patch.object(socket, "socket", return_value=fake_socket),
            self.assertRaisesRegex(RuntimeError, "操作已取消"),
        ):
            send_service.execute_send(options, report)
        fake_socket.send.assert_called_once()
        fake_socket.close.assert_called_once()

    def test_send_error_propagates_from_the_native_library(self):
        with (
            patch.object(udp, "get_ip", return_value=["模拟目标"]),
            patch.object(
                udp.native, "send", side_effect=OSError("模拟发送失败")
            ) as sender,
            self.assertRaisesRegex(OSError, "模拟发送失败"),
        ):
            udp.send([[1, 2, 3]], "模拟目标")
        sender.assert_called_once()

    def test_send_tracked_closes_sockets_when_setup_fails(self):
        first = MagicMock()
        with (
            patch.object(udp, "get_ip", return_value=["甲", "乙"]),
            patch.object(
                socket,
                "socket",
                side_effect=[first, OSError("模拟套接字创建失败")],
            ),
            self.assertRaisesRegex(OSError, "模拟套接字创建失败"),
        ):
            udp.send_tracked([[1]], "模拟目标", interval=0)
        first.close.assert_called_once()

    def test_hosted_servers_keep_previous_address_alive(self):
        for registry in (blue_screen._servers, elevated._SERVERS):
            for server in list(registry):
                server.close()
            registry.clear()
        self.addCleanup(setattr, blue_screen, "_servers", [])
        self.addCleanup(setattr, elevated, "_SERVERS", [])

        self.network_guard.stop()
        self.addCleanup(self.network_guard.start)
        with patch.object(
            blue_screen, "detect_local_ip", side_effect=["192.0.2.10", "198.51.100.10"]
        ):
            first_blue = blue_screen._running_server("192.0.2.1")
            second_blue = blue_screen._running_server("198.51.100.1")
        self.assertNotEqual(first_blue, second_blue)
        # 旧服务保留到 TTL，上一批目标仍能取回脚本。
        self.assertFalse(first_blue.closed)
        self.assertEqual(second_blue.host, "198.51.100.10")

        with patch.object(
            elevated, "detect_local_ip", side_effect=["192.0.2.10", "198.51.100.10"]
        ):
            first_elevated = elevated._running_server("192.0.2.1", "whoami")
            second_elevated = elevated._running_server("198.51.100.1", "whoami")
        self.assertNotEqual(first_elevated, second_elevated)
        self.assertFalse(first_elevated.closed)
        self.assertEqual(second_elevated.host, "198.51.100.10")

        self.addCleanup(first_blue.close)
        self.addCleanup(second_blue.close)
        self.addCleanup(first_elevated.close)
        self.addCleanup(second_elevated.close)

    def test_send_tracked_uses_explicit_hosts_without_expanding_target(self):
        rows = [{"host": "10.0.0.2", "sent": 1, "state": 0, "detail": ""}]
        with (
            patch.object(udp, "get_ip") as get_ip,
            patch.object(
                udp.native, "send_tracked", return_value=(1, rows)
            ) as native_send,
        ):
            outcome = udp.send_tracked(
                [[1]], "192.168.1.1-3", hosts=["10.0.0.2"], interval=0
            )
        get_ip.assert_not_called()
        self.assertEqual(native_send.call_args.args[1], ["10.0.0.2"])
        self.assertEqual([item.host for item in outcome.deliveries], ["10.0.0.2"])

    def test_send_uses_explicit_hosts_without_expanding_target(self):
        with (
            patch.object(udp, "get_ip") as get_ip,
            patch.object(udp.native, "send", return_value=1) as native_send,
        ):
            sent = udp.send([[1]], "192.168.1.1-3", hosts=["10.0.0.2"])
        self.assertEqual(sent, 1)
        get_ip.assert_not_called()
        self.assertEqual(native_send.call_args.args[1], ["10.0.0.2"])

    def test_send_tracked_marks_rejected_and_unreachable_targets(self):
        rejected = MagicMock()
        rejected.send.side_effect = ConnectionResetError("端口不可达")
        unreachable = MagicMock()
        unreachable.connect.side_effect = OSError("网络不可达")
        with (
            patch.object(udp, "get_ip", return_value=["甲", "乙"]),
            patch.object(socket, "socket", side_effect=[rejected, unreachable]),
        ):
            outcome = udp.send_tracked([[1, 2, 3]], "模拟目标", interval=0)
        self.assertEqual(outcome.sent, 0)
        self.assertEqual(
            [item.state for item in outcome.deliveries],
            [net_data.DeliveryState.REJECTED, net_data.DeliveryState.UNREACHABLE],
        )
        self.assertEqual(outcome.failed, outcome.deliveries)

    def test_send_tracked_confirms_silent_targets_with_echo(self):
        client = MagicMock()
        with (
            patch.object(udp, "get_ip", return_value=["10.0.0.5"]),
            patch.object(socket, "socket", return_value=client),
            patch.object(udp, "ping_hosts", return_value={"10.0.0.5": True}),
        ):
            outcome = udp.send_tracked([[1], [2]], "模拟目标", interval=0)
        self.assertEqual(outcome.sent, 2)
        self.assertTrue(outcome.deliveries[0].ok)
        self.assertEqual(outcome.failed, ())

    def test_reachability_ignores_addresses_it_cannot_probe(self):
        self.assertEqual(reachability.ping_hosts([]), {})
        self.assertEqual(reachability.ping_hosts(["not-an-address"]), {})

    def test_send_tracked_reports_targets_that_never_answer(self):
        client = MagicMock()
        with (
            patch.object(udp, "get_ip", return_value=["10.0.0.6"]),
            patch.object(socket, "socket", return_value=client),
            patch.object(udp, "ping_hosts", return_value={"10.0.0.6": False}),
        ):
            outcome = udp.send_tracked([[1]], "模拟目标", interval=0)
        self.assertEqual(
            [item.state for item in outcome.deliveries],
            [net_data.DeliveryState.NO_RESPONSE],
        )
        self.assertEqual(outcome.deliveries[0].state.text, "失败：目标未响应")

    def test_send_tracked_treats_unavailable_echo_probe_as_sent(self):
        client = MagicMock()
        with (
            patch.object(udp, "get_ip", return_value=["10.0.0.7"]),
            patch.object(socket, "socket", return_value=client),
            patch.object(udp, "ping_hosts", return_value={}),
        ):
            outcome = udp.send_tracked([[1]], "模拟目标", interval=0)
        self.assertEqual(
            [item.state for item in outcome.deliveries],
            [net_data.DeliveryState.DELIVERED],
        )


class NativeTrackedSendTests(OfflineCase):
    """原生送达判定的 Python 适配层。"""

    def test_native_rows_map_to_delivery_states(self):
        rows = [
            {"host": "192.0.2.1", "sent": 2, "state": 0, "detail": ""},
            {"host": "192.0.2.2", "sent": 0, "state": 1, "detail": ""},
            {
                "host": "192.0.2.3",
                "sent": 0,
                "state": 2,
                "detail": "network unreachable",
            },
            {
                "host": "192.0.2.4",
                "sent": 0,
                "state": 3,
                "detail": "host may be offline or blocks ICMP echo",
            },
        ]
        with (
            patch.object(udp, "get_ip", return_value=[row["host"] for row in rows]),
            patch.object(udp.native, "send_tracked", return_value=(2, rows)),
        ):
            outcome = udp.send_tracked([[1], [2]], "模拟目标", interval=0)
        self.assertEqual(outcome.sent, 2)
        self.assertEqual(
            [item.state for item in outcome.deliveries],
            [
                net_data.DeliveryState.DELIVERED,
                net_data.DeliveryState.REJECTED,
                net_data.DeliveryState.UNREACHABLE,
                net_data.DeliveryState.NO_RESPONSE,
            ],
        )
        self.assertIn("ICMP", outcome.deliveries[3].detail)

    def test_native_probe_failure_detail_is_preserved(self):
        rows = [
            {
                "host": "192.0.2.4",
                "sent": 0,
                "state": 3,
                "detail": "ICMP handle unavailable",
            }
        ]
        with (
            patch.object(udp, "get_ip", return_value=["192.0.2.4"]),
            patch.object(udp.native, "send_tracked", return_value=(0, rows)),
        ):
            outcome = udp.send_tracked([[1]], "模拟目标", interval=0)
        self.assertEqual(outcome.deliveries[0].detail, "ICMP handle unavailable")

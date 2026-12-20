# SPDX-License-Identifier: MIT
"""JiyuGuard 驱动用户态接口测试。"""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.System.Windows import DriverLoader as driver


class DriverProtocolTests(unittest.TestCase):
    def setUp(self):
        # 安装驱动需要管理员；协议与参数测试只验证 sc 调用，假造权限。
        self.admin = patch.object(driver, "is_admin", return_value=True)
        self.admin.start()
        self.addCleanup(self.admin.stop)

    def test_ctl_codes_match_windows_layout(self):
        # CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800..0x804, METHOD_BUFFERED,
        # FILE_ANY_ACCESS) 的完整结果，与 IoCtl.h 和已签名产物绑定。
        self.assertEqual(driver.IOCTL_PROTECT, 0x00222000)
        self.assertEqual(driver.IOCTL_UNPROTECT, 0x00222004)
        self.assertEqual(driver.IOCTL_KILL, 0x00222008)
        self.assertEqual(driver.IOCTL_STATUS, 0x0022200C)
        self.assertEqual(driver.IOCTL_CLEAR, 0x00222010)

    def test_user_mode_structs_match_driver_headers(self):
        # JIYU_GUARD_KILL_REQUEST (two uint32 + one uint64) 与
        # JIYU_GUARD_STATUS (four uint32) 都是 1 字节对齐的固定布局。
        self.assertEqual(struct.calcsize("<IIQ"), 16)
        self.assertEqual(struct.calcsize("<IIII"), 16)
        status = struct.unpack("<IIII", struct.pack("<IIII", 2, 3, 1, 0))
        self.assertEqual(status, (2, 3, 1, 0))
        self.assertEqual(driver.DRIVER_PROTOCOL_VERSION, 2)

    def test_available_requires_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "JiYuGuardDriver.sys"
            with patch.object(driver.sys, "platform", "win32"):
                self.assertFalse(driver.available(path))
                path.write_bytes(b"MZ")
                self.assertTrue(driver.available(path))

    def test_status_decodes_payload(self):
        session = driver.DriverSession(Path("unused.sys"))
        payload = struct.pack("<IIII", 2, 3, 1, 1)
        with patch.object(session, "_ioctl", return_value=payload):
            status = session.status()
        self.assertEqual(status.version, 2)
        self.assertEqual(status.protected_count, 3)
        self.assertTrue(status.callback_active)
        self.assertTrue(status.monitor_active)

    def test_status_rejects_protocol_mismatch(self):
        session = driver.DriverSession(Path("unused.sys"))
        payload = struct.pack("<IIII", 1, 0, 1, 0)
        with (
            patch.object(session, "_ioctl", return_value=payload),
            self.assertRaises(OSError),
        ):
            session.status()

    def test_protect_and_kill_pack_arguments(self):
        session = driver.DriverSession(Path("unused.sys"))
        calls = []
        with patch.object(
            session,
            "_ioctl",
            side_effect=lambda code, data, size=0: calls.append((code, data)),
        ):
            session.protect(123)
            session.kill(456, 7, 123456789)
        self.assertEqual(calls[0], (driver.IOCTL_PROTECT, struct.pack("<I", 123)))
        self.assertEqual(
            calls[1],
            (driver.IOCTL_KILL, struct.pack("<IIQ", 456, 7, 123456789)),
        )

    def test_kernel_kill_opens_and_closes_session(self):
        fake = unittest.mock.MagicMock()
        with (
            patch.object(driver, "DriverSession", return_value=fake),
            patch.object(driver, "process_creation_time", return_value=1),
            patch.object(driver, "is_process_alive", return_value=False),
        ):
            self.assertTrue(driver.kernel_kill(123, 9))
        fake.open.assert_called_once_with()
        fake.kill.assert_called_once_with(123, 9, 1)
        fake.close.assert_called_once_with()

    def test_kernel_kill_honors_explicit_creation(self):
        fake = unittest.mock.MagicMock()
        with (
            patch.object(driver, "DriverSession", return_value=fake),
            patch.object(driver, "process_creation_time") as creation,
            patch.object(driver, "is_process_alive", return_value=False),
        ):
            self.assertTrue(driver.kernel_kill(123, 9, creation=777))
        creation.assert_not_called()
        fake.kill.assert_called_once_with(123, 9, 777)
        fake.close.assert_called_once_with()

    def test_kernel_kill_returns_true_when_process_exits_before_ioctl(self):
        fake = unittest.mock.MagicMock()
        fake.kill.side_effect = OSError("process already gone")
        with (
            patch.object(driver, "DriverSession", return_value=fake),
            patch.object(driver, "process_creation_time", return_value=1),
            patch.object(driver, "is_process_alive", return_value=False),
        ):
            self.assertTrue(driver.kernel_kill(123))
        fake.kill.assert_called_once_with(123, 1, 1)
        fake.close.assert_called_once_with()

    def test_kernel_kill_returns_false_when_process_survives(self):
        fake = unittest.mock.MagicMock()
        with (
            patch.object(driver, "DriverSession", return_value=fake),
            patch.object(driver, "process_creation_time", return_value=1),
            patch.object(driver, "is_process_alive", return_value=True),
            patch.object(driver.time, "monotonic", side_effect=[0.0, 2.0]),
        ):
            self.assertFalse(driver.kernel_kill(123, 9))
        fake.kill.assert_called_once_with(123, 9, 1)
        fake.close.assert_called_once_with()

    def test_kernel_kill_returns_false_when_driver_missing(self):
        fake = unittest.mock.MagicMock()
        fake.open.side_effect = OSError("missing")
        with (
            patch.object(driver, "DriverSession", return_value=fake),
            patch.object(driver, "process_creation_time", return_value=1),
            patch.object(driver, "is_process_alive", return_value=True),
        ):
            self.assertFalse(driver.kernel_kill(123))
        fake.kill.assert_not_called()
        fake.close.assert_called_once_with()

    def test_service_state_does_not_treat_not_running_as_running(self):
        session = driver.DriverSession(Path("C:/driver.sys"))
        for output, expected in (
            ("STATE : 4 RUNNING (pid 1)", "running"),
            ("STATE : 1 STOPPED", "stopped"),
            ("STATE : 2 NOT_RUNNING", "stopped"),
            ("STATE : 3 NOT_RUNNING", "stopped"),
        ):
            with (
                self.subTest(output=output),
                patch.object(
                    driver.Native,
                    "driver_service_command",
                    return_value=(0, output),
                ),
            ):
                self.assertEqual(session.service_state(), expected)

    def test_run_sc_delegates_to_native_host(self):
        session = driver.DriverSession(Path("C:/driver.sys"))
        with patch.object(
            driver.Native,
            "driver_service_command",
            return_value=(0, "[SC] QueryService SUCCESS"),
        ) as command:
            code, output = session._run_sc("query", driver.SERVICE_NAME)
        command.assert_called_once_with("query", driver.SERVICE_NAME)
        self.assertEqual(code, 0)
        self.assertEqual(output, "[SC] QueryService SUCCESS")

    def test_delete_registry_tree_delegates_to_native_host(self):
        with patch.object(
            driver.Native, "delete_registry_tree", return_value=0
        ) as delete:
            driver._delete_registry_tree("SYSTEM\\CurrentControlSet\\Services\\X")
        delete.assert_called_once_with("SYSTEM\\CurrentControlSet\\Services\\X")

    def test_delete_registry_tree_ignores_missing_key(self):
        with patch.object(driver.Native, "delete_registry_tree", return_value=2):
            driver._delete_registry_tree("SYSTEM\\CurrentControlSet\\Services\\X")

    def test_delete_registry_tree_raises_other_errors(self):
        with (
            patch.object(driver.Native, "delete_registry_tree", return_value=5),
            self.assertRaises(OSError),
        ):
            driver._delete_registry_tree("SYSTEM\\CurrentControlSet\\Services\\X")

    def test_install_rejects_non_admin_before_touching_service(self):
        session = driver.DriverSession(Path("C:/driver.sys"))
        with (
            patch.object(driver, "is_admin", return_value=False),
            patch.object(session, "_ensure_driver_file") as ensure,
            patch.object(session, "_run_sc") as run_sc,
            self.assertRaises(OSError),
        ):
            session.install()
        ensure.assert_not_called()
        run_sc.assert_not_called()

    def test_installed_driver_dir_uses_portable_data_dir(self):
        with patch.object(
            driver, "portable_data_dir", return_value=Path("C:/app/Data")
        ):
            self.assertEqual(driver.installed_driver_dir(), Path("C:/app/Data/Driver"))

    def test_install_creates_missing_service(self):
        install_path = Path("C:/app/Data/Driver/JiYuGuardDriver.sys")
        session = driver.DriverSession(Path("C:/driver.sys"))
        calls = []

        def fake_run(*args):
            calls.append(args)
            return (0, "")

        with (
            patch.object(session, "_ensure_driver_file", return_value=install_path),
            patch.object(session, "service_state", return_value="absent"),
            patch.object(session, "_run_sc", side_effect=fake_run),
        ):
            session.install()
        self.assertEqual(calls[0][0], "create")
        self.assertIn(str(install_path), " ".join(calls[0]))
        self.assertEqual(calls[0][3], str(install_path))
        self.assertNotIn(f'"{install_path}"', calls[0])
        self.assertEqual(calls[1], ("start", "JiyuGuardDriver"))

    def test_install_retries_after_marked_for_delete(self):
        install_path = Path("C:/app/Data/Driver/JiYuGuardDriver.sys")
        session = driver.DriverSession(Path("C:/driver.sys"))
        calls = []
        results = [
            (1, "[SC] CreateService FAILED 1072: The service is marked for deletion"),
            (0, "SUCCESS"),
            (0, "SUCCESS"),
        ]

        def fake_run(*args):
            calls.append(args)
            return results[len(calls) - 1]

        with (
            patch.object(session, "_ensure_driver_file", return_value=install_path),
            patch.object(session, "service_state", return_value="absent"),
            patch.object(session, "_run_sc", side_effect=fake_run),
            patch.object(session, "_force_delete_service_key") as force,
        ):
            session.install()
        force.assert_called_once_with()
        self.assertEqual([call[0] for call in calls], ["create", "create", "start"])

    def test_install_treats_running_service_as_success(self):
        install_path = Path("C:/app/Data/Driver/JiYuGuardDriver.sys")
        session = driver.DriverSession(Path("C:/driver.sys"))

        def fake_run(*args):
            return (1, "[SC] StartService FAILED 1056: already running")

        with (
            patch.object(session, "_ensure_driver_file", return_value=install_path),
            patch.object(session, "service_state", return_value="stopped"),
            patch.object(session, "_service_image_path", return_value=None),
            patch.object(session, "_run_sc", side_effect=fake_run),
        ):
            session.install()

    def test_install_rebuilds_service_when_image_path_is_stale(self):
        install_path = Path("C:/app/Data/Driver/JiYuGuardDriver.sys")
        session = driver.DriverSession(Path("C:/driver.sys"))
        calls = []

        def fake_run(*args):
            calls.append(args)
            return (0, "")

        with (
            patch.object(session, "_ensure_driver_file", return_value=install_path),
            patch.object(session, "service_state", return_value="stopped"),
            patch.object(
                session,
                "_service_image_path",
                return_value=r"C:\Users\me\AppData\Local\Temp\_MEI123\driver.sys",
            ),
            patch.object(session, "_run_sc", side_effect=fake_run),
            patch.object(session, "_force_delete_service_key") as force,
        ):
            session.install()
        self.assertEqual(
            [call[0] for call in calls], ["stop", "delete", "create", "start"]
        )
        force.assert_called_once_with()

    def test_install_restarts_running_service_when_driver_changes(self):
        install_path = Path("C:/app/Data/Driver/JiYuGuardDriver.sys")
        session = driver.DriverSession(Path("C:/driver.sys"), install_path=install_path)
        calls = []

        def fake_run(*args):
            calls.append(args)
            return (0, "")

        with (
            patch.object(session, "service_state", return_value="running"),
            patch.object(
                session, "_service_image_path", return_value=str(install_path)
            ),
            patch.object(session, "_driver_file_differs", return_value=True),
            patch.object(session, "_ensure_driver_file", return_value=install_path),
            patch.object(session, "_run_sc", side_effect=fake_run),
            patch.object(session, "_force_delete_service_key") as force,
        ):
            session.install()
        self.assertEqual(
            [call[0] for call in calls], ["stop", "delete", "create", "start"]
        )
        force.assert_called_once_with()

    def test_install_keeps_running_service_when_driver_matches(self):
        install_path = Path("C:/app/Data/Driver/JiYuGuardDriver.sys")
        session = driver.DriverSession(Path("C:/driver.sys"), install_path=install_path)
        calls = []

        def fake_run(*args):
            calls.append(args)
            return (0, "")

        with (
            patch.object(session, "service_state", return_value="running"),
            patch.object(
                session, "_service_image_path", return_value=str(install_path)
            ),
            patch.object(session, "_driver_file_differs", return_value=False),
            patch.object(session, "_ensure_driver_file", return_value=install_path),
            patch.object(session, "_run_sc", side_effect=fake_run),
        ):
            session.install()
        self.assertEqual([call[0] for call in calls], ["start"])

    def test_ensure_driver_file_copies_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.sys"
            source.write_bytes(b"MZ-driver")
            target = root / "store" / "JiYuGuardDriver.sys"
            session = driver.DriverSession(source, install_path=target)
            self.assertEqual(session._ensure_driver_file(), target)
            self.assertEqual(target.read_bytes(), b"MZ-driver")
            source.write_bytes(b"MZ-driver-2")
            session._ensure_driver_file()
            self.assertEqual(target.read_bytes(), b"MZ-driver-2")

    def test_uninstall_removes_service_key_after_delete(self):
        session = driver.DriverSession(Path("C:/driver.sys"))

        def fake_run(*args):
            return (0, "SUCCESS")

        with (
            patch.object(session, "_run_sc", side_effect=fake_run),
            patch.object(session, "_force_delete_service_key") as force,
            patch.object(session, "_remove_driver_file") as remove,
        ):
            session.uninstall()
        force.assert_called_once_with()
        remove.assert_called_once_with()

    def test_uninstall_cleans_key_when_service_marked_for_delete(self):
        session = driver.DriverSession(Path("C:/driver.sys"))

        def fake_run(*args):
            if args[0] == "delete":
                return (1, "[SC] DeleteService FAILED 1072: marked for deletion")
            return (0, "SUCCESS")

        with (
            patch.object(session, "_run_sc", side_effect=fake_run),
            patch.object(session, "_force_delete_service_key") as force,
            patch.object(session, "_remove_driver_file") as remove,
        ):
            session.uninstall()
        force.assert_called_once_with()
        remove.assert_called_once_with()

    def test_legacy_service_key_is_uppercased(self):
        self.assertEqual(
            driver.legacy_service_key("JiyuGuardDriver"),
            r"SYSTEM\CurrentControlSet\Enum\Root\LEGACY_JIYUGUARDDRIVER",
        )

    def test_force_delete_cleans_services_and_legacy_key(self):
        with patch.object(driver, "_delete_registry_tree") as delete:
            driver.force_delete_service_key("JiyuGuardDriver")
        self.assertEqual(
            [call.args[0] for call in delete.call_args_list],
            [
                r"SYSTEM\CurrentControlSet\Services\JiyuGuardDriver",
                r"SYSTEM\CurrentControlSet\Enum\Root\LEGACY_JIYUGUARDDRIVER",
            ],
        )


class DriverPolicyTests(unittest.TestCase):
    """Windows Driver Policy 状态解析。"""

    def _policy(self, identifier, *, enforced=True, authorized=True):
        return {
            "PolicyID": "{%s}" % identifier,
            "IsEnforced": enforced,
            "IsAuthorized": authorized,
        }

    def _run(self, policies, returncode=0, stdout=None):
        payload = {"Policies": policies}
        completed = unittest.mock.MagicMock()
        completed.returncode = returncode
        completed.stdout = stdout if stdout is not None else json.dumps(payload)
        return patch.object(driver.subprocess, "run", return_value=completed)

    def test_detects_enforcement_mode(self):
        with self._run([self._policy(driver.DRIVER_POLICY_ENFORCE)]):
            self.assertEqual(driver.windows_driver_policy(), "enforced")

    def test_detects_audit_mode(self):
        with self._run([self._policy(driver.DRIVER_POLICY_AUDIT)]):
            self.assertEqual(driver.windows_driver_policy(), "audit")

    def test_reports_absent_when_policy_missing(self):
        with self._run([self._policy("11111111-1111-1111-1111-111111111111")]):
            self.assertEqual(driver.windows_driver_policy(), "absent")

    def test_unknown_when_citool_unavailable(self):
        with patch.object(driver.subprocess, "run", side_effect=OSError("missing")):
            self.assertEqual(driver.windows_driver_policy(), "unknown")

    def test_unknown_when_output_is_not_json(self):
        with self._run([], stdout="not json"):
            self.assertEqual(driver.windows_driver_policy(), "unknown")

    def test_policy_note_explains_enforcement(self):
        with self._run([self._policy(driver.DRIVER_POLICY_ENFORCE)]):
            self.assertIn("强制模式", driver.driver_policy_note())


if __name__ == "__main__":
    unittest.main()

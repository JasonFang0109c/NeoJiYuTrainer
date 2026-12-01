"""JiyuGuard 驱动用户态接口测试。"""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from NeoJiYuTrainer.System.Windows import DriverLoader as driver


class DriverProtocolTests(unittest.TestCase):
    def test_ctl_codes_match_windows_layout(self):
        self.assertEqual(driver.IOCTL_PROTECT, 0x00222000)
        self.assertEqual(driver.IOCTL_KILL, 0x00222008)

    def test_available_requires_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "JiYuGuardDriver.sys"
            with patch.object(driver.sys, "platform", "win32"):
                self.assertFalse(driver.available(path))
                path.write_bytes(b"MZ")
                self.assertTrue(driver.available(path))

    def test_status_decodes_payload(self):
        session = driver.DriverSession(Path("unused.sys"))
        payload = struct.pack("<IIII", 1, 3, 1, 0)
        with patch.object(session, "_ioctl", return_value=payload):
            status = session.status()
        self.assertEqual(status.version, 1)
        self.assertEqual(status.protected_count, 3)
        self.assertTrue(status.callback_active)

    def test_protect_and_kill_pack_arguments(self):
        session = driver.DriverSession(Path("unused.sys"))
        calls = []
        with patch.object(
            session,
            "_ioctl",
            side_effect=lambda code, data, size=0: calls.append((code, data)),
        ):
            session.protect(123)
            session.kill(456, 7)
        self.assertEqual(calls[0], (driver.IOCTL_PROTECT, struct.pack("<I", 123)))
        self.assertEqual(calls[1], (driver.IOCTL_KILL, struct.pack("<II", 456, 7)))

    def test_kernel_kill_opens_and_closes_session(self):
        fake = unittest.mock.MagicMock()
        with (
            patch.object(driver, "DriverSession", return_value=fake),
            patch("NeoJiYuTrainer.System.Windows.Kernel.available", return_value=False),
        ):
            self.assertTrue(driver.kernel_kill(123, 9))
        fake.open.assert_called_once_with()
        fake.kill.assert_called_once_with(123, 9)
        fake.close.assert_called_once_with()

    def test_kernel_kill_falls_back_when_legacy_layer_not_ready(self):
        fake = unittest.mock.MagicMock()
        legacy = unittest.mock.MagicMock()
        legacy.ready.return_value = False
        with (
            patch.object(driver, "DriverSession", return_value=fake),
            patch("NeoJiYuTrainer.System.Windows.Kernel.available", return_value=True),
            patch("NeoJiYuTrainer.System.Windows.Kernel.ready", legacy.ready),
        ):
            self.assertTrue(driver.kernel_kill(123, 9))
        fake.open.assert_called_once_with()
        fake.kill.assert_called_once_with(123, 9)

    def test_kernel_kill_returns_false_when_driver_missing(self):
        fake = unittest.mock.MagicMock()
        fake.open.side_effect = OSError("missing")
        with (
            patch.object(driver, "DriverSession", return_value=fake),
            patch("NeoJiYuTrainer.System.Windows.Kernel.available", return_value=False),
        ):
            self.assertFalse(driver.kernel_kill(123))
        fake.kill.assert_not_called()
        fake.close.assert_called_once_with()

    def test_install_creates_missing_service(self):
        session = driver.DriverSession(Path("C:/driver.sys"))
        calls = []

        def fake_run(*args):
            calls.append(args)
            return (0, "")

        with (
            patch.object(session, "service_state", return_value="absent"),
            patch.object(session, "_run_sc", side_effect=fake_run),
        ):
            session.install()
        self.assertEqual(calls[0][0], "create")
        self.assertEqual(calls[1], ("start", "JiyuGuardDriver"))

    def test_install_retries_after_marked_for_delete(self):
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
            patch.object(session, "service_state", return_value="absent"),
            patch.object(session, "_run_sc", side_effect=fake_run),
            patch.object(session, "_force_delete_service_key") as force,
        ):
            session.install()
        force.assert_called_once_with()
        self.assertEqual([call[0] for call in calls], ["create", "create", "start"])

    def test_install_treats_running_service_as_success(self):
        session = driver.DriverSession(Path("C:/driver.sys"))

        def fake_run(*args):
            return (1, "[SC] StartService FAILED 1056: already running")

        with (
            patch.object(session, "service_state", return_value="stopped"),
            patch.object(session, "_run_sc", side_effect=fake_run),
        ):
            session.install()

    def test_uninstall_removes_service_key_after_delete(self):
        session = driver.DriverSession(Path("C:/driver.sys"))

        def fake_run(*args):
            return (0, "SUCCESS")

        with (
            patch.object(session, "_run_sc", side_effect=fake_run),
            patch.object(session, "_force_delete_service_key") as force,
        ):
            session.uninstall()
        force.assert_called_once_with()

    def test_uninstall_cleans_key_when_service_marked_for_delete(self):
        session = driver.DriverSession(Path("C:/driver.sys"))

        def fake_run(*args):
            if args[0] == "delete":
                return (1, "[SC] DeleteService FAILED 1072: marked for deletion")
            return (0, "SUCCESS")

        with (
            patch.object(session, "_run_sc", side_effect=fake_run),
            patch.object(session, "_force_delete_service_key") as force,
        ):
            session.uninstall()
        force.assert_called_once_with()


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

# SPDX-License-Identifier: MIT
"""按模块组织的离线回归测试。"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import NeoJiYuTrainer.Features.Student.Service as student_service
import NeoJiYuTrainer.System.Windows.Process.Process as windows_process
from NeoJiYuTrainerTests.Fixtures.Offline import OfflineCase


def _record(pid=17600, path="", ports=(4705,), genuine=True, creation=123):
    """构造一条学生端进程记录。"""
    return {
        "pid": pid,
        "name": "StudentMain.exe",
        "ports": list(ports),
        "path": path,
        "genuine": genuine,
        "creation": creation,
    }


class StudentTests(OfflineCase):
    def setUp(self):
        # 结束/启动学生端会记住运行中的程序路径；测试必须隔离，避免改写
        # 源码运行目录下真实的 Data/NeoJiYuTrainer.ini。
        saver = patch.object(student_service, "save_executable", return_value=True)
        saver.start()
        self.addCleanup(saver.stop)

    def test_find_student_processes_reports_listening_ports(self):
        exe = self._install_dir()
        rows = [
            {"pid": 17600, "name": "StudentMain.exe", "path": str(exe)},
            {"pid": 9002, "name": "explorer.exe", "path": "C:/Windows/explorer.exe"},
        ]
        with (
            patch.object(student_service, "list_processes", return_value=rows),
            patch.object(
                student_service,
                "listening_ports",
                return_value={17600: {4705, 51767}},
            ),
            patch.object(student_service, "process_creation_time", return_value=999),
        ):
            processes = student_service.find_student_processes()
        self.assertEqual(
            processes,
            [
                {
                    "pid": 17600,
                    "name": "StudentMain.exe",
                    "ports": [4705, 51767],
                    "path": str(exe),
                    "genuine": True,
                    "creation": 999,
                }
            ],
        )

    def test_find_student_processes_skips_other_programs_in_the_same_folder(self):
        # 极域安装目录里还有 DispcapHelper.exe 之类的同目录程序，不能被当成学生端。
        exe = self._install_dir()
        helper = exe.parent / "DispcapHelper.exe"
        helper.write_bytes(b"MZ")
        rows = [
            {"pid": 100, "name": "DispcapHelper.exe", "path": str(helper)},
            {"pid": 200, "name": "StudentMain.exe", "path": str(exe)},
        ]
        with (
            patch.object(student_service, "list_processes", return_value=rows),
            patch.object(student_service, "listening_ports", return_value={}),
            patch.object(student_service, "process_creation_time", return_value=1),
        ):
            processes = student_service.find_student_processes()
        self.assertEqual([item["pid"] for item in processes], [200])

    def test_find_student_processes_marks_decoy_without_library(self):
        exe = self._install_dir(with_library=False)
        rows = [{"pid": 17600, "name": "StudentMain.exe", "path": str(exe)}]
        with (
            patch.object(student_service, "list_processes", return_value=rows),
            patch.object(student_service, "listening_ports", return_value={}),
            patch.object(student_service, "process_creation_time", return_value=1),
        ):
            processes = student_service.find_student_processes()
        self.assertFalse(processes[0]["genuine"])

    def test_find_student_processes_falls_back_to_tasklist(self):
        tasks = SimpleNamespace(
            returncode=0,
            stderr="",
            stdout='"StudentMain.exe","17600"\n"explorer.exe","9002"\n',
        )
        with (
            patch.object(
                student_service, "list_processes", side_effect=OSError("denied")
            ),
            patch.object(student_service, "run_windows_command", return_value=tasks),
            patch.object(student_service, "listening_ports", return_value={}),
            patch.object(student_service, "process_path", return_value=""),
            patch.object(student_service, "process_creation_time", return_value=1),
        ):
            processes = student_service.find_student_processes()
        self.assertEqual([item["pid"] for item in processes], [17600])
        self.assertEqual(processes[0]["path"], "")

    def test_find_student_processes_reads_path_only_for_candidates(self):
        rows = [
            {"pid": 100, "name": "explorer.exe"},
            {"pid": 200, "name": "StudentMain.exe"},
        ]
        with (
            patch.object(
                student_service, "list_processes", return_value=rows
            ) as enumerate_processes,
            patch.object(student_service, "process_path", return_value="") as read_path,
            patch.object(student_service, "listening_ports", return_value={}),
            patch.object(student_service, "process_creation_time", return_value=1),
        ):
            processes = student_service.find_student_processes()
        enumerate_processes.assert_called_once_with(include_path=False)
        read_path.assert_called_once_with(200)
        self.assertEqual([item["pid"] for item in processes], [200])

    def test_stop_student_processes_forces_when_window_close_is_ignored(self):
        forced = {
            "pid": 17600,
            "code": 0,
            "output": "已强制结束",
            "success": True,
            "forced": True,
            "gone": True,
        }
        with (
            patch.object(
                student_service, "find_student_processes", side_effect=[[_record()], []]
            ),
            patch.object(student_service, "close_main_windows") as close,
            patch.object(student_service, "_wait_gone", return_value=False),
            patch.object(
                student_service, "terminate_process", return_value=dict(forced)
            ) as terminate,
            patch.object(student_service, "kill_mode", return_value="TerminateProcess"),
        ):
            results = student_service.stop_student_processes([17600], guardian=False)
        close.assert_called_once_with(17600)
        self.assertEqual(terminate.call_args.args[:2], (17600, 123))
        self.assertTrue(results[0]["success"])
        self.assertTrue(results[0]["forced"])

    def test_stop_student_processes_respects_blast_choice(self):
        forced = {
            "pid": 17600,
            "code": 0,
            "output": "已强制结束",
            "success": True,
            "forced": True,
            "gone": True,
        }
        with (
            patch.object(
                student_service, "find_student_processes", side_effect=[[_record()], []]
            ),
            patch.object(student_service, "close_main_windows"),
            patch.object(student_service, "_wait_gone", return_value=False),
            patch.object(student_service, "_native_kill_entry") as native,
            patch.object(
                student_service, "terminate_process", return_value=dict(forced)
            ),
        ):
            results = student_service.stop_student_processes(
                [17600], guardian=False, allow_blast=False
            )
        native.assert_not_called()
        self.assertTrue(results[0]["success"])

    def test_stop_student_processes_treats_missing_explicit_pid_as_gone(self):
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            patch.object(student_service, "is_process_alive", return_value=False),
        ):
            results = student_service.stop_student_processes([17600], guardian=False)
        self.assertTrue(results[0]["success"])
        self.assertTrue(results[0]["gone"])
        self.assertEqual(results[0]["output"], "进程已退出")

    def test_stop_student_processes_checks_respawn_when_other_student_stays(self):
        target = _record(17600)
        other = _record(18000, genuine=False)
        done = {
            "pid": 17600,
            "code": 0,
            "output": "已结束",
            "success": True,
            "forced": False,
            "gone": True,
        }
        with (
            patch.object(
                student_service,
                "find_student_processes",
                side_effect=[[target, other], [other]],
            ),
            patch.object(student_service, "_terminate", return_value=dict(done)),
            patch.object(student_service.time, "sleep"),
            patch.object(
                student_service,
                "_respawned",
                return_value=[{"pid": 19000, "respawned": True}],
            ) as respawn,
        ):
            results = student_service.stop_student_processes([17600])
        respawn.assert_called_once_with({17600, 18000})
        self.assertTrue(any(item.get("respawned") for item in results))

    def test_stop_student_processes_treats_graceful_exit_as_success(self):
        with (
            patch.object(
                student_service, "find_student_processes", side_effect=[[_record()], []]
            ),
            patch.object(student_service, "close_main_windows"),
            patch.object(student_service, "_wait_gone", return_value=True),
            patch.object(student_service, "terminate_process") as terminate,
        ):
            results = student_service.stop_student_processes([17600], guardian=False)
        terminate.assert_not_called()
        self.assertTrue(results[0]["success"])
        self.assertFalse(results[0]["forced"])

    def test_stop_student_processes_rejects_nonpositive_pid(self):
        for value in (0, "0", -1):
            with (
                self.subTest(value=value),
                patch.object(
                    student_service, "find_student_processes", return_value=[]
                ),
                self.assertRaisesRegex(ValueError, "必须大于 0"),
            ):
                student_service.stop_student_processes([value], guardian=False)

    def test_stop_student_processes_final_exit_clears_admin_warning(self):
        denied = {
            "pid": 17600,
            "code": 5,
            "output": "拒绝访问",
            "success": False,
            "forced": True,
            "gone": False,
        }
        reported = []
        with (
            patch.object(
                student_service,
                "find_student_processes",
                side_effect=[[_record()], []],
            ),
            patch.object(student_service, "_terminate", return_value=dict(denied)),
        ):
            results = student_service.stop_student_processes(
                [17600], report=reported.append, guardian=False
            )
        self.assertTrue(results[0]["success"])
        self.assertNotIn("管理员", results[0]["output"])
        self.assertFalse(any("管理员" in text for text in reported))

    def test_stop_student_processes_reports_admin_required_without_elevation(self):
        denied = {
            "pid": 17600,
            "code": 5,
            "output": "拒绝访问，需要管理员权限",
            "success": False,
            "forced": True,
            "gone": False,
            "elevatable": True,
        }
        with (
            patch.object(
                student_service,
                "find_student_processes",
                side_effect=[[_record()], [_record()]],
            ),
            patch.object(student_service, "close_main_windows"),
            patch.object(student_service, "_wait_gone", return_value=False),
            patch.object(
                student_service, "terminate_process", return_value=dict(denied)
            ),
            patch.object(
                student_service, "nt_terminate_process", return_value=dict(denied)
            ),
        ):
            results = student_service.stop_student_processes([17600], guardian=False)
        self.assertFalse(results[0]["success"])
        self.assertIn("管理员", results[0]["output"])

    def test_stop_student_processes_reports_respawned_student(self):
        respawn = _record(pid=19000)
        outcome = {
            "pid": 17600,
            "code": 0,
            "output": "已强制结束",
            "success": True,
            "forced": True,
            "gone": True,
        }
        with (
            patch.object(
                student_service,
                "find_student_processes",
                side_effect=[[_record()], [], [respawn]],
            ),
            patch.object(student_service, "close_main_windows"),
            patch.object(student_service, "_wait_gone", return_value=False),
            patch.object(
                student_service, "terminate_process", return_value=dict(outcome)
            ),
            patch.object(student_service, "kill_mode", return_value="TerminateProcess"),
            patch.object(student_service.time, "sleep"),
        ):
            results = student_service.stop_student_processes([17600])
        self.assertEqual(len(results), 2)
        self.assertTrue(results[0]["success"])
        self.assertTrue(results[1]["respawned"])
        self.assertFalse(results[1]["success"])
        self.assertIn("守护服务", results[1]["output"])

    def test_stop_student_processes_skips_guardian_window_on_request(self):
        with (
            patch.object(
                student_service, "find_student_processes", side_effect=[[_record()], []]
            ),
            patch.object(student_service, "close_main_windows"),
            patch.object(student_service, "_wait_gone", return_value=True),
        ):
            results = student_service.stop_student_processes([17600], guardian=False)
        self.assertEqual(len(results), 1)

    def test_service_directory_parses_quoted_and_unquoted_paths(self):
        self.assertEqual(
            student_service._service_directory(
                '"C:\\Program Files\\Mythware\\GATESRV.exe" -run'
            ),
            "C:\\Program Files\\Mythware",
        )
        self.assertEqual(
            student_service._service_directory("C:\\Mythware\\GATESRV.exe -run"),
            "C:\\Mythware",
        )
        self.assertEqual(student_service._service_directory(""), "")

    def test_find_student_executable_uses_service_directory(self):
        service_dir = Path(self.test_root) / "MythwareServices"
        service_dir.mkdir(exist_ok=True)
        exe = service_dir / "StudentMain.exe"
        exe.write_text("", encoding="utf-8")
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            patch.object(student_service, "_uninstall_icon", return_value=[]),
            patch.object(student_service, "_registered_directories", return_value=[]),
            patch.object(student_service, "_saved_executable", return_value=""),
            patch.object(student_service, "STUDENT_DIRECTORIES", ()),
            patch.object(student_service, "_mythware_directories", return_value=[]),
            patch.object(
                student_service,
                "_service_directories",
                return_value=[str(service_dir)],
            ),
        ):
            found = student_service.find_student_executable()
        self.assertEqual(found, str(exe.resolve()))

    def test_find_student_executable_prefers_saved_path(self):
        exe = self._install_dir()
        with (
            patch.object(student_service, "_uninstall_icon", return_value=[]),
            patch.object(student_service, "_saved_executable", return_value=str(exe)),
            patch.object(student_service, "find_student_processes") as probe,
        ):
            found = student_service.find_student_executable()
        self.assertEqual(found, str(exe.resolve()))
        probe.assert_not_called()

    def test_find_student_executable_prefers_display_icon_over_saved_path(self):
        registry_dir = Path(self.test_root) / "registry-install"
        registry_dir.mkdir(parents=True, exist_ok=True)
        registry_exe = registry_dir / "StudentMain.exe"
        registry_exe.write_bytes(b"MZ")
        saved = self._install_dir()
        with (
            patch.object(
                student_service,
                "_uninstall_icon",
                return_value=[str(registry_exe) + ",0"],
            ),
            patch.object(student_service, "_saved_executable", return_value=str(saved)),
        ):
            found = student_service.find_student_executable()
        self.assertEqual(found, str(registry_exe.resolve()))

    def test_find_student_executable_skips_missing_saved_path(self):
        saved = Path(self.test_root) / "missing" / "StudentMain.exe"
        fixed = Path(self.test_root) / "fixed-install"
        fixed.mkdir(parents=True, exist_ok=True)
        exe = fixed / "StudentMain.exe"
        exe.write_bytes(b"MZ")
        with (
            patch.object(student_service, "_uninstall_icon", return_value=[]),
            patch.object(student_service, "_saved_executable", return_value=str(saved)),
            patch.object(student_service, "find_student_processes", return_value=[]),
            patch.object(student_service, "STUDENT_DIRECTORIES", (str(fixed),)),
            patch.object(student_service, "_mythware_directories", return_value=[]),
        ):
            found = student_service.find_student_executable()
        self.assertEqual(found, str(exe.resolve()))

    def test_find_student_executable_prefers_genuine_running_process(self):
        genuine = self._install_dir()
        decoy_dir = Path(self.test_root) / "decoy"
        decoy_dir.mkdir(parents=True, exist_ok=True)
        decoy = decoy_dir / "StudentMain.exe"
        decoy.write_bytes(b"MZ")
        records = [
            _record(pid=100, path=str(decoy)),
            _record(pid=200, path=str(genuine)),
        ]
        with (
            patch.object(
                student_service, "find_student_processes", return_value=records
            ),
            patch.object(student_service, "_uninstall_icon", return_value=[]),
            patch.object(student_service, "_saved_executable", return_value=""),
            patch.object(student_service, "STUDENT_DIRECTORIES", ()),
        ):
            located = student_service.find_student_executable()
        self.assertEqual(located, str(genuine))

    def test_find_student_executable_scans_mythware_version_directories(self):
        """Mythware 下的版本目录名不固定，要扫子目录而不是只查固定中文名。"""
        version_dir = Path(self.test_root) / "Mythware" / "极域课堂管理系统软件V6.0"
        version_dir.mkdir(parents=True, exist_ok=True)
        exe = version_dir / "StudentMain.exe"
        exe.write_bytes(b"MZ")
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            patch.object(student_service, "_uninstall_icon", return_value=[]),
            patch.object(student_service, "_saved_executable", return_value=""),
            patch.object(student_service, "STUDENT_DIRECTORIES", ()),
            patch.object(
                student_service,
                "_mythware_directories",
                return_value=[str(version_dir)],
            ),
            patch.object(student_service, "_registered_directories", return_value=[]),
            patch.object(student_service, "_service_directories", return_value=[]),
        ):
            found = student_service.find_student_executable()
        self.assertEqual(found, str(exe.resolve()))

    def test_stop_student_processes_remembers_running_path(self):
        exe = self._install_dir()
        done = {
            "pid": 17600,
            "code": 0,
            "output": "已结束",
            "success": True,
            "forced": False,
            "gone": True,
        }
        with (
            patch.object(
                student_service,
                "find_student_processes",
                side_effect=[[_record(path=str(exe))], []],
            ),
            patch.object(student_service, "_terminate", return_value=dict(done)),
            patch.object(student_service.time, "sleep"),
            patch.object(student_service, "save_executable") as save,
        ):
            student_service.stop_student_processes([17600], guardian=False)
        save.assert_called_once_with(str(exe))

    def test_student_status_reports_port_owner_and_saved_path(self):
        exe = self._install_dir()
        with (
            patch.object(
                student_service,
                "find_student_processes",
                return_value=[_record(pid=200, path=str(exe), ports=(4705, 53176))],
            ),
            patch.object(student_service, "_saved_executable", return_value=""),
        ):
            status = student_service.student_status()
        self.assertEqual(status["port_owner"], 200)
        self.assertEqual(status["exe_path"], str(exe))
        self.assertEqual(status["port"], 4705)
        self.assertEqual(status["saved_path"], "")

    def test_student_status_uses_explicit_path_without_probing_executable(self):
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            patch.object(student_service, "_saved_executable") as saved,
        ):
            status = student_service.student_status("C:/x/StudentMain.exe")
        saved.assert_not_called()
        self.assertEqual(status["saved_path"], "C:/x/StudentMain.exe")
        self.assertEqual(status["port_owner"], 0)

    def test_stop_student_processes_rejects_missing_targets(self):
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            self.assertRaises(RuntimeError),
        ):
            student_service.stop_student_processes()
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            self.assertRaises(ValueError),
        ):
            student_service.stop_student_processes(["not-a-pid"])

    def test_start_student_process_needs_existing_executable(self):
        missing = Path(self.test_root) / "missing-StudentMain.exe"
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            self.assertRaises(RuntimeError) as raised,
        ):
            student_service.start_student_process(str(missing))
        self.assertIn("不存在", str(raised.exception))

    def test_start_student_process_refuses_second_instance(self):
        exe = Path(self.test_root) / "StudentMain.exe"
        exe.write_bytes(b"MZ")
        with (
            patch.object(
                student_service, "find_student_processes", return_value=[_record()]
            ),
            self.assertRaises(RuntimeError) as raised,
        ):
            student_service.start_student_process(str(exe))
        self.assertIn("已经有学生端在运行", str(raised.exception))

    def test_operable_target_requires_genuine_or_4705(self):
        self.assertTrue(student_service.is_operable_student(_record(genuine=True)))
        self.assertTrue(
            student_service.is_operable_student(_record(genuine=False, ports=(4705,)))
        )
        self.assertFalse(
            student_service.is_operable_student(_record(genuine=False, ports=()))
        )

    def test_start_student_process_ignores_fake_same_name_process(self):
        # 只有一个同名冒牌进程时，不能阻止真身启动。
        exe = self._install_dir()
        decoy = _record(pid=4242, path="", ports=(), genuine=False)
        with (
            patch.object(
                student_service, "find_student_processes", return_value=[decoy]
            ),
            patch.object(
                student_service, "find_student_executable", return_value=str(exe)
            ),
            patch.object(
                student_service,
                "_spawn",
                return_value={"path": str(exe), "success": True},
            ) as spawn,
            patch.object(
                student_service, "_wait_for_start", return_value=_record(path=str(exe))
            ),
        ):
            results = student_service.start_student_process(str(exe))
        spawn.assert_called_once_with(str(exe))
        self.assertTrue(results[0]["success"])

    def test_start_student_process_confirms_visible_process(self):
        exe = self._install_dir()
        with (
            patch.object(
                student_service,
                "find_student_processes",
                side_effect=[[], [_record(path=str(exe))]],
            ),
            patch.object(
                student_service,
                "_spawn",
                return_value={"path": str(exe), "success": True},
            ),
            patch.object(student_service, "save_executable") as save,
            patch.object(student_service.time, "sleep"),
        ):
            results = student_service.start_student_process(str(exe))
        self.assertTrue(results[0]["success"])
        self.assertTrue(results[0]["confirmed"])
        self.assertEqual(results[0]["pid"], 17600)
        save.assert_called_once_with(str(exe.resolve()))

    def test_start_student_process_reports_unconfirmed_when_nothing_appears(self):
        exe = self._install_dir()
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            patch.object(
                student_service,
                "_spawn",
                return_value={"path": str(exe), "success": True},
            ),
            patch.object(student_service, "_wait_for_start", return_value={}),
            patch.object(student_service, "save_executable"),
        ):
            results = student_service.start_student_process(str(exe))
        self.assertTrue(results[0]["success"])
        self.assertFalse(results[0]["confirmed"])
        self.assertIn("没有检测到", results[0]["output"])

    def test_start_student_process_skips_wait_when_spawn_fails(self):
        exe = self._install_dir()
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            patch.object(
                student_service,
                "_spawn",
                return_value={"path": str(exe), "success": False, "output": "失败"},
            ),
            patch.object(student_service, "_wait_for_start") as wait,
        ):
            results = student_service.start_student_process(str(exe))
        wait.assert_not_called()
        self.assertFalse(results[0]["success"])
        self.assertFalse(results[0]["confirmed"])

    def test_start_student_process_uses_shell_execute_without_extra_elevation(self):
        exe = self._install_dir()
        with (
            patch.object(student_service, "find_student_processes", return_value=[]),
            patch.object(
                student_service,
                "_spawn",
                return_value={"path": str(exe), "success": True},
            ) as spawn,
            patch.object(
                student_service,
                "_wait_for_start",
                return_value=_record(path=str(exe)),
            ),
            patch.object(student_service, "save_executable"),
        ):
            student_service.start_student_process(str(exe))
        spawn.assert_called_once_with(str(exe.resolve()))


class WindowsProcessTests(OfflineCase):
    def test_tasklist_output_is_still_parsed(self):
        rows = windows_process.process_rows(
            '"StudentMain.exe","17600"\n"explorer.exe","9002"\n'
        )
        self.assertEqual(rows, [("StudentMain.exe", "17600"), ("explorer.exe", "9002")])

    def test_is_process_alive_returns_false_on_non_windows(self):
        with patch.object(windows_process, "sys") as fake_sys:
            fake_sys.platform = "linux"
            self.assertFalse(windows_process.is_process_alive(4))

    def test_terminate_process_reports_access_denied_without_taskkill(self):
        # 拒绝访问要靠提权解决，此时不该再退回 taskkill 浪费时间。
        outcome = {
            "status": 3,
            "error_code": 5,
            "success": False,
            "forced": True,
            "gone": False,
            "elevatable": True,
        }
        with (
            patch.object(windows_process, "is_process_alive", return_value=True),
            patch.object(windows_process, "enable_debug_privilege"),
            patch.object(
                windows_process.Native,
                "terminate_process",
                return_value=outcome,
            ) as terminate,
            patch.object(windows_process, "_taskkill") as taskkill,
        ):
            result = windows_process.terminate_process(17600)
        terminate.assert_called_once_with(17600, None, 2500, 1, False)
        taskkill.assert_not_called()
        self.assertFalse(result["success"])
        self.assertTrue(result["elevatable"])
        self.assertIn("管理员权限", result["output"])

    def test_terminate_process_reports_critical_process_refusal(self):
        outcome = {
            "status": 6,
            "error_code": 0,
            "success": False,
            "forced": False,
            "gone": False,
            "elevatable": False,
        }
        with (
            patch.object(windows_process, "is_process_alive", return_value=True),
            patch.object(windows_process, "enable_debug_privilege"),
            patch.object(
                windows_process.Native, "terminate_process", return_value=outcome
            ),
        ):
            result = windows_process.terminate_process(17600)
        self.assertFalse(result["success"])
        self.assertTrue(result["critical"])
        self.assertIn("关键", result["output"])

    def test_nt_terminate_process_reports_critical_process_refusal(self):
        outcome = {
            "status": 6,
            "error_code": 0,
            "success": False,
            "forced": False,
            "gone": False,
            "elevatable": False,
        }
        with (
            patch.object(windows_process, "is_process_alive", return_value=True),
            patch.object(windows_process, "enable_debug_privilege"),
            patch.object(
                windows_process.Native, "terminate_process", return_value=outcome
            ),
        ):
            result = windows_process.nt_terminate_process(17600)
        self.assertFalse(result["success"])
        self.assertTrue(result["critical"])
        self.assertIn("关键", result["output"])

    def test_remote_exit_process_uses_native_injection(self):
        with (
            patch.object(
                windows_process,
                "is_process_alive",
                side_effect=[True, False, False],
            ),
            patch.object(
                windows_process.Native, "process_is_critical", return_value=False
            ),
            patch.object(windows_process, "enable_debug_privilege"),
            patch.object(windows_process.Native, "guard_wow64", return_value=False),
            patch.object(
                windows_process.Native, "process_terminate_injected"
            ) as inject,
        ):
            result = windows_process.remote_exit_process(
                17600, 123, timeout=0.1, inject_mode="NtCreateThread"
            )
        inject.assert_called_once_with(17600, 1, 1)
        self.assertTrue(result["success"])
        self.assertTrue(result["injected"])

    def test_remote_exit_process_rejects_critical_without_injection(self):
        with (
            patch.object(windows_process, "is_process_alive", return_value=True),
            patch.object(
                windows_process.Native, "process_is_critical", return_value=True
            ),
            patch.object(
                windows_process.Native, "process_terminate_injected"
            ) as inject,
        ):
            result = windows_process.remote_exit_process(4)
        inject.assert_not_called()
        self.assertTrue(result["critical"])
        self.assertFalse(result["success"])

    def test_remote_exit_process_routes_32bit_to_inject32(self):
        completed = SimpleNamespace(returncode=0)
        with (
            patch.object(
                windows_process,
                "is_process_alive",
                side_effect=[True, False, False],
            ),
            patch.object(
                windows_process.Native, "process_is_critical", return_value=False
            ),
            patch.object(windows_process, "enable_debug_privilege"),
            patch.object(windows_process.Native, "guard_wow64", return_value=True),
            patch.object(windows_process, "resource_path", return_value=Path(__file__)),
            patch.object(
                windows_process.subprocess, "run", return_value=completed
            ) as run,
        ):
            result = windows_process.remote_exit_process(17600, 123, timeout=0.1)
        self.assertEqual(run.call_args.args[0][1:], ["--exit", "17600", "1"])
        self.assertTrue(result["success"])

    def test_terminate_process_returns_success_when_already_gone(self):
        with patch.object(windows_process, "is_process_alive", return_value=False):
            outcome = windows_process.terminate_process(17600)
        self.assertTrue(outcome["success"])
        self.assertTrue(outcome["gone"])
        self.assertIn("已经退出", outcome["output"])

    def test_spawn_treats_shell_execute_above_32_as_success(self):
        with patch.object(student_service, "_shell_execute", return_value=42):
            result = student_service._spawn(r"C:\Mythware\StudentMain.exe")
        self.assertTrue(result["success"])
        self.assertEqual(result["code"], 0)

    def test_spawn_reports_shell_execute_error_code(self):
        with patch.object(student_service, "_shell_execute", return_value=5):
            result = student_service._spawn(r"C:\Mythware\StudentMain.exe")
        self.assertFalse(result["success"])
        self.assertEqual(result["code"], 5)
        self.assertIn("错误码 5", result["output"])

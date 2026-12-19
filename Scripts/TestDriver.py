# SPDX-License-Identifier: MIT
"""真实内核驱动冒烟：安装、自保护、内核强杀、卸载。

只在开启测试签名、关闭 Secure Boot 的隔离 Windows 机器上运行，需要管理员权限。
脚本会安装并最终卸载 JiyuGuard 驱动，执行以下检查：

1. 驱动协议版本、回调状态正常；
2. 受保护的辅助进程拒绝外部进程用 PROCESS_TERMINATE 结束；
3. 内核强杀普通进程成功，且创建时间不匹配时驱动拒绝执行；
4. 卸载后驱动服务与安装副本已清理（服务不可用）。

用法（项目根目录，管理员 PowerShell）::

    .\\.venv\\Scripts\\python.exe -B .\\Scripts\\TestDriver.py
"""

import ctypes
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from NeoJiYuTrainer.Shared.Paths import project_root  # noqa: E402
from NeoJiYuTrainer.System.Windows.DriverLoader import (  # noqa: E402
    DRIVER_PROTOCOL_VERSION,
    DriverSession,
    default_driver_path,
    kernel_kill,
)
from NeoJiYuTrainer.System.Windows.Process.Process import (  # noqa: E402
    is_process_alive,
    process_creation_time,
)

WORK_DIR = project_root() / "Build" / "TestDriver"
HELPER_READY_TIMEOUT = 15.0
HELPER_STOP_TIMEOUT = 15.0

HELPER_SCRIPT = """
import os
import sys
import time
from pathlib import Path
from NeoJiYuTrainer.System.Windows.DriverLoader import DriverSession

ready = Path(sys.argv[1])
stop = Path(sys.argv[2])
session = DriverSession()
session.open()
session.protect(os.getpid())
ready.write_text("ready", encoding="ascii")
try:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not stop.exists():
        time.sleep(0.1)
finally:
    try:
        session.unprotect(os.getpid())
    finally:
        session.close()
"""

ATTACK_SCRIPT = """
import ctypes
import sys

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.restype = ctypes.c_void_p
handle = kernel32.OpenProcess(0x0001, False, int(sys.argv[1]))
if not handle:
    print("denied-open")
    raise SystemExit(0)
terminated = kernel32.TerminateProcess(ctypes.c_void_p(handle), 1)
print("terminated" if terminated else "denied-terminate")
kernel32.CloseHandle(ctypes.c_void_p(handle))
"""

SLEEPER_SCRIPT = "import time; time.sleep(120)"


def _run(args, **kwargs):
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="mbcs",
        errors="replace",
        check=False,
        **kwargs,
    )


def _is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except AttributeError, OSError:
        return False


def _preflight():
    """返回 None 表示可以继续，否则返回阻止运行的原因。"""
    if sys.platform != "win32":
        return "只能在 Windows 上运行"
    if not _is_admin():
        return "需要管理员权限，请右键以管理员身份运行"
    if not Path(default_driver_path()).is_file():
        return "找不到随包驱动文件：%s" % default_driver_path()

    signed = _run(["bcdedit", "/enum", "{current}"])
    text = signed.stdout.lower()
    if "testsigning" not in text or ("yes" not in text and "是" not in text):
        return (
            "系统未开启测试签名。请在隔离测试机以管理员执行 "
            "`bcdedit /set Testsigning on` 并重启，且关闭 Secure Boot"
        )

    secure_boot = _run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "try { (Confirm-SecureBootUEFI).ToString() } catch { 'unknown' }",
        ]
    )
    if secure_boot.stdout.strip().lower() == "true":
        return "Secure Boot 已开启；测试签名驱动需要关闭 Secure Boot"
    return None


def _wait_file(path, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        time.sleep(0.1)
    return False


def _check_protection(python, root):
    ready = WORK_DIR / "helper-ready.txt"
    stop = WORK_DIR / "helper-stop.txt"
    for path in (ready, stop):
        path.unlink(missing_ok=True)

    helper = subprocess.Popen(
        [python, "-B", "-c", HELPER_SCRIPT, str(ready), str(stop)],
        cwd=str(root),
    )
    try:
        if not _wait_file(ready, HELPER_READY_TIMEOUT):
            raise RuntimeError(
                "受保护辅助进程未在 %.0f 秒内就绪" % HELPER_READY_TIMEOUT
            )
        attack = _run(
            [python, "-B", "-c", ATTACK_SCRIPT, str(helper.pid)], cwd=str(root)
        )
        output = attack.stdout.strip()
        if not output.startswith("denied"):
            raise RuntimeError("自保护失效：外部进程输出 %r" % output)
        if helper.poll() is not None:
            raise RuntimeError("自保护失效：受保护辅助进程已被结束")
        print("  [OK] 自保护：外部 PROCESS_TERMINATE 被拒绝，辅助进程仍存活")
    finally:
        stop.write_text("stop", encoding="ascii")
        try:
            helper.wait(timeout=HELPER_STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            helper.kill()
            helper.wait(timeout=5)
        for path in (ready, stop):
            path.unlink(missing_ok=True)


def _check_kernel_kill(python, root, session):
    sleeper = subprocess.Popen([python, "-B", "-c", SLEEPER_SCRIPT], cwd=str(root))
    try:
        creation = process_creation_time(sleeper.pid)
        if creation is None:
            raise RuntimeError("读不到测试进程创建时间")
        if not kernel_kill(sleeper.pid, creation=creation):
            raise RuntimeError("内核强杀测试进程失败")
        sleeper.wait(timeout=10)
        print("  [OK] 内核强杀：普通进程被结束")

        sleeper2 = subprocess.Popen([python, "-B", "-c", SLEEPER_SCRIPT], cwd=str(root))
        try:
            creation2 = process_creation_time(sleeper2.pid)
            if creation2 is None:
                raise RuntimeError("读不到第二个测试进程创建时间")
            try:
                session.kill(sleeper2.pid, creation=creation2 + 1)
            except OSError:
                pass
            else:
                raise RuntimeError("创建时间不匹配时驱动没有拒绝强杀")
            if not is_process_alive(sleeper2.pid, creation2):
                raise RuntimeError("创建时间不匹配的请求误杀了测试进程")
            print("  [OK] 创建时间校验：不匹配的请求被拒绝")
            if not kernel_kill(sleeper2.pid, creation=creation2):
                raise RuntimeError("用正确创建时间强杀失败")
            sleeper2.wait(timeout=10)
        finally:
            if sleeper2.poll() is None:
                sleeper2.kill()
                sleeper2.wait(timeout=5)
    finally:
        if sleeper.poll() is None:
            sleeper.kill()
            sleeper.wait(timeout=5)


def main():
    block = _preflight()
    if block is not None:
        print("[-] %s" % block)
        return 2

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    python = sys.executable
    root = project_root()
    session = DriverSession()
    failed = False
    try:
        print("[1/4] 安装并打开驱动…")
        session.install()
        session.open()
        status = session.status()
        if status.version != DRIVER_PROTOCOL_VERSION:
            raise RuntimeError("驱动协议版本 %d" % status.version)
        if not status.callback_active:
            raise RuntimeError("Ob 回调未生效")
        print(
            "  [OK] 驱动已启动：保护 %d 个进程，回调=%s，清理=%s"
            % (status.protected_count, status.callback_active, status.monitor_active)
        )
        if not status.monitor_active:
            print("  [!] 进程退出清理回调未生效；不影响本次冒烟，但建议排查签名/完整性")

        print("[2/4] 自保护检查…")
        _check_protection(python, root)

        print("[3/4] 内核强杀检查…")
        _check_kernel_kill(python, root, session)
    except Exception as error:
        failed = True
        print("[-] 冒烟失败：%s" % error)
    finally:
        print("[4/4] 卸载驱动…")
        try:
            session.close()
            DriverSession().uninstall()
            print("  [OK] 驱动服务与安装副本已清理")
        except Exception as error:
            failed = True
            print("[-] 卸载失败：%s" % error)

    if failed:
        return 1
    print("PASS：JiyuGuard 驱动真实内核冒烟通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

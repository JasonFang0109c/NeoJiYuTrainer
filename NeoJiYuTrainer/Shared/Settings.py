"""settings.json 的读写：按 core 与 gui 两组存放界面与业务配置。

配置文件使用 JSON with comments，允许手写注释；程序保存时会重写整个文件，
因此手写注释只在未被保存覆盖前有效。键路径用 ``/`` 分隔，例如
``gui/window/close_behavior``。
"""

import shutil
from pathlib import Path

from NeoJiYuTrainer.Shared import Config as config

STATUS_NO_ERROR = 0
STATUS_ACCESS_ERROR = 1
STATUS_FORMAT_ERROR = 2

# 同一个配置文件的多个实例共享一份内存数据：主窗口与设备备注各自持有
# SettingsStore，各写各的会把彼此刚写入的分组整体覆盖掉。
_SHARED_DATA = {}

SETTINGS_COMMENTS = {
    "core/device_aliases": (
        "设备备注：备注名到 IPv4 地址的映射，地址支持单地址、末段范围与 /24 网段",
    ),
    "core/student/exe_path": (
        "学生端主程序路径：启动学生端时优先使用，留空表示自动查找",
    ),
    "core/classroom/auto_repair": (
        "课堂助手自动看护：true 时按间隔把课堂窗口恢复为窗口化",
    ),
    "core/classroom/interval": ("课堂助手自动看护间隔：1-10 秒",),
    "core/classroom/allow_top": ("课堂助手是否允许课堂窗口保持置顶",),
    "core/classroom/include_fullscreen": (
        "课堂助手是否把与屏幕同大的其它窗口一并修复",
    ),
    "core/classroom/hide_black_screen": ("课堂助手是否隐藏黑屏窗口",),
    "core/classroom/guard_flags": (
        "课堂防护位：1 阻止屏幕监视、2 阻止远程控制、4 禁止关闭窗口、8 禁止结束进程",
    ),
    "core/app/disable_driver": (
        "高级配置：true 时本次运行不加载内核驱动，内核强杀与自保护都失效",
    ),
    "core/app/self_protect": (
        "高级配置：true 时启动后让驱动保护本程序进程，防止被极域结束",
    ),
    "core/app/auto_force_kill": (
        "高级配置：true 时课堂防护一旦发现被关闭就立即结束学生端",
    ),
    "core/app/show_tray_icon": ("高级配置：false 时不创建系统托盘图标",),
    "core/app/disable_watchdog": (
        "高级配置：true 时关掉课堂防护心跳，主程序不再因失联重启自己",
    ),
    "core/app/antivirus_disable_driver": (
        "检测到杀毒软件时是否跳过内核驱动，true 为默认的保守策略",
    ),
    "core/app/auto_guard": ("启动后是否每 2 秒检查一次学生端并自动启用课堂防护",),
    "core/app/inject_mode": (
        "病毒注入方式：remote 远程线程、nt 原生线程、apc 线程 APC",
    ),
    "core/classroom/allow_run_operations": (
        "是否放行教师发起的运行操作（AllowAllRunOp）：true 时不再评估拦截策略",
    ),
    "core/classroom/band_all_run_operations": (
        "是否全局静默拒绝教师运行操作（BandAllRunOp）：true 时不弹确认框、直接拒绝",
    ),
    "core/classroom/hide_control_window": ("是否隐藏注入端的状态窗口",),
    "gui/hotkey/show_hide": ("快速显示/隐藏主窗口的全局热键",),
    "gui/hotkey/fake_full": ("切换假全屏的全局热键",),
    "gui/theme/accent": ("主题色：system 跟随系统、blue 蓝色、orange 橙色",),
    "gui/window/navigation_expanded": (
        "侧边栏是否保持展开：true 展开、false 收起为图标栏",
    ),
    "core/app/inject_master_helper": (
        "高级配置：true 时课堂防护同时注入极域教师端辅助进程 MasterHelper.exe",
    ),
    "core/app/inject_proc_helper": (
        "高级配置：true 时课堂防护同时注入 ProcHelper64.exe",
    ),
    "core/app/kill_mode": (
        "结束学生端方式：TerminateProcess 温和、NtTerminateProcess 原生调用、"
        "KernelMode 内核强杀",
    ),
    "gui/window/top_most": ("主窗口是否保持置顶",),
    "gui/notice/accepted": ("使用须知是否已经确认过：true 之后再次启动不再弹出",),
    "gui/window/close_behavior": ("关闭窗口行为：tray 保留在系统托盘，quit 直接退出",),
    "gui/window/first_close_prompt_shown": (
        "是否已经询问过首次关闭行为，true 之后不再提示",
    ),
    "gui/window/geometry": (
        "主窗口上次退出时的位置与大小（Qt 序列化结果转 base64），手改会导致恢复失败",
    ),
    "gui/window/material": ("窗口材质：mica 云母、acrylic 亚克力实时模糊、solid 纯色",),
    "gui/window/mica_enabled": (
        "旧版背景模糊开关，仅在没有 material 时用于换算材质，可删",
    ),
}


class SettingsStore:
    """把 JSON 配置读进内存，按键路径读取，保存时整体重写文件。

    Attributes:
        message: 最近一次读写失败的原因，成功时为空字符串。
    """

    def __init__(self, path):
        self.path = Path(path).resolve()
        self.message = ""
        self._status = STATUS_NO_ERROR
        self._data = {}
        self._load_failed = False
        self._backup_path = None
        self.exists = False
        self.load()

    def _shared(self):
        """返回该配置文件在所有实例间共享的数据字典。"""
        return _SHARED_DATA.setdefault(str(self.path), self._data)

    def file_name(self):
        """返回配置文件路径，供日志说明写入位置。"""
        return str(self.path)

    def status(self):
        """返回最近一次读写的状态码，``STATUS_NO_ERROR`` 表示成功。"""
        return self._status

    def load(self):
        """读取配置文件；文件缺失时按空配置处理，格式错误时只记录原因。"""
        self.exists = self.path.exists()
        self.message = ""
        self._status = STATUS_NO_ERROR
        self._load_failed = False
        self._backup_path = None
        shared = self._shared()
        shared.clear()
        self._data = shared
        try:
            shared.update(config.read(self.path))
        except ValueError as error:
            self._status = STATUS_FORMAT_ERROR
            self.message = "配置文件读取失败：%s" % error
            self._remember_broken_file()
        except OSError as error:
            self._status = STATUS_ACCESS_ERROR
            self.message = "配置文件读取失败：%s" % error
            self._remember_broken_file()

    def _remember_broken_file(self):
        """读取失败时备份原文件；备份失败则拒绝后续保存，避免覆盖用户数据。"""
        if not self.path.is_file():
            return
        self._load_failed = True
        backup = self.path.with_name(self.path.name + ".bad")
        try:
            shutil.copyfile(self.path, backup)
        except OSError as error:
            self.message += "；原文备份失败：%s" % error
            return
        self._backup_path = backup
        self.message += "；原文已备份到 %s" % backup

    def value(self, key, default=None):
        """按 ``a/b/c`` 形式的键路径取值，缺失时返回默认值。"""
        node = self._data
        for part in str(key).split("/"):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return default if node is None else node

    def set_value(self, key, value):
        """写入一个配置值，缺少的中间层级会自动建好。"""
        parts = str(key).split("/")
        node = self._data
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[parts[-1]] = value

    def sync(self):
        """把内存中的配置写回文件，失败时只更新状态与原因。"""
        if self._load_failed and self._backup_path is None:
            self._status = STATUS_ACCESS_ERROR
            self.message = "配置文件读取失败且无法备份原文，已拒绝覆盖：%s" % self.path
            return
        self.message = ""
        self._status = STATUS_NO_ERROR
        # 即使某些分组暂时为空也保留 core 与 gui，方便用户直接编辑文件；
        # 同时固定成 core 在前、gui 在后，避免两次保存的顺序来回变化。
        ordered = {}
        for section in ("core", "gui"):
            group = self._data.get(section)
            ordered[section] = group if isinstance(group, dict) else {}
        for key, value in self._data.items():
            if key not in ordered:
                ordered[key] = value
        self._data.clear()
        self._data.update(ordered)
        try:
            config.write(self.path, self._data, SETTINGS_COMMENTS)
        except OSError as error:
            self._status = STATUS_ACCESS_ERROR
            self.message = "配置文件保存失败：%s" % error
        self.exists = self.path.exists()

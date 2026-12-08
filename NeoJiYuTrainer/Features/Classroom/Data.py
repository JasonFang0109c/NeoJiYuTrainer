"""课堂助手：看护参数、防护位与设置键常量。

窗口识别、几何与密码算法都在原生宿主/Hook 中实现，这里只保留 Python 侧
实际读取的设置键、默认值与防护位。
"""

# 设置键沿用仓库的 core/<功能>/<项> 分组，落在 NeoJiYuTrainer.ini 的
# [JTSettings] 段；键名与上游同名，实际映射见 Shared/Settings.py。
SETTINGS_AUTO_REPAIR = "core/classroom/auto_repair"
SETTINGS_INTERVAL = "core/classroom/interval"
# 给原生宿主的 CKInterval（毫秒），由看护开关与间隔换算，界面不直接编辑。
SETTINGS_HOST_INTERVAL = "core/classroom/host_interval"
SETTINGS_ALLOW_TOP = "core/classroom/allow_top"
SETTINGS_INCLUDE_FULLSCREEN = "core/classroom/include_fullscreen"
SETTINGS_HIDE_BLACK_SCREEN = "core/classroom/hide_black_screen"
SETTINGS_GUARD_FLAGS = "core/classroom/guard_flags"
# 对应上游 DoNotShowVirusWindow：注入端的状态窗口缩到屏幕外后隐藏。
SETTINGS_HIDE_CONTROL_WINDOW = "core/classroom/hide_control_window"
# 对应上游 AllowAllRunOp：打开后不再逐条确认教师发起的程序与命令。
SETTINGS_ALLOW_RUN = "core/classroom/allow_run_operations"
# 对应上游 BandAllRunOp：打开后除白名单外静默拒绝教师发起的程序。
SETTINGS_BAND_ALL_RUN = "core/classroom/band_all_run_operations"

DEFAULT_AUTO_REPAIR = True
# 上游默认 3100 毫秒查一次窗口，这里取整成 3 秒。
DEFAULT_INTERVAL = 3
INTERVAL_RANGE = (1, 10)
DEFAULT_ALLOW_TOP = False
DEFAULT_INCLUDE_FULLSCREEN = False
DEFAULT_HIDE_BLACK_SCREEN = True
# 上游该项默认是 TRUE，注入成功后不再显示状态窗口。
DEFAULT_HIDE_CONTROL_WINDOW = True
# 上游 AllowAllRunOp 默认 FALSE，也就是默认逐条询问。
DEFAULT_ALLOW_RUN = False
# 上游 Hook 侧 BandAllRunOp 默认 TRUE：不弹框，直接拒绝教师启动的程序。
DEFAULT_BAND_ALL_RUN = True
# 课堂防护位与 NeoJiYuTrainerHooks/Policy.h 的 JIYU_GUARD_* 一一对应。
# 默认值与上游「程序配置」一致：允许屏幕监视，阻止远程控制，禁止关闭窗口
# 与结束进程。远程命令没有独立防护位：CreateProcess 钩子始终生效，
# 由 allow_run_operations（AllowAllRunOp）与 band_all_run_operations
# （BandAllRunOp）决定放行、静默拒绝还是弹确认框。
DEFAULT_GUARD_FLAGS = 2 | 4 | 8
GUARD_ITEMS = (
    (1, "允许教师监视你的电脑"),
    (2, "允许教师控制你的电脑"),
    (4, "禁止极域关闭窗口"),
    (8, "禁止极域结束进程"),
)
# 这两项在上游是“允许”语义，勾选表示去掉对应的防护位；界面换算时反转。
INVERTED_GUARD_FLAGS = frozenset({1, 2})

# 设置键到业务字段的映射：页面信号发的是设置键，业务层用短名。
OPTION_NAMES = {
    SETTINGS_AUTO_REPAIR: "auto_repair",
    SETTINGS_INTERVAL: "interval",
    SETTINGS_ALLOW_TOP: "allow_top",
    SETTINGS_INCLUDE_FULLSCREEN: "include_fullscreen",
    SETTINGS_HIDE_BLACK_SCREEN: "hide_black_screen",
    SETTINGS_GUARD_FLAGS: "guard_flags",
    SETTINGS_HIDE_CONTROL_WINDOW: "hide_control_window",
    SETTINGS_ALLOW_RUN: "allow_run_operations",
    SETTINGS_BAND_ALL_RUN: "band_all_run_operations",
}

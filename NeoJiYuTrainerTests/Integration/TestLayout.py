# SPDX-License-Identifier: MIT
"""模块边界与无界面导入约定的回归测试。"""

import ast
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "NeoJiYuTrainer"
UI = ROOT / "NeoJiYuTrainerUI"

QT_PREFIXES = ("PySide6", "qfluentwidgets", "qframelesswindow")


def imported_names(path):
    """收集模块里的全部导入名，供静态边界检查使用。"""
    module = path.resolve().relative_to(ROOT).with_suffix("").parts
    return absolute_imports(ast.parse(path.read_text(encoding="utf-8")), module)


def absolute_imports(tree, module):
    """把抽象语法树里的导入展开成绝对模块名。

    Args:
        tree: 已解析的模块语法树。
        module: 当前模块相对仓库根目录的路径分段，不含扩展名。
    """
    package = list(module[:-1])
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                remaining = max(0, len(package) - (node.level - 1))
                base = package[:remaining]
                target = ".".join([*base, node.module] if node.module else base)
            else:
                target = node.module or ""
            names.append(target)
            names.extend(
                "%s.%s" % (target, alias.name) if target else alias.name
                for alias in node.names
            )
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
    return names


def matches(name, prefixes):
    """判断导入名是否落在某个前缀下。"""
    return any(name == prefix or name.startswith(prefix + ".") for prefix in prefixes)


class ModuleLayoutTests(unittest.TestCase):
    def test_relative_imports_resolve_to_absolute_names(self):
        tree = ast.parse(
            "from ..Features import Service\n"
            "from . import Features\n"
            "from .. import Data\n"
            "import json\n"
        )
        names = absolute_imports(tree, ("NeoJiYuTrainer", "Packets", "Foo"))
        for expected in (
            "NeoJiYuTrainer.Features",
            "NeoJiYuTrainer.Features.Service",
            "NeoJiYuTrainer.Packets",
            "NeoJiYuTrainer.Packets.Features",
            "NeoJiYuTrainer",
            "NeoJiYuTrainer.Data",
            "json",
        ):
            self.assertIn(expected, names)

    def test_lower_layers_do_not_depend_on_features_or_ui(self):
        prefixes = (
            "NeoJiYuTrainer.Features",
            "NeoJiYuTrainer.Start",
            "NeoJiYuTrainerUI",
            *QT_PREFIXES,
        )
        for layer in ("Packets", "System", "Shared"):
            layer_root = CORE / layer
            self.assertTrue(layer_root.is_dir(), layer)
            for path in layer_root.rglob("*.py"):
                imports = imported_names(path)
                with self.subTest(path=path.relative_to(ROOT)):
                    self.assertFalse(
                        any(matches(name, prefixes) for name in imports), imports
                    )

    def test_core_has_no_qt_imports(self):
        # 核心包整体按 MIT 许可独立发布，业务、报文、系统适配、公共基础与入口
        # 都不能导入 Qt，在没有 PySide6 的环境里也能导入与运行命令行。
        offenders = {}
        for path in CORE.rglob("*.py"):
            imports = [
                name for name in imported_names(path) if matches(name, QT_PREFIXES)
            ]
            if imports:
                offenders[path.relative_to(ROOT).as_posix()] = imports
        self.assertEqual(offenders, {})

    def test_mit_test_package_has_no_gui_or_qt_imports(self):
        # 测试许可与模块许可对应：MIT 测试包只测试 MIT 模块，不导入界面或 Qt。
        test_root = ROOT / "NeoJiYuTrainerTests"
        prefixes = ("NeoJiYuTrainerUI", *QT_PREFIXES)
        offenders = {}
        for path in test_root.rglob("*.py"):
            imports = [name for name in imported_names(path) if matches(name, prefixes)]
            if imports:
                offenders[path.relative_to(ROOT).as_posix()] = imports
        self.assertEqual(offenders, {})

    def test_core_only_reaches_ui_through_gui_launcher(self):
        # 无参数启动时由 Start/Service.py 延迟导入 GPL 界面入口，其余核心模块
        # 不得反向依赖界面项目，保证核心包可独立按 MIT 许可复用。
        offenders = {}
        for path in CORE.rglob("*.py"):
            imports = [
                name
                for name in imported_names(path)
                if matches(name, ("NeoJiYuTrainerUI",))
            ]
            if (
                imports
                and path.relative_to(ROOT).as_posix()
                != "NeoJiYuTrainer/Start/Service.py"
            ):
                offenders[path.relative_to(ROOT).as_posix()] = imports
        self.assertEqual(offenders, {})
        service_imports = imported_names(CORE / "Start" / "Service.py")
        self.assertIn("NeoJiYuTrainerUI.Gui.Application", service_imports)

    def test_runtime_imports_have_no_legacy_aggregation_layer(self):
        prefixes = (
            "NeoJiYuTrainer.core",
            "NeoJiYuTrainer.cli",
            "NeoJiYuTrainerUI.core",
            "NeoJiYuTrainerUI.cli",
        )
        for path in list(CORE.rglob("*.py")) + list(UI.rglob("*.py")):
            for name in imported_names(path):
                with self.subTest(path=path.relative_to(ROOT)):
                    self.assertFalse(matches(name, prefixes), name)

    def test_business_modules_import_without_gui_or_qt(self):
        modules = []
        for path in (CORE / "Features").rglob("*.py"):
            module = ".".join(path.relative_to(ROOT).with_suffix("").parts)
            if module.endswith(".__init__"):
                module = module[: -len(".__init__")]
            modules.append(module)
        script = (
            "import importlib,json,sys; "
            f"modules=json.loads({json.dumps(modules)!r}); "
            "[importlib.import_module(name) for name in modules]; "
            "bad=[name for name in sys.modules if "
            "name.split('.')[0] in {'PySide6','qfluentwidgets','qframelesswindow'} "
            "or name == 'NeoJiYuTrainerUI' or name.startswith('NeoJiYuTrainerUI.')]; "
            "assert not bad, bad"
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

# SPDX-License-Identifier: MIT
"""设备备注命令行：列出、新增、修改、删除与解析备注名。

命令与图形界面“设备备注”页一一对应；`remote` 各子命令的 `-ip` 也会在
分发前统一解析备注名，因此命令行可以直接写 `-ip 讲台机`。
"""

from __future__ import annotations

import json
import sys

from NeoJiYuTrainer.Features.Names.Service import DeviceAliasService
from NeoJiYuTrainer.Shared import CliUi
from NeoJiYuTrainer.Shared.Logs import Cli as cli_log

CATEGORY = "设备备注"


def _print_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def register(commands, defaults):
    """注册 names list/add/update/remove/resolve。"""
    listing = commands.add_parser("list", help="列出全部设备备注")
    listing.set_defaults(**dict(defaults))
    listing.add_argument("--json", action="store_true", help="输出 JSON")

    add = commands.add_parser("add", help="新增一条设备备注")
    add.set_defaults(**dict(defaults))
    add.add_argument("name", help="备注名")
    add.add_argument("address", help="IPv4、末段范围或 /24 网段")

    update = commands.add_parser("update", help="修改一条设备备注")
    update.set_defaults(**dict(defaults))
    update.add_argument("original_name", help="原备注名")
    update.add_argument("name", help="新备注名")
    update.add_argument("address", help="新地址")

    remove = commands.add_parser("remove", help="删除一条设备备注")
    remove.set_defaults(**dict(defaults))
    remove.add_argument("name", help="要删除的备注名")

    resolve = commands.add_parser("resolve", help="把备注名解析成地址")
    resolve.set_defaults(**dict(defaults))
    resolve.add_argument("target", help="备注名或地址")


def run_command(arguments):
    """执行设备备注子命令。"""
    service = DeviceAliasService()
    command = arguments.command
    if service.load_error:
        log = cli_log.LOG.error if service.readonly else cli_log.LOG.warning
        log("设备备注加载异常", CATEGORY, service.load_error)
        print("[-] %s" % service.load_error, file=sys.stderr)
        if service.readonly:
            return 1
    if command == "list":
        items = [
            {"name": name, "address": address} for name, address in service.items()
        ]
        if arguments.json:
            _print_json(items)
            return 0
        if not items:
            print("没有设备备注")
            return 0
        CliUi.print_table(
            ("备注名", "地址"),
            [(item["name"], item["address"]) for item in items],
            title="设备备注",
        )
        return 0
    if command == "add":
        service.add(arguments.name, arguments.address)
        cli_log.LOG.info(
            "新增设备备注", CATEGORY, "%s -> %s" % (arguments.name, arguments.address)
        )
        print("已添加：%s -> %s" % (arguments.name, arguments.address))
        return 0
    if command == "update":
        service.update(arguments.original_name, arguments.name, arguments.address)
        cli_log.LOG.info(
            "修改设备备注",
            CATEGORY,
            "%s -> %s（%s）"
            % (arguments.original_name, arguments.name, arguments.address),
        )
        print(
            "已修改：%s -> %s（%s）"
            % (arguments.original_name, arguments.name, arguments.address)
        )
        return 0
    if command == "remove":
        service.remove(arguments.name)
        cli_log.LOG.info("删除设备备注", CATEGORY, arguments.name)
        print("已删除：%s" % arguments.name)
        return 0
    if command == "resolve":
        resolved = service.resolve(arguments.target)
        if service.match(arguments.target) is None:
            try:
                from NeoJiYuTrainer.System.Net.Targets import count_targets

                count_targets(resolved)
            except OSError, ValueError:
                cli_log.LOG.warning(
                    "解析设备备注失败", CATEGORY, "未知备注：%s" % arguments.target
                )
                print("[-] 未找到设备备注，且不是合法 IPv4 地址：%s" % arguments.target)
                return 1
        cli_log.LOG.debug(
            "解析设备备注", CATEGORY, "%s -> %s" % (arguments.target, resolved)
        )
        print(resolved)
        return 0
    cli_log.LOG.warning("未知的设备备注子命令", CATEGORY, str(command))
    raise RuntimeError("未知的设备备注子命令：%s" % command)

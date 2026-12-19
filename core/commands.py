import asyncio
import re
import time
import unicodedata

from . import cards
from .store import next_run, require, task_by

READ = {"帮助", "列表", "详情", "我的", "状态"}
OPERATIONS = {
    "启用": "resume",
    "停用": "pause",
    "开启定时": "on",
    "关闭定时": "off",
    "定时": "plan",
    "确认删除": "delete",
    "退出": "exit",
}


def parse(parts, prefixes, bot):
    if not isinstance(parts, list) or not parts:
        return
    mentioned = False
    for index, part in enumerate(parts):
        if part["type"] == "text" and not part["data"]["text"].strip():
            continue
        if part["type"] == "at" and str(part["data"]["qq"]) == bot:
            mentioned = True
            parts = parts[index + 1 :]
        break

    text = "".join(str(p["data"]["text"]) for p in parts if p["type"] == "text").strip()
    starts = sorted(prefixes, key=len, reverse=True)
    if mentioned:
        starts.append("")
    for prefix in starts:
        if not text.startswith(prefix):
            continue
        body = text[len(prefix) :].lstrip()
        if body == "来人" or re.match(r"来人\s", body):
            return "command", body[2:].strip() or "帮助", parts
    if (
        not mentioned
        and len(text) > 2
        and text.endswith("来人")
        and all(p["type"] == "text" for p in parts)
    ):
        return "summon", unicodedata.normalize("NFC", text[:-2]), parts


def status(t, enabled):
    if not t["ids"]:
        return "暂无成员"
    if not t["active"]:
        return "定时关闭"
    return "下次 " + next_run(t) + " 北京时间" if enabled else "已暂停"


def listing(scope, enabled, actor, mine, page, prefix):
    rows = sorted(
        (t for t in scope["tasks"].values() if not mine or actor in t["ids"]),
        key=lambda t: t["name"],
    )
    if not rows:
        return "尚未加入任务" if mine else "暂无任务，请联系群管理员创建"
    total = (len(rows) + 9) // 10
    require(
        page.isdecimal() and len(page) < 10 and 1 <= int(page) <= total,
        f"有效页码 1～{total}",
    )
    start = (int(page) - 1) * 10
    lines = [
        f"{t['name']}来人 · {len(t['ids'])} 人 · {status(t, enabled)}"
        for t in rows[start : start + 10]
    ]
    lines.append(f"第 {page}/{total} 页 · 共 {len(rows)} 项")
    if mine:
        lines.append(f"退出：{prefix}来人 退出 任务名")
    return "\n".join(lines)


def _help(prefix, admin, theme):
    base = f"{prefix}来人 "
    sections = [
        ("群友命令", [
            ("召集群友", "开黑来人"),
            ("查看任务", base + "列表 [页码]"),
            ("我的名单", base + "我的 [页码]"),
            ("任务详情", base + "详情 开黑"),
            ("退出名单", base + "退出 开黑"),
            ("本群状态", base + "状态"),
        ]),
    ]
    if admin:
        sections.extend([
            ("管理命令 · 任务与名单", [
                ("新建任务", base + "新建 开黑 10001 10002"),
                ("添加成员", base + "加人 开黑 10003"),
                ("移除成员", base + "减人 开黑 10002"),
                ("修改名称", base + "改名 开黑 排位"),
                ("设置文案", base + "文案 开黑 今晚八点集合"),
                ("设置配图", base + "配图 开黑 [附图]"),
                ("清除文案", base + "清文案 开黑"),
                ("清除配图", base + "清配图 开黑"),
                ("预览卡片", base + "预览 开黑"),
                ("删除任务", base + "删除 开黑"),
                ("60 秒内确认", base + "确认删除 开黑"),
            ]),
            ("管理命令 · 定时与群开关", [
                ("设置时间", base + "定时 开黑 每天 20:00"),
                ("开启定时", base + "开启定时 开黑"),
                ("关闭定时", base + "关闭定时 开黑"),
                ("暂停本群召集", base + "停用"),
                ("恢复本群召集", base + "启用"),
            ]),
        ])
    return cards.help_message(sections, theme)


async def command(service, bot, g, actor, admin, text, parts, prefixes):
    group = service.store.get(g)
    scope = group["bots"][bot]
    theme = scope["settings"]["theme"]
    args = text.split()
    prefix = prefixes[0]
    cmd = args[0]
    require(admin or cmd in READ or cmd == "退出", "仅群主、群管理员或超级管理员可操作")
    allowed = {"text"}
    if cmd in ("加人", "减人", "新建"):
        allowed.add("at")
    if cmd == "配图":
        allowed.add("image")
    require(all(p["type"] in allowed for p in parts), "此命令包含不支持的消息段")
    if (cmd in READ or cmd == "预览") and not service.allow(("query", g, actor), 3):
        return

    async def card(title, body, badge="自动艾特助手", photo=None):
        parts = await asyncio.to_thread(cards.message, title, body, badge, theme, photo)
        return parts, f"{badge} · {title}\n{body}"

    if cmd == "帮助":
        return await asyncio.to_thread(_help, prefix, admin, theme)
    if cmd in ("列表", "我的"):
        require(len(args) <= 2, "请指定一个页码")
        return await card(
            "我的任务" if cmd == "我的" else "本群任务",
            listing(
                scope,
                group["enabled"],
                actor,
                cmd == "我的",
                args[1] if len(args) > 1 else "1",
                prefix,
            ),
        )
    if cmd == "状态":
        cfg = scope["settings"]
        return await card(
            "本群已启用" if group["enabled"] else "本群已停用",
            f"响应 Bot：{bot}\n单任务上限 {cfg['limit']} 人\n任务冷却 {cfg['cooldown']} 秒 · 群间隔 {cfg['gap']} 秒\n发起人冷却 {cfg['user']} 秒",
        )
    data = {"op": OPERATIONS.get(cmd, "save")}
    image = None
    animated = False
    if cmd in ("停用", "启用"):
        require(len(args) == 1, "群级开关不接受任务名")
    else:
        require(len(args) >= 2, f"请提供任务名，发送 {prefix}来人 帮助 查看用法")
        name = unicodedata.normalize("NFC", args[1])
        if cmd == "新建":
            data.update(name=name, ids=[])
        else:
            t = task_by(scope, "name", name, prefix)
            data.update(
                id=t["id"], version=t["version"], name=name, ids=t["ids"].copy()
            )
        if cmd in ("加人", "减人", "新建"):
            ids = args[2:] + [str(p["data"]["qq"]) for p in parts if p["type"] == "at"]
            require(
                ids and all(i.isascii() and i.isdecimal() and i != bot for i in ids),
                "请提供本群 QQ 号或 @ 成员，不支持全体或 Bot",
            )
            if cmd == "减人":
                require(set(ids) <= set(data["ids"]), "含不在任务中的成员")
                data["ids"] = [i for i in data["ids"] if i not in ids]
            else:
                data["ids"].extend(ids)
        elif cmd == "文案":
            require(len(args) >= 3, "请提供文案")
            data["text"] = text.split(None, 2)[2]
        elif cmd == "改名":
            require(len(args) == 3, "请提供新名称")
            data["name"] = args[2]
        elif cmd == "定时":
            from .store import DAYS

            require(
                len(args) == 4, f"示例：{prefix}来人 定时 开黑 周一,周五 20:00,21:30"
            )
            data.update(
                days=DAYS if args[2] == "每天" else re.split("[,，]", args[2]),
                times=re.split("[,，]", args[3]),
            )
        else:
            require(len(args) == 2, "参数过多")
            if cmd in ("预览", "详情"):
                photo = service.store.photo(t["photo"])
                if cmd == "预览":
                    return await card(
                        name + "来人",
                        f"{t['text']}\n名单 {len(t['ids'])} 人",
                        "预览",
                        photo,
                    )
                try:
                    members = await service.platform.members(bot, g)
                    names = "、".join(members.get(i, "待核验") for i in t["ids"])
                except ValueError:
                    names = "成员昵称暂不可用"
                when = "每天" if len(t["days"]) == 7 else "、".join(t["days"])
                plan = (
                    f"{when} {' / '.join(t['times'])}（北京时间）"
                    if t["times"]
                    else "未设置计划"
                )
                state = status(t, group["enabled"])
                if t["active"] and not group["enabled"]:
                    state = "计划已开启，群已停用"
                elif not t["ids"]:
                    state += " · 定时关闭"
                return await card(
                    name,
                    f"{t['text']}\n名单 {len(t['ids'])} 人 · {names}\n{plan}\n{state}",
                    "任务详情",
                    photo,
                )
            if cmd == "清文案":
                data["text"] = ""
            elif cmd == "清配图":
                image = b""
            elif cmd == "配图":
                images = [p["data"] for p in parts if p["type"] == "image"]
                require(len(images) == 1, "请随消息附一张图片")
                raw = await cards.from_qq(
                    images[0].get("url") or images[0].get("file", "")
                )
                image, animated = await asyncio.to_thread(cards.normalize, raw)
            elif cmd in ("删除", "确认删除"):
                key = bot, g, actor, name
                if cmd == "删除":
                    service.pending[key] = time.monotonic() + 60, t["id"], t["version"]
                    return f"将删除{name}（{len(t['ids'])} 人）及计划，60 秒内发送 {prefixes[0]}来人 确认删除 {name}"
                expiry, tid, version = service.pending.pop(key, (0, "", 0))
                require(
                    expiry > time.monotonic()
                    and (tid, version) == (t["id"], t["version"]),
                    "确认已失效，请重新发起删除",
                )
            elif cmd not in OPERATIONS:
                raise ValueError(f"未知操作，请查看 {prefix}来人 帮助")
    result = await service.edit(bot, g, actor, "群命令", data, admin, prefixes, image)
    return await card("操作成功", result + ("\n动图已取首帧" if animated else ""))

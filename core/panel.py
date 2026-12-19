import asyncio
import time

from . import cards
from .store import next_run, require, task_by


async def panel(service, user, data, prefixes):
    require(user, "请先登录 AstrBot 管理端")
    op = data["op"]
    platform, store = service.platform, service.store
    if await platform.refresh(force=op == "directory"):
        service.start_reconcile()
    if op == "directory":
        rows = []
        groups = store.groups()
        for g, group in groups.items():
            for bot, scope in group["bots"].items():
                state = (
                    "状态未知"
                    if bot in getattr(platform, "unknown", ())
                    else "正常"
                    if platform.available(bot, g)
                    else ("群已失效" if bot in platform.groups else "Bot 离线")
                )
                rows.append(
                    {
                        "bot": bot,
                        "label": platform.names.get(bot, bot),
                        "g": g,
                        "name": scope["name"],
                        "state": state,
                    }
                )
        # 管理页按目录首次出现的顺序列出账号和各自的群。
        rows.sort(
            key=lambda row: (
                groups[row["g"]]["owner"] != row["bot"],
                row["bot"],
                row["g"],
            )
        )
        return {"rows": rows}
    bot, g = data["bot"], data["g"]
    group = store.get(g)
    require(bot in group["bots"], "未知账号或群")
    scope = group["bots"][bot]
    if op == "logs":
        return {
            "logs": store.history(bot, g, float(data.get("before", time.time() + 1)))
        }
    if op == "photo":
        t = task_by(scope, "id", data["id"])
        photo = store.photo(t["photo"])
        if not photo:
            return {"image": ""}
        if data.get("small"):
            photo = await asyncio.to_thread(cards.thumbnail, photo)
        return {"image": cards.encode(photo)}
    if op == "view":
        live = platform.available(bot, g)
        try:
            members = await platform.members(bot, g) if live else None
        except ValueError:
            members = None
        group = store.get(g)
        scope = group["bots"][bot]
        owner = group["owner"]
        plans = [
            t["name"]
            for t in group["bots"].get(owner, {}).get("tasks", {}).values()
            if t["active"]
        ]
        tasks = []
        for t in sorted(scope["tasks"].values(), key=lambda t: t["name"]):
            run = next_run(t) if live and owner == bot and group["enabled"] else ""
            tasks.append(dict(t, next=run))
        return {
            "tasks": tasks,
            "members": members,
            "font": cards.font_status(),
            "unknown": bot in getattr(platform, "unknown", ()),
            "live": live,
            "settings": scope["settings"],
            "owner": owner,
            "plans": plans,
            "enabled": group["enabled"],
            "revision": group["revision"],
        }
    require(
        op
        in (
            "save",
            "preview",
            "delete",
            "owner",
            "settings",
            "on",
            "off",
            "plan",
            "pause",
            "resume",
        ),
        "未知操作",
    )
    raw = data.get("image")
    animated = False
    if raw is not None:
        require(op in ("save", "preview"), "图片参数无效")
        if raw:
            raw, animated = await asyncio.to_thread(cards.normalize, cards.decode(raw))
        else:
            raw = b""
    if op == "preview":
        t, photo, theme = await service.edit(
            bot, g, user, "面板", dict(data, op="save"), True, prefixes, raw, True
        )
        body = t["text"] + f"\n名单 {len(t['ids'])} 人"
        try:
            jpg = await asyncio.to_thread(
                cards.render, t["name"] + "来人", body, "预览", theme, photo
            )
        except OSError as exc:
            raise ValueError("未找到中文字体，请设置 AUTOMENTION_FONT") from exc
        return {"image": cards.encode(jpg), "animated": animated}
    try:
        message = await service.edit(bot, g, user, "面板", data, True, prefixes, raw)
    except ValueError as exc:
        service.record(
            bot,
            g,
            user,
            "面板",
            scope["tasks"].get(data.get("id"), {}).get("name", ""),
            op,
            "失败：" + str(exc),
        )
        raise
    return {"message": message + ("，动图已取首帧" if animated else "")}

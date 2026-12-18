import asyncio
import math
import time
from collections import defaultdict
from datetime import datetime

from . import cards
from .store import BEIJING, DAYS, change, remove_member, require, task_by


class Service:
    def __init__(self, store, platform):
        self.store = store
        self.platform = platform
        self.locks = defaultdict(asyncio.Lock)
        self.queue = defaultdict(dict)
        self.short = {}
        self.pending = {}
        self.last = int(time.time() // 60)
        self.hour = -1

    def allow(self, key, delay):
        now = time.monotonic()
        if self.short.get(key, 0) > now:
            return False
        self.short[key] = now + delay
        return True

    def cancel(self, g, task_id=None):
        if g in self.queue:
            if task_id is None:
                self.queue.pop(g)
            else:
                for key in list(self.queue[g]):
                    if key[1] == task_id:
                        del self.queue[g][key]

    async def edit(
        self, bot, g, actor, source, data, admin, prefixes, image=None, preview=False
    ):
        op = data["op"]
        require(admin or op == "exit", "无管理权限")
        members = await self.platform.members(bot, g) if op == "save" else {}
        async with self.locks[g]:
            require(self.platform.available(bot, g), "Bot 离线或群已失效")
            group = self.store.get(g)
            scope = group["bots"][bot]
            old = scope["tasks"].get(data.get("id"))
            previous = old["photo"] if old else ""
            name = old["name"] if old else ""
            result = change(group, bot, data, members, prefixes, actor, admin, image)
            task = (
                old
                if old is not None
                else (next(reversed(scope["tasks"].values())) if op == "save" else None)
            )
            if preview:
                require(op == "save", "预览参数错误")
                return (
                    task,
                    image if image is not None else self.store.photo(previous),
                    scope["settings"]["theme"],
                )
            with self.store.db:
                if previous and (image is not None or op == "delete"):
                    self.store.db.execute("DELETE FROM images WHERE id=?", (previous,))
                if image:
                    self.store.db.execute(
                        "INSERT INTO images VALUES (?,?)", (task["photo"], image)
                    )
                self.store.save(g, group)
                self.store.log(
                    bot, g, actor, source, task["name"] if task else name, op, "成功"
                )
            if op in ("owner", "pause"):
                self.cancel(g)
            elif task and (op == "delete" or not task["active"]):
                self.cancel(g, task["id"])
            return result

    async def departed(self, g, uid):
        async with self.locks[g]:
            group = self.store.get(g)
            if uid in group["bots"]:
                return
            changed = False
            with self.store.db:
                for bot, scope in group["bots"].items():
                    for task in scope["tasks"].values():
                        if uid in task["ids"]:
                            remove_member(task, uid)
                            self.store.log(
                                bot,
                                g,
                                "系统",
                                "群事件",
                                task["name"],
                                "成员退群",
                                "已清理",
                            )
                            if not task["active"]:
                                self.cancel(g, task["id"])
                            changed = True
                if changed:
                    self.store.save(g, group)

    def record(self, *args):
        with self.store.db:
            self.store.log(*args)

    async def summon(self, bot, g, tid, actor="", message_id="", minute=None):
        scheduled = minute is not None
        source = "定时" if scheduled else "群命令"
        async with self.locks[g]:
            group = self.store.get(g)
            require(group["owner"] == bot and group["enabled"], "本群召集已暂停")
            scope = group["bots"][bot]
            t = task_by(scope, "id", tid)
            cfg = scope["settings"]
            if scheduled:
                require(t["active"] and t["since"] < minute, "计划已失效")
            key = f"s:{tid}:{minute}" if scheduled else f"m:{bot}:{g}:{message_id}"
            db = self.store.db
            if db.execute("SELECT 1 FROM sends WHERE k=?", (key,)).fetchone():
                return ""
            audit = (bot, g, actor or "系统", source, t["name"], "召集")

            def skip(reason):
                if scheduled or self.allow(("error", g, actor), 3):
                    self.record(*audit, reason)
                    return reason
                return ""

            now = time.time()
            clocks = {f"t:{tid}": cfg["cooldown"]}
            if not scheduled and cfg["user"]:
                clocks[f"u:{g}:{actor}"] = cfg["user"]
            for k, seconds in clocks.items():
                wait = self.store.remaining(k, seconds, now)
                if wait:
                    return skip(f"冷却中，剩余 {math.ceil(wait)} 秒")
            gap = f"g:{g}"
            wait = self.store.remaining(gap, cfg["gap"], now)
            if self.short.get(("failure", g), 0) > time.monotonic():
                return None if scheduled else ""
            if wait or (not scheduled and self.queue.get(g)):
                if scheduled:
                    return None
                return skip(
                    f"群召集间隔剩余 {math.ceil(wait)} 秒"
                    if wait
                    else "已有定时召集排队"
                )
            clocks[gap] = cfg["gap"]
            if not t["ids"]:
                return skip("暂无成员")
            try:
                members = await self.platform.members(bot, g)
            except (ValueError, OSError, TimeoutError):
                return skip("暂时无法核验群成员")
            ids = [
                uid for uid in t["ids"] if uid in members and uid not in (bot, actor)
            ]
            if not ids:
                return skip("没有其他可召集的成员")
            photo = self.store.photo(t["photo"])
            if t["photo"] and not photo:
                self.record(*audit, "配图缺失，已省略")
            who = (
                datetime.fromtimestamp(minute * 60, BEIJING).strftime("%H:%M")
                if scheduled
                else members.get(actor, "群友")
            )
            body = (
                t["text"] + "\n" if t["text"] else ""
            ) + f"{who} · 召集 {len(ids)} 人"
            parts = await asyncio.to_thread(
                cards.message,
                t["name"] + "来人",
                body,
                "定时召集" if scheduled else "手动召集",
                cfg["theme"],
                photo,
                ids,
            )
            if not self.platform.available(bot, g):
                return skip("Bot 已离线")
            now = time.time()
            if not self.store.reserve(key, clocks, now):
                return ""
            with db:
                row = self.store.log(*audit, "提交中", len(ids))
            result = "结果未知"
            try:
                result = await self.platform.send(bot, g, parts)
            finally:
                with db:
                    db.execute("UPDATE sends SET result=? WHERE k=?", (result, key))
                    db.execute("UPDATE logs SET result=? WHERE rowid=?", (result, row))
                    if result == "平台拒绝":
                        db.executemany(
                            "DELETE FROM clocks WHERE k=? AND ts=?",
                            [(k, now) for k in clocks],
                        )
                        self.short["failure", g] = time.monotonic() + 3
            return "" if result == "平台已受理" else result + "，未自动重发"

    async def tick(self, now):
        minute = int(now // 60)
        if self.hour != minute // 60:
            self.store.cleanup(now)
            self.short = {k: v for k, v in self.short.items() if v > time.monotonic()}
            self.pending = {
                k: v for k, v in self.pending.items() if v[0] > time.monotonic()
            }
            self.hour = minute // 60
        if minute != self.last:
            self.last = minute
            date = datetime.fromtimestamp(now, BEIJING)
            for g, group in self.store.groups().items():
                bot = group["owner"]
                if not bot or not group["enabled"]:
                    continue
                for t in group["bots"][bot]["tasks"].values():
                    if (
                        t["active"]
                        and t["since"] < minute
                        and DAYS[date.weekday()] in t["days"]
                        and date.strftime("%H:%M") in t["times"]
                    ):
                        self.queue[g][minute, t["id"]] = bot
        await asyncio.gather(*(self.drain(g) for g in list(self.queue)))

    async def drain(self, g):
        items = self.queue.get(g)
        if not items:
            self.cancel(g)
            return
        minute, tid = min(items)
        bot = items[minute, tid]
        if not self.platform.available(bot, g):
            self.record(bot, g, "系统", "定时", tid, "召集", "Bot 离线，跳过")
            self.cancel(g)
            return
        if self.short.get(("failure", g), 0) > time.monotonic():
            return
        try:
            if await self.summon(bot, g, tid, minute=minute) is None:
                return
        except ValueError as exc:
            self.record(bot, g, "系统", "定时", tid, "召集", str(exc))
        items.pop((minute, tid), None)

import asyncio
import logging
import math
import time
from collections import defaultdict
from contextlib import nullcontext
from datetime import datetime

from . import cards
from .store import BEIJING, DAYS, change, remove_member, require, task_by, toggle

log = logging.getLogger(__name__)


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
        self.workers = {}
        self.reconciling = None

    async def close(self):
        jobs = list(self.workers.values())
        if self.reconciling:
            jobs.append(self.reconciling)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    async def lost(self, bot, g):
        async with self.locks[g]:
            group = self.store.get(g)
            scope = group["bots"].get(bot)
            if not scope or scope.get("lost"):
                return
            scope["lost"] = True
            if group["owner"] == bot:
                self.cancel(g)
                group["owner"] = ""
            for task in scope["tasks"].values():
                if task["active"]:
                    toggle(task, False)
                    task["version"] += 1
            with self.store.db:
                self.store.save(g, group)
                self.store.log(
                    bot, g, "系统", "群事件", "", "Bot 退群", "须重新指定，已关闭定时"
                )

    async def reconcile(self):
        for g, group in self.store.groups().items():
            ids = {
                uid
                for scope in group["bots"].values()
                for t in scope["tasks"].values()
                for uid in t["ids"]
            }
            if not ids:
                continue
            bot = next(
                (b for b in group["bots"] if self.platform.available(b, g)), None
            )
            if not bot:
                continue
            try:
                missing = await self.platform.confirmed_missing(bot, g, ids)
            except ValueError:
                continue
            if missing:
                await self._remove(g, missing, group["revision"])

    def start_reconcile(self):
        if not self.reconciling or self.reconciling.done():
            self.reconciling = asyncio.create_task(self.reconcile())
            self.reconciling.add_done_callback(self._report)

    @staticmethod
    def _report(job):
        if not job.cancelled() and job.exception():
            log.error("后台任务异常：%s", type(job.exception()).__name__)

    def allow(self, key, delay):
        now = time.monotonic()
        if self.short.get(key, 0) > now:
            return False
        self.short[key] = now + delay
        return True

    def cancel(self, g, task_id=None, reason="计划已取消"):
        items = self.queue.get(g)
        if items:
            with nullcontext() if self.store.db.in_transaction else self.store.db:
                for key in list(items):
                    if task_id is None or key[1] == task_id:
                        bot, _, name = items.pop(key)
                        self.store.log(bot, g, "系统", "定时", name, "取消排队", reason)
        if not items:
            self.queue.pop(g, None)

    async def reply(self, bot, g, actor, result):
        # Only ordinary cards can fall back after a definite rejection.
        if isinstance(result, str):
            parts, fallback = [{"type": "text", "data": {"text": result}}], None
        else:
            parts, fallback = result
        if not self.platform.available(bot, g):
            self.record(bot, g, actor, "群命令", "", "回复", "Bot 离线")
            return
        status = await self.platform.send(bot, g, parts)
        if status == "平台已受理":
            return
        if (
            status == "平台拒绝"
            and fallback
            and len(parts) == 1
            and parts[0]["type"] == "image"
            and self.platform.available(bot, g)
        ):
            outcome = await self.platform.send(
                bot, g, [{"type": "text", "data": {"text": fallback}}]
            )
            status += "，文字降级：" + outcome
        self.record(bot, g, actor, "群命令", "", "回复", status)

    async def edit(
        self, bot, g, actor, source, data, admin, prefixes, image=None, preview=False
    ):
        op = data["op"]
        require(admin or op == "exit", "无管理权限")
        members = {}
        if op == "save":
            current = self.store.get(g)["bots"][bot]["tasks"].get(data.get("id"))
            if not current or current["ids"] != data["ids"]:
                members = await self.platform.members(bot, g)
        async with self.locks[g]:
            require(self.platform.available(bot, g), "Bot 离线或群已失效")
            group = self.store.get(g)
            scope = group["bots"][bot]
            old = scope["tasks"].get(data.get("id"))
            previous = old["photo"] if old else ""
            name = old["name"] if old else ""
            before = old.copy() if old else {}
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
                action, detail = op, "成功"
                if op == "save":
                    actions = []
                    if not before:
                        actions.append("新建任务")
                    else:
                        if name != task["name"]:
                            actions.append("改名")
                        added = len(set(task["ids"]) - set(before["ids"]))
                        removed = len(set(before["ids"]) - set(task["ids"]))
                        if added:
                            actions.append(f"增加 {added} 人")
                        if removed:
                            actions.append(f"移除 {removed} 人")
                        if before["text"] != task["text"]:
                            actions.append("修改文案")
                    if image is not None:
                        actions.append(
                            ("替换配图" if previous else "添加配图")
                            if image
                            else "清除配图"
                        )
                    action = "、".join(actions) or "保存任务"
                elif op == "plan":

                    def summary(item):
                        return (
                            "、".join(item["days"]) + " " + "/".join(item["times"])
                            if item["times"]
                            else "无"
                        )

                    detail = f"成功：{summary(before)} → {summary(task)}"
                elif op in ("pause", "owner"):
                    detail = f"成功，取消排队 {len(self.queue.get(g, {}))} 项"
                self.store.log(
                    bot,
                    g,
                    actor,
                    source,
                    task["name"] if task else name,
                    action,
                    detail,
                )
            if op in ("owner", "pause"):
                self.cancel(g)
            elif task and (op == "delete" or not task["active"]):
                self.cancel(g, task["id"])
            return result

    async def departed(self, g, uid):
        await self._remove(g, {uid})

    async def _remove(self, g, missing, revision=None):
        async with self.locks[g]:
            group = self.store.get(g)
            if revision is not None and revision != group["revision"]:
                return
            missing = missing.difference(group["bots"])
            changed = False
            with self.store.db:
                for bot, scope in group["bots"].items():
                    for task in scope["tasks"].values():
                        for uid in missing.intersection(task["ids"]):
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

    async def summon(
        self, bot, g, tid, actor="", message_id="", minute=None, plan_version=None
    ):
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
                if plan_version is not None:
                    planned = datetime.fromtimestamp(minute * 60, BEIJING)
                    require(
                        t.get("plan_version", 0) == plan_version
                        and DAYS[planned.weekday()] in t["days"]
                        and planned.strftime("%H:%M") in t["times"],
                        "计划已变更",
                    )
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
            row = self.store.reserve(key, clocks, now, audit, len(ids))
            if not row:
                return ""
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
        if minute > self.last:
            groups = self.store.groups(scheduled=True)
            # Tolerate a short running-loop stall, never replay startup downtime.
            for slot in range(max(self.last + 1, minute - 1), minute + 1):
                date = datetime.fromtimestamp(slot * 60, BEIJING)
                for g, group in groups.items():
                    bot = group["owner"]
                    if not bot or not group["enabled"]:
                        continue
                    for t in group["bots"][bot]["tasks"].values():
                        if (
                            t["active"]
                            and t["since"] < slot
                            and DAYS[date.weekday()] in t["days"]
                            and date.strftime("%H:%M") in t["times"]
                        ):
                            self.queue[g][slot, t["id"]] = (
                                bot,
                                t.get("plan_version", 0),
                                t["name"],
                            )
            self.last = minute
        for g in list(self.queue):
            if g not in self.workers:
                self.workers[g] = asyncio.create_task(self._run_group(g))

    async def _run_group(self, g):
        try:
            await self.drain(g)
        except Exception as exc:
            log.exception("群队列处理失败：%s", type(exc).__name__)
            self.cancel(g)
        finally:
            self.workers.pop(g, None)

    async def drain(self, g):
        items = self.queue.get(g)
        if not items:
            self.cancel(g)
            return
        minute, tid = min(items)
        bot, version, name = items[minute, tid]
        if not self.platform.available(bot, g):
            self.cancel(g, reason="Bot 离线，跳过")
            return
        if self.short.get(("failure", g), 0) > time.monotonic():
            return
        try:
            if (
                await self.summon(bot, g, tid, minute=minute, plan_version=version)
                is None
            ):
                return
        except ValueError as exc:
            self.record(bot, g, "系统", "定时", name, "召集", str(exc))
        items.pop((minute, tid), None)

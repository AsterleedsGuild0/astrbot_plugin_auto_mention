import asyncio
import time
from collections import defaultdict

from aiocqhttp.exceptions import ActionFailed, Error

from .store import require


async def call(client, uid, action, **kwargs):
    try:
        return await asyncio.wait_for(
            client.call_action(action, self_id=int(uid), **kwargs), 8
        )
    except (Error, OSError, TimeoutError) as exc:
        raise ValueError("OneBot 接口不可用，请检查连接和权限") from exc


class Platform:
    def __init__(self, context, store):
        self.context, self.store = context, store
        self.clients = {}
        self.names = {}
        self.groups = {}
        self.updated = 0
        self.lock = asyncio.Lock()

    def available(self, bot, g):
        client = self.clients.get(bot)
        return bool(
            client and bot in client._wsr_api_clients and g in self.groups.get(bot, {})
        )

    async def refresh(self, force=False):
        async with self.lock:
            if not force and time.monotonic() - self.updated < 15:
                return
            clients = {}
            complete = True
            for inst in self.context.platform_manager.platform_insts:
                if inst.meta().name != "aiocqhttp":
                    continue
                ids = list(inst.bot._wsr_api_clients)
                if not ids:
                    complete = False
                for uid in ids:
                    clients.setdefault(str(uid), inst.bot)
            results = await asyncio.gather(
                *(self.directory(c, uid) for uid, c in clients.items()),
                return_exceptions=True,
            )
            groups, names, by_group = {}, {}, defaultdict(dict)
            for uid, result in zip(clients, results):
                if isinstance(result, BaseException):
                    complete = False
                    continue
                names[uid], groups[uid] = result
                for g, name in groups[uid].items():
                    by_group[g][uid] = name
            self.clients, self.names, self.groups = clients, names, groups
            self.store.discover(by_group, complete)
            self.updated = time.monotonic()

    async def directory(self, client, uid):
        info, groups = await asyncio.gather(
            call(client, uid, "get_login_info"),
            call(client, uid, "get_group_list", no_cache=True),
        )
        require(
            str(info["user_id"]) == uid and isinstance(groups, list), "无法确认账号"
        )
        return info.get("nickname", uid), {
            str(x["group_id"]): x["group_name"] for x in groups
        }

    async def members(self, bot, g):
        require(self.available(bot, g), "Bot 离线或群已失效")
        rows = await call(
            self.clients[bot],
            bot,
            "get_group_member_list",
            group_id=int(g),
            no_cache=True,
        )
        require(
            isinstance(rows, list)
            and rows
            and all(isinstance(x, dict) and x.get("user_id") for x in rows),
            "群成员列表不可用",
        )
        return {
            str(x["user_id"]): x.get("card") or x.get("nickname") or "群成员"
            for x in rows
        }

    async def send(self, bot, g, parts):
        require(self.available(bot, g), "Bot 离线或群已失效")
        try:
            result = await asyncio.wait_for(
                self.clients[bot].call_action(
                    "send_group_msg", self_id=int(bot), group_id=int(g), message=parts
                ),
                12,
            )
            return (
                "平台已受理"
                if isinstance(result, dict) and "message_id" in result
                else "结果未知"
            )
        except ActionFailed:
            return "平台拒绝"
        except (Error, OSError, TimeoutError):
            return "结果未知"

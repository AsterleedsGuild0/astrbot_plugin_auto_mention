import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import Mapping

from aiocqhttp.exceptions import ActionFailed, Error

from .store import require

log = logging.getLogger(__name__)


async def call(client, uid, action, **kwargs):
    try:
        return await asyncio.wait_for(
            client.call_action(action, self_id=int(uid), **kwargs), 8
        )
    except (TimeoutError, Error, OSError, RuntimeError) as exc:
        raise ValueError("OneBot 接口不可用，请检查连接和权限") from exc


class Platform:
    def __init__(self, context, store):
        self.context, self.store = context, store
        self.clients = {}
        self.sessions = {}
        self.routes = {}
        self.names = {}
        self.groups = {}
        self.unknown = set()
        self.updated = None
        self.lock = asyncio.Lock()
        self.invalidated = 0
        self.incompatible = False

    def sockets(self, client):
        # aiocqhttp 1.4 has no public API for enumerating reverse WS accounts.
        sockets = getattr(client, "_wsr_api_clients", None)
        if not isinstance(sockets, Mapping):
            if not self.incompatible:
                log.error(
                    "aiocqhttp 不支持枚举反向连接，已暂停相关账号，请检查适配器版本"
                )
                self.incompatible = True
            return {}
        return sockets

    def connected(self):
        result = {}
        for inst in self.context.platform_manager.platform_insts:
            if inst.meta().name == "aiocqhttp":
                for uid, ws in tuple(self.sockets(inst.bot).items()):
                    result.setdefault(str(uid), (inst.bot, ws, inst.meta().id))
        return result

    def available(self, bot, g):
        client = self.clients.get(bot)
        return bool(
            client
            and self.sessions.get(bot) is not None
            and self.sockets(client).get(bot) is self.sessions[bot]
            and g in self.groups.get(bot, {})
        )

    def invalidate(self):
        self.invalidated += 1
        self.updated = None

    async def refresh(self, force=False):
        async with self.lock:
            connections = self.connected()
            if (
                not force
                and self.updated is not None
                and time.monotonic() - self.updated < 300
                and self.sessions == {uid: c[1] for uid, c in connections.items()}
            ):
                return False
            generation = self.invalidated
            results = await asyncio.gather(
                *(
                    self.directory(uid, c, ws)
                    for uid, (c, ws, _) in connections.items()
                ),
                return_exceptions=True,
            )
            if generation != self.invalidated or self.connected() != connections:
                return False
            by_group = defaultdict(dict)
            self.unknown.clear()
            for uid, result in zip(connections, results):
                if isinstance(result, BaseException):
                    self.unknown.add(uid)
                    # A replacement socket must prove its identity before reuse.
                    if self.sessions.get(uid) is not connections[uid][1]:
                        self.groups.pop(uid, None)
                    continue
                self.names[uid], self.groups[uid] = result
                for g, name in self.groups[uid].items():
                    by_group[g][uid] = name
            self.clients = {uid: c[0] for uid, c in connections.items()}
            self.sessions = {uid: c[1] for uid, c in connections.items()}
            self.routes = {uid: c[2] for uid, c in connections.items()}
            self.groups = {
                uid: rows for uid, rows in self.groups.items() if uid in connections
            }
            # A reverse socket can admit another, currently offline account.
            self.store.discover(by_group, complete=False)
            self.updated = time.monotonic() - (270 if self.unknown else 0)
            return True

    async def directory(self, uid, client, ws):
        if self.sessions.get(uid) is not ws or uid not in self.groups:
            info = await call(client, uid, "get_login_info")
            require(str(info["user_id"]) == uid, "无法确认账号")
            name = info.get("nickname") or uid
        else:
            name = self.names[uid]
        groups = await call(client, uid, "get_group_list", no_cache=True)
        require(isinstance(groups, list), "群列表不可用")
        return name, {str(x["group_id"]): x["group_name"] for x in groups}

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
            and all(
                isinstance(x, dict)
                and str(x.get("user_id")).isdecimal()
                and str(x.get("group_id", g)) == g
                for x in rows
            ),
            "群成员列表不可用",
        )
        return {
            str(x["user_id"]): x.get("card") or x.get("nickname") or "群成员"
            for x in rows
        }

    async def manager(self, bot, g, actor):
        require(self.available(bot, g), "Bot 离线")
        info = await call(
            self.clients[bot],
            bot,
            "get_group_member_info",
            group_id=int(g),
            user_id=int(actor),
            no_cache=True,
        )
        return (
            isinstance(info, dict)
            and str(info.get("user_id")) == actor
            and str(info.get("group_id")) == g
            and info.get("role") in ("admin", "owner")
        )

    async def confirmed_missing(self, bot, g, ids):
        if bot in self.unknown or not self.available(bot, g):
            return set()
        ws = self.sessions[bot]
        missing = set(ids)
        for _ in range(2):
            members = await self.members(bot, g)
            missing.difference_update(members)
            if not missing or bot not in members:
                return set()
            info = await call(
                self.clients[bot], bot, "get_group_info", group_id=int(g), no_cache=True
            )
            if (
                not isinstance(info, dict)
                or str(info.get("group_id")) != g
                or info.get("member_count") != len(members)
                or not self.available(bot, g)
                or ws is not self.sessions[bot]
            ):
                return set()
        return missing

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
        except (TimeoutError, Error, OSError, RuntimeError):
            return "结果未知"

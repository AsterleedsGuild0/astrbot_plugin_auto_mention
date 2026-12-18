import asyncio
import logging
import sqlite3
import time
from pathlib import Path

from aiohttp import ClientError
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, register
from astrbot.api.web import error_response, json_response, request
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

from .core.commands import command, parse
from .core.panel import panel
from .core.platform import Platform
from .core.service import Service
from .core.store import InvalidGroup, Store

NAME = "astrbot_plugin_auto_mention"
logger = logging.getLogger(NAME)


class MentionFilter(filter.CustomFilter):
    """AstrBot wakes for every matching handler, including group listeners."""

    def filter(self, event, cfg):
        if event.get_platform_name() != "aiocqhttp" or not event.get_group_id():
            return False
        raw = event.message_obj.raw_message
        if raw.get("notice_type") in ("group_decrease", "group_increase"):
            return True
        if raw.get("post_type") != "message" or str(event.get_sender_id()) == str(
            event.get_self_id()
        ):
            return False
        prefixes = cfg.get("wake_prefix") or ["/"]
        parsed = parse(raw.get("message"), prefixes)
        if not parsed:
            return False
        event.set_extra(NAME, (prefixes, parsed))
        return True


@register(NAME, "AsterleedsGuild0", "自动艾特助手", "0.1.0")
class AutoMention(Star):
    def __init__(self, context: Context):
        super().__init__(context)
        root = Path(get_astrbot_plugin_data_path()) / NAME
        root.mkdir(parents=True, exist_ok=True)
        self.store = Store(root / "mentions.sqlite3")
        self.platform = Platform(context, self.store)
        self.service = Service(self.store, self.platform)
        self.runners = []
        context.register_web_api(f"/{NAME}/panel", self.api, ["POST"], "自动艾特助手")

    async def initialize(self):
        self.runners = [
            asyncio.create_task(self.schedule()),
            asyncio.create_task(self.directories()),
        ]

    async def terminate(self):
        for runner in self.runners:
            runner.cancel()
        await asyncio.gather(*self.runners, return_exceptions=True)
        await self.service.close()
        self.store.db.close()

    async def directories(self):
        while True:
            try:
                if await self.platform.refresh():
                    self.service.start_reconcile()
            except Exception:
                logger.exception("[AutoMention] 目录刷新失败")
            await asyncio.sleep(5)

    async def schedule(self):
        while True:
            try:
                await self.service.tick(time.time())
            except Exception:
                logger.exception("[AutoMention] 调度异常")
            await asyncio.sleep(1)

    def prefixes(self, session=None):
        cfg = self.context.get_config(session) if session else self.context.get_config()
        return cfg.get("wake_prefix") or ["/"]

    async def api(self):
        if not request.username:
            return error_response("请先登录管理端", status_code=401)
        try:
            data = await request.json(default={})
            route = (
                self.platform.routes.get(data.get("bot"))
                if isinstance(data, dict)
                else None
            )
            require_scope = route and str(data.get("g", "")).isdecimal()
            session = f"{route}:GroupMessage:{data['g']}" if require_scope else None
            return json_response(
                await panel(
                    self.service, request.username, data, self.prefixes(session)
                )
            )
        except ValueError as exc:
            return error_response(str(exc))
        except (KeyError, TypeError, OverflowError):
            return error_response("请求参数无效，请刷新")
        except (sqlite3.Error, OSError, ClientError) as exc:
            logger.error("[AutoMention] 管理请求异常: %s", type(exc).__name__)
            return error_response("操作失败，请检查插件日志", status_code=500)

    @filter.custom_filter(MentionFilter, priority=100)
    async def on_group(self, event: AstrMessageEvent):
        raw = event.message_obj.raw_message
        bot, g, uid = map(
            str, (event.get_self_id(), event.get_group_id(), event.get_sender_id())
        )
        if raw.get("notice_type") in ("group_decrease", "group_increase"):
            if uid == bot:
                self.platform.invalidate()
                self.platform.groups.get(bot, {}).pop(g, None)
                await self.service.lost(bot, g)
            elif raw.get("notice_type") == "group_decrease":
                await self.service.departed(g, uid)
            return
        parts = raw["message"]
        prefixes, (mode, text) = event.get_extra(NAME)
        await self.platform.refresh()
        try:
            group = self.store.get(g)
        except InvalidGroup:
            return
        if group["owner"] != bot or not self.platform.available(bot, g):
            return
        scope = group["bots"][bot]
        if mode == "summon":
            tid = next(
                (k for k, t in scope["tasks"].items() if t["name"] == text), None
            )
            if not tid:
                return
        event.stop_event()
        try:
            if mode == "summon":
                if self.service.short.get(("failure", g), 0) > time.monotonic():
                    return
                result = await self.service.summon(
                    bot, g, tid, uid, str(event.message_obj.message_id)
                )
            else:
                admin = event.is_admin() or (raw.get("sender") or {}).get("role") in (
                    "owner",
                    "admin",
                )
                if text.split()[0] == "确认删除" and not event.is_admin():
                    admin = admin and await self.platform.manager(bot, g, uid)
                    if not admin:
                        self.service.pending.pop((bot, g, uid, text.split()[-1]), None)
                result = await command(
                    self.service, bot, g, uid, admin, text, parts, prefixes
                )
        except ValueError as exc:
            result = str(exc) if self.service.allow(("bad", g, uid), 3) else None
            if result:
                self.service.record(bot, g, uid, "群命令", "", "操作失败", result)
        except (sqlite3.Error, OSError, ClientError) as exc:
            logger.error("[AutoMention] 群操作异常: %s", type(exc).__name__)
            result = "操作未完成，请检查连接和插件日志"
        if result:
            await self.service.reply(bot, g, uid, result)

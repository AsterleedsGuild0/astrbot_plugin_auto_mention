import asyncio
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from core.platform import Platform
from core.service import Service
from core.store import BEIJING, Store


class Client:
    def __init__(self):
        self._wsr_api_clients = {"1": object()}
        self.calls = []
        self.count = 2
        self.failure = ""

    async def call_action(self, action, self_id, **options):
        self.calls.append(action)
        if self.failure == action:
            raise OSError("offline")
        return {
            "get_login_info": {"user_id": self_id},
            "get_group_list": [
                {"group_id": 10, "group_name": "甲"},
                {"group_id": 11, "group_name": "乙"},
            ],
            "get_group_info": {
                "group_id": options.get("group_id"),
                "member_count": self.count,
            },
            "get_group_member_list": [{"user_id": self_id}, {"user_id": 3}],
            "send_group_msg": {"message_id": 1},
        }[action]


@pytest.fixture
def router():
    store = Store(":memory:")
    client = Client()
    inst = SimpleNamespace(
        bot=client, meta=lambda: SimpleNamespace(id="qq", name="aiocqhttp")
    )
    platform = Platform(
        SimpleNamespace(platform_manager=SimpleNamespace(platform_insts=[inst])), store
    )
    yield Service(store, platform), client
    store.db.close()


def test_directory_order_stable_after_edit(router):
    from core.panel import panel

    app, _ = router

    def groups():
        directory = asyncio.run(panel(app, "admin", {"op": "directory"}, ["/"]))
        return [row["g"] for row in directory["rows"]]

    assert groups() == ["10", "11"]
    asyncio.run(prepare(app, "10"))
    assert groups() == ["10", "11"]


def test_directory_prefers_bound_pair(router):
    from core.panel import panel

    app, client = router
    client._wsr_api_clients["2"] = object()

    def pairs():
        directory = asyncio.run(panel(app, "admin", {"op": "directory"}, ["/"]))
        return [(row["bot"], row["g"]) for row in directory["rows"]]

    assert pairs() == [("1", "10"), ("1", "11"), ("2", "10"), ("2", "11")]
    data = {"op": "owner", "bot": "2", "g": "11", "revision": app.store.get("11")["revision"]}
    asyncio.run(panel(app, "admin", data, ["/"]))
    assert pairs() == [("2", "11"), ("1", "10"), ("1", "11"), ("2", "10")]


def test_discovery(router):
    app, client = router
    p = app.platform
    asyncio.run(p.refresh())
    assert not app.store.get("10")["owner"]
    asyncio.run(p.refresh())
    assert client.calls.count("get_group_list") == 1
    client._wsr_api_clients["2"] = object()
    asyncio.run(p.refresh())
    assert len(app.store.get("10")["bots"]) == 2 and not app.store.get("10")["owner"]
    client.failure = "get_group_list"
    asyncio.run(p.refresh(True))
    assert p.available("1", "10") and "1" in p.unknown
    client._wsr_api_clients["1"] = object()
    assert not p.available("1", "10")
    asyncio.run(p.refresh())
    assert not p.available("1", "10")


async def prepare(app, g):
    await app.platform.refresh()

    async def edit(op, **data):
        group = app.store.get(g)
        tasks = group["bots"]["1"]["tasks"]
        if tasks:
            t = next(iter(tasks.values()))
            data.update(id=t["id"], version=t["version"])
        await app.edit(
            "1",
            g,
            "admin",
            "面板",
            dict(op=op, revision=group["revision"], **data),
            True,
            ["/"],
        )

    await edit("owner")
    await edit("save", name="A", ids=["3"])
    clock = datetime.fromtimestamp(time.time() + 60, BEIJING).strftime("%H:%M")
    await edit(
        "plan",
        days=["周一", "周二", "周三", "周四", "周五", "周六", "周日"],
        times=[clock],
    )
    await edit("on")
    return next(iter(app.store.get(g)["bots"]["1"]["tasks"].values()))


def test_lost(router):
    app, _ = router
    t = asyncio.run(prepare(app, "10"))
    asyncio.run(app.lost("1", "10"))
    app.store.discover({"10": {"1": "甲"}}, True)
    group = app.store.get("10")
    assert not group["owner"]
    saved = group["bots"]["1"]["tasks"][t["id"]]
    assert (
        not saved["active"] and saved["ids"] == ["3"] and saved["times"] == t["times"]
    )


def test_reconcile(router):
    app, client = router
    t = asyncio.run(prepare(app, "10"))

    def members():
        return app.store.get("10")["bots"]["1"]["tasks"][t["id"]]["ids"]

    client.failure = "get_group_member_list"
    asyncio.run(app.reconcile())
    assert members() == ["3"]
    client.failure = ""
    client.count = 3

    async def changed(bot, g):
        return {"1": "bot", "5": "其他"}

    app.platform.members = changed
    asyncio.run(app.reconcile())
    assert members() == ["3"]
    client.count = 2
    asyncio.run(app.reconcile())
    assert members() == []


def test_slow_group_and_stale_version(router, monkeypatch):
    app, client = router
    monkeypatch.setattr(time, "time", lambda: 1800000000)

    async def scenario():
        t = await prepare(app, "10")
        await prepare(app, "11")
        app.last = int(time.time() // 60)
        slot = app.last + 1
        with pytest.raises(ValueError, match="变更"):
            await app.summon(
                "1", "10", t["id"], minute=slot, plan_version=t["plan_version"] - 1
            )
        hold = asyncio.Event()
        original = app.platform.members

        async def slow(bot, g):
            if g == "10":
                await hold.wait()
            return await original(bot, g)

        app.platform.members = slow
        await app.tick(slot * 60)
        await asyncio.wait_for(app.workers["11"], 3)
        assert "10" in app.workers and client.calls.count("send_group_msg") == 1
        await app.close()

    asyncio.run(scenario())

import asyncio
import json
import sqlite3
import time

import pytest

from core.service import Service
from core.store import InvalidGroup, Store


def test_migration_and_corruption(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE groups(g TEXT PRIMARY KEY,body TEXT NOT NULL)")
    task = {
        "id": "t",
        "version": 3,
        "name": "游戏",
        "ids": ["42"],
        "active": True,
        "times": ["13:30"],
        "days": ["周五"],
    }
    group = {
        "bots": {"1": {"name": "甲", "tasks": {"t": task}, "settings": {"limit": 42}}},
        "owner": "1",
    }
    db.executemany(
        "INSERT INTO groups VALUES(?,?)",
        [("g", json.dumps(group)), ("bad", "{"), ("other", "{}")],
    )
    db.commit()
    db.close()
    for _ in range(2):
        store = Store(path)
        store.discover({"bad": {"1": "损坏"}, "g2": {"1": "乙"}}, True)
        assert set(store.groups(scheduled=True)) == {"g"}
        scope = store.get("g")["bots"]["1"]
        assert scope["settings"]["limit"] == 42 and scope["settings"]["user"] == 120
        assert scope["tasks"]["t"]["ids"] == ["42"] and scope["tasks"]["t"][
            "times"
        ] == ["13:30"]
        with pytest.raises(InvalidGroup):
            store.get("other")
        assert (
            store.db.execute("SELECT body FROM groups WHERE g='bad'").fetchone()[0]
            == "{"
        )
        store.db.close()


@pytest.mark.parametrize(
    "status,expected",
    [
        ("平台拒绝", ["image", "text"]),
        ("结果未知", ["image"]),
        ("平台已受理", ["image"]),
    ],
)
def test_reply(status, expected):
    sent = []

    class Adapter:
        def available(self, bot, g):
            return True

        async def send(self, bot, g, parts):
            sent.extend(p["type"] for p in parts)
            return status

    store = Store(":memory:")
    app = Service(store, Adapter())
    asyncio.run(app.reply("1", "2", "3", ([{"type": "image"}], "已保存")))
    assert sent == expected
    assert bool(store.history("1", "2", time.time() + 1)) == (status != "平台已受理")
    store.db.close()


def test_queue_audit():
    store = Store(":memory:")
    app = Service(store, None)
    app.queue["2"] = {(1, "a"): ("1", 2, "开黑"), (1, "b"): ("1", 2, "麻将")}
    app.cancel("2", reason="离线")
    logs = store.history("1", "2", time.time() + 1)
    assert {x["task"] for x in logs if x["result"] == "离线"} == {"开黑", "麻将"}
    store.db.close()

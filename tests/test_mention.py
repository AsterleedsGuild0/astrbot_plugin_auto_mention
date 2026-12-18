import asyncio
import io
import time
from datetime import datetime

import pytest
from PIL import Image

from core import cards
from core.commands import command, parse
from core.panel import panel
from core.service import Service
from core.store import BEIJING, DAYS, DEFAULTS, Store, next_run, schedule, validate_name


class Group:
    def __init__(self):
        self.online = True
        self.result = "平台已受理"
        self.sent = []
        self.roster = {str(i): f"成员{i}" for i in range(1, 51)}
        self.groups = {"100": {"200": "测试群"}}
        self.names = {"100": "测试 Bot"}

    async def refresh(self, force=False):
        pass

    def available(self, bot, g):
        return self.online

    async def members(self, bot, g):
        if not self.roster:
            raise ValueError("无法获取群员")
        return self.roster

    async def send(self, bot, g, parts):
        self.sent.append(
            (bot, g, [x["data"]["qq"] for x in parts if x["type"] == "at"])
        )
        return self.result


@pytest.fixture
def app(tmp_path):
    store = Store(tmp_path / "state.sqlite3")
    store.discover({"200": {"100": "测试群"}, "201": {"100": "其他群"}}, True)
    yield Service(store, Group())
    store.db.close()


def run(coro):
    return asyncio.run(coro)


def api(app, op, **kwargs):
    data = {"bot": "100", "g": "200", "op": op, **kwargs}
    return run(panel(app, "admin", data, ["/"]))


def cmd(app, text, uid="1", admin=True, parts=None):
    return run(command(app, "100", "200", uid, admin, text, parts or [], ["/"]))


def first(app):
    return api(app, "view")["tasks"][0]


def ref(t):
    return {"id": t["id"], "version": t["version"]}


def test_raw_commands_and_permissions(app):
    text = {"type": "text", "data": {"text": " 开黑来人 "}}
    assert parse([text], ["/"]) == ("summon", "开黑")
    for kind in ["reply", "forward", "image", "at"]:
        assert not parse([text, {"type": kind}], ["/"])
    assert not parse([{"type": "text", "data": {"text": "开黑来人吗"}}], ["/"])
    assert parse([{"type": "text", "data": {"text": "!来人 列表"}}], ["!"]) == (
        "command",
        "列表",
    )
    with pytest.raises(ValueError):
        cmd(app, "新建 开黑 1", admin=False)
    with pytest.raises(ValueError):
        run(panel(app, "", {"op": "directory"}, ["/"]))
    cmd(app, "新建 开黑 1 1 2")
    assert first(app)["ids"] == ["1", "2"]
    with pytest.raises(ValueError):
        cmd(app, "退出 开黑 2", admin=False)
    with pytest.raises(ValueError):
        cmd(app, "退出 开黑", admin=False, parts=[{"type": "at"}])
    with pytest.raises(ValueError):
        cmd(app, "加人 开黑 3 999")
    assert first(app)["ids"] == ["1", "2"]
    saved = first(app)
    cmd(app, "退出 开黑", admin=False)
    with pytest.raises(ValueError):
        cmd(app, "退出 开黑", admin=False)
    with pytest.raises(ValueError):
        api(app, "save", name="开黑", ids=["1", "2"], **ref(saved))
    assert first(app)["ids"] == ["2"]


def test_same_name_and_authorization(app):
    cmd(app, "新建 开黑 2")
    cmd(app, "删除 开黑")
    with pytest.raises(ValueError):
        cmd(app, "确认删除 开黑", admin=False)
    api(app, "delete", **ref(first(app)))
    cmd(app, "新建 开黑 3")
    with pytest.raises(ValueError):
        cmd(app, "确认删除 开黑")
    assert first(app)["ids"] == ["3"]
    cmd(app, "删除 开黑")
    cmd(app, "确认删除 开黑")
    assert not api(app, "view")["tasks"]


def test_limit_and_isolation(app):
    ids = list(app.platform.roster)[:30]
    api(app, "save", name="满员", ids=ids)
    with pytest.raises(ValueError, match="30"):
        cmd(app, "加人 满员 31")
    for limit in (0, -1, 29, True):
        with pytest.raises(ValueError):
            api(
                app,
                "settings",
                revision=api(app, "view")["revision"],
                **{**DEFAULTS, "limit": limit},
            )
    assert first(app)["ids"] == ids
    api(
        app,
        "settings",
        revision=api(app, "view")["revision"],
        **{**DEFAULTS, "limit": 31},
    )
    cmd(app, "加人 满员 31")
    assert len(first(app)["ids"]) == 31
    assert api(app, "view", g="201")["settings"]["limit"] == 30
    app.store.discover({"200": {"101": "测试群"}}, True)
    assert api(app, "view", bot="101")["tasks"] == []
    assert api(app, "view", bot="101")["owner"] == "100"
    cmd(app, "定时 满员 每天 20:00")
    cmd(app, "开启定时 满员")
    api(app, "owner", bot="101", revision=api(app, "view")["revision"])
    assert not first(app)["active"]
    with pytest.raises(ValueError):
        api(app, "on", **ref(first(app)))


def test_exit_and_plans(app):
    cmd(app, "新建 排位 1 2")
    cmd(app, "定时 排位 每天 20:00")
    assert not first(app)["active"]
    cmd(app, "开启定时 排位")
    cmd(app, "文案 排位 今天 见")
    assert first(app)["active"]
    cmd(app, "定时 排位 周一 21:00")
    assert not first(app)["active"]
    cmd(app, "开启定时 排位")
    cmd(app, "停用")
    assert first(app)["active"] and not first(app)["next"]
    cmd(app, "退出 排位", admin=False)
    cmd(app, "启用")
    run(app.departed("200", "2"))
    t = first(app)
    assert t["ids"] == [] and not t["active"] and t["text"] == "今天 见"
    with pytest.raises(ValueError):
        cmd(app, "开启定时 排位")
    cmd(app, "加人 排位 3")
    assert not first(app)["active"]
    cmd(app, "退出 排位", "3", False)
    assert first(app)["ids"] == []
    assert (
        next_run(dict(t, active=True), datetime(2026, 12, 18, 21, 1, tzinfo=BEIJING))
        == "12-21 21:00"
    )


def test_summon_and_duplicate(app):
    cmd(app, "新建 A 1")
    tid = first(app)["id"]

    def send(actor, msg):
        return app.summon("100", "200", tid, actor, msg)

    assert "没有其他" in run(send("1", "x"))

    async def concurrent():
        await asyncio.gather(send("2", "a"), send("2", "a"))

    run(concurrent())
    assert app.platform.sent == [("100", "200", ["1"])]
    assert "冷却" in run(send("2", "b"))
    app.store.db.execute("DELETE FROM logs")
    assert app.store.remaining("t:" + tid, 300, time.time()) > 0


def test_queue_and_cooldown(app, monkeypatch):
    now = int(time.time() // 60 + 1) * 60
    clock = datetime.fromtimestamp(now, BEIJING).strftime("%H:%M")
    for name in ("A", "B"):
        cmd(app, "新建 " + name + " 1 2")
        cmd(app, f"定时 {name} 每天 {clock}")
        cmd(app, "开启定时 " + name)
    monkeypatch.setattr(time, "time", lambda: now)

    async def tick():
        await app.tick(now)
        await asyncio.gather(*app.workers.values())

    run(tick())
    assert app.platform.sent == [("100", "200", ["1", "2"])]
    assert len(app.queue["200"]) == 1
    tid = next(iter(app.queue["200"]))[1]
    queued = next(t for t in api(app, "view")["tasks"] if t["id"] == tid)
    cmd(app, "退出 " + queued["name"], admin=False)
    now += 31
    run(tick())
    assert app.platform.sent[-1][2] == ["2"]
    assert "冷却" in run(app.summon("100", "200", tid, minute=int(now // 60) + 1))
    cmd(app, "停用")
    assert not app.queue


@pytest.mark.parametrize(
    "result,consumed", [("平台拒绝", False), ("结果未知", True), ("平台已受理", True)]
)
def test_outcomes(app, result, consumed):
    cmd(app, "新建 A 1 2")
    tid = first(app)["id"]
    app.platform.result = result
    run(app.summon("100", "200", tid, "1", "a"))
    assert app.platform.sent == [("100", "200", ["2"])]
    assert bool(app.store.remaining("t:" + tid, 300, time.time())) == consumed


def test_recovery(tmp_path):
    path = tmp_path / "db"
    store = Store(path)
    store.reserve("k", ["g:1"], time.time())
    store.db.close()
    store = Store(path)
    assert not store.reserve("k", ["g:1"], time.time())
    assert store.db.execute("SELECT result FROM sends").fetchone()[0] == "结果未知"
    store.db.close()


def test_media_and_validation(app):
    raw = io.BytesIO()
    Image.new("RGBA", (100, 50), "red").save(
        raw, "GIF", save_all=True, append_images=[Image.new("RGB", (100, 50), "green")]
    )
    photo, animated = cards.normalize(raw.getvalue())
    assert animated and Image.open(io.BytesIO(photo)).size == (100, 50)
    data = {
        "ids": ["1"],
        "name": "甲" * 20,
        "text": "字" * 200,
        "image": cards.encode(raw.getvalue()),
    }
    api(app, "save", **data)
    task = first(app)
    with pytest.raises(ValueError):
        api(app, "save", **ref(task), **{**data, "image": "YmFk"})
    assert api(app, "photo", id=task["id"])["image"] == cards.encode(photo)
    with pytest.raises(ValueError):
        api(app, "save", name="B", text="字" * 201, ids=["1"])
    for name in ("a\u200b", "来人", "a b", "/ab", "a" * 21):
        with pytest.raises(ValueError):
            validate_name(name, ["/"])
    with pytest.raises(ValueError):
        schedule(DAYS, [f"{i:02}:00" for i in range(13)])
    assert len(schedule(DAYS, [f"{i:02}:00" for i in range(12)])[1]) == 12
    with pytest.raises(ValueError):
        cards.normalize(b"a" * (cards.MAX_BYTES + 1))
    assert not app.platform.sent

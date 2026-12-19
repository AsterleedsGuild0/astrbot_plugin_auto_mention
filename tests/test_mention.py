import asyncio
import io
import shutil
import time
from datetime import datetime
from pathlib import Path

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


def test_prefix_and_normalized_details(app):
    name = "Cafe\u0301"

    def send(text, uid="1", admin=True):
        return run(command(app, "100", "200", uid, admin, text, [], ["!"]))

    send(f"新建 {name} 1 2")
    parts = [{"type": "text", "data": {"text": name + "来人"}}]
    assert parse(parts, ["!"], "100") == ("summon", "Café", parts)
    send(f"定时 {name} 周一,周五 20:00,21:30")
    _, summary = send(f"详情 {name}")
    assert all(x in summary for x in ("周一、周五", "20:00 / 21:30", "定时关闭"))
    _, mine = send("我的", "2", False)
    assert "!来人 退出" in mine and "Café来人" in mine
    assert send("帮助", "2", False) is None
    with pytest.raises(ValueError, match="!来人 列表"):
        send("详情 不存在", "3", False)
    assert "新建" not in send("帮助", "4", False)[1]
    assert "新建" in send("帮助", "5")[1]


def test_pagination(app):
    for i in range(11):
        api(app, "save", name=f"游戏{i:02}", ids=["1"])
    api(app, "save", name="其他", ids=["2"])
    _, mine = cmd(app, "我的 2", admin=False)
    assert (
        "游戏10来人" in mine and "第 2/2 页 · 共 11 项" in mine and "其他" not in mine
    )
    with pytest.raises(ValueError, match="1～2"):
        cmd(app, "列表 3", "3", False)


def test_metadata_without_roster_and_stale_writes(app):
    cmd(app, "新建 工作日 1 2")
    t = first(app)
    app.platform.roster.clear()
    cmd(app, "改名 工作日 开黑")
    cmd(app, "文案 开黑 今晚集合")
    assert first(app)["text"] == "今晚集合"
    with pytest.raises(ValueError, match="更新"):
        api(app, "save", name="旧名", ids=["1", "2"], **ref(t))
    with pytest.raises(ValueError, match="获取群员"):
        cmd(app, "加人 开黑 3")
    assert first(app)["ids"] == ["1", "2"] and not app.platform.sent


def test_user_cooldown_and_offline_cleanup(app, monkeypatch):
    cmd(app, "新建 A 1 2")
    cmd(app, "新建 B 1 2")
    a, b = api(app, "view")["tasks"]
    now = 1_800_000_000
    monkeypatch.setattr(time, "time", lambda: now)
    run(app.summon("100", "200", a["id"], "1", "1"))
    now += 31
    assert "冷却" in run(app.summon("100", "200", b["id"], "1", "2"))
    run(app.summon("100", "200", b["id"], "2", "3"))
    assert app.platform.sent == [("100", "200", ["2"]), ("100", "200", ["1"])]
    app.platform.online = False
    for t in (a, b):
        app.queue["200"][1, t["id"]] = ("100", 0, t["name"])
    run(app.drain("200"))
    assert not app.queue
    assert {
        r["task"]
        for r in app.store.history("100", "200", now + 1)
        if "离线" in r["result"]
    } == {"A", "B"}


def test_font_can_be_removed_while_cards_are_cached(tmp_path, monkeypatch):
    path = tmp_path / "NotoSansSC.ttf"
    shutil.copyfile(Path(__file__).resolve().parents[1] / "assets" / path.name, path)
    monkeypatch.setattr(cards, "font_path", lambda: str(path))
    before = cards.render("开黑", "集合", "预览")
    path.unlink()
    assert cards.render("开黑", "集合", "预览") == before


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_color_emoji_on_cards(theme):
    jpeg = cards.render("⭐开黑", "哦吼吼⭐💢上号！", "预览", theme)
    with Image.open(io.BytesIO(jpeg)) as im:
        def yellow(box):
            return any(
                r > 210 and g > 155 and b < 120
                for _, (r, g, b) in im.crop(box).getcolors(2048)
            )

        assert yellow((56, 104, 100, 146))
        assert yellow((140, 164, 170, 192))
        assert any(
            r > 175 and g < 110 and b < 110
            for _, (r, g, b) in im.crop((170, 164, 200, 192)).getcolors(1024)
        )


def test_combined_emoji_wrap_as_one():
    family = "👨‍👩‍👧‍👦"
    text = "⭐" * 23 + family + "👩🏽‍💻🇨🇳1️⃣❤️"
    jpeg = cards.render("开黑", text, "预览")
    with Image.open(io.BytesIO(jpeg)) as im:
        assert im.height == 160 + 60 + 2 * 43
        assert any(
            max(rgb) - min(rgb) > 70
            for _, rgb in im.crop((56, 207, 86, 235)).getcolors(1024)
        )
    from core.twemoji import units

    assert [unit for unit, icon in units(text) if icon] == [
        *(["⭐"] * 23), family, "👩🏽‍💻", "🇨🇳", "1️⃣", "❤️"
    ]


def test_card_fallback_and_orientation(monkeypatch):
    raw = io.BytesIO()
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (48, 96), "blue").save(raw, "JPEG", exif=exif)
    photo, _ = cards.normalize(raw.getvalue())
    assert Image.open(io.BytesIO(photo)).size == (96, 48)
    transparent = io.BytesIO()
    Image.new("RGBA", (200, 100), (0, 0, 0, 0)).save(transparent, "PNG")
    for theme in ("light", "dark"):
        jpeg = cards.render("开黑", "测试", "预览", theme, transparent.getvalue())
        with Image.open(io.BytesIO(jpeg)) as im:
            assert min(im.getpixel((410, 210))) > 0

    parts = cards.message("游戏", "集合", "手动", "light", None, ["1", "2"])
    assert parts[1:] == [
        {"type": "at", "data": {"qq": "1"}},
        {"type": "text", "data": {"text": " "}},
        {"type": "at", "data": {"qq": "2"}},
    ]

    def missing():
        raise OSError("missing font")

    monkeypatch.setattr(cards, "font_path", missing)
    parts = cards.message("游戏", "集合", "预览", "light", None, ["1"])
    assert [p["type"] for p in parts] == ["text", "at"] and "集合" in parts[0]["data"][
        "text"
    ]


@pytest.mark.parametrize("action", ["pause", "owner", "plan", "delete"])
def test_queued_task_invalidated(app, action):
    cmd(app, "新建 A 1")
    cmd(app, "定时 A 每天 20:00")
    cmd(app, "开启定时 A")
    t = first(app)
    app.queue["200"][1, t["id"]] = ("100", t["plan_version"], "A")
    if action == "owner":
        app.store.discover({"200": {"101": "备用"}}, True)
        api(app, "owner", bot="101", revision=api(app, "view")["revision"])
    elif action == "plan":
        api(app, action, days=["周二"], times=["21:00"], **ref(t))
    elif action == "pause":
        api(app, "pause")
        api(app, "resume")
    else:
        api(app, "delete", **ref(t))
    assert not app.queue.get("200")
    assert not app.platform.sent


@pytest.mark.parametrize("message", ["&来人 帮助", "& 来人 帮助", "&   来人 帮助", " 来人 帮助"])
def test_help_wakeup(app, message):
    parts = [{"type": "text", "data": {"text": message}}]
    if message.startswith(" "):
        parts.insert(0, {"type": "at", "data": {"qq": "100"}})
    mode, text, args = parse(parts, ["&"], "100")
    assert mode == "command"
    _, reply = run(command(app, "100", "200", "1", False, text, args, ["&"]))
    assert "&来人 列表" in reply


def test_help_fallback_preserves_sections_and_permissions(app, monkeypatch):
    def missing():
        raise OSError("missing font")

    monkeypatch.setattr(cards, "font_path", missing)
    member = cmd(app, "帮助", admin=False)
    assert "查看任务：/来人 列表 [页码]" in member.splitlines()
    assert "管理命令" not in member
    admin = run(command(app, "100", "200", "2", True, "帮助", [], ["&"]))
    assert "添加成员：&来人 加人 开黑 10003" in admin.splitlines()
    assert "关闭定时：&来人 关闭定时 开黑" in admin.splitlines()


def test_mention_wakeup(app):
    bot = {"type": "at", "data": {"qq": 100}}
    member = {"type": "at", "data": {"qq": "2"}}
    create = {"type": "text", "data": {"text": " 来人 新建 开黑 "}}
    assert not parse([member, create], ["&"], "100")
    assert not parse([create, bot], ["&"], "100")
    assert not parse([bot, {"type": "text", "data": {"text": "开黑来人"}}], ["&"], "100")
    _, text, args = parse([bot, create, member], ["&"], "100")
    cmd(app, text, parts=args)
    assert first(app)["ids"] == ["2"]


def test_raw_commands_and_permissions(app):
    text = {"type": "text", "data": {"text": " 开黑来人 "}}
    assert parse([text], ["/"], "100") == ("summon", "开黑", [text])
    for kind in ["reply", "forward", "image", "at"]:
        assert not parse([text, {"type": kind}], ["/"], "100")
    assert not parse([{"type": "text", "data": {"text": "开黑来人吗"}}], ["/"], "100")
    parts = [{"type": "text", "data": {"text": "!来人 列表"}}]
    assert parse(parts, ["!"], "100") == ("command", "列表", parts)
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

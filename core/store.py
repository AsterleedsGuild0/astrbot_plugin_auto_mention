import json
import logging
import re
import sqlite3
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from uuid import uuid4

BEIJING = timezone(timedelta(hours=8))
DAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
DEFAULTS = {"limit": 30, "cooldown": 300, "gap": 30, "user": 120, "theme": "light"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate_name(name, prefixes):
    require(
        isinstance(name, str)
        and 1 <= len(name) <= 20
        and name.isprintable()
        and not any(c.isspace() or c in "\u2800\u3164\uffa0\u115f\u1160" for c in name)
        and not name.endswith("来人")
        and not any(p and name.startswith(p) for p in prefixes),
        "名称须为 1～20 个可见字符，不含空格、命令前缀或「来人」后缀",
    )
    return unicodedata.normalize("NFC", name)


def schedule(days, times):
    require(
        isinstance(days, list) and days and all(d in DAYS for d in days),
        "请选择有效星期",
    )
    require(
        isinstance(times, list)
        and times
        and all(
            isinstance(t, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", t)
            for t in times
        ),
        "时间格式为 HH:MM",
    )
    require(len(set(times)) <= 12, "每天最多 12 个时刻")
    return [d for d in DAYS if d in days], sorted(set(times))


def next_run(task, now=None):
    if not task["active"]:
        return ""
    now = now or datetime.now(BEIJING)
    for offset in range(8):
        day = now + timedelta(days=offset)
        if DAYS[day.weekday()] in task["days"]:
            for clock in task["times"]:
                if offset or clock > now.strftime("%H:%M"):
                    return day.strftime("%m-%d ") + clock
    return ""


def task_by(scope, key, value, prefix=None):
    for task in scope["tasks"].values():
        if task[key] == value:
            return task
    raise ValueError(
        "任务不存在" if prefix is None else f"任务不存在，请查看 {prefix}来人 列表"
    )


def check_version(task, data):
    require(task["version"] == data.get("version"), "任务已更新，请刷新后重试")


def change(group, bot, data, members, prefixes, actor, admin, image=None):
    """Apply one command to a private snapshot. Persist only on success."""
    op = data["op"]
    require(admin or op == "exit", "仅群主、管理员或超级管理员可操作")
    scope = group["bots"][bot]
    tasks = scope["tasks"]
    require(
        op == "owner"
        or group["owner"] == bot
        or op in ("save", "delete", "plan", "settings", "off"),
        "当前 Bot 未接管本群",
    )
    if op == "owner":
        require(group["revision"] == data.get("revision"), "群设置已变化，请刷新")
        if group["owner"] != bot:
            for entry in group["bots"].values():
                for item in entry["tasks"].values():
                    if item["active"]:
                        toggle(item, False)
                        item["version"] += 1
            group["owner"] = bot
            scope["lost"] = False
        return "已指定响应 Bot"
    if op == "settings":
        require(group["revision"] == data.get("revision"), "群设置已变化，请刷新")
        settings = {k: data[k] for k in DEFAULTS}
        for k in ("limit", "cooldown", "gap", "user"):
            require(
                type(settings[k]) is int and settings[k] >= (0 if k == "user" else 1),
                "人数和间隔须为正整数，发起人冷却可设为 0",
            )
        require(settings["theme"] in ("light", "dark"), "无效主题")
        over = [
            f"{t['name']}（{len(t['ids'])} 人）"
            for t in tasks.values()
            if len(t["ids"]) > settings["limit"]
        ]
        require(not over, "请先调整超限名单：" + "、".join(over))
        scope["settings"] = settings
        return "设置已保存"
    if op in ("pause", "resume"):
        if op == "resume" and not group["enabled"]:
            for item in tasks.values():
                if item["active"]:
                    toggle(item, True)
        group["enabled"] = op == "resume"
        plans = "、".join(t["name"] for t in tasks.values() if t["active"]) or "无"
        return (
            ("本群已启用" if group["enabled"] else "本群已停用")
            + "，涉及计划："
            + plans
        )

    new = op == "save" and not data.get("id")
    if new:
        task = {
            "id": uuid4().hex,
            "version": 0,
            "ids": [],
            "text": "",
            "photo": "",
            "days": [],
            "times": [],
            "active": False,
            "since": 0,
        }
    else:
        task = task_by(scope, "id", data["id"])
        check_version(task, data)
    if op == "delete":
        del tasks[task["id"]]
        return "已删除 " + task["name"]
    if op == "save":
        name = validate_name(data["name"], prefixes)
        require(
            not any(
                t["name"] == name and t["id"] != task["id"] for t in tasks.values()
            ),
            "同名任务已存在",
        )
        ids = data["ids"]
        unchanged = ids == task["ids"]
        require(
            isinstance(ids, list)
            and all(
                isinstance(i, str)
                and i.isascii()
                and i.isdigit()
                and i != bot
                and (unchanged or i in members)
                for i in ids
            ),
            "包含非群成员、全体或 Bot 自身",
        )
        ids = list(dict.fromkeys(ids))
        require(ids or (not new and not task["ids"]), "请至少保留一名成员")
        limit = scope["settings"]["limit"]
        require(len(ids) <= limit, f"名单 {len(ids)} 人，超过上限 {limit} 人")
        text = data.get("text", task["text"])
        require(isinstance(text, str) and len(text) <= 200, "文案最多 200 个字符")
        task.update(name=name, ids=ids, text=text)
        if image is not None:
            task["photo"] = uuid4().hex if image else ""
    elif op == "exit":
        require(actor in task["ids"], "你不在该任务名单中")
        remove_member(task, actor)
        return "已退出" + task["name"] + "，如需恢复请联系管理员重新添加。"
    elif op == "plan":
        days, times = schedule(data["days"], data["times"])
        if (days, times) != (task["days"], task["times"]):
            task.update(days=days, times=times)
            toggle(task, False)
    elif op in ("on", "off"):
        if op == "on":
            require(task["ids"] and task["times"], "请先配置有效的成员和计划")
        if task["active"] != (op == "on"):
            toggle(task, op == "on")
    else:
        raise ValueError("未知操作")
    task["version"] += 1
    tasks[task["id"]] = task
    status = (
        "定时关闭"
        if not task["active"]
        else (
            "下次 " + next_run(task) + " 北京时间"
            if group["enabled"]
            else "群已停用，定时暂停"
        )
    )
    return f"{task['name']}来人 · {len(task['ids'])} 人 · {status}"


def toggle(task, active):
    task.update(
        active=active,
        since=int(time.time() // 60),
        plan_version=task.get("plan_version", 0) + 1,
    )


def remove_member(task, uid):
    task["ids"].remove(uid)
    task["version"] += 1
    if not task["ids"]:
        toggle(task, False)


class InvalidGroup(ValueError):
    """Never replace an unreadable group with an empty snapshot."""


def _decode(body):
    try:
        group = json.loads(body)
        bots = group["bots"]
        if (
            not isinstance(bots, dict)
            or not isinstance(group["owner"], str)
            or (group["owner"] and group["owner"] not in bots)
        ):
            raise ValueError
        group.setdefault("revision", 0)
        group.setdefault("enabled", True)
        if type(group["enabled"]) is not bool or type(group["revision"]) is not int:
            raise ValueError
        for scope in bots.values():
            settings = scope.setdefault("settings", {})
            for k, v in DEFAULTS.items():
                value = settings.setdefault(k, v)
                if type(value) is not type(v) or (
                    type(v) is int and value < (0 if k == "user" else 1)
                ):
                    raise ValueError
            if not isinstance(scope["name"], str):
                raise TypeError
            for tid, t in scope["tasks"].items():
                t.setdefault("plan_version", 0)
                t.setdefault("since", 0)
                t.setdefault("active", False)
                t.setdefault("text", "")
                t.setdefault("photo", "")
                t.setdefault("days", [])
                t.setdefault("times", [])
                if (
                    t["id"] != tid
                    or not all(isinstance(t[k], str) for k in ("name", "text", "photo"))
                    or not isinstance(t["ids"], list)
                    or not all(isinstance(i, str) and i.isdecimal() for i in t["ids"])
                    or type(t["active"]) is not bool
                    or not all(
                        type(t[k]) is int for k in ("version", "plan_version", "since")
                    )
                ):
                    raise ValueError
                if t["active"] or t["days"] or t["times"]:
                    schedule(t["days"], t["times"])
        return group
    except (KeyError, AttributeError, TypeError, ValueError, RecursionError) as exc:
        raise InvalidGroup("群配置损坏，已隔离，请从备份恢复") from exc


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            self.db.close()
            raise ValueError("数据库版本较新，禁止降级写入")
        self.invalid = set()
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS groups(g TEXT PRIMARY KEY, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS images(id TEXT PRIMARY KEY, bytes BLOB);
        CREATE TABLE IF NOT EXISTS sends(k TEXT PRIMARY KEY, ts REAL, result TEXT);
        CREATE TABLE IF NOT EXISTS clocks(k TEXT PRIMARY KEY, ts REAL);
        CREATE TABLE IF NOT EXISTS logs(ts REAL, bot TEXT, g TEXT, actor TEXT, source TEXT,
            task TEXT, action TEXT, result TEXT, count INTEGER);
        CREATE INDEX IF NOT EXISTS log_scope ON logs(bot,g,ts);
        """)
        with self.db:
            if version == 0:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute("CREATE TABLE scheduled(g TEXT PRIMARY KEY)")
                for g, group in self.groups().items():
                    self.save(g, group)
                self.db.execute("PRAGMA user_version=1")
            self.db.execute("UPDATE sends SET result='结果未知' WHERE result='提交中'")
            self.db.execute("UPDATE logs SET result='结果未知' WHERE result='提交中'")

    def groups(self, scheduled=False):
        sql = "SELECT * FROM groups"
        if scheduled:
            sql += " WHERE g IN (SELECT g FROM scheduled)"
        result = {}
        for g, body in self.db.execute(sql):
            try:
                result[g] = _decode(body)
            except InvalidGroup:
                if g not in self.invalid:
                    self.invalid.add(g)
                    logging.getLogger(__name__).error(
                        "群配置损坏，已保留原始数据并隔离，当前共 %d 个",
                        len(self.invalid),
                    )
        return result

    def get(self, g):
        row = self.db.execute("SELECT body FROM groups WHERE g=?", (g,)).fetchone()
        return (
            _decode(row[0])
            if row
            else {"owner": "", "bots": {}, "enabled": True, "revision": 0}
        )

    def save(self, g, group):
        group["revision"] += 1
        self.db.execute(
            "INSERT OR REPLACE INTO groups VALUES (?,?)",
            (g, json.dumps(group, ensure_ascii=False)),
        )

        owner = group["owner"]
        if (
            owner
            and group["enabled"]
            and any(t["active"] for t in group["bots"][owner]["tasks"].values())
        ):
            self.db.execute("INSERT OR IGNORE INTO scheduled VALUES (?)", (g,))
        else:
            self.db.execute("DELETE FROM scheduled WHERE g=?", (g,))

    def discover(self, groups, complete):
        with self.db:
            for g, names in groups.items():
                try:
                    group = self.get(g)
                except InvalidGroup:
                    continue
                changed = False
                for bot, name in names.items():
                    if bot not in group["bots"]:
                        group["bots"][bot] = {
                            "settings": DEFAULTS.copy(),
                            "tasks": {},
                            "name": name,
                        }
                        changed = True
                    elif group["bots"][bot]["name"] != name:
                        group["bots"][bot]["name"] = name
                        changed = True
                if (
                    complete
                    and not group["owner"]
                    and len(group["bots"]) == 1
                    and not group["bots"][next(iter(names))].get("lost")
                ):
                    group["owner"] = next(iter(names))
                    changed = True
                if changed:
                    self.save(g, group)

    def photo(self, key):
        if key:
            row = self.db.execute(
                "SELECT bytes FROM images WHERE id=?", (key,)
            ).fetchone()
            return row[0] if row else None

    def log(self, bot, g, actor, source, task, action, result, count=0):
        return self.db.execute(
            "INSERT INTO logs VALUES (?,?,?,?,?,?,?,?,?)",
            (time.time(), bot, g, actor, source, task, action, result, count),
        ).lastrowid

    def history(self, bot, g, before):
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT * FROM logs WHERE bot=? AND g=? AND ts<? ORDER BY ts DESC LIMIT 200",
                (bot, g, before),
            )
        ]

    def cleanup(self, now):
        with self.db:
            self.db.execute("DELETE FROM logs WHERE ts<?", (now - 30 * 86400,))
            self.db.execute("DELETE FROM sends WHERE ts<?", (now - 7 * 86400,))

    def remaining(self, key, seconds, now):
        row = self.db.execute("SELECT ts FROM clocks WHERE k=?", (key,)).fetchone()
        return max(0, row[0] + seconds - now) if row else 0

    def reserve(self, key, clocks, now, audit=None, count=0):
        with self.db:
            if not self.db.execute(
                "INSERT OR IGNORE INTO sends VALUES (?,?,'提交中')", (key, now)
            ).rowcount:
                return False
            self.db.executemany(
                "INSERT OR REPLACE INTO clocks VALUES (?,?)", [(k, now) for k in clocks]
            )
            if audit:
                return self.log(*audit, "提交中", count)
        return True

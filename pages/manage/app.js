import { days, conflicts } from "./planner.js";
const bridge = window.AstrBotPluginPage;
const $ = (id) => document.getElementById(id);
const tabs = [...document.querySelectorAll("[role=tab]")];
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        ch
      ],
  );
const disabled = (flag) => (flag ? " disabled" : "");
const paths = {
  tasks: "M3 6l2 2 4-5M12 6h9M3 16l2 2 4-5M12 16h9",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l4 2",
  logs: "M5 3h14v18H5zM9 8h6M9 12h6M9 16h4",
  settings: "M3 7h4m5 0h9M3 17h9m5 0h4M7 7a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0M12 17a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0",
  refresh: "M20 10a8 8 0 1 0-1 7M20 4v6h-6",
  edit: "M4 16 17 3l4 4L8 20l-5 1zM14 6l4 4",
  delete: "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7",
  upload: "M12 16V3m-5 5 5-5 5 5M4 14v6h16v-6",
  preview: "M2 12Q12-3 22 12 12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
};
const icon = (key) => paths[key]
  ? `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[key]}"/></svg>`
  : "";
tabs.forEach((button, i) =>
  button.insertAdjacentHTML("afterbegin", icon(["tasks", "clock", "logs", "settings"][i])),
);
$("refresh").insertAdjacentHTML("afterbegin", icon("refresh"));
const btn = (action, label, off = false, cls = "") =>
  `<button type="button" data-action="${action}" class="${cls}"${disabled(off)}>${icon(action)}${label}</button>`;
const api = (data) => bridge.apiPost("panel", data);
let rows = [],
  view,
  scope,
  tab = 0,
  serial = 0,
  busy = false,
  dirty = false,
  records = [];
const send = (data) => api({ ...scope, ...data });
const note = (text = "", bad = false) => {
  $("notice").textContent = text;
  $("notice").classList.toggle("bad", bad);
};
const problem = (e) => note(e.message || String(e), true);
const current = () => rows.find((x) => x.bot === scope.bot && x.g === scope.g);
const owned = () => scope.bot === view.owner;
const ref = (t) => ({ id: t.id, version: t.version });
const options = $("options");
window.addEventListener("resize", () => options.hidePopover());
options.onkeydown = (e) => {
  const items = options.children;
  const keys = {
    Home: items[0],
    End: items[items.length - 1],
    ArrowDown: e.target.nextElementSibling || items[0],
    ArrowUp: e.target.previousElementSibling || items[items.length - 1],
  };
  if (Object.hasOwn(keys, e.key)) {
    e.preventDefault();
    keys[e.key].focus();
  } else if (e.key === "Tab") options.hidePopover();
};
function choose(control, choices, value) {
  const set = ([id, name] = ["", "暂无选项"]) => {
    control.value = id;
    control.textContent = name;
  };
  set(choices.find(([id]) => id === value) || choices[0]);
  control.disabled = !choices.length;
  control.setAttribute("aria-haspopup", "listbox");
  control.setAttribute("aria-controls", options.id);
  control.setAttribute("aria-expanded", "false");
  control.onkeydown = (e) => {
    if (["ArrowDown", "ArrowUp"].includes(e.key)) {
      e.preventDefault();
      control.click();
    }
  };
  control.onclick = () => {
    options.replaceChildren();
    options.setAttribute("aria-label", control.labels[0].firstChild.textContent);
    for (const choice of choices) {
      const item = document.createElement("button");
      item.setAttribute("role", "option");
      item.setAttribute("aria-selected", choice[0] === control.value);
      item.tabIndex = -1;
      item.textContent = choice[1];
      item.onclick = async () => {
        options.hidePopover();
        control.focus();
        if (choice[0] === control.value) return;
        const scoped = ["bot", "group"].includes(control.id);
        if (scoped && !(await discard())) return;
        set(choice);
        if (scoped) {
          if (control.id === "bot") $("group").value = "";
          await load();
        } else control.dispatchEvent(new Event("input", { bubbles: true }));
      };
      options.append(item);
    }
    const rect = control.getBoundingClientRect();
    const below = innerHeight - rect.bottom;
    const up = below < 245 && rect.top > below;
    Object.assign(options.style, {
      left: `${scrollX + rect.left}px`, width: `${rect.width}px`,
      maxHeight: `${Math.min(300, (up ? rect.top : below) - 10)}px`,
      top: `${scrollY + (up ? rect.top - 4 : rect.bottom + 4)}px`,
      transform: up ? "translateY(-100%)" : "none",
    });
    options.onbeforetoggle = (e) =>
      control.setAttribute("aria-expanded", e.newState === "open");
    options.showPopover({ source: control });
    options.querySelector('[aria-selected="true"]').focus();
  };
}
function question(title, detail, label) {
  $("prompt").textContent = title;
  $("detail").textContent = detail;
  $("yes").textContent = label;
  const dialog = $("question");
  dialog.returnValue = "";
  dialog.showModal();
  $("no").focus();
  return new Promise((resolve) => {
    dialog.onclose = () => resolve(dialog.returnValue === "yes");
  });
}
$("no").onclick = () => $("question").close();
$("yes").onclick = () => $("question").close("yes");
async function discard() {
  if (busy) return false;
  if (
    dirty &&
    !(await question("放弃未保存的修改？", "修改将不会保存。", "放弃修改"))
  )
    return false;
  dirty = false;
  return true;
}
function lock(flag) {
  busy = flag;
  for (const id of ["bot", "group", "refresh", "submit", "cancel"])
    $(id).disabled = flag;
  $("page").inert = flag;
  $("fields").inert = flag;
}
async function load(directory = false, message = "") {
  const token = ++serial;
  view = null;
  $("page").replaceChildren();
  $("state").textContent = "";
  note("加载中…");
  for (const id of ["count", "active", "next"]) $(id).textContent = "—";
  try {
    if (directory) {
      const result = await api({ op: "directory" });
      if (token !== serial) return;
      rows = result.rows;
      choose(
        $("bot"),
        [...new Map(rows.map((x) => [x.bot, `${x.label} (${x.bot})`]))],
        scope?.bot,
      );
    }
    const bot = $("bot").value;
    choose(
      $("group"),
      rows.filter((x) => x.bot === bot).map((x) => [x.g, `${x.name} (${x.g})`]),
      $("group").value,
    );
    scope = { bot, g: $("group").value };
    if (!scope.g)
      return note("暂无可用群聊，请连接 OneBot 账号并加入群后刷新。");
    const result = await send({ op: "view" });
    if (token !== serial) return;
    view = result;
    $("count").textContent = view.tasks.length;
    $("active").textContent =
      view.plans.length && owned()
        ? view.plans.length
        : view.tasks.filter((t) => t.active).length;
    $("next").textContent =
      view.tasks
        .map((t) => t.next)
        .filter(Boolean)
        .sort((a, b) => future(a) - future(b))[0] || "—";
    const state = [
      view.unknown
        ? "目录状态未知"
        : view.live
          ? "Bot 在线"
          : current().state === "正常"
            ? "连接不可用"
            : current().state,
    ];
    if (owned()) state.push("本账号响应");
    if (!owned())
      state.push(
        view.owner
          ? `非响应 Bot · 当前由 ${view.owner} 接管`
          : "请在设置中指定响应 Bot",
      );
    state.push(view.enabled ? "群召集已启用" : "群已停用");
    if (!view.members) state.push("无法加载成员，名单编辑已禁用");
    $("state").classList.toggle(
      "ready",
      view.live && owned() && view.enabled && !view.unknown,
    );
    $("state").textContent = state.join(" · ");
    note(message);
    render();
  } catch (e) {
    if (token === serial) {
      problem(e);
      $("state").textContent = "加载失败，请刷新重试";
    }
  }
}
function future(label) {
  const now = new Date(Date.now() + 28800000),
    year = now.getUTCFullYear();
  const at = (y) => Date.parse(`${y}-${label.replace(" ", "T")}:00+08:00`);
  return at(year) < Date.now() ? at(year + 1) : at(year);
}
$("refresh").onclick = async () => {
  if (await discard()) await load(true);
};
tabs.forEach((b, i) => {
  b.tabIndex = i === 0 ? 0 : -1;
  b.onclick = async () => {
    if (tab === i || !(await discard())) return;
    tab = i;
    tabs.forEach((x, j) => {
      x.setAttribute("aria-selected", i === j);
      x.tabIndex = i === j ? 0 : -1;
    });
    if (view) {
      note();
      render();
    }
  };
  b.onkeydown = (e) => {
    if (["ArrowRight", "ArrowLeft"].includes(e.key)) {
      const x = tabs[(i + (e.key === "ArrowRight" ? 1 : 3)) % 4];
      x.focus();
      x.click();
    }
  };
});
function render() {
  $("page").replaceChildren();
  if (tab === 3) return settings();
  if (tab === 2) return logs();
  $("page").innerHTML =
    `<div class="bar"><input id="search" type="search" aria-label="搜索任务" placeholder="搜索任务名称">${tab === 0 ? btn("new", "＋ 新建任务", !view.members, "primary") : "<small>北京时间</small>"}</div><div id="list"></div>`;
  $("search").oninput = list;
  list();
}
function list() {
  const tasks = view.tasks.filter((t) =>
    t.name.includes($("search").value.trim()),
  );
  $("list").innerHTML =
    tasks
      .map((t) => {
        const plan = t.times.length
          ? `${t.days.length === 7 ? "每天" : t.days.join("、")} ${t.times.join(" / ")}`
          : "未设置计划";
        const status = t.active ? "定时开启" : "定时关闭";
        const tools =
          tab === 0
            ? btn("edit", "编辑", !view.live) +
              btn("delete", "删除", !view.live, "danger")
            : btn("plan", "编辑计划", !view.live) +
              btn(
                t.active ? "off" : "on",
                t.active ? "关闭" : "开启",
                !view.live || !owned() || !t.ids.length || !t.times.length,
              );
        return `<article data-id="${esc(t.id)}">${t.photo && tab === 0 ? '<img alt="任务配图" class="thumb">' : `<span class="monogram" aria-hidden="true">${esc([...t.name][0])}</span>`}<div class="grow"><h3>${esc(t.name)}来人</h3><small>${t.ids.length ? t.ids.length + " 人" : "暂无成员"} · <span class="tag ${t.active ? "on" : ""}">${status}</span>${t.next ? " · 下次 " + esc(t.next) : ""}</small>${tab ? `<div>${esc(plan)}</div>` : t.text ? `<div class="caption">${esc(t.text)}</div>` : ""}</div><div class="actions">${tools}</div></article>`;
      })
      .join("") ||
    `<div class="empty">${view.tasks.length ? "没有匹配的任务" : tab ? "请先在任务页新建任务" : "本群暂无任务"}</div>`;
  if (tab === 1) {
    const warnings = conflicts(view.tasks, view.settings);
    if (warnings.length)
      $("list").insertAdjacentHTML(
        "afterbegin",
        `<details><summary>预计排队或跳过 · ${warnings.length} 项</summary>${warnings.map(esc).join("<br>")}</details>`,
      );
  }
  for (const img of $("list").querySelectorAll("img"))
    send({ op: "photo", id: img.parentNode.dataset.id, small: true })
      .then((x) => {
        if (x.image) img.src = "data:image/png;base64," + x.image;
        else img.hidden = true;
      })
      .catch(() => {
        img.hidden = true;
      });
}
function settings() {
  const s = view.settings;
  const number = (id, title, min = 1) =>
    `<label>${title}<input type="number" id="${id}" min="${min}" required value="${s[id]}"></label>`;
  $("page").innerHTML =
    `<article><div><h3>响应 Bot：${esc(view.owner || "未指定")}</h3>${view.enabled ? "群召集已启用" : "群召集已停用"}</div>${owned() ? btn(view.enabled ? "pause" : "resume", view.enabled ? "停用本群" : "启用本群", !view.live) : btn("owner", "由此 Bot 接管", !view.live)}</article>
  <form class="box" id="settings"><h3>召集规则</h3><div class="grid">${number("limit", "单任务人数上限")}<div class="limits">每天最多 12 个时刻 · 文案 200 字<br>单张配图 5 MiB · 日志保留 30 天</div></div>
  <h3>防刷屏</h3><div class="grid">${number("cooldown", "同任务冷却（秒）")}${number("gap", "群发送间隔（秒）")}${number("user", "发起人冷却（秒，0 关闭）", 0)}</div><small>查询间隔：每人每群 3 秒</small><div id="warnings"></div>
  <h3>卡片展示</h3><div class="grid"><label>卡片主题<button type="button" class="pick" id="theme"></button></label><div class="limits">中文字体：${esc(view.font)}</div></div><div id="over" role="alert" class="danger"></div><div><button class="primary" id="apply"${disabled(!view.live)}>保存设置</button></div></form>`;
  choose($("theme"), [["light", "浅色"], ["dark", "深色"]], s.theme);
  $("settings").oninput = () => {
    dirty = true;
    const over = view.tasks.filter(
      (t) => t.ids.length > Number($("limit").value),
    );
    $("over").textContent = over.length
      ? "请先调整：" +
        over.map((t) => `${t.name}（${t.ids.length} 人）`).join("、")
      : "";
    $("apply").disabled = !view.live || !!over.length;
    $("warnings").textContent = conflicts(view.tasks, {
      cooldown: Number($("cooldown").value),
      gap: Number($("gap").value),
    }).join("\n");
  };
  $("settings").onsubmit = (e) => {
    e.preventDefault();
    mutate({
      op: "settings",
      revision: view.revision,
      ...Object.fromEntries(
        Object.keys(s).map((k) => [
          k,
          k === "theme" ? $(k).value : $(k).valueAsNumber,
        ]),
      ),
    });
  };
}
function logs() {
  records = [];
  $("page").innerHTML =
    `<section class="box logs"><div class="grid">
      <label>起始时间（北京时间）<input id="from" placeholder="YYYY-MM-DD HH:mm" maxlength="16"></label>
      <label>任务<input id="taskFilter" type="search" placeholder="搜索任务"></label>
      <label>来源<button class="pick" id="source"></button></label>
      <label>结果<input id="result" type="search" placeholder="搜索结果或原因"></label>
    </div><small id="summary" role="status">正在加载日志…</small>
    <div id="records"></div>${btn("more", "加载更早记录")}</section>`;
  choose($("source"), [["", "全部"], ...["面板", "群命令", "定时", "群事件"].map(s => [s, s])]);
  $("page").querySelector(".grid").oninput = filterLogs;
  more();
}
async function more() {
  const target = $("records"),
    button = $("page").querySelector("[data-action=more]");
  button.disabled = true;
  try {
    const data = await send({ op: "logs", before: records.at(-1)?.ts });
    if (!target.isConnected) return;
    records.push(...data.logs);
    filterLogs();
    button.hidden = data.logs.length < 200;
  } catch (e) {
    if (target.isConnected) {
      $("summary").textContent = "日志加载失败";
      problem(e);
    }
  } finally {
    button.disabled = false;
  }
}
const actions = {
  save: "保存任务",
  plan: "修改计划",
  on: "开启定时",
  off: "关闭定时",
  exit: "退出",
  delete: "删除",
  settings: "保存设置",
  pause: "停用",
  resume: "启用",
  owner: "切换 Bot",
};
function filterLogs() {
  const raw = $("from").value.trim().replace("T", " ");
  const stamp = raw.length === 10 ? raw + " 00:00" : raw;
  const from = Date.parse(stamp.replace(" ", "T") + ":00Z");
  if (raw && (!Number.isFinite(from) ||
      new Date(from).toISOString().slice(0, 16).replace("T", " ") !== stamp)) {
    $("summary").textContent = "请输入有效的北京时间，例如 2026-01-15 09:30";
    $("records").replaceChildren();
    return;
  }
  const start = raw ? from - 8 * 3600000 : 0;
  const matches = records.filter(
        (r) =>
          r.ts * 1000 >= start &&
          r.task.includes($("taskFilter").value) &&
          r.source.includes($("source").value) &&
          r.result.includes($("result").value),
      );
  $("summary").textContent = `显示 ${matches.length} 条 · 已加载 ${records.length} 条`;
  $("records").innerHTML = matches
      .map(
        (r) =>
          `<article><div class="grow"><b>${esc(r.task)} ${esc(actions[r.action] || r.action)}</b><div class="muted">${new Date(r.ts * 1000).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })} · ${esc(r.source)} · ${esc(r.actor)}</div></div><div class="tag ${/未知|提交中/.test(r.result) ? "pending" : /拒绝|失败|异常/.test(r.result) || r.action === "操作失败" ? "danger" : /成功|受理|已清理/.test(r.result) ? "on" : "skipped"}">${esc(r.result)}${r.action === "召集" ? " · " + r.count + " 人" : ""}</div></article>`,
      )
      .join("") || "<p>当前记录中暂无匹配结果</p>";
}
async function mutate(data) {
  if (busy) return;
  lock(true);
  try {
    const result = await send(data);
    dirty = false;
    $("editor").close();
    await load(false, result.message);
  } catch (e) {
    if ($("editor").open) $("error").textContent = e.message;
    else problem(e);
  } finally {
    lock(false);
  }
}
function open(title, html, submit) {
  $("title").textContent = title;
  $("fields").innerHTML = html;
  $("error").textContent = "";
  $("form").oninput = () => {
    dirty = true;
  };
  $("form").onsubmit = (e) => {
    e.preventDefault();
    submit();
  };
  $("editor").showModal();
}
$("cancel").onclick = async () => {
  if (await discard()) $("editor").close();
};
$("editor").oncancel = (e) => {
  if (e.target !== $("editor")) return;
  e.preventDefault();
  $("cancel").click();
};
function edit(t) {
  let image,
    generation = 0;
  const ids = new Set(t?.ids || []);
  const members = new Map(Object.entries(view.members || {}));
  members.delete(scope.bot);
  for (const id of ids) if (!members.has(id)) members.set(id, "待核验");
  const payload = (op) => ({
    op,
    ...(t ? ref(t) : {}),
    name: $("name").value,
    text: $("text").value,
    ids: [...ids],
    image,
  });
  open(
    t ? "编辑任务" : "新建任务",
    `<label>任务名称<input id="name" required maxlength="20" value="${esc(t?.name)}"></label>
  <label>群成员 <span id="selected"></span><input id="find" type="search" placeholder="搜索群昵称或 QQ 号"${disabled(!view.members)}></label><div id="chips"></div><div id="members"${view.members ? "" : " hidden"}>${[
    ...members,
  ]
    .sort(([a], [b]) => Number(ids.has(b)) - Number(ids.has(a)))
    .map(
      ([id, name]) =>
        `<label><input type="checkbox" value="${esc(id)}" ${ids.has(id) ? "checked" : ""}>${esc(name)} (${esc(id)})</label>`,
    )
    .join("")}</div>
  <label>文案<textarea id="text" maxlength="200" rows="3">${esc(t?.text)}</textarea></label>
  <div class="upload"><small>配图 · 最大 5 MiB，动图取首帧</small>
    <input id="file" hidden type="file" accept="image/png,image/jpeg,image/webp,image/gif">
    <div class="actions">${btn("upload", "选择文件")}${btn("clear", "移除配图")}${btn("preview", "预览卡片")}</div>
    <small id="filename"></small><img id="sourceImage" class="thumb" hidden alt="当前配图">
  </div><img id="preview" hidden alt="卡片预览">`,
    () => mutate(payload("save")),
  );
  const update = () => {
    $("selected").textContent = `${ids.size} / ${view.settings.limit} 人`;
    $("chips").innerHTML =
      [...ids]
        .map(
          (id) =>
            `<button type="button" data-uid="${esc(id)}"${disabled(!view.members)}>${esc(members.get(id))} (${esc(id)})${view.members ? " ×" : ""}</button>`,
        )
        .join("") +
      (view.members
        ? ""
        : "<small>无法核验成员，仅可修改名称、文案与配图。</small>");
  };
  update();
  $("chips").onclick = (e) => {
    const uid = e.target.dataset.uid;
    if (!uid) return;
    ids.delete(uid);
    for (const box of $("members").querySelectorAll("input"))
      if (box.value === uid) box.checked = false;
    dirty = true;
    $("preview").hidden = true;
    update();
  };
  $("fields").oninput = () => {
    $("preview").hidden = true;
    $("error").textContent = "";
  };
  $("find").oninput = (e) => {
    e.stopPropagation();
    for (const row of $("members").children)
      row.hidden = !row.textContent.includes(e.target.value);
  };
  $("members").onchange = ({ target }) => {
    if (target.checked) ids.add(target.value);
    else ids.delete(target.value);
    update();
  };
  const img = $("sourceImage");
  const display = (src, ver, target = img) => {
    if (img.isConnected && ver === generation) {
      target.src = src;
      target.hidden = false;
    }
  };
  if (t?.photo)
    send({ op: "photo", id: t.id })
      .then((x) => {
        if (x.image) display("data:image/png;base64," + x.image, 0);
      })
      .catch(() => {});
  $("file").onchange = () => {
    const file = $("file").files[0];
    if (!file) return;
    if (file.size > 5242880) {
      $("file").value = "";
      $("error").textContent = "图片超过 5 MiB";
      return;
    }
    const version = ++generation;
    const reader = new FileReader();
    $("submit").disabled = true;
    reader.onload = () => {
      if (img.isConnected && version === generation) {
        image = reader.result.split(",")[1];
        $("filename").textContent = file.name;
        display(reader.result, version);
      }
    };
    reader.onerror = () => {
      if (img.isConnected && version === generation)
        $("error").textContent = "文件读取失败，请重新选择。";
    };
    reader.onloadend = () => {
      if (img.isConnected && version === generation)
        $("submit").disabled = false;
    };
    reader.readAsDataURL(file);
  };
  $("fields").onclick = async (e) => {
    const action = e.target.dataset.action;
    if (action === "upload") $("file").click();
    if (action === "clear") {
      generation++;
      $("submit").disabled = false;
      $("preview").hidden = true;
      image = "";
      $("filename").textContent = "";
      dirty = true;
      $("file").value = "";
      img.hidden = true;
    }
    if (action === "preview" && !$("submit").disabled) {
      const version = ++generation;
      lock(true);
      try {
        const x = await send(payload("preview"));
        display("data:image/jpeg;base64," + x.image, version, $("preview"));
        $("error").textContent = x.animated ? "动图已取首帧" : "";
      } catch (err) {
        $("error").textContent = err.message;
      } finally {
        lock(false);
      }
    }
  };
}
function plan(t) {
  const selected = () =>
    [...$("fields").querySelectorAll(":checked")].map((x) => x.value);
  const times = () =>
    $("times")
      .value.trim()
      .split(/[，,\s]+/);
  open(
    `定时 · ${t.name}`,
    `<div class="days">${days.map((d) => `<label><input type="checkbox" value="${d}"${!t.days.length || t.days.includes(d) ? " checked" : ""}>${d}</label>`).join("")}</div><label>北京时间 · 每天最多 12 个时刻<input required id="times" placeholder="10:00, 20:00" value="${t.times.join(", ")}"></label><div id="conflict"></div><small>修改计划后需重新开启定时。</small>`,
    () => mutate({ op: "plan", ...ref(t), days: selected(), times: times() }),
  );
  $("fields").onclick = null;
  function warn() {
    const candidate = { ...t, active: true, days: selected(), times: times() };
    const rows = view.tasks.map((x) => (x.id === t.id ? candidate : x));
    $("conflict").textContent = conflicts(rows, view.settings, t.id).join("\n");
  }
  $("fields").oninput = warn;
  warn();
}
$("editor").onclose = () => {
  $("fields").oninput = null;
  $("fields").onclick = null;
  $("fields").replaceChildren();
  $("submit").disabled = false;
};
$("page").onclick = async (e) => {
  const action = e.target.dataset.action;
  if (!action || busy) return;
  const t = view.tasks.find(
    (x) => x.id === e.target.closest("article")?.dataset.id,
  );
  if (action === "more") return more();
  if (action === "edit" || action === "new") return edit(t);
  if (action === "plan") return plan(t);
  if (action === "on") {
    const warnings = conflicts(
      view.tasks.map((x) => (x === t ? { ...x, active: true } : x)),
      view.settings,
      t.id,
    );
    if (
      warnings.length &&
      !(await question("开启后预计排队或跳过", warnings.join("\n"), "仍然开启"))
    )
      return;
  }
  if (!(await discard())) return;
  if (
    action === "delete" &&
    !(await question(
      `删除「${t.name}」？`,
      `Bot ${scope.bot} · ${current().name}（${scope.g}）· ${t.ids.length} 人\n${t.times.length ? "将删除计划：" + t.days.join("、") + " " + t.times.join("、") + "。" : ""}删除后无法恢复。`,
      "确认删除",
    ))
  )
    return;
  if (
    ["owner", "pause", "resume"].includes(action) &&
    !(await question(
      action === "owner"
        ? `切换响应 Bot 至 ${scope.bot}？`
        : action === "pause"
          ? "暂停本群召集？"
          : "恢复本群召集？",
      `${current().name} (${scope.g}) · 当前 Bot ${view.owner || "未指定"}\n涉及计划：${view.plans.join("、") || "无"}${action === "owner" ? "。旧计划将关闭，任务不会迁移。" : ""}`,
      "确认",
    ))
  )
    return;
  await mutate({ op: action, revision: view.revision, ...(t ? ref(t) : {}) });
};
function theme(ctx) {
  document.documentElement.classList.toggle(
    "dark",
    ctx?.isDark ?? matchMedia("(prefers-color-scheme:dark)").matches,
  );
}
if (bridge) {
  bridge.onContext(theme);
  try {
    theme(await bridge.ready());
    await load(true);
  } catch (e) {
    problem(e);
  }
} else {
  theme();
  note("请在 AstrBot 管理端打开此页面。", true);
  $("refresh").disabled = true;
}

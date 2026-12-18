const bridge = window.AstrBotPluginPage;
const $ = (id) => document.getElementById(id);
const tabs = [...document.querySelectorAll("[role=tab]")];
const days = [..."一二三四五六日"].map((d) => "周" + d);
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        ch
      ],
  );
const disabled = (flag) => (flag ? " disabled" : "");
const btn = (action, label, off = false, cls = "") =>
  `<button type="button" data-action="${action}" class="${cls}"${disabled(off)}>${label}</button>`;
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
function choose(select, choices, value) {
  select.replaceChildren(...choices.map(([id, name]) => new Option(name, id)));
  if (choices.some(([id]) => id === value)) select.value = value;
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
    const state = [];
    if (!view.live)
      state.push(current().state === "正常" ? "连接不可用" : current().state);
    if (!owned())
      state.push(
        view.owner
          ? `非响应 Bot · 当前由 ${view.owner} 接管`
          : "请在设置中指定响应 Bot",
      );
    if (!view.enabled) state.push("群已停用");
    if (!view.members) state.push("无法加载成员，名单编辑已禁用");
    $("state").textContent = state.join(" · ");
    note(message);
    render();
  } catch (e) {
    if (token === serial) problem(e);
  }
}
function future(label) {
  const now = new Date(Date.now() + 28800000),
    year = now.getUTCFullYear();
  const at = (y) => Date.parse(`${y}-${label.replace(" ", "T")}:00+08:00`);
  return at(year) < Date.now() ? at(year + 1) : at(year);
}
async function switchScope(id) {
  const value = $(id).value;
  if (scope) $(id).value = id === "bot" ? scope.bot : scope.g;
  if (!(await discard())) return;
  $(id).value = value;
  if (id === "bot") $("group").replaceChildren();
  await load();
}
$("bot").onchange = () => switchScope("bot");
$("group").onchange = () => switchScope("group");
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
            ? btn("edit", "编辑", !view.members) +
              btn("delete", "删除", !view.live, "danger")
            : btn("plan", "编辑计划", !view.live) +
              btn(
                t.active ? "off" : "on",
                t.active ? "关闭" : "开启",
                !view.live || !owned() || !t.ids.length || !t.times.length,
              );
        return `<article data-id="${t.id}">${t.photo && tab === 0 ? '<img alt="任务配图" class="thumb">' : ""}<div class="grow"><h3>${esc(t.name)}来人</h3><small>${t.ids.length ? t.ids.length + " 人" : "暂无成员"} · <span class="${t.active ? "on" : ""}">${status}</span>${t.next ? " · 下次 " + t.next : ""}</small>${tab ? `<div>${plan}</div>` : ""}</div><div class="actions">${tools}</div></article>`;
      })
      .join("") || '<div class="empty">暂无匹配的任务</div>';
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
  <form class="box" id="settings"><div class="grid">${number("limit", "单任务人数上限")}${number("cooldown", "同任务冷却（秒）")}${number("gap", "群发送间隔（秒）")}${number("user", "发起人冷却（秒，0 关闭）", 0)}<label>卡片主题<select id="theme"><option value="light">浅色</option><option value="dark">深色</option></select></label></div><div id="over" role="alert" class="danger"></div><div><button class="primary" id="apply"${disabled(!view.live)}>保存设置</button></div></form>`;
  $("theme").value = s.theme;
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
    `<div class="grid"><label>起始时间（北京时间）<input id="from" type="datetime-local"></label><label>任务<input id="taskFilter" type="search"></label><label>来源<select id="source"><option value="">全部</option><option>面板</option><option>群命令</option><option>定时</option><option>群事件</option></select></label><label>结果<input id="result" type="search"></label></div><div id="records"></div>${btn("more", "加载更早记录")}`;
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
    if (target.isConnected) problem(e);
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
  const from = Date.parse($("from").value + ":00+08:00") || 0;
  $("records").innerHTML =
    records
      .filter(
        (r) =>
          r.ts * 1000 >= from &&
          r.task.includes($("taskFilter").value) &&
          r.source.includes($("source").value) &&
          r.result.includes($("result").value),
      )
      .map(
        (r) =>
          `<article><div class="grow"><b>${esc(r.task)} ${esc(actions[r.action] || r.action)}</b><div class="muted">${new Date(r.ts * 1000).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai" })} · ${esc(r.source)} · ${esc(r.actor)}</div></div><div>${esc(r.result)} · ${r.count} 人</div></article>`,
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
  e.preventDefault();
  $("cancel").click();
};
function edit(t) {
  let image,
    generation = 0;
  const ids = new Set(t?.ids || []);
  const members = new Map(Object.entries(view.members));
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
  <label>群成员 <span id="selected"></span><input id="find" type="search" placeholder="搜索群昵称或 QQ 号"></label><div id="members">${[
    ...members,
  ]
    .sort(([a], [b]) => Number(ids.has(b)) - Number(ids.has(a)))
    .map(
      ([id, name]) =>
        `<label><input type="checkbox" value="${esc(id)}" ${ids.has(id) ? "checked" : ""}>${esc(name)} (${esc(id)})</label>`,
    )
    .join("")}</div>
  <label>文案<textarea id="text" maxlength="200" rows="3">${esc(t?.text)}</textarea></label>
  <label>配图 · 最大 5 MiB，动图取首帧<input id="file" type="file" accept="image/png,image/jpeg,image/webp,image/gif"></label><div class="actions">${btn("clear", "移除配图")}${btn("preview", "预览卡片")}</div><img id="preview" hidden alt="卡片预览">`,
    () => mutate(payload("save")),
  );
  const update = () => {
    $("selected").textContent = `${ids.size} / ${view.settings.limit} 人`;
  };
  update();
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
  const img = $("preview");
  const display = (src, ver) => {
    if (img.isConnected && ver === generation) {
      img.src = src;
      img.hidden = false;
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
    const version = ++generation;
    image = undefined;
    img.hidden = true;
    $("error").textContent = "";
    if (file.size > 5242880) {
      $("file").value = "";
      $("error").textContent = "图片超过 5 MiB";
      return;
    }
    const reader = new FileReader();
    $("submit").disabled = true;
    reader.onload = () => {
      if (img.isConnected && version === generation) {
        image = reader.result.split(",")[1];
        display(reader.result, version);
      }
    };
    reader.onloadend = () => {
      if (img.isConnected) $("submit").disabled = false;
    };
    reader.readAsDataURL(file);
  };
  $("fields").onclick = async (e) => {
    const action = e.target.dataset.action;
    if (action === "clear") {
      generation++;
      image = "";
      dirty = true;
      $("file").value = "";
      img.hidden = true;
    }
    if (action === "preview" && !$("submit").disabled) {
      const version = ++generation;
      lock(true);
      try {
        const x = await send(payload("preview"));
        display("data:image/jpeg;base64," + x.image, version);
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
    const seconds = (s) =>
      Number(s.slice(0, 2)) * 3600 + Number(s.slice(3)) * 60;
    const sorted = times()
      .map(seconds)
      .sort((a, b) => a - b);
    const near = sorted.some(
      (v, i) => i && v - sorted[i - 1] < view.settings.cooldown,
    );
    const others = view.tasks.filter(
      (x) =>
        x.id !== t.id &&
        x.active &&
        x.days.some((d) => selected().includes(d)) &&
        x.times.some((v) =>
          sorted.some((s) => Math.abs(s - seconds(v)) < view.settings.gap),
        ),
    );
    $("conflict").textContent =
      (near ? "相邻时刻可能因冷却跳过。" : "") +
      (others.length
        ? "将与 " +
          others.map((x) => x.name).join("、") +
          " 按时间、同刻按任务 ID 排队。"
        : "");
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

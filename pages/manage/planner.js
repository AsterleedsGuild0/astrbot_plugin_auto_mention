const DAY = 86400,
  WEEK = 7 * DAY;
export const days = [..."一二三四五六日"].map((d) => "周" + d);
function label(at) {
  const time = ((at % WEEK) + WEEK) % WEEK;
  const digits = (value) => String(Math.floor(value) % 60).padStart(2, "0");
  return (
    days[Math.floor(time / DAY)] +
    " " +
    digits((time % DAY) / 3600) +
    ":" +
    digits(time / 60) +
    ":" +
    digits(time)
  );
}
// Simulate one preceding week so Sunday's queue and cooldown reach Monday.
export function conflicts(tasks, settings, focus) {
  const slots = [];
  for (const task of tasks) {
    if (!task.active) continue;
    for (const day of new Set(task.days))
      for (const time of new Set(task.times)) {
        if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time)) continue;
        const start =
          days.indexOf(day) * DAY +
          Number(time.slice(0, 2)) * 3600 +
          Number(time.slice(3)) * 60;
        for (const at of [start - WEEK, start, start + WEEK])
          slots.push({ at, task });
      }
  }
  slots.sort((a, b) => a.at - b.at || a.task.id.localeCompare(b.task.id));
  let last = null;
  const byTask = new Map(),
    warnings = new Set();
  for (const { task, at } of slots) {
    const when = Math.max(at, (last?.when ?? -Infinity) + settings.gap);
    const prior = byTask.get(task.id);
    if (prior !== undefined && at - prior < settings.cooldown) {
      if (at >= 0 && at < WEEK && (!focus || focus === task.id))
        warnings.add(`${label(at)} ${task.name}：同任务冷却，预计跳过`);
      continue;
    }
    if (
      at >= 0 &&
      at < WEEK &&
      last &&
      when > at &&
      (!focus || [last.task.id, task.id].includes(focus))
    ) {
      warnings.add(
        `${label(last.when)} ${last.task.name} → ${label(when)} ${task.name}`,
      );
    }
    last = { task, when };
    byTask.set(task.id, when);
  }
  return [...warnings];
}

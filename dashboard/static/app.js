// Ωmega dashboard page (T13). Polls the API from PLAN.md §10 every 2 s.
// Open /?sample to use the fake responses in static/sample/ instead of the API.
"use strict";

const POLL_MS = 2000;
const REQUEST_TIMEOUT_MS = 5000;
const NO_INCIDENT_AFTER_S = 60;      // simulate.py only reports errors on the dashboard's console
const NO_DIAGNOSIS_AFTER_S = 60;     // the AI call has a 20 s timeout, then the template is used
const SAMPLE = new URLSearchParams(location.search).has("sample");

const CONTAINERS = { web: "Web shop", db: "Database" };
const FAILURES = {
  deleted: "Container deleted", stopped: "Container stopped", network: "Network down",
  memory: "Memory nearly full", crash: "App crashed", freeze: "App frozen",
};
const ACTIONS = {
  app_restart: "Restart the app", app_kill_restart: "Kill and restart the app", net_up: "Bring the network up",
  container_start: "Start the container", container_restart: "Restart the container",
  restore_from_backup: "Restore from backup",
};
const STATES = {     // state: [word, tone, icon]
  healthy: ["Healthy", "ok", "ok"], failing: ["Failing", "bad", "bad"],
  recovering: ["Recovering", "work", "work"], needs_human: ["Needs a human", "bad", "bad"],
};
const TRIGGERS = [   // type for simulate.py, button text, container it breaks
  ["crash", "Crash the app", "web"], ["leak", "Leak memory", "web"], ["freeze", "Freeze the app", "web"],
  ["network", "Cut the network", "web"], ["delete", "Delete the container", "db"],
];

const $ = (id) => document.getElementById(id);
let data = null;          // last good {status, incidents, summary}
let offline = false;
let clockOffset = 0;      // server clock minus browser clock, in seconds
let selectedId = null;    // null = follow the newest event
let run = null;           // the failure triggered from this page
let chart = null;          // recovery times
let costChart = null;

// ---------------------------------------------------------------- helpers

/** Make an element. Text always goes in as text, never as HTML: details, logs and AI answers are not trusted. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

function icon(name, extra = "") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", `icon ${extra}`);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

/** Rebuild `node` only if its data changed, so focus, scrolling and open details survive polling. */
function renderIfChanged(node, key, build) {
  const text = JSON.stringify(key);
  if (node.renderedKey === text) return;
  node.renderedKey = text;
  node.replaceChildren(...build().filter(Boolean));
}

const now = () => (SAMPLE && data ? data.status.watchdog.last_beat + 1 : Date.now() / 1000 + clockOffset);
const has = (n) => n !== null && n !== undefined;
const containerName = (c) => CONTAINERS[c] || c;
const failureName = (f) => FAILURES[f] || f;

function duration(s) {
  if (!has(s)) return "–";
  s = Math.max(0, s);
  if (s < 59.95) return `${s.toFixed(1)} s`;
  const total = Math.round(s);
  if (total < 3600) return `${Math.floor(total / 60)} min ${total % 60} s`;
  return `${Math.floor(total / 3600)} h ${Math.floor((total % 3600) / 60)} min`;
}

function age(s) {
  s = Math.max(0, Math.floor(s));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h`;
  return `${Math.floor(s / 86400)} d`;
}

/** Text with an age in it that tick() keeps up to date. */
const ago = (ts, before = "", after = " ago") =>
  el("span", { "data-ts": ts, "data-before": before, "data-after": after }, before + age(now() - ts) + after);

function tick() {
  for (const node of document.querySelectorAll("[data-ts]")) {
    const text = node.dataset.before + age(now() - Number(node.dataset.ts)) + node.dataset.after;
    if (node.textContent !== text) node.textContent = text;
  }
}

const money = (n) => n.toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const clockTime = (ts) => new Date(ts * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });

/** Status details may contain an action name, e.g. "app_restart (attempt 1)". */
const readable = (text) => (text || "").replace(/\b[a-z]+(?:_[a-z]+)+\b/g, (word) => ACTIONS[word] || word).replace(/^[a-z]/, (c) => c.toUpperCase());

// PLAN.md §5
const detectTime = (i) => i.detected_at - (i.injected_at ?? i.first_bad_at ?? i.detected_at);
const recoverTime = (i) => (has(i.recovered_at) ? i.recovered_at - i.detected_at : null);

// ---------------------------------------------------------------- polling

async function getJson(path, sample) {
  const url = SAMPLE ? `${document.body.dataset.static}sample/${sample}.json` : path;
  const response = await fetch(url, { signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS), cache: "no-store" });
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  const date = Date.parse(response.headers.get("Date"));   // the VM's clock can differ from this computer's
  if (date) {
    const offset = date / 1000 - Date.now() / 1000;
    if (Math.abs(offset - clockOffset) > 2) clockOffset = offset;
  }
  return response.json();
}

async function poll() {
  try {
    const [status, incidents, summary] = await Promise.all([
      getJson("/api/status", "status"), getJson("/api/incidents?limit=50", "incidents"), getJson("/api/summary", "summary"),
    ]);
    data = { status, incidents, summary };
    offline = false;
  } catch {
    offline = true;    // keep showing the last readings, marked as old
  }
  render();
  setTimeout(poll, POLL_MS);
}

// ---------------------------------------------------------------- rendering

function render() {
  const connection = offline ? "Not connected" : SAMPLE ? "Sample data, not live" : "Live, updates every 2 s";
  if ($("connection").textContent !== connection) $("connection").textContent = connection;
  renderHeadline();
  renderBanner();
  if (!data) return;
  renderCards();
  renderBackup();
  updateRun();
  renderTriggers();
  renderEvents();
  renderDiagnosis();
  renderMetrics();
  tick();
}

/** One sentence that answers "is everything fine?". The banner explains what to do about it. */
function headline() {
  if (offline) return data ? "Lost contact with the dashboard server" : "Cannot reach the dashboard server";
  if (!data.status.watchdog.alive) return "The watchdog is not running";
  const all = Object.entries(data.status.containers);
  const find = (...states) => all.find(([, c]) => states.includes(c.state));
  const lower = ([name]) => containerName(name).toLowerCase();
  if (find("needs_human")) return `The ${lower(find("needs_human"))} needs a human`;
  if (find("recovering")) return `Repairing the ${lower(find("recovering"))}`;
  if (find("failing")) return `The ${lower(find("failing"))} is failing`;
  if (find(null)) return "Waiting for the first check";
  return "Everything is healthy";
}

function renderHeadline() {
  const text = headline();
  if ($("headline").textContent !== text) $("headline").textContent = text;
}

function renderBanner() {
  const lines = [];
  if (offline) {
    lines.push(["offline"]);
  } else {
    for (const [name, c] of Object.entries(data.status.containers)) {
      if (c.state === "needs_human") lines.push(["human", name]);
    }
    if (!data.status.watchdog.alive) lines.push([has(data.status.watchdog.last_beat) ? "stale" : "never"]);
  }
  $("banner").hidden = lines.length === 0;
  renderIfChanged($("banner"), lines, () => lines.map(([kind, name]) => el("p", {}, {
    offline: "The dashboard server does not answer. " + (data ? "The readings below are old." : "Is dashboard.py running?"),
    human: `${containerName(name)} (${name}) needs a human. The automatic repairs did not work, and the watchdog will not touch it until it is healthy again.`,
    stale: "The watchdog is STALE: no heartbeat for more than 10 s, so failures are not being repaired. A long backup can also cause this for a moment.",
    never: "The watchdog has not started yet, so nothing is being checked.",
  }[kind])));
}

/** Container readings are only current while the watchdog is alive and the API answers. */
const readingsAreCurrent = () => !offline && data.status.watchdog.alive;

function containerCard(name, c) {
  let [word, tone, symbol] = STATES[c.state] || ["No data yet", "unknown", "unknown"];
  let detail = readable(c.detail);
  if (STATES[c.state] && !readingsAreCurrent()) {
    detail = `Last known: ${word.toLowerCase()}`;
    [word, tone, symbol] = ["Unknown", "unknown", "unknown"];
  }
  return cell(`${containerName(name)} (${name})`, word, tone, symbol, detail, has(c.updated_at) ? ago(c.updated_at, "Checked ") : null);
}

function cell(title, word, tone, symbol, ...details) {
  return el("article", { class: `cell tone-${tone}` },
    el("h2", {}, title),
    el("p", { class: "state" }, icon(symbol, symbol === "work" ? "spin" : ""), word),
    ...details.filter(Boolean).map((d) => el("p", { class: "detail" }, d)));
}

function renderCards() {
  const { containers, watchdog, last_failure: last } = data.status;
  const names = Object.keys(containers).sort((a, b) => (b === "web") - (a === "web"));
  const { diagnosis, logs, ...lastKey } = last || {};
  renderIfChanged($("cards"), [containers, watchdog, lastKey, offline], () => {
    const beat = has(watchdog.last_beat) ? ago(watchdog.last_beat, "Last heartbeat ") : null;
    let dog = watchdog.alive ? ["Running", "ok", "ok"] : has(watchdog.last_beat) ? ["Stale", "bad", "bad"] : ["Not started", "bad", "bad"];
    if (offline) dog = ["Unknown", "unknown", "unknown"];
    return [
      ...names.map((name) => containerCard(name, containers[name])),
      cell("Watchdog", ...dog, beat),
      last
        ? cell("Last failure", failureName(last.failure_type), ...incidentLook(last), `${containerName(last.container)}, ${incidentWord(last)}`, ago(last.detected_at, "Detected "))
        : cell("Last failure", "None yet", "ok", "ok", "Nothing has failed so far."),
    ];
  });
}

const incidentLook = (i) => ({ recovered: ["ok", "ok"], open: ["work", "work"] })[i.status] || ["bad", "bad"];
const incidentWord = (i) => ({ recovered: "recovered", open: "repairing now", needs_human: "needs a human" })[i.status] || i.status;

function renderBackup() {
  const seconds = data.status.backup_age_s;
  const text = has(seconds)
    ? `At most ${age(seconds)} old. A restore loses any order placed after the backup.`
    : "Not every container has one yet, so a deleted container may be lost.";
  if ($("backup").textContent !== text) $("backup").textContent = text;
}

// ---------------------------------------------------------------- trigger buttons

/** Why this button is off, or null if it can be used. */
function blocked(target) {
  if (!readingsAreCurrent()) return "Off while the watchdog is not running, because nothing would be repaired.";
  if (run && run.target === target && ["sending", "waiting"].includes(run.phase)) return "";
  if (data.status.containers[target]?.state !== "healthy") return `${containerName(target)} buttons are off until it is healthy again.`;
  return null;
}

function buildTriggers() {
  for (const target of new Set(TRIGGERS.map(([, , t]) => t))) {
    $("buttons").append(el("div", { class: "group", role: "group", "aria-label": containerName(target) },
      el("p", {}, containerName(target)),
      ...TRIGGERS.filter(([, , t]) => t === target).map(([type, label]) =>
        el("button", { type: "button", class: type === "delete" ? "danger" : null, "data-target": target, onclick: () => press(type, target) }, label))));
  }
}

function renderTriggers() {
  let reason = "";
  for (const button of $("buttons").querySelectorAll("button")) {
    const why = blocked(button.dataset.target);
    button.setAttribute("aria-disabled", why !== null);   // not `disabled`: that would drop keyboard focus
    reason = reason || why || "";
  }
  if ($("why").textContent !== reason) $("why").textContent = reason;
  // a finished run's result stays visible, but not when the watchdog has stopped since
  const showRun = run && (run.phase !== "done" || readingsAreCurrent());
  const text = showRun ? run.text : readingsAreCurrent() ? "Break something from the menu and the watchdog repairs it by itself." : "";
  if ($("run").textContent !== text) $("run").textContent = text;
}

function press(type, target) {
  if (!data || blocked(target) !== null) return;
  if (type !== "delete") { trigger(type, target); return; }
  const backup = data.status.backup_age_s;
  $("confirm-text").textContent = has(backup)
    ? `The watchdog restores it from the newest backup. Shop orders made since then (up to ${age(backup)}) are lost.`
    : "Not every container has a backup yet. Without a database backup, the simulation refuses to delete it.";
  $("confirm").returnValue = "";
  $("confirm").showModal();
}

async function trigger(type, target) {
  const label = TRIGGERS.find(([t]) => t === type)[1];
  if (SAMPLE) {
    run = { target, phase: "done", text: `"${label}" pressed. This is sample data, so nothing was broken.` };
    renderTriggers();
    return;
  }
  const mine = run = { target, label, phase: "sending", at: now(), lastId: data.incidents[0]?.id ?? 0, text: `${label}: sending…` };
  renderTriggers();
  try {
    const response = await fetch(`/api/simulate/${type}`, { method: "POST", signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS) });
    const body = await response.json();
    if (!body.ok) throw new Error(body.error);
    mine.phase = "waiting";
    mine.text = `${label}: sent. Waiting for the watchdog to notice…`;
    selectedId = null;     // follow the new event
  } catch (error) {
    mine.phase = "done";
    mine.text = `${label}: this did not work. ${error.message || "The server did not answer."}`;
  }
  renderTriggers();
}

/** Follow the triggered failure from "sent" to "recovered". */
function updateRun() {
  if (!run || !["waiting", "detected"].includes(run.phase)) return;
  const incident = data.incidents.find((i) => (run.incidentId ? i.id === run.incidentId : i.id > run.lastId && i.container === run.target));
  if (!incident) {
    if (run.phase === "waiting" && now() - run.at > NO_INCIDENT_AFTER_S) {
      run.phase = "done";
      run.text = `${run.label}: nothing was detected in ${NO_INCIDENT_AFTER_S} s. See the console where dashboard.py runs for errors from simulate.py.`;
    }
    return;
  }
  run.incidentId = incident.id;
  const detected = `${run.label}: detected after ${duration(detectTime(incident))}`;
  if (incident.status === "recovered") {
    run.phase = "done";
    run.text = `${detected}, recovered ${duration(recoverTime(incident))} later. Downtime ${duration(incident.downtime_s)}.`;
  } else if (incident.status === "needs_human") {
    run.phase = "done";
    run.text = `${detected}, but the repairs did not work. It needs a human.`;
  } else {
    run.phase = "detected";
    run.text = `${detected}. Repairing now…`;
  }
}

// ---------------------------------------------------------------- events and diagnosis

const selected = () => data.incidents.find((i) => i.id === selectedId) || data.incidents[0];

function renderEvents() {
  const list = $("events");
  const current = selected();
  const rows = data.incidents.map((i) => [i.id, i.failure_type, i.container, i.status, i.detected_at, i.downtime_s, i.id === current.id]);
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.id : null;
  renderIfChanged(list, rows, () => (rows.length ? data.incidents.map((i) => eventRow(i, i.id === current.id))
    : [el("li", { class: "empty" }, "No failures yet. Break something to see how it is repaired.")]));
  if (focused && document.activeElement?.dataset.id !== focused) list.querySelector(`[data-id="${focused}"]`)?.focus();
}

function eventRow(i, isCurrent) {
  const [tone, symbol] = incidentLook(i);
  const longest = Math.max(...data.incidents.map((x) => x.downtime_s || 0));
  const down = has(i.downtime_s)
    ? [el("span", { class: "bar", "aria-hidden": "true" }, el("span", { style: `width:${(100 * i.downtime_s) / longest}%` })), el("span", { class: "sr-only" }, "down "), duration(i.downtime_s)]
    : [i.status === "open" ? "Repairing now" : "Needs a human"];
  return el("li", {}, el("button", { type: "button", "data-id": i.id, "aria-current": isCurrent ? "true" : null, class: `tone-${tone}`, onclick: () => openIncident(i.id) },
    icon(symbol),
    el("span", { class: "what" }, el("span", { class: "name" }, failureName(i.failure_type)), el("span", { class: "sub" }, containerName(i.container))),
    el("span", { class: "down" }, ...down),
    el("span", { class: "price" }, ...(has(i.cost) ? [el("span", { class: "sr-only" }, "cost "), money(i.cost)] : ["–"])),
    el("span", { class: "when" }, ago(i.detected_at))));
}

function openIncident(id) {
  selectedId = id;
  renderEvents();
  renderDiagnosis();
  if (matchMedia("(max-width: 1100px)").matches) {    // one column: the panel is below the list
    $("h-diagnosis").focus({ preventScroll: true });
    $("diagnosis").scrollIntoView({ block: "start" });
  }
}

function backToEvents() {
  const row = $("events").querySelector("[aria-current]");
  $("h-events").scrollIntoView({ block: "start" });
  row?.focus({ preventScroll: true });
}

function renderDiagnosis() {
  const i = selected();
  const body = $("diagnosis-body");
  const late = i && has(i.recovered_at) && now() - i.recovered_at > NO_DIAGNOSIS_AFTER_S;
  const logsOpen = body.incidentId === i?.id && body.querySelector("details")?.open;
  renderIfChanged(body, [i, late], () => {
    if (!i) return [el("p", { class: "note" }, "When something fails, the explanation of what happened appears here.")];
    return [
      el("p", { class: "title" }, `${failureName(i.failure_type)}: ${containerName(i.container).toLowerCase()}`),
      el("p", { class: "meta" }, `Detected ${clockTime(i.detected_at)}, ${incidentWord(i)}`),
      figures([["Detect", duration(detectTime(i))], ["Recover", duration(recoverTime(i))], ["Downtime", duration(i.downtime_s)], ["Cost", has(i.cost) ? money(i.cost) : "–"]]),
      ...explanation(i, late),
      ...repairSteps(i),
      i.logs ? el("details", { open: logsOpen ? "" : null }, el("summary", {}, "Log lines from the container"), el("pre", { tabindex: "0" }, i.logs)) : null,
      el("button", { type: "button", class: "link to-events", onclick: backToEvents }, "Back to incidents"),
    ];
  });
  body.incidentId = i?.id;
}

const figures = (pairs) => el("dl", { class: "figures" }, ...pairs.map(([label, value]) => el("div", {}, el("dt", {}, label), el("dd", {}, value))));

function explanation(i, late) {
  const d = i.diagnosis;
  if (!d) {
    const text = i.status === "open" ? "The explanation is written after the repair, so it never slows the repair down."
      : late ? "No explanation was saved for this event." : "Writing the explanation…";
    return [el("p", { class: "note" }, text)];
  }
  const answers = [["What happened", d.what_happened], ["Likely cause", d.likely_cause], ["Action taken", d.action_taken], ["How to prevent it", d.prevention_tip]];
  const severity = d.severity ? `${d.severity[0].toUpperCase()}${d.severity.slice(1)} severity. ` : "";
  return [
    el("dl", { class: "answers" }, ...answers.map(([label, text]) => el("div", {}, el("dt", {}, label), el("dd", {}, text || "–")))),
    el("p", { class: "note", style: "margin-top:14px" }, severity + (d.source === "ai" ? "Explanation written by AI." : "Standard explanation, not written by AI.")),
  ];
}

function repairSteps(i) {
  if (!i.actions.length) return [];
  return [
    el("h3", {}, "Repair steps"),
    el("ol", { class: "steps" }, ...i.actions.map((a) => el("li", {},
      icon(a.ok ? "ok" : "bad"),
      el("span", {}, `${ACTIONS[a.action] || a.action}: ${a.ok ? "command worked" : "command failed"}`,
        a.detail ? el("span", { class: "note command" }, a.detail) : null)))),
  ];
}

// ---------------------------------------------------------------- metrics

function renderMetrics() {
  const s = data.summary;
  $("total").textContent = money(s.total_cost);
  $("totals").textContent = s.incidents === 0 ? "No failures so far."
    : `${duration(s.total_downtime_s)} down in ${s.incidents} ${s.incidents === 1 ? "failure" : "failures"}.`
      + (has(s.availability_pct) ? ` Available ${s.availability_pct.toFixed(1)} % of the time since the watchdog started.` : "");
  renderCostChart();

  const rows = Object.entries(s.by_type)
    .map(([type, t]) => ({ name: failureName(type), count: t.count, detect: t.avg_detect_s, recover: t.avg_recover_s }))
    .sort((a, b) => (b.detect + b.recover) - (a.detect + a.recover));
  renderIfChanged($("chart-table").querySelector("tbody"), rows, () => (rows.length
    ? rows.map((r) => el("tr", {}, el("th", { scope: "row" }, r.name), el("td", {}, String(r.count)), el("td", {}, duration(r.detect)), el("td", {}, has(r.recover) ? duration(r.recover) : "Not recovered")))
    : [el("tr", {}, el("td", { colspan: "4" }, "No failures yet."))]));
  renderChart(rows);
}

/** With Chart.js the table stays for screen readers only. Without it (no internet) the table is what you see. */
function renderChart(rows) {
  const show = Boolean(window.Chart) && rows.length > 0;
  $("chart-box").hidden = !show;
  $("chart-table").classList.toggle("sr-only", show);
  if (!show) return;
  const key = JSON.stringify(rows);
  if (chart?.key === key) return;

  $("chart-box").style.height = `${rows.length * 32 + 40}px`;
  const labels = rows.map((r) => r.name);
  const values = [rows.map((r) => r.detect ?? 0), rows.map((r) => r.recover ?? 0)];
  if (!chart) chart = createChart();
  chart.key = key;
  chart.rows = rows;
  chart.data.labels = labels;
  chart.data.datasets.forEach((set, n) => { set.data = values[n]; });
  chart.resize();
  chart.update("none");
}

const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function chartDefaults() {
  Chart.defaults.font.family = '"Archivo", system-ui, sans-serif';
  Chart.defaults.font.size = 13;
  Chart.defaults.color = css("--muted");
  Chart.defaults.animation = false;
  Chart.defaults.maintainAspectRatio = false;
  Object.assign(Chart.defaults.plugins.tooltip, { backgroundColor: css("--raised"), titleColor: css("--ink"), bodyColor: css("--ink"), borderColor: css("--line-strong"), borderWidth: 1, cornerRadius: 4, displayColors: false });
}

function createChart() {
  chartDefaults();
  const totalsAtBarEnd = {
    id: "totalsAtBarEnd",
    afterDatasetsDraw(c) {
      const { ctx, rows } = c;
      ctx.save();
      ctx.font = '600 13px "Archivo", system-ui, sans-serif';
      ctx.fillStyle = css("--ink");
      ctx.textBaseline = "middle";
      c.getDatasetMeta(1).data.forEach((bar, n) => {
        const r = rows[n];
        ctx.fillText(has(r.recover) ? duration((r.detect ?? 0) + r.recover) : "not recovered", bar.x + 8, bar.y);
      });
      ctx.restore();
    },
  };
  return new Chart($("chart"), {
    type: "bar",
    data: { labels: [], datasets: [
      { label: "Detect", data: [], backgroundColor: css("--amber"), barThickness: 12 },
      { label: "Recover", data: [], backgroundColor: css("--green"), barThickness: 12 },
    ] },
    options: {
      indexAxis: "y",
      layout: { padding: { right: 88 } },
      scales: {
        x: { stacked: true, beginAtZero: true, display: false },
        y: { stacked: true, border: { display: false }, grid: { display: false }, ticks: { color: css("--ink"), crossAlign: "far" }, afterFit: (axis) => { axis.width = Math.max(axis.width, 132); } },   // room for the longest label on phones
      },
      plugins: {
        legend: { position: "bottom", align: "start", labels: { boxWidth: 12, boxHeight: 12 } },
        tooltip: { callbacks: { label: (item) => `${item.dataset.label}: ${duration(item.parsed.x)}` } },
      },
    },
    plugins: [totalsAtBarEnd],
  });
}

/** Running total of the cost, one step per repaired incident, ending at the total from the API. */
function renderCostChart() {
  const closed = data.incidents.filter((i) => has(i.cost)).sort((a, b) => a.recovered_at - b.recovered_at);
  const show = Boolean(window.Chart) && closed.length > 0;
  $("cost-box").hidden = !show;
  if (!show) return;
  const key = JSON.stringify([closed.map((i) => i.id), data.summary.total_cost, Math.floor(now() / 60)]);
  if (costChart?.key === key) return;

  // older incidents that are no longer in the list are the height the line starts at
  let sum = Math.max(0, data.summary.total_cost - closed.reduce((total, i) => total + i.cost, 0));
  const points = [{ x: closed[0].recovered_at - closed[0].downtime_s, y: sum }];
  for (const i of closed) {
    sum += i.cost;
    points.push({ x: i.recovered_at, y: sum, incident: i });
  }
  points.push({ x: Math.max(now(), closed.at(-1).recovered_at), y: sum });

  if (!costChart) costChart = createCostChart();
  costChart.key = key;
  const span = points.at(-1).x - points[0].x;
  const steps = [10, 30, 60, 300, 600, 900, 1800, 3600, 7200, 14400, 43200, 86400, 604800];
  const x = costChart.options.scales.x;
  x.min = points[0].x;
  x.max = points.at(-1).x;
  x.ticks.stepSize = steps.find((step) => span / step <= 5) || 2592000;
  x.ticks.format = span > 86400 ? { day: "numeric", month: "short" } : { hour: "2-digit", minute: "2-digit", ...(x.ticks.stepSize < 60 ? { second: "2-digit" } : {}) };
  costChart.data.datasets[0].data = points;
  costChart.update("none");
}

function createCostChart() {
  chartDefaults();
  return new Chart($("cost-chart"), {
    type: "line",
    data: { datasets: [{
      data: [], stepped: "before", borderColor: css("--accent"), borderWidth: 2, backgroundColor: css("--accent-soft"), fill: "origin",
      pointBackgroundColor: css("--accent"), pointHitRadius: 14,
      pointRadius: (c) => (c.raw?.incident ? 3 : 0), pointHoverRadius: (c) => (c.raw?.incident ? 5 : 0),
    }] },
    options: {
      scales: {
        x: { type: "linear", border: { color: css("--line-strong") }, grid: { display: false },
          // whole steps only: 15:10, 15:20 instead of the exact second the first failure happened
          afterBuildTicks: (axis) => { const step = axis.options.ticks.stepSize; axis.ticks = []; for (let v = Math.ceil(axis.min / step) * step; v <= axis.max; v += step) axis.ticks.push({ value: v }); },
          ticks: { maxRotation: 0, callback(value) { return new Date(value * 1000).toLocaleString("en-GB", this.options.ticks.format); } } },
        y: { beginAtZero: true, border: { display: false }, grid: { color: css("--line") }, ticks: { maxTicksLimit: 4 } },
      },
      plugins: {
        legend: { display: false },
        tooltip: { filter: (item) => Boolean(item.raw.incident), callbacks: {
          title: ([item]) => (item ? failureName(item.raw.incident.failure_type) : ""),
          label: (item) => [`Added ${money(item.raw.incident.cost)}`, `Total ${money(item.raw.y)}`],
        } },
      },
    },
  });
}

/** Mark the section you are looking at in the menu. */
function markSection() {
  const links = [...document.querySelectorAll("nav a")];
  const atEnd = scrollY > 0 && innerHeight + scrollY >= document.documentElement.scrollHeight - 2;
  const passed = links.filter((a) => document.querySelector(a.hash).getBoundingClientRect().top < innerHeight * 0.35);
  const current = atEnd ? links.at(-1) : passed.at(-1) || links[0];
  for (const a of links) a === current ? a.setAttribute("aria-current", "true") : a.removeAttribute("aria-current");
}

// ---------------------------------------------------------------- start

buildTriggers();
addEventListener("scroll", markSection, { passive: true });
$("confirm").addEventListener("close", () => {
  if ($("confirm").returnValue === "delete" && data && blocked("db") === null) trigger("delete", "db");
});
$("chartjs").addEventListener("load", () => { if (data) renderMetrics(); });
setInterval(tick, 1000);
poll();

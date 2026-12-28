/* CaDence: the app's screens. Plain JavaScript, nothing loaded from the internet.
   Everything it shows comes from app/server.py (which only passes requests to app/engine.py). */
"use strict";

// ── small helpers ───────────────────────────────────────────────────────────
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "checked" || k === "disabled" || k === "value" || k === "open" || k === "selected") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(9)) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (id) => document.getElementById(id);
const plural = (n, word, many) => `${n} ${n === 1 ? word : (many || word + "s")}`;

class Problem extends Error {}
async function call(name, body) {
  let r;
  try {
    r = await fetch("/call/" + name, { method: "POST", headers: { "Content-Type": "application/json", "X-CNP": "1" },
      body: JSON.stringify(body || {}) });
  } catch (e) { throw new Problem("The program is not answering. Close CaDence and open it again."); }
  if (!r.ok) throw new Problem("The program is not answering (" + r.status + "). Close CaDence and open it again.");
  const j = await r.json();
  if (!j.ok) throw new Problem(j.problem);
  return j.result;
}
let toastTimer = 0;
function toast(msg, bad) {
  const t = $("toast");
  t.textContent = msg; t.className = "toast" + (bad ? " bad" : ""); t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.classList.add("out"); toastTimer = setTimeout(() => { t.hidden = true; }, 220); }, bad ? 9000 : 3500);
}
const oops = (e) => { console.error(e); toast(e instanceof Problem ? e.message : "Something went wrong: " + e.message, true); };
function tip(text, ev) {
  const t = $("tip");
  if (!text) { t.hidden = true; return; }
  t.textContent = text; t.hidden = false;
  t.style.left = Math.min(ev.clientX + 12, innerWidth - t.offsetWidth - 8) + "px";
  t.style.top = (ev.clientY + 14) + "px";
}
function timeWords(sec) {
  if (sec == null) return "";
  const m = Math.round(sec / 60);
  if (m < 1) return "under a minute";
  if (m < 60) return plural(m, "minute");
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}
// "34.00" -> "34", "-0.00943" -> "-0.01"; anything that is not a plain number stays as it is.
const short = (v) => /^-?\d+\.\d+$/.test(v || "") ? String(+(+v).toFixed(2)) : (v || "");
const lenWords = (s) => s == null ? "?" : s >= 60 ? (s / 60).toFixed(1) + " min" : Math.round(s) + " s";
const dark = () => matchMedia("(prefers-color-scheme: dark)").matches;
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

// The Mac app's own window can show a real folder dialog; a browser asks the server to.
const native = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.cnp;
let pickWaiting = null;
window.cnpPicked = (path) => { if (pickWaiting) { pickWaiting(path || null); pickWaiting = null; } };
// Where the Mac window is not there to bounce its icon (Windows, a browser): the window's
// title says so until the person looks, and a short soft tone plays.
function runEndedNotice() {
  const plain = "CaDence";
  if (!document.hasFocus()) {
    document.title = "\u2713 Finished \u2013 " + plain;
    window.addEventListener("focus", () => { document.title = plain; }, { once: true });
  }
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx(), now = ctx.currentTime;
    [660, 880].forEach((hz, i) => {
      const osc = ctx.createOscillator(), gain = ctx.createGain();
      osc.type = "sine"; osc.frequency.value = hz;
      gain.gain.setValueAtTime(0.0001, now + i * 0.18);
      gain.gain.exponentialRampToValueAtTime(0.12, now + i * 0.18 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + i * 0.18 + 0.4);
      osc.connect(gain).connect(ctx.destination);
      osc.start(now + i * 0.18); osc.stop(now + i * 0.18 + 0.45);
    });
    setTimeout(() => ctx.close(), 1500);
  } catch (e) { /* no sound is fine */ }
}
window.cnpDropped = (path) => { if (path) openFolder(path).catch(oops); };     // a folder dragged onto the window
function pickFolder() {
  if (native) return new Promise((res) => { pickWaiting = res; native.postMessage({ cmd: "pickFolder" }); });
  return call("pick_folder").then((r) => r.path);
}

// ── state ───────────────────────────────────────────────────────────────────
const newPoints = () => [{ path: null, label: "" }, { path: null, label: "" }];
function newCompare() {
  return { info: null, layers: [], layer: 0, active: 0, plate: {}, by: 0, only: null, results: {}, fresh: new Set(),
           others: [], busy: false, edited: false, touched: false, saved: false, adding: false, plateOpen: false, error: null,
           excluded: {}, outReason: "" };
}
const S = {
  page: "home", home: null, folder: null,
  sensor: null, profile: null, opts: { force: false, deleteBin: true, fps: "", skip: "" },
  check: null, checking: false, status: null,
  res: { list: null, rec: null, data: null, fire: null, sel: null, trace: null, colour: "fired", img: "mean",
         small: false, bright: 100, view: { k: 1, x: 0, y: 0 }, busy: false,
         mode: "plate", metric: 3, flash: true, net: { on: false, min: 0.5, pairs: null, counted: 0, exact: true },
         clumps: false, map: null, mapLayer: 0 },
  others: [], queue: [],
  clump: null,                       // how clumped each recording of the open folder is
  hints: null,                       // recordings of the open folder that stand out from the rest
  methods: null,                     // the methods text of the open folder, once asked for
  plan: { info: null, kind: null, source: null, res: null, busy: false, aims: {}, own: { diff: "", sd: "", design: "plates" } },
  cmp: newCompare(),
  pair: { info: null, plates: [], by: null, only: null, busy: false, res: null, points: newPoints(), cby: null, cbusy: false, cres: null },
  suggest: null,
  slides: { source: null, list: null, picks: new Set(), per: 1, clear: false, heading: "", busy: false, res: null },
  chk: { path: null, busy: false, res: null, need: null, um: "", show: true, y: "active", limit: null, movies: null, moviesOf: null, movie: null },
  set: { draft: null, preview: null, busy: false, movies: null, movie: null, area: null },
};
const PAGES = [["home", "Start", ""], ["analyze", "Analyze my movies", "1"], ["results", "Look at the cells", "2"],
               ["compare", "Compare my groups", "3"]];
const TOOLS = [["across", "Compare across plates"], ["change", "Before and after"], ["plan", "How many plates?"],
               ["check", "Check before filming"], ["settings", "Cell settings"]];
const FOOT = [["help", "Help"]];
// The side bar's signs: line drawings, so they stay sharp at any size and take the text's colour.
const ICONS = {
  home: "M4 11.2 12 4.5l8 6.7M6.2 9.6V19h4.3v-5h3v5h4.3V9.6",
  across: "M4 6.5h9.5v9.5H4zM10.5 9.5H20V19h-9.5z",
  change: "M4.5 8.5h14M15 5l3.5 3.5L15 12M19.5 15.5h-14M9 12l-3.5 3.5L9 19",
  plan: "M4 19.5h16M6.5 16v-3.5M11 16V9M15.5 16V5.5",
  check: "M12 4.5a7.5 7.5 0 1 0 0 15 7.5 7.5 0 0 0 0-15ZM8.6 12.2l2.4 2.4 4.6-4.9",
  settings: "M4.5 7.5h7M16 7.5h3.5M4.5 16.5h3.5M12.5 16.5h7M13.8 5.3a2.2 2.2 0 1 0 0 4.4 2.2 2.2 0 0 0 0-4.4ZM10.2 14.3a2.2 2.2 0 1 0 0 4.4 2.2 2.2 0 0 0 0-4.4Z",
  help: "M12 4.5a7.5 7.5 0 1 0 0 15 7.5 7.5 0 0 0 0-15ZM9.7 9.8a2.4 2.4 0 1 1 3.5 2.1c-.8.4-1.2.9-1.2 1.7M12 16.3v.2",
};
function svgEl(tag, attrs, ...kids) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}
const icon = (name) => h("span", { class: "ico" }, svgEl("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svgEl("path", { d: ICONS[name] })));
// A share drawn as a ring, and a 0-to-1 number drawn as a bar. Both only repeat a number that is written next to them.
function ring(pct) {
  const r = 30, around = 2 * Math.PI * r, part = Math.max(0, Math.min(100, pct));
  return svgEl("svg", { viewBox: "0 0 76 76", class: "ring", "aria-hidden": "true" },
    svgEl("circle", { cx: 38, cy: 38, r, class: "track" }),
    part > 0 ? svgEl("circle", { cx: 38, cy: 38, r, class: "fill", "stroke-dasharray": `${around * part / 100} ${around}`, transform: "rotate(-90 38 38)" }) : "");
}
function gauge(v, low, high) {
  return h("div", { class: "gaugewrap", "aria-hidden": "true" },
    h("div", { class: "gauge" }, h("i", { style: { width: Math.max(0, Math.min(1, v)) * 100 + "%" } })),
    h("div", { class: "gauge-ends" }, h("span", {}, low), h("span", {}, high)));
}
// The grey outline of what is about to appear, with the words that say what the program is doing.
function skel(kind, words) {
  const bar = (w, tall) => h("i", { class: "sk", style: { width: w, height: (tall || 11) + "px" } });
  const lines = (n) => Array.from({ length: n }, (_, i) => bar(["92%", "76%", "85%", "58%", "81%"][i % 5]));
  const card = (n) => h("div", { class: "card skcard" }, bar("32%", 16), lines(n));
  const shape = kind === "split" ? h("div", { class: "split" },
        h("div", { class: "reclist skcard" }, Array.from({ length: 6 }, () => h("div", { class: "skrow" }, bar("38%", 13), bar("82%", 9)))),
        h("div", {}, card(3), card(5)))
    : kind === "panel" ? [h("div", { class: "skcard skshot" }, bar("100%", 260)), card(4)]
    : kind === "lines" ? h("div", { class: "skcard" }, lines(3))
    : [card(3), card(4)];
  return h("div", { class: "skel", role: "status", "aria-busy": "true" },
    h("p", { class: "skwords muted" }, h("span", { class: "spin" }), words), shape);
}
function navButton(id, label, num, extra) {
  // In a narrow window only the sign shows, so the name is also the button's tooltip.
  return h("button", { class: "navbtn" + (S.page === id ? " on" : ""), title: label, "aria-current": S.page === id ? "page" : null, onclick: () => go(id) },
    num ? h("span", { class: "num", "aria-hidden": "true" }, num) : icon(id), h("span", { class: "lbl" }, label), extra);
}

// ── movement ────────────────────────────────────────────────────────────────
// Every redraw builds the page anew, so movement cannot live in the page's own elements.
// `born` remembers when each part first appeared: a redraw in the middle of an entrance
// carries the entrance on where it was instead of starting it again or cutting it off.
const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const born = new Map(), IN_MS = 340, IN_STEP = 45, OUT_MS = 110;
let leaving = 0;
function go(page) {
  S.page = page; tip(null);
  const arrive = () => {
    leaving = 0; born.clear();
    $("page").classList.remove("leaving");
    render();
    $("page").parentElement.scrollTop = 0;
    if (page === "results") loadResults().catch(oops);
    if (page === "compare") loadCompare().catch(oops);
    if (page === "settings") loadSettings().catch(oops);
    if (page === "check") loadCheck().catch(oops);
    if (page === "plan") loadPlan();
    if (page === "across" || page === "change") { S.slides = newSlides(); loadPaired(); }
    if (page === "compare") S.slides = newSlides();
    if (page === "home") call("home").then((r) => { S.home = r; S.queue = r.queue || []; if (S.page === "home") render(); }).catch(oops);
    if (page === "analyze") refreshBusy();
  };
  clearTimeout(leaving); leaving = 0;
  if (calm() || !$("page").children.length) { arrive(); return; }
  renderChrome();                                   // the side bar answers at once
  $("page").classList.add("leaving");               // the old page fades out, then the new one comes
  leaving = setTimeout(arrive, OUT_MS);
}
function entrances(page) {
  const now = performance.now(), seen = new Set(), count = {};
  let fresh = 0;
  for (const el of [...page.children, ...page.querySelectorAll("[data-part]")]) {
    const kind = el.dataset.part || el.tagName + "." + el.className;
    count[kind] = (count[kind] || 0) + 1;
    const key = kind + "#" + count[kind];
    seen.add(key);
    if (!born.has(key)) born.set(key, { t: now, i: Math.min(fresh++, 7) });
    const b = born.get(key), age = now - b.t - b.i * IN_STEP;
    if (!calm() && age < IN_MS && !el.parentElement.closest(".in")) { el.classList.add("in"); el.style.animationDelay = -age + "ms"; }
  }
  for (const key of [...born.keys()]) if (!seen.has(key)) born.delete(key);
}
// The side bar's highlight is one piece that slides from the old page to the new one.
function placePill(jump) {
  const pill = $("navpill"), on = document.querySelector(".side .navbtn.on");
  if (!on) { pill.hidden = true; return; }
  const still = jump || pill.hidden || calm();
  if (still) pill.style.transition = "none";
  pill.hidden = false;
  pill.style.transform = `translateY(${on.offsetTop}px)`;
  pill.style.height = on.offsetHeight + "px";
  if (still) { void pill.offsetHeight; pill.style.transition = ""; }
}
window.addEventListener("resize", () => placePill(true));

function render() { renderChrome(); renderPage(); }
function renderChrome() {
  const running = S.status && S.status.state === "running";
  $("nav").replaceChildren(...PAGES.map(([id, label, num]) => navButton(id, label, num,
      id === "analyze" && running ? h("span", { class: "dot", title: "An analysis is running" }) : null)),
    h("div", { class: "navlabel" }, "Tools"),
    ...TOOLS.map(([id, label]) => navButton(id, label)));
  $("navfoot").replaceChildren(...FOOT.map(([id, label]) => navButton(id, label)));
  placePill();
  const f = S.folder;
  $("top").replaceChildren(...(f ? [
    h("div", { class: "where grow" }, h("div", { class: "fname" }, f.name), h("div", { class: "fpath" }, "\u200e" + f.path)),
    h("button", { class: "btn", onclick: () => call("open", { path: f.path }).catch(oops) }, "Show folder"),
    h("button", { class: "btn", onclick: chooseFolder }, "Open another folder…"),
  ] : [h("div", { class: "grow muted" }, "No folder open yet"),
       h("button", { class: "btn primary", onclick: chooseFolder }, "Choose my movie folder…")]));
}
function renderPage() {
  const page = $("page");
  if (leaving) return;                               // the old page is on its way out; the new one is drawn when it has gone
  page.className = "page" + (S.page === "results" ? " wide" : "");
  const draw = { home: homePage, analyze: analyzePage, results: resultsPage, compare: comparePage,
                 settings: settingsPage, help: helpPage, check: checkPage, across: acrossPage, change: changePage, plan: planPage }[S.page];
  page.replaceChildren(...[draw()].flat(9).filter((x) => x != null && x !== false));   // an empty slot must not show as the word "null"
  entrances(page);
  if (S.page === "results") afterResultsRender();
  if (S.page === "check") drawCheckPlot();
}

function needFolder(what) {
  return h("div", { class: "card empty" },
    h("h2", {}, "Open a folder first"), h("p", {}, what),
    h("div", { class: "row", style: { justifyContent: "center" } },
      h("button", { class: "btn primary", onclick: chooseFolder }, "Choose my movie folder…"),
      h("button", { class: "btn", onclick: useExample }, "Use the example movies")));
}

// ── opening a folder ────────────────────────────────────────────────────────
async function chooseFolder() {
  try {
    const path = await pickFolder();
    if (path) await openFolder(path);
  } catch (e) { oops(e); }
}
async function openFolder(path, page) {
  const info = await call("folder", { folder: path });
  S.folder = info; S.sensor = info.sensor; S.profile = info.profile;
  S.check = null; S.status = info.run;
  S.opts = { force: false, deleteBin: true, fps: "", skip: info.skip_start && !info.trimmed ? String(info.skip_start) : "" };
  S.suggest = null;
  movieStop();
  S.res = { ...S.res, list: null, rec: null, data: null, fire: null, sel: null, trace: null, view: { k: 1, x: 0, y: 0 },
            mode: "plate", net: { ...S.res.net, on: false, pairs: null } };
  clearTimeout(mapTimer); mapTimer = 0;
  S.res.map = null; S.clump = null; S.hints = null; S.methods = null;
  S.cmp = newCompare();
  go(page || "analyze");
  refreshStatus();
  maybeCheck();
}
async function useExample() {
  try {
    toast("Making six small pretend movies…");
    const info = await call("example");
    await openFolder(info.path);
  } catch (e) { oops(e); }
}
async function refreshFolder() {
  if (!S.folder) return;
  const info = await call("folder", { folder: S.folder.path });
  S.folder = { ...info };
}

// ── Start page ──────────────────────────────────────────────────────────────
function homePage() {
  const recent = (S.home && S.home.recent) || [];
  return [
    h("h1", {}, "Turn calcium movies into numbers"),
    h("p", { class: "sub" }, "Find the cells in each movie, see how often they fire and how much they fire together, then compare your groups."),
    h("div", { class: "hero" },
      h("div", { class: "card" },
        h("h2", {}, "Start with your own movies"),
        h("p", {}, "Choose the folder that holds the .tif files from the microscope, for example one plate. Nothing in it is changed; results go in a new folder called RESULTS inside it."),
        h("button", { class: "btn primary big", onclick: chooseFolder }, "Choose my movie folder…")),
      h("div", { class: "card" },
        h("h2", {}, "First time here?"),
        h("p", {}, "Try everything on six tiny pretend movies with a known answer. The program makes them on this computer in a few seconds."),
        h("button", { class: "btn big", onclick: useExample }, "Use the example movies"))),
    recent.length ? h("div", { class: "card", style: { marginTop: "14px" } },
      h("h2", {}, "Folders you opened before"),
      h("div", { class: "recent" }, recent.map((r) =>
        h("button", { onclick: () => openFolder(r.path).catch(oops) },
          h("div", { class: "grow" }, h("b", {}, r.name), h("div", { class: "faint" }, r.where)),
          r.running ? h("span", { class: "chip run" }, "analyzing now") :
          r.analyzed ? h("span", { class: "chip good" }, plural(r.analyzed, "movie") + " analyzed") : h("span", { class: "chip" }, "not analyzed yet"))))) : null,
    S.queue.length ? h("div", { class: "card", style: { marginTop: "14px" } }, queueCard()) : null,
    h("div", { class: "steps3" },
      [["1", "Analyze my movies", "Pick the sensor you used and press Start. The program finds the cells and measures their activity. A 3-minute movie takes about " + (S.home && S.home.platform !== "mac" ? "45 minutes on a Windows PC." : "5 to 6 minutes on a Mac.")],
       ["2", "Look at the cells", "See every cell outlined on your movie. Click a cell to see its trace and the moments it fired."],
       ["3", "Compare my groups", "Colour the wells of your plate by group, for example control and mutant, and get graphs and an Excel file."]].map(([n, t, d]) =>
        h("div", { class: "card" }, h("h3", {}, h("span", { class: "stepn" }, n), t), h("p", { class: "muted", style: { margin: "8px 0 0" } }, d)))),
  ];
}

// ── Analyze ─────────────────────────────────────────────────────────────────
async function suggestSkip() {
  const G = S.suggest = { busy: true, res: null, error: null }, path = S.folder.path;
  render();
  try { G.res = await call("suggest_skip", { folder: path }); } catch (e) { G.error = e.message; }
  G.busy = false;
  if (S.suggest === G) render();
}
function skipStart() { return S.folder && !S.folder.trimmed ? (parseFloat(S.opts.skip) || null) : null; }
let checkTimer = 0, checkSeq = 0;
function maybeCheck() {
  clearTimeout(checkTimer);
  if (!S.folder || !S.sensor || !S.profile || (S.status && S.status.state === "running")) return;
  S.checking = true; S.check = null; render();
  const seq = ++checkSeq;
  checkTimer = setTimeout(async () => {
    try {
      const r = await call("check", { folder: S.folder.path, sensor: S.sensor, profile: S.profile,
        force: S.opts.force, fps: parseFloat(S.opts.fps) || null, skip_start: skipStart() });
      if (seq !== checkSeq) return;
      S.check = r;
    } catch (e) { if (seq === checkSeq) S.check = { ok: false, problem: e.message, rows: [], details: "", warnings: [] }; }
    if (seq === checkSeq) { S.checking = false; if (S.page === "analyze") render(); }
  }, 250);
}

let pollTimer = 0;
function refreshStatus() {
  clearTimeout(pollTimer);
  if (!S.folder) return;
  const path = S.folder.path;
  call("status", { folder: path }).then(async (st) => {
    if (!S.folder || S.folder.path !== path) return;
    const was = S.status && S.status.state;
    S.status = st;
    if (was === "running" && st.state !== "running") {
      await refreshFolder(); S.res.list = null; S.cmp.info = null; S.clump = null; S.hints = null; S.methods = null; S.res.map = null;
      toast(st.outcome === "all" ? "The analysis is finished." : "The analysis has ended.");
      if (native) native.postMessage({ cmd: "runEnded", name: S.folder.name, ok: st.outcome === "all" });
      else runEndedNotice();
      maybeCheck(); refreshBusy();
    }
    if (S.page === "analyze") {
      const open = document.querySelector("#rundetails");
      const wasOpen = open && open.open, top = $("page").parentElement.scrollTop;
      render();
      const now = document.querySelector("#rundetails");
      if (now && wasOpen) now.open = true;
      $("page").parentElement.scrollTop = top;
    } else renderChrome();
    if (st.state === "running") pollTimer = setTimeout(refreshStatus, 2000);
    else if (S.others.length || S.queue.length) pollTimer = setTimeout(() => { refreshBusy(); refreshStatus(); }, 6000);
  }).catch(() => { pollTimer = setTimeout(refreshStatus, 4000); });
}
// Which other folders are being analyzed, and which are waiting their turn.
async function refreshBusy() {
  try {
    const [runs, queue] = await Promise.all([call("active_runs"), call("queue")]);
    const others = runs.filter((r) => !S.folder || r.path !== S.folder.path);
    const before = JSON.stringify([S.others, S.queue]);
    S.others = others; S.queue = queue;
    if (before !== JSON.stringify([others, queue])) {
      if (S.page === "analyze" || S.page === "home") render();
      if (S.folder && (!S.status || S.status.state !== "running")) { clearTimeout(pollTimer); pollTimer = setTimeout(refreshStatus, 3000); }
    }
  } catch (e) { /* the next poll tries again */ }
}
async function queueAdd() {
  try {
    S.queue = await call("queue_add", { folder: S.folder.path, sensor: S.sensor, profile: S.profile,
      force: S.opts.force, delete_bin: S.opts.deleteBin, fps: parseFloat(S.opts.fps) || null, skip_start: skipStart() });
    toast("Added to the waiting list."); render(); refreshStatus();
  } catch (e) { oops(e); }
}
async function queueRemove(path) {
  try { S.queue = await call("queue_remove", { folder: path }); render(); } catch (e) { oops(e); }
}
function queueCard() {
  return [h("h2", {}, "Waiting list"),
    h("p", { class: "muted" }, "These folders are analyzed one after another, by themselves, even when this window is closed."),
    h("div", { class: "qlist" }, S.queue.map((q, i) =>
      h("div", { class: "qrow" }, h("div", { class: "grow" }, h("b", {}, `${i + 1}. ${q.name}`),
        h("div", { class: "faint" }, [q.sensor, q.profile].filter(Boolean).join(" · "))),
        h("button", { class: "btn", onclick: () => queueRemove(q.path) }, "Take off the list"))))];
}

async function startRun() {
  try {
    S.status = await call("start", { folder: S.folder.path, sensor: S.sensor, profile: S.profile,
      force: S.opts.force, delete_bin: S.opts.deleteBin, fps: parseFloat(S.opts.fps) || null, skip_start: skipStart() });
    render(); refreshStatus();
  } catch (e) { oops(e); }
}
async function stopRun() {
  if (!confirm("Stop the analysis?\n\nMovies that are already finished are kept. Starting again later continues where it left off.")) return;
  try { S.status = await call("stop", { folder: S.folder.path }); await refreshFolder(); render(); maybeCheck(); } catch (e) { oops(e); }
}

const STEP_WORDS = { waiting: ["waiting", ""], cells: ["finding cells…", "run"], done1: ["cells found", ""],
  measuring: ["measuring…", "run"], done: ["done", "good"], failed: ["did not work", "bad"], stopped: ["stopped", "warn"] };

function movieGrid(movies) {
  return h("div", { class: "movies" }, movies.map((m) => {
    const [words, kind] = STEP_WORDS[m.state] || [m.state, ""];
    return h("div", { title: m.note || "" }, h("span", {}, m.id), h("span", { class: "chip " + kind }, words));
  }));
}

function analyzePage() {
  const f = S.folder, st = S.status || { state: "none" };
  if (!f) return needFolder("Choose the folder with your movies, or try the example movies.");
  const out = [h("h1", {}, "Analyze my movies"),
    h("p", { class: "sub" }, `${plural(f.movies, "movie")} in this folder` +
      (f.analyzed ? ` · ${f.analyzed} already analyzed` : "") + ".")];
  if (f.trimmed != null) return [h("h1", {}, "Analyze my movies"),
    h("p", { class: "sub" }, `${plural(f.analyzed, "movie")} measured without ${plural(f.trimmed, "second")} at the start.`),
    h("div", { class: "card" },
      h("p", {}, h("b", {}, `These are movies with their first ${f.trimmed} seconds left out. `),
        "The cells and the picture are those of the whole movies; firing, togetherness and bursts are measured without the start."),
      h("p", { class: "muted" }, "There is nothing to analyze here. To leave out a different number of seconds, or to analyze new movies, open the folder these came from."),
      h("div", { class: "row", style: { marginTop: "12px" } },
        h("button", { class: "btn primary", onclick: () => go("results") }, "Look at the cells"),
        h("button", { class: "btn", onclick: () => go("compare") }, "Compare my groups"),
        h("button", { class: "btn", onclick: () => openFolder(f.whole).catch(oops) }, "Open the folder they came from")))];
  if (f.example) out.push(h("div", { class: "note" }, h("b", {}, "These are pretend movies with a known answer. "),
    "In row B the cells flash together; in row C each cell flashes on its own. Leave the choices as they are, press Start, then compare row B with row C."));

  if (st.state === "running") {
    const pct = Math.max(2, Math.round((st.fraction || 0) * 100));
    out.push(h("div", { class: "card" },
      h("div", { class: "row" },
        h("div", { class: "grow" }, h("h2", {}, h("span", { class: "spin" }), st.words || "Working…"),
          h("div", { class: "muted" }, `Started ${st.started || ""}` + (st.elapsed != null ? ` · running for ${timeWords(st.elapsed)}` : "") +
            (st.left != null ? ` · roughly ${timeWords(st.left)} left (done around ${new Date(Date.now() + st.left * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })})` : ""))),
        h("button", { class: "btn danger", onclick: stopRun }, "Stop")),
      h("div", { class: "bar" }, h("i", { style: { width: pct + "%" } })),
      h("div", { class: "faint" }, "You can close this window: the analysis keeps going, and the progress is here when you open the app again. " +
        (S.home && S.home.platform === "mac" ? "The Mac is kept awake until it is done; keep it plugged in and keep a laptop's lid open."
          : S.home && S.home.platform === "windows" ? "The PC is kept awake until it is done; keep it plugged in and keep a laptop's lid open."
          : "Keep the computer on and plugged in, and keep a laptop's lid open.")),
      st.movies && st.movies.length ? movieGrid(st.movies) : null,
      h("details", { id: "rundetails", style: { marginTop: "12px" } }, h("summary", {}, "What the program is printing"),
        h("pre", { class: "log selectable" }, st.details || ""))));
    if (S.queue.length) out.push(h("div", { class: "card" }, queueCard()));
    return out;
  }

  if (st.state === "ended") {
    const lookBtn = st.results_folder
      ? h("button", { class: "btn primary", onclick: () => openFolder(st.results_folder, "results").catch(oops) }, "Look at the cells")
      : h("button", { class: "btn primary", onclick: () => go("results") }, "Look at the cells");
    if (st.results_folder && st.outcome !== "stopped" && st.outcome !== "broke") out.push(h("div", { class: "note" },
      h("b", {}, `The first ${st.skip_start} seconds of every movie were left out. `),
      `Those results are in a folder of their own inside this one, called "${st.results_name}". It opens like any other folder, and results of the whole movies are not replaced.`));
    if (st.outcome === "all") out.push(h("div", { class: "note good row" },
      h("div", { class: "grow" }, h("b", {}, "Finished. "), st.total === 1 ? "The movie was analyzed." : `All ${st.total} movies were analyzed.`), lookBtn));
    else if (st.outcome === "some") out.push(h("div", { class: "note warn" },
      h("div", { class: "row" }, h("div", { class: "grow" }, h("b", {}, `Finished, but only ${st.ok} of ${st.total} movies worked. `),
        "Often the ones that fail are views with no cells in them."), st.ok ? lookBtn : null),
      st.movies ? movieGrid(st.movies) : null,
      h("details", {}, h("summary", {}, "Details of the run"), h("pre", { class: "log selectable" }, st.details || ""))));
    else out.push(h("div", { class: "note " + (st.outcome === "stopped" ? "warn" : "bad") },
      h("b", {}, st.outcome === "stopped" ? "You stopped the last analysis. " : "The last analysis stopped before the end. "),
      "Press Start to continue where it left off.",
      st.outcome === "stopped" ? null : h("details", {}, h("summary", {}, "Its last lines"), h("pre", { class: "log selectable" }, st.details || ""))));
  }

  if (st.state === "none" && f.analyzed) out.push(h("div", { class: "note good row" },
    h("div", { class: "grow" }, h("b", {}, f.analyzed >= f.movies ? "This folder is already analyzed. " : `${plural(f.analyzed, "movie")} of this folder ${f.analyzed === 1 ? "is" : "are"} already analyzed. `)),
    h("button", { class: "btn primary", onclick: () => go("results") }, "Look at the cells")));
  const waiting = S.queue.findIndex((q) => q.path === f.path);
  if (waiting >= 0) out.push(h("div", { class: "note row" },
    h("div", { class: "grow" }, h("b", {}, `This folder is on the waiting list (number ${waiting + 1}). `),
      "It starts by itself when the analysis that is running now has ended."),
    h("button", { class: "btn", onclick: () => queueRemove(f.path) }, "Take it off the list")));
  const sensors = (S.home && S.home.sensors) || [];
  out.push(h("div", { class: "card" },
    h("h2", {}, h("span", { class: "stepn" }, "1"), "Which calcium sensor did you use?"),
    h("p", { class: "muted" }, "It matters: each sensor is read in its own way."),
    h("div", { class: "choices" }, sensors.map((s) =>
      h("button", { class: "choice" + (S.sensor === s.key ? " on" : ""), "aria-pressed": String(S.sensor === s.key), title: s.note,
        onclick: () => { S.sensor = s.key; maybeCheck(); } }, h("b", {}, s.name), h("span", {}, s.kind))))));

  const profs = (S.home && S.home.profiles) || [];
  const prof = profs.find((p) => p.name === S.profile);
  out.push(h("div", { class: "card" },
    h("h2", {}, h("span", { class: "stepn" }, "2"), "Which objective did you film with?"),
    h("p", { class: "muted" }, "This sets how big a cell looks. Use the same choice for a whole experiment, and never compare 10X with 20X."),
    h("div", { class: "row" },
      h("select", { onchange: (e) => { S.profile = e.target.value; maybeCheck(); } },
        profs.map((p) => h("option", { value: p.name, selected: p.name === S.profile }, p.name + (p.builtin ? "" : "  (yours)")))),
      h("button", { class: "btn link", onclick: () => go("settings") }, "My cells or microscope are different…")),
    prof ? h("div", { class: "faint", style: { marginTop: "8px" } }, prof.notes || prof.words) : null,
    h("details", { style: { marginTop: "12px" }, open: !!S.moreOpen, ontoggle: (e) => { S.moreOpen = e.target.open; } }, h("summary", {}, "More options (most people can skip this)"),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: S.opts.deleteBin, onchange: (e) => { S.opts.deleteBin = e.target.checked; } }),
        h("span", {}, "Delete the large temporary file after each movie ", h("span", { class: "faint" }, "(0.6 to 2 GB each; only needed to redo cell finding inside the Suite2p program)"))),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: S.opts.force, onchange: (e) => { S.opts.force = e.target.checked; maybeCheck(); } }),
        h("span", {}, "Analyze movies again that were already analyzed")),
      h("label", { class: "field" }, "Frames per second",
        h("span", { class: "hint" }, "Only if the check below says it cannot tell how fast the movies were filmed. Leave empty otherwise."),
        h("input", { type: "number", min: "0", step: "any", value: S.opts.fps, style: { width: "120px" },
          onchange: (e) => { S.opts.fps = e.target.value; maybeCheck(); } })),
      f.trimmed != null ? null : h("label", { class: "field" }, "Leave out the first seconds of every movie",
        h("span", { class: "hint" }, "For movies whose picture fades fast right after the light comes on. That fade looks like every cell firing at 0 seconds. 20 to 30 seconds is usual; leave empty to use the whole movie. The results go into a folder of their own, so nothing is replaced."),
        h("div", { class: "row" }, h("input", { type: "number", min: "0", max: "600", step: "1", value: S.opts.skip, placeholder: "0", style: { width: "120px" },
          onchange: (e) => { S.opts.skip = e.target.value; maybeCheck(); } }), h("span", { class: "muted" }, "seconds"),
          h("button", { class: "btn small", disabled: S.suggest && S.suggest.busy, onclick: (e) => { e.preventDefault(); suggestSkip(); },
            title: "Looks at when the cells fired in the results you already have" }, S.suggest && S.suggest.busy ? [h("span", { class: "spin" }), "Looking…"] : "Suggest a number")),
        S.suggest && (S.suggest.res || S.suggest.error) ? h("div", { class: "note" + (S.suggest.error ? " warn" : ""), style: { margin: "10px 0 0" } },
          S.suggest.error || S.suggest.res.words,
          S.suggest.res && S.suggest.res.seconds && String(S.suggest.res.seconds) !== S.opts.skip ? h("div", { style: { marginTop: "8px" } },
            h("button", { class: "btn small primary", onclick: (e) => { e.preventDefault(); S.opts.skip = String(S.suggest.res.seconds); render(); maybeCheck(); } }, `Use ${S.suggest.res.seconds} seconds`)) : null) : null))));

  const c = S.check;
  const card = h("div", { class: "card" }, h("h2", {}, h("span", { class: "stepn" }, "3"), "Check, then start"));
  if (!S.sensor) card.append(h("p", { class: "muted" }, "Choose the sensor above to go on."));
  else if (S.checking || !c) card.append(h("p", { class: "muted" }, h("span", { class: "spin" }), "Reading your movies… (nothing is changed)"));
  else if (!c.ok) card.append(h("div", { class: "note bad" }, c.problem),
    c.details ? h("details", { open: true }, h("summary", {}, "Details"), h("pre", { class: "log selectable" }, c.details)) : null,
    h("button", { class: "btn", onclick: maybeCheck }, "Check again"));
  else {
    const words = { run: "will be analyzed", skip: "already done", redo: "will be analyzed again (new cell settings)",
      trim: `cells already found; will be measured without the first ${c.skip_start} s` };
    if (c.skip_start) card.append(h("div", { class: "note" }, h("b", {}, `The first ${c.skip_start} seconds of every movie will be left out. `),
      "Cells are still found on the whole movie. The results go into a folder of their own inside this one."));
    for (const w of c.warnings) card.append(h("div", { class: "note warn" }, w));
    if (c.rows.length) card.append(h("table", { class: "t", style: { marginBottom: "14px" } },
      h("tr", {}, ["Movie", "Length", "Filmed at", "What will happen"].map((t) => h("th", {}, t))),
      c.rows.map((r) => h("tr", {}, h("td", {}, r.id), h("td", { class: "num" }, lenWords(r.sec)),
        h("td", { class: "num" }, r.fps == null ? "unknown" : (+r.fps.toPrecision(3)) + " frames per second"),
        h("td", {}, r.todo === "skip" ? h("span", { class: "chip good" }, words.skip) : words[r.todo])))));
    if (c.todo === 0 && c.rows.length) card.append(h("div", { class: "row" },
      h("div", { class: "grow" }, h("b", {}, c.skip_start ? `Every movie is already measured without its first ${c.skip_start} seconds.` : "Every movie in this folder is already analyzed.")),
      h("button", { class: "btn primary big", onclick: () => (c.results_folder ? openFolder(c.results_folder, "results").catch(oops) : go("results")) }, "Look at the cells")));
    else if (waiting >= 0) card.append(h("p", { class: "muted" }, "On the waiting list. Nothing more to do here."));
    else if (S.others.length) card.append(
      h("div", { class: "note" }, h("b", {}, `Another folder is being analyzed right now (${S.others.map((o) => o.name).join(", ")}). `),
        "Put this one on the waiting list and it starts by itself when that is done. Two at once make each other much slower."),
      h("div", { class: "row" },
        h("button", { class: "btn primary big", onclick: queueAdd }, "Add to the waiting list"),
        h("button", { class: "btn link", onclick: startRun }, "Start now anyway"),
        h("div", { class: "grow muted" }, c.time ? `Expect ${c.time} once it starts.` : "")));
    else card.append(h("div", { class: "row" },
      h("button", { class: "btn primary big", onclick: startRun }, c.rows.length ? `Start analyzing ${plural(c.todo, "movie")}` : "Start the analysis"),
      h("div", { class: "grow muted" }, c.time ? `Expect ${c.time}. ` : "", "It runs in the background; keep the computer on and plugged in.")));
  }
  out.push(card);
  return out;
}

// ── Look at the cells ───────────────────────────────────────────────────────
async function loadResults() {
  if (!S.folder) return;
  const R = S.res;
  if (!R.list) {
    R.list = (await call("recordings", { folder: S.folder.path })).recordings;
    if (!R.rec || !R.list.some((r) => r.id === R.rec)) {
      const first = R.list.find((r) => r.analyzed) || R.list[0];
      R.rec = first ? first.id : null; R.data = null;
    }
    if (R.list.length < 2) R.mode = "one";
    if (S.page === "results") render();
  }
  if (!R.map) call("compare_info", { folder: S.folder.path }).then((info) => { R.map = info; if (S.page === "results" && R.mode === "plate") render(); }).catch(() => {});
  loadClumping(); loadHints();
  if (R.rec && !R.data && R.mode === "one") await loadRecording(R.rec);
}
// Recordings that stand out from the rest of their plate (hazy, few cells, small flashes, a fading start).
// Read once per folder from numbers the analysis already wrote; a hint to look, never a verdict.
async function loadHints() {
  if (!S.folder) return;
  const path = S.folder.path;
  if (S.hints && S.hints.of === path) return;
  const mine = S.hints = { of: path, data: null };
  try { mine.data = await call("suspects", { folder: path }); } catch (e) { return; }
  if (S.hints !== mine) return;
  if (S.page === "compare" || (S.page === "results" && (S.res.mode === "plate" || M.state === "off"))) render();
}
const hintsOf = (id) => (S.hints && S.hints.data && S.hints.data.recordings[id]) || [];
const cautionsOf = (r) => r ? [...(r.warnings || []), ...hintsOf(r.id).map((x) => x.words)] : [];
// How clumped each recording is. Measured once per folder (a second or so per recording), then kept.
async function loadClumping() {
  if (!S.folder || !S.res.list || !S.res.list.length) return;
  const path = S.folder.path;
  if (S.clump && S.clump.of === path) return;
  const mine = S.clump = { of: path, data: null, busy: true, error: null };
  try { mine.data = await call("clumping", { folder: path }); } catch (e) { mine.error = e.message; }
  mine.busy = false;
  if (S.clump !== mine || S.page !== "results") return;
  if (S.res.mode === "plate") render(); else drawClumpBits();
}
const clumpOf = (id) => (S.clump && S.clump.data && S.clump.data.recordings[id]) || null;
const clumpImg = new Image();
let clumpKey = "";
function loadClumpMask() {
  const c = clumpOf(S.res.rec);
  if (!c || !c.mask) return;
  const key = `${S.folder.path}|${S.res.rec}|`;
  if (clumpKey === key) return;
  clumpKey = key;
  clumpImg.onload = () => { if (clumpKey === key) drawStage(); };
  clumpImg.src = "/picture?file=" + encodeURIComponent(c.mask) + "&t=" + encodeURIComponent(S.clump.data.made || "");
}
// The clumping tile and the "mark the clumps" box of one recording (filled in when the numbers arrive).
function drawClumpBits() {
  const tile = $("clumptile"), box = $("clumpcheck"), c = clumpOf(S.res.rec);
  if (tile) {
    const busy = S.clump && S.clump.busy;
    tile.replaceChildren(h("b", {}, busy ? h("span", { class: "spin" }) : c && c.used && c.clumped != null ? Math.round(c.clumped) + "%" : "–"), h("span", {}, "Cells in clumps"));
    tile.title = busy ? "Measuring how clumped the cells are…"
      : c && c.used ? `${plural(c.clumps, "clump")} in this picture; ${c.cells_in == null ? "–" : Math.round(c.cells_in) + "%"} of the cells that were analyzed sit in one.\nA clump is a patch of at least 1500 µm² (about 6 to 10 cells) where the cells are packed tight. A bright well edge or a smear can count as one: tick "mark the clumps" to see what was counted.`
      : c && c.why ? "Not measured: " + c.why : (S.clump && S.clump.error) || "Not measured for this recording.";
    if (S.folder.example && c && c.used) tile.title = "The pretend movies draw 25 cells close together in a small picture, so nearly everything counts as one clump. Real wells give a wider range.\n\n" + tile.title;
  }
  if (box) box.style.display = c && c.mask ? "" : "none";
  if (S.res.clumps) { loadClumpMask(); drawStage(); drawLegend(); }
}
async function loadRecording(id) {
  const R = S.res, folder = S.folder.path;
  movieStop();
  R.mode = "one"; R.net.pairs = null;
  R.rec = id; R.data = null; R.fire = null; R.sel = null; R.trace = null; R.view = { k: 1, x: 0, y: 0 }; R.busy = true;
  if (S.page === "results") render();
  try {
    const data = await call("cells", { folder, rec: id });
    if (R.rec !== id) return;
    R.data = data; prepareCells(data);
    if (S.page === "results") render();
    if (data.analyzed) {
      const fire = await call("firings", { folder, rec: id });
      if (R.rec !== id) return;
      R.fire = fire; fire.byRoi = new Map(fire.cells.map((c) => [c.roi, c.times]));
      fire.order = fire.cells.slice().sort((a, b) => b.times.length - a.times.length || a.roi - b.roi).map((c) => c.roi);
      const busiest = data.cells.filter((c) => c.cell && c.firings).sort((a, b) => b.firings - a.firings)[0];
      R.busy = false;
      if (S.page === "results") render();
      if (R.net.on) toggleNet(true);
      if (busiest) selectCell(busiest.roi);
    } else { R.busy = false; if (S.page === "results") render(); }
  } catch (e) { R.busy = false; if (S.page === "results") render(); oops(e); }
}
function prepareCells(data) {
  for (const c of data.cells) {
    const p = new Path2D(), e = c.edges;
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (let i = 0; i < e.length; i += 4) {
      p.moveTo(e[i], e[i + 1]); p.lineTo(e[i + 2], e[i + 3]);
      x0 = Math.min(x0, e[i], e[i + 2]); x1 = Math.max(x1, e[i], e[i + 2]);
      y0 = Math.min(y0, e[i + 1], e[i + 3]); y1 = Math.max(y1, e[i + 1], e[i + 3]);
    }
    c.path = p; c.box = [x0, y0, x1, y1];
  }
  data.byRoi = new Map(data.cells.map((c) => [c.roi, c]));
  const rates = data.cells.filter((c) => c.cell && c.firings).map((c) => c.per_min);
  data.maxRate = rates.length ? Math.max(...rates) : 1;
}
async function selectCell(roi) {
  const R = S.res;
  R.sel = roi; R.trace = null;
  drawStage(); drawCellPanel(); drawRaster();
  const c = R.data && R.data.byRoi.get(roi);
  if (!c || !c.cell || !R.data.analyzed) return;
  try {
    const t = await call("trace", { folder: S.folder.path, rec: R.rec, roi });
    if (R.sel !== roi) return;
    R.trace = t; drawCellPanel();
  } catch (e) { oops(e); }
}

const RAMP = [[68, 1, 84], [59, 82, 139], [33, 145, 140], [94, 201, 98], [253, 231, 37]];
function ramp(t) {
  t = Math.max(0, Math.min(1, t)) * (RAMP.length - 1);
  const i = Math.min(RAMP.length - 2, Math.floor(t)), f = t - i;
  const c = RAMP[i].map((v, k) => Math.round(v + (RAMP[i + 1][k] - v) * f));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}
const FIRED = "#35e0b4", QUIET = "rgba(225,232,242,.75)", SMALL = "rgba(110,165,255,.9)", PICK = "#ffd60a";
function cellColour(c) {
  const R = S.res;
  if (!c.cell) return SMALL;
  if (!R.data.analyzed) return FIRED;
  if (!c.firings) return QUIET;
  if (R.colour === "rate") return ramp(c.per_min / R.data.maxRate);
  if (R.colour === "together") return c.together == null ? QUIET : ramp(c.together);
  return FIRED;
}

// One recording's numbers as tiles of different sizes: the share of cells that fired and how
// much they fired together get the room, because those are the two a person looks at first.
function bento(rec) {
  const plain = (t) => h("div", { class: "tile" }, h("b", {}, short(t.value) || "–"), h("span", {}, t.label));
  const clump = h("div", { class: "tile", id: "clumptile" });
  if (rec.tiles.length !== 5) return h("div", { class: "tiles" }, rec.tiles.map(plain), clump);
  const [cells, fired, rate, sync, bursts] = rec.tiles;
  const share = parseFloat(fired.value), together = parseFloat(sync.value);
  return h("div", { class: "bento" },
    h("div", { class: "tile feature" }, isFinite(share) ? ring(share) : null,
      h("div", {}, h("b", {}, short(fired.value) || "–"), h("span", {}, fired.label))),
    h("div", { class: "tile wide" }, h("div", {}, h("b", {}, short(sync.value) || "–"), h("span", {}, sync.label)),
      isFinite(together) ? gauge(together, "each cell on its own", "all together") : null),
    plain(cells), plain(rate), plain(bursts), clump);
}
function resultsPage() {
  const R = S.res;
  if (!S.folder) return needFolder("Choose a folder you have analyzed, or try the example movies.");
  if (!R.list) return skel("split", "Reading the results…");
  if (!R.list.length) return h("div", { class: "card empty" }, h("h2", {}, "Nothing to look at yet"),
    h("p", {}, "This folder has not been analyzed. Do that first."),
    h("button", { class: "btn primary", onclick: () => go("analyze") }, "Analyze my movies"));
  const rec = R.list.find((r) => r.id === R.rec);
  const plate = R.mode === "plate" && R.list.length > 1;
  const list = h("div", { class: "reclist" },
    R.list.length > 1 ? h("button", { class: plate ? "on" : "", onclick: () => { movieStop(); R.mode = "plate"; render(); } },
      h("b", {}, "Whole plate"), h("span", {}, `all ${R.list.length} recordings at a glance`)) : null,
    R.list.map((r) =>
    h("button", { class: !plate && r.id === R.rec ? "on" : "", onclick: () => loadRecording(r.id) },
      h("b", {}, r.id, cautionsOf(r).length ? h("i", { class: "flag", title: cautionsOf(r).join("\n") }, "!") : null),
      h("span", {}, r.analyzed ? `${r.tiles[0].value} cells · ${r.tiles[1].value} fired · together ${short(r.tiles[3].value)}`
        : (r.note || "cells found, activity not measured yet")))));
  if (plate) return h("div", { class: "split" }, list, h("div", { "data-part": "plate" }, plateOverview()));
  const d = R.data;
  const right = h("div", { "data-part": "rec " + (R.rec || "") });
  right.append(h("div", { class: "row", style: { marginBottom: "12px" } },
    h("h1", { class: "grow", style: { margin: 0, whiteSpace: "nowrap", minWidth: "max-content" } }, R.rec || ""),
    d && d.workbook ? h("button", { class: "btn", onclick: () => call("open", { path: d.workbook }).catch(oops) }, "Open its Excel workbook") : null,
    h("button", { class: "btn", onclick: () => call("open", { path: S.folder.path + "/RESULTS" }).catch(oops) }, "Open RESULTS"),
    h("button", { class: "btn primary", onclick: () => go("compare") }, "Next: compare")));
  if (rec && rec.analyzed) right.append(bento(rec));
  if (!d) { right.append(skel("panel", "Opening the recording…")); return h("div", { class: "split" }, list, right); }
  if (!d.analyzed) right.append(h("div", { class: "note warn" }, "The cells of this movie were found, but its activity has not been measured yet. Go to ",
    h("b", {}, "Analyze my movies"), " and press Start to finish it."));
  const cautions = [...cautionsOf(rec), ...((R.fire && R.fire.warnings) || [])];
  if (cautions.length) right.append(h("div", { class: "note warn" }, h("b", {}, cautions.length === 1 ? "Worth knowing: " : "Worth knowing:"),
    cautions.length === 1 ? cautions[0] : h("ul", { class: "plain" }, cautions.map((w) => h("li", {}, w)))));
  const nCells = d.cells.filter((c) => c.cell).length, nSmall = d.cells.length - nCells;
  right.append(h("div", { class: "card" }, h("div", { class: "viewer" },
    h("div", {},
      h("div", { class: "stage", id: "stage" }, h("canvas", { id: "cvImg" }), h("canvas", { id: "cvOut" }),
        h("div", { class: "zoom", onmousedown: (e) => e.stopPropagation(), ondblclick: (e) => e.stopPropagation() },
          h("button", { title: "Zoom in", onclick: () => zoomStage(1.5) }, "+"),
          h("button", { title: "Zoom out", onclick: () => zoomStage(1 / 1.5) }, "−"),
          h("button", { title: "Show the whole picture", onclick: () => { R.view = { k: 1, x: 0, y: 0 }; drawStage(); } }, "⤢"))),
      h("div", { id: "moviebar" }),
      h("div", { class: "tools" },
        h("label", {}, "Picture ", h("select", { onchange: (e) => { R.img = e.target.value; loadStageImage(); } },
          h("option", { value: "mean", selected: R.img === "mean" }, "average of the movie"),
          h("option", { value: "max", selected: R.img === "max" }, "brightest moments"))),
        d.analyzed ? h("label", {}, "Colour by ", h("select", { onchange: (e) => { R.colour = e.target.value; drawStage(); drawLegend(); } },
          h("option", { value: "fired", selected: R.colour === "fired" }, "fired or not"),
          h("option", { value: "rate", selected: R.colour === "rate" }, "how often it fired"),
          h("option", { value: "together", selected: R.colour === "together" }, "how much it fires with the others"))) : null,
        h("label", {}, "Brightness ", h("input", { type: "range", min: "50", max: "300", value: R.bright,
          oninput: (e) => { R.bright = +e.target.value; $("cvImg").style.filter = `brightness(${R.bright}%)`; } })),
        nSmall ? h("label", { class: "check", style: { margin: 0 } }, h("input", { type: "checkbox", checked: R.small,
          onchange: (e) => { R.small = e.target.checked; drawStage(); drawLegend(); } }), `show the ${nSmall} too-small outlines`) : null,
        h("label", { class: "check", id: "clumpcheck", style: { margin: 0, display: "none" } }, h("input", { type: "checkbox", checked: R.clumps,
          onchange: (e) => { R.clumps = e.target.checked; if (R.clumps) loadClumpMask(); drawStage(); drawLegend(); } }), "mark the clumps"),
        d.analyzed ? h("label", { class: "check", style: { margin: 0 } }, h("input", { type: "checkbox", checked: R.net.on,
          onchange: (e) => toggleNet(e.target.checked) }), "join cells that fire together") : null,
        d.analyzed ? h("label", { id: "netmin", style: { display: R.net.on ? "" : "none" } }, "at least ",
          h("input", { type: "range", min: "0.2", max: "0.95", step: "0.05", value: R.net.min,
            oninput: (e) => { R.net.min = +e.target.value; drawStage(); drawNetNote(); } })) : null,
        h("button", { class: "btn small", onclick: () => saveCanvases(`${R.rec} cells`, [$("cvImg"), $("cvOut")], "#000", `brightness(${R.bright}%)`) }, "Save this picture")),
      h("div", { class: "faint", id: "netnote", style: { marginTop: "6px" } }),
      h("div", { class: "legend", id: "legend" }),
      h("div", { class: "faint", style: { marginTop: "6px" } }, "Click a cell to see its trace. Zoom with + and − (or pinch), drag to move, double-click to see everything again.")),
    h("div", { id: "cellpanel" }))));
  if (d.analyzed) right.append(h("div", { class: "card" },
    h("h2", {}, "All cells at once"),
    h("p", { class: "muted" }, "Each row is one cell, busiest at the top; each mark is one firing. Marks that line up from top to bottom are moments when many cells fired together",
      d.bursts.length ? " (the shaded bands are the network bursts)." : "."),
    h("div", { class: "plotwrap" }, h("canvas", { class: "plot", id: "raster", height: "300" }), h("i", { class: "cursor", id: "curRaster" })),
    h("div", { class: "row", style: { marginTop: "6px" } }, h("div", { id: "rasternote", class: "faint grow" }),
      h("button", { class: "btn small", onclick: () => saveCanvases(`${R.rec} all cells`, [$("raster")], css("--plot")) }, "Save this picture"))));
  if (d.key_numbers.length) right.append(h("div", { class: "card" },
    h("details", { open: !d.analyzed ? false : undefined }, h("summary", {}, "All the numbers of this recording, and what they mean"),
      h("table", { class: "t", style: { marginTop: "10px" } }, d.key_numbers.map((r) => r.heading
        ? h("tr", { class: "head" }, h("td", { colspan: "3" }, r.heading))
        : h("tr", {}, h("td", { style: { whiteSpace: "nowrap" } }, r.measure), h("td", { class: "num" }, h("b", {}, r.value)), h("td", { class: "muted" }, r.meaning)))))));
  return h("div", { class: "split" }, list, right);
}

// The picture with the outlines: two stacked canvases (the brightness slider only touches the picture).
const stageImg = new Image();
let stageKey = "";
function loadStageImage() {
  const R = S.res;
  const key = `${S.folder.path}|${R.rec}|${R.img}`;
  stageKey = key;
  stageImg.onload = () => { if (stageKey === key) drawStage(); };
  stageImg.src = `/picture?folder=${encodeURIComponent(S.folder.path)}&rec=${encodeURIComponent(R.rec)}&kind=${R.img}`;
}
function stageGeom() {
  const st = $("stage"), d = S.res.data, v = S.res.view;
  const W = st.clientWidth, H = st.clientHeight;
  const fit = Math.min(W / d.width, H / d.height), k = fit * v.k;
  return { W, H, k, ox: (W - d.width * fit) / 2 * (v.k === 1 ? 1 : 0) + v.x, oy: (H - d.height * fit) / 2 * (v.k === 1 ? 1 : 0) + v.y, fit };
}
function sizeCanvas(cv, W, H) {
  const dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return ctx;
}
let hoverRoi = null;
function drawStage() {
  const R = S.res, d = R.data;
  if (!d || !$("stage")) return;
  const g = stageGeom();
  const a = sizeCanvas($("cvImg"), g.W, g.H);
  a.clearRect(0, 0, g.W, g.H);
  const film = M.state === "ready" && M.rec === R.rec && M.bmp;
  if (film) {
    a.imageSmoothingEnabled = g.k * M.head.shrink < 2.5;
    a.drawImage(M.bmp, g.ox, g.oy, M.head.width * M.head.shrink * g.k, M.head.height * M.head.shrink * g.k);
  } else if (stageImg.complete && stageImg.naturalWidth && stageKey.includes(`|${R.rec}|`)) {
    a.imageSmoothingEnabled = g.k < 2.5;
    a.drawImage(stageImg, g.ox, g.oy, d.width * g.k, d.height * g.k);
  }
  const b = sizeCanvas($("cvOut"), g.W, g.H);
  b.clearRect(0, 0, g.W, g.H);
  b.save(); b.translate(g.ox, g.oy); b.scale(g.k, g.k);
  b.lineJoin = "round"; b.lineCap = "round";
  const px = 1 / g.k;
  if (R.clumps && clumpKey === `${S.folder.path}|${R.rec}|` && clumpImg.complete && clumpImg.naturalWidth) {   // the clumps, under everything else
    b.imageSmoothingEnabled = g.k < 2.5;
    b.drawImage(clumpImg, 0, 0, d.width, d.height);
  }
  if (R.net.on && R.net.pairs) {          // lines between cells that fire together, under the outlines
    let n = 0; const mine = [];
    b.lineWidth = 1.1 * px; b.setLineDash([]);
    for (const [i, j, sc] of R.net.pairs) {
      if (sc < R.net.min || n >= 4000) break;
      const p = d.byRoi.get(i), q = d.byRoi.get(j);
      if (!p || !q) continue;
      n++;
      if (i === R.sel || j === R.sel) { mine.push([p, q]); continue; }
      b.strokeStyle = `rgba(120,205,255,${(0.16 + 0.5 * (sc - R.net.min) / Math.max(0.05, 1 - R.net.min)).toFixed(2)})`;
      b.beginPath(); b.moveTo(p.x, p.y); b.lineTo(q.x, q.y); b.stroke();
    }
    b.strokeStyle = "rgba(255,214,10,.85)"; b.lineWidth = 1.5 * px;
    for (const [p, q] of mine) { b.beginPath(); b.moveTo(p.x, p.y); b.lineTo(q.x, q.y); b.stroke(); }
  }
  const tNow = film && R.flash && R.fire ? movieTime() : null, near = film ? Math.max(0.15, M.head.seconds_per_frame) : 0;
  for (const c of d.cells) {
    if (!c.cell && !R.small) continue;
    if (c.roi === R.sel) continue;
    if (tNow != null && c.cell && firesNear(R.fire.byRoi.get(c.roi), tNow, near)) {
      b.setLineDash([]); b.lineWidth = 3.2 * px; b.strokeStyle = "#fff"; b.stroke(c.path); continue;
    }
    b.lineWidth = (c.roi === hoverRoi ? 2.6 : 1.5) * px;
    b.strokeStyle = film && tNow != null ? "rgba(225,232,242,.45)" : cellColour(c);
    if (!c.cell) b.setLineDash([3 * px, 3 * px]); else b.setLineDash([]);
    b.stroke(c.path);
  }
  const s = d.byRoi.get(R.sel);
  if (s) { b.setLineDash([]); b.lineWidth = 5 * px; b.strokeStyle = "rgba(0,0,0,.55)"; b.stroke(s.path); b.lineWidth = 2.6 * px; b.strokeStyle = PICK; b.stroke(s.path); }
  b.restore();
  if (d.um_per_px) {                     // a scale bar
    const want = 70 / g.k * d.um_per_px;
    const nice = [5, 10, 20, 50, 100, 200, 500].reduce((p, c) => Math.abs(c - want) < Math.abs(p - want) ? c : p);
    const len = nice / d.um_per_px * g.k;
    b.fillStyle = "rgba(0,0,0,.45)"; b.fillRect(g.W - len - 22, g.H - 34, len + 14, 26);
    b.fillStyle = "#fff"; b.fillRect(g.W - len - 15, g.H - 15, len, 3);
    b.font = "11px -apple-system, Segoe UI, sans-serif"; b.textAlign = "center"; b.fillText(nice + " µm", g.W - 15 - len / 2, g.H - 20);
  }
}
function cellAt(ev) {
  const d = S.res.data, g = stageGeom(), r = $("stage").getBoundingClientRect();
  const x = (ev.clientX - r.left - g.ox) / g.k, y = (ev.clientY - r.top - g.oy) / g.k;
  let best = null, bd = 1e9;
  const slack = 3 / g.k;
  for (const c of d.cells) {
    if (!c.cell && !S.res.small) continue;
    if (x < c.box[0] - slack || x > c.box[2] + slack || y < c.box[1] - slack || y > c.box[3] + slack) continue;
    const dd = (c.x - x) ** 2 + (c.y - y) ** 2;
    if (dd < bd) { bd = dd; best = c; }
  }
  return best;
}
function cellWords(c) {
  if (!c.cell) return `Outline ${c.roi}: too small to count as a cell` + (c.across_um ? ` (${c.across_um} µm across)` : "");
  if (c.firings == null) return `Cell ${c.roi}`;
  return `Cell ${c.roi}: ` + (c.firings ? `${plural(c.firings, "firing")}` : "did not fire");
}
let drag = null;
window.addEventListener("mouseup", (ev) => {
  if (!drag) return;
  const moved = drag.moved; drag = null;
  if (!moved && $("stage") && $("stage").contains(ev.target)) { const c = cellAt(ev); if (c) selectCell(c.roi); }
});
function wireStage() {
  const st = $("stage"), R = S.res;
  st.addEventListener("mousemove", (ev) => {
    if (drag) {
      R.view.x = drag.x + ev.clientX - drag.cx; R.view.y = drag.y + ev.clientY - drag.cy;
      if (Math.abs(ev.clientX - drag.cx) + Math.abs(ev.clientY - drag.cy) > 4) drag.moved = true;
      drawStage(); return;
    }
    const c = cellAt(ev), roi = c ? c.roi : null;
    if (roi !== hoverRoi) { hoverRoi = roi; drawStage(); }
    tip(c ? cellWords(c) : null, ev);
  });
  st.addEventListener("mouseleave", () => { hoverRoi = null; tip(null); drawStage(); });
  st.addEventListener("mousedown", (ev) => {
    const g = stageGeom();
    if (R.view.k === 1) { R.view.x = g.ox; R.view.y = g.oy; R.view.k = 1.0001; }
    drag = { cx: ev.clientX, cy: ev.clientY, x: R.view.x, y: R.view.y, moved: false };
  });
  st.addEventListener("dblclick", () => { R.view = { k: 1, x: 0, y: 0 }; drawStage(); });
  // Pinching (or Ctrl/Cmd + scrolling) zooms; plain scrolling still scrolls the page.
  st.addEventListener("wheel", (ev) => {
    if (!ev.ctrlKey && !ev.metaKey) return;
    ev.preventDefault();
    const r = st.getBoundingClientRect();
    zoomStage(Math.exp(-Math.max(-40, Math.min(40, ev.deltaY)) * 0.012), ev.clientX - r.left, ev.clientY - r.top);
  }, { passive: false });
}
function zoomStage(factor, mx, my) {
  const R = S.res, g = stageGeom();
  if (mx == null) { mx = g.W / 2; my = g.H / 2; }
  const nk = Math.max(1, Math.min(24, R.view.k * factor));
  if (nk <= 1.001) { R.view = { k: 1, x: 0, y: 0 }; drawStage(); return; }
  const ix = (mx - g.ox) / g.k, iy = (my - g.oy) / g.k, k2 = g.fit * nk;
  R.view = { k: nk, x: mx - ix * k2, y: my - iy * k2 };
  drawStage();
}
function drawLegend() {
  const R = S.res, d = R.data, el = $("legend");
  if (!el || !d) return;
  const sw = (col, words, dashed) => h("span", {}, h("i", { style: { background: dashed ? "none" : col, borderTop: dashed ? `2px dashed ${col}` : "", height: dashed ? "0" : "" } }), words);
  const grad = `linear-gradient(90deg, ${[0, .25, .5, .75, 1].map(ramp).join(",")})`;
  const kids = [];
  if (!d.analyzed) kids.push(sw(FIRED, "cells"));
  else if (R.colour === "fired") kids.push(sw(FIRED, "fired at least once"), sw("#b9c3d1", "stayed quiet"));
  else if (R.colour === "rate") kids.push(h("span", {}, "fired rarely ", h("i", { class: "ramp", style: { background: grad } }), ` often (${Math.round(d.maxRate)} per minute)`), sw("#b9c3d1", "stayed quiet"));
  else kids.push(h("span", {}, "fires on its own ", h("i", { class: "ramp", style: { background: grad } }), " with the others"), sw("#b9c3d1", "too few firings to tell"));
  if (R.small) kids.push(sw("#6ea5ff", "too small to count as a cell", true));
  if (R.clumps && clumpOf(R.rec)) kids.push(sw("rgba(255,70,70,.85)", "clumps"));
  kids.push(sw(PICK, "the cell you picked"));
  el.replaceChildren(...kids);
}

// Plots are drawn by hand on a canvas (no plotting library to download).
function plotFrame(cv, height) {
  const W = cv.clientWidth, ctx = sizeCanvas(cv, W, height);
  cv.style.height = height + "px";
  ctx.clearRect(0, 0, W, height);
  return { ctx, W, H: height, L: 46, Rr: 12 };
}
function niceStep(span, target) {
  const raw = span / target, p = Math.pow(10, Math.floor(Math.log10(raw)));
  return [1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw) || raw;
}
function timeAxis(ctx, f, y, seconds) {
  const x = (t) => f.L + (t / seconds) * (f.W - f.L - f.Rr);
  ctx.fillStyle = css("--faint"); ctx.strokeStyle = css("--line"); ctx.font = "11px -apple-system, Segoe UI, sans-serif"; ctx.textAlign = "center"; ctx.lineWidth = 1;
  const step = niceStep(seconds, Math.max(4, Math.floor((f.W - f.L) / 90)));
  for (let t = 0; t <= seconds + 1e-6; t += step) {
    ctx.beginPath(); ctx.moveTo(x(t) + .5, y); ctx.lineTo(x(t) + .5, y + 4); ctx.stroke();
    ctx.fillText(seconds > 180 ? `${Math.floor(t / 60)}:${String(Math.round(t % 60)).padStart(2, "0")}` : `${+t.toFixed(2)} s`, x(t), y + 16);
  }
  return x;
}
function shadeBursts(ctx, x, top, bottom) {
  const d = S.res.data;
  ctx.fillStyle = dark() ? "rgba(91,147,245,.16)" : "rgba(47,111,222,.10)";
  for (const b of d.bursts) ctx.fillRect(x(b.on), top, Math.max(1.5, x(b.off) - x(b.on)), bottom - top);
}
function drawCellPanel() {
  const R = S.res, d = R.data, el = $("cellpanel");
  if (!el || !d) return;
  const c = d.byRoi.get(R.sel);
  if (!c) {
    el.replaceChildren(h("div", { class: "empty" }, R.busy ? [h("span", { class: "spin" }), "Preparing the traces (only the first time for each recording)…"]
      : d.analyzed ? "Click a cell in the picture to see its trace." : "The outlines show the cells that were found."));
    return;
  }
  const kids = [h("div", { class: "cellhead" }, h("b", {}, c.cell ? `Cell ${c.roi}` : `Outline ${c.roi}`),
    c.cell ? null : h("span", { class: "chip warn" }, "too small to count as a cell"),
    h("span", { class: "faint" }, "its number in the Excel workbook: " + c.roi))];
  if (c.cell && d.analyzed) {
    kids.push(h("div", { class: "plotwrap" }, h("canvas", { class: "plot", id: "trace", onclick: (ev) => {
      if (M.state !== "ready") return;
      const cv = ev.currentTarget, r = cv.getBoundingClientRect(), t = (ev.clientX - r.left - 46) / (cv.clientWidth - 58) * d.seconds;
      movieSeek(Math.round(t / M.head.seconds_per_frame));
    } }), h("i", { class: "cursor", id: "curTrace" })));
    kids.push(h("div", { class: "facts" },
      h("div", {}, h("b", {}, c.firings == null ? "–" : c.firings), h("span", {}, "firings in this movie")),
      h("div", {}, h("b", {}, c.per_min == null ? "–" : c.per_min), h("span", {}, "per minute")),
      h("div", {}, h("b", {}, c.together == null ? "–" : c.together.toFixed(2)), h("span", {}, "togetherness with the others (−1 to 1)")),
      c.across_um ? h("div", {}, h("b", {}, c.across_um + " µm"), h("span", {}, "across")) : null,
      h("button", { class: "btn small", style: { marginLeft: "auto", alignSelf: "center" },
        onclick: () => saveCanvases(`${R.rec} cell ${c.roi} trace`, [$("trace")], css("--plot")) }, "Save this picture")));
    kids.push(h("p", { class: "faint", style: { marginTop: "10px" } },
      "The line is the cell's brightness over time, relative to its resting level. The marks under it are the moments the program counted as firings.",
      R.fire && R.fire.source.includes("CASCADE") ? " With jGCaMP8 these are an estimate: one bright flash can count as several firings." : ""));
  } else if (!c.cell) kids.push(h("p", { class: "muted" }, `This outline is ${c.across_um ? c.across_um + " µm across, " : ""}smaller than the smallest size that counts as a cell, so it is left out of every number.`));
  el.replaceChildren(...kids);
  if ($("trace")) { drawTrace(); movieCursor(); }
}
function drawTrace() {
  const R = S.res, d = R.data, cv = $("trace");
  if (!cv) return;
  const f = plotFrame(cv, 250), ctx = f.ctx, t = R.trace;
  const top = 12, bottom = f.H - 46, tickY = f.H - 40;
  const x = timeAxis(ctx, f, f.H - 24, d.seconds);
  shadeBursts(ctx, x, top, f.H - 24);
  if (!t) { ctx.fillStyle = css("--faint"); ctx.textAlign = "center"; ctx.fillText("Loading the trace…", f.W / 2, f.H / 2); return; }
  let lo = -0.05, hi = 0.3;
  for (const v of t.dff) { if (v < lo) lo = v; if (v > hi) hi = v; }
  const pad = (hi - lo) * 0.06; lo -= pad; hi += pad;
  const y = (v) => bottom - (v - lo) / (hi - lo) * (bottom - top);
  ctx.font = "11px -apple-system, Segoe UI, sans-serif"; ctx.textAlign = "right"; ctx.fillStyle = css("--faint"); ctx.strokeStyle = css("--line");
  const ys = niceStep(hi - lo, 4);
  for (let v = Math.ceil(lo / ys) * ys; v <= hi; v += ys) {
    ctx.beginPath(); ctx.moveTo(f.L, y(v) + .5); ctx.lineTo(f.W - f.Rr, y(v) + .5); ctx.globalAlpha = Math.abs(v) < 1e-9 ? 1 : .45; ctx.stroke(); ctx.globalAlpha = 1;
    ctx.fillText((+v.toFixed(2)).toString(), f.L - 6, y(v) + 4);
  }
  ctx.save(); ctx.translate(11, (top + bottom) / 2); ctx.rotate(-Math.PI / 2); ctx.textAlign = "center"; ctx.fillText("brightness change (ΔF/F₀)", 0, 0); ctx.restore();
  ctx.strokeStyle = css("--accent"); ctx.lineWidth = 1.4; ctx.lineJoin = "round"; ctx.beginPath();
  for (let i = 0; i < t.dff.length; i++) { const px = x(i / t.fps), py = y(t.dff[i]); i ? ctx.lineTo(px, py) : ctx.moveTo(px, py); }
  ctx.stroke();
  ctx.fillStyle = dark() ? "#ffd60a" : "#c77700";
  for (const s of t.times) ctx.fillRect(x(s) - .6, tickY, 1.3, 10);
}
function drawRaster() {
  const R = S.res, d = R.data, cv = $("raster");
  if (!cv || !d) return;
  const fire = R.fire;
  const n = fire ? fire.order.length : 0;
  const rowH = Math.max(1.5, Math.min(9, 420 / Math.max(n, 1)));
  const popH = 54, top = 10, rastH = Math.max(60, n * rowH), H = top + rastH + 8 + popH + 30;
  const f = plotFrame(cv, H), ctx = f.ctx;
  const x = timeAxis(ctx, f, H - 24, d.seconds);
  if (!fire) { ctx.fillStyle = css("--faint"); ctx.textAlign = "center"; ctx.fillText("Preparing the traces (only the first time for each recording)…", f.W / 2, H / 2); return; }
  shadeBursts(ctx, x, top, H - 24);
  const ink = css("--ink");
  fire.order.forEach((roi, i) => {
    const y = top + i * rowH, sel = roi === R.sel;
    if (sel) { ctx.fillStyle = dark() ? "rgba(255,214,10,.22)" : "rgba(255,196,0,.28)"; ctx.fillRect(f.L, y - 1, f.W - f.L - f.Rr, rowH + 2); }
    ctx.fillStyle = sel ? (dark() ? "#ffd60a" : "#a86500") : ink;
    ctx.globalAlpha = sel ? 1 : .78;
    for (const s of fire.byRoi.get(roi)) ctx.fillRect(x(s) - .5, y, 1.2, Math.max(1, rowH - (rowH > 3 ? 1 : 0)));
  });
  ctx.globalAlpha = 1;
  // How many cells fired in each half second.
  const bin = 0.5, nb = Math.ceil(d.seconds / bin), counts = new Uint16Array(nb);
  for (const c of fire.cells) { const seen = new Set(); for (const s of c.times) seen.add(Math.min(nb - 1, Math.floor(s / bin))); for (const b of seen) counts[b]++; }
  const py0 = top + rastH + 8 + popH, total = Math.max(1, n);
  ctx.fillStyle = css("--accent"); ctx.globalAlpha = .8;
  for (let b = 0; b < nb; b++) { const hh = counts[b] / total * popH; ctx.fillRect(x(b * bin), py0 - hh, Math.max(1, x(bin) - x(0) - .5), hh); }
  ctx.globalAlpha = 1;
  ctx.fillStyle = css("--faint"); ctx.font = "11px -apple-system, Segoe UI, sans-serif"; ctx.textAlign = "right";
  ctx.fillText("all", f.L - 6, py0 - popH + 9); ctx.fillText("none", f.L - 6, py0);
  ctx.save(); ctx.translate(11, top + rastH / 2); ctx.rotate(-Math.PI / 2); ctx.textAlign = "center"; ctx.fillText(plural(n, "cell"), 0, 0); ctx.restore();
  ctx.save(); ctx.translate(11, py0 - popH / 2); ctx.rotate(-Math.PI / 2); ctx.textAlign = "center"; ctx.fillText("firing", 0, 0); ctx.restore();
  cv._geom = { top, rowH, n, L: f.L };
  const note = $("rasternote");
  if (note) note.textContent = (fire.exact ? "" : "Note: the marks were rebuilt for this view and differ slightly from the workbook's counts (" + fire.mismatch + "). ") +
    "The blue bars underneath show how many of the cells fired in each half second.";
}
function wireRaster() {
  const cv = $("raster");
  if (!cv) return;
  const rowAt = (ev) => {
    const g = cv._geom, fire = S.res.fire;
    if (!g || !fire) return null;
    const r = cv.getBoundingClientRect(), i = Math.floor((ev.clientY - r.top - g.top) / g.rowH);
    return i >= 0 && i < g.n && ev.clientX - r.left >= g.L ? fire.order[i] : null;
  };
  cv.addEventListener("mousemove", (ev) => { const roi = rowAt(ev); const c = roi != null && S.res.data.byRoi.get(roi); tip(c ? cellWords(c) : null, ev); cv.style.cursor = c ? "pointer" : "default"; });
  cv.addEventListener("mouseleave", () => tip(null));
  cv.addEventListener("click", (ev) => { const roi = rowAt(ev); if (roi != null) selectCell(roi); });
}
function afterResultsRender() {
  if (!S.res.data || !$("stage")) return;
  $("cvImg").style.filter = `brightness(${S.res.bright}%)`;
  wireStage(); wireRaster();
  if (!stageKey.startsWith(`${S.folder.path}|${S.res.rec}|${S.res.img}`)) loadStageImage();
  drawStage(); drawLegend(); drawCellPanel(); drawRaster(); drawMovieBar(); drawNetNote(); movieCursor(); drawClumpBits();
}

// ── The whole plate at a glance ─────────────────────────────────────────────
const num = (v) => { const x = parseFloat(String(v == null ? "" : v).replace("%", "")); return Number.isFinite(x) ? x : null; };
function plateOverview() {
  const R = S.res, done = R.list.filter((r) => r.analyzed);
  const right = h("div", {});
  right.append(h("div", { class: "row", style: { marginBottom: "12px" } },
    h("h1", { class: "grow", style: { margin: 0, whiteSpace: "nowrap", minWidth: "max-content" } }, "Whole plate"),
    done.length ? h("button", { class: "btn", onclick: makeReport, title: "One page with every recording and the comparison, to print or share" }, "Make a report") : null,
    done.length ? h("button", { class: "btn", onclick: openMethods, title: "What was done to these movies, written out for a paper's methods section" }, "Methods text") : null,
    h("button", { class: "btn", onclick: () => call("open", { path: S.folder.path + "/RESULTS" }).catch(oops) }, "Open RESULTS"),
    h("button", { class: "btn primary", onclick: () => go("compare") }, "Next: compare")));
  if (!done.length) { right.append(h("div", { class: "note warn" }, "Nothing here has been fully analyzed yet. Go to ", h("b", {}, "Analyze my movies"), " and press Start.")); return right; }
  const labels = done[0].tiles.map((t) => t.label);
  const clumped = S.clump && S.clump.data && Object.values(S.clump.data.recordings).some((c) => c.used);
  const CL = labels.length, m = Math.min(R.metric, clumped ? CL : CL - 1);        // the last choice is clumping
  const clumpText = (r) => { const c = clumpOf(r.id); return c && c.used && c.clumped != null ? Math.round(c.clumped) + "%" : ""; };
  const valOf = (r) => m === CL ? num(clumpText(r)) : (r.analyzed ? num(r.tiles[m].value) : null);
  const textOf = (r) => m === CL ? clumpText(r) : short(String(r.tiles[m].value));
  const vals = R.list.map(valOf).filter((v) => v != null);
  let lo = Math.min(0, ...vals), hi = Math.max(...vals, 0);
  if (m === 3) { lo = Math.min(0, lo); hi = Math.max(1, hi); }
  if (m === 1 || m === CL) hi = Math.max(100, hi);
  if (hi <= lo) hi = lo + 1;
  // The groups of the plate map, as a stripe under each well.
  const map = R.map, mapLayers = map ? map.layers.map((l, i) => ({ ...l, i })).filter((l) => Object.keys(l.groups).length) : [];
  const shown = mapLayers.find((l) => l.i === R.mapLayer) || mapLayers[0];
  const groupIndex = new Map();
  if (shown) Object.values(shown.groups).forEach((units, gi) => units.forEach((u) => groupIndex.set(u, gi)));
  const gcol = (gi) => map.colours[gi % map.colours.length];
  const tile = (r, small) => {
    const v = valOf(r);
    const t = v == null ? null : (v - lo) / (hi - lo);
    const quad = (r.id.match(/_s(\d+)$/) || [])[1];
    const c = clumpOf(r.id), gi = groupIndex.get(r.well || r.id);
    const off = map && map.excluded ? map.excluded[r.well || r.id] : undefined;
    return h("button", { class: "pq" + (small ? " small" : "") + (v == null ? " none" : "") + (off !== undefined ? " out" : ""),
      style: v == null ? {} : { background: ramp(t), color: t > 0.6 ? "#111" : "#fff" },
      title: r.id + (gi != null ? ` · ${shown.name}: ${Object.keys(shown.groups)[gi]}` : "") +
        (r.analyzed ? "\n" + r.tiles.map((x) => `${x.label}: ${short(x.value) || "–"}`).join("\n") : "\nnot analyzed yet") +
        (c && c.used ? `\nCells in clumps: ${clumpText(r)}` : "") +
        (off !== undefined ? `\nLeft out of the comparisons: ${off || "no reason given"}` : "") +
        (cautionsOf(r).length ? "\n\n" + cautionsOf(r).join("\n") : ""),
      onclick: () => loadRecording(r.id) },
      small ? (quad ? "s" + quad : "") : h("b", {}, r.id), h("span", {}, v == null ? "–" : textOf(r)),
      gi != null && !small ? h("i", { class: "gstripe", style: { background: gcol(gi) } }) : null,
      cautionsOf(r).length ? h("i", { class: "flag" }, "!") : null);
  };
  const byWell = new Map(), loose = [];
  for (const r of R.list) { if (r.well) { if (!byWell.has(r.well)) byWell.set(r.well, []); byWell.get(r.well).push(r); } else loose.push(r); }
  const rows = [...new Set([...byWell.keys()].map((w) => w[0]))].sort(), cols = [...new Set([...byWell.keys()].map((w) => w.slice(1)))].sort();
  const card = h("div", { class: "card" },
    h("div", { class: "row", style: { marginBottom: "10px" } },
      h("label", { class: "grow" }, "Colour the wells by ", h("select", { onchange: (e) => { R.metric = +e.target.value; renderPage(); } },
        labels.map((l, i) => h("option", { value: i, selected: i === m }, l.toLowerCase())),
        clumped ? h("option", { value: CL, selected: m === CL }, "cells in clumps") : null),
        S.clump && S.clump.busy ? h("span", { class: "faint", style: { marginLeft: "10px" } }, h("span", { class: "spin" }), "measuring how clumped the cells are…") : null),
      h("span", { class: "legend", style: { margin: 0 } }, h("span", {}, short(String(+lo.toFixed(2))) + " ",
        h("i", { class: "ramp", style: { background: `linear-gradient(90deg, ${[0, .25, .5, .75, 1].map(ramp).join(",")})` } }), " " + short(String(+hi.toFixed(2)))))));
  if (byWell.size) card.append(h("table", { class: "plate" },
    h("tr", {}, h("th", {}), cols.map((c) => h("th", { style: { cursor: "default" } }, c))),
    rows.map((rw) => h("tr", {}, h("th", { style: { cursor: "default" } }, rw), cols.map((c) => {
      const recs = byWell.get(rw + c);
      if (!recs) return h("td", {}, h("div", { class: "pwell" }));
      const gi = groupIndex.get(rw + c);
      return h("td", {}, h("div", { class: "pwell" + (recs.length > 1 ? " quads" : "") + (gi != null && recs.length > 1 ? " grouped" : ""),
        style: gi != null && recs.length > 1 ? { boxShadow: `0 3px 0 ${gcol(gi)}` } : {} }, recs.map((r) => tile(r, recs.length > 1))));
    })))));
  if (shown) card.append(h("div", { class: "maplegend" },
    mapLayers.length > 1 ? h("select", { onchange: (e) => { R.mapLayer = +e.target.value; renderPage(); } },
      mapLayers.map((l) => h("option", { value: l.i, selected: l.i === shown.i }, l.name))) : h("b", {}, shown.name),
    Object.keys(shown.groups).map((g, gi) => h("span", { class: "gchip" }, h("i", { style: { background: gcol(gi) } }), g)),
    h("button", { class: "btn link", onclick: () => go("compare") }, "Change the plate map")));
  else if (map && byWell.size) card.append(h("div", { class: "maplegend" }, h("span", { class: "muted" }, "Tell the program what is in each well and the groups show here too."),
    h("button", { class: "btn link", onclick: () => go("compare") }, "Set up the plate map")));
  if (loose.length) card.append(h("div", { class: "ploose" }, loose.map((r) => tile(r, false))));
  card.append(h("p", { class: "faint", style: { margin: "10px 0 0" } }, "Click a well to open it. ",
    [...byWell.values()].some((x) => x.length > 1) ? "A well filmed in several places shows one small square per place (s1, s2, …). " : "",
    "A ! marks a recording with something worth knowing; point at it to read what."));
  right.append(card);
  if (methodsPanel()) right.append(methodsPanel());
  const sameText = new Map();          // one line per caution, with every recording it applies to
  for (const r of R.list) for (const w of cautionsOf(r)) {
    const key = w;
    if (!sameText.has(key)) sameText.set(key, { text: w, recs: [] });
    sameText.get(key).recs.push(r.id);
  }
  if (sameText.size) right.append(h("div", { class: "card" }, h("h2", {}, "Worth knowing"),
    h("table", { class: "t" }, [...sameText.values()].map((g) => h("tr", {},
      h("td", { style: { width: "30%" } }, g.recs.map((id, i) => [i ? ", " : "", h("button", { class: "btn link", onclick: () => loadRecording(id) }, id)])),
      h("td", { class: "muted selectable" }, g.recs.length > 1 ? g.text.replace(/^This movie is/, "These movies are").replace(/^No cell fired in this movie/, "No cell fired in these movies").replace(/of this movie out\.$/, "of these movies out.") : g.text)))),
    S.hints && S.hints.data && Object.keys(S.hints.data.recordings).length ? h("p", { class: "faint", style: { margin: "10px 0 0" } },
      "Where a recording is set against \"the other wells\", that is a hint to look at it, not a verdict: the marks were set by reasoning and have not been checked on many real plates yet. To leave a well out of a comparison, go to ",
      h("button", { class: "btn link", onclick: () => go("compare") }, "Compare my groups"), ".") : null));
  right.append(h("div", { class: "card" }, h("h2", {}, "Every recording"),
    h("div", { style: { overflowX: "auto" } }, h("table", { class: "t aligned" }, h("tr", {}, h("th", {}, "Recording"), labels.map((l) => h("th", { class: "num" }, l)), clumped ? h("th", { class: "num" }, "Cells in clumps") : null),
      R.list.map((r) => h("tr", { class: "click", onclick: () => loadRecording(r.id) }, h("td", {}, h("b", {}, r.id)),
        r.analyzed ? r.tiles.map((t) => h("td", { class: "num" }, short(String(t.value)) || "–"))
          : h("td", { colspan: labels.length, class: "muted" }, r.note || "cells found, activity not measured yet"),
        clumped ? h("td", { class: "num", title: (clumpOf(r.id) || {}).why || "" }, clumpText(r) || "–") : null))))));
  return right;
}
// The methods text: what was done to this folder's movies, written from what its result files record.
async function openMethods() {
  if (!S.folder) return;
  const mine = S.methods = { of: S.folder.path, data: null, busy: true };
  render();
  try { mine.data = await call("methods", { folder: mine.of }); }
  catch (e) { if (S.methods === mine) S.methods = null; oops(e); render(); return; }
  mine.busy = false;
  if (S.methods !== mine) return;
  render();
  const el = $("methods"); if (el) el.scrollIntoView({ behavior: calm() ? "auto" : "smooth", block: "nearest" });
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) {                                       // a window without the clipboard permission: the old way
    const box = h("textarea", { style: { position: "fixed", opacity: 0 } }); box.value = text;
    document.body.append(box); box.select();
    const ok = document.execCommand("copy"); box.remove();
    if (!ok) { toast("Could not copy. Select the text and copy it by hand.", true); return; }
  }
  toast("Copied.");
}
function methodsPanel() {
  const X = S.methods;
  if (!X || !S.folder || X.of !== S.folder.path) return null;
  if (X.busy) return h("div", { class: "card", id: "methods" }, h("h2", {}, "Methods text"), skel("lines", "Reading what was done to each movie…"));
  const d = X.data;
  return h("div", { class: "card", id: "methods" },
    h("div", { class: "row", style: { marginBottom: "8px" } }, h("h2", { class: "grow" }, "Methods text"),
      h("button", { class: "btn primary", onclick: () => copyText(d.text) }, "Copy the text"),
      h("button", { class: "btn", onclick: () => call("open", { path: d.file }).catch(oops) }, "Open the file"),
      h("button", { class: "btn", title: "Close", "aria-label": "Close the methods text", onclick: () => { S.methods = null; render(); } }, "Close")),
    h("p", { class: "muted" }, "What the program did to these movies, with the settings it really used, written for the methods section of a paper or a thesis. Read it against what you did and put it in your own words where you like. The Suite2p and Cellpose versions named are the ones installed on this computer today. Saved as methods.txt in the RESULTS folder."),
    d.notes.map((n) => h("div", { class: "note warn" }, n)),
    h("div", { class: "methods selectable" }, d.text.split("\n\n").map((para) => para.startsWith("References\n")
      ? h("div", { class: "refs" }, h("b", {}, "References"), para.split("\n").slice(1).map((r) => h("p", {}, r)))
      : h("p", {}, para))),
    h("h3", { style: { margin: "16px 0 6px" } }, "For you to add"),
    h("p", { class: "muted", style: { margin: "0 0 4px" } }, "The program cannot know these, and a methods section needs them:"),
    h("ul", { class: "plain" }, d.fill.map((x) => h("li", {}, x))));
}
async function makeReport() {
  try {
    toast("Making the report…");
    await call("report", { folder: S.folder.path });
    toast("The report is opening in your web browser. It is also saved in the RESULTS folder.");
  } catch (e) { oops(e); }
}

// ── Saving what is on the screen as a picture ───────────────────────────────
function saveCanvases(name, canvases, background, filter) {
  const first = canvases[0];
  if (!first || !S.folder) return;
  const out = document.createElement("canvas");
  out.width = first.width; out.height = first.height;
  const ctx = out.getContext("2d");
  ctx.fillStyle = background || "#fff"; ctx.fillRect(0, 0, out.width, out.height);
  canvases.forEach((cv, i) => { if (!cv) return; ctx.filter = i === 0 && filter ? filter : "none"; ctx.drawImage(cv, 0, 0); });
  call("save_picture", { folder: S.folder.path, name, data: out.toDataURL("image/png") })
    .then((r) => toast(`Saved as "${r.name}" in the RESULTS folder, under pictures.`)).catch(oops);
}

// ── Lines between cells that fire together ──────────────────────────────────
async function toggleNet(on) {
  const R = S.res, rec = R.rec;
  R.net.on = on;
  if ($("netmin")) $("netmin").style.display = on ? "" : "none";
  if (on && !R.net.pairs) {
    try {
      const r = await call("pairs", { folder: S.folder.path, rec });
      if (R.rec !== rec) return;
      Object.assign(R.net, { pairs: r.pairs, counted: r.counted, exact: r.exact });
    } catch (e) { R.net.on = false; oops(e); }
  }
  drawStage(); drawNetNote();
}
function drawNetNote() {
  const el = $("netnote"), N = S.res.net;
  if (!el) return;
  if (!N.on || !N.pairs) { el.textContent = ""; return; }
  const shown = N.pairs.filter((p) => p[2] >= N.min).length;
  el.textContent = N.counted === 0 ? "No pair of cells fired often enough to judge (each cell needs at least 5 firings)."
    : `A line joins two cells whose togetherness is ${N.min.toFixed(2)} or more: ${shown} of the ${N.counted} pairs that could be judged ` +
      "(cells with at least 5 firings). It shows the scores; it is not a test of which links are real." +
      (N.exact ? "" : " Note: these scores were rebuilt for this view and differ slightly from the workbook.");
}

// ── Playing the movie under the outlines ────────────────────────────────────
const M = { state: "off", rec: null, head: null, buf: null, base: 0, frame: 0, kind: 0, playing: false, speed: 1,
            bmp: null, timer: 0, seq: 0, drawn: 0, progress: null };
const movieTime = () => (M.frame + 0.5) * M.head.seconds_per_frame;
function firesNear(times, t, w) {
  if (!times || !times.length) return false;
  let lo = 0, hi = times.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (times[mid] < t - w) lo = mid + 1; else hi = mid; }
  return lo < times.length && times[lo] <= t + w;
}
function movieStop() {
  clearTimeout(M.timer);
  if (M.bmp && M.bmp.close) M.bmp.close();
  Object.assign(M, { state: "off", rec: null, head: null, buf: null, bmp: null, playing: false, frame: 0, progress: null });
  M.seq++;
}
async function movieStart() {
  const rec = S.res.rec, folder = S.folder.path;
  movieStop(); M.rec = rec; M.state = "making"; drawMovieBar();
  try {
    for (;;) {
      const st = await call("movie_prepare", { folder, rec });
      if (M.rec !== rec || M.state !== "making") return;
      if (st.state === "ready") break;
      M.progress = st.total ? st.done / st.total : null; drawMovieBar();
      await new Promise((r) => setTimeout(r, 700));
    }
    const r = await fetch(`/movie?folder=${encodeURIComponent(folder)}&rec=${encodeURIComponent(rec)}`);
    if (!r.ok) throw new Problem("The movie could not be opened.");
    const buf = await r.arrayBuffer();
    if (M.rec !== rec || M.state !== "making") return;
    const n = new DataView(buf).getUint32(8, true);
    M.head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 12, n)));
    M.base = 12 + n; M.buf = buf; M.state = "ready"; M.playing = true; M.frame = 0;
    drawMovieBar(); movieShow(0); movieTick();
  } catch (e) { movieStop(); drawMovieBar(); drawStage(); oops(e); }
}
function movieShow(k) {
  if (M.state !== "ready") return;
  const hd = M.head;
  k = Math.max(0, Math.min(hd.frames - 1, k | 0)); M.frame = k;
  const i = 2 * k + M.kind, o = hd.offsets, seq = ++M.seq;
  createImageBitmap(new Blob([new Uint8Array(M.buf, M.base + o[i], o[i + 1] - o[i])], { type: "image/jpeg" })).then((bmp) => {
    if (M.state !== "ready" || seq < M.drawn) { if (bmp.close) bmp.close(); return; }
    if (M.bmp && M.bmp.close) M.bmp.close();
    M.bmp = bmp; M.drawn = seq; drawStage();
  }).catch(() => {});
  movieCursor();
}
// Playing follows the real clock, so the speed stays right even when the window is in the
// background and its timers fire rarely (then fewer pictures are shown, at the right moments).
function movieTick() {
  clearTimeout(M.timer);
  if (M.state !== "ready" || !M.playing) return;
  if (!$("stage")) { M.playing = false; return; }          // the page was left
  const t0 = performance.now(), f0 = M.frame, each = M.head.seconds_per_frame * 1000 / M.speed;
  const loop = () => {
    if (M.state !== "ready" || !M.playing) return;
    if (!$("stage")) { M.playing = false; return; }
    const k = f0 + Math.floor((performance.now() - t0) / each);
    if (k >= M.head.frames - 1) { M.playing = false; movieShow(M.head.frames - 1); drawMovieBar(); return; }
    if (k !== M.frame) movieShow(k);
    M.timer = setTimeout(loop, 30);
  };
  M.timer = setTimeout(loop, 30);
}
function movieSeek(k) { movieShow(k); movieTick(); }       // jumping while playing: go on from there
function clock(t) { return `${Math.floor(t / 60)}:${(t % 60).toFixed(1).padStart(4, "0")}`; }
function movieCursor() {
  const d = S.res.data, on = M.state === "ready" && d && M.rec === S.res.rec;
  for (const [cur, cv] of [["curTrace", "trace"], ["curRaster", "raster"]]) {
    const el = $(cur), c = $(cv);
    if (!el || !c) continue;
    el.style.display = on ? "block" : "none";
    if (on) el.style.left = (46 + movieTime() / d.seconds * (c.clientWidth - 58)) + "px";
  }
  if (!on) return;
  if ($("mvscrub") && document.activeElement !== $("mvscrub")) $("mvscrub").value = M.frame;
  if ($("mvtime")) $("mvtime").textContent = `${clock(movieTime())} of ${clock(d.seconds)}`;
}
function drawMovieBar() {
  const el = $("moviebar"), R = S.res;
  if (!el) return;
  if (M.rec !== R.rec || M.state === "off") {
    el.replaceChildren(h("div", { class: "mvbar" },
      h("button", { class: "btn small", onclick: movieStart }, "▶  Play the movie"),
      h("span", { class: "faint" }, "See the cells flash, with the outlines on top.")));
    return;
  }
  if (M.state === "making") {
    el.replaceChildren(h("div", { class: "mvbar" }, h("span", { class: "spin" }),
      h("span", { class: "grow" }, "Getting the movie ready (only the first time for each recording)" + (M.progress != null ? ` · ${Math.round(M.progress * 100)}%` : "…")),
      h("button", { class: "btn small", onclick: () => { movieStop(); drawMovieBar(); } }, "Cancel")));
    return;
  }
  const hd = M.head;
  el.replaceChildren(...[h("div", { class: "mvbar" },
    h("button", { class: "btn small", style: { minWidth: "34px" }, title: M.playing ? "Pause" : "Play", onclick: () => {
      M.playing = !M.playing;
      if (M.playing && M.frame >= hd.frames - 1) movieShow(0);
      drawMovieBar(); movieTick();
    } }, M.playing ? "❚❚" : "▶"),
    h("input", { type: "range", id: "mvscrub", class: "grow", min: "0", max: hd.frames - 1, value: M.frame,
      oninput: (e) => movieSeek(+e.target.value), onchange: (e) => e.target.blur() }),
    h("span", { id: "mvtime", class: "mvtime" }, "")),
    h("div", { class: "tools", style: { marginTop: "6px" } },
      h("label", {}, "Show ", h("select", { onchange: (e) => { M.kind = +e.target.value; movieShow(M.frame); } },
        h("option", { value: 0, selected: M.kind === 0 }, "as filmed"),
        h("option", { value: 1, selected: M.kind === 1 }, "only what changes"))),
      h("label", {}, "Speed ", h("select", { onchange: (e) => { M.speed = +e.target.value; movieTick(); } },
        [0.5, 1, 2, 4, 8].map((v) => h("option", { value: v, selected: M.speed === v }, v + "×")))),
      S.res.fire ? h("label", { class: "check", style: { margin: 0 } }, h("input", { type: "checkbox", checked: R.flash,
        onchange: (e) => { R.flash = e.target.checked; drawStage(); } }), "light up a cell when it is counted as firing") : null,
      h("button", { class: "btn small", onclick: () => { movieStop(); drawMovieBar(); drawStage(); movieCursor(); } }, "Back to the still picture")),
    hd.frames_averaged > 1 || hd.shrink > 1 ? h("div", { class: "faint", style: { marginTop: "4px" } },
      "A small copy for watching" + (hd.frames_averaged > 1 ? `: every ${hd.frames_averaged} frames are averaged into one` : "") +
      (hd.shrink > 1 ? `${hd.frames_averaged > 1 ? "," : ":"} the picture is ${hd.shrink} times smaller` : "") + ". The numbers come from the full movie.") : null].filter(Boolean));
  movieCursor();
}
window.addEventListener("resize", () => { if (S.page === "results" && S.res.data) { drawStage(); if ($("trace")) drawTrace(); drawRaster(); } });
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => render());

// ── Compare my groups ───────────────────────────────────────────────────────
// The plate map has one or more labels ("Genotype", "Coating", ...). Each label sorts the
// wells into groups. A comparison takes the groups of one label, on every well or only on
// the wells of one group of another label.
const LABEL_IDEAS = ["Genotype", "Coating", "Treatment", "Cell line", "Day"];
const HEAD_CLUMP = "Clumped (% of cell material inside clumps)";
const OUT_REASONS = ["out of focus", "few or no cells", "edge of the well", "bubble or debris", "contaminated", "cells came off"];
const outWords = (ex) => Object.entries(ex || {}).map(([u, why]) => `${u} (${why || "no reason given"})`).join(", ");
const tidy = (s) => String(s || "").replace(/[=,|]/g, " ").split(/\s+/).filter(Boolean).join(" ");
function layersFromInfo(info) {
  const ls = (info.layers || []).map((l) => ({ name: l.name,
    groups: Object.entries(l.groups).map(([name, units]) => ({ name, units: units.slice() })) }));
  if (!ls.length) ls.push({ name: "Group", groups: [] });
  for (const l of ls) while (l.groups.length < 2) l.groups.push({ name: "", units: [] });
  return ls;
}
function layerName(k) { return tidy(S.cmp.layers[k].name).slice(0, 40) || `Label ${k + 1}`; }
function groupName(l, i) { return tidy(l.groups[i].name) || `Group ${i + 1}`; }
function layersPayload() {
  return S.cmp.layers.map((l, k) => {
    const groups = {};
    l.groups.forEach((g, i) => { if (g.units.length) groups[groupName(l, i)] = (groups[groupName(l, i)] || []).concat(g.units); });
    return { name: layerName(k), groups };
  });
}
function onlyPayload() {
  const C = S.cmp, o = C.only;
  if (!o || !C.layers[o.layer] || o.layer === C.by) return null;
  return { layer: layerName(o.layer), value: o.value };
}
function cmpKey() { const o = onlyPayload(); return layerName(S.cmp.by) + (o ? ` | ${o.layer} = ${o.value}` : ""); }
// The groups that the chosen comparison would use: [{name, units, colour index}].
function chosenGroups() {
  const C = S.cmp, l = C.layers[C.by], o = C.only && C.layers[C.only.layer] && C.only.layer !== C.by ? C.only : null;
  let keep = null;
  if (o) { const ol = C.layers[o.layer], gi = ol.groups.findIndex((g, i) => groupName(ol, i) === o.value); keep = new Set(gi < 0 ? [] : ol.groups[gi].units); }
  return l.groups.map((g, i) => ({ name: groupName(l, i), named: !!tidy(g.name), i, units: keep ? g.units.filter((u) => keep.has(u)) : g.units }))
    .map((g) => ({ ...g, units: g.units.filter((u) => !(u in C.excluded)) }))
    .filter((g) => g.units.length);
}
let mapTimer = 0;
function mapChanged(redraw) {            // a well, a group or a label changed
  S.cmp.edited = true; S.cmp.fresh = new Set();
  viewChanged(redraw);
}
function viewChanged(redraw) {           // what to compare, or the plate's details, changed
  const C = S.cmp;
  C.saved = false; C.touched = true;
  const el = $("mapsaved"); if (el) el.textContent = "Saving…";
  clearTimeout(mapTimer); mapTimer = setTimeout(() => saveMap().catch(oops), 800);
  if (redraw !== false) render();
}
async function saveMap() {
  clearTimeout(mapTimer); mapTimer = 0;
  const C = S.cmp;
  if (!S.folder || !C.info) return;
  await call("save_map", { folder: S.folder.path, layers: layersPayload(), plate: C.plate, by: layerName(C.by), only: onlyPayload(), excluded: C.excluded });
  C.saved = true; S.res.map = null;
  const el = $("mapsaved"); if (el) el.textContent = "Saved";
}
async function loadCompare() {
  if (!S.folder) return;
  const C = S.cmp;
  loadHints();
  try {
    const info = await call("compare_info", { folder: S.folder.path });
    C.error = null;
    if (!C.info) {
      C.layers = layersFromInfo(info); C.layer = 0; C.active = 0; C.plate = { ...info.plate };
      C.excluded = { ...(info.excluded || {}) };
      C.by = Math.max(0, C.layers.findIndex((l) => l.name === info.by));
      const ol = info.only ? C.layers.findIndex((l) => l.name === info.only.layer) : -1;
      C.only = ol >= 0 ? { layer: ol, value: info.only.value } : null;
      C.edited = false; C.fresh = new Set(); C.results = { ...info.results };
      call("other_maps", { folder: S.folder.path }).then((o) => { C.others = o; if (S.page === "compare") render(); }).catch(() => {});
    } else for (const [k, r] of Object.entries(info.results)) if (C.results[k]) C.results[k].stale = r.stale;
    C.info = info;
  } catch (e) { C.info = null; C.error = e.message; }
  if (S.page === "compare") render();
}
function syncNames(i) {
  const C = S.cmp, l = C.layers[C.layer], name = l.groups[i].name;
  document.querySelectorAll(`[data-gname="${i}"]`).forEach((el) => { el.textContent = el.tagName === "OPTION" ? (name || `group ${i + 1}`) : name.slice(0, 8); });
}
function groupOf(unit, l) { return (l || S.cmp.layers[S.cmp.layer]).groups.findIndex((g) => g.units.includes(unit)); }
function leaveOut(units) {              // mark wells as left out of every comparison, or put them back
  const C = S.cmp, allOut = units.every((u) => u in C.excluded);
  for (const u of units) { if (allOut) delete C.excluded[u]; else if (!(u in C.excluded)) C.excluded[u] = C.outReason.trim().slice(0, 120); }
  mapChanged();
}
function paint(units) {
  const C = S.cmp, l = C.layers[C.layer], g = l.groups[C.active];
  if (C.active === "out") { leaveOut(units); return; }
  if (!g) return;
  const allIn = units.every((u) => g.units.includes(u));
  for (const other of l.groups) other.units = other.units.filter((u) => !units.includes(u));
  if (!allIn) g.units.push(...units);
  mapChanged();
}
function addLayer(name) {
  const C = S.cmp;
  let n = tidy(name) || `Label ${C.layers.length + 1}`;
  while (C.layers.some((l, k) => layerName(k).toLowerCase() === n.toLowerCase())) n += " (2)";
  C.layers.push({ name: n, groups: [{ name: "", units: [] }, { name: "", units: [] }] });
  C.layer = C.layers.length - 1; C.active = 0; C.adding = false;
  mapChanged();
}
function removeLayer(k) {
  const C = S.cmp;
  if (C.layers.length < 2) return;
  if (C.layers[k].groups.some((g) => g.units.length) && !confirm(`Remove the label "${layerName(k)}" and its groups?`)) return;
  C.layers.splice(k, 1);
  C.layer = Math.min(C.layer, C.layers.length - 1); C.active = 0;
  C.by = C.by === k ? 0 : C.by > k ? C.by - 1 : C.by;
  C.only = !C.only || C.only.layer === k ? null : { ...C.only, layer: C.only.layer > k ? C.only.layer - 1 : C.only.layer };
  mapChanged();
}
function useOtherMap(path) {
  const C = S.cmp, o = (C.others || []).find((x) => x.path === path), has = new Set(C.info.kind === "wells" ? C.info.wells : C.info.recordings);
  if (!o) return;
  if (C.layers.some((l) => l.groups.some((g) => g.units.length)) && !confirm(`Replace this plate's map with the one of "${o.name}"?`)) return;
  C.layers = layersFromInfo({ layers: o.layers.map((l) => ({ name: l.name,
    groups: Object.fromEntries(Object.entries(l.groups).map(([g, us]) => [g, us.filter((u) => has.has(u))])) })) });
  C.layer = 0; C.active = 0; C.by = 0; C.only = null;
  const missing = new Set(o.layers.flatMap((l) => Object.values(l.groups).flat()).filter((u) => !has.has(u)));
  toast(`Copied the map of "${o.name}".` + (missing.size ? ` ${plural(missing.size, "well")} of that plate ${missing.size === 1 ? "is" : "are"} not on this one and ${missing.size === 1 ? "was" : "were"} left out.` : ""));
  mapChanged();
}
async function runCompare() {
  const C = S.cmp, groups = chosenGroups();
  if (groups.some((g) => !g.named)) { toast("Give every group a name first, for example WT and KCNT1.", true); return; }
  C.busy = true; render();
  try {
    clearTimeout(mapTimer); mapTimer = 0;
    const key = cmpKey();
    const res = await call("compare", { folder: S.folder.path, groups: null, layers: layersPayload(), by: layerName(C.by), only: onlyPayload(), plate: C.plate, excluded: C.excluded });
    C.results[res.key || key] = res; C.fresh.add(res.key || key); C.saved = true; S.res.map = null;
  } catch (e) { oops(e); }
  C.busy = false; render();
}
const pText = (p) => p == null ? "" : p < 0.001 ? "p < 0.001" : "p = " + p.toFixed(3);
function clumpWords(c) {
  const [a, b] = c.groups, ma = c.means[a][HEAD_CLUMP], mb = c.means[b][HEAD_CLUMP];
  if (ma == null || mb == null) return [h("p", { class: "muted" }, "Too few wells have a usable picture to compare how clumped the groups are.")];
  const out = [h("p", {}, `On average, ${Math.round(ma)}% of the cells sit in clumps in `, h("b", {}, a), ` and ${Math.round(mb)}% in `, h("b", {}, b),
    c.p != null ? ` (${pText(c.p)}).` : " (not tested: fewer than 3 wells in a group).")];
  if (c.corrected) {
    const d = c.corrected.difference;
    out.push(h("p", { class: "muted" }, "Wells with more cells in view clump more, whatever the group. Compared at equal crowding, ",
      h("b", {}, b), ` is ${Math.abs(d).toFixed(0)} percentage ${Math.abs(d).toFixed(0) === "1" ? "point" : "points"} ${d >= 0 ? "higher" : "lower"} than `, h("b", {}, a), ` (${pText(c.corrected.p)}). That is the fairer of the two comparisons.`));
  }
  return out;
}
function comparePage() {
  const C = S.cmp, info = C.info;
  if (!S.folder) return needFolder("Choose a folder you have analyzed, or try the example movies.");
  if (C.error) return h("div", { class: "card empty" }, h("h2", {}, "Nothing to compare yet"), h("p", {}, C.error),
    h("button", { class: "btn primary", onclick: () => go("analyze") }, "Analyze my movies"));
  if (!info) return skel("cards", "Reading the results…");
  const col = (i) => info.colours[i % info.colours.length];
  const wells = info.kind === "wells", unit = wells ? "well" : "recording";
  const L = C.layers[C.layer];
  const nOut = Object.keys(C.excluded).length;
  const out = [h("h1", {}, "Compare my groups"),
    h("p", { class: "sub" }, wells
      ? `${plural(info.wells.length, "well")} analyzed.` + (info.pooled ? ` They were filmed as ${info.n_recordings} recordings (several places per well); the recordings of a well are combined, so each well counts once.` : "")
      : `${plural(info.recordings.length, "recording")} analyzed. Their names are not plate wells (like B02), so each recording counts as one sample.`)];
  if (info.left_out.length) out.push(h("div", { class: "note" }, "Left out, because their names are not wells: " + info.left_out.join(", ")));

  // 1. the plate map
  const tabs = h("div", { class: "tabs" },
    C.layers.map((l, k) => h("button", { class: "tab" + (k === C.layer ? " on" : ""), "aria-pressed": String(k === C.layer), onclick: () => { C.layer = k; C.active = 0; C.adding = false; render(); } },
      layerName(k), h("span", { class: "count" }, String(l.groups.filter((g) => g.units.length).length || "")))),
    C.layers.length < info.max_layers ? h("button", { class: "tab add" + (C.adding ? " on" : ""), title: "Describe the wells in one more way, for example by coating",
      onclick: () => { C.adding = !C.adding; render(); } }, "+ Add a label") : null);
  const adding = C.adding ? h("div", { class: "addlabel" }, h("span", { class: "muted" }, "What else differs between the wells?"),
    LABEL_IDEAS.filter((n) => !C.layers.some((l, k) => layerName(k).toLowerCase() === n.toLowerCase())).map((n) =>
      h("button", { class: "btn small", onclick: () => addLayer(n) }, n)),
    h("input", { type: "text", id: "newlabel", placeholder: "or type your own", maxlength: "40", style: { width: "150px" },
      onkeydown: (e) => { if (e.key === "Enter" && tidy(e.target.value)) addLayer(e.target.value); } }),
    h("button", { class: "btn small", onclick: () => { const v = $("newlabel").value; if (tidy(v)) addLayer(v); } }, "Add")) : null;

  const groupsBox = h("div", { class: "groups" },
    h("label", { class: "labelname" }, h("span", { class: "faint" }, "This label is called"),
      h("input", { type: "text", value: L.name, maxlength: "40", oninput: (e) => { L.name = e.target.value; mapChanged(false); },
        onchange: () => { if (!tidy(L.name)) L.name = `Label ${C.layer + 1}`; render(); } })),
    L.groups.map((g, i) => h("div", { class: "group" + (i === C.active ? " on" : ""), onclick: (e) => { if (e.target.tagName !== "INPUT" && C.active !== i) { C.active = i; render(); } } },
      h("span", { class: "sw", style: { background: col(i) } }),
      h("input", { type: "text", placeholder: C.layer === 0 ? (i === 0 ? "name, e.g. WT" : i === 1 ? "name, e.g. KCNT1" : "name") : "name of this group", value: g.name,
        onfocus: () => { if (C.active !== i) { C.active = i; document.querySelectorAll(".group").forEach((el, k) => el.classList.toggle("on", k === i)); } },
        oninput: (e) => { g.name = e.target.value; mapChanged(false); syncNames(i); } }),
      h("span", { class: "faint" }, String(g.units.length)),
      L.groups.length > 2 ? h("button", { class: "x", title: "Remove this group", "aria-label": "Remove this group", onclick: (e) => { e.stopPropagation(); L.groups.splice(i, 1); if (C.active !== "out") C.active = Math.min(C.active, L.groups.length - 1); mapChanged(); } }, "×") : null)),
    L.groups.length < 4 ? h("button", { class: "btn link", style: { textAlign: "left" }, onclick: () => { L.groups.push({ name: "", units: [] }); C.active = L.groups.length - 1; render(); } }, "+ Add a group") : null,
    h("div", { class: "row", style: { gap: "14px", marginTop: "2px" } },
      L.groups.some((g) => g.units.length) ? h("button", { class: "btn link", onclick: () => { for (const g of L.groups) g.units = []; mapChanged(); } }, "Empty this label") : null,
      C.layers.length > 1 ? h("button", { class: "btn link", style: { color: "var(--bad)" }, onclick: () => removeLayer(C.layer) }, "Remove this label") : null),
    h("div", { class: "group out" + (C.active === "out" ? " on" : ""), title: "A well that went wrong: out of focus, no cells, a bubble…",
      onclick: (e) => { if (!["INPUT", "BUTTON"].includes(e.target.tagName) && C.active !== "out") { C.active = "out"; render(); } } },
      h("span", { class: "sw out" }, "×"), h("div", { class: "grow" }, h("b", {}, "Leave out"), h("div", { class: "faint" }, `a ${unit} that went wrong`)),
      h("span", { class: "faint" }, String(nOut))),
    C.active === "out" ? h("div", { class: "outbox" },
      h("div", { class: "faint" }, wells ? "Say why, then click the wells. Click one again to put it back." : "Say why, then press Leave out next to a recording."),
      h("input", { type: "text", value: C.outReason, maxlength: "120", placeholder: "why? e.g. out of focus", oninput: (e) => { C.outReason = e.target.value; } }),
      h("div", { class: "row", style: { gap: "6px", flexWrap: "wrap" } }, OUT_REASONS.map((r) => h("button", { class: "btn small" + (C.outReason === r ? " primary" : ""), onclick: () => { C.outReason = r; render(); } }, r)))) : null);

  // What a well is under every label, for the tooltip.
  const HU = (S.hints && S.hints.data && S.hints.data.units) || {};
  const hintLines = (u) => (HU[u] || []).map((x) => (x.rec !== u ? x.rec + ": " : "") + x.words);
  const allOf = (u) => C.layers.map((l, k) => { const gi = groupOf(u, l); return gi < 0 ? null : `${layerName(k)}: ${groupName(l, gi)}`; }).filter(Boolean);
  let picker;
  if (wells) {
    const has = new Set(info.wells);
    picker = h("table", { class: "plate" },
      h("tr", {}, h("th", {}), info.cols.map((c) => h("th", { title: "Put this whole column in the group", onclick: () => paint(info.wells.filter((w) => w.slice(1) === c)) }, c))),
      info.rows.map((r) => h("tr", {}, h("th", { title: "Put this whole row in the group", onclick: () => paint(info.wells.filter((w) => w[0] === r)) }, r),
        info.cols.map((c) => {
          const w = r + c, gi = groupOf(w);
          if (!has.has(w)) return h("td", {}, h("div", { class: "well none" }, "·"));
          const off = w in C.excluded;
          return h("td", {}, h("button", { class: "well has" + (gi >= 0 ? " in" : "") + (off ? " out" : ""), style: gi >= 0 ? { background: col(gi) } : {},
            title: [w, ...allOf(w), off ? `Left out of every comparison: ${C.excluded[w] || "no reason given"}` : null, ...hintLines(w)].filter(Boolean).join("\n"), onclick: () => paint([w]) },
            h("span", {}, w), gi >= 0 ? h("span", { "data-gname": gi, style: { fontWeight: 500, fontSize: "11px" } }, L.groups[gi].name.slice(0, 8)) : null,
            HU[w] && !off ? h("i", { class: "flag" }, "!") : null));
        }))));
  } else {
    picker = h("table", { class: "t", style: { maxWidth: "520px" } }, info.recordings.map((rid) => {
      const gi = groupOf(rid);
      return h("tr", {}, h("td", {}, rid), h("td", {}, h("select", { onchange: (e) => {
        for (const g of L.groups) g.units = g.units.filter((u) => u !== rid);
        if (e.target.value !== "") L.groups[+e.target.value].units.push(rid);
        mapChanged();
      } }, h("option", { value: "", selected: gi < 0 }, "left out"),
        L.groups.map((g, i) => h("option", { value: i, selected: gi === i, "data-gname": i }, g.name || `group ${i + 1}`)))),
        h("td", {}, h("button", { class: "btn link", onclick: () => leaveOut([rid]) }, rid in C.excluded ? "Put back" : "Leave out")));
    }));
  }
  const look = Object.keys(HU).filter((u) => (wells ? info.wells : info.recordings).includes(u)).sort();
  const lookBox = look.length ? h("div", { class: "outlist looklist" },
    h("div", {}, h("b", {}, `Worth a look before you compare (${look.length})`),
      h("span", { class: "faint" }, "  Hints, not verdicts: open the " + unit + ", look, then decide. Nothing is left out unless you say so.")),
    look.map((u) => { const off = u in C.excluded, first = HU[u].find((x) => x.reason);
      return h("div", { class: "lookrow" }, h("span", { class: "chip warn" }, u),
        h("div", { class: "grow" }, HU[u].map((x) => h("div", { class: "muted selectable" }, x.rec !== u ? h("b", {}, x.rec + ": ") : null, x.words))),
        h("button", { class: "btn link", onclick: () => { S.res.mode = "one"; S.res.rec = HU[u][0].rec; S.res.data = null; go("results"); } }, "Look at it"),
        off ? h("span", { class: "faint" }, "left out") : first ? h("button", { class: "btn small", title: `Leaves ${u} out of every comparison, with the reason "${first.reason}". You can put it back.`,
          onclick: () => { C.excluded[u] = first.reason; mapChanged(); } }, "Leave out") : null); })) : null;
  const others = (C.others || []).filter((o) => wells);
  out.push(h("div", { class: "card" },
    h("div", { class: "row" }, h("h2", { class: "grow" }, h("span", { class: "stepn" }, "1"), wells ? "What is in each well?" : "What is each recording?"),
      h("span", { class: "faint", id: "mapsaved" }, C.touched ? (C.saved ? "Saved" : "Saving…") : "")),
    h("p", { class: "muted" }, wells
      ? "Name your groups on the right. Click a group, then click its wells. Click a row letter or a column number to take a whole row or column. Click a well again to leave it out."
      : "Name your groups on the right, then choose a group for each recording.",
      C.layers.length === 1 ? " If the wells differ in a second way too, for example the coating they grow on, add a label for it." : ""),
    tabs, adding,
    h("div", { class: "row", style: { alignItems: "flex-start", gap: "28px", marginTop: "12px" } }, h("div", { style: { overflowX: "auto" } }, picker), groupsBox),
    lookBox,
    nOut ? h("div", { class: "outlist" }, h("b", {}, `Left out of every comparison (${nOut})`),
      h("span", { class: "faint" }, "  They stay in the plate map and in the Excel file's notes, with the reason."),
      Object.keys(C.excluded).sort().map((u) => h("div", { class: "row" }, h("span", { class: "chip warn" }, u),
        h("input", { type: "text", value: C.excluded[u], maxlength: "120", placeholder: "why?", style: { flex: "1", maxWidth: "360px" },
          oninput: (e) => { C.excluded[u] = e.target.value; mapChanged(false); } }),
        h("button", { class: "btn link", onclick: () => leaveOut([u]) }, "Put back")))) : null,
    others.length ? h("div", { class: "row", style: { marginTop: "12px" } }, h("span", { class: "muted" }, "Same layout as a plate you did before?"),
      h("select", { onchange: (e) => { const v = e.target.value; e.target.value = ""; if (v) useOtherMap(v); } },
        h("option", { value: "" }, "Copy the map of…"), others.map((o) => h("option", { value: o.path, title: o.words }, o.name)))) : null,
    h("details", { style: { marginTop: "14px" }, open: C.plateOpen, ontoggle: (e) => { C.plateOpen = e.target.open; } },
      h("summary", {}, "About this plate (optional)" + (Object.values(C.plate).some(Boolean) ? "  ✓" : "")),
      h("p", { class: "muted", style: { margin: "8px 0 0" } }, "Kept with the results and printed on the report and in the Excel file, so you still know later which plate this was."),
      h("div", { class: "form2" }, info.plate_fields.map(([k, words]) => h("label", { class: "field" }, words,
        h("input", { type: k === "filmed" ? "date" : "text", value: C.plate[k] || "", style: { width: "100%" },
          placeholder: { batch: "e.g. differentiation of 3 November", age: "e.g. 40", notes: "anything worth remembering" }[k] || "",
          oninput: (e) => { C.plate[k] = e.target.value; viewChanged(false); } })))))));

  // 2. what to compare
  const chosen = chosenGroups();
  const onlyOptions = [];
  C.layers.forEach((l, k) => { if (k !== C.by) l.groups.forEach((g, i) => { if (g.units.length) onlyOptions.push({ layer: k, value: groupName(l, i), words: `only where ${layerName(k)} is ${groupName(l, i)}` }); }); });
  const onlyNow = C.only && C.only.layer !== C.by ? onlyOptions.findIndex((o) => o.layer === C.only.layer && o.value === C.only.value) : -1;
  out.push(h("div", { class: "card" },
    h("h2", {}, h("span", { class: "stepn" }, "2"), "What do you want to compare?"),
    C.layers.length > 1 || onlyOptions.length ? h("div", { class: "row", style: { margin: "10px 0 4px" } },
      h("label", {}, "The groups of ", h("select", { onchange: (e) => { C.by = +e.target.value; if (C.only && C.only.layer === C.by) C.only = null; viewChanged(); } },
        C.layers.map((l, k) => h("option", { value: k, selected: k === C.by }, layerName(k))))),
      onlyOptions.length ? h("label", {}, "on ", h("select", { onchange: (e) => { const o = onlyOptions[+e.target.value]; C.only = o ? { layer: o.layer, value: o.value } : null; viewChanged(); } },
        h("option", { value: -1, selected: onlyNow < 0 }, "every " + unit), onlyOptions.map((o, i) => h("option", { value: i, selected: i === onlyNow }, o.words)))) : null) : null,
    h("div", { class: "row", style: { margin: "10px 0 14px", gap: "8px" } },
      chosen.length ? chosen.map((g) => h("span", { class: "gchip" }, h("i", { style: { background: col(g.i) } }), g.name, h("span", { class: "faint" }, plural(g.units.length, unit))))
        : h("span", { class: "muted" }, onlyNow >= 0 ? "No group has wells there." : `No ${unit} is in a group yet.`)),
    h("div", { class: "row" },
      h("button", { class: "btn primary big", disabled: C.busy || chosen.length < 2, onclick: runCompare },
        C.busy ? [h("span", { class: "spin" }), "Comparing…"] : "Compare"),
      h("div", { class: "grow muted" }, chosen.length < 2 ? `Put ${unit}s in at least two groups to compare them.`
        : chosen.length > 2 ? `The graphs and the test compare the first two groups. The Excel file lists all ${chosen.length}.`
        : chosen.some((g) => g.units.length < 3) ? "A group with fewer than 3 wells is shown but not tested: a test needs at least 3." : "Takes up to a minute for a full plate."))));

  // 3. the comparison
  const key = cmpKey(), res = C.results[key];
  const made = Object.keys(C.results).filter((k) => k !== key);
  if (res) {
    const card = h("div", { class: "card" });
    card.append(h("div", { class: "row", style: { marginBottom: "10px" } },
      h("h2", { class: "grow" }, h("span", { class: "stepn" }, "3"), "The comparison",
        h("span", { class: "faint", style: { fontWeight: 400 } }, `  ${res.names.map((n, i) => `${n}: ${res.counts[i]}`).join(" · ")}` + (res.only ? ` · only ${res.only.layer} ${res.only.value}` : "") + ` · made ${res.made}`)),
      h("button", { class: "btn", onclick: () => call("open", { path: res.workbook }).catch(oops) }, "Open the Excel file"),
      h("button", { class: "btn", onclick: makeReport, title: "One page with every recording and the comparison, to print or share" }, "Make a report"),
      h("button", { class: "btn", onclick: openMethods, title: "What was done to these movies and how the groups were compared, written out for a paper's methods section" }, "Methods text"),
      C.info && C.info.kind === "wells" ? h("button", { class: "btn", onclick: () => openSlides(res.workbook, `${S.folder.name}: ${res.names.join(" against ")}`), title: "The graphs at slide size" }, "Slides and figures") : null,
      h("button", { class: "btn", onclick: () => call("open", { path: res.workbook.replace(/[\\/][^\\/]+$/, "") }).catch(oops) }, "Open its folder")));
    if (C.edited && !C.fresh.has(key)) card.append(h("div", { class: "note warn" }, "You changed the plate map since this comparison. Press Compare to update it."));
    if (res.stale) card.append(h("div", { class: "note warn" }, "The movies were analyzed again after this comparison was made. Press Compare to update it."));
    for (const w of res.warnings) card.append(h("div", { class: "note warn" }, w));
    if (res.excluded && Object.keys(res.excluded).length) card.append(h("div", { class: "note" }, h("b", {}, "Left out on purpose: "), outWords(res.excluded) + "."));
    const pic = (g) => h("figure", {}, h("figcaption", {}, g.title), h("img", { src: "/picture?file=" + encodeURIComponent(g.file) + "&t=" + encodeURIComponent(res.made), alt: g.title }));
    if (res.graphs.length) {
      card.append(h("div", { class: "graphs" }, res.graphs.map(pic)));
      card.append(h("p", { style: { marginTop: "14px" } }, h("b", {}, "How to read a graph. "), "Each dot is one well. The thick line is the group's average. The p-value says how easily chance alone could give a difference this big: smaller means harder to explain by chance, and below 0.05 is the usual cut-off."));
      card.append(h("p", { class: "muted" }, "With jGCaMP8, how often cells fired is an estimate: one bright flash can count as several firings. This is one plate: wells on the same plate share the same cells and the same day, so repeat it on other plates before you rely on a difference. Many measures are tested at once, so one small p-value on its own can be luck."));
    }
    if (res.clumping) {
      const g = res.clump_graphs || [];
      card.append(h("div", { class: "subhead" }, h("h3", {}, "How clumped the cells are"),
        h("span", { class: "faint" }, "from each movie's average picture; it says how the cells sit, not how they fire")),
        h("div", { class: "clumprow" }, g[0] ? h("div", { class: "graphs one" }, pic(g[0])) : null, h("div", {}, clumpWords(res.clumping),
          S.folder.example ? h("p", { class: "muted" }, "The pretend movies draw their cells close together in a small picture, so nearly everything counts as clumped here. Real wells give a wider range.") : null,
          h("p", { class: "faint" }, "A clump is a patch of at least 1500 µm² (about 6 to 10 cells) packed tight. Look at the red patches under \"Look at the cells\" before you trust a surprising number. Tuned on 10X pictures; 20X numbers are rougher."))));
      if (g.length > 1) card.append(h("details", {}, h("summary", {}, `The other clumping graphs (${g.length - 1})`),
        h("div", { class: "graphs small", style: { marginTop: "10px" } }, g.slice(1).map(pic))));
    }
    if (res.more_graphs.length) card.append(h("details", { style: { marginTop: "8px" } }, h("summary", {}, `All the other graphs (${res.more_graphs.length})`),
      h("div", { class: "graphs small", style: { marginTop: "10px" } }, res.more_graphs.map(pic))));
    for (const t of res.tables) card.append(h("h3", { style: { margin: "14px 0 6px" } }, t.title),
      h("div", { style: { overflowX: "auto" } }, h("table", { class: "t selectable" }, h("tr", {}, t.head.map((x) => h("th", {}, x))),
        t.rows.map((r) => h("tr", {}, r.map((v, i) => h("td", { class: i ? "num" : "" }, v)))))));
    out.push(card);
    out.push(methodsPanel());
    out.push(slidePanel());
  }
  if (made.length) out.push(h("div", { class: "card flat" }, h("h3", {}, res ? "Other comparisons of this plate" : "Comparisons you made before"),
    h("table", { class: "t", style: { marginTop: "6px" } }, made.map((k) => { const r = C.results[k];
      return h("tr", { class: "click", onclick: () => {
        const by = C.layers.findIndex((l, i) => layerName(i) === r.by), ol = r.only ? C.layers.findIndex((l, i) => layerName(i) === r.only.layer) : -1;
        if (by < 0) { call("open", { path: r.workbook }).catch(oops); return; }
        C.by = by; C.only = ol >= 0 ? { layer: ol, value: r.only.value } : null; viewChanged();
      } }, h("td", {}, h("b", {}, r.by || "Group"), r.only ? ` · only ${r.only.layer} ${r.only.value}` : " · every " + unit),
        h("td", { class: "muted" }, r.names.map((n, i) => `${n}: ${r.counts[i]}`).join(" · ")), h("td", { class: "faint" }, "made " + r.made)); }))));
  return out;
}

// ── Comparisons where every sample has a partner: plates, and before/after ──
const num3 = (v, pct) => v == null ? "–" : (Math.abs(v) >= 100 ? Math.round(v) : +(+v).toPrecision(3)) + (pct ? "%" : "");
const signed = (v, pct) => v == null ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "") + num3(Math.abs(v), false) + (pct ? " points" : "");
const pWords = (t) => t.p != null ? (t.p < 0.001 ? "p < 0.001" : "p = " + t.p.toFixed(3)) : (t.why || "").replace(/^not tested: /, "no test: ");
const pChip = (t) => t.p == null ? null : h("span", { class: "chip " + (t.p < 0.05 ? "good" : "") }, t.p < 0.05 ? "unlikely to be chance" : "could be chance");
function graphPic(g, made) {
  return h("figure", {}, h("figcaption", {}, g.title), g.file
    ? h("img", { src: "/picture?file=" + encodeURIComponent(g.file) + "&t=" + encodeURIComponent(made || ""), alt: g.title }) : null);
}
async function loadPaired() {
  const P = S.pair;
  try {
    P.info = await call("paired_info");
    const have = new Set(P.info.folders.map((f) => f.path));
    P.plates = P.plates.filter((p) => have.has(p));
    const here = S.folder && have.has(S.folder.path) ? S.folder.path : null;
    if (!P.plates.length && here && pairFolder(here).layers.length) P.plates = [here];
    for (const q of P.points) if (q.path && !have.has(q.path)) q.path = null;
    if (P.points.length === 2 && !P.points[0].path && !P.points[1].path) {      // start from the open folder
      P.points[1].path = here;
      P.points[0].path = S.folder && S.folder.whole && have.has(S.folder.whole) ? S.folder.whole : null;
    }
  } catch (e) { oops(e); }
  if (S.page === "across" || S.page === "change") render();
}
const pairFolder = (path) => (S.pair.info ? S.pair.info.folders : []).find((f) => f.path === path);
async function addPairFolder() {
  try {
    const path = await pickFolder();
    if (!path) return;
    await call("folder", { folder: path });        // the app now knows this folder
    await loadPaired();
    const f = pairFolder(path);
    if (!f) toast("That folder has no finished results yet. Analyze its movies first.", true);
    else if (S.page === "across" && f.layers.length && !S.pair.plates.includes(path)) { S.pair.plates.push(path); render(); }
  } catch (e) { oops(e); }
}
// The labels (and their groups) that the chosen plates have in common, compared without capitals.
function sharedLabels(folders) {
  const count = new Map();
  for (const f of folders) for (const l of f.layers) {
    const k = l.name.toLowerCase();
    if (!count.has(k)) count.set(k, { name: l.name, n: 0, groups: new Map() });
    const e = count.get(k); e.n += 1;
    for (const g of Object.keys(l.groups)) e.groups.set(g.toLowerCase(), g);
  }
  return [...count.values()];
}
async function runAcross() {
  const P = S.pair;
  P.busy = true; P.res = null; render();
  try { P.res = await call("across", { folders: P.plates, by: P.by, only: P.only }); S.slides = newSlides(); await loadPaired(); }
  catch (e) { oops(e); }
  P.busy = false; render();
}
async function runChange() {
  const P = S.pair;
  P.cbusy = true; P.cres = null; render();
  try { P.cres = await call("series", { points: P.points.map((q) => ({ folder: q.path, label: q.label })), by: P.cby || null, only: null }); S.slides = newSlides(); await loadPaired(); }
  catch (e) { oops(e); }
  P.cbusy = false; render();
}
function pairedButtons(res) {
  return [h("button", { class: "btn", onclick: () => call("open", { path: res.workbook }).catch(oops) }, "Open the Excel file"),
    h("button", { class: "btn", onclick: () => openSlides(res.figures, res.title) }, "Slides and figures"),
    h("button", { class: "btn", onclick: () => call("open", { path: res.folder }).catch(oops) }, "Open its folder")];
}
function savedList(list, current, show, words) {
  const rest = list.filter((r) => !current || r.folder !== current.folder);
  if (!rest.length) return null;
  return h("div", { class: "card flat" }, h("h3", {}, current ? "Other comparisons you made" : "Comparisons you made before"),
    h("table", { class: "t", style: { marginTop: "6px" } }, rest.map((r) =>
      h("tr", { class: "click", onclick: () => show(r) }, h("td", {}, h("b", {}, words(r))), h("td", { class: "faint" }, "made " + r.made)))));
}

function acrossPage() {
  const P = S.pair;
  const out = [h("h1", {}, "Compare across plates"),
    h("p", { class: "sub" }, "The same groups on several plates. Each plate counts once, so a difference only stands if it shows up plate after plate.")];
  if (!P.info) return [...out, skel("cards", "Looking for analyzed plates…")];
  const folders = P.info.folders;
  const pick = h("div", { class: "card" }, h("h2", {}, h("span", { class: "stepn" }, "1"), "Which plates?"),
    h("p", { class: "muted" }, "Plates that were analyzed on this computer and have a plate map. Repeats should be separate batches of cells: plates made from one batch share whatever was particular about that batch."));
  if (!folders.length) pick.append(h("div", { class: "note" }, "No analyzed folder yet. Analyze a plate first."));
  pick.append(h("div", { class: "qlist" }, folders.map((f) => {
    const on = P.plates.includes(f.path), mapped = f.layers.length > 0;
    return h("label", { class: "qrow pickrow" + (on ? " on" : "") + (mapped ? "" : " off") },
      h("input", { type: "checkbox", checked: on, disabled: !mapped, onchange: (e) => {
        P.plates = e.target.checked ? [...P.plates, f.path] : P.plates.filter((p) => p !== f.path); P.res = null; render(); } }),
      h("div", { class: "grow" }, h("b", {}, f.name), f.example ? h("span", { class: "chip", style: { marginLeft: "8px" } }, "pretend movies") : null,
        f.trimmed != null ? h("span", { class: "chip warn", style: { marginLeft: "8px" } }, `first ${f.trimmed} s left out`) : null,
        h("div", { class: "faint" }, mapped ? f.layers.map((l) => `${l.name}: ${Object.keys(l.groups).join(", ")}`).join("  ·  ") : "No plate map yet, so the program does not know its groups.",
          f.details ? `  ·  ${f.details}` : "")),
      mapped ? null : h("button", { class: "btn link", onclick: (e) => { e.preventDefault(); openFolder(f.path, "compare").catch(oops); } }, "Say what is in each well"));
  })));
  pick.append(h("div", { class: "row", style: { marginTop: "12px" } },
    h("button", { class: "btn", onclick: addPairFolder }, "Add another analyzed folder…"),
    h("div", { class: "grow faint" }, "The list holds the folders you opened most recently.")));
  out.push(pick);

  const chosen = P.plates.map(pairFolder).filter(Boolean);
  const labels = sharedLabels(chosen).filter((l) => l.n >= 2 || chosen.length < 2);
  if (!labels.some((l) => l.name === P.by)) P.by = labels.length ? labels[0].name : null;
  const others = labels.filter((l) => l.name !== P.by);
  if (P.only && !others.some((l) => l.name === P.only.layer && [...l.groups.values()].includes(P.only.value))) P.only = null;
  const what = h("div", { class: "card" }, h("h2", {}, h("span", { class: "stepn" }, "2"), "Compare what?"));
  if (chosen.length < 2) what.append(h("p", { class: "muted" }, "Tick at least two plates above. Three or more are needed for a test."));
  else if (!labels.length) what.append(h("div", { class: "note warn" }, "These plates have no label in common. Give the plate maps the same label name (for example Genotype) and the same group names."));
  else {
    what.append(h("div", { class: "row" },
      h("span", {}, "Compare the groups of"),
      h("select", { onchange: (e) => { P.by = e.target.value; P.only = null; P.res = null; render(); } },
        labels.map((l) => h("option", { value: l.name, selected: l.name === P.by }, l.name))),
      others.length ? [h("span", {}, "on"),
        h("select", { onchange: (e) => { const [l, v] = e.target.value.split("\u0001"); P.only = l ? { layer: l, value: v } : null; P.res = null; render(); } },
          h("option", { value: "", selected: !P.only }, "every well"),
          others.flatMap((l) => [...l.groups.values()].map((g) => h("option", { value: l.name + "\u0001" + g, selected: P.only && P.only.layer === l.name && P.only.value === g }, `only wells where ${l.name} is ${g}`))))] : null));
    const lab = labels.find((l) => l.name === P.by);
    what.append(h("table", { class: "t", style: { margin: "12px 0" } }, chosen.map((f) => {
      const l = f.layers.find((x) => x.name.toLowerCase() === lab.name.toLowerCase());
      return h("tr", {}, h("td", {}, h("b", {}, f.name)),
        h("td", { class: "muted" }, l ? Object.entries(l.groups).map(([g, us]) => `${g}: ${plural(us.length, f.kind === "wells" ? "well" : "recording")}`).join("  ·  ") : h("span", { class: "chip warn" }, `no label called ${lab.name}`))); })));
    what.append(h("div", { class: "row" },
      h("button", { class: "btn primary big", disabled: P.busy, onclick: runAcross }, P.busy ? [h("span", { class: "spin" }), "Comparing…"] : `Compare ${chosen.length} plates`),
      h("div", { class: "grow muted" }, chosen.length < 3 ? "With two plates there is no test, only whether the difference points the same way on both. A test needs three." : "A plate's number for a group is the average of that group's wells on that plate.")));
  }
  out.push(what);

  const res = P.res;
  if (res) {
    const [ga, gb] = res.groups;
    const card = h("div", { class: "card" }, h("div", { class: "row", style: { marginBottom: "10px", flexWrap: "wrap" } },
      h("h2", { class: "grow", style: { minWidth: "260px" } }, h("span", { class: "stepn" }, "3"), "Across the plates",
        h("span", { class: "faint", style: { fontWeight: 400 } }, `  ${res.plates.length} plates · ${res.groups.join(" · ")}` + (res.only ? ` · only ${res.only.layer} ${res.only.value}` : "") + ` · made ${res.made}`)),
      pairedButtons(res)));
    for (const w of res.warnings) card.append(h("div", { class: "note warn" }, w));
    for (const w of res.notes) card.append(h("div", { class: "note" }, w));
    const sentence = (t, pct) => {
      const where = t.n === 0 ? "No plate has both groups."
        : t.up === t.n ? `${t.b} is higher than ${t.a} on ${t.n === 2 ? "both" : "all " + t.n} plates.`
        : t.down === t.n ? `${t.b} is lower than ${t.a} on ${t.n === 2 ? "both" : "all " + t.n} plates.`
        : t.up + t.down === 0 ? `${t.a} and ${t.b} are the same on every plate.`
        : `${t.b} is higher than ${t.a} on ${t.up} of ${t.n} plates and lower on ${t.down}.`;
      return [h("b", {}, where), t.n ? ` On average ${num3(t.mean_a, pct)} for ${t.a} and ${num3(t.mean_b, pct)} for ${t.b}. ` : " ",
        h("span", { class: "muted" }, pWords(t) + " "), pChip(t)];
    };
    card.append(h("div", { class: "graphs" }, res.headline.map((g) => h("div", {}, graphPic(g, res.made),
      h("p", { class: "gwords" }, sentence(g.pairs[0], g.pct))))));
    card.append(h("p", { style: { marginTop: "14px" } }, h("b", {}, "How to read a graph. "), "Each line is one plate: it joins that plate's average for each group. Lines that all slope the same way mean the plates agree. The thick bars are the averages of the plates."),
      h("p", { class: "muted" }, "The test asks whether the plate-by-plate differences could come from chance. With three or four plates it only picks up differences that are large and point the same way every time, so read the directions first. Many measures are tested at once, so one small p-value among many is weak evidence. The Excel file has every pair of groups and the strict correction."));
    const all = [...res.headline, ...res.more];
    card.append(h("details", { style: { marginTop: "8px" } }, h("summary", {}, `Every measure (${all.length})`),
      h("div", { style: { overflowX: "auto" } }, h("table", { class: "t selectable", style: { marginTop: "8px" } },
        h("tr", {}, ["Measure", ga, gb, `${gb} − ${ga}`, `${gb} higher on`, "Test"].map((x) => h("th", {}, x))),
        all.map((g) => { const t = g.pairs[0]; return h("tr", {}, h("td", {}, g.measure), h("td", { class: "num" }, num3(t.mean_a, g.pct)),
          h("td", { class: "num" }, num3(t.mean_b, g.pct)), h("td", { class: "num" }, signed(t.diff, g.pct)),
          h("td", { class: "num" }, t.n ? `${t.up} of ${t.n}` : "–"), h("td", { class: "muted" }, pWords(t))); }))),
      res.more.some((g) => g.file) ? h("div", { class: "graphs small", style: { marginTop: "12px" } }, res.more.filter((g) => g.file).map((g) => graphPic(g, res.made))) : null));
    out.push(card);
    out.push(slidePanel());
  }
  out.push(savedList(P.info.plates, res, (r) => { P.res = r; P.plates = (r.folders || []).filter(pairFolder); P.by = r.by; P.only = r.only || null; S.slides = newSlides(); render(); },
    (r) => `${r.by}` + (r.only ? ` (only ${r.only.layer} ${r.only.value})` : "") + `: ${(r.plates || []).join(", ")}`));
  return out;
}

function changePage() {
  const P = S.pair;
  const out = [h("h1", {}, "Before and after"),
    h("p", { class: "sub" }, "The same wells filmed two or more times: before and after a drug or a medium change, or day after day. Each well is compared with itself.")];
  if (!P.info) return [...out, skel("cards", "Looking for analyzed folders…")];
  const folders = P.info.folders, pts = P.points, two = pts.length === 2;
  const taken = (k) => pts.filter((q, j) => j !== k && q.path).map((q) => q.path);
  const nameOf = (k) => two ? ["Before", "After"][k] : `Time ${k + 1}`;
  const pick = h("div", { class: "card" }, h("h2", {}, h("span", { class: "stepn" }, "1"), two ? "Which two folders?" : "Which folders, in order of time?"),
    h("p", { class: "muted" }, "Film the plate, treat it, film it again into a second folder, and analyze both. Wells are matched by name: B02 with B02. For a series of days, add a time point for each day, earliest first."),
    h("div", { class: "points" }, pts.map((q, k) => h("div", { class: "point" },
      h("span", { class: "stepn small" }, String(k + 1)),
      h("input", { type: "text", value: q.label, maxlength: "16", placeholder: nameOf(k), title: "A short name for this time point, for the graphs", style: { width: "120px" },
        oninput: (e) => { q.label = e.target.value; P.cres = null; } }),
      h("select", { class: "grow", onchange: (e) => { q.path = e.target.value || null; P.cres = null; render(); } },
        h("option", { value: "", selected: !q.path }, "Choose a folder…"),
        folders.map((f) => h("option", { value: f.path, selected: f.path === q.path, disabled: taken(k).includes(f.path) }, f.name + (f.where ? `   (in ${f.where.split(/[\\/]/).pop()})` : "")))),
      pts.length > 2 ? h("button", { class: "x", title: "Remove this time point", "aria-label": "Remove this time point", onclick: () => { pts.splice(k, 1); P.cres = null; render(); } }, "×") : null))),
    h("div", { class: "row", style: { marginTop: "10px" } },
      pts.length < 8 ? h("button", { class: "btn", onclick: () => { pts.push({ path: null, label: "" }); P.cres = null; render(); } }, "Add a later time point") : null,
      h("button", { class: "btn", onclick: addPairFolder }, "Add another analyzed folder…")));
  out.push(pick);
  const fs = pts.map((q) => pairFolder(q.path)), ready = fs.every(Boolean);
  const fa = fs[fs.length - 1], fb = fs[0];
  const both = ready ? fa.units.filter((u) => fs.every((f) => f.units.includes(u))) : [];
  const leftOut = ready ? both.filter((u) => fs.some((f) => f.excluded && u in f.excluded)) : [];
  const usable = both.filter((u) => !leftOut.includes(u));
  const labels = ready ? ([...fs].reverse().find((f) => f.layers.length) || fa).layers : [];
  if (P.cby && !labels.some((l) => l.name === P.cby)) P.cby = null;
  const what = h("div", { class: "card" }, h("h2", {}, h("span", { class: "stepn" }, "2"), "Which wells?"));
  if (!ready) what.append(h("p", { class: "muted" }, two ? "Choose the two folders above." : "Choose a folder for every time point above, or remove the empty ones."));
  else if (!both.length) what.append(h("div", { class: "note warn" }, two ? `No well of ${fa.name} has the same name as a well of ${fb.name}.` : "No well has the same name in all of these folders."));
  else {
    what.append(h("p", {}, h("b", {}, `${plural(usable.length, fa.kind === "wells" ? "well" : "recording")} ${usable.length === 1 ? "is" : "are"} in ${two ? "both" : "all " + fs.length} folders. `),
      usable.length < 3 ? "A test needs at least 3; with fewer you only see which way each one went. " : "",
      leftOut.length ? h("span", { class: "muted" }, `${leftOut.join(", ")} ${leftOut.length === 1 ? "is" : "are"} marked as left out in a plate map and not counted.`) : null));
    what.append(h("div", { class: "row" }, h("span", {}, "Look at"),
      h("select", { onchange: (e) => { P.cby = e.target.value || null; P.cres = null; render(); } },
        h("option", { value: "", selected: !P.cby }, "all wells together"),
        labels.map((l) => h("option", { value: l.name, selected: l.name === P.cby }, `each group of ${l.name} on its own (${Object.keys(l.groups).join(", ")})`)))));
    what.append(h("p", { class: "faint", style: { marginTop: "8px" } }, labels.length
      ? "If some wells were left untreated, put them in a group of their own in the plate map (for example Treatment: drug, vehicle) and choose that label here. Only then can a change be told apart from what time alone does."
      : "None of these folders has a plate map. If some wells were left untreated, say so under \"Compare my groups\" (for example Treatment: drug, vehicle); only then can a change be told apart from what time alone does."));
    what.append(h("div", { class: "row", style: { marginTop: "10px" } },
      h("button", { class: "btn primary big", disabled: P.cbusy || !usable.length, onclick: runChange }, P.cbusy ? [h("span", { class: "spin" }), "Comparing…"] : two ? "Compare before and after" : `Compare the ${fs.length} time points`),
      two ? null : h("div", { class: "grow muted" }, "The graphs show every time point. The test compares the first with the last.")));
  }
  out.push(what);

  const res = P.cres;
  if (res) {
    const tp = res.points || [{ name: res.before_name, label: "Before", path: res.before }, { name: res.after_name, label: "After", path: res.after }];
    const series = tp.length > 2, first = tp[0].label, last = tp[tp.length - 1].label;
    const card = h("div", { class: "card" }, h("div", { class: "row", style: { marginBottom: "10px", flexWrap: "wrap" } },
      h("h2", { class: "grow", style: { minWidth: "260px" } }, h("span", { class: "stepn" }, "3"), "What changed",
        h("span", { class: "faint", style: { fontWeight: 400 } }, `  ${tp.map((q) => q.name).join(" → ")} · ${plural(res.wells.length, "well")}` + (res.by ? ` · by ${res.by}` : "") + ` · made ${res.made}`)),
      pairedButtons(res)));
    for (const w of res.warnings) card.append(h("div", { class: "note warn" }, w));
    for (const w of res.notes || []) card.append(h("div", { class: "note" }, w));
    const one = (s, pct, many) => {
      const same = s.n - s.up - s.down;
      const where = s.n === 0 ? "no well has a value both times"
        : s.up === s.n ? `went up in ${s.n === 1 ? "the one well" : s.n === 2 ? "both wells" : "all " + s.n + " wells"}`
        : s.down === s.n ? `went down in ${s.n === 1 ? "the one well" : s.n === 2 ? "both wells" : "all " + s.n + " wells"}`
        : same === s.n ? `did not change in any of the ${s.n} wells`
        : `went up in ${s.up} of ${s.n} wells, down in ${s.down}` + (same ? `, unchanged in ${same}` : "");
      return h("p", { class: "gwords" }, many ? h("b", {}, s.group + ": ") : null, many ? where : h("b", {}, where.charAt(0).toUpperCase() + where.slice(1) + "."), many ? "." : "",
        s.n ? ` From ${num3(s.mean_a, pct)} to ${num3(s.mean_b, pct)} on average (${signed(s.diff, pct)}). ` : " ",
        h("span", { class: "muted" }, pWords(s) + " "), pChip(s));
    };
    const between = (g) => (g.between || []).map((t) => h("p", { class: "gwords" }, h("b", {}, `${t.b} against ${t.a}: `),
      t.diff == null ? "" : `the change differs by ${signed(t.diff, g.pct)}. `, h("span", { class: "muted" }, pWords(t) + " "),
      t.p == null ? null : h("span", { class: "chip " + (t.p < 0.05 ? "good" : "") }, t.p < 0.05 ? "the groups changed differently" : "no clear difference between the groups")));
    const many = res.groups.length > 1;
    card.append(h("div", { class: "graphs" + (many ? " one" : "") }, res.headline.map((g) => h("div", { class: many ? "clumprow" : "" }, graphPic(g, res.made),
      h("div", {}, g.groups.map((s) => one(s, g.pct, many)), between(g))))));
    card.append(h("p", { style: { marginTop: "14px" } }, h("b", {}, "How to read a graph. "), series ? `Each line is one well, followed through the ${tp.length} time points. The thick bars are the averages. The sentences and the test compare ${first} with ${last}.`
        : "Each line is one well, from its number before to its number after. The thick bars are the averages."),
      h("div", { class: "note warn" }, h("b", {}, "Time alone changes a culture. "), "Between two movies the picture bleaches, the dish warms or cools, and the medium is disturbed. A change that also shows in untreated wells is not the treatment. Cells are found afresh in each movie, so these are numbers per well, not per cell."));
    const all = [...res.headline, ...res.more];
    card.append(h("details", { style: { marginTop: "8px" } }, h("summary", {}, `Every measure (${all.length})`),
      h("div", { style: { overflowX: "auto" } }, h("table", { class: "t selectable", style: { marginTop: "8px" } },
        h("tr", {}, ["Measure", many ? "Group" : null, ...tp.map((q) => q.label), "Change", "Went up", "Test"].filter(Boolean).map((x) => h("th", {}, x))),
        all.flatMap((g) => g.groups.map((s) => h("tr", {}, h("td", {}, g.measure), many ? h("td", {}, s.group) : null,
          (s.means && s.means.length === tp.length ? s.means : [s.mean_a, s.mean_b]).map((v) => h("td", { class: "num" }, num3(v, g.pct))), h("td", { class: "num" }, signed(s.diff, g.pct)),
          h("td", { class: "num" }, s.n ? `${s.up} of ${s.n}` : "–"), h("td", { class: "muted" }, pWords(s))))))),
      res.more.some((g) => g.file) ? h("div", { class: "graphs small", style: { marginTop: "12px" } }, res.more.filter((g) => g.file).map((g) => graphPic(g, res.made))) : null));
    out.push(card);
    out.push(slidePanel());
  }
  out.push(savedList(P.info.change, res, (r) => {
    const old = (r.points || [{ path: r.before, label: "" }, { path: r.after, label: "" }]).filter((q) => pairFolder(q.path));
    P.cres = r; if (old.length >= 2) P.points = old.map((q) => ({ path: q.path, label: q.label || "" }));
    P.cby = r.by || null; S.slides = newSlides(); render(); },
    (r) => (r.points ? r.points.map((q) => q.name).join(" → ") : `${r.before_name} → ${r.after_name}`) + (r.by ? ` · by ${r.by}` : "")));
  return out;
}

// ── How many plates would it take? ──────────────────────────────────────────
async function loadPlan() {
  const P = S.plan;
  try { P.info = await call("plan_info"); } catch (e) { oops(e); return; }
  if (P.kind && P.kind !== "own" && ![...P.info.plates, ...P.info.wells].some((x) => x.id === P.source)) { P.kind = null; P.source = null; P.res = null; }
  if (S.page === "plan") render();
}
async function runPlan(kind, source) {
  const P = S.plan;
  if (kind !== P.kind || source !== P.source) P.aims = {};
  P.kind = kind; P.source = source || null; P.busy = true;
  if (kind === "own" && !(parseFloat(P.own.diff) && parseFloat(P.own.sd) > 0)) { P.res = null; P.busy = false; render(); return; }
  try { P.res = await call("plan", { kind, source: P.source, aims: P.aims, own: P.own }); }
  catch (e) { P.res = null; oops(e); }
  P.busy = false;
  if (S.page === "plan") render();
}
// The chance of finding the difference against how many plates: a small line, with the 80% mark and where you are now.
function planCurve(r, have) {
  if (!r.curve || !r.curve.length) return null;
  const W = 150, H = 46, n0 = r.curve[0][0], n1 = r.curve[r.curve.length - 1][0];
  const x = (n) => 4 + (n - n0) / (n1 - n0) * (W - 8), y = (p) => H - 5 - p * (H - 10);
  const at = (n) => (r.curve.find((c) => c[0] === n) || [0, null])[1];
  return h("div", { class: "spark", title: r.curve.filter((c) => c[0] <= 12 || c[0] % 4 === 0).map((c) => `${c[0]}: ${Math.round(c[1] * 100)}%`).join("   ") },
    svgEl("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, "aria-hidden": "true" },
      svgEl("path", { class: "aim", d: `M4 ${y(0.8)}H${W - 4}` }),
      svgEl("path", { class: "line", d: r.curve.map((c, i) => (i ? "L" : "M") + x(c[0]).toFixed(1) + " " + y(c[1]).toFixed(1)).join("") }),
      have != null && at(have) != null ? svgEl("circle", { class: "now", cx: x(have), cy: y(at(have)), r: 3.2 }) : "",
      r.need != null && at(r.need) != null && r.need !== have ? svgEl("circle", { class: "need", cx: x(r.need), cy: y(at(r.need)), r: 3.2 }) : ""),
    h("div", { class: "gauge-ends" }, h("span", {}, n0), h("span", {}, n1)));
}
function planPage() {
  const P = S.plan, I = P.info;
  const out = [h("h1", {}, "How many plates do I need?"),
    h("p", { class: "sub" }, "Before you grow the next plates: from the difference you have seen so far and how much it varies, how many plates it would take to find it reliably.")];
  if (!I) return [...out, skel("cards", "Looking for comparisons you made…")];
  const row = (kind, id, title, sub) => h("label", { class: "qrow pickrow" + (P.kind === kind && (kind === "own" || P.source === id) ? " on" : "") },
    h("input", { type: "radio", name: "plansrc", checked: P.kind === kind && (kind === "own" || P.source === id), onchange: () => runPlan(kind, id) }),
    h("div", { class: "grow" }, h("b", {}, title), h("div", { class: "faint" }, sub)));
  const pick = h("div", { class: "card" }, h("h2", {}, h("span", { class: "stepn" }, "1"), "Start from what you have"));
  if (I.plates.length) pick.append(h("h3", { class: "planhead" }, "Comparisons across plates", h("span", { class: "faint" }, "  plans how many plates")),
    h("div", { class: "qlist" }, I.plates.map((c) => row("plates", c.id, c.title || "A comparison across plates",
      `${(c.groups || []).join(" against ")} · ${(c.plates || []).join(", ")}` + (c.only ? ` · only ${c.only.layer} ${c.only.value}` : "") + ` · made ${c.made}`))));
  else pick.append(h("div", { class: "note" }, "The best start is a comparison across two or more plates: it shows how much the difference changes from plate to plate, which is what decides the number. Make one under ",
    h("button", { class: "btn link", onclick: () => go("across") }, "Compare across plates"), " when you have a second plate."));
  if (I.wells.length) pick.append(h("details", { class: "planmore", open: !I.plates.length || P.kind === "wells" },
    h("summary", {}, `Comparisons on one plate (${I.wells.length})`, h("span", { class: "faint" }, "  plans how many wells in each group, on one plate")),
    h("div", { class: "qlist", style: { marginTop: "8px" } }, I.wells.map((c) => row("wells", c.id, c.name,
      `${c.names.map((n, i) => `${n}: ${plural(c.counts[i], "well")}`).join(" against ")}` + (c.only ? ` · only ${c.only.layer} ${c.only.value}` : "") + (c.by ? ` · by ${c.by}` : "") + ` · made ${c.made}` + (c.example ? " · pretend movies" : ""))))));
  pick.append(h("div", { class: "qlist", style: { marginTop: "12px" } }, row("own", null, "Type my own numbers", "A difference you expect and how much it varies, from a pilot or from a paper.")));
  out.push(pick);

  if (P.kind === "own") {
    const O = P.own, set = (k) => (e) => { O[k] = e.target.value; };
    out.push(h("div", { class: "card" }, h("h2", {}, h("span", { class: "stepn" }, "2"), "Your numbers"),
      h("div", { class: "row", style: { alignItems: "flex-end", gap: "16px", flexWrap: "wrap", marginTop: "8px" } },
        h("label", { class: "field" }, "Counting", h("select", { onchange: (e) => { O.design = e.target.value; runPlan("own"); } },
          h("option", { value: "plates", selected: O.design === "plates" }, "plates (each plate has both groups)"),
          h("option", { value: "wells", selected: O.design === "wells" }, "wells in each group, on one plate"))),
        h("label", { class: "field" }, "Difference between the groups", h("input", { type: "number", step: "any", value: O.diff, style: { width: "150px" }, oninput: set("diff"), onchange: () => runPlan("own") })),
        h("label", { class: "field" }, O.design === "plates" ? "How much that difference varies from plate to plate (SD)" : "How much wells of one group vary (SD)",
          h("input", { type: "number", step: "any", min: "0", value: O.sd, style: { width: "150px" }, oninput: set("sd"), onchange: () => runPlan("own") })),
        h("button", { class: "btn primary", onclick: () => runPlan("own") }, "Work it out")),
      h("p", { class: "faint", style: { margin: "10px 0 0" } }, "Both in the same unit, for example firings per minute. SD is the standard deviation.")));
  }
  if (P.busy && !P.res) out.push(skel("lines", "Working it out…"));
  const R = P.res;
  if (R && P.kind) {
    const plates = R.design === "plates", thing = plates ? "plate" : "well", per = plates ? "" : " in each group";
    const show = (r) => {
      const need = r.need, have = r.have, more = need != null && have != null ? need - have : null;
      return h("tr", {},
        h("td", {}, h("b", {}, r.title), r.title !== r.measure ? h("div", { class: "faint" }, r.measure) : null),
        h("td", {}, R.kind === "own" ? h("span", { class: "muted" }, `difference ${num3(Math.abs(r.diff))}, varying by ${num3(r.sd)}`) : [
          h("div", {}, `${R.a} ${num3(r.mean_a, r.pct)} · ${R.b} ${num3(r.mean_b, r.pct)}`),
          h("div", { class: "muted" }, `difference ${signed(r.diff, r.pct)}` + (r.sd != null ? `, varying by ${num3(r.sd)}` + (plates ? " from plate to plate" : " between wells") : "")),
          h("div", { class: "faint" }, `on ${plural(have, thing)}` + per)]),
        R.kind === "own" ? null : h("td", {}, h("input", { type: "number", step: "any", min: "0", class: "aimbox", placeholder: r.diff ? String(num3(Math.abs(r.diff))) : "",
          value: P.aims[r.measure] || "", title: "Plan for another difference than the one seen, in the same unit",
          onchange: (e) => { const v = parseFloat(e.target.value); if (v > 0) P.aims[r.measure] = v; else delete P.aims[r.measure]; runPlan(P.kind, P.source); } })),
        r.why ? h("td", { colspan: 2, class: "muted" }, "No answer: " + r.why + ".") : [
          h("td", {}, h("div", { class: "need" }, h("b", {}, need == null ? `over ${I.most}` : need), " " + (need === 1 ? thing : thing + "s") + per),
            more == null ? null : more <= 0 ? h("span", { class: "chip good" }, "what you have would usually do")
              : h("div", { class: "faint" }, `${more} more than you have`),
            R.kind === "own" ? null : h("div", { class: "muted", style: { marginTop: "4px" }, title: "The same count if the variation is at the upper end of what your few " + thing + "s allow (80% sure it is no larger)" },
              "to be safe: ", h("b", {}, r.cautious == null ? `over ${I.most}` : r.cautious))),
          h("td", {}, planCurve(r, have))]);
    };
    const head = () => h("tr", {}, h("th", {}, "Measure"), h("th", {}, R.kind === "own" ? "You typed" : "What you have seen"),
      R.kind === "own" ? null : h("th", {}, "Plan for a difference of"), h("th", {}, "Needed"),
      h("th", {}, `Chance of finding it with 2 to ${I.curve_to} ${thing}s`));
    const main = R.rows.filter((r) => r.headline), rest = R.rows.filter((r) => !r.headline);
    const table = (rows) => h("div", { style: { overflowX: "auto" } }, h("table", { class: "t plan" }, head(), rows.map(show)));
    out.push(h("div", { class: "card" },
      h("h2", {}, h("span", { class: "stepn" }, P.kind === "own" ? "3" : "2"), plates ? "Plates needed" : "Wells needed in each group",
        R.kind === "own" ? null : h("span", { class: "faint", style: { fontWeight: 400 } }, `  ${R.title}: ${R.a} against ${R.b}`)),
      h("p", { class: "muted" }, `\"Needed\" is the fewest ${thing}s${per} with which the test would find the difference 4 times out of 5 (80%), counting p below ${I.alpha} as found`,
        plates ? ". Each plate carries both groups and counts once." : ". Both groups get the same number of wells.",
        R.kind === "own" ? "" : " Leave the box empty to plan for the difference you saw, or type the smallest difference you would still care about.",
        R.kind === "own" ? " In the small graph the dashed line is 80% and the dot is the number needed."
          : " In the small graphs the dashed line is 80%, the open dot is where you are now and the filled dot is the number needed."),
      R.notes.map((n) => h("div", { class: "note warn" }, n)),
      R.rows.length ? table(main.length ? main : rest) : h("div", { class: "note" }, "This comparison has no numbers to plan from."),
      main.length && rest.length ? h("details", { style: { marginTop: "10px" } }, h("summary", {}, `All the other measures (${rest.length})`), table(rest)) : null,
      h("div", { class: "subhead" }, h("h3", {}, "Read this before you order cells")),
      h("ul", { class: "plain planread" },
        R.kind === "own" ? h("li", {}, h("b", {}, "A first difference is probably too big. "), "A difference from a pilot or a paper is, on average, larger than the true one, because the small studies that get noticed are the ones where it came out large. Try a smaller difference too.")
          : h("li", {}, h("b", {}, "The difference you saw is probably too big. "), "A difference that shows up on a few " + thing + "s is, on average, larger than the true one. \"To be safe\" allows for more variation, not for a smaller difference: for that, type a smaller difference in the box."),
        plates ? h("li", {}, h("b", {}, "Plates only count if they are separate. "), "Plates seeded from one batch of cells on one day share whatever was particular about that batch. Plan separate batches.")
               : h("li", {}, h("b", {}, "More wells do not replace more plates. "), "Wells on one plate share the same cells and the same day. More of them make this plate's answer firmer; they do not show that it repeats."),
        h("li", {}, h("b", {}, "Pick your measure first. "), "Each row is planned alone. If you test several measures and keep the one that works, chance gets several tries. Decide which one matters before you film."),
        h("li", {}, h("b", {}, "It is a guide. "), "The arithmetic assumes the numbers scatter like a bell curve around each group's average, and it knows only the " + thing + "s you gave it."))));
  }
  return out;
}

// ── Pictures of the graphs, made for slides ─────────────────────────────────
function newSlides() { return { source: null, list: null, picks: new Set(), per: 1, clear: false, heading: "", busy: false, res: null, pptx: true, paper: false }; }
async function openSlides(source, heading) {
  const L = S.slides = newSlides();
  L.source = source; L.heading = heading || "";
  render();
  try {
    const r = await call("slide_list", { source });
    if (S.slides !== L) return;
    L.list = r; L.picks = new Set(r.graphs.filter((g) => g.headline).map((g) => g.n));
    if (!L.picks.size) r.graphs.slice(0, 4).forEach((g) => L.picks.add(g.n));
  } catch (e) { S.slides = newSlides(); oops(e); }
  render();
  const el = document.querySelector("#slidecard"); if (el) el.scrollIntoView({ behavior: "smooth", block: "nearest" });
}
async function makeSlides() {
  const L = S.slides;
  L.busy = true; L.res = null; render();
  try { L.res = await call("slides", { source: L.source, picks: [...L.picks].sort((a, b) => a - b), per_slide: L.per, transparent: L.clear, heading: L.heading, pptx: L.pptx, paper: L.paper }); L.res.t = Date.now(); }
  catch (e) { oops(e); }
  L.busy = false; render();
}
function slidePanel() {
  const L = S.slides;
  if (!L.source) return null;
  const card = h("div", { class: "card", id: "slidecard" }, h("div", { class: "row" },
    h("h2", { class: "grow" }, "Graphs for slides and papers"),
    h("button", { class: "btn link", onclick: () => { S.slides = newSlides(); render(); } }, "Close")),
    h("p", { class: "muted" }, "The graphs drawn again at slide size (16:9, 1920 × 1080) with text large enough to read from the back of a room. They show exactly the numbers of this comparison."));
  if (!L.list) { card.append(skel("lines", "Reading the graphs…")); return card; }
  const set = (ns) => { L.picks = new Set(ns); L.res = null; render(); };
  card.append(h("div", { class: "row", style: { marginBottom: "8px" } }, h("b", {}, `${L.picks.size} of ${L.list.graphs.length} graphs chosen`),
    h("button", { class: "btn link", onclick: () => set(L.list.graphs.filter((g) => g.headline).map((g) => g.n)) }, "The main ones"),
    h("button", { class: "btn link", onclick: () => set(L.list.graphs.map((g) => g.n)) }, "All"),
    h("button", { class: "btn link", onclick: () => set([]) }, "None")));
  card.append(h("div", { class: "slidepicks" }, L.list.graphs.map((g) => h("label", { class: "check" },
    h("input", { type: "checkbox", checked: L.picks.has(g.n), onchange: (e) => { e.target.checked ? L.picks.add(g.n) : L.picks.delete(g.n); L.res = null; render(); } }),
    h("span", {}, g.title)))));
  const pages = Math.ceil(L.picks.size / L.per);
  card.append(h("div", { class: "row", style: { marginTop: "12px", flexWrap: "wrap" } },
    h("span", {}, "Graphs on one slide"),
    h("div", { class: "seg" }, [1, 2, 3].map((n) => h("button", { class: L.per === n ? "on" : "", "aria-pressed": String(L.per === n), onclick: () => { L.per = n; L.res = null; render(); } }, String(n)))),
    h("label", { class: "check", style: { margin: "0 0 0 10px" } }, h("input", { type: "checkbox", checked: L.clear, onchange: (e) => { L.clear = e.target.checked; L.res = null; render(); } }),
      h("span", {}, "No white background ", h("span", { class: "faint" }, "(for a slide with its own light background)")))),
    h("label", { class: "field" }, "A line of text across the top of every slide", h("span", { class: "hint" }, "Optional. Leave empty for the graphs alone."),
      h("input", { type: "text", value: L.heading, maxlength: "90", style: { width: "min(560px, 100%)" }, onchange: (e) => { L.heading = e.target.value; L.res = null; } })),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: L.pptx, onchange: (e) => { L.pptx = e.target.checked; L.res = null; render(); } }),
      h("span", {}, "Also make a PowerPoint file ", h("span", { class: "faint" }, "(one slide per picture; the line of text can be edited, and each slide's notes say what was tested)"))),
    h("label", { class: "check" }, h("input", { type: "checkbox", checked: L.paper, onchange: (e) => { L.paper = e.target.checked; L.res = null; render(); } }),
      h("span", {}, "Also save every graph on its own as PDF and SVG ", h("span", { class: "faint" }, "(for papers and posters: sharp at any size, and the text can still be edited in Illustrator or Inkscape)"))),
    h("div", { class: "row" },
      h("button", { class: "btn primary", disabled: L.busy || !L.picks.size, onclick: makeSlides }, L.busy ? [h("span", { class: "spin" }), "Drawing…"] : `Save ${plural(pages, "picture")}`),
      h("div", { class: "grow muted" }, L.picks.size ? "They go into a folder called \"slides\" next to this comparison's Excel file, replacing the ones made there before." : "Tick at least one graph.")));
  if (L.res && L.res.pptx_problem) card.append(h("div", { class: "note warn", style: { marginTop: "14px" } }, L.res.pptx_problem));
  if (L.res) card.append(h("div", { class: "note good row", style: { marginTop: "14px", flexWrap: "wrap" } },
    h("div", { class: "grow", style: { minWidth: "240px" } }, h("b", {}, `${plural(L.res.files.length, "picture")} saved` + (L.res.pptx ? ", and a PowerPoint file. " : ". ")),
      L.res.pptx ? "Open the file, or drag the pictures from the folder onto your own slides." : "Drag them from the folder onto your slides.",
      L.res.paper ? ` ${plural(L.res.paper.length / 2, "graph")} saved as PDF and SVG too.` : ""),
    L.res.pptx ? h("button", { class: "btn primary", onclick: () => call("open", { path: L.res.pptx }).catch(oops) }, "Open the PowerPoint file") : null,
    L.res.paper_folder ? h("button", { class: "btn", onclick: () => call("open", { path: L.res.paper_folder }).catch(oops) }, "Open the PDF and SVG files") : null,
    h("button", { class: "btn" + (L.res.pptx ? "" : " primary"), onclick: () => call("open", { path: L.res.folder }).catch(oops) }, "Open the folder")),
    h("div", { class: "slidethumbs" }, L.res.files.map((f) => h("img", { class: L.clear ? "clear" : "", src: "/picture?file=" + encodeURIComponent(f) + "&t=" + L.res.t, alt: "" }))));
  return card;
}

// ── Check a well before filming ─────────────────────────────────────────────
const isPicture = (p) => /\.(tiff?|png|jpe?g)$/i.test(p || "");
async function loadCheck() {
  const K = S.chk;
  if (S.folder && K.moviesOf !== S.folder.path) {
    try { const m = await call("preview_movies", { folder: S.folder.path }); K.movies = m.movies; K.moviesOf = S.folder.path; K.movie = m.movies[0] || null; }
    catch (e) { K.movies = []; }
    if (S.page === "check") render();
  }
}
async function pickPicture() {
  try { const r = await call("pick_picture"); if (r.path) runCheck(r.path); } catch (e) { oops(e); }
}
async function runCheck(path) {
  const K = S.chk;
  K.path = path; K.busy = true; K.res = null; render();
  try {
    const r = await call("clump_check", { path, um_per_px: parseFloat(K.um) || null });
    if (r.need_pixel_size) K.need = r;
    else { K.need = null; K.res = r; K.limit = r.limit; }
  } catch (e) { K.need = null; oops(e); }
  K.busy = false; render();
}
async function setLimit(v) {
  try { S.chk.limit = (await call("clump_limit", { value: v === "" ? null : v })).limit; render(); } catch (e) { oops(e); }
}
function checkPage() {
  const K = S.chk, r = K.res;
  const out = [h("h1", {}, "Check a well before filming"),
    h("p", { class: "sub" }, "Take one picture of a well, or a few seconds of movie, and see how much its cells have clumped before you spend minutes filming it.")];
  const pick = h("div", { class: "card" },
    h("h2", {}, "Which picture?"),
    h("p", { class: "muted" }, "A .tif saved by the microscope works best, because it records how big a pixel is. A .png or .jpg works too."),
    h("div", { class: "row" },
      h("button", { class: "btn primary", disabled: K.busy, onclick: pickPicture }, "Choose a picture or movie…"),
      K.movies && K.movies.length ? [h("span", { class: "muted" }, "or a movie of the open folder:"),
        h("select", { onchange: (e) => { K.movie = e.target.value; } }, K.movies.map((m) => h("option", { value: m, selected: m === K.movie }, m))),
        h("button", { class: "btn", disabled: K.busy, onclick: () => runCheck(S.folder.path + "/" + K.movie) }, "Check it")] : null));
  if (K.busy) pick.append(h("p", { class: "muted", style: { margin: "12px 0 0" } }, h("span", { class: "spin" }), "Looking at the picture…"));
  if (K.need && !K.busy) pick.append(h("div", { class: "note warn", style: { margin: "14px 0 0" } },
    h("b", {}, `"${K.need.name}" does not say how big a pixel is. `), "Clumps are measured in micrometres, so the check needs it. You find it in the microscope's software, or in a cell setting you made.",
    h("div", { class: "row", style: { marginTop: "8px" } },
      h("input", { type: "number", step: "any", min: "0", id: "umpx", placeholder: "µm per pixel", value: K.um, style: { width: "130px" }, oninput: (e) => { K.um = e.target.value; },
        onkeydown: (e) => { if (e.key === "Enter") runCheck(K.need.path); } }),
      K.need.sizes.map((s) => h("button", { class: "btn small", title: "Use this pixel size", onclick: () => { K.um = String(s.um_per_px); runCheck(K.need.path); } }, `${s.um_per_px}, ${s.name}`)),
      h("button", { class: "btn primary", onclick: () => runCheck(K.need.path) }, "Check"))));
  out.push(pick);
  if (!r) {
    out.push(h("div", { class: "card flat" }, h("h3", {}, "What this does"),
      h("p", { class: "muted", style: { margin: "6px 0 0" } }, "It marks the patches where the cells are packed tight (clumps, at least 1500 µm² each, about 6 to 10 cells) and tells you what share of all the cells in view sit in such patches. It is the same measure the analysis reports for every movie, so you can hold a new well against the wells you already filmed. It does not find single cells and it does not measure activity.")));
    return out;
  }
  const over = K.limit != null && r.clumped != null && r.clumped > K.limit;
  const pts = r.context || [], less = pts.filter((p) => p.clumped < r.clumped).length;
  const from = [...new Set(pts.map((p) => p.folder))];
  out.push(h("div", { class: "card" }, h("div", { class: "checkgrid" },
    h("div", {},
      h("div", { class: "shot" }, h("img", { src: r.picture, alt: "The picture, with its lighting evened out" }),
        h("img", { class: "mask", id: "chkmask", src: r.mask, alt: "", style: { display: K.show ? "" : "none" } })),
      h("div", { class: "tools" },
        h("label", { class: "check", style: { margin: 0 } }, h("input", { type: "checkbox", checked: K.show, onchange: (e) => { K.show = e.target.checked; $("chkmask").style.display = K.show ? "" : "none"; } }), "mark the clumps in red"),
        h("span", { class: "faint" }, `${r.name} · ${r.width} × ${r.height} pixels · ${(r.field_um[0] / 1000).toFixed(2)} × ${(r.field_um[1] / 1000).toFixed(2)} mm`))),
    h("div", {},
      h("div", { class: "bignum" }, h("b", {}, r.clumped == null ? "–" : Math.round(r.clumped) + "%"), h("span", {}, "of the cells in view sit in clumps")),
      K.limit != null && r.clumped != null ? h("div", { class: "note " + (over ? "warn" : "good"), style: { margin: "12px 0" } },
        h("b", {}, over ? `Above your limit of ${K.limit}%. ` : `Within your limit of ${K.limit}%. `),
        over ? "By your own rule this well is too clumped to be worth filming." : "By your own rule this well is fine to film.") : null,
      h("div", { class: "facts", style: { margin: "12px 0" } },
        h("div", {}, h("b", {}, String(r.clumps)), h("span", {}, r.clumps === 1 ? "clump" : "clumps")),
        h("div", {}, h("b", {}, r.size == null ? "–" : Math.round(r.size) + " µm"), h("span", {}, "typical clump, across")),
        h("div", {}, h("b", {}, r.covered == null ? "–" : Math.round(r.covered) + "%"), h("span", {}, "of the picture is cells")),
        h("div", {}, h("b", {}, r.um_per_px + " µm"), h("span", {}, "per pixel, " + r.um_source))),
      pts.length ? h("p", {}, (less === 0 ? `Less clumped than ${pts.length === 1 ? "the one recording" : "all " + pts.length + " recordings"}`
        : less === pts.length ? `More clumped than ${pts.length === 1 ? "the one recording" : "all " + pts.length + " recordings"}`
        : `More clumped than ${less} of the ${pts.length} recordings`) + " you have analyzed at this magnification" +
        (from.length <= 3 ? ` (${from.join(", ")}).` : ` (${from.length} folders).`)) : h("p", { class: "muted" }, "Once you have analyzed some plates filmed at this magnification, this page also shows how clumped they were and how their cells fired, so you can judge a new well against them."),
      h("label", { class: "field", style: { marginTop: "14px" } }, "My limit",
        h("span", { class: "hint" }, "There is no fixed pass mark: how much clumping is too much depends on your cells and your question. Type your own once you know, and every check is held against it."),
        h("div", { class: "row", style: { marginTop: "4px" } },
          h("input", { type: "number", min: "0", max: "100", step: "1", value: K.limit == null ? "" : K.limit, placeholder: "none", style: { width: "90px", marginTop: 0 },
            onchange: (e) => setLimit(e.target.value) }), h("span", { class: "muted" }, "% of the cells in clumps, at most"))),
      r.frames_used > 1 ? h("p", { class: "faint", style: { marginTop: "12px" } }, `This is a movie: the first ${r.frames_used} of its ${r.frames} frames were averaged into one picture.`)
        : h("p", { class: "faint", style: { marginTop: "12px" } }, "From a single picture the number is rougher than from a whole movie, whose frames average the noise away. A few seconds of movie gives a steadier answer.")))));
  if (pts.length) out.push(h("div", { class: "card" },
    h("div", { class: "row" }, h("h2", { class: "grow" }, "Against the recordings you already analyzed"),
      h("label", { class: "muted" }, "Up the side: ", h("select", { onchange: (e) => { K.y = e.target.value; drawCheckPlot(); } },
        [["active", "share of cells that fired"], ["together", "togetherness"], ["cells", "cells found"]].map(([v, t]) => h("option", { value: v, selected: K.y === v }, t))))),
    h("p", { class: "muted" }, "Each dot is one recording: how clumped its picture was, and what the analysis then found. The red line is the picture above. If the dots to the right of some point all sit low, that point is a sensible limit for you."),
    h("div", { class: "plotwrap" }, h("canvas", { class: "plot", id: "chkplot", height: "280" })),
    h("p", { class: "faint", style: { marginTop: "6px" } }, "This shows what went together on your plates. It cannot say that clumping caused it.")));
  return out;
}
function drawCheckPlot() {
  const K = S.chk, r = K.res, cv = $("chkplot");
  if (!cv || !r) return;
  const pts = (r.context || []).filter((p) => p[K.y] != null);
  const f = plotFrame(cv, 280), ctx = f.ctx, top = 14, bottom = f.H - 38, left = f.L + 8, right = f.W - f.Rr - 6;
  const ymax = K.y === "active" ? 100 : K.y === "together" ? Math.max(1, ...pts.map((p) => p.together)) : Math.max(10, ...pts.map((p) => p.cells)) * 1.08;
  const ymin = K.y === "together" ? Math.min(0, ...pts.map((p) => p.together)) : 0;
  const x = (v) => left + v / 100 * (right - left), y = (v) => bottom - (v - ymin) / (ymax - ymin) * (bottom - top);
  ctx.font = "11px -apple-system, Segoe UI, sans-serif"; ctx.fillStyle = css("--faint"); ctx.strokeStyle = css("--line"); ctx.lineWidth = 1;
  ctx.textAlign = "center";
  for (let v = 0; v <= 100; v += 20) { ctx.beginPath(); ctx.moveTo(x(v) + .5, bottom); ctx.lineTo(x(v) + .5, bottom + 4); ctx.stroke(); ctx.fillText(v + "%", x(v), bottom + 16); }
  ctx.fillText("share of the cells that sit in clumps", (left + right) / 2, f.H - 6);
  ctx.textAlign = "right";
  const ys = niceStep(ymax - ymin, 4);
  for (let v = Math.ceil(ymin / ys) * ys; v <= ymax + 1e-9; v += ys) {
    ctx.globalAlpha = .5; ctx.beginPath(); ctx.moveTo(left, y(v) + .5); ctx.lineTo(right, y(v) + .5); ctx.stroke(); ctx.globalAlpha = 1;
    ctx.fillText((+v.toFixed(2)) + (K.y === "active" ? "%" : ""), left - 8, y(v) + 4);
  }
  ctx.fillStyle = css("--accent"); ctx.globalAlpha = .75;
  for (const p of pts) { ctx.beginPath(); ctx.arc(x(p.clumped), y(p[K.y]), 4, 0, 6.3); ctx.fill(); }
  ctx.globalAlpha = 1;
  if (K.limit != null) { ctx.strokeStyle = css("--faint"); ctx.setLineDash([5, 4]); ctx.beginPath(); ctx.moveTo(x(K.limit), top); ctx.lineTo(x(K.limit), bottom); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = css("--faint"); ctx.textAlign = "center"; ctx.fillText("your limit", x(K.limit), top - 3); }
  if (r.clumped != null) { ctx.strokeStyle = css("--bad"); ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(x(r.clumped), top); ctx.lineTo(x(r.clumped), bottom); ctx.stroke();
    ctx.fillStyle = css("--bad"); ctx.textAlign = r.clumped > 80 ? "right" : "left"; ctx.fillText("this picture", x(r.clumped) + (r.clumped > 80 ? -6 : 6), top + 10); }
  cv._pts = pts.map((p) => ({ px: x(p.clumped), py: y(p[K.y]), words: `${p.folder} · ${p.rec}: ${Math.round(p.clumped)}% in clumps` }));
  if (!cv._wired) {
    cv._wired = true;
    cv.addEventListener("mousemove", (ev) => { const b = cv.getBoundingClientRect(), mx = ev.clientX - b.left, my = ev.clientY - b.top;
      const hit = (cv._pts || []).find((p) => (p.px - mx) ** 2 + (p.py - my) ** 2 < 49); tip(hit ? hit.words : null, ev); });
    cv.addEventListener("mouseleave", () => tip(null));
  }
}

// ── Cell settings ───────────────────────────────────────────────────────────
async function loadSettings() {
  const T = S.set;
  S.home = S.home || await call("home");
  S.home.profiles = await call("profiles");
  if (S.folder && !T.movies) {
    try { const m = await call("preview_movies", { folder: S.folder.path }); T.movies = m; T.movie = m.movies[0] || null; T.area = m.default_area; } catch (e) { /* no movies to try on */ }
  }
  if (S.page === "settings") render();
}
function startDraft(p) {
  S.set.draft = { name: p.builtin ? "" : p.name, cell_size: p.cell_size, cell_size_unit: p.cell_size_unit, cellprob_threshold: p.cellprob_threshold,
    flow_threshold: p.flow_threshold, image: p.image, min_cell_diameter_um: p.min_cell_diameter_um, um_per_px: p.um_per_px || "",
    notes: p.builtin ? "" : p.notes, from: p.name, own: !p.builtin };
  S.set.preview = null; render();
}
function draftProfile() {
  const d = S.set.draft, num = (v) => (v === "" || v == null ? null : parseFloat(v));
  return { name: d.name.trim(), cell_size: num(d.cell_size), cell_size_unit: d.cell_size_unit, cellprob_threshold: num(d.cellprob_threshold),
    flow_threshold: num(d.flow_threshold), image: d.image, min_cell_diameter_um: num(d.min_cell_diameter_um), um_per_px: num(d.um_per_px), notes: d.notes };
}
async function runPreview() {
  const T = S.set;
  T.busy = true; render();
  try { T.preview = await call("preview", { folder: S.folder.path, movie: T.movie, profile: draftProfile(), area: T.area, fps: parseFloat(S.opts.fps) || null }); T.preview.of = JSON.stringify([draftProfile(), T.movie, T.area]); }
  catch (e) { oops(e); }
  T.busy = false; render();
}
async function saveDraft(overwrite) {
  try {
    const p = draftProfile();
    S.home.profiles = await call("save_profile", { profile: p, overwrite });
    S.profile = p.name; S.set.draft = null; S.set.preview = null;
    toast(`Saved "${p.name}". It is now chosen for your analysis.`);
    render(); maybeCheck();
  } catch (e) { oops(e); }
}
function settingsPage() {
  const T = S.set, profs = (S.home && S.home.profiles) || [];
  const out = [h("h1", {}, "Cell settings"),
    h("p", { class: "sub" }, "A cell setting tells the program how big a cell looks in your movies. Make one per cell type and objective, check it with the preview, then use it unchanged for a whole experiment.")];
  const list = h("div", { class: "card" }, h("h2", {}, "Your settings"));
  for (const p of profs) list.append(h("div", { class: "profile" },
    h("div", { class: "grow" }, h("b", {}, p.name), " ", p.builtin ? h("span", { class: "chip" }, "built in") : h("span", { class: "chip run" }, "yours"),
      p.name === S.profile ? h("span", { class: "chip good", style: { marginLeft: "6px" } }, "chosen") : null,
      h("div", { class: "faint" }, p.words), p.notes ? h("div", { class: "faint" }, p.notes) : null),
    p.name !== S.profile ? h("button", { class: "btn", onclick: () => { S.profile = p.name; render(); maybeCheck(); } }, "Use this") : null,
    h("button", { class: "btn", onclick: () => startDraft(p) }, p.builtin ? "Make my own from this" : "Change"),
    p.builtin ? null : h("button", { class: "btn danger", onclick: async () => {
      if (!confirm(`Delete the setting "${p.name}"?`)) return;
      try { S.home.profiles = await call("delete_profile", { name: p.name }); if (S.profile === p.name) S.profile = S.home.default_profile; render(); } catch (e) { oops(e); } } }, "Delete")));
  out.push(list);
  const d = T.draft;
  if (!d) return out;
  const set = (k) => (e) => { d[k] = e.target.value; };
  const field = (label, hint, input) => h("label", { class: "field" }, label, hint ? h("span", { class: "hint" }, hint) : null, input);
  const numIn = (k, step) => h("input", { type: "number", step: step || "any", value: d[k] ?? "", oninput: set(k), style: { width: "130px" } });
  const editor = h("div", { class: "card" }, h("h2", {}, d.own ? `Change "${d.from}"` : "Make my own setting"),
    h("p", { class: "muted" }, `It starts from "${d.from}". Change it, try it on one of your movies, then save it under a name.`),
    h("div", { class: "form2" },
      field("Cell size: how wide one cell body is", "The most important setting.", h("div", { class: "row" }, numIn("cell_size", "0.5"),
        h("select", { onchange: (e) => { d.cell_size_unit = e.target.value; } }, h("option", { value: "px", selected: d.cell_size_unit === "px" }, "pixels"), h("option", { value: "um", selected: d.cell_size_unit === "um" }, "micrometres")))),
      field("Smallest cell (micrometres across)", "Outlines smaller than this are not counted (debris, fragments). 8 suits iNeurons; 0 counts everything.", numIn("min_cell_diameter_um", "0.5")),
      field("How easily something counts as a cell", "Lower finds more cells, also faint ones, but more false ones. 0 is the standard value. (−6 to 6)", numIn("cellprob_threshold", "0.5")),
      field("How regular the shape must be", "Higher keeps more irregular shapes. 0.4 is the standard value. (0 to 3)", numIn("flow_threshold", "0.1")),
      field("Find cells in", null, h("select", { onchange: (e) => { d.image = e.target.value; } },
        [["meanImg", "the average picture (finds quiet cells too)"], ["max_proj", "the brightest moments (favours active cells)"], ["max_proj / meanImg", "brightest moments relative to the average"]]
          .map(([v, t]) => h("option", { value: v, selected: d.image === v }, t)))),
      field("Pixel size (micrometres per pixel)", "Only if your files do not record it. Leave empty otherwise.", numIn("um_per_px", "0.01"))));
  // Try it
  const tryBox = h("div", { style: { borderTop: "1px solid var(--line)", marginTop: "10px", paddingTop: "14px" } }, h("h3", {}, "Try it on one movie"));
  if (!S.folder || !T.movies || !T.movies.movies.length) tryBox.append(h("p", { class: "muted", style: { marginTop: "6px" } }, "Open a folder with .tif movies to try the settings on one of them."));
  else {
    tryBox.append(h("div", { class: "row", style: { margin: "8px 0" } },
      h("select", { onchange: (e) => { T.movie = e.target.value; } }, T.movies.movies.map((m) => h("option", { value: m, selected: m === T.movie }, m))),
      h("select", { onchange: (e) => { T.area = e.target.value; } }, T.movies.areas.map((a) => h("option", { value: a.key, selected: a.key === T.area }, `${a.words} (${a.time})`))),
      h("button", { class: "btn primary", disabled: T.busy, onclick: runPreview }, T.busy ? [h("span", { class: "spin" }), "Finding cells…"] : "Show me the cells")));
    const pv = T.preview;
    if (pv) {
      const s = pv.summary, nOut = s.n_outlined ?? s.n_cells;
      if (pv.of !== JSON.stringify([draftProfile(), T.movie, T.area])) tryBox.append(h("div", { class: "note warn" }, "The settings changed since this preview. Press the button to see them."));
      tryBox.append(h("div", { class: "preview" }, h("img", { src: pv.picture, alt: "Preview of the cells found" })),
        h("p", { style: { marginTop: "8px" } }, s.filter_applied ? h("b", {}, `${s.n_cells} cells`) : h("b", {}, `${nOut} objects outlined`),
          s.filter_applied ? ` in this area (${nOut} outlined, ${s.n_below_filter} smaller than ${s.min_cell_um} µm). ` : " in this area. ",
          `Cell size used: ${s.diameter_px.toFixed(1)} pixels` + (s.um_per_px ? ` (${(s.diameter_px * s.um_per_px).toFixed(1)} µm)` : "") + `; the outlined objects are typically ${(s.median_cell_px || 0).toFixed(1)} pixels across.`),
        s.filter_applied === false ? h("div", { class: "note warn" }, "This file does not record its pixel size, so the smallest-cell rule cannot be shown, and the full analysis will stop at this movie. Enter the pixel size above.") : null,
        h("p", { class: "faint" }, "Orange = cells. Blue = outlines too small to count. The light-blue circle in the corner = the cell size you entered. ",
          `A preview, not the final result: it uses the first ${s.frames_used} frames and skips the step that removes movement, so the full analysis reports somewhat fewer cells. `,
          "Outlines much smaller or larger than the cells: change the cell size. Faint cells missed: lower \"how easily something counts as a cell\". Outlines on background or debris: raise it."));
    }
  }
  editor.append(tryBox,
    h("div", { style: { borderTop: "1px solid var(--line)", marginTop: "14px", paddingTop: "14px" } }, h("h3", {}, "Save it"),
      h("div", { class: "form2" },
        field("Name", null, h("input", { type: "text", value: d.name, placeholder: "e.g. Smith lab, cortical neurons, 20X", oninput: set("name"), style: { width: "100%" } })),
        field("Notes", null, h("input", { type: "text", value: d.notes, placeholder: "cell line, microscope, objective…", oninput: set("notes"), style: { width: "100%" } }))),
      h("div", { class: "row" },
        h("button", { class: "btn primary", onclick: () => saveDraft(d.own && d.name.trim().toLowerCase() === d.from.toLowerCase()) }, "Save"),
        h("button", { class: "btn", onclick: () => { T.draft = null; T.preview = null; render(); } }, "Cancel"))));
  out.push(editor);
  return out;
}

// ── Help ────────────────────────────────────────────────────────────────────
function helpPage() {
  const H = S.home || {};
  const qa = (q, ...a) => h("div", { class: "card flat" }, h("h3", {}, q), h("p", { class: "muted", style: { margin: "6px 0 0" } }, a));
  return [h("h1", {}, "Help"), h("p", { class: "sub" }, "Short answers to the usual questions."),
    qa("What do I need?", "A folder of .tif movies from the microscope, all filmed with the same calcium sensor and the same objective. Movies that the microscope split into two files are joined automatically."),
    qa("Does it change my movies?", "No. It only reads them. Everything it makes goes into new folders next to them; the results you want are in the folder called RESULTS."),
    qa("How long does it take?", "A 3-minute movie takes about 5 to 6 minutes on a Mac with an Apple chip and roughly 45 minutes on a Windows PC. You can close the window while it runs."),
    qa("What do the numbers mean?", "Open a recording under \"Look at the cells\" and unfold \"All the numbers of this recording\". Every number has a sentence next to it. The same sentences are in each Excel workbook."),
    qa("What is togetherness?", "A number from −1 to 1 that says how much the cells fire at the same moments (its technical name is STTC). Near 0 means each cell fires on its own; near 1 means they fire together."),
    qa("What does \"cells in clumps\" mean?", "The share of everything bright in the picture that sits in tight patches of at least 1500 µm² (about 6 to 10 cells). It is read from each movie's average picture, so it says how the cells sit, not how they fire. Tick \"mark the clumps\" on a recording to see exactly what was counted: a bright well edge can count as a clump. The measure was tuned on 10X pictures. At 20X, thick bundles of fibres and large neurons can count as clumps, so read 20X numbers as rough, and never set 10X numbers beside 20X ones."),
    qa("My wells differ in more than one way", "On \"Compare my groups\", add a label for each thing that differs (for example Genotype and Coating) and sort the wells under each. You can then compare the groups of one label on every well, or only on the wells of one group of another label, for example WT against mutant only on one coating."),
    qa("Can I check a well before I film it?", "Yes: \"Check before filming\" takes one picture or a few seconds of movie and tells you how clumped the cells are, next to the wells you have already analyzed."),
    qa("Every cell seems to fire right at the start", "Some movies fade fast in their first seconds, right after the light comes on, and that fade looks like one big flash of every cell. On \"Analyze my movies\", open \"More options\" and leave out the first 20 to 30 seconds. The results go into a folder of their own inside your folder, and the whole-movie results stay."),
    qa("I repeated the experiment on several plates", "\"Compare across plates\" takes the same groups on each plate and counts every plate once. That is the honest way to ask whether a difference repeats: wells on one plate share a batch of cells, so many wells on one plate are weaker evidence than a few plates. It needs at least three plates for a test."),
    qa("I filmed the same wells twice", "\"Before and after\" compares each well with itself: film, treat, film again into a second folder, and analyze both. Keep a few untreated wells on the plate, because time alone also changes a culture."),
    qa("How do I get graphs onto slides, or into a paper?", "Every comparison has a button called \"Slides and figures\". Tick the graphs, choose one to three per slide, and the program saves them at slide size (16:9) with large text, plus a PowerPoint file with one slide per picture if you want one. For a paper or a poster, tick the PDF and SVG box: those stay sharp at any size and their text can still be changed in a drawing program."),
    qa("One well went wrong. How do I leave it out?", "On \"Compare my groups\", click \"Leave out\" under your groups, say why (out of focus, no cells, a bubble), and click the well. It stays on the plate map, crossed out, and every comparison from then on skips it and writes down the reason. Decide this from how the well looks, not from its numbers."),
    qa("A well is marked with a ! and set against \"the other wells\"", "The program compares every recording with the rest of its own plate and points at the ones that stand out: cells that barely stand out from their surroundings (hazy or out of focus), far fewer cells, much smaller flashes, or a burst right at the start of a fading movie. It is a hint to look at that well, not a verdict, and the marks have not been checked on many real plates yet. It needs at least six recordings on the plate. Nothing is left out by itself: on \"Compare my groups\" each hint has a \"Leave out\" button, and you decide."),
    qa("What do I write in the methods section of my paper?", "Press \"Methods text\" on the whole-plate view or next to a comparison. The program writes out what it did to your movies with the settings it really used (how cells were found, how firing was read, how togetherness and bursts were measured, which wells were left out and why, which test compared the groups), with the papers to cite. It also lists what only you know: the cells, the sensor, the microscope. Read it against what you did before you use it."),
    qa("How many plates do I need?", "\"How many plates?\" starts from a comparison you already made and works out how many plates it would take to find that difference 4 times out of 5. It is a guide for planning, and it tends to be optimistic: a difference seen on a few plates is usually bigger than the true one. Type the smallest difference you would still care about to plan for that."),
    qa("How many seconds should I leave out at the start?", "Analyze the movies once as they are. Then, on \"Analyze my movies\" under \"More options\", press \"Suggest a number\": the program looks at when the cells fired and proposes one. Look at a few traces before you accept it."),
    qa("I filmed the same wells on several days", "\"Before and after\" takes more than two folders: press \"Add a later time point\" for each day and give each a short name. The graphs follow every well through all the days; the test compares the first day with the last."),
    qa("My cells are not found well", "Go to Cell settings, make your own setting from the nearest one, and use \"Show me the cells\" to try sizes until the outlines fit."),
    qa("Where is the program on this computer?", h("span", { class: "selectable" }, H.install || ""), ". Deleting that folder removes it completely."),
    h("div", { class: "row", style: { marginTop: "8px" } },
      h("button", { class: "btn", onclick: () => call("classic").then(() => toast("The older page is opening in your web browser.")).catch(oops) }, "Open the older page (rarely used tools)"),
      h("span", { class: "faint" }, "CaDence " + (H.version || "")))];
}

// ── start ───────────────────────────────────────────────────────────────────
(async function boot() {
  render();
  try { S.home = await call("home"); S.queue = S.home.queue || []; } catch (e) { oops(e); }
  render();
  // Pick up an analysis that is still running from before the app was opened.
  const running = S.home && S.home.recent.find((r) => r.running);
  if (running) openFolder(running.path).catch(oops);
})();

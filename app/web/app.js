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
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, bad ? 9000 : 3500);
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
const S = {
  page: "home", home: null, folder: null,
  sensor: null, profile: null, opts: { force: false, deleteBin: true, fps: "" },
  check: null, checking: false, status: null,
  res: { list: null, rec: null, data: null, fire: null, sel: null, trace: null, colour: "fired", img: "mean",
         small: false, bright: 100, view: { k: 1, x: 0, y: 0 }, busy: false,
         mode: "plate", metric: 3, flash: true, net: { on: false, min: 0.5, pairs: null, counted: 0, exact: true } },
  others: [], queue: [],
  cmp: { info: null, groups: [], active: 0, result: null, busy: false, dirty: false },
  set: { draft: null, preview: null, busy: false, movies: null, movie: null, area: null },
};
const PAGES = [["home", "Start", ""], ["analyze", "Analyze my movies", "1"], ["results", "Look at the cells", "2"],
               ["compare", "Compare my groups", "3"]];
const FOOT = [["settings", "Cell settings"], ["help", "Help"]];

function go(page) {
  S.page = page; tip(null);
  render();
  $("page").parentElement.scrollTop = 0;
  if (page === "results") loadResults().catch(oops);
  if (page === "compare") loadCompare().catch(oops);
  if (page === "settings") loadSettings().catch(oops);
  if (page === "home") call("home").then((r) => { S.home = r; S.queue = r.queue || []; if (S.page === "home") render(); }).catch(oops);
  if (page === "analyze") refreshBusy();
}

function render() { renderChrome(); renderPage(); }
function renderChrome() {
  const running = S.status && S.status.state === "running";
  $("nav").replaceChildren(...PAGES.map(([id, label, num]) =>
    h("button", { class: "navbtn" + (S.page === id ? " on" : ""), onclick: () => go(id) },
      num ? h("span", { class: "num" }, num) : h("span", { class: "num" }, "⌂"), label,
      id === "analyze" && running ? h("span", { class: "dot", title: "An analysis is running" }) : null)));
  $("navfoot").replaceChildren(...FOOT.map(([id, label]) =>
    h("button", { class: "navbtn" + (S.page === id ? " on" : ""), onclick: () => go(id) }, label)));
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
  page.className = "page" + (S.page === "results" ? " wide" : "");
  const draw = { home: homePage, analyze: analyzePage, results: resultsPage, compare: comparePage,
                 settings: settingsPage, help: helpPage }[S.page];
  page.replaceChildren(...[draw()].flat(9).filter((x) => x != null && x !== false));   // an empty slot must not show as the word "null"
  if (S.page === "results") afterResultsRender();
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
  S.check = null; S.status = info.run; S.opts = { force: false, deleteBin: true, fps: "" };
  movieStop();
  S.res = { ...S.res, list: null, rec: null, data: null, fire: null, sel: null, trace: null, view: { k: 1, x: 0, y: 0 },
            mode: "plate", net: { ...S.res.net, on: false, pairs: null } };
  S.cmp = { info: null, groups: [], active: 0, result: null, busy: false, dirty: false };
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
let checkTimer = 0, checkSeq = 0;
function maybeCheck() {
  clearTimeout(checkTimer);
  if (!S.folder || !S.sensor || !S.profile || (S.status && S.status.state === "running")) return;
  S.checking = true; S.check = null; render();
  const seq = ++checkSeq;
  checkTimer = setTimeout(async () => {
    try {
      const r = await call("check", { folder: S.folder.path, sensor: S.sensor, profile: S.profile,
        force: S.opts.force, fps: parseFloat(S.opts.fps) || null });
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
      await refreshFolder(); S.res.list = null; S.cmp.info = null;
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
      force: S.opts.force, delete_bin: S.opts.deleteBin, fps: parseFloat(S.opts.fps) || null });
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
      force: S.opts.force, delete_bin: S.opts.deleteBin, fps: parseFloat(S.opts.fps) || null });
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
    const lookBtn = h("button", { class: "btn primary", onclick: () => go("results") }, "Look at the cells");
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
      h("button", { class: "choice" + (S.sensor === s.key ? " on" : ""), title: s.note,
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
    h("details", { style: { marginTop: "12px" } }, h("summary", {}, "More options (most people can skip this)"),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: S.opts.deleteBin, onchange: (e) => { S.opts.deleteBin = e.target.checked; } }),
        h("span", {}, "Delete the large temporary file after each movie ", h("span", { class: "faint" }, "(0.6 to 2 GB each; only needed to redo cell finding inside the Suite2p program)"))),
      h("label", { class: "check" }, h("input", { type: "checkbox", checked: S.opts.force, onchange: (e) => { S.opts.force = e.target.checked; maybeCheck(); } }),
        h("span", {}, "Analyze movies again that were already analyzed")),
      h("label", { class: "field" }, "Frames per second",
        h("span", { class: "hint" }, "Only if the check below says it cannot tell how fast the movies were filmed. Leave empty otherwise."),
        h("input", { type: "number", min: "0", step: "any", value: S.opts.fps, style: { width: "120px" },
          onchange: (e) => { S.opts.fps = e.target.value; maybeCheck(); } })))));

  const c = S.check;
  const card = h("div", { class: "card" }, h("h2", {}, h("span", { class: "stepn" }, "3"), "Check, then start"));
  if (!S.sensor) card.append(h("p", { class: "muted" }, "Choose the sensor above to go on."));
  else if (S.checking || !c) card.append(h("p", { class: "muted" }, h("span", { class: "spin" }), "Reading your movies… (nothing is changed)"));
  else if (!c.ok) card.append(h("div", { class: "note bad" }, c.problem),
    c.details ? h("details", { open: true }, h("summary", {}, "Details"), h("pre", { class: "log selectable" }, c.details)) : null,
    h("button", { class: "btn", onclick: maybeCheck }, "Check again"));
  else {
    const words = { run: "will be analyzed", skip: "already done", redo: "will be analyzed again (new cell settings)" };
    for (const w of c.warnings) card.append(h("div", { class: "note warn" }, w));
    if (c.rows.length) card.append(h("table", { class: "t", style: { marginBottom: "14px" } },
      h("tr", {}, ["Movie", "Length", "Filmed at", "What will happen"].map((t) => h("th", {}, t))),
      c.rows.map((r) => h("tr", {}, h("td", {}, r.id), h("td", { class: "num" }, lenWords(r.sec)),
        h("td", { class: "num" }, r.fps == null ? "unknown" : (+r.fps.toPrecision(3)) + " frames per second"),
        h("td", {}, r.todo === "skip" ? h("span", { class: "chip good" }, words.skip) : words[r.todo])))));
    if (c.todo === 0 && c.rows.length) card.append(h("div", { class: "row" },
      h("div", { class: "grow" }, h("b", {}, "Every movie in this folder is already analyzed.")),
      h("button", { class: "btn primary big", onclick: () => go("results") }, "Look at the cells")));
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
  if (R.rec && !R.data && R.mode === "one") await loadRecording(R.rec);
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

function resultsPage() {
  const R = S.res;
  if (!S.folder) return needFolder("Choose a folder you have analyzed, or try the example movies.");
  if (!R.list) return h("div", { class: "empty" }, h("span", { class: "spin" }), "Reading the results…");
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
      h("b", {}, r.id, r.warnings && r.warnings.length ? h("i", { class: "flag", title: r.warnings.join("\n") }, "!") : null),
      h("span", {}, r.analyzed ? `${r.tiles[0].value} cells · ${r.tiles[1].value} fired · together ${short(r.tiles[3].value)}`
        : (r.note || "cells found, activity not measured yet")))));
  if (plate) return h("div", { class: "split" }, list, plateOverview());
  const d = R.data;
  const right = h("div", {});
  right.append(h("div", { class: "row", style: { marginBottom: "12px" } },
    h("h1", { class: "grow", style: { margin: 0 } }, R.rec || ""),
    d && d.workbook ? h("button", { class: "btn", onclick: () => call("open", { path: d.workbook }).catch(oops) }, "Open its Excel workbook") : null,
    h("button", { class: "btn", onclick: () => call("open", { path: S.folder.path + "/RESULTS" }).catch(oops) }, "Open the RESULTS folder"),
    h("button", { class: "btn primary", onclick: () => go("compare") }, "Next: compare my groups")));
  if (rec && rec.analyzed) right.append(h("div", { class: "tiles" }, rec.tiles.map((t) =>
    h("div", { class: "tile" }, h("b", {}, short(t.value) || "–"), h("span", {}, t.label)))));
  if (!d) { right.append(h("div", { class: "empty" }, h("span", { class: "spin" }), "Opening the recording…")); return h("div", { class: "split" }, list, right); }
  if (!d.analyzed) right.append(h("div", { class: "note warn" }, "The cells of this movie were found, but its activity has not been measured yet. Go to ",
    h("b", {}, "Analyze my movies"), " and press Start to finish it."));
  const cautions = [...((rec && rec.warnings) || []), ...((R.fire && R.fire.warnings) || [])];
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
  drawStage(); drawLegend(); drawCellPanel(); drawRaster(); drawMovieBar(); drawNetNote(); movieCursor();
}

// ── The whole plate at a glance ─────────────────────────────────────────────
const num = (v) => { const x = parseFloat(String(v == null ? "" : v).replace("%", "")); return Number.isFinite(x) ? x : null; };
function plateOverview() {
  const R = S.res, done = R.list.filter((r) => r.analyzed);
  const right = h("div", {});
  right.append(h("div", { class: "row", style: { marginBottom: "12px" } },
    h("h1", { class: "grow", style: { margin: 0, whiteSpace: "nowrap" } }, "Whole plate"),
    done.length ? h("button", { class: "btn", onclick: makeReport, title: "One page with every recording and the comparison, to print or share" }, "Make a report") : null,
    h("button", { class: "btn", onclick: () => call("open", { path: S.folder.path + "/RESULTS" }).catch(oops) }, "Open the RESULTS folder"),
    h("button", { class: "btn primary", onclick: () => go("compare") }, "Next: compare my groups")));
  if (!done.length) { right.append(h("div", { class: "note warn" }, "Nothing here has been fully analyzed yet. Go to ", h("b", {}, "Analyze my movies"), " and press Start.")); return right; }
  const labels = done[0].tiles.map((t) => t.label), m = Math.min(R.metric, labels.length - 1);
  const vals = done.map((r) => num(r.tiles[m].value)).filter((v) => v != null);
  let lo = Math.min(0, ...vals), hi = Math.max(...vals, 0);
  if (m === 3) { lo = Math.min(0, lo); hi = Math.max(1, hi); }
  if (m === 1) hi = Math.max(100, hi);
  if (hi <= lo) hi = lo + 1;
  const tile = (r, small) => {
    const v = r.analyzed ? num(r.tiles[m].value) : null;
    const t = v == null ? null : (v - lo) / (hi - lo);
    const quad = (r.id.match(/_s(\d+)$/) || [])[1];
    return h("button", { class: "pq" + (small ? " small" : "") + (v == null ? " none" : ""),
      style: v == null ? {} : { background: ramp(t), color: t > 0.6 ? "#111" : "#fff" },
      title: r.id + (r.analyzed ? "\n" + r.tiles.map((x) => `${x.label}: ${short(x.value) || "–"}`).join("\n") : "\nnot analyzed yet") +
        (r.warnings && r.warnings.length ? "\n\n" + r.warnings.join("\n") : ""),
      onclick: () => loadRecording(r.id) },
      small ? (quad ? "s" + quad : "") : h("b", {}, r.id), h("span", {}, v == null ? "–" : short(String(r.tiles[m].value))),
      r.warnings && r.warnings.length ? h("i", { class: "flag" }, "!") : null);
  };
  const byWell = new Map(), loose = [];
  for (const r of R.list) { if (r.well) { if (!byWell.has(r.well)) byWell.set(r.well, []); byWell.get(r.well).push(r); } else loose.push(r); }
  const rows = [...new Set([...byWell.keys()].map((w) => w[0]))].sort(), cols = [...new Set([...byWell.keys()].map((w) => w.slice(1)))].sort();
  const card = h("div", { class: "card" },
    h("div", { class: "row", style: { marginBottom: "10px" } },
      h("label", { class: "grow" }, "Colour the wells by ", h("select", { onchange: (e) => { R.metric = +e.target.value; renderPage(); } },
        labels.map((l, i) => h("option", { value: i, selected: i === m }, l.toLowerCase())))),
      h("span", { class: "legend", style: { margin: 0 } }, h("span", {}, short(String(+lo.toFixed(2))) + " ",
        h("i", { class: "ramp", style: { background: `linear-gradient(90deg, ${[0, .25, .5, .75, 1].map(ramp).join(",")})` } }), " " + short(String(+hi.toFixed(2)))))));
  if (byWell.size) card.append(h("table", { class: "plate" },
    h("tr", {}, h("th", {}), cols.map((c) => h("th", { style: { cursor: "default" } }, c))),
    rows.map((rw) => h("tr", {}, h("th", { style: { cursor: "default" } }, rw), cols.map((c) => {
      const recs = byWell.get(rw + c);
      if (!recs) return h("td", {}, h("div", { class: "pwell" }));
      return h("td", {}, h("div", { class: "pwell" + (recs.length > 1 ? " quads" : "") }, recs.map((r) => tile(r, recs.length > 1))));
    })))));
  if (loose.length) card.append(h("div", { class: "ploose" }, loose.map((r) => tile(r, false))));
  card.append(h("p", { class: "faint", style: { margin: "10px 0 0" } }, "Click a well to open it. ",
    [...byWell.values()].some((x) => x.length > 1) ? "A well filmed in several places shows one small square per place (s1, s2, …). " : "",
    "A ! marks a recording with something worth knowing; point at it to read what."));
  right.append(card);
  const sameText = new Map();          // one line per caution, with every recording it applies to
  for (const r of R.list) for (const w of r.warnings || []) {
    const key = w;
    if (!sameText.has(key)) sameText.set(key, { text: w, recs: [] });
    sameText.get(key).recs.push(r.id);
  }
  if (sameText.size) right.append(h("div", { class: "card" }, h("h2", {}, "Worth knowing"),
    h("table", { class: "t" }, [...sameText.values()].map((g) => h("tr", {},
      h("td", { style: { width: "30%" } }, g.recs.map((id, i) => [i ? ", " : "", h("button", { class: "btn link", onclick: () => loadRecording(id) }, id)])),
      h("td", { class: "muted" }, g.recs.length > 1 ? g.text.replace(/^This movie is/, "These movies are") : g.text))))));
  right.append(h("div", { class: "card" }, h("h2", {}, "Every recording"),
    h("table", { class: "t" }, h("tr", {}, h("th", {}, "Recording"), labels.map((l) => h("th", { class: "num" }, l))),
      R.list.map((r) => h("tr", { class: "click", onclick: () => loadRecording(r.id) }, h("td", {}, h("b", {}, r.id)),
        r.analyzed ? r.tiles.map((t) => h("td", { class: "num" }, short(String(t.value)) || "–"))
          : h("td", { colspan: labels.length, class: "muted" }, r.note || "cells found, activity not measured yet"))))));
  return right;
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
async function loadCompare() {
  if (!S.folder) return;
  const C = S.cmp;
  try {
    const info = await call("compare_info", { folder: S.folder.path });
    C.info = info; C.error = null;
    if (!C.groups.length) {
      const saved = info.groups ? Object.entries(info.groups).map(([name, units]) => ({ name, units: units.slice() })) : [];
      C.groups = saved.length ? saved : [{ name: "", units: [] }, { name: "", units: [] }];
      C.result = info.result; C.dirty = false;
    }
  } catch (e) { C.info = null; C.error = e.message; }
  if (S.page === "compare") render();
}
function syncNames(i) {
  const name = S.cmp.groups[i].name;
  document.querySelectorAll(`[data-gname="${i}"]`).forEach((el) => {
    el.textContent = el.tagName === "OPTION" ? (name || `group ${i + 1}`) : name.slice(0, 8);
  });
}
function groupOf(unit) { return S.cmp.groups.findIndex((g) => g.units.includes(unit)); }
function paint(units) {
  const C = S.cmp, g = C.groups[C.active];
  if (!g) return;
  const allIn = units.every((u) => g.units.includes(u));
  for (const other of C.groups) other.units = other.units.filter((u) => !units.includes(u));
  if (!allIn) g.units.push(...units);
  C.dirty = true; render();
}
async function runCompare() {
  const C = S.cmp;
  const groups = {};
  for (const g of C.groups) if (g.units.length) groups[g.name.trim() || ""] = (groups[g.name.trim() || ""] || []).concat(g.units);
  if (Object.keys(groups).some((n) => !n)) { toast("Give every group a name first, for example WT and KCNT1.", true); return; }
  C.busy = true; render();
  try { C.result = await call("compare", { folder: S.folder.path, groups }); C.dirty = false; }
  catch (e) { oops(e); }
  C.busy = false; render();
}
function comparePage() {
  const C = S.cmp, info = C.info;
  if (!S.folder) return needFolder("Choose a folder you have analyzed, or try the example movies.");
  if (C.error) return h("div", { class: "card empty" }, h("h2", {}, "Nothing to compare yet"), h("p", {}, C.error),
    h("button", { class: "btn primary", onclick: () => go("analyze") }, "Analyze my movies"));
  if (!info) return h("div", { class: "empty" }, h("span", { class: "spin" }), "Reading the results…");
  const col = (i) => info.colours[i % info.colours.length];
  const out = [h("h1", {}, "Compare my groups"),
    h("p", { class: "sub" }, info.kind === "wells"
      ? `${plural(info.wells.length, "well")} analyzed.` + (info.pooled ? ` They were filmed as ${info.n_recordings} recordings (several places per well); the recordings of a well are combined, so each well counts once.` : "")
      : `${plural(info.recordings.length, "recording")} analyzed. Their names are not plate wells (like B02), so each recording counts as one sample.`)];
  if (info.left_out.length) out.push(h("div", { class: "note" }, "Left out, because their names are not wells: " + info.left_out.join(", ")));

  const groupsBox = h("div", { class: "groups" },
    C.groups.map((g, i) => h("div", { class: "group" + (i === C.active ? " on" : ""), onclick: (e) => { if (e.target.tagName !== "INPUT" && C.active !== i) { C.active = i; render(); } } },
      h("span", { class: "sw", style: { background: col(i) } }),
      h("input", { type: "text", placeholder: i === 0 ? "name, e.g. WT" : i === 1 ? "name, e.g. KCNT1" : "name", value: g.name,
        onfocus: () => { if (C.active !== i) { C.active = i; document.querySelectorAll(".group").forEach((el, k) => el.classList.toggle("on", k === i)); } },
        oninput: (e) => { g.name = e.target.value; C.dirty = true; syncNames(i); } }),
      h("span", { class: "faint" }, String(g.units.length)),
      C.groups.length > 2 ? h("button", { class: "x", title: "Remove this group", onclick: (e) => { e.stopPropagation(); C.groups.splice(i, 1); C.active = Math.min(C.active, C.groups.length - 1); C.dirty = true; render(); } }, "×") : null)),
    C.groups.length < 4 ? h("button", { class: "btn link", style: { textAlign: "left" }, onclick: () => { C.groups.push({ name: "", units: [] }); C.active = C.groups.length - 1; render(); } }, "+ Add a group") : null);

  let picker;
  if (info.kind === "wells") {
    const has = new Set(info.wells);
    picker = h("table", { class: "plate" },
      h("tr", {}, h("th", {}), info.cols.map((c) => h("th", { title: "Put this whole column in the group", onclick: () => paint(info.wells.filter((w) => w.slice(1) === c)) }, c))),
      info.rows.map((r) => h("tr", {}, h("th", { title: "Put this whole row in the group", onclick: () => paint(info.wells.filter((w) => w[0] === r)) }, r),
        info.cols.map((c) => {
          const w = r + c, gi = groupOf(w);
          if (!has.has(w)) return h("td", {}, h("div", { class: "well none" }, "·"));
          return h("td", {}, h("button", { class: "well has" + (gi >= 0 ? " in" : ""), style: gi >= 0 ? { background: col(gi) } : {}, onclick: () => paint([w]) },
            h("span", {}, w), gi >= 0 ? h("span", { "data-gname": gi, style: { fontWeight: 500, fontSize: "11px" } }, C.groups[gi].name.slice(0, 8)) : null));
        }))));
  } else {
    picker = h("table", { class: "t", style: { maxWidth: "520px" } }, info.recordings.map((rid) => {
      const gi = groupOf(rid);
      return h("tr", {}, h("td", {}, rid), h("td", {}, h("select", { onchange: (e) => {
        for (const g of C.groups) g.units = g.units.filter((u) => u !== rid);
        if (e.target.value !== "") C.groups[+e.target.value].units.push(rid);
        C.dirty = true; render();
      } }, h("option", { value: "", selected: gi < 0 }, "left out"),
        C.groups.map((g, i) => h("option", { value: i, selected: gi === i, "data-gname": i }, g.name || `group ${i + 1}`)))));
    }));
  }
  const named = C.groups.filter((g) => g.units.length);
  out.push(h("div", { class: "card" },
    h("h2", {}, h("span", { class: "stepn" }, "1"), info.kind === "wells" ? "Which wells belong to which group?" : "Which group is each recording in?"),
    h("p", { class: "muted" }, info.kind === "wells"
      ? "Name your groups on the right. Click a group, then click its wells. Click a row letter or a column number to take a whole row or column. Click a well again to leave it out."
      : "Name your groups on the right, then choose a group for each recording."),
    h("div", { class: "row", style: { alignItems: "flex-start", gap: "28px" } }, h("div", { style: { overflowX: "auto" } }, picker), groupsBox),
    h("div", { class: "row", style: { marginTop: "16px" } },
      h("button", { class: "btn primary big", disabled: C.busy || named.length < 2, onclick: runCompare },
        C.busy ? [h("span", { class: "spin" }), "Comparing…"] : "Compare"),
      h("div", { class: "grow muted" }, named.length < 2 ? "Put wells in at least two groups to compare them."
        : named.length > 2 ? `The graphs and the test compare the first two groups. The Excel file lists all ${named.length}.` : "Takes up to a minute for a full plate."))));

  const res = C.result;
  if (res) {
    const card = h("div", { class: "card" });
    card.append(h("div", { class: "row", style: { marginBottom: "10px" } },
      h("h2", { class: "grow" }, h("span", { class: "stepn" }, "2"), "The comparison",
        h("span", { class: "faint", style: { fontWeight: 400 } }, `  ${res.names.map((n, i) => `${n}: ${res.counts[i]}`).join(" · ")} · made ${res.made}`)),
      h("button", { class: "btn", onclick: () => call("open", { path: res.workbook }).catch(oops) }, "Open the Excel file"),
      h("button", { class: "btn", onclick: makeReport, title: "One page with every recording and the comparison, to print or share" }, "Make a report"),
      h("button", { class: "btn", onclick: () => call("open", { path: S.folder.path + "/RESULTS" }).catch(oops) }, "Open its folder")));
    if (C.dirty) card.append(h("div", { class: "note warn" }, "You changed the groups since this comparison. Press Compare to update it."));
    if (res.stale) card.append(h("div", { class: "note warn" }, "The movies were analyzed again after this comparison was made. Press Compare to update it."));
    for (const w of res.warnings) card.append(h("div", { class: "note warn" }, w));
    const pic = (g) => h("figure", {}, h("figcaption", {}, g.title), h("img", { src: "/picture?file=" + encodeURIComponent(g.file) + "&t=" + encodeURIComponent(res.made), alt: g.title }));
    if (res.graphs.length) {
      card.append(h("div", { class: "graphs" }, res.graphs.map(pic)));
      card.append(h("p", { style: { marginTop: "14px" } }, h("b", {}, "How to read a graph. "), "Each dot is one well. The thick line is the group's average. The p-value says how easily chance alone could give a difference this big: smaller means harder to explain by chance, and below 0.05 is the usual cut-off."));
      card.append(h("p", { class: "muted" }, "With jGCaMP8, how often cells fired is an estimate: one bright flash can count as several firings. This is one plate: wells on the same plate share the same cells and the same day, so repeat it on other plates before you rely on a difference. Many measures are tested at once, so one small p-value on its own can be luck."));
      if (res.more_graphs.length) card.append(h("details", {}, h("summary", {}, `All the other graphs (${res.more_graphs.length})`),
        h("div", { class: "graphs small", style: { marginTop: "10px" } }, res.more_graphs.map(pic))));
    }
    for (const t of res.tables) card.append(h("h3", { style: { margin: "14px 0 6px" } }, t.title),
      h("div", { style: { overflowX: "auto" } }, h("table", { class: "t selectable" }, h("tr", {}, t.head.map((x) => h("th", {}, x))),
        t.rows.map((r) => h("tr", {}, r.map((v, i) => h("td", { class: i ? "num" : "" }, v)))))));
    out.push(card);
  }
  return out;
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

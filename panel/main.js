/* Coconut Studio — Premiere Pro panel (UXP, Premiere 25.6+)
 * Subtitles · Cuts · Download. The work is done by the Coconut Studio helper on this PC
 * (http://127.0.0.1:47811): free models, nothing uploaded. The panel reads the sequence,
 * shows results, jumps the playhead, and imports files back into the project.
 */
const ppro = require("premierepro");
const uxp = require("uxp");

const HELPERS = ["http://127.0.0.1:47811", "http://localhost:47811"]; let HELPER = HELPERS[0];
const EL = {};
document.querySelectorAll("[id]").forEach((e) => { EL[e.id] = e; });
const $ = (id) => EL[id] || document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const closestBtn = (el) => { while (el && !(el.classList && el.classList.contains("b"))) el = el.parentElement; return el; };
const isAr = (t) => /[\u0600-\u06FF]/.test(t || "");
function tc(sec) {
  sec = Math.max(0, sec || 0);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = Math.floor(sec % 60);
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}
const dur = (s) => (s >= 60 ? `${Math.floor(s / 60)}m ${Math.round(s % 60)}s` : `${s.toFixed(1)}s`);
function status(t) { $("status").textContent = t || ""; }

/* ── state ── */
let helperOk = false, cfg = {};
let tab = localStorage.getItem("cs.tab") || "subs";
let lang = localStorage.getItem("cs.lang") || "auto";
let theme = localStorage.getItem("cs.theme") === "dark" ? "dark" : "light";
let tx = null;           // {segments, items, key}
let jobId = null;
let cuts = [], cutSet = null; // cutSet: the sequence the cuts were found on {key, seq, items}
let editIdx = null;

/* ── helper API ── */
async function api(path, body) {
  const res = await fetch(HELPER + path, {
    method: body ? "POST" : "GET",
    headers: { "content-type": "application/json", "X-Coconut": "studio" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Helper error (" + res.status + ")");
  return data;
}
async function findHelper() { const errs = []; for (const u of HELPERS) { HELPER = u; try { return await api("/api/health"); } catch (e) { errs.push(u.slice(7) + ": " + ((e && e.message) || e)); } } throw new Error(errs.join(" | ")); } async function checkHelper() {
  try {
    const h = await findHelper();
    helperOk = true; cfg = h.config || {};
    const miss = Object.entries(h.models || {}).filter(([, v]) => !v).map(([k]) => k);
    $("dot").className = "dot " + (miss.length ? "bad" : "ok");
    $("helperState").textContent = miss.length ? "Helper running — missing: " + miss.join(", ") + " (run setup.ps1)" : "Helper running — everything stays on this PC";
    $("folder").textContent = cfg.downloadDir || "";
    $("verLine").textContent = "Version " + h.version + (h.update ? ". " + h.update + " is ready: it installs by itself after you close Premiere." : ". New versions install by themselves.");
    hasV2 = !!h.largeV2; showModel(); // only where it has been downloaded
    $("ytBrowser").value = cfg.ytBrowser || "";
    $("threads").value = String(cfg.threads || 8);
  } catch (_) {
    helperOk = false;
    $("dot").className = "dot bad";
    $("helperState").textContent = "Helper not running"; $("helperErr").textContent = (_ && _.message) || String(_);
  }
  showTab(tab);
}

/* ── Premiere ── */
async function sequence() {
  const project = await ppro.Project.getActiveProject();
  if (!project) throw new Error("Open a project first");
  const seq = await project.getActiveSequence();
  if (!seq) throw new Error("Open a sequence first");
  return { project, seq };
}
async function seqName(seq) { try { return typeof seq.getName === "function" ? await seq.getName() : seq.name; } catch (_) { return "Sequence"; } }
async function jumpTo(sec) {
  try {
    const { seq } = await sequence();
    await seq.setPlayerPosition(ppro.TickTime.createWithSeconds(Math.max(0, sec)));
  } catch (e) { status(e.message); }
}
/* Which audio tracks each tab listens to: "all" (muted ones left out) or a list */
let trackCount = 1;
const sound = {};
for (const k of ["subs", "cuts"]) {
  try { sound[k] = JSON.parse(localStorage.getItem("cs.sound." + k)); } catch (_) { /* first time */ }
  if (!Array.isArray(sound[k]) || !sound[k].length) sound[k] = "all";
}
let drawnTracks = 0;
async function fillTracks() {
  try { const { seq } = await sequence(); trackCount = await seq.getAudioTrackCount(); } catch (_) { trackCount = trackCount || 1; }
  if (drawnTracks !== trackCount) renderTracks();
}
const chosenTracks = (k) => (sound[k] === "all" ? [] : sound[k].filter((i) => i < trackCount));
function renderTracks() {
  drawnTracks = trackCount;
  for (const k of ["subs", "cuts"]) {
    const on = chosenTracks(k);
    $(k + "Tracks").innerHTML = `<div class="b chipb${on.length ? "" : " on"}" data-t="all">All tracks</div>` +
      Array.from({ length: trackCount }, (_, i) => `<div class="b chipb${on.includes(i) ? " on" : ""}" data-t="${i}">A${i + 1}</div>`).join("");
  }
}
function pickTrack(k, t) {
  const now = new Set(chosenTracks(k));
  if (t === "all") now.clear(); else now.has(Number(t)) ? now.delete(Number(t)) : now.add(Number(t));
  sound[k] = now.size ? [...now].sort((a, b) => a - b) : "all"; // none left = all
  localStorage.setItem("cs.sound." + k, JSON.stringify(sound[k]));
  renderTracks();
}
const tryGet = async (fn, other) => { try { const v = await fn(); return v == null ? other : v; } catch (_) { return other; } };
/* One track's clips → [{path, srcIn, srcOut, seqStart, seqEnd, track}] (seconds). Switched-off clips are left out;
   count.noFile counts titles, nests and anything else without a file of its own. */
const rawItem = new Map(); // path → the project's own item, as Premiere gave it
async function readTrack(track, t, count) {
  const items = [];
  for (const ti of await track.getTrackItems(ppro.Constants.TrackItemType.CLIP, false)) {
    if (await tryGet(() => ti.isDisabled(), false)) continue;
    const path = await tryGet(async () => ppro.ClipProjectItem.cast(await ti.getProjectItem()).getMediaFilePath(), "");
    if (!path) { count.noFile++; continue; }
    const st = await ti.getStartTime(), inP = await ti.getInPoint(), outP = await ti.getOutPoint();
    const len = outP.seconds - inP.seconds;
    const seqEnd = await tryGet(async () => (await ti.getEndTime()).seconds, st.seconds + len);
    if (Math.abs(seqEnd - st.seconds - len) > 0.1) count.speed++;
    if (count.media && !count.media.has(path)) { const raw = await ti.getProjectItem(), clip = ppro.ClipProjectItem.cast(raw); count.media.set(path, clip); rawItem.set(path, raw); }
    items.push({ path, srcIn: inP.seconds, srcOut: outP.seconds, seqStart: st.seconds, seqEnd, track: t });
  }
  return items;
}
/* The clips on the chosen audio tracks. Several tracks are mixed by the helper before it listens,
   so two mics never give lines twice. "All" leaves muted tracks out. */
async function trackItems(k) {
  const { seq } = await sequence();
  trackCount = await seq.getAudioTrackCount();
  const some = chosenTracks(k), all = !some.length;
  const tracks = all ? Array.from({ length: trackCount }, (_, i) => i) : some;
  if (!tracks.length) throw new Error("Pick at least one audio track");
  const items = [], count = { noFile: 0, speed: 0 };
  for (const t of tracks) {
    const track = await seq.getAudioTrack(t);
    if (!track || (all && await tryGet(() => track.isMuted(), false))) continue;
    items.push(...await readTrack(track, t, count));
  }
  if (!items.length) throw new Error(count.noFile ? "Those clips are nested or multicam: open the nested sequence and do it there" : "No clips with media on " + (tracks.length > 1 ? "those audio tracks" : "that audio track"));
  items.sort((a, b) => a.seqStart - b.seqStart);
  return items;
}
/* Every video and audio track, for the rough cut */
async function timeline() {
  const { seq } = await sequence();
  const count = { noFile: 0, speed: 0, media: new Map() }, video = [], audio = [];
  for (let i = 0, n = await seq.getVideoTrackCount(); i < n; i++) video.push(await readTrack(await seq.getVideoTrack(i), i, count));
  for (let i = 0, n = await seq.getAudioTrackCount(); i < n; i++) audio.push(await readTrack(await seq.getAudioTrack(i), i, count));
  const ticks = Number(await tryGet(() => seq.getTimebase(), 0));
  const size = await tryGet(() => seq.getFrameSize(), {});
  const par = await tryGet(async () => String(await (await seq.getSettings()).getVideoPixelAspectRatio()), "");
  return { video, audio, count, par, fps: ticks > 0 ? 254016000000 / ticks : undefined, width: size.width, height: size.height };
}
const seqKey = async (seq) => String(await tryGet(() => seq.guid.toString(), "") || await seqName(seq));
const sig = (items) => items.map((it) => `${it.path}|${it.srcIn.toFixed(1)}|${it.srcOut.toFixed(1)}|${it.seqStart.toFixed(1)}`).join("\n");
/* Cuts are times on the sequence: if it was edited since, or another one is open, they'd land in the wrong place */
async function checkSame() {
  const { seq } = await sequence();
  if (cutSet.key !== await seqKey(seq)) throw new Error(`These cuts are for "${cutSet.seq}": open that sequence first`);
  const tracks = new Set(cutSet.items.map((it) => it.track || 0)), now = [];
  for (const t of tracks) {
    const track = await seq.getAudioTrack(t);
    if (track) now.push(...await readTrack(track, t, { noFile: 0, speed: 0 }));
  }
  now.sort((a, b) => a.seqStart - b.seqStart);
  const by = (l) => sig(l).split("\n").sort().join("\n");
  if (by(now) !== by(cutSet.items)) throw new Error("The sequence was edited since: find the cuts again");
}
/* The transcript with its fixes and the ticked cuts are kept by the helper, per sequence */
let saveTimer = null;
function save() {
  if (!tx || !tx.key) return;
  clearTimeout(saveTimer);
  const data = { key: tx.key, data: { tx } };
  saveTimer = setTimeout(() => api("/api/state", data).catch((e) => status("Couldn't save your fixes: " + e.message)), 400);
}
/* Cuts are kept apart from the transcript: neither needs the other */
let cutTimer = null;
function saveCuts() {
  if (!cutSet) return;
  clearTimeout(cutTimer);
  const data = { key: "cuts:" + cutSet.key, data: { cuts, cutSet } };
  cutTimer = setTimeout(() => api("/api/state", data).catch((e) => status("Couldn't save the cuts: " + e.message)), 200);
}
let openKey = null;
async function restore() {
  if (!helperOk || jobId) return;
  let seq; try { seq = (await sequence()).seq; } catch (_) { return; }
  const key = await seqKey(seq);
  if (key === openKey) return;
  const { data } = await api("/api/state", { key });
  let kept = (await api("/api/state", { key: "cuts:" + key })).data;
  if (jobId || cutJob) return;
  openKey = key;
  if (editIdx != null) closeEdit();
  tx = data ? data.tx : null;
  if (kept && kept.cuts.some((c) => c.type !== "silence")) kept = null; // cuts from an older version
  cuts = kept ? kept.cuts : []; cutSet = kept ? kept.cutSet : null;
  renderTx(); renderCuts(); fillTracks();
}
async function importFile(path) {
  const { project } = await sequence();
  const root = await project.getRootItem();
  const ok = await project.importFiles([path], true, root, false);
  if (ok === false) throw new Error("Premiere didn't import " + path);
}

/* ── tabs / theme / settings ── */
function showTab(t) {
  tab = t; localStorage.setItem("cs.tab", t);
  document.querySelectorAll("#tabs .b").forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
  ["subs", "cuts", "dl"].forEach((id) => $(id).classList.toggle("hidden", !helperOk || id !== t));
  $("noHelper").classList.toggle("hidden", helperOk);
  if (t === "cuts") fillTracks();
  if (t === "dl") loadDownloads();
}
function applyTheme() {
  document.body.classList.toggle("light", theme === "light");
  $("theme").textContent = theme === "light" ? "☾" : "☀";
  document.querySelectorAll("#themeSeg .b").forEach((b) => b.classList.toggle("on", b.dataset.theme === theme));
}

/* ══ Subtitles ══ */
function setJob(on, msg, p) {
  $("job").classList.toggle("hidden", !on);
  if (msg != null) $("jobMsg").textContent = msg;
  if (p != null) $("jobBar").style.width = Math.round(p * 100) + "%";
  $("go").classList.toggle("busy", on);
}
let jobSeq = {}; // the sequence the running job belongs to: another may be open when it ends
function endJob() { jobId = null; localStorage.removeItem("cs.job"); setJob(false); }
async function transcribe() {
  if (jobId) return;
  try {
    status("");
    const { seq } = await sequence();
    const items = await trackItems("subs");
    const forSeq = { key: await seqKey(seq), seq: await seqName(seq) };
    const j = await api("/api/transcribe", { items, lang, model: modelNow(), hint: $("hint").value.trim() });
    jobId = j.id; jobSeq = forSeq;
    localStorage.setItem("cs.job", JSON.stringify({ id: jobId, seq: jobSeq }));
    setJob(true, "Waiting for the helper…", 0);
    pollJob();
  } catch (e) { status(e.message); }
}
async function pollJob() {
  if (!jobId) return;
  try {
    const j = await api("/api/jobs/" + jobId);
    setJob(true, j.msg, j.progress);
    if (j.status === "done") {
      endJob();
      if (editIdx != null) closeEdit();
      tx = { segments: j.result.segments, items: j.result.items, model: j.result.model, key: jobSeq.key, seq: jobSeq.seq || "Sequence" };
      openKey = tx.key;
      if (cutSet && cutSet.key !== tx.key) { cuts = []; cutSet = null; renderCuts(); }
      renderTx(); save();
      status("Done — " + tx.segments.length + " lines");
      return;
    }
    if (j.status === "error" || j.status === "cancelled") { endJob(); status(j.status === "cancelled" ? "Cancelled" : j.error); return; }
  } catch (e) {
    if (/No such job/.test(e.message)) { endJob(); status("The helper was restarted: press Transcribe again"); return; }
    status("Waiting for the helper…");
  }
  setTimeout(pollJob, 1000);
}
/* which model writes, how long a line may be, and the transcript folded away until it's wanted */
let hasV2 = true, linesOpen = false, maxWords = Number(localStorage.getItem("cs.maxWords")) || 5;
const modelNow = () => (hasV2 && localStorage.getItem("cs.model") === "large-v2" ? "large-v2" : "jordanian");
function showModel() {
  document.querySelectorAll("#model .mcard").forEach((c) => {
    c.classList.toggle("on", c.dataset.model === modelNow());
    c.classList.toggle("off", c.dataset.model === "large-v2" && !hasV2);
  });
}
function setWords(n) {
  maxWords = Math.max(1, Math.min(10, n));
  localStorage.setItem("cs.maxWords", String(maxWords));
  $("words").innerHTML = Array.from({ length: 10 }, (_, i) => `<div class="b num${i + 1 === maxWords ? " on" : ""}" data-n="${i + 1}">${i + 1}</div>`).join("");
}
function showLines(open) {
  linesOpen = open;
  if (!open && editIdx != null) closeEdit();
  $("txBody").classList.toggle("hidden", !open);
  $("txArrow").textContent = open ? "▾" : "▸";
  $("txOpen").textContent = open ? "Hide" : "Show";
}
function renderTx() {
  $("tx").classList.toggle("hidden", !tx);
  if (!tx) return;
  const words = tx.segments.reduce((n, s) => n + (s.words || []).length, 0);
  $("txInfo").textContent = `${tx.segments.length} lines · ${words} words${tx.model ? " · " + (tx.model === "large-v2" ? "Whale" : "Jordanian") : ""}`;
  $("lines").innerHTML = tx.segments.map((s, i) => {
    const rtl = isAr(s.text);
    return `<div class="line" data-i="${i}"><span class="b tc" data-jump="${s.start}">${tc(s.start)}</span>` +
      `<span class="txt" dir="${rtl ? "rtl" : "ltr"}" data-edit="${i}">${s.text ? esc(s.text) : "(couldn't make this out: listen, then type it here)"}</span>` +
      `<span class="lg">${s.lang === "ar" ? "AR" : s.lang === "en" ? "EN" : ""}</span></div>`;
  }).join("");
}
function closeEdit() {
  $("editBox").classList.add("hidden");
  $("txBody").insertBefore($("editBox"), $("lines")); // out of the list before it's drawn again
  editIdx = null;
}
function openEdit(i) {
  if (editIdx === i) return;
  closeEdit();
  editIdx = i;
  const s = tx.segments[i];
  $("editTc").textContent = tc(s.start);
  $("editText").value = s.text;
  const line = document.querySelectorAll("#lines .line")[i];
  line.parentElement.insertBefore($("editBox"), line.nextSibling); // right under the line
  $("editBox").classList.remove("hidden");
  setTimeout(() => $("editText").focus(), 50);
}
/* New text for a line: unchanged words keep their exact times, changed ones share the time in between */
function setText(s, text) {
  const ws = text.split(" "), old = s.words || [];
  let a = 0, z = 0;
  while (a < ws.length && a < old.length && ws[a] === old[a].w) a++;
  while (z < ws.length - a && z < old.length - a && ws[ws.length - 1 - z] === old[old.length - 1 - z].w) z++;
  const mid = ws.slice(a, ws.length - z), gone = old.slice(a, old.length - z);
  const from = gone.length ? gone[0].start : a ? old[a - 1].end : s.start;
  const to = Math.max(from, gone.length ? gone[gone.length - 1].end : z ? old[old.length - z].start : s.end);
  const total = mid.reduce((n, w) => n + w.length, 0) || 1;
  let t = from;
  const fresh = mid.map((w) => { const d = (to - from) * w.length / total, o = { w, start: +t.toFixed(2), end: +(t + d).toFixed(2) }; t += d; return o; });
  if (gone.length && gone[gone.length - 1].b && fresh.length) fresh[fresh.length - 1].b = gone[gone.length - 1].b; // the sentence still ends here
  else if (gone.length && gone[gone.length - 1].b && !fresh.length && a) old[a - 1].b = gone[gone.length - 1].b;
  s.words = [...old.slice(0, a), ...fresh, ...old.slice(old.length - z)];
  s.text = text;
}
function saveEdit() {
  if (editIdx == null) return;
  const i = editIdx, s = tx.segments[i];
  const text = String($("editText").value || "").replace(/\s+/g, " ").trim();
  closeEdit();
  if (text === s.text) return;
  if (text) setText(s, text); else tx.segments.splice(i, 1); // emptied = remove the line
  renderTx(); save();
}
function replaceAll() {
  const find = $("find").value.trim(), repl = $("repl").value.trim();
  if (!tx || !find) return status("Type what to find");
  if (editIdx != null) closeEdit();
  let n = 0;
  tx.segments.forEach((s) => {
    const parts = s.text.split(find);
    if (parts.length < 2) return;
    const text = parts.join(repl).replace(/\s+/g, " ").trim();
    if (!text) return; // never empties a whole line
    n += parts.length - 1; setText(s, text);
  });
  renderTx(); if (n) save();
  status(n ? `Replaced ${n}` : `"${find}" isn't in the transcript`);
}
async function makeSubs(format) {
  if (!tx) return;
  try {
    const name = `${tx.seq} - ${format === "txt" ? "transcript" : "subtitles"}${maxWords === 1 && format !== "txt" ? " (one word)" : ""}`;
    const outDir = tx.items[0].path.replace(/[\\/][^\\/]*$/, "");
    const r = await api("/api/subs", { segments: tx.segments, format, name, outDir, maxWords, oneWord: maxWords === 1 });
    if (format === "srt") {
      await importFile(r.path);
      status(`Imported ${r.cues} subtitles — drag "${r.path.split(/[\\/]/).pop()}" from the Project panel onto the sequence`);
    } else {
      await api("/api/open", { path: r.path, select: true });
      status("Saved " + r.path);
    }
  } catch (e) { status(e.message); }
}

/* ══ Cuts: silence in the sound itself, no transcript ══ */
const endOf = (it) => (it.seqEnd != null ? it.seqEnd : it.seqStart + (it.srcOut - it.srcIn));
const CUT_OPTS = { // [default, step, lowest, highest, unit]
  cutoff: [-25, 1, -80, -5, "dB"], minSilence: [0.5, 0.1, 0.1, 5, "s"], padBefore: [0.1, 0.05, 0, 1, "s"],
  padAfter: [0.1, 0.05, 0, 1, "s"], minSound: [0.1, 0.05, 0, 1, "s"] };
let cutOpt = Object.fromEntries(Object.entries(CUT_OPTS).map(([k, v]) => [k, v[0]]));
try { Object.assign(cutOpt, JSON.parse(localStorage.getItem("cs.cutOpt") || "{}")); } catch (_) { /* defaults */ }
delete cutOpt.repeats; delete cutOpt.repeatLevel; // left over from older versions
const TIGHT = { // cutoff null = Auto. Normal is also what a new user starts with (CUT_OPTS)
  relaxed: { cutoff: null, minSilence: 0.8, padBefore: 0.2, padAfter: 0.3, minSound: 0.1 },
  normal: { cutoff: -25, minSilence: 0.5, padBefore: 0.1, padAfter: 0.1, minSound: 0.1 },
  tight: { cutoff: -20, minSilence: 0.3, padBefore: 0.05, padAfter: 0.1, minSound: 0.1 } };
function showFine(open) {
  $("cutOpts").classList.toggle("hidden", !open);
  $("fineHead").textContent = (open ? "▾" : "▸") + " Fine tune";
  localStorage.setItem("cs.fine", open ? "1" : "");
}
let cutJob = null, cutAgain = false, cutWait = null;
function renderCutOpts() {
  const auto = cutSet && cutSet.auto;
  for (const k of Object.keys(CUT_OPTS)) {
    const v = cutOpt[k];
    $("v_" + k).textContent = v == null ? (auto != null ? `${auto} dB` : "Auto") : k === "cutoff" ? v + " dB" : v.toFixed(2).replace(/0$/, "") + " s";
  }
  $("cutAuto").classList.toggle("on", cutOpt.cutoff == null);
  document.querySelectorAll("#tight .num").forEach((b) => b.classList.toggle("on", Object.entries(TIGHT[b.dataset.tight]).every(([k, v]) => cutOpt[k] === v)));
}
function setCutOpt(k, v) {
  cutOpt[k] = v;
  localStorage.setItem("cs.cutOpt", JSON.stringify(cutOpt));
  renderCutOpts();
  if (!cutSet) return;
  clearTimeout(cutWait); // results are showing: update them with the new setting
  cutWait = setTimeout(findCuts, 350);
}
function stepCutOpt(k, dir) {
  const [, step, lo, hi] = CUT_OPTS[k];
  const from = cutOpt[k] != null ? cutOpt[k] : cutSet && cutSet.auto != null ? cutSet.auto : -40;
  setCutOpt(k, Math.min(hi, Math.max(lo, +(from + dir * step).toFixed(2))));
}
function setCutJob(on, msg, p) {
  $("cutJob").classList.toggle("hidden", !on);
  if (msg != null) $("cutJobMsg").textContent = msg;
  if (p != null) $("cutJobBar").style.width = Math.round(p * 100) + "%";
  $("findCuts").classList.toggle("busy", on);
}
async function findCuts() {
  if (cutJob) { cutAgain = true; return; }
  cutJob = "starting";
  try {
    status("");
    const { seq } = await sequence();
    const items = await trackItems("cuts");
    const found = { key: await seqKey(seq), seq: await seqName(seq), items };
    let j = await api("/api/silences", { items, options: cutOpt });
    cutJob = j.id;
    while (j.status === "queued" || j.status === "running") {
      setCutJob(true, j.msg, j.progress);
      await new Promise((ok) => setTimeout(ok, 250));
      j = await api("/api/jobs/" + cutJob);
    }
    if (j.status !== "done") throw new Error(j.status === "cancelled" ? "Cancelled" : j.error);
    const stillOpen = await tryGet(async () => (await seqKey((await sequence()).seq)) === found.key, false);
    if (!stillOpen) { status(`"${found.seq}" isn't open any more: open it and find the cuts again`); return; }
    cuts = j.result.cuts; cutSet = Object.assign(found, { auto: j.result.auto, cutoff: j.result.cutoff });
    renderCuts(); renderCutOpts(); saveCuts();
    status(cuts.length ? "" : `No silence longer than ${cutOpt.minSilence} s under ${j.result.cutoff} dB`);
  } catch (e) {
    status(/^Not found$/.test(e.message) ? "This helper is an older version: press Restart helper in Settings" : e.message);
  } finally {
    cutJob = null; setCutJob(false);
    if (cutAgain) { cutAgain = false; findCuts(); }
  }
}
function renderCuts() {
  $("cutRes").classList.toggle("hidden", !cuts.length);
  const on = cuts.filter((c) => c.on), gone = on.reduce((n, c) => n + c.end - c.start, 0);
  $("cutSum").textContent = `${on.length} of ${cuts.length} cuts · ${dur(gone)} shorter`;
  $("cutList").innerHTML = cuts.map((c) =>
    `<div class="cut ${c.type}${c.on ? " on" : " off"}"><span class="box b" data-tog="${c.id}">${c.on ? "✓" : ""}</span>` +
    `<div class="body"><div class="row"><span class="b tc" data-jump="${c.start}">${tc(c.start)}</span><span class="kind">${esc(c.text)} · cuts ${dur(c.end - c.start)}</span></div>` +
    `</div></div>`).join("");
}
function tickAll(v) { cuts.forEach((c) => { c.on = v; }); renderCuts(); saveCuts(); }
/* ── the cut sequence, made inside Premiere: an emptied copy of the open one (so the same settings to the letter),
   filled with the clips that are in the project already. Nothing is imported. ── */
async function cutCopy(plan, name, media) {
  let step = "start";
  const note = [];
  const { project, seq } = await sequence();
  const perFrame = Number(await seq.getTimebase());
  const CLIP = ppro.Constants.TrackItemType.CLIP;
  const T = (frames) => ppro.TickTime.createWithTicks(String(Math.round(frames * perFrame)));
  const frames = (time) => Number(time.ticks) / perFrame;
  const run = (label, fill) => {
    let ok = true, err = null;
    project.lockedAccess(() => {
      try { ok = project.executeTransaction((c) => { try { fill(c); } catch (e) { err = e; } }, label); } catch (e) { err = e; }
    });
    if (err) throw err;
    if (ok === false) throw new Error("Premiere refused: " + label);
  };
  const tracksOf = async (s) => {
    const v = [], a = [];
    for (let i = 0, n = await s.getVideoTrackCount(); i < n; i++) v.push(await s.getVideoTrack(i));
    for (let i = 0, n = await s.getAudioTrackCount(); i < n; i++) a.push(await s.getAudioTrack(i));
    return { v, a };
  };

  // one entry per clip to lay: picture and sound of the same take go down together, so they stay linked
  const groups = new Map();
  for (const kind of ["video", "audio"]) plan[kind].forEach((ps, track) => ps.forEach((p) => {
    const k = [p.path, p.start, p.end, p.in].join("|");
    if (!groups.has(k)) groups.set(k, Object.assign({ v: [], a: [] }, p));
    groups.get(k)[kind[0]].push(track);
  }));
  const quiet = [], rest = [];       // quiet: picture without its own sound on the timeline
  for (const g of groups.values()) {
    const has = plan.media[g.path] || {};
    if (!media.get(g.path)) throw new Error("a clip isn't in the project");
    if (g.a.length && !g.v.length && has.video) throw new Error("sound without its picture on the timeline");
    if (g.a.length) rest.push(Object.assign({}, g, { v: g.v.slice(0, 1) })); 
    for (const t of g.a.length ? g.v.slice(1) : g.v) quiet.push(Object.assign({}, g, { v: [t], a: [] }));
  }

  const known = new Set((await project.getSequences()).map((x) => x.guid.toString()));
  run("Copy the sequence", (c) => c.addAction(seq.createCloneAction()));
  let copy = null;
  for (let n = 0; n < 20 && !copy; n++) {
    copy = (await project.getSequences()).find((x) => !known.has(x.guid.toString())) || null;
    if (!copy) await new Promise((ok) => setTimeout(ok, 100));
  }
  if (!copy) throw new Error("the copy of the sequence didn't appear");
  const marks = new Map();
  try {
    step = "empty the copy";
    const editor = ppro.SequenceEditor.getEditor(copy);
    const clear = async (soundOnly) => {
      const { v, a } = await tracksOf(copy), items = [];
      for (const t of soundOnly ? a : [...v, ...a]) items.push(...await t.getTrackItems(CLIP, false));
      if (!items.length) return;
      let sel = null;
      ppro.TrackItemSelection.createEmptySelection((x) => { sel = x; items.forEach((it) => x.addItem(it, true));
        run("Empty the copy", (c) => c.addAction(editor.createRemoveItemsAction(x, false, soundOnly ? ppro.Constants.MediaType.AUDIO : ppro.Constants.MediaType.ANY, false))); });
      if (!sel) throw new Error("couldn't select the clips of the copy");
    };
    const own = await copy.getProjectItem();
    run("Name the copy", (c) => c.addAction(own.createSetNameAction(name)));
    await clear(false);
    await tryGet(async () => {      // the original's markers would sit at the old times
      const m = await ppro.Markers.getMarkers(copy), old = await m.getMarkers();
      if (old.length) run("Clear the markers", (c) => old.forEach((x) => c.addAction(m.createRemoveMarkerAction(x))));
    }, null);

    // the in and out marks you set on the clips yourself are put back afterwards
    for (const path of new Set([...groups.values()].map((g) => g.path))) {
      const it = media.get(path), kind = (plan.media[path] || {}).video ? ppro.Constants.MediaType.VIDEO : ppro.Constants.MediaType.AUDIO;
      marks.set(path, { it, kind, a: await it.getInPoint(kind), b: await it.getOutPoint(kind) });
    }
    const shift = new Map();       // where a clip counts from: zero, or its own timecode (a camera's 12:52:07)
    const cleared = async (path) => {
      const { it, kind } = marks.get(path);
      step = "clear the marks of " + path;
      run("Clear the marks", (c) => c.addAction(it.createClearInOutPointsAction()));
      const from = [await tryGet(async () => frames(await it.getInPoint(kind)), 0), 0,
        await tryGet(async () => { const m = await it.getMedia(); return frames(await (m.getStart ? m.getStart() : m.start)); }, 0)];
      return [...new Set(from.filter((x) => Number.isFinite(x) && x >= 0 && x < 1e9).map(Math.round))];
    };
    const placeWith = new Map(), tryCast = (x) => { try { return ppro.ProjectItem.cast(x); } catch (_) { return null; } };
    const lay = async (g) => {
      const it = media.get(g.path), v0 = g.v.length ? g.v[0] : 0, a0 = g.a.length ? Math.min(...g.a) : 0;
      const put = (base) => {
        const from = g.in + base;
        step = `mark ${g.path} ${from}+${g.end - g.start}`;
        run("Choose the piece", (c) => c.addAction(it.createSetInOutPointsAction(T(from), T(from + g.end - g.start))));
        step = `place ${g.path} at ${g.start} on V${v0 + 1} A${a0 + 1}`;
        const forms = placeWith.has(g.path) ? [placeWith.get(g.path)] : [["own", rawItem.get(g.path)], ["cast", ppro.ProjectItem && ppro.ProjectItem.cast && tryCast(it)], ["clip", it]].filter((x) => x[1]);
        const no = [];
        for (const form of forms) {
          try { run("Place the piece", (c) => c.addAction(editor.createOverwriteItemAction(form[1], T(g.start), v0, a0))); placeWith.set(g.path, form); return; }
          catch (e) { no.push(form[0] + ": " + e.message); }
        }
        throw new Error("can't place, " + no.join(", "));
      };
      if (shift.has(g.path)) return put(shift.get(g.path));
      const look = async () => {
        const { v, a } = await tracksOf(copy), track = g.v.length ? v[g.v[0]] : a[a0];
        for (const x of await track.getTrackItems(CLIP, false)) if (Math.abs(frames(await x.getStartTime()) - g.start) < 0.6) return [frames(await x.getInPoint()), frames(await x.getEndTime())];
        return null;
      };
      const tried = [];
      for (const base of await cleared(g.path)) {
        try { put(base); } catch (e) { tried.push(`from ${base}: ${e.message}`); continue; }
        const got = await look();
        tried.push(`from ${base}: wanted ${[g.in, g.end]}, got ${got}`);
        if (got && Math.abs(got[0] - g.in) < 1.01 && Math.abs(got[1] - g.end) < 1.01) { shift.set(g.path, base); note.push(placeWith.get(g.path)[0] + " " + tried.join("; ")); return; }
        // take the wrong one away before trying the next way of counting
        const { v, a } = await tracksOf(copy), wrong = [];
        for (const track of [...v, ...a]) for (const x of await track.getTrackItems(CLIP, false)) if (Math.abs(frames(await x.getStartTime()) - g.start) < 0.6) wrong.push(x);
        if (wrong.length) ppro.TrackItemSelection.createEmptySelection((x) => { wrong.forEach((w) => x.addItem(w, true));
          run("Take the wrong piece out", (c) => c.addAction(editor.createRemoveItemsAction(x, false, ppro.Constants.MediaType.ANY, false))); });
      }
      throw new Error("a piece didn't land right (" + tried.join("; ") + ")");
    };
    let n = 0;
    const all = quiet.length + rest.length;
    const each = async (list) => { for (const g of list) { await lay(g); if (++n % 10 === 0) status(`Making the jump cuts… ${n}/${all}`); } };
    await each(quiet);
    if (quiet.some((g) => (plan.media[g.path] || {}).channels)) await clear(true);
    await each(rest);

    // sound the clips brought along that isn't on your timeline (a camera's second channel) goes out again
    step = "tidy";
    const extra = [], had = await tracksOf(copy);
    for (const [kind, tracks] of [["video", had.v], ["audio", had.a]]) for (let t = 0; t < tracks.length; t++) {
      const want = new Set((plan[kind][t] || []).map((w) => w.start));
      for (const x of await tracks[t].getTrackItems(CLIP, false)) { const st = frames(await x.getStartTime()); if (![0, -1, 1].some((d) => want.has(Math.round(st) + d))) extra.push(x); }
    }
    if (extra.length) ppro.TrackItemSelection.createEmptySelection((x) => { extra.forEach((it) => x.addItem(it, true));
      run("Take out extra sound", (c) => c.addAction(editor.createRemoveItemsAction(x, false, ppro.Constants.MediaType.ANY, false))); });
    // read it back: every piece on its track, at its time, from the right moment, and nothing else
    step = "check";
    const now = await tracksOf(copy);
    for (const [kind, tracks] of [["video", now.v], ["audio", now.a]]) for (let t = 0; t < tracks.length; t++) {
      const want = plan[kind][t] || [], got = [];
      for (const x of await tracks[t].getTrackItems(CLIP, false)) got.push([frames(await x.getStartTime()), frames(await x.getEndTime()), frames(await x.getInPoint())]);
      got.sort((x, y) => x[0] - y[0]);
      const at = kind === "video" ? "V" + (t + 1) : "A" + (t + 1);
      if (got.length !== want.length) throw new Error(`${at} has ${got.length} pieces instead of ${want.length}`);
      want.forEach((w, i) => { if ([w.start, w.end, w.in].some((x, k) => Math.abs(x - got[i][k]) > 1.01)) throw new Error(`piece ${i + 1} on ${at} is out of place`); });
    }
  } catch (e) {
    await tryGet(() => project.deleteSequence(copy), null);
    e.message += ` [${step}]`; e.note = note;
    throw e;
  } finally {
    for (const { it, kind, a, b } of marks.values()) try {
      run("Put the marks back", (c) => c.addAction(it.createClearInOutPointsAction()));
      const x = await it.getInPoint(kind), y = await it.getOutPoint(kind);
      if (x.ticks !== a.ticks || y.ticks !== b.ticks) run("Put the marks back", (c) => c.addAction(it.createSetInOutPointsAction(a, b)));
    } catch (_) { /* only marks */ }
  }
  await tryGet(() => project.openSequence(copy), null);
  return note;
}
/* The other way: a file Premiere imports. It adds the clips to the project again, so only when the first way can't be done */
async function importCut(path) {
  const { project, seq } = await sequence();
  const known = new Set((await project.getSequences()).map((x) => x.guid.toString()));
  await importFile(path);
  try {
    const made = (await project.getSequences()).find((x) => !known.has(x.guid.toString())), like = await seq.getSettings();
    if (made) project.lockedAccess(() => project.executeTransaction((c) => c.addAction(made.createSetSettingsAction(like)), "Same settings"));
  } catch (_) { /* the file says them too */ }
}let importNext = null;
async function makeRough() {
  if (!cutSet || !cuts.some((c) => c.on)) return status("Tick at least one cut");
  try {
    status("Making the jump cuts…");
    await checkSame();
    const tl = await timeline();
    const all = [...tl.video, ...tl.audio].flat();
    const name = `${cutSet.seq} - jump cut`;
    const ask = { name, video: tl.video, audio: tl.audio, fps: tl.fps, width: tl.width, height: tl.height, par: tl.par,
      cuts, total: Math.max(...all.map(endOf)), outDir: cutSet.items[0].path.replace(/[\\/][^\\/]*$/, "") };
    const taken = new Set((await (await sequence()).project.getSequences()).map((x) => x.name));
    for (let n = 2; taken.has(ask.name); n++) ask.name = `${name} ${n}`;
    const again = importNext === cutSet.key;
    importNext = null;
    let r, why = "";
    if (again) { r = await api("/api/roughcut", ask); await importCut(r.path); why = "as you asked"; }
    else {
      r = await api("/api/roughcut", Object.assign({ planOnly: true }, ask));
      const log = (x) => api("/api/panel-log", Object.assign({ what: "jump cut", seq: cutSet.seq, pieces: r.pieces }, x)).catch(() => {});
      try {
        if (!r.plan) throw new Error("the helper that's running is an older version: restart it");
        if (tl.count.speed) throw new Error("some clips have their speed changed");
        await log({ ok: true, note: await cutCopy(r.plan, ask.name, tl.count.media) });
      } catch (e) {
        await log({ ok: false, error: e.message || String(e), note: e.note, stack: String(e.stack || "").slice(0, 600) });
        importNext = cutSet.key;
        return status(`Not made: ${e.message || e}. Nothing was imported. Press the button again to make it by importing (that adds the clips to the project again).`);
      }
    }
    status(`New sequence "${ask.name}": ${dur(r.kept)} kept, ${dur(r.removed)} removed. Original untouched.` +
      (why ? ` Made by importing, so the clips were added to the project again (${why}).` : "") +
      (tl.count.noFile ? ` ${tl.count.noFile} titles or nested clips were left out.` : "") +
      (tl.count.speed ? ` Check ${tl.count.speed} speed-changed clips: they come in at normal speed.` : ""));
  } catch (e) { status(e.message); }
}
async function addMarkers() {
  const on = cuts.filter((c) => c.on);
  if (!cutSet || !on.length) return status("Tick at least one cut");
  try {
    await checkSame();
    const { project, seq } = await sequence();
    const markers = await ppro.Markers.getMarkers(seq);
    const color = { silence: 5 }; // white
    project.lockedAccess(() => {
      project.executeTransaction((compound) => {
        for (const c of on) {
          compound.addAction(markers.createAddMarkerAction(
            c.text, "Comment",
            ppro.TickTime.createWithSeconds(c.start), ppro.TickTime.createWithSeconds(Math.max(0, c.end - c.start)),
            `[coconut-cut:${c.type}] ${c.text}`));
        }
      }, "Coconut cut markers");
    });
    // colours need the markers to exist first
    const fresh = (await ppro.Markers.getMarkers(seq)).getMarkers();
    project.lockedAccess(() => {
      project.executeTransaction((compound) => {
        for (const m of fresh) {
          const hit = (m.getComments() || "").match(/^\[coconut-cut:(\w+)\]/);
          if (hit && color[hit[1]] != null) compound.addAction(m.createSetColorByIndexAction(color[hit[1]]));
        }
      }, "Coconut cut marker colours");
    });
    status(`${on.length} markers added`);
  } catch (e) { status("Markers: " + e.message); }
}

/* ══ Download ══ */
let dlTimer = null;
async function loadFormats() {
  try {
    const r = await api("/api/yt/formats");
    $("fmt").innerHTML = r.formats.map((f) => `<option value="${f.id}">${esc(f.label)}</option>`).join("");
    const want = localStorage.getItem("cs.fmt");
    $("fmt").value = r.formats.some((f) => f.id === want) ? want : "best";
  } catch (_) { /* helper not up yet */ }
}
async function startDownload() {
  const url = String($("url").value || "").trim();
  if (!url) return status("Paste a link first");
  try {
    await api("/api/yt/download", { url, fmt: $("fmt").value, playlist: false, folder: cfg.downloadDir });
    $("url").value = "";
    status("Added to downloads");
    loadDownloads();
  } catch (e) { status(e.message); }
}
async function loadDownloads() {
  clearTimeout(dlTimer);
  if (tab !== "dl" || !helperOk) return;
  try {
    const r = await api("/api/jobs");
    const list = r.jobs.filter((j) => j.kind === "download");
    $("dlList").innerHTML = list.length ? list.map((j) => {
      const files = (j.result && j.result.files) || [];
      const name = files.length ? files[0].replace(/^.*[\\/]/, "") : j.title;
      return `<div class="dl ${j.status}"><div class="t ell">${esc(name)}</div>` +
        `<div class="small muted msg">${esc(j.status === "error" ? j.error : j.msg)}</div>` +
        (j.status === "running" || j.status === "queued" ? `<div class="track"><div class="fill" style="width:${Math.round(j.progress * 100)}%"></div></div>` : "") +
        `<div class="acts">` +
        (j.status === "done" && files[0] ? `<span class="b link small" data-imp="${esc(files[0])}">Import to Premiere</span><span class="b link small" data-show="${esc(files[0])}">Show in folder</span>` : "") +
        (j.status === "running" || j.status === "queued" ? `<span class="b link small" data-cancel="${j.id}">Cancel</span>` : "") +
        `</div></div>`;
    }).join("") : `<div class="empty">Nothing downloaded yet.</div>`;
    if (list.some((j) => j.status === "running" || j.status === "queued")) dlTimer = setTimeout(loadDownloads, 1000);
  } catch (e) { status(e.message); }
}
async function pickFolder() {
  try {
    const f = await uxp.storage.localFileSystem.getFolder();
    if (!f) return;
    const r = await api("/api/config", { downloadDir: f.nativePath });
    cfg = r.config; $("folder").textContent = cfg.downloadDir;
  } catch (e) { status(e.message); }
}

/* ── events ── */
$("tabs").addEventListener("click", (e) => { const b = closestBtn(e.target); if (b && b.dataset.tab) showTab(b.dataset.tab); });
$("retry").addEventListener("click", checkHelper);
$("helperRestart").addEventListener("click", async () => {
  try { await api("/api/restart", {}); $("settings").classList.add("hidden"); status("Restarting the helper…"); setTimeout(() => checkHelper().then(() => status("")), 6000); }
  catch (e) { $("settings").classList.add("hidden"); status(e.message); }
});
$("theme").addEventListener("click", () => { theme = theme === "light" ? "dark" : "light"; localStorage.setItem("cs.theme", theme); applyTheme(); });
$("setBtn").addEventListener("click", () => $("settings").classList.remove("hidden"));
$("closeSettings").addEventListener("click", () => $("settings").classList.add("hidden"));
$("settings").addEventListener("click", (e) => { if (e.target === $("settings")) $("settings").classList.add("hidden"); });
$("themeSeg").addEventListener("click", (e) => { const b = closestBtn(e.target); if (b && b.dataset.theme) { theme = b.dataset.theme; localStorage.setItem("cs.theme", theme); applyTheme(); } });
$("ytBrowser").addEventListener("change", () => api("/api/config", { ytBrowser: $("ytBrowser").value }).then((r) => { cfg = r.config; }).catch((e) => status(e.message)));
$("threads").addEventListener("change", () => api("/api/config", { threads: Number($("threads").value) }).then((r) => { cfg = r.config; }).catch((e) => status(e.message)));

for (const k of ["subs", "cuts"]) $(k + "Tracks").addEventListener("click", (e) => {
  const b = closestBtn(e.target); if (!b || b.dataset.t == null) return;
  pickTrack(k, b.dataset.t);
  if (k === "cuts" && cutSet) findCuts();
});
$("lang").addEventListener("click", (e) => {
  const b = closestBtn(e.target); if (!b || !b.dataset.lang) return;
  lang = b.dataset.lang; localStorage.setItem("cs.lang", lang);
  document.querySelectorAll("#lang .b").forEach((x) => x.classList.toggle("on", x === b));
});
$("hint").addEventListener("change", () => localStorage.setItem("cs.hint", $("hint").value));
// press, not click: in Premiere the first click after typing only takes focus away from the text box
function press(id, fn) {
  let last = 0;
  $(id).addEventListener("pointerdown", (e) => { last = Date.now(); e.preventDefault(); fn(); });
  $(id).addEventListener("click", () => { if (Date.now() - last > 700) fn(); });
}
press("go", transcribe);
$("jobCancel").addEventListener("click", () => { if (jobId) api(`/api/jobs/${jobId}/cancel`, {}).catch(() => {}); });
const onJumpOrEdit = (e) => {
  const t = e.target;
  if (t.dataset && t.dataset.jump != null) return jumpTo(Number(t.dataset.jump));
  if (t.dataset && t.dataset.edit != null) return openEdit(Number(t.dataset.edit));
};
$("lines").addEventListener("click", onJumpOrEdit);
press("editSave", saveEdit);
$("editX").addEventListener("click", closeEdit);
press("replAll", replaceAll);
$("editText").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) saveEdit(); });
press("mkSrt", () => makeSubs("srt"));
press("mkTxt", () => makeSubs("txt"));

$("findCuts").addEventListener("click", () => cutJob ? status("Still working: wait or press Cancel") : findCuts());
$("cutOpts").addEventListener("click", (e) => { const b = closestBtn(e.target); if (b && b.dataset.opt) stepCutOpt(b.dataset.opt, Number(b.dataset.dir)); });

$("cutAuto").addEventListener("click", () => setCutOpt("cutoff", null));
$("tight").addEventListener("click", (e) => { const b = closestBtn(e.target); if (b && b.dataset.tight) { Object.assign(cutOpt, TIGHT[b.dataset.tight]); setCutOpt("minSilence", cutOpt.minSilence); } });
$("fineHead").addEventListener("click", () => showFine($("cutOpts").classList.contains("hidden")));
showFine(localStorage.getItem("cs.fine") === "1");
$("cutCancel").addEventListener("click", () => { if (cutJob && cutJob !== "starting") api(`/api/jobs/${cutJob}/cancel`, {}).catch(() => {}); });
$("tickAll").addEventListener("click", () => tickAll(true));
$("tickNone").addEventListener("click", () => tickAll(false));
$("cutList").addEventListener("click", (e) => {
  const t = closestBtn(e.target) || e.target;
  if (t.dataset && t.dataset.tog != null) { const c = cuts.find((x) => x.id === Number(t.dataset.tog)); if (c) { c.on = !c.on; renderCuts(); saveCuts(); } }
  else if (t.dataset && t.dataset.jump != null) jumpTo(Number(t.dataset.jump));
});
$("mkRough").addEventListener("click", makeRough);
$("mkMarks").addEventListener("click", addMarkers);

press("dlGo", startDownload);
$("url").addEventListener("keydown", (e) => { if (e.key === "Enter") startDownload(); });
$("fmt").addEventListener("change", () => localStorage.setItem("cs.fmt", $("fmt").value));
$("pickFolder").addEventListener("click", pickFolder);
$("openFolder").addEventListener("click", () => api("/api/open", { path: cfg.downloadDir }).catch((e) => status(e.message)));
$("webLink").addEventListener("click", () => uxp.shell.openExternal(HELPER));
$("dlList").addEventListener("click", async (e) => {
  const t = closestBtn(e.target); if (!t || !t.dataset) return;
  try {
    if (t.dataset.imp) { await importFile(t.dataset.imp); status("Imported into the project"); }
    else if (t.dataset.show) await api("/api/open", { path: t.dataset.show, select: true });
    else if (t.dataset.cancel) { await api(`/api/jobs/${t.dataset.cancel}/cancel`, {}); loadDownloads(); }
  } catch (x) { status(x.message); }
});

/* highlight the transcript line under the playhead */
setInterval(async () => {
  if (!tx || tab !== "subs" || $("subs").classList.contains("hidden")) return;
  try {
    const { seq } = await sequence();
    const now = (await seq.getPlayerPosition()).seconds;
    let cur = -1;
    tx.segments.forEach((s, i) => { if (now >= s.start - 0.05 && now <= s.end) cur = i; });
    document.querySelectorAll("#lines .line").forEach((el) => el.classList.toggle("current", Number(el.dataset.i) === cur));
  } catch (_) { /* no sequence */ }
}, 700);
setInterval(() => { if (!helperOk) checkHelper().then(loadFormats); }, 5000);
setInterval(() => { restore().catch(() => {}); fillTracks(); }, 2000); // another sequence opened: show its own transcript

/* ── our own text boxes (same as Coconut Review 4.0): Premiere draws native boxes with a thick
   black frame no CSS removes, so the real box types out of sight and we draw the visible one. ── */
function fakeShow(el) {
  const f = el._fake; if (!f) return;
  const v = el.value || "";
  let pos = v.length;
  try { if (typeof el.selectionStart === "number") pos = el.selectionStart; } catch (_) { /* end */ }
  const focused = f.classList.contains("on");
  f.textContent = "";
  if (!v) {
    if (focused) { const c = document.createElement("span"); c.className = "caret"; f.appendChild(c); }
    const ph = document.createElement("span"); ph.className = "ph"; ph.textContent = el.getAttribute("placeholder") || ""; f.appendChild(ph);
    return;
  }
  const a = document.createElement("span"); a.textContent = v.slice(0, pos); f.appendChild(a);
  if (focused) { const c = document.createElement("span"); c.className = "caret"; f.appendChild(c); }
  const b = document.createElement("span"); b.textContent = v.slice(pos); f.appendChild(b);
}
function fakeify() {
  try {
    document.querySelectorAll('input[type="text"], textarea').forEach((el) => {
      if (el._fake) return;
      const f = document.createElement("div");
      f.className = "fake" + (el.tagName === "TEXTAREA" ? " area" : "");
      f.setAttribute("dir", "auto");
      el._fake = f;
      el.parentElement.insertBefore(f, el);
      el.classList.add("ghost");
      const sync = () => fakeShow(el);
      ["input", "keyup", "keydown", "change", "select"].forEach((ev) => el.addEventListener(ev, () => setTimeout(sync, 0)));
      el.addEventListener("focus", () => { f.classList.add("on"); sync(); });
      el.addEventListener("blur", () => { f.classList.remove("on"); sync(); });
      f.addEventListener("mousedown", (e) => { e.preventDefault(); el.focus(); });
      sync();
    });
  } catch (_) { /* leave the real boxes */ }
}
/* our own drop-down lists too: the native ones come out black */
function dropDown(el) {
  const box = document.createElement("div"), list = document.createElement("div");
  box.className = "drop"; list.className = "droplist hidden";
  el.parentElement.insertBefore(box, el); el.parentElement.insertBefore(list, el); el.classList.add("gone");
  const opts = () => Array.from(el.querySelectorAll("option")).map((o) => [o.getAttribute("value") != null ? o.getAttribute("value") : o.textContent, o.textContent]);
  let was = null;
  const draw = () => {
    const all = opts(), v = String(el.value), sig = v + "|" + all.map((o) => o[0]).join("|");
    if (sig === was) return; was = sig;
    const now = all.find((o) => o[0] === v) || all[0] || ["", ""];
    box.innerHTML = `<span class="grow ell">${esc(now[1])}</span><span class="droparrow">▾</span>`;
    list.innerHTML = all.map((o) => `<div class="b dropi${o[0] === v ? " on" : ""}" data-v="${esc(o[0])}">${esc(o[1])}</div>`).join("");
  };
  box.addEventListener("click", () => { draw(); list.classList.toggle("hidden"); });
  list.addEventListener("click", (e) => {
    const b = closestBtn(e.target); if (!b || b.dataset.v == null) return;
    list.classList.add("hidden");
    if (el.value !== b.dataset.v) { el.value = b.dataset.v; el.dispatchEvent(new Event("change")); }
    draw();
  });
  draw(); setInterval(draw, 400);
}
["fmt", "ytBrowser", "threads"].forEach((id) => dropDown($(id)));
const IN_UXP = (() => { try { return !!require("uxp").host; } catch (_) { return false; } })();
if (IN_UXP) { setInterval(() => document.querySelectorAll(".ghost").forEach(fakeShow), 250); fakeify(); }

/* ── start ── */
$("hint").value = localStorage.getItem("cs.hint") || "";
$("model").addEventListener("click", (e) => {
  let c = e.target; while (c && !(c.dataset && c.dataset.model)) c = c.parentElement;
  if (!c) return;
  if (c.dataset.model === "large-v2" && !hasV2) return status("The Whale model isn't on this computer yet");
  localStorage.setItem("cs.model", c.dataset.model); showModel();
});
showModel();
$("txHead").addEventListener("click", () => showLines(!linesOpen));
$("words").addEventListener("click", (e) => { const b = closestBtn(e.target); if (b && b.dataset.n) setWords(Number(b.dataset.n)); });
$("arTip").addEventListener("click", () => $("arNote").classList.toggle("hidden"));
setWords(maxWords);
document.querySelectorAll("#lang .b").forEach((x) => x.classList.toggle("on", x.dataset.lang === lang));
renderCutOpts();
applyTheme();
fillTracks();
const left = JSON.parse(localStorage.getItem("cs.job") || "null"); // panel was closed while transcribing
if (left) { jobId = left.id; jobSeq = left.seq || {}; pollJob(); }
checkHelper().then(loadFormats);

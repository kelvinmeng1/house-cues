"use strict";
const $ = (id) => document.getElementById(id);
const audio = $("audio");
const MEMORY = -1, ZOOM_SECONDS = 16, WAVE_RATE = 50;
const css = getComputedStyle(document.documentElement);
const color = (kind) => css.getPropertyValue("--" + kind).trim() || css.getPropertyValue("--other").trim();

let library = { version: -1, tracks: [], playlists: [] };
let status = { ready: [], exports: [], replaces: [], errors: {}, queue: [], done: 0, total: 0 };
let ready = new Set();
const chosen = new Set();
const rows = new Map();
let open = null;      // id of the track in the editor
let data = null;      // its analysis
let selected = null;  // the selected cue
let overviewImage = null;
let blockedShown = false;  // once per run

async function api(route, body) {
  const response = await fetch("api/" + route, body === undefined ? {} : { method: "POST", body: JSON.stringify(body) });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").hidden = true), 5000);
}
const attempt = (action) => async (...args) => {
  try { await action(...args); } catch (error) { toast(error.message); }
};

const tracks = (count) => `${count} ${count === 1 ? "track" : "tracks"}`;

function time(seconds) {
  const tenths = Math.round(seconds * 10);
  return `${Math.floor(tenths / 600)}:${String(Math.floor(tenths / 10) % 60).padStart(2, "0")}.${tenths % 10}`;
}

/* Track list */

const hasCues = (t) => (t.hot > 0 || t.memory > 0) && !(t.single && status.single);
const isSkipped = (t) => hasCues(t) && !status.reset;

function visible() {
  const list = $("playlist").value;
  const inside = list === "" ? null : new Set(library.playlists[+list].ids);
  const words = $("search").value.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = library.tracks.filter((t) => {
    const text = (t.title + " " + t.artist).toLowerCase();
    return (!inside || inside.has(t.id)) && words.every((w) => text.includes(w));
  });
  // Songs that still need cues come first, then sampler sounds, which are too short to cue, then tracks with cues.
  const group = (t) => (hasCues(t) ? 2 : t.short ? 1 : 0);
  return shown.sort((a, b) => group(a) - group(b));  // keeps the library's order within each group
}

async function loadLibrary() {
  const fresh = await api("library");
  const list = $("playlist").value;
  const newSource = fresh.source !== library.source || fresh.playlists.length !== library.playlists.length;
  library = fresh;
  $("source").textContent = fresh.source;
  if (newSource || !$("playlist").options.length) {
    $("playlist").replaceChildren(new Option("All tracks", ""), ...fresh.playlists.map((p, i) => new Option(p.name, i)));
  } else {
    $("playlist").value = list;
  }
  const ids = new Set(fresh.tracks.map((t) => t.id));
  for (const id of chosen) if (!ids.has(id)) chosen.delete(id);
  if (open && !ids.has(open)) closeTrack();
  drawList();
}

function drawList() {
  rows.clear();
  const nodes = visible().map((t) => {
    const row = document.createElement("div");
    row.className = "track";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.setAttribute("aria-label", "Select " + t.title);
    box.onchange = () => { box.checked ? chosen.add(t.id) : chosen.delete(t.id); drawStates(); };
    const names = document.createElement("div");
    names.className = "names";
    const title = document.createElement("div");
    title.textContent = t.title || "Untitled";
    const by = document.createElement("div");
    by.className = "by";
    by.textContent = [t.artist, t.bpm ? Math.round(t.bpm * 100) / 100 + " BPM" : ""].filter(Boolean).join(", ");
    names.append(title, by);
    const state = document.createElement("div");
    state.className = "state";
    row.append(box, names, state);
    row.onclick = attempt(async (event) => {
      if (event.target === box) return;
      if (ready.has(t.id)) await openTrack(t.id);
      else if (!box.disabled) box.click();
    });
    rows.set(t.id, { t, row, box, state });
    return row;
  });
  if (!nodes.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = library.tracks.length ? "No tracks match." : "Open a rekordbox XML or add audio files to start.";
    nodes.push(empty);
  }
  $("tracks").replaceChildren(...nodes);
  drawStates();
}

function drawStates() {
  const queue = new Set(status.queue);
  let selectable = 0, picked = 0;
  for (const [id, { t, row, box, state }] of rows) {
    const skip = isSkipped(t);
    if (skip) chosen.delete(id);
    box.disabled = skip;
    box.checked = chosen.has(id);
    if (!skip) { selectable++; if (box.checked) picked++; }
    const error = status.errors[id];
    row.className = "track" + (id === open ? " open" : "") + (error ? " error" : ready.has(id) ? " ready" : "");
    state.textContent = skip ? "Has cues, skipped" : id === status.current ? `${Math.round(status.progress * 100)}%`
      : queue.has(id) ? "Waiting" : error ? error : ready.has(id) ? (status.replaces.includes(id) ? "Cues ready, replaces old" : "Cues ready")
      : hasCues(t) ? "Has cues" : "";
  }
  $("all").disabled = !selectable;
  $("all").checked = selectable > 0 && picked === selectable;
  $("all").indeterminate = picked > 0 && picked < selectable;
  $("allLabel").textContent = chosen.size ? `${chosen.size} selected` : "Select all";
  $("find").disabled = !chosen.size;
  $("find").textContent = chosen.size ? `Find cues in ${chosen.size} ${chosen.size === 1 ? "track" : "tracks"}` : "Find cues";
  const count = status.exports.length;
  $("export").disabled = !count;
  $("export").textContent = count ? `Export ${tracks(count)}` : "Export cues";
}

async function refresh() {
  const before = ready.size;
  status = await api("status");
  ready = new Set(status.ready);
  if (library.version === -1) {
    // Only at the start: later, a status from just before a click would undo the click.
    $("strict").checked = status.strict;
    $("single").checked = status.single;
    $("noVocals").checked = !status.vocals;
    $("reset").checked = status.reset;
  }
  if (status.version !== library.version) await loadLibrary();
  else drawStates();
  const working = status.current !== null || status.queue.length > 0;
  if (!working && status.blocked && !blockedShown) {
    blockedShown = true;
    $("blockedReason").textContent = status.blocked + ".";
    $("blocked").showModal();
  }
  $("working").hidden = !working;
  $("bar").value = status.total ? (status.done + (status.current ? status.progress : 0)) / status.total : 0;
  $("count").textContent = `${status.done} of ${status.total} done`;
  if (!open && ready.size > before) await openTrack(status.ready[0]);
  return working;
}
async function poll() {
  let working = false;
  try { working = await refresh(); } catch { /* the app is closing */ }
  setTimeout(poll, working ? 400 : 1500);
}

/* Editor */

function closeTrack() {
  open = data = selected = null;
  audio.pause();
  audio.removeAttribute("src");
  $("editor").hidden = true;
  $("welcome").hidden = false;
}

async function openTrack(id) {
  const fresh = await api("track/" + encodeURIComponent(id));
  const track = library.tracks.find((t) => t.id === id);
  open = id;
  data = fresh;
  selected = null;
  $("welcome").hidden = true;
  $("editor").hidden = false;
  $("title").textContent = track.title || "Untitled";
  $("artist").textContent = track.artist;
  $("facts").textContent = `${Math.round(data.tempos[0].bpm * 100) / 100} BPM, ${time(data.duration)}`;
  $("note").hidden = !data.estimated;
  $("note").textContent = "This file did not come from a rekordbox XML, so its beatgrid is an estimate. Check that the first beat is right before exporting.";
  audio.src = "audio/" + encodeURIComponent(id);
  overviewImage = null;
  drawCues();
  drawStates();
}

function nearestBeat(seconds) {
  let low = 0, high = data.beats.length - 1;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (data.beats[middle] < seconds) low = middle + 1; else high = middle;
  }
  return low > 0 && seconds - data.beats[low - 1] < data.beats[low] - seconds ? low - 1 : low;
}

const save = attempt(async () => api("cues", { id: open, cues: data.cues }));

function changed() {
  drawCues();
  save();
}

function jump(seconds) {
  audio.currentTime = seconds;
}

function select(cue) {
  selected = cue;
  jump(cue.time);
  drawCues();
}

function drawCues() {
  $("pads").replaceChildren(...[..."ABCDEFGH"].map((letter, number) => {
    const cue = data.cues.find((c) => c.number === number);
    const pad = document.createElement("button");
    const name = document.createElement("b");
    name.textContent = letter;
    pad.append(name);
    pad.className = "pad" + (cue ? " set" : "") + (cue && cue === selected ? " on" : "");
    if (cue) {
      pad.style.setProperty("--c", color(cue.kind));
      pad.append(cue.name, document.createElement("br"), time(cue.time));
      pad.onclick = () => select(cue);
    } else {
      pad.setAttribute("aria-label", `Set hot cue ${letter} at the playhead`);
      pad.onclick = () => {
        data.cues.push({ time: data.beats[nearestBeat(audio.currentTime)], number, name: "Cue " + letter, kind: "other" });
        selected = data.cues.at(-1);
        changed();
      };
    }
    return pad;
  }));

  const memory = data.cues.filter((c) => c.number === MEMORY).sort((a, b) => a.time - b.time);
  $("memory").replaceChildren(...memory.map((cue) => {
    const row = document.createElement("button");
    const at = document.createElement("time");
    at.textContent = time(cue.time);
    row.append(cue.name, at);
    if (cue === selected) row.className = "on";
    row.onclick = () => select(cue);
    return row;
  }));
  $("addMemory").disabled = memory.length >= data.memorySlots;
  $("addMemory").title = memory.length >= data.memorySlots ? "rekordbox keeps up to 10 memory cues per track" : "";
  $("selected").hidden = !selected;
  $("noneSelected").hidden = !!selected;
  if (selected) $("selectedName").textContent = `${selected.name}, ${time(selected.time)}`;
}

function remove() {
  if (!selected) return;
  data.cues = data.cues.filter((c) => c !== selected);
  selected = null;
  changed();
}

function nudge(beats) {
  if (!selected) return;
  const target = Math.max(0, Math.min(data.beats.length - 1, nearestBeat(selected.time) + beats));
  selected.time = data.beats[target];
  jump(selected.time);
  changed();
}

/* Waveforms: bass, mids and highs drawn over each other */

const BANDS = [["#3566d6", 1], ["#d9843b", 0.72], ["#f3ead9", 0.42]];

function prepare(canvas) {
  const scale = window.devicePixelRatio || 1;
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (canvas.width !== Math.round(width * scale) || canvas.height !== Math.round(height * scale)) {
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
  }
  const g = canvas.getContext("2d");
  g.setTransform(scale, 0, 0, scale, 0, 0);
  g.clearRect(0, 0, width, height);
  return [g, width, height];
}

function drawWave(g, width, top, bottom, from, to) {
  const middle = (top + bottom) / 2, reach = (bottom - top) / 2;
  const perPixel = ((to - from) * WAVE_RATE) / width;
  BANDS.forEach(([fill, size], band) => {
    const wave = data.waveform[band];
    g.fillStyle = fill;
    for (let x = 0; x < width; x++) {
      const start = Math.floor(from * WAVE_RATE + x * perPixel);
      let peak = 0;
      for (let i = Math.max(0, start); i <= start + perPixel && i < wave.length; i++) peak = Math.max(peak, wave[i]);
      const h = (peak / 255) * reach * size;
      if (h > 0) g.fillRect(x, middle - h, 1, h * 2);
    }
  });
}

function drawVoices(g, x, bottom) {
  g.fillStyle = "#7c3f77";
  for (const [start, end] of data.vocals) g.fillRect(x(start), bottom - 5, x(end) - x(start), 5);
}

function drawMarks(g, x, height, labels) {
  g.font = "600 11px -apple-system, system-ui, sans-serif";
  g.textBaseline = "middle";
  // Hot cues last, so they stay readable where a phrase starts on the same beat.
  for (const cue of [...data.cues].sort((a, b) => a.number - b.number)) {
    const at = x(cue.time), hot = cue.number !== MEMORY;
    g.fillStyle = color(cue.kind);
    if (cue === selected) g.fillRect(at - 1, 0, 3, height);
    else g.fillRect(at, 0, 1.5, height);
    if (!hot) {
      g.beginPath();
      g.moveTo(at - 5, 0); g.lineTo(at + 6, 0); g.lineTo(at + 0.75, 8);
      g.fill();
      if (labels) g.fillText(cue.name, at + 9, 7);
    } else {
      const text = labels ? `${"ABCDEFGH"[cue.number]} ${cue.name}` : "ABCDEFGH"[cue.number];
      const y = height - (labels ? 26 : 20);
      g.fillRect(at, y, g.measureText(text).width + 8, 15);
      g.fillStyle = "#111";
      g.fillText(text, at + 4, y + 8);
    }
  }
}

function drawZoom() {
  const [g, width, height] = prepare($("zoom"));
  const from = audio.currentTime - ZOOM_SECONDS / 2, to = from + ZOOM_SECONDS;
  const x = (seconds) => ((seconds - from) / ZOOM_SECONDS) * width;
  for (let i = nearestBeat(Math.max(0, from)); i < data.beats.length && data.beats[i] < to; i++) {
    const down = data.positions[i] === 1;
    g.fillStyle = down ? "rgb(255 255 255 / .3)" : "rgb(255 255 255 / .1)";
    g.fillRect(x(data.beats[i]), 0, 1, height);
  }
  drawWave(g, width, 18, height - 18, from, to);
  drawVoices(g, x, height);
  drawMarks(g, x, height, true);
  g.fillStyle = "#fff";
  g.fillRect(width / 2 - 1, 0, 2, height);
}

function drawOverview() {
  const canvas = $("overview");
  const [g, width, height] = prepare(canvas);
  const x = (seconds) => (seconds / data.duration) * width;
  if (!overviewImage || overviewImage.width !== canvas.width) {
    // The waveform itself never changes, so draw it once.
    drawWave(g, width, 10, height - 7, 0, data.duration);
    overviewImage = document.createElement("canvas");
    overviewImage.width = canvas.width;
    overviewImage.height = canvas.height;
    overviewImage.getContext("2d").drawImage(canvas, 0, 0);
  } else {
    g.drawImage(overviewImage, 0, 0, width, height);
  }
  drawVoices(g, x, height);
  drawMarks(g, x, height, false);
  g.fillStyle = "#fff";
  g.fillRect(x(audio.currentTime) - 1, 0, 2, height);
}

function frame() {
  if (data) {
    drawZoom();
    drawOverview();
    $("clock").textContent = `${time(audio.currentTime)} / ${time(data.duration)}`;
    $("play").textContent = audio.paused ? "Play" : "Pause";
  }
  requestAnimationFrame(frame);
}

$("overview").onpointerdown = (event) => {
  const move = (e) => {
    const box = $("overview").getBoundingClientRect();
    jump(Math.max(0, Math.min(1, (e.clientX - box.left) / box.width)) * data.duration);
  };
  move(event);
  $("overview").setPointerCapture(event.pointerId);
  $("overview").onpointermove = move;
};
$("overview").onpointerup = () => ($("overview").onpointermove = null);

$("zoom").onpointerdown = (event) => {
  const x = event.clientX, from = audio.currentTime;
  $("zoom").setPointerCapture(event.pointerId);
  $("zoom").onpointermove = (e) =>
    jump(Math.max(0, Math.min(data.duration, from - ((e.clientX - x) / $("zoom").clientWidth) * ZOOM_SECONDS)));
};
$("zoom").onpointerup = () => ($("zoom").onpointermove = null);

/* Controls */

const toggle = attempt(async () => (audio.paused ? audio.play() : audio.pause()));
$("play").onclick = toggle;
$("open").onclick = attempt(async () => { if ((await api("open", {})).opened) { chosen.clear(); await refresh(); } });
const add = (folder) => attempt(async () => {
  const result = await api("add", { folder });
  if (result.picked && !result.added) toast("No new audio files there.");
  await refresh();
});
$("addFiles").onclick = add(false);
$("addFolder").onclick = add(true);
$("playlist").onchange = $("search").oninput = drawList;
$("all").onchange = () => {
  for (const { t } of rows.values()) if (!isSkipped(t)) $("all").checked ? chosen.add(t.id) : chosen.delete(t.id);
  drawStates();
};
$("strict").onchange = $("single").onchange = $("noVocals").onchange = $("reset").onchange = attempt(async (event) => {
  await api("settings", {
    strict: $("strict").checked,
    single: $("single").checked,
    vocals: !$("noVocals").checked,
    reset: $("reset").checked,
  });
  await refresh();
  for (const t of library.tracks) if (isSkipped(t)) chosen.delete(t.id);
  if (["strict", "noVocals"].includes(event.target.id)) $("again").hidden = !ready.size;
  drawList();  // these settings change which tracks come first
});
$("find").onclick = attempt(async () => {
  if (open && chosen.has(open)) closeTrack();
  blockedShown = false;
  $("again").hidden = true;
  await api("analyze", { ids: [...chosen] });
  chosen.clear();
  await refresh();
});
$("privacy").onclick = attempt(async () => api("privacy", {}));
$("stop").onclick = attempt(async () => { await api("cancel", {}); await refresh(); });
function confirmReplace(count) {
  const dialog = $("replace");
  $("replaceTitle").textContent = `Replace the cues on ${tracks(count)}?`;
  const others = status.exports.length - count;
  $("replaceText").textContent = others ? `The other ${tracks(others)} in this export had no cues.` : "";
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise((done) => (dialog.onclose = () => done(dialog.returnValue === "yes")));
}
$("export").onclick = attempt(async () => {
  await refresh();
  if (status.replaces.length && !(await confirmReplace(status.replaces.length))) return;
  const result = await api("export", { ids: status.exports });
  if (!result.count) return;
  $("exportedTitle").textContent = `Saved cues for ${tracks(result.count)}`;
  $("exportedPath").textContent = result.path;
  $("exportedBackup").hidden = !result.backup;
  $("exportedBackup").textContent = "Old cues: " + result.backup;
  $("exported").showModal();
});
$("addMemory").onclick = () => {
  data.cues.push({ time: data.beats[nearestBeat(audio.currentTime)], number: MEMORY, name: "Memory cue", kind: "phrase" });
  selected = data.cues.at(-1);
  changed();
};
for (const button of document.querySelectorAll("[data-beats]")) button.onclick = () => nudge(+button.dataset.beats);
$("remove").onclick = remove;
$("undo").onclick = () => { data.cues = data.original.map((c) => ({ ...c })); selected = null; changed(); };

document.onkeydown = (event) => {
  if (!data || document.querySelector("dialog[open]") || event.target.matches("input[type=search], select")) return;
  const actions = {
    " ": toggle,
    ArrowLeft: () => nudge(event.shiftKey ? -4 : -1),
    ArrowRight: () => nudge(event.shiftKey ? 4 : 1),
    Backspace: remove,
    Delete: remove,
  };
  if (actions[event.key]) { event.preventDefault(); actions[event.key](); }
};

poll();
requestAnimationFrame(frame);

"use strict";
const $ = (id) => document.getElementById(id);
const MOTIFS = { castle: "🏰", dragon: "🐉", princess: "👸", girl_knight: "🛡️",
                 knight: "⚔️", forest: "🌲", horse: "🐴", unicorn: "🦄" };
const ICON_ERROR = { silence: "not_heard", refused: "try_other", expired: "try_other" };
let TEXT = {};  // UI texts in the configured language
let CONFIG = {};

let storyId = null, story = null, recorder = null, polling = 0, busy = false;
let pendingUpload = null;  // kept until the server has confirmed the recording

// A single audio element: iOS only allows playback after a touch.
const player = new Audio();
let unlocked = false;
let track = null;  // what is loaded right now: {url, hint}
let queue = [], total = 0;  // the sections still to come, and how many were queued
const SILENCE = "data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAwF0AAIC7AAACABAAZGF0YQIAAAAAAA==";
document.addEventListener("pointerdown", () => {
  if (unlocked) return;
  unlocked = true;
  if (track) return;
  player.src = SILENCE;
  player.play().catch(() => { unlocked = false; });
}, true);

function resume() {
  const item = track;
  player.play().catch((e) => {
    if (track !== item || e.name !== "NotAllowedError") return;
    if (item.hint) stop(); else paint();  // autoplay was blocked: the story waits behind the play button
  });
}

function load(url, hint) {
  if (recorder) return;
  track = { url, hint };
  player.src = url;
  resume();
  paint();
  if (!hint && total > 1) toolsFor(url)?.closest(".page").scrollIntoView({ block: "start", behavior: "smooth" });
}

function playSections(sections) {
  const urls = sections.map((s) => s.audio).filter(Boolean);
  if (!urls.length || recorder) return;
  queue = urls.slice(1); total = urls.length;
  load(urls[0], false);
}
const playLast = () => playSections(story.sections.slice(-1));

function hint(key) {
  if (recorder) return;
  queue = []; total = 1;
  load(`/api/hints/${key}`, true);
}

function stop() {
  track = null; queue = [];
  player.pause();
  paint();
}
const togglePause = () => { if (player.paused) resume(); else player.pause(); };

const toolsFor = (url) => [...document.querySelectorAll(".page .tools")].find((t) => t.dataset.audio === url);

// Shows on screen what is playing, so it is visible even when the device is muted.
function paint() {
  $("player").hidden = !track;
  $("player").classList.toggle("paused", player.paused);
  $("toggle").textContent = player.paused ? "▶️" : "⏸️";
  $("toggle").setAttribute("aria-label", (player.paused ? TEXT.resume : TEXT.pause) || "");
  $("count").textContent = total > 1 ? `${total - queue.length}/${total}` : "";
  for (const tools of document.querySelectorAll(".page .tools")) {
    const active = !!track && tools.dataset.audio === track.url;
    tools.closest(".page")?.classList.toggle("speaking", active);
    const listen = tools.querySelector(".listen");
    if (listen) listen.textContent = active ? (player.paused ? "▶️" : "⏸️") : "🔊";
  }
}
function progress() {
  $("progress").style.width = `${player.duration ? (100 * player.currentTime) / player.duration : 0}%`;
}
player.onplaying = player.onpause = paint;
player.ontimeupdate = player.onloadedmetadata = player.onemptied = progress;
player.onended = () => {
  if (!track) return;
  if (queue.length) load(queue.shift(), false); else stop();
};
player.onerror = () => { if (track) stop(); };
const token = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");

async function api(path, options) {
  const res = await fetch(path, options);
  if (res.status === 401 && !recorder && !pendingUpload) location.reload();  // signed out: show the sign-in
  if (!res.ok) {
    const detail = await res.json().then((d) => d.detail, () => "");
    throw Object.assign(new Error(res.statusText), { status: res.status, detail });
  }
  return res.json();
}

// ---- Home screen ----
async function showHome(speak) {
  polling++; drawingRun++; closeViewer(); storyId = story = null; busy = false;
  stop();
  $("story").hidden = true; $("home").hidden = false;
  if (speak) hint("welcome");
  const stories = await api("/api/stories");
  $("shelf").replaceChildren(...stories.map((s, i) => {
    const b = document.createElement("button");
    b.className = "book";
    b.style.background = `hsl(${parseInt(s.id.slice(0, 4), 16) % 360} 70% 85%)`;
    if (s.cover) {
      const img = new Image();
      img.src = s.cover; img.alt = "";
      b.append(img);
    } else b.append(MOTIFS[s.motif] || "📕");
    const small = document.createElement("small");
    small.textContent = s.title;
    b.append(small);
    if (s.finished) {
      const flag = document.createElement("i");
      flag.textContent = "🏁";
      b.append(flag);
    }
    b.onclick = () => openStory(s.id);
    return b;
  }));
}

// ---- Story ----
function showStory() {
  $("home").hidden = true; $("story").hidden = false;
}

async function openStory(id) {
  polling++; storyId = id; stop(); showStory();
  story = await api(`/api/stories/${id}`);
  render();
  const job = story.job;
  if (job && !["done", "failed"].includes(job.status)) follow(job);
  else {
    setBusy(false);
    if (job?.status === "failed" && !ICON_ERROR[job.error]) showRetry(() => retryJob(job.id));
    playLast();
  }
}

function newStory() {
  polling++; storyId = null; story = { sections: [] }; showStory();
  render(); setBusy(false);
  $("pictures").hidden = false;
  hint("what_about");
}

function render() {
  const sections = story.sections;
  $("title").textContent = sections[0]?.title ?? "";
  $("pages").replaceChildren(...sections.map((s, i) => {
    const page = document.createElement("article");
    page.className = "page";
    page.append(pictureSlot(s));
    const text = document.createElement("p");
    text.textContent = s.text;
    page.append(text);
    if (i === sections.length - 1) {
      const q = document.createElement("p");
      q.className = "question"; q.textContent = s.question;
      page.append(q);
    }
    const tools = document.createElement("div");
    tools.className = "tools";
    fillTools(tools, s);
    page.append(tools);
    return page;
  }));
  paint();
  $("pages").lastElementChild?.scrollIntoView({ block: "start" });
  watchPictures();
}

// ---- Pictures ----
// Place in the queue; nothing while this very picture is being painted.
const queueText = (place) => (place > 0 ? `⏳ ${place}` : "");

function pictureSlot(s) {
  let el;
  if (s.image) {
    el = new Image();
    el.src = s.image; el.alt = "";
    el.onclick = () => view(s.image);
  } else {
    el = document.createElement("div");
    if (s.drawing) {
      const span = document.createElement("span"); span.textContent = "🎨"; el.append(span);
      const place = document.createElement("small"); place.className = "queue"; place.textContent = queueText(s.queue);
      el.append(place);
    }
    else el.hidden = true;
  }
  el.className = "picture";
  return el;
}

function fillTools(tools, s) {
  const button = (icon, label, action) => {
    const b = document.createElement("button");
    b.textContent = icon; b.setAttribute("aria-label", label);
    b.onclick = action;
    return b;
  };
  tools.replaceChildren();
  tools.dataset.audio = s.audio || "";
  if (s.audio) {
    const listen = button("🔊", TEXT.listen_part, () => (track?.url === s.audio ? togglePause() : playSections([s])));
    listen.className = "listen";
    tools.append(listen);
  }
  if (s.image) tools.append(button("🖍️", TEXT.coloring, () => openColoring(s)));
}

// Load finished pictures without rebuilding or scrolling the page.
let drawingRun = 0;
async function watchPictures() {
  const run = ++drawingRun, id = storyId;
  while (run === drawingRun && story?.sections.some((s) => s.drawing)) {
    await new Promise((r) => setTimeout(r, 4000));
    if (run !== drawingRun) return;
    let fresh;
    try { fresh = await api(`/api/stories/${id}`); } catch (e) { continue; }
    if (run !== drawingRun) return;
    for (const s of fresh.sections) {
      const i = story.sections.findIndex((old) => old.id === s.id);
      const page = $("pages").querySelectorAll(".page")[i];
      if (i < 0 || !page) continue;
      const old = story.sections[i];
      if (old.image !== s.image || old.drawing !== s.drawing || old.queue !== s.queue) page.querySelector(".picture").replaceWith(pictureSlot(s));
      if (old.image !== s.image || old.coloring !== s.coloring || old.audio !== s.audio) fillTools(page.querySelector(".tools"), s);
      story.sections[i] = s;
    }
    paint();
  }
}

// The file is fetched by the page itself: a download of the server URL could miss the client certificate.
let downloadUrl = "";
async function offerDownload(url, name) {
  const run = viewing, link = $("viewerDownload");
  link.hidden = true;
  if (!url) return;
  try {
    const blob = await (await fetch(url)).blob();
    if (run !== viewing) return;
    URL.revokeObjectURL(downloadUrl);
    link.href = downloadUrl = URL.createObjectURL(blob);
    link.download = `${name.replace(/[\\/:*?"<>|]+/g, "").trim()}.png`;
    link.hidden = false;
  } catch (e) { /* printing and looking still work */ }
}

// Without url: waiting animation. With a file name: a coloring page that can be printed and saved.
function view(url, name) {
  $("viewerImage").hidden = !url;
  $("viewerWait").hidden = !!url;
  if (url) $("viewerImage").src = url;
  $("viewerPrint").hidden = !url || !name;
  offerDownload(name ? url : null, name);
  $("viewer").hidden = false;
}
let viewing = 0;  // increases whenever the viewer is closed or reopened
function closeViewer() { viewing++; $("viewer").hidden = true; }
$("viewerClose").onclick = closeViewer;

// The coloring page is only drawn on the first tap.
async function openColoring(section) {
  const run = ++viewing, id = storyId;
  const name = `${story.sections[0].title} ${story.sections.findIndex((s) => s.id === section.id) + 1}`;
  const show = (url) => { section.coloring = url; view(url, name); hint("coloring_ready"); };
  if (section.coloring) return show(section.coloring);
  view(null);
  $("viewerWait").querySelector(".queue").textContent = "";
  hint("coloring_wait");
  const fail = () => { if (run === viewing) { closeViewer(); hint("error"); } };
  try {
    await api(`/api/sections/${section.id}/coloring`, { method: "POST" });
    while (run === viewing) {
      const s = (await api(`/api/stories/${id}`)).sections.find((x) => x.id === section.id);
      if (run !== viewing) return;
      if (s?.coloring) return show(s.coloring);
      if (!s?.coloring_busy) return fail();
      $("viewerWait").querySelector(".queue").textContent = queueText(s.coloring_queue);
      await new Promise((r) => setTimeout(r, 2000));
    }
  } catch (e) { fail(); }
}
$("viewerPrint").onclick = () => print();

function setBusy(value) {
  busy = value;
  $("waiting").hidden = !value;
  $("mic").disabled = value;
  $("help").disabled = value;
  $("rewrite").disabled = value || !story?.sections.length;
  $("all").disabled = !story?.sections.some((s) => s.audio);
  // A finished story can be read, listened to and ended differently, but not continued.
  const done = !!story?.finished;
  $("mic").hidden = $("help").hidden = done;
  $("next").hidden = !done || value;
  $("finish").hidden = done || !story?.sections.length;
  $("finish").disabled = value;
  if (value || done) $("pictures").hidden = true;
}

// Polls until the turn is finished. The text shows up as soon as it is written.
async function follow(job) {
  const run = ++polling;
  setBusy(true);
  storyId = job.story_id;
  let shown = false;
  while (run === polling) {
    try {
      job = await api(`/api/jobs/${job.id}`);
      if (run !== polling) return;
      const textReady = job.section_id && !shown;
      if (textReady || job.status === "done") {
        story = await api(`/api/stories/${storyId}`);
        if (run !== polling) return;
        render(); setBusy(job.status !== "done"); shown = true;
      }
      if (job.status === "done") { playLast(); return; }
      if (job.status === "failed") {
        setBusy(false);
        hint(ICON_ERROR[job.error] || "error");
        if (!ICON_ERROR[job.error]) showRetry(() => retryJob(job.id));
        return;
      }
    } catch (e) { /* briefly unreachable: keep trying */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
}

const retryJob = (id) => api(`/api/jobs/${id}/retry`, { method: "POST" }).then(follow);

function showRetry(action) {
  const b = document.createElement("button");
  b.className = "round big"; b.textContent = "🔁"; b.setAttribute("aria-label", TEXT.retry);
  b.onclick = () => { b.remove(); action(); };
  $("pages").append(b);
  b.scrollIntoView();
}

async function submit(send) {
  setBusy(true);
  const run = ++polling;
  hint("wait");
  try {
    const job = await send();
    pendingUpload = null;
    if (run === polling) follow(job);
  } catch (e) {
    if (run !== polling) return;
    setBusy(false);
    if (e.status === 409) { pendingUpload = null; return openStory(storyId); }
    hint("error");
    showRetry(() => submit(send));
  }
}

// ---- Recording ----
async function toggleRecording() {
  if (recorder) return recorder.stop();
  if (busy) return;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch (e) {
    return hint("microphone");
  }
  stop();
  $("pictures").hidden = true;
  const mime = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus"].find((m) => MediaRecorder.isTypeSupported(m));
  const chunks = [], started = Date.now(), target = storyId;
  recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : {});
  recorder.ondataavailable = (e) => chunks.push(e.data);
  const limit = setTimeout(() => recorder?.stop(), 180000);
  recorder.onstop = () => {
    clearTimeout(limit);
    stream.getTracks().forEach((t) => t.stop());
    const blob = new Blob(chunks, { type: recorder.mimeType });
    recorder = null;
    $("mic").classList.remove("recording"); $("mic").textContent = "🎤";
    if (Date.now() - started < 1000 || !blob.size) return hint("not_heard");
    const form = new FormData();
    form.append("audio", blob, "recording");
    form.append("client_token", token());
    pendingUpload = form;
    // The recording is saved even if the child has already left for the home screen.
    const send = () => api(target ? `/api/stories/${target}/recordings` : "/api/stories", { method: "POST", body: form });
    if ($("story").hidden || storyId !== target) send().then(() => { pendingUpload = null; });
    else submit(send);
  };
  recorder.start();
  $("mic").classList.add("recording"); $("mic").textContent = "⏹️";
}

function pickMotif(key) {
  if (busy) return;
  hint(key);
  const body = JSON.stringify({ motif: key, client_token: token() });
  const url = storyId ? `/api/stories/${storyId}/motif` : "/api/motif";
  submit(() => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body }));
}

function buildPictures(names) {
  $("pictures").append(...Object.entries(MOTIFS).map(([key, icon]) => {
    const b = document.createElement("button");
    b.textContent = icon; b.dataset.motif = key; b.setAttribute("aria-label", names[key]);
    b.onclick = () => pickMotif(key);
    return b;
  }));
}
$("new").onclick = newStory;
$("back").onclick = () => { if (recorder) recorder.stop(); showHome(false); };
$("mic").onclick = toggleRecording;
$("help").onclick = () => { $("pictures").hidden = !$("pictures").hidden; };
$("all").onclick = () => playSections(story.sections);
$("toggle").onclick = togglePause;
$("stop").onclick = stop;
$("rewrite").onclick = () => {
  if (busy || !storyId) return;
  const form = new FormData();
  form.append("client_token", token());
  submit(() => api(`/api/stories/${storyId}/rewrite`, { method: "POST", body: form }));
};
$("next").onclick = () => { stop(); newStory(); };
// Ending a story cannot be undone, so it takes a second tap.
$("finish").onclick = () => {
  if (busy || !storyId) return;
  $("finishAsk").showModal();
  hint("finish_ask");
};
$("finishNo").onclick = () => { $("finishAsk").close(); stop(); };
$("finishYes").onclick = () => {
  $("finishAsk").close();
  const form = new FormData();
  form.append("client_token", token());
  submit(() => api(`/api/stories/${storyId}/finish`, { method: "POST", body: form }));
};
addEventListener("beforeunload", (e) => { if (recorder || pendingUpload) e.preventDefault(); });

// ---- Parents' area: hold for 3 seconds, then enter the PIN ----
let holdTimer = 0, pin = "";
const gear = $("parents");
gear.onpointerdown = (e) => {
  if (e.button !== 0) return;
  gear.setPointerCapture(e.pointerId);
  clearTimeout(holdTimer);
  gear.classList.add("holding");
  holdTimer = setTimeout(() => {
    gear.classList.remove("holding");
    $("pin").value = ""; $("parentMsg").textContent = "";
    $("pinForm").hidden = false; $("settingsForm").hidden = $("drawMissing").hidden = true;
    $("parentArea").showModal();
  }, 3000);
};
gear.onpointerup = gear.onpointercancel = () => {
  clearTimeout(holdTimer); gear.classList.remove("holding");
};
gear.oncontextmenu = (e) => e.preventDefault();
$("closeParents").onclick = () => $("parentArea").close();

async function settingsRequest(body) {
  const options = { headers: { "X-Parent-Pin": pin } };
  if (body) Object.assign(options, { method: "POST", body: JSON.stringify(body),
    headers: { ...options.headers, "Content-Type": "application/json" } });
  const res = await fetch("/api/settings", options);
  const data = await res.json();
  if (!res.ok) throw new Error(TEXT[data.detail] || data.detail);
  return data;
}

function showSettings(data) {
  const form = $("settingsForm");
  const select = (name, values, current) => {
    const label = document.createElement("label");
    label.textContent = TEXT[name];
    const s = document.createElement("select");
    s.name = name;
    s.append(...values.map((v) => new Option(TEXT[v] || v, v, false, v === current)));
    label.append(s);
    return label;
  };
  const save = document.createElement("button");
  save.textContent = TEXT.save;
  form.replaceChildren(
    ...Object.entries(data.choices).map(([b, v]) => select(b, v, data.providers[b])),
    select("drawing_style", data.drawing_styles, data.drawing_style), save);
  $("parentMsg").textContent = Object.entries(data.problems).map(([block, code]) => `${TEXT[block]}: ${TEXT[code] || code}`).join(" ");
  $("pinForm").hidden = true; form.hidden = false;
  $("drawMissing").hidden = false;
}
$("drawMissing").onclick = async () => {
  const res = await fetch("/api/pictures/missing", { method: "POST", headers: { "X-Parent-Pin": pin } });
  const data = await res.json();
  $("parentMsg").textContent = res.ok ? TEXT.drawing_count.replace("{count}", data.queued) : TEXT[data.detail] || data.detail;
};

$("pinForm").onsubmit = async (e) => {
  e.preventDefault();
  pin = $("pin").value;
  try { showSettings(await settingsRequest()); } catch (err) { $("parentMsg").textContent = err.message; }
};
$("settingsForm").onsubmit = async (e) => {
  e.preventDefault();
  const values = Object.fromEntries(new FormData(e.target));
  const { drawing_style, ...providers } = values;
  try {
    showSettings(await settingsRequest({ providers, drawing_style }));
    $("parentMsg").textContent ||= TEXT.saved;
  } catch (err) { $("parentMsg").textContent = err.message; }
};

async function start() {
  const config = await api("/api/config");
  CONFIG = config;
  TEXT = config.ui;
  document.documentElement.lang = config.language;
  document.title = config.app_name;
  document.querySelectorAll("[data-label]").forEach((el) => el.setAttribute("aria-label", TEXT[el.dataset.label]));
  document.querySelectorAll("[data-text]").forEach((el) => { el.textContent = TEXT[el.dataset.text]; });
  buildPictures(config.motif_names);
  if (config.google_client_id && !(await signIn())) return;
  await showHome(false);
}
start();
// The first hint needs a touch (autoplay policy).
document.addEventListener("pointerup", (e) => {
  if (!$("home").hidden && !e.target.closest("button, dialog, #player")) hint("welcome");
}, { once: true });

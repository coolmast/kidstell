"use strict";
// Google sign-in, family and children's profiles. Only used when the server has a GOOGLE_CLIENT_ID.
// Uses $, TEXT, CONFIG, api, stop and hint from app.js, which is loaded first.
let ME = null;

const element = (tag, text, action) => {
  const el = document.createElement(tag);
  el.textContent = text;
  if (action) { el.type = "button"; el.onclick = action; }
  return el;
};
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
const reason = (e) => TEXT[e.detail] || TEXT.failed;
const profileCookie = (id) => { document.cookie = `profile=${id}; Path=/; SameSite=Lax; Max-Age=${id ? 15552000 : 0}`; };
const currentProfile = () => /(?:^|; )profile=([a-z0-9]+)/.exec(document.cookie)?.[1];

// A sum keeps small children out of profile switching and account settings.
function gate(ok) {
  const random = (n) => Math.floor(Math.random() * n);
  const ask = () => {
    const a = 3 + random(9), b = 3 + random(9), answers = new Set([a + b]);
    while (answers.size < 3) answers.add(a + b + random(7) - 3);
    $("question").textContent = `${a} + ${b}`;
    $("answers").replaceChildren(...[...answers].sort(() => Math.random() - 0.5).map((n) =>
      element("button", n, () => { if (n !== a + b) return ask(); $("gate").close(); ok(); })));
  };
  ask();
  $("gate").showModal();
}

const only = (screen) => ["login", "profiles", "home", "story"].forEach((id) => { $(id).hidden = id !== screen; });

// Resolves to true once a family and a profile are there; otherwise it shows what is missing.
async function signIn() {
  let res;
  try { res = await fetch("/api/me"); } catch (e) { res = null; }
  if (res?.status === 401) { showLogin(); return false; }
  if (!res?.ok) { only("login"); $("loginMsg").textContent = TEXT.failed; return false; }
  ME = await res.json();
  if (!ME.family) { showInvites(); return false; }
  const profile = ME.family.profiles.find((p) => p.id === currentProfile() && !p.hidden);
  if (!profile) { showProfiles(); return false; }
  $("who").textContent = profile.emoji;
  $("who").hidden = false;
  return true;
}

function showLogin() {
  only("login");
  const button = document.createElement("div");
  $("loginBody").replaceChildren(button);
  // The only script from outside, and only on this screen: Google's sign-in button.
  const script = document.createElement("script");
  script.src = "https://accounts.google.com/gsi/client";
  script.onload = () => {
    google.accounts.id.initialize({ client_id: CONFIG.google_client_id, callback: async ({ credential }) => {
      try { await post("/api/login", { credential }); location.reload(); } catch (e) { $("loginMsg").textContent = reason(e); }
    } });
    google.accounts.id.renderButton(button, { theme: "outline", size: "large", shape: "pill", locale: CONFIG.language, width: 280 });
  };
  script.onerror = () => { $("loginMsg").textContent = TEXT.google_unreachable; };
  document.head.append(script);
}

const signOut = async () => { await post("/api/logout"); location.reload(); };

function showInvites() {
  only("login");
  $("loginBody").replaceChildren(
    element("p", ME.email),
    ...ME.invites.map((i) => element("button", TEXT.accept_invite.replace("{email}", i.by), async () => {
      try { await post("/api/group/join", { group_id: i.group_id }); location.reload(); } catch (e) { $("loginMsg").textContent = reason(e); }
    })),
    element("button", TEXT.sign_out, signOut));
  $("loginMsg").textContent = ME.invites.length ? "" : TEXT.not_invited;
}

const freeAnimals = () => CONFIG.animals.filter((a) => !ME.family.profiles.some((p) => !p.hidden && p.emoji === a));
const useProfile = (id) => { profileCookie(id); location.reload(); };

function showProfiles() {
  only("profiles");
  const visible = ME.family.profiles.filter((p) => !p.hidden);
  const tiles = visible.map((p) => element("button", p.emoji, () => useProfile(p.id)));
  const add = element("button", "➕", () => {
    $("profileGrid").replaceChildren(...freeAnimals().map((emoji) =>
      element("button", emoji, async () => useProfile((await post("/api/profiles", { emoji })).id))));
  });
  add.setAttribute("aria-label", TEXT.new_profile);
  $("profileGrid").replaceChildren(...tiles, add);
}

async function openAccount() {
  ME = await api("/api/me");
  const family = ME.family, body = $("accountBody");
  // every change reloads the list; errors are shown below it
  const change = (path, data) => async () => {
    try { await post(path, data); $("accountMsg").textContent = ""; await openAccount(); } catch (e) { $("accountMsg").textContent = reason(e); }
  };
  const sure = (action) => () => { if (confirm(TEXT.confirm)) action(); };
  const row = (text, ...buttons) => { const r = element("div", ""); r.className = "row"; r.append(element("span", text), ...buttons); return r; };

  body.replaceChildren(element("p", ME.email), element("h3", TEXT.family),
    ...family.members.map((email) => row(`${email === family.admin ? "👑 " : ""}${email}`,
      ...(family.is_admin && email !== family.admin ? [element("button", TEXT.remove, sure(change("/api/group/remove", { email })))] : []))),
    ...family.invites.map((email) => row(`✉️ ${email}`, element("button", TEXT.remove, change("/api/group/remove", { email })))));

  if (family.is_admin) {
    const form = document.createElement("form");
    const input = document.createElement("input");
    input.type = "email"; input.required = true; input.placeholder = TEXT.invite_email;
    form.append(input, element("button", TEXT.invite), element("small", TEXT.invite_hint));
    form.onsubmit = (e) => { e.preventDefault(); change("/api/group/invite", { email: input.value })(); };
    body.append(form, element("h3", TEXT.profiles), ...family.profiles.map((p) =>
      row(p.emoji, element("button", p.hidden ? TEXT.restore : TEXT.hide, change(`/api/profiles/${p.id}`, { hidden: !p.hidden })))));
  } else {
    body.append(element("button", TEXT.leave, sure(async () => { await post("/api/group/leave"); location.reload(); })));
  }
  body.append(element("button", TEXT.sign_out, signOut));
  if (!$("accountArea").open) $("accountArea").showModal();
}

$("account").onclick = () => gate(openAccount);
$("accountClose").onclick = () => location.reload();
$("gateClose").onclick = () => $("gate").close();
$("who").onclick = () => gate(() => { stop(); showProfiles(); hint("who_are_you"); });

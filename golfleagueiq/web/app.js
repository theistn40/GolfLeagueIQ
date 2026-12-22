/* GolfLeagueIQ web client: mobile-first, no build step. */
"use strict";

/* /play/<code> is the players' phone scorecard: no account, one group, scoring and leaderboard only. */
const PLAY = (location.pathname.match(/^\/play\/([\w-]+)/) || [])[1] || null;
const S = {
  user: PLAY ? `link-${PLAY}` : localStorage.getItem("gliq_user"),
  scorer: PLAY && Number(localStorage.getItem(`gliq_scorer_${PLAY}`)) || null,  // who is keeping score on this phone
  org: Number(localStorage.getItem("gliq_org")) || null,
  event: Number(localStorage.getItem("gliq_event")) || null,
  view: "info", hole: 1, timer: null,
  retryAt: 0, dirty: false, scoreDraw: 0, syncError: null,  // live scoring with poor reception
};
const $ = (sel, el = document) => el.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (c) => (c == null ? "—" : (c < 0 ? "-" : "") + "$" + (Math.abs(c) / 100).toFixed(2));
const signed = (n) => (n > 0 ? `<span class="pos">+${n}</span>` : n < 0 ? `<span class="neg">${n}</span>` : "0");
const fmtHi = (v) => (v == null ? "" : v < 0 ? "+" + Math.abs(v).toFixed(1) : v.toFixed(1));
const when = (d) => new Date(d).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 3500);
}

/* ---- sign-in: development (golfer ID, this computer only) or Supabase (email and password) ---- */
const AUTH = JSON.parse(localStorage.getItem("gliq_auth") || '{"mode":"dev"}');
async function loadAuthConfig() {
  try { Object.assign(AUTH, await (await fetch("/api/auth/config")).json()); localStorage.setItem("gliq_auth", JSON.stringify(AUTH)); }
  catch (_) { /* offline: keep the saved settings */ }
}
const session = () => JSON.parse(localStorage.getItem("gliq_session") || "null");
const saveSession = (j) => localStorage.setItem("gliq_session", JSON.stringify({
  access_token: j.access_token, refresh_token: j.refresh_token, expires_at: Date.now() + (Number(j.expires_in) || 3600) * 1000 }));
async function gotrue(path, body, token, method) {
  const r = await fetch(`${AUTH.supabase_url}/auth/v1/${path}`, { method: method || (body === undefined ? "GET" : "POST"),
    headers: { apikey: AUTH.anon_key, "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(j.error_description || j.msg || j.message || `Sign-in service error ${r.status}`), { status: r.status });
  return j;
}
let refreshing = null;
async function accessToken(force = false) {
  const s = session();
  if (!s) return null;
  if (!force && s.expires_at - Date.now() > 60000) return s.access_token;
  refreshing = refreshing || gotrue("token?grant_type=refresh_token", { refresh_token: s.refresh_token })
    .then((j) => { saveSession(j); return j.access_token; }).finally(() => (refreshing = null));
  return refreshing;
}
async function authHeaders(force) {
  if (PLAY) return { "X-Score-Link": PLAY, "X-Scorer": S.scorer || 0 };
  if (AUTH.mode !== "supabase") return { "X-User-Id": S.user };
  try { return { Authorization: `Bearer ${await accessToken(force)}` }; }
  catch (e) { if (e.status) { logout(); throw new Error("Please sign in again"); } throw connectionLost(); }
}

async function api(path, opts = {}, retried = false) {
  const headers = { ...(await authHeaders(retried)), ...(opts.headers || {}) };
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  if (opts.timeout) opts.signal = AbortSignal.timeout(opts.timeout);
  let res;
  try { res = await fetch(path, { ...opts, headers }); } catch (_) { throw connectionLost(); }
  if ([502, 503, 504].includes(res.status) && !(res.headers.get("content-type") || "").includes("json")) throw connectionLost();  // proxy: server is down
  S.retryAt = 0;
  if (res.status === 401 && AUTH.mode === "supabase" && !PLAY && !retried && session()) return api(path, opts, true);
  if (res.status === 401) { logout(); throw new Error("Please sign in"); }
  if (!res.ok) {
    let msg = res.statusText, detail;
    try { const j = await res.json(); detail = j.detail;
      msg = Array.isArray(detail) ? detail.map((d) => `${(d.loc || []).slice(1).join(" ")}: ${d.msg}`).join("; ") : detail.message || detail; } catch (_) {}
    throw Object.assign(new Error(msg), { confirm: detail?.confirm });
  }
  const ct = res.headers.get("content-type") || "";
  if (!ct.includes("json")) return res;
  const text = await res.text().catch(() => { throw connectionLost(); });
  return JSON.parse(text);
}

/* ---- working without reception ----
   After a failed request, use saved copies for 15 s instead of making the scorer wait on every hole. */
function connectionLost() {
  S.retryAt = Date.now() + 15000;
  return Object.assign(new Error("No connection to GolfLeagueIQ. Live scoring still works; other pages need a connection."), { offline: true });
}
const offlineNow = () => !navigator.onLine || Date.now() < S.retryAt;
const cacheKey = (path) => `gliq_cache_${S.user}_${path}`;
const readCache = (path) => JSON.parse(localStorage.getItem(cacheKey(path)) || "null");
const writeCache = (path, data) => localStorage.setItem(cacheKey(path), JSON.stringify(data));
/* Like api() for GET, but falls back to the last copy saved on this device. */
async function cachedApi(path) {
  const saved = readCache(path);
  if (saved && offlineNow()) return saved;
  try { const data = await api(path, { timeout: 20000 }); writeCache(path, data); return data; }
  catch (e) { if (e.offline && saved) return saved; throw e; }
}

async function download(path, fallbackName) {
  try {
    const res = await api(path);
    const blob = await res.blob();
    const cd = res.headers.get("content-disposition") || "";
    const name = (cd.match(/filename="([^"]+)"/) || [])[1] || fallbackName;
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: name });
    a.click(); URL.revokeObjectURL(a.href);
  } catch (e) { toast(e.message, true); }
}

const fmtButtons = (path, name) => ["pdf", "xlsx", "csv", "txt"]
  .map((f) => `<button data-dl="${esc(path)}${path.includes("?") ? "&" : "?"}format=${f}" data-name="${esc(name)}.${f}">${f.toUpperCase()}</button>`).join("");

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-dl]");
  if (b) download(b.dataset.dl, b.dataset.name);
});

/* ---------------- auth & shell ---------------- */
function logout() {
  const waiting = myQueue().length;
  Object.keys(localStorage).filter((k) => k.startsWith("gliq_cache_") || k.startsWith("gliq_group_")).forEach((k) => localStorage.removeItem(k));
  const s = session();
  if (s && AUTH.mode === "supabase") gotrue("logout", {}, s.access_token).catch(() => {});
  localStorage.removeItem("gliq_session");
  setAuthStep("signin");  // never leave the next person on a choose-a-password step
  localStorage.removeItem("gliq_user"); S.user = null; S.group = null; S.view = "info"; clearInterval(S.timer); showLogin();
  if (waiting) toast(`${waiting} scores are still on this device. They will be sent when you sign in here again.`);
}
function showLogin() {
  $("#login").hidden = false; $("main").hidden = true; $("#tabs").hidden = true; $(".topbar").hidden = true;
  $("#devLogin").hidden = AUTH.mode === "supabase"; $("#supaLogin").hidden = AUTH.mode !== "supabase";
}
let authStep = "signin";
function setAuthStep(step) {
  authStep = step;
  const t = { signin: ["Sign in", "Sign in"], signup: ["Create your password", "Create account"], forgot: ["Reset your password", "Email me a reset link"],
    newpass: ["Choose a new password", "Save new password"], welcome: ["Welcome to GolfLeagueIQ! Choose your password", "Save password"] }[step];
  const choosing = step === "newpass" || step === "welcome";
  $("#authTitle").textContent = t[0]; $("#authGo").textContent = t[1];
  $("#authPassWrap").hidden = step === "forgot"; $("#authEmail").parentElement.hidden = choosing;
  $("#authPass").autocomplete = step === "signin" ? "current-password" : "new-password";
  $("#authLinks").hidden = step !== "signin"; $("#authBack").hidden = step === "signin" || choosing;
}
document.querySelectorAll("[data-auth]").forEach((a) => (a.onclick = (e) => { e.preventDefault(); setAuthStep(a.dataset.auth); }));
$("#supaLogin").onsubmit = async (e) => {
  e.preventDefault();
  const email = $("#authEmail").value.trim(), password = $("#authPass").value, back = encodeURIComponent(location.origin + "/");
  const choosing = authStep === "newpass" || authStep === "welcome";
  if (!choosing && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return toast("Enter your email address", true);
  if (authStep !== "forgot" && password.length < 8) return toast("Use a password of at least 8 characters", true);
  await busy($("#authGo"), async () => {
    try {
      if (authStep === "signin") {
        saveSession(await gotrue("token?grant_type=password", { email, password }));
      } else if (authStep === "signup") {
        const j = await gotrue(`signup?redirect_to=${back}`, { email, password });
        if (!j.access_token) { setAuthStep("signin"); return toast("Check your email and click the link to confirm your address, then sign in here."); }
        saveSession(j);
      } else if (authStep === "forgot") {
        await gotrue(`recover?redirect_to=${back}`, { email });
        setAuthStep("signin"); return toast("If that email has an account, a reset link is on its way.");
      } else {
        await gotrue("user", { password }, await accessToken(), "PUT");
        toast(authStep === "welcome" ? "Password saved. Next time, sign in with your email and this password." : "New password saved");
      }
      $("#authPass").value = ""; S.view = "info"; S.choose = true; boot();
    } catch (err) {
      toast(/Failed to fetch/.test(err.message) ? "Can't reach the sign-in service. Check your connection." :
        /Invalid login credentials/i.test(err.message) ? "Wrong email or password. First time here? Create your password." : err.message, true);
    }
  });
};
/* an email link opened in a tab that already shows GolfLeagueIQ */
window.addEventListener("hashchange", () => { if (/access_token=|error_description=/.test(location.hash) && !PLAY) boot(); });
/* links in Supabase emails come back as #access_token=...&type=signup|recovery|magiclink */
function takeEmailLink() {
  const p = new URLSearchParams(location.hash.slice(1)), invited = new URLSearchParams(location.search).has("invited");
  if (p.get("error_description")) {
    const msg = p.get("error_description").replace(/\+/g, " ");
    toast(/expired|invalid/i.test(msg) ? "That email link has expired or was already used. Ask your administrator to press Invite again, or use Forgot password." : msg, true);
    history.replaceState(null, "", location.pathname); return;
  }
  if (!p.get("access_token")) return;
  saveSession({ access_token: p.get("access_token"), refresh_token: p.get("refresh_token"), expires_in: p.get("expires_in") });
  history.replaceState(null, "", location.pathname);
  if (p.get("type") === "recovery") S.recovery = "newpass";
  else if (invited) S.recovery = "welcome";
  else toast("Email confirmed. Welcome!");
}
$("#loginBtn").onclick = async () => {
  const who = $("#loginId").value.trim();
  if (!who) return toast("Enter your email or golfer ID", true);
  try {
    const r = await fetch("/api/dev/sign-in", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ who }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || r.statusText);
    S.user = String(j.id); localStorage.setItem("gliq_user", S.user); S.view = "info"; S.choose = true; boot();
  } catch (e) { toast(e.message === "Failed to fetch" ? "Can't reach GolfLeagueIQ. Is the server running?" : e.message, true); }
};
$("#loginId").onkeydown = (e) => { if (e.key === "Enter") $("#loginBtn").click(); };
$("#logoutBtn").onclick = logout;
$("#tabs").onclick = (e) => { const b = e.target.closest("button"); if (b) go(b.dataset.view); };
$("#orgSelect").onchange = (e) => { S.org = Number(e.target.value); localStorage.setItem("gliq_org", S.org); S.event = S.boardEvent = S.scoresEvent = S.seasonOne = S.seasonAll = null; S.group = null; showTabs(); go(S.view); };

async function boot() {
  if (PLAY) return bootPhone();
  await loadAuthConfig();
  if (AUTH.mode === "supabase") {
    takeEmailLink();
    if (!session()) return showLogin();
    if (S.recovery) { const step = S.recovery; S.recovery = false; showLogin(); return setAuthStep(step); }
    S.user = S.user || "me";
  }
  if (!S.user) return showLogin();
  try {
    S.me = await cachedApi("/api/me");
    if (AUTH.mode === "supabase" && S.user !== String(S.me.id)) { S.user = String(S.me.id); localStorage.setItem("gliq_user", S.user); }
    S.orgs = await cachedApi("/api/organizations");
  } catch (e) {
    if (e.offline) return toast(e.message, true);
    if (AUTH.mode === "supabase") localStorage.removeItem("gliq_session");
    showLogin(); toast(e.message, true); return;
  }
  $("#login").hidden = true; $("main").hidden = false; $("#tabs").hidden = false; $(".topbar").hidden = false;
  const orgs = S.orgs;
  if (!orgs.find((o) => o.id === S.org)) S.org = orgs[0]?.id || null;
  $("#orgSelect").innerHTML = orgs.map((o) => `<option value="${o.id}" ${o.id === S.org ? "selected" : ""}>${esc(o.name)}</option>`).join("")
    || "<option>No leagues yet</option>";
  updateSyncBadge();
  showTabs();
  if (S.choose && orgs.length > 1) return chooseLeague(orgs);
  S.choose = false;
  if (offlineNow()) S.view = "score";  // opened without reception: scoring is the page that works
  go(S.view);
}
function chooseLeague(orgs) {
  S.choose = false;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.remove("active"));
  $("#view").innerHTML = `<h2>Choose your league</h2><p class="muted">You can switch leagues at any time with the box at the top of the page.</p>
    <div class="card">${orgs.map((o) => `<button class="pick" data-org="${o.id}">${esc(o.name)}
      <span class="muted small">${esc(o.roles.includes("league_admin") ? "League Administrator" : o.roles.includes("super_admin") ? "Super Administrator" : "Player")}</span></button>`).join("")}</div>`;
  $("#view").querySelectorAll("[data-org]").forEach((b) => (b.onclick = () => {
    S.org = Number(b.dataset.org); localStorage.setItem("gliq_org", S.org); $("#orgSelect").value = S.org;
    S.event = S.boardEvent = S.scoresEvent = S.seasonOne = S.seasonAll = null; showTabs(); go("info");
  }));
}
function bootPhone() {
  document.body.classList.add("phone");
  $('link[rel="manifest"]').href = `/play/${PLAY}/app.webmanifest`;
  $("#login").hidden = true; $("main").hidden = false; $("#tabs").hidden = false; $(".topbar").hidden = false;
  $("#orgSelect").hidden = $("#logoutBtn").hidden = true;
  document.querySelectorAll("#tabs button").forEach((b) => (b.hidden = !["score", "board"].includes(b.dataset.view)));
  updateSyncBadge();
  go("score");
}
function showTabs() {
  $("#adminTab").hidden = !S.me.is_superadmin && !runsALeague();
  $("#coursesTab").hidden = !isAdmin();
  if (S.view === "admin" && $("#adminTab").hidden || S.view === "courses" && !isAdmin()) S.view = "info";
}

function orgRoles() { return ((S.orgs || []).find((x) => x.id === S.org) || {}).roles || []; }
/* events, schedule, scoring: league or tournament administrators, and the Super Administrator */
function isAdmin() {
  return !!S.me?.is_superadmin || orgRoles().some((r) => ["league_admin", "tournament_admin"].includes(r));
}
/* what happened to an invitation email, in one line */
function inviteNote(inv) {
  if (!inv) return "";
  return inv.sent ? `Invitation emailed to ${inv.email}.` : `No invitation sent: ${inv.reason}`;
}
async function invite(golferId, orgId) {
  const r = await api(`/api/organizations/${orgId}/members/${golferId}/invite`, { method: "POST" });
  toast(inviteNote(r), !r.sent);
  return r;
}

/* players, handicaps, uploads, emails: League Administrators and the Super Administrator */
/* the Administration page: the Super Administrator, and League Administrators for their own leagues */
function runsALeague() { return (S.me?.memberships || []).some((m) => m.roles.includes("league_admin")); }
function isLeagueAdmin() { return !!S.me?.is_superadmin || orgRoles().includes("league_admin"); }

function go(view) {
  S.view = view; clearInterval(S.timer);
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $("#tabs button.active")?.scrollIntoView({ block: "nearest", inline: "center" });
  const v = $("#view");
  v.innerHTML = '<p class="muted">Loading…</p>';
  VIEWS[view](v).catch((e) => { v.innerHTML = `<div class="card">${esc(e.message)}</div>`; });
}

/* ---------------- home ---------------- */
async function homeView(v) {
  const q = S.org ? `?org_id=${S.org}` : "";
  const [stats, cal] = await Promise.all([api(`/api/me/stats${q}`), api(`/api/me/calendar${q}`)]);
  const league = (S.orgs || []).find((o) => o.id === S.org);
  const conflictIds = new Set(cal.conflicts.flat());
  const f = stats.financial;
  v.innerHTML = `
    <h2>Welcome, ${esc(S.me.name)}</h2>
    ${league ? `<p class="muted">Your figures in ${esc(league.name)}. Choose another league at the top of the page to see that one.</p>` : ""}
    <div class="grid">
      <div class="stat"><div class="v">${fmtHi(S.me.handicap_index) || "—"}</div><div class="l">Handicap Index</div></div>
      <div class="stat"><div class="v">${stats.rounds}</div><div class="l">Rounds played</div></div>
      <div class="stat"><div class="v">${signed(stats.points_vs_quota)}</div><div class="l">Points vs quota</div></div>
      <div class="stat"><div class="v">${stats.birdies}</div><div class="l">Birdies</div></div>
      <div class="stat"><div class="v">${stats.skins_won}</div><div class="l">Skins won</div></div>
      <div class="stat"><div class="v">${money(f.net_cents)}</div><div class="l">Net competition results</div></div>
    </div>
    <h3>My calendar <button data-dl="/api/me/calendar.ics${q}" data-name="golfleagueiq.ics">Export .ics</button></h3>
    <div class="card scroll"><table><tr><th>When</th><th>Event</th><th>Course</th></tr>
      ${cal.entries.map((e) => `<tr><td>${when(e.start)} ${conflictIds.has(e.uid) ? '<span class="badge" title="Same time as a date in another of your leagues">Clash with another league</span>' : ""}</td>
        <td>${esc(e.title)}</td><td>${esc(e.location)}</td></tr>`).join("") || '<tr><td colspan="3" class="muted">Nothing scheduled</td></tr>'}</table></div>
    <h3>Personal financial summary</h3>
    <div class="grid">
      <div class="stat"><div class="v">${money(f.entry_fees_cents)}</div><div class="l">Entry fees paid</div></div>
      <div class="stat"><div class="v">${money(f.game_winnings_cents)}</div><div class="l">Game winnings</div></div>
      <div class="stat"><div class="v">${money(f.skins_winnings_cents)}</div><div class="l">Skins winnings</div></div>
    </div>
    <p class="muted small">Private to you. Excludes greens fees, cart fees and other golf expenses.</p>`;
}

/* ---------------- roster + import/export ---------------- */
async function rosterView(v) {
  if (!S.org) return (v.innerHTML = '<div class="card">Create or join a league first.</div>');
  const [members, teeNames] = await Promise.all([api(`/api/organizations/${S.org}/members`), api(`/api/organizations/${S.org}/tee-names`)]);
  const admin = isLeagueAdmin();
  const teeBox = (m) => {  // the tees this golfer usually plays; empty = each date's own tees
    const names = [...new Set([...teeNames, ...(m.tee_name ? [m.tee_name] : [])])];
    if (!names.length) return `<input data-f="tee_name" data-g="${m.golfer_id}" value="${esc(m.tee_name || "")}" size="7" placeholder="e.g. White">`;
    return `<select data-f="tee_name" data-g="${m.golfer_id}" aria-label="Tees for ${esc(m.name)}"><option value="">Date's tees</option>
      ${names.map((n) => `<option ${n === m.tee_name ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>`;
  };
  v.innerHTML = `
    <h2>Master golfer roster <span class="pill">${members.length} golfers</span></h2>
    <div class="card">
      <h3 style="margin-top:0">Export roster & handicaps</h3>
      <div class="row">${fmtButtons(`/api/organizations/${S.org}/roster/export`, "roster")}</div>
      ${admin ? "" : '<p class="muted small">Email addresses and phone numbers are visible only to league administrators.</p>'}
    </div>
    ${admin ? `<div class="card">
      <h3 style="margin-top:0">Upload players & handicaps</h3>
      <p class="muted small">Accepts .csv, .xlsx, .txt and .pdf. Columns are matched by header: First/Last Name or Name, Email, Phone,
        GHIN Number, Handicap Index (+ for plus), League Handicap, Points Quota, Division. Existing golfers are matched by GHIN, email, then name.</p>
      <div class="row">
        <input type="file" id="impFile" accept=".csv,.xlsx,.txt,.pdf">
        <select id="impMode"><option value="full">Add & update players (initial setup)</option>
          <option value="hcp">Update handicaps & quotas only (maintenance)</option></select>
        <button id="impPreview">Preview</button>
        <button id="impApply" class="primary" disabled>Apply import</button>
        <span class="muted small">Template:</span>${fmtButtons(`/api/organizations/${S.org}/roster/template`, "roster-template").replace(/<button/g, '<button class="small"')}
      </div>
      <div id="impResult"></div>
    </div>
    <div class="card"><h3 style="margin-top:0">Add a player</h3><div class="row">
      <input id="mFirst" placeholder="First name"><input id="mLast" placeholder="Last name"><input id="mEmail" type="email" placeholder="Email">
      <input id="mPhone" placeholder="Phone" size="10"><input id="mGhin" placeholder="GHIN #" size="9"><input id="mHi" placeholder="Index" size="5">
      <button class="primary" id="mAdd">Add player</button></div>
      <p class="muted small">If the email already has a GolfLeagueIQ account, that golfer joins this league with their existing profile.
        A player added with an email gets an invitation email with a link to sign in.</p>
      ${members.some((m) => m.email && !m.signed_up) ? `<div class="row"><button id="inviteAll">Email invitations to everyone not signed in yet (${members.filter((m) => m.email && !m.signed_up).length})</button>
        <span class="muted small">Use this after uploading a roster. Up to 100 emails an hour.</span></div>` : ""}</div>
    <div class="card" id="emailCard"><h3 style="margin-top:0">Email players</h3>
      <div class="row"><input id="emSubject" placeholder="Subject" style="flex:1"></div>
      <textarea id="emBody" rows="4" style="width:100%;margin:.5rem 0" placeholder="Message"></textarea>
      <div class="row"><button class="primary" id="emSend">Send to selected (<span id="emCount">0</span>)</button>
        <button id="emAll">Send to all active players</button>
        <span class="muted small">Sent by BCC so players never see each other's addresses.</span></div>
      <div id="emResult"></div></div>` : ""}
    <div class="card scroll"><table>
      <tr>${admin ? '<th><input type="checkbox" id="selAll" title="Select all"></th>' : ""}<th>Golfer</th>
        ${admin ? "<th>Email</th><th class=\"hide-sm\">Phone</th>" : ""}<th>GHIN</th><th class="num">Index</th>
        <th class="num">League Hcp</th><th class="num">Quota</th><th>Division</th><th>Tees</th><th class="hide-sm">Roles</th><th>Status</th>${admin ? "<th></th>" : ""}</tr>
      ${members.map((m) => `<tr>${admin ? `<td><input type="checkbox" class="sel" value="${m.golfer_id}"></td>` : ""}
        <td>${esc(m.last_name)}, ${esc(m.first_name)}${m.email && !admin ? ` <span class="muted small">${esc(m.email)}</span>` : ""}</td>
        ${admin ? `<td><input data-f="email" data-g="${m.golfer_id}" type="email" value="${esc(m.email || "")}" size="22" placeholder="add email"></td>
          <td class="hide-sm"><input data-f="phone" data-g="${m.golfer_id}" value="${esc(m.phone || "")}" size="10"></td>` : ""}
        <td>${admin ? `<input data-f="ghin_number" data-g="${m.golfer_id}" value="${esc(m.ghin_number || "")}" size="8">` : esc(m.ghin_number || "")}</td>
        <td class="num">${admin ? `<input data-f="handicap_index" data-g="${m.golfer_id}" value="${fmtHi(m.handicap_index)}" size="4">` : fmtHi(m.handicap_index)}</td>
        <td class="num">${admin ? `<input data-f="league_handicap" data-g="${m.golfer_id}" value="${fmtHi(m.league_handicap)}" size="4">` : fmtHi(m.league_handicap)}</td>
        <td class="num">${admin ? `<input data-f="points_quota" data-g="${m.golfer_id}" value="${m.points_quota ?? ""}" size="3">` : m.points_quota ?? ""}</td>
        <td>${admin ? `<input data-f="division" data-g="${m.golfer_id}" value="${esc(m.division || "")}" size="9">` : esc(m.division || "")}</td>
        <td>${admin ? teeBox(m) : esc(m.tee_name || "")}</td>
        <td class="hide-sm small">${esc(m.roles.join(", "))}</td><td>${esc(m.status)}</td>
        ${admin ? `<td class="row" style="flex-wrap:nowrap">${m.email && !m.signed_up ? `<button class="small" data-invite="${m.golfer_id}" title="Email a sign-in link">Invite</button>` : ""}<button class="small" data-del="${m.golfer_id}" data-name="${esc(m.first_name + " " + m.last_name)}" title="Remove from league">Remove</button></td>` : ""}</tr>`).join("")}
    </table></div>`;
  if (!admin) return;
  const doImport = async (dry) => {
    const file = $("#impFile").files[0];
    if (!file) return toast("Choose a file first", true);
    const fd = new FormData(); fd.append("file", file);
    const hcp = $("#impMode").value === "hcp";
    try {
      const r = await api(`/api/organizations/${S.org}/roster/import?dry_run=${dry}&handicaps_only=${hcp}`, { method: "POST", body: fd });
      const s = r.summary;
      $("#impResult").innerHTML = `<p><b>${dry ? "Preview" : "Imported"}:</b> ${r.rows} rows · ${s.create} new · ${s.add_membership} joined from other leagues ·
        ${s.update} updated · ${s.error} errors · ${s.not_found} not found</p>
        ${r.capacity_error ? `<p class="neg">${esc(r.capacity_error)}</p>` : ""}
        <div class="scroll"><table><tr><th>Line</th><th>Name</th><th>GHIN</th><th class="num">Index</th><th>Action</th><th>Notes</th></tr>
        ${r.results.map((x) => `<tr><td>${x.line}</td><td>${esc(x.name)}</td><td>${esc(x.ghin_number || "")}</td><td class="num">${fmtHi(x.handicap_index)}</td>
          <td>${esc(x.action)}</td><td class="${x.errors.length ? "neg" : "muted"} small">${esc(x.errors.join("; ") || x.changes.join(", "))}</td></tr>`).join("")}</table></div>`;
      $("#impApply").disabled = !dry || s.error === r.rows || !!r.capacity_error;
      if (!dry) { toast("Import applied"); setTimeout(() => go("roster"), 1200); }
    } catch (e) { toast(e.message, true); }
  };
  $("#impPreview").onclick = () => doImport(true);
  $("#impApply").onclick = () => doImport(false);
  $("#mAdd").onclick = async () => {
    try {
      const r = await api(`/api/organizations/${S.org}/members`, { method: "POST", json: {
        first_name: $("#mFirst").value, last_name: $("#mLast").value, email: $("#mEmail").value || null, phone: $("#mPhone").value || null,
        ghin_number: $("#mGhin").value || null, handicap_index: $("#mHi").value ? parseHi($("#mHi").value) : null } });
      toast(`Player added. ${inviteNote(r.invitation)}`, r.invitation && !r.invitation.sent); go("roster");
    } catch (e) { toast(e.message, true); }
  };
  // inline edits: contact details, GHIN, handicaps, quota, division, tees
  v.querySelectorAll("input[data-f], select[data-f]").forEach((inp) => inp.addEventListener("change", async () => {
    const f = inp.dataset.f, raw = inp.value.trim();
    let val = raw === "" ? null : raw;
    if (val !== null && (f === "handicap_index" || f === "league_handicap")) val = parseHi(val);
    if (val !== null && f === "points_quota") val = Number(val);
    try { await api(`/api/organizations/${S.org}/members/${inp.dataset.g}`, { method: "PATCH", json: { [f]: val } }); toast("Saved"); }
    catch (e) { toast(e.message, true); }
  }));
  v.querySelectorAll("[data-invite]").forEach((b) => (b.onclick = () => busy(b, async () => { if ((await invite(b.dataset.invite, S.org)).sent) b.textContent = "Sent"; })));
  if ($("#inviteAll")) $("#inviteAll").onclick = () => busy($("#inviteAll"), async () => {
    const todo = members.filter((m) => m.email && !m.signed_up);
    if (!confirm(`Email a sign-in link to ${plural(todo.length, "player")}?`)) return;
    let sent = 0;
    for (const m of todo) {
      const r = await api(`/api/organizations/${S.org}/members/${m.golfer_id}/invite`, { method: "POST" });
      if (r.sent) sent++;
      else if (/Too many emails|Can't reach/.test(r.reason || "")) { toast(`${sent} sent, then stopped: ${r.reason}`, true); return; }
    }
    toast(`Invitations emailed to ${plural(sent, "player")}.`);
  });
  v.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
    if (!confirm(`Remove ${b.dataset.name} from this league? Their past results are kept.`)) return;
    try { const r = await api(`/api/organizations/${S.org}/members/${b.dataset.del}`, { method: "DELETE" });
      toast(`Removed ${r.removed}`); go("roster"); } catch (e) { toast(e.message, true); }
  }));
  const selected = () => [...v.querySelectorAll(".sel:checked")].map((c) => Number(c.value));
  const count = () => ($("#emCount").textContent = selected().length);
  v.querySelectorAll(".sel").forEach((c) => (c.onchange = count));
  $("#selAll").onchange = (e) => { v.querySelectorAll(".sel").forEach((c) => (c.checked = e.target.checked)); count(); };
  const send = async (ids) => {
    const subject = $("#emSubject").value.trim(), body = $("#emBody").value.trim();
    if (!subject || !body) return toast("Enter a subject and message", true);
    if (ids && !ids.length) return toast("Select players first", true);
    try {
      const r = await api(`/api/organizations/${S.org}/email`, { method: "POST", json: { subject, body, golfer_ids: ids } });
      const mailto = `mailto:?bcc=${encodeURIComponent(r.addresses.join(","))}&subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
      $("#emResult").innerHTML = r.sent
        ? `<p class="pos">Emailed ${r.emailed} players.</p>`
        : `<p>${r.smtp_configured ? `<span class="neg">Email server error: ${esc(r.error)}</span>` : "Saved as an in-app notice. No email server is configured,"}
             so send it from your email app:</p>
           <div class="row"><a class="btn primary" href="${esc(mailto)}">Open in email app (BCC)</a>
             <button id="emCopy">Copy ${r.addresses.length} addresses</button></div>`;
      if (r.without_email.length) $("#emResult").innerHTML += `<p class="muted small">No email on file: ${esc(r.without_email.join(", "))}</p>`;
      const cp = $("#emCopy"); if (cp) cp.onclick = () => navigator.clipboard.writeText(r.addresses.join("; ")).then(() => toast("Copied"));
    } catch (e) { toast(e.message, true); }
  };
  $("#emSend").onclick = () => send(selected());
  $("#emAll").onclick = () => send(null);
}
const teeLabel = (t) => `${t.name}${t.gender === "F" ? " (women)" : ""} ${t.course_rating}/${t.slope}`;
const parseHi = (s) => (String(s).trim().startsWith("+") ? -parseFloat(s.slice(1)) : parseFloat(s));

/* One-of-several switch: options are [value, label] pairs */
const segmented = (name, options, chosen) => `<span class="seg" role="radiogroup">${options.map(([val, label]) =>
  `<label><input type="radio" name="${name}" value="${val}" ${val === chosen ? "checked" : ""}><span>${esc(label)}</span></label>`).join("")}</span>`;

/* ---------------- league day ---------------- */
const STEPS = ["registration_open", "locked", "live", "calculated", "approved", "closed"];
const STEP_LABEL = { registration_open: "Registration", locked: "Handicaps & divisions", live: "Live play",
  calculated: "Results", approved: "Approved", closed: "Closed" };

async function eventPicker(filter, get = api) {
  const evs = S.org ? await get(`/api/organizations/${S.org}/events`) : [];
  const list = filter ? evs.filter(filter) : evs;
  if (!list.find((e) => e.id === S.event)) {
    const upcoming = list.find((e) => !["closed", "cancelled"].includes(e.status));
    S.event = (upcoming || list[list.length - 1] || {}).id || null;
  }
  const html = `<select id="evSel">${list.map((e) => `<option value="${e.id}" ${e.id === S.event ? "selected" : ""}>
    ${esc(when(e.start_at))} · ${esc(e.name)} (${esc(e.status)})</option>`).join("")}</select>`;
  return { html, list };
}
function bindPicker(view) {
  const sel = $("#evSel");
  if (sel) sel.onchange = () => { S.group = null; S.event = Number(sel.value); localStorage.setItem("gliq_event", S.event); go(view); };
}

async function dayView(v) {
  if (!S.org) return (v.innerHTML = '<div class="card">Create or join a league first.</div>');
  const { html } = await eventPicker();
  const admin = isAdmin();
  let body = "";
  let ev = null;
  if (S.event) {
    ev = await api(`/api/events/${S.event}`);
    const idx = STEPS.indexOf(ev.status);
    const names = Object.fromEntries(ev.registrations.map((r) => [r.golfer_id, r.name]));
    const confirmed = ev.registrations.filter((r) => r.status === "confirmed");
    const s = ev.settings;
    const shotgun = ev.start_type === "shotgun";
    const holeEdit = admin && shotgun && ["locked", "live"].includes(ev.status);
    const startCell = (p) => holeEdit
      ? `<select data-hole="${p.group}" aria-label="Starting hole for group ${p.group}">${Array.from({ length: ev.holes }, (_, i) =>
          `<option value="${i + 1}" ${i + 1 === p.starting_hole ? "selected" : ""}>Hole ${i + 1}</option>`).join("")}</select>
          ${p.label !== String(p.starting_hole) ? `<span class="pill">${esc(p.label)}</span>` : ""}`
      : p.tee_time && !shotgun ? esc(new Date(p.tee_time).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })) : "Hole " + esc(p.label);
    body = `
      <div class="steps">${STEPS.map((st, i) => `<span class="${i < idx ? "done" : i === idx ? "now" : ""}">${i + 1}. ${STEP_LABEL[st]}</span>`).join("")}</div>
      <div class="card">
        <div class="row"><b>${esc(ev.name)}</b><span class="muted">${esc(ev.course.facility)} · ${esc(ev.course.name)} · ${esc(ev.tee.name)} tees
          (${ev.tee.course_rating}/${ev.tee.slope}) · ${esc(when(ev.start_at))}</span></div>
        <p class="small muted">Games: ${ev.competitions.map((c) => esc(c.type) + (c.is_money_game ? " ($)" : "")).join(", ")} ·
          Game ${money(s.game_fee_cents)} · Skins ${money(s.skins_fee_cents)} (${esc(s.skins?.minimum_qualifying || "birdie")} or better, ${esc(s.skins?.scoring_basis || "gross")}) ·
          Payout ${esc((s.game_payout?.places || []).join("/"))}${s.game_payout?.mode === "fixed" ? " $" : "%"} by ${esc(s.game_payout_basis)} · rules v${ev.rules_version}</p>
        ${admin ? `<div class="row">
          ${["registration_open", "scheduled"].includes(ev.status) ? `<button id="regAll">Register all active members</button>` : ""}
          ${["registration_open", "scheduled", "locked"].includes(ev.status) ? `<button class="primary" id="lockBtn">Lock handicaps, quotas & divisions</button>` : ""}
          ${["registration_open", "scheduled", "locked", "live"].includes(ev.status) ? `<label class="small row" style="gap:.3rem;flex-wrap:nowrap">Start
            <select id="startType" aria-label="How groups start"><option value="tee_times">Tee times</option>
            <option value="shotgun" ${shotgun ? "selected" : ""}>Shotgun</option></select></label>` : ""}
          ${ev.status === "locked" ? `<select id="pairMode"><option value="random">Random</option><option value="balanced">Balanced (A/B/C/D)</option>
            <option value="similar">Similar ability</option></select><button id="pairBtn">Generate pairings</button>
            ${s.dogfight?.method === "make_points" && ev.competitions.some((c) => c.type === "dogfight") ? "" : `<input id="flightN" type="number" min="1" max="8" value="4" size="2"><button id="flightBtn">Equal flights</button>`}
            <button class="primary" id="startBtn" ${ev.pairings.length ? "" : "disabled"}>Start live play</button>` : ""}
          ${["live", "calculated"].includes(ev.status) ? `<button class="primary" id="calcBtn">Calculate results & payouts</button>` : ""}
          ${ev.status === "calculated" ? `<button class="primary" id="approveBtn">Approve final results</button>` : ""}
          ${ev.status === "approved" ? `<button class="primary" id="closeBtn">Close playing date</button>` : ""}
        </div>` : ""}
        ${admin && shotgun && ev.start_holes?.length && !ev.pairings.length ? `<p class="small muted">Starting holes from the schedule:
          ${ev.start_holes.map((h, i) => `group ${i + 1} on hole ${h}`).join(", ")}. Generate pairings uses them.</p>` : ""}
        ${!admin && ["registration_open", "scheduled"].includes(ev.status) ? `<button class="primary" id="regMe">Register me</button>` : ""}
        <div id="calcOut"></div>
      </div>
      ${admin && ev.pairings.length && ["locked", "live", "calculated"].includes(ev.status) ? `<h3>Phone scoring</h3><div class="card">
        <p style="margin-top:0">Each group scans its own QR code to enter scores after every hole. Players don't need an account.</p>
        <button class="primary" id="qrBtn">Show QR codes</button><div id="qrOut"></div></div>` : ""}
      ${admin && ev.status === "approved" ? fixScoresCard(ev) : ""}
      ${ev.pairings.length ? `<h3>Pairings & ${shotgun ? "starting holes" : "tee times"}</h3><div class="card scroll">
        ${holeEdit ? `<p class="small muted" style="margin-top:0">Shotgun start at ${esc(when(ev.start_at))}: choose each group's starting hole.
          Groups on the same hole become A and B. Live Scoring opens each group on its hole.</p>` : ""}
        <table><tr><th>Group</th><th>${shotgun ? "Starting hole" : "Start"}</th><th>Players</th></tr>
        ${ev.pairings.map((p) => `<tr><td>${p.group}</td><td class="nm">${startCell(p)}</td>
          <td>${p.golfer_ids.map((g) => esc(names[g] || g)).join(", ")}</td></tr>`).join("")}</table></div>` : ""}
      ${admin && ["registration_open", "scheduled", "locked"].includes(ev.status) && confirmed.length ? assignCard(ev, confirmed) : ""}
      <h3>Field <span class="pill">${confirmed.length} confirmed</span></h3>
      <div class="card scroll"><table><tr><th>Golfer</th><th>Status</th><th>Tees</th><th class="num">Index</th><th class="num">Course</th><th class="num">Playing</th><th class="num">Quota</th><th>Division</th><th>Game</th><th>Skins</th></tr>
        ${ev.registrations.map((r) => `<tr><td>${esc(r.name)}</td><td>${esc(r.status)}</td><td>${esc(r.tee || "")}</td><td class="num">${fmtHi(r.handicap_index)}</td>
          <td class="num">${r.course_handicap ?? ""}</td><td class="num">${r.playing_handicap ?? ""}</td><td class="num">${r.quota ?? ""}</td>
          <td>${esc(r.division || "")}</td><td>${r.in_game ? "✓" : ""}</td><td>${r.in_skins ? "✓" : ""}</td></tr>`).join("")}</table></div>`;
  }
  v.innerHTML = `<h2>League day</h2><div class="row" style="margin-bottom:1rem">${html}
    ${admin ? '<button id="newEvBtn">+ New playing date</button>' : ""}${ev ? reportsMenu(ev) : ""}</div><div id="newEv"></div>${body || '<div class="card">No events yet.</div>'}`;
  bindPicker("day");
  if (admin) $("#newEvBtn").onclick = () => newEventForm($("#newEv"));
  if (!ev) return;
  bindAssign(v, ev);
  bindFixScores(v, ev);
  const act = (id, fn) => { const b = $("#" + id); if (b) b.onclick = async () => { b.disabled = true; try { await fn(); } catch (e) { toast(e.message, true); b.disabled = false; } }; };
  act("regAll", async () => {
    const members = await api(`/api/organizations/${S.org}/members`);
    const ids = members.filter((m) => m.status !== "inactive").map((m) => m.golfer_id);
    await api(`/api/events/${ev.id}/registrations`, { method: "POST", json: { golfer_ids: ids } }); toast(`Registered ${ids.length}`); go("day");
  });
  act("regMe", async () => { await api(`/api/events/${ev.id}/registrations`, { method: "POST", json: {} }); toast("You're registered"); go("day"); });
  act("lockBtn", async () => { const r = await api(`/api/events/${ev.id}/lock`, { method: "POST" }); toast(`Locked ${r.locked} golfers`); go("day"); });
  act("pairBtn", async () => { await api(`/api/events/${ev.id}/pairings`, { method: "POST", json: { mode: $("#pairMode").value } }); go("day"); });
  act("flightBtn", async () => { await api(`/api/events/${ev.id}/flights`, { method: "POST", json: { count: Number($("#flightN").value) } }); go("day"); });
  act("startBtn", async () => { await api(`/api/events/${ev.id}/start`, { method: "POST" }); toast("Live scoring is on"); go("day"); });
  act("approveBtn", async () => { await api(`/api/events/${ev.id}/approve`, { method: "POST" }); go("day"); });
  act("closeBtn", async () => { const r = await api(`/api/events/${ev.id}/close`, { method: "POST" }); toast(`Closed · ${r.quota_changes.length} quota changes`); go("day"); });
  if ($("#qrBtn")) $("#qrBtn").onclick = (e) => busy(e.currentTarget, () => showCodes(ev, false));
  if ($("#startType")) $("#startType").onchange = async (e) => {
    e.target.disabled = true;
    try {
      await api(`/api/events/${ev.id}/start-type`, { method: "PUT", json: { start_type: e.target.value } });
      toast(e.target.value === "shotgun" ? "Shotgun start: choose each group's starting hole" : "Tee times: every group starts on hole 1");
    } catch (err) { toast(err.message, true); }
    go("day");
  };
  v.querySelectorAll("[data-hole]").forEach((sel) => (sel.onchange = async () => {
    sel.disabled = true;
    try {
      await api(`/api/events/${ev.id}/pairings/${sel.dataset.hole}/start`, { method: "PUT", json: { hole: Number(sel.value) } });
      toast(`Group ${sel.dataset.hole} starts on hole ${sel.value}`);
    } catch (err) { toast(err.message, true); }
    go("day");
  }));
  act("calcBtn", async () => {
    const r = await api(`/api/events/${ev.id}/calculate`, { method: "POST" });
    const rec = r.reconciliation;
    const names = Object.fromEntries(ev.registrations.map((x) => [x.golfer_id, x.name]));
    const awards = (a) => Object.entries(a).map(([g, c]) => `${esc(names[g] || g)} ${money(c)}`).join(" · ") || "—";
    $("#calcOut").innerHTML = `<h3>Payout report (pending approval)</h3>
      ${r.incomplete_rounds.length ? `<p class="neg">Incomplete scorecards: ${esc(r.incomplete_rounds.join(", "))}</p>` : ""}
      ${r.payouts.game.map((g) => `<p><b>Game ${esc(g.division || "field")}</b> (${g.entrants} × fee = ${money(g.pool_cents)}): ${awards(g.awards)}</p>`).join("")}
      ${r.payouts.skins.map((g) => `<p><b>Skins ${esc(g.field)}</b> ${g.skins} skins × ${money(g.value_per_skin_cents)}: ${awards(g.awards)}</p>`).join("")}
      <p>Collected ${money(rec.collected_cents)} = paid ${money(rec.paid_cents)} + deductions ${money(rec.deductions_cents)} + unawarded ${money(rec.unawarded_cents)}
        ${rec.balanced ? '<span class="pill">Reconciled to the cent</span>' : '<span class="neg">NOT BALANCED</span>'}</p>
      <p class="muted small">GolfLeagueIQ records money only; it is settled outside the app.</p>
      <button class="primary" onclick="go('day')">Continue</button>`;
  });
}

/* League Day: reports in a pop-out menu */
const REPORT_KINDS = ["registrations", "pairings", "results", "skins", "payouts"];
function reportsMenu(ev) {
  return `<div class="popout"><button data-popout="repMenu" aria-expanded="false" aria-controls="repMenu">Reports ▾</button>
    <div class="popout-menu" id="repMenu" hidden>${REPORT_KINDS.map((k) => `<div class="popout-row"><span>${k[0].toUpperCase() + k.slice(1)}</span>
      <div class="row">${fmtButtons(`/api/events/${ev.id}/reports/${k}`, `${ev.name}-${k}`).replace(/<button/g, '<button class="small"')}</div></div>`).join("")}</div></div>`;
}
function closePopouts(except) {
  document.querySelectorAll(".popout-menu:not([hidden])").forEach((m) => { if (m !== except) {
    m.hidden = true; $(`[data-popout="${m.id}"]`)?.setAttribute("aria-expanded", "false"); } });
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-popout]");
  const menu = b ? $("#" + b.dataset.popout) : null;
  if (!menu) { if (!e.target.closest(".popout-menu")) closePopouts(); return; }
  closePopouts(menu);
  menu.hidden = !menu.hidden;
  b.setAttribute("aria-expanded", String(!menu.hidden));
});
document.addEventListener("keydown", (e) => {
  const open = e.key === "Escape" && $(".popout-menu:not([hidden])");
  if (open) { closePopouts(); $(`[data-popout="${open.id}"]`)?.focus(); }
});

/* League Day: the administrator puts individuals, twosomes and threesomes into groups before play starts */
const GROUP_SIZE = ["", "Individual", "Twosome", "Threesome", "Foursome"];
function assignCard(ev, confirmed) {
  const paired = ev.pairings.length > 0;
  let groups;
  if (paired) {
    groups = ev.pairings.map((p) => ({ to: String(p.group), title: `Group ${p.group}`, ids: p.golfer_ids }));
  } else {
    const by = {};
    confirmed.forEach((r) => { if (r.play_with) (by[r.play_with] ||= []).push(r.golfer_id); });
    groups = Object.entries(by).map(([to, ids], i) => ({ to, title: `Group ${i + 1}`, ids }));
  }
  const reg = Object.fromEntries(confirmed.map((r) => [r.golfer_id, r]));
  const placed = new Set(groups.flatMap((g) => g.ids));
  const alone = confirmed.filter((r) => !placed.has(r.golfer_id));
  const player = (id) => `<label><input type="checkbox" data-move="${id}"> ${esc(reg[id]?.name || id)}</label>`;
  return `<h3>Assign players to groups</h3><div class="card" id="assignCard">
    <p class="small muted" style="margin-top:0">Tick individuals, or a whole twosome or threesome, and move them into a group of up to 4.
      ${paired ? "This changes the pairings above. Generating pairings again redraws every group." : "Generate pairings keeps these groups together and fills their open places."}</p>
    <div class="row assign-bar"><b id="asCount">Nobody ticked</b><label class="small row">Move to <select id="asTo">
        <option value="">Choose a group…</option>${groups.map((g) => `<option value="${esc(g.to)}" data-ids="${g.ids.join(",")}">${g.title} (${g.ids.length} of 4)</option>`).join("")}
        <option value="new">New group</option>${paired ? "" : '<option value="none">No group (individual)</option>'}</select></label>
      <button class="primary small" id="asMove" disabled>Move</button></div>
    <div class="field-groups">${groups.map((g) => `<div class="field-group assign"><label class="assign-all"><input type="checkbox" data-all> <b>${g.title}</b>
        <span class="muted small">${GROUP_SIZE[g.ids.length] || `${g.ids.length} players`}</span></label>${g.ids.map(player).join("")}</div>`).join("")}</div>
    ${alone.length ? `<h3>${paired ? "Not in a group yet" : "Individuals"} <span class="pill">${alone.length}</span></h3>
      <div class="assign field-pick">${alone.map((r) => player(r.golfer_id)).join("")}</div>` : ""}</div>`;
}
function bindAssign(v, ev) {
  const card = $("#assignCard");
  if (!card) return;
  const boxes = [...card.querySelectorAll("[data-move]")];
  const ticked = () => boxes.filter((b) => b.checked).map((b) => Number(b.dataset.move));
  const update = () => {
    const ids = ticked();
    $("#asCount").textContent = ids.length ? `${plural(ids.length, "player")} ticked` : "Nobody ticked";
    $("#asTo").querySelectorAll("option").forEach((o) => {  // only groups with room for everyone ticked
      if (o.dataset.ids) o.disabled = new Set([...o.dataset.ids.split(",").map(Number), ...ids]).size > 4;
      if (o.value === "new") o.disabled = ids.length > 4 || (!ev.pairings.length && ids.length === 1);
    });
    if ($("#asTo").selectedOptions[0]?.disabled) $("#asTo").value = "";
    $("#asMove").disabled = !ids.length || ids.length > 4 || !$("#asTo").value;
    card.querySelectorAll("[data-all]").forEach((a) => {
      const own = [...a.closest(".field-group").querySelectorAll("[data-move]")];
      a.checked = own.every((b) => b.checked); a.indeterminate = !a.checked && own.some((b) => b.checked);
    });
  };
  boxes.forEach((b) => (b.onchange = update));
  $("#asTo").onchange = update;
  card.querySelectorAll("[data-all]").forEach((a) => (a.onchange = () => {
    const on = a.checked; a.closest(".field-group").querySelectorAll("[data-move]").forEach((b) => (b.checked = on)); update(); }));
  $("#asMove").onclick = (e) => busy(e.currentTarget, async () => {
    const ids = ticked(), where = $("#asTo").selectedOptions[0].text.replace(/ \(.*/, "");
    await api(`/api/events/${ev.id}/assign-group`, { method: "PUT", json: { golfer_ids: ids, to: $("#asTo").value } });
    toast(`${plural(ids.length, "player")} moved to ${where.toLowerCase()}`);
    const y = window.scrollY;
    await dayView(v);
    window.scrollTo(0, y);
  });
  update();
}

/* League Day: a switch to correct one group's scores after approval. Payouts are worked out again. */
function fixScoresCard(ev) {
  return `<div class="card" id="fixCard"><label class="switch"><input type="checkbox" role="switch" id="fixOn" ${S.fixScores === ev.id ? "checked" : ""}>
      <span>Change approved scores</span></label>
    <p class="small muted">Correct a group's scores before you close the date. Results, skins and payouts are worked out again and stay approved.
      Once the date is closed, scores are final.</p><div id="fixBox"></div><div id="fixDone"></div></div>`;
}
function bindFixScores(v, ev) {
  const sw = $("#fixOn");
  if (!sw) return;
  let group = ev.pairings[0]?.group, unsaved = () => false;
  const leave = () => !unsaved() || confirm("Scores you changed are not saved. Leave without saving?");
  const show = async () => {
    S.fixScores = sw.checked ? ev.id : null;
    if (!sw.checked) { unsaved = () => false; return ($("#fixBox").innerHTML = ""); }
    if (!group) return ($("#fixBox").innerHTML = '<p class="muted">This date has no groups.</p>');
    const data = await api(`/api/events/${ev.id}/my-group?group=${group}`);
    if (!$("#fixBox")) return;
    const holes = data.cards[0].holes;
    $("#fixBox").innerHTML = `<div class="row" style="margin:.75rem 0"><label class="small row">Group <select id="fixGroup">${ev.pairings.map((p) =>
        `<option value="${p.group}" ${p.group === group ? "selected" : ""}>Group ${p.group}</option>`).join("")}</select></label></div>
      <div class="scroll"><table class="holes fix"><tr><th>Hole</th>${holes.map((h) => `<th class="num">${h.hole}</th>`).join("")}<th class="num">Total</th></tr>
        <tr class="muted small"><td>Par</td>${holes.map((h) => `<td>${h.par}</td>`).join("")}<td>${holes.reduce((t, h) => t + h.par, 0)}</td></tr>
        ${data.cards.map((c) => `<tr data-row="${c.golfer_id}"><td class="nm">${esc(c.name)}</td>${c.holes.map((h) => `<td><input type="number" inputmode="numeric" min="1"
          max="${h.par + 10}" value="${h.gross ?? ""}" data-was="${h.gross ?? ""}" data-g="${c.golfer_id}" data-h="${h.hole}" aria-label="${esc(c.name)}, hole ${h.hole}"></td>`).join("")}
          <td><b data-total></b></td></tr>`).join("")}</table></div>
      <div class="row" style="margin-top:.75rem"><button class="primary" id="fixSave" disabled>Save changed scores</button><button id="fixUndo" disabled>Undo changes</button>
        <span class="muted small" id="fixNote"></span></div>`;
    const inputs = [...$("#fixBox").querySelectorAll("input[data-g]")];
    const changed = () => inputs.filter((i) => i.value !== i.dataset.was);
    const valid = (i) => i.value !== "" && Number.isInteger(Number(i.value)) && Number(i.value) >= 1 && Number(i.value) <= Number(i.max);
    unsaved = () => changed().length > 0;
    const update = () => {
      const c = changed(), bad = c.filter((i) => !valid(i));
      inputs.forEach((i) => { i.classList.toggle("changed", c.includes(i)); i.classList.toggle("bad", bad.includes(i)); });
      $("#fixBox").querySelectorAll("[data-row]").forEach((r) => ($("[data-total]", r).textContent = [...r.querySelectorAll("input")].reduce((t, i) => t + Number(i.value), 0)));
      $("#fixSave").disabled = !c.length || bad.length > 0; $("#fixUndo").disabled = !c.length;
      $("#fixNote").textContent = bad.length ? "Enter a score from 1 to par + 10" : c.length ? `${plural(c.length, "score")} changed, not saved yet` : "";
    };
    inputs.forEach((i) => (i.oninput = update));
    $("#fixUndo").onclick = () => { inputs.forEach((i) => (i.value = i.dataset.was)); update(); };
    $("#fixGroup").onchange = (e) => { if (!leave()) return (e.target.value = group); group = Number(e.target.value); $("#fixDone").innerHTML = ""; show().catch((err) => toast(err.message, true)); };
    $("#fixSave").onclick = (e) => busy(e.currentTarget, async () => {
      const r = await api(`/api/events/${ev.id}/approved-scores`, { method: "PUT", json: {
        scores: changed().map((i) => ({ golfer_id: Number(i.dataset.g), hole: Number(i.dataset.h), gross: Number(i.value) })) } });
      toast(`${plural(r.changes.length, "score")} saved`);
      $("#fixDone").innerHTML = `<div class="notice" style="margin-top:.75rem"><b>Saved.</b> ${r.changes.map((c) => `${esc(c.name)}, hole ${c.hole}: ${c.old ?? "—"} → ${c.new}`).join(" · ")}
        <br>${r.payout_changes.length ? `<b>Payouts changed:</b> ${r.payout_changes.map((p) => `${esc(p.name)} ${money(p.old_cents)} → ${money(p.new_cents)}`).join(" · ")}` : "Payouts are the same."}</div>`;
      await show();
    });
    update();
  };
  sw.onchange = () => { if (!sw.checked && !leave()) return (sw.checked = true); $("#fixDone").innerHTML = ""; show().catch((e) => toast(e.message, true)); };
  if (sw.checked) show().catch((e) => toast(e.message, true));
}

async function showCodes(ev, renew) {
  const r = await api(`/api/events/${ev.id}/scoring-links`, { method: "POST", json: { renew } });
  const start = (g) => (r.start_type !== "shotgun" && g.tee_time ? new Date(g.tee_time).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : `Hole ${g.label}`);
  $("#qrOut").innerHTML = `${r.address ? "" : `<div class="notice" style="margin-top:.75rem"><b>Phones can't reach this computer yet.</b> Stop the server (Ctrl+C) and start it with
      <code>.\\.venv\\Scripts\\python.exe main.py --phones</code>, then press Show QR codes again. Phones must be on the same Wi-Fi as this computer.</div>`}
    <div class="codes">${r.groups.map((g) => `<div class="code"><b>Group ${g.group}</b> · ${esc(start(g))}
      ${g.qr ? `<svg viewBox="0 0 ${g.qr.size} ${g.qr.size}" role="img" aria-label="QR code for group ${g.group}" shape-rendering="crispEdges"><path fill="#fff" d="M0 0h${g.qr.size}v${g.qr.size}H0z"/><path d="${g.qr.path}"/></svg>` : ""}
      <div class="small">${g.players.map(esc).join("<br>")}</div>
      <div class="row noprint">${g.url ? `<button class="small" data-copy="${esc(g.url)}">Copy link</button>` : ""}<a class="btn small" href="${esc(g.path)}" target="_blank">Try it here</a></div></div>`).join("")}</div>
    <div class="row noprint">${r.address ? '<button id="qrPrint">Print codes</button>' : ""}<button id="qrNew">Make new codes</button>
      <span class="muted small">Anyone with a group's code can enter that group's scores, so give each group only its own.</span></div>`;
  $("#qrOut").querySelectorAll("[data-copy]").forEach((b) => (b.onclick = () => navigator.clipboard.writeText(b.dataset.copy).then(() => toast("Link copied"), () => prompt("Copy this link", b.dataset.copy))));
  if ($("#qrPrint")) $("#qrPrint").onclick = () => { document.body.classList.add("print-codes"); window.print(); document.body.classList.remove("print-codes"); };
  $("#qrNew").onclick = (e) => { if (confirm("Make new codes? The current codes and links will stop working.")) busy(e.currentTarget, () => showCodes(ev, true)); };
}

async function newEventForm(el) {
  const courses = await api("/api/courses");
  if (!courses.length) return (el.innerHTML = '<div class="card">Add a course on the Courses tab first.</div>');
  el.innerHTML = `<div class="card"><div class="row">
    <input id="neName" placeholder="Name" value="League Day">
    <select id="neCourse">${courses.map((c) => `<option value="${c.id}">${esc(c.facility)} · ${esc(c.name)}</option>`).join("")}</select>
    <select id="neTee"></select>
    <input id="neStart" type="datetime-local">
    <select id="neType"><option value="tee_times">Tee times</option><option value="shotgun">Shotgun</option></select>
    <select id="neGame"><option value="dogfight">Dogfight</option><option value="net_stroke">Net stroke play</option>
      <option value="gross_stroke">Gross stroke play</option><option value="stableford">Stableford</option></select>
    <button class="primary" id="neSave">Create</button></div></div>`;
  const fillTees = () => { const c = courses.find((x) => x.id === Number($("#neCourse").value));
    $("#neTee").innerHTML = c.tees.map((t) => `<option value="${t.id}">${esc(teeLabel(t))}</option>`).join(""); };
  $("#neCourse").onchange = fillTees; fillTees();
  $("#neSave").onclick = async () => {
    try {
      const ev = await api(`/api/organizations/${S.org}/events`, { method: "POST", json: {
        name: $("#neName").value, course_id: Number($("#neCourse").value), tee_id: Number($("#neTee").value),
        start_at: $("#neStart").value, start_type: $("#neType").value,
        competitions: [{ competition_type: $("#neGame").value, is_money_game: true }, { competition_type: "net_stroke", by_division: false }] } });
      S.event = ev.id; localStorage.setItem("gliq_event", ev.id); go("day");
    } catch (e) { toast(e.message, true); }
  };
}

/* ---------------- live scoring (offline-capable) ---------------- */
const QKEY = "gliq_score_queue";
const queue = () => JSON.parse(localStorage.getItem(QKEY) || "[]");
const saveQueue = (q) => { localStorage.setItem(QKEY, JSON.stringify(q)); updateSyncBadge(); };
/* Scores belong to the person who entered them, even if someone else signs in on this device. */
const myQueue = () => queue().filter((x) => !x.user || x.user === S.user);
function enqueue(entry) {
  saveQueue([...queue().filter((x) => !(x.user === entry.user && x.event === entry.event && x.golfer_id === entry.golfer_id && x.hole === entry.hole)), entry]);
}
function updateSyncBadge() { const n = myQueue().length; const b = $("#syncBadge"); b.hidden = !n; b.textContent = `${n} waiting to send`; }

let syncing = Promise.resolve();
/* One send at a time. Resolves true when every score of this user has reached the server. */
function syncScores(force = false) { return (syncing = syncing.then(() => sendQueue(force))); }
async function sendQueue(force) {
  const mine = myQueue();
  if (!mine.length) { S.syncError = null; return true; }
  if (!force && offlineNow()) return false;
  let ok = true;
  for (const eid of new Set(mine.map((x) => x.event))) {
    const batch = mine.filter((x) => x.event === eid);
    try {
      await api(PLAY ? "/api/play/scores" : `/api/events/${eid}/scores`, { method: "PUT", timeout: 20000, json: { scores: batch.map(({ event, user, ...rest }) => rest) } });
      const sent = new Set(batch.map((x) => x.client_mutation_id));  // keep anything entered while this was sending
      saveQueue(queue().filter((x) => !sent.has(x.client_mutation_id)));
    } catch (e) {
      ok = false;
      if (e.offline) break;
      if (S.syncError !== e.message) toast(`Scores not accepted: ${e.message}`, true);
      S.syncError = e.message;
    }
  }
  if (ok) S.syncError = null;
  return ok;
}
/* Send what is waiting, then show the server's numbers unless the scorer is in the middle of a hole. */
async function catchUp() {
  if (!S.user || !myQueue().length) return;
  if (await syncScores(true) && S.view === "score" && !S.dirty) await scoreView($("#view"), true);
}
window.addEventListener("online", () => { S.retryAt = 0; catchUp().catch(() => {}); });
setInterval(() => navigator.onLine && catchUp().catch(() => {}), 20000);
$("#syncBadge").onclick = async () => {
  await catchUp();
  const left = myQueue().length;
  if (!left) return toast("All scores sent");
  if (!S.syncError) return toast(`${left} scores are safe on this device and will be sent when you have a connection.`);
  if (confirm(`The server did not accept ${left} scores:\n${S.syncError}\n\nPress OK to delete them from this device, or Cancel to keep them.`)) {
    saveQueue(queue().filter((x) => x.user && x.user !== S.user)); S.syncError = null;
    if (S.view === "score") go("score");
  }
};

/* Same arithmetic as the server (strokes come from the server), so totals stay right without reception. */
function recalculate(card, scoring) {
  if (!scoring) return;
  const p = scoring.points;
  const make = scoring.method === "make_points";  // 108 minus the score, plus birdie and eagle bonuses
  const points = (d) => make ? 2 - d + (d <= -2 ? scoring.eagle_bonus : d === -1 ? scoring.birdie_bonus : 0) : (d <= -3 ? p.albatross : { "-2": p.eagle, "-1": p.birdie, 0: p.par, 1: p.bogey, 2: p.double_bogey }[d] ?? p.triple_bogey_or_worse);
  card.holes.filter((h) => h.gross != null).forEach((h) => {
    h.net = h.gross - h.strokes;
    h.points = points((scoring.scoring_basis === "net" ? h.net : h.gross) - h.par);
  });
  card.total_points = card.holes.reduce((t, h) => t + (h.points ?? 0), 0);
  if (make && card.holes.every((h) => h.gross != null)) card.total_points += card.holes.reduce((t, h) => t + 4 - h.par, 0);
}

/* Running totals for a scorecard. Net and points come from the server, so they lag behind unsynced holes. */
function cardTotals(card) {
  const sum = (holes, k) => holes.reduce((t, h) => t + (h[k] ?? 0), 0);
  const played = card.holes.filter((h) => h.gross != null);
  return {
    thru: played.length, complete: played.length === card.holes.length,
    out: sum(card.holes.slice(0, 9), "gross"), in: sum(card.holes.slice(9), "gross"),
    gross: sum(played, "gross"), toPar: sum(played, "gross") - sum(played, "par"),
    net: played.every((h) => h.net != null) ? sum(played, "net") : null,
  };
}
const toParText = (n) => (n > 0 ? `+${n}` : n < 0 ? String(n) : "E");

function totalsTable(cards) {
  const back9 = cards[0].holes.length > 9;
  const totals = cards.map(cardTotals);
  const done = totals.every((t) => t.complete);
  return `<div class="card scroll" id="totals"><h3 style="margin-top:0">Totals ${done ? '<span class="pill">Round complete</span>' : ""}</h3>
    <table><tr><th>Golfer</th><th class="num hide-sm">Thru</th>${back9 ? '<th class="num">Out</th><th class="num">In</th>' : ""}<th class="num">Gross</th>
      <th class="num hide-sm">To par</th><th class="num">Net</th><th class="num">Points</th><th class="num">Vs quota</th></tr>
    ${cards.map((c, i) => { const t = totals[i]; const none = !t.thru;
      return `<tr><td>${esc(c.name)}</td><td class="num hide-sm">${t.complete ? "F" : t.thru}</td>
        ${back9 ? `<td class="num">${t.out || "—"}</td><td class="num">${t.in || "—"}</td>` : ""}
        <td class="num"><b>${none ? "—" : t.gross}</b></td><td class="num hide-sm">${none ? "—" : toParText(t.toPar)}</td>
        <td class="num">${none || t.net == null ? "—" : t.net}</td><td class="num">${c.total_points}</td>
        <td class="num">${c.quota == null ? "—" : signed(c.total_points - c.quota)}</td></tr>`; }).join("")}</table></div>`;
}

async function scoreView(v, background = false) {
  const draw = ++S.scoreDraw;
  const html = PLAY ? "" : (await eventPicker((e) => ["live", "calculated"].includes(e.status), cachedApi)).html;
  const base = PLAY ? "/api/play" : `/api/events/${S.event}/my-group`;
  let data = null, problem = "";
  if (PLAY || S.event) {
    if (!background) await syncScores();
    try { data = await cachedApi(base + (S.group ? `?group=${S.group}` : "")); }
    catch (e) { problem = e.offline ? "This group has not been opened on this device yet, so it needs a connection." : e.message; }
  }
  if (draw !== S.scoreDraw || S.view !== "score" || (background && S.dirty)) return;  // a newer page or an edit took over
  if (PLAY && data) S.event = data.event.id;
  if (!PLAY && !S.event) return (v.innerHTML = `<h2>Live scoring</h2><div class="card">No live events. Start live play on the League Day screen.</div>`);
  if (!data) {
    v.innerHTML = `<h2>Live scoring</h2><div class="row" style="margin-bottom:1rem">${html}</div><div class="card"><p>${esc(problem)}</p>
      ${S.group ? '<button id="myGrp">Back to the first group</button>' : ""}${PLAY ? '<button id="again">Try again</button>' : ""}</div>`;
    if ($("#again")) $("#again").onclick = () => { S.retryAt = 0; go("score"); };
    bindPicker("score");
    if ($("#myGrp")) $("#myGrp").onclick = () => { S.group = null; go("score"); };
    return;
  }
  if (PLAY && !data.cards.some((c) => c.golfer_id === S.scorer)) return chooseScorer(v, data);
  if (PLAY && !["live", "calculated"].includes(data.event.status)) return phoneClosed(v, data);
  // overlay scores that have not reached the server
  const pending = myQueue().filter((x) => x.event === S.event);
  pending.forEach((p) => { const c = data.cards.find((c) => c.golfer_id === p.golfer_id); if (c) c.holes[p.hole - 1].gross = p.gross; });
  data.cards.forEach((c) => recalculate(c, data.scoring));
  const drawn = JSON.stringify([data, S.hole, offlineNow(), pending.length]);
  if (background && drawn === S.drawn) return;  // nothing new: leave the screen alone
  S.drawn = drawn; S.dirty = false;
  const startKey = `${S.event}-${data.group}-${data.starting_hole}`;
  if (S.scoreStartFor !== startKey) {  // first open (or a new starting hole): the group's next unscored hole, from its starting hole
    const count = data.cards[0].holes.length, start = data.starting_hole || parseInt(data.label, 10) || 1;
    S.hole = Array.from({ length: count }, (_, i) => ((start - 1 + i) % count) + 1).find((x) => data.cards.some((c) => c.holes[x - 1].gross == null)) || start;
    S.scoreStartFor = startKey;
  }
  const groupSel = isAdmin() ? `<select id="grpSel">${(data.all_groups || []).map((g) =>
    `<option value="${g}" ${g === data.group ? "selected" : ""}>Group ${g}</option>`).join("")}</select>` : "";
  const n = data.cards[0].holes.length;
  const h = data.cards[0].holes[S.hole - 1];
  const first = data.starting_hole || 1;  // count holes from where the group started: a shotgun group on 10 plays 10 as its 1st
  const nth = ((S.hole - first + n) % n) + 1;
  const scorer = PLAY && data.cards.find((c) => c.golfer_id === S.scorer);
  // golfers may play different tees: one yardage in the header only if the whole group shares it
  const yards = [...new Set(data.cards.map((c) => c.holes[S.hole - 1].yardage))];
  const mixed = yards.length > 1;
  const canTee = !PLAY && isAdmin() && data.tees?.length > 1;
  const teeLine = (c) => canTee
    ? `<select class="small" data-tee="${c.golfer_id}" aria-label="Tees for ${esc(c.name)}">${data.tees.map((t) =>
        `<option value="${t.id}" ${t.id === c.tee_id ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select>`
    : `${esc(c.tee || "")} tees`;
  v.innerHTML = `${PLAY ? `<div class="row phone-head"><b>${esc(data.event.name)}</b><span class="muted small">${esc(data.event.course)}</span>
      <button class="small" id="notMe">Scorer: ${esc(scorer.name)}</button></div>` : `<div class="row" style="margin-bottom:.75rem">${html}${groupSel}</div>`}
    ${offlineNow() ? '<div class="notice" id="offlineNote"><b>No connection.</b> Keep scoring. Scores are saved on this device and sent when reception returns.</div>' : ""}
    <div class="hole-head"><button id="prevH" aria-label="Previous hole">‹</button>
      <div style="text-align:center"><div class="big">Hole ${h.hole}</div><div>Par ${h.par}${mixed ? "" : ` · ${yards[0] ?? "—"} yds`} · SI ${h.stroke_index}</div>
      <div class="small">Group ${data.group}${data.shotgun ? ` · Shotgun start: hole ${esc(data.label)}` : ""} · ${nth}/${n}</div></div>
      <button id="nextH" aria-label="Next hole">›</button></div>
    ${data.cards.map((c) => { const ch = c.holes[S.hole - 1]; const val = ch.gross ?? ch.par; const isPending = pending.some((p) => p.golfer_id === c.golfer_id && p.hole === ch.hole);
      return `<div class="player"><div><div class="name">${esc(c.name)}</div><div class="muted small">${teeLine(c)}${mixed && ch.yardage ? ` · ${ch.yardage} yds` : ""} · ${c.division ? `${esc(c.division)} · ` : ""}Hcp ${c.playing_handicap ?? 0} · Quota ${c.quota ?? "—"}</div></div>
      <div class="stepper"><button data-d="-1" data-g="${c.golfer_id}">−</button><span class="gross" id="g${c.golfer_id}" style="${ch.gross == null ? "opacity:.35" : ""}">${val}</span>
        <button data-d="1" data-g="${c.golfer_id}">+</button></div>
      <div class="calc"><span>Strokes <b>${ch.strokes}</b></span><span>Net <b>${ch.net ?? "—"}</b></span><span>Points <b>${ch.points ?? "—"}</b></span>
        <span>Total points <b>${c.total_points}</b> / ${c.quota ?? "—"}</span>${isPending ? '<span class="badge">waiting to send</span>' : ""}</div></div>`; }).join("")}
    <div class="row"><button class="primary" id="saveH" style="flex:1;padding:1rem;font-size:1.1rem">Save hole ${h.hole} & next</button></div>
    ${totalsTable(data.cards)}
    <p class="muted small">Enter gross scores only. Handicap strokes, net scores, Dogfight points and skins are calculated automatically.</p>`;
  bindPicker("score");
  if ($("#notMe")) $("#notMe").onclick = () => { S.scorer = null; go("score"); };
  if ($("#grpSel")) $("#grpSel").onchange = (e) => { S.group = Number(e.target.value); go("score"); };
  v.querySelectorAll("[data-tee]").forEach((sel) => (sel.onchange = async () => {
    if (S.dirty && !confirm("Scores on this hole that are not saved yet will be cleared. Change tees?")) return go("score");
    sel.disabled = true;
    try {
      const r = await api(`/api/events/${S.event}/registrations/${sel.dataset.tee}/tee`, { method: "PUT", json: { tee_id: Number(sel.value) } });
      toast(`${data.cards.find((c) => c.golfer_id === Number(sel.dataset.tee)).name}: ${r.tee} tees · handicap ${r.playing_handicap ?? 0}`);
    } catch (err) { toast(err.message, true); }
    S.drawn = null; S.dirty = false;
    go("score");  // strokes, net and points follow the new handicap
  }));
  const vals = {};
  data.cards.forEach((c) => { const ch = c.holes[S.hole - 1]; vals[c.golfer_id] = ch.gross ?? ch.par; });
  v.querySelectorAll(".stepper button").forEach((b) => (b.onclick = () => {
    const g = b.dataset.g; vals[g] = Math.min(h.par + 10, Math.max(1, vals[g] + Number(b.dataset.d))); S.dirty = true;
    const span = $("#g" + g); span.textContent = vals[g]; span.style.opacity = 1;
  }));
  const move = (d) => { S.hole = ((S.hole - 1 + d + n) % n) + 1; go("score"); };
  $("#prevH").onclick = () => move(-1);
  $("#nextH").onclick = () => move(1);
  $("#saveH").onclick = async (ev) => {
    ev.currentTarget.disabled = true;  // one save per tap, even while a slow connection is tried
    const ts = new Date().toISOString();
    data.cards.forEach((c) => {
      c.holes[S.hole - 1].gross = vals[c.golfer_id];
      enqueue({ user: S.user, event: S.event, golfer_id: c.golfer_id, hole: h.hole, gross: vals[c.golfer_id],
        client_timestamp: ts, client_mutation_id: `${String(S.user).slice(0, 15)}-${c.golfer_id}-${h.hole}-${ts}` });
    });
    // keep the saved copies current, however this group was opened
    [base, `${base}?group=${data.group}`].forEach((p) => { if (p === base + (S.group ? `?group=${S.group}` : "") || readCache(p)?.group === data.group) writeCache(p, data); });
    S.dirty = false;
    const synced = await syncScores();
    if (!data.cards.every((c) => c.holes.every((x) => x.gross != null))) return S.view === "score" && move(1);
    await scoreView(v);  // last hole of the round: stay here and show the totals
    if (S.view !== "score") return;
    $("#totals")?.scrollIntoView({ block: "center" });
    toast(synced ? "Round complete — all scores saved" : `Round complete — ${myQueue().length} scores will be sent when reception returns`);
  };
}

function chooseScorer(v, data) {
  v.innerHTML = `<h2>${esc(data.event.name)}</h2><div class="card"><h3 style="margin-top:0">Who is keeping score?</h3>
    <p class="muted small">One phone can score the whole group. Tap your name to start.</p>
    ${data.cards.map((c) => `<button class="pick" data-me="${c.golfer_id}">${esc(c.name)}</button>`).join("")}</div>`;
  v.querySelectorAll("[data-me]").forEach((b) => (b.onclick = () => {
    S.scorer = Number(b.dataset.me); localStorage.setItem(`gliq_scorer_${PLAY}`, S.scorer); go("score"); }));
}
function phoneClosed(v, data) {
  const early = data.event.status === "locked";
  const drawn = JSON.stringify(data);
  if (drawn === S.drawn && $("#closedNote")) return;
  S.drawn = drawn;
  v.innerHTML = `<h2>${esc(data.event.name)}</h2><div class="card" id="closedNote"><b>${early ? "Scoring has not opened yet." : "Scoring is finished for this round."}</b>
    <p>${esc(data.event.course)} · ${esc(data.event.tee)} tees · ${early && data.tee_time ? esc(when(data.tee_time)) : `group ${data.group}`}</p>
    <p class="muted small">${early ? "This page opens by itself when your league starts play." : "See your administrator if a score needs correcting."}</p></div>
    ${early ? "" : totalsTable(data.cards)}`;
}

/* ---------------- leaderboard ---------------- */
async function boardView(v) {
  const html = PLAY ? "" : (await playedPicker("boardEvent", "board")).html;
  if (!PLAY && !S.boardEvent) return (v.innerHTML = '<h2>Leaderboard</h2><div class="card">The leaderboard opens when play starts.</div>');
  const render = async () => {
    const b = await api(PLAY ? "/api/play/leaderboard" : `/api/events/${S.boardEvent}/leaderboard`);
    if (S.view !== "board") return;
    const names = {};
    b.competitions.forEach((c) => c.divisions.forEach((d) => d.rows.forEach((r) => (names[r.golfer_id] = r.name))));
    const startOf = (r) => (r.group == null ? "—" : `${r.group} · ${b.start_type !== "shotgun" && r.tee_time
      ? new Date(r.tee_time).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : `hole ${esc(r.label)}`}`);
    v.innerHTML = `<h2>Live leaderboards</h2><div class="row" style="margin-bottom:1rem">${html}<span class="muted small">Auto-refresh every 15 s · ${esc(b.status)}</span></div>
      ${b.field?.length ? `<h3>Playing today <span class="pill">${plural(b.field.length, "player")}</span></h3>
        <div class="card scroll"><table><tr><th>Golfer</th><th class="hide-sm">Group</th><th class="num">Thru</th><th class="num">Gross</th><th class="num">To par</th></tr>
        ${b.field.map((r) => `<tr><td class="nm">${esc(r.name)}</td><td class="hide-sm nm">${startOf(r)}</td>
          <td class="num">${r.complete ? "F" : r.thru || "—"}</td><td class="num">${r.gross ?? "—"}</td>
          <td class="num"><b>${r.to_par == null ? "—" : toParText(r.to_par)}</b></td></tr>`).join("")}</table>
        <p class="muted small">Gross score against par for the holes played so far. Players who have not started are listed last.</p></div>` : ""}
      ${b.competitions.map((c) => `<h3>${esc(c.label)}</h3>${c.divisions.map((d) => `<div class="card scroll">
        <b>${esc(d.division || "Entire field")}</b><table><tr><th>Pos</th><th>Golfer</th>${c.type === "dogfight" ? '<th class="num">Quota</th><th class="num">Earned</th>' : ""}<th class="num">Result</th><th class="num">Thru</th></tr>
        ${d.rows.map((r) => `<tr><td>${r.tied ? "T" : ""}${r.position}</td><td>${esc(r.name)}</td>
          ${c.type === "dogfight" ? `<td class="num">${r.details.quota}</td><td class="num">${r.details.earned}</td><td class="num">${signed(r.score)}</td>` : `<td class="num">${esc(r.display)}</td>`}
          <td class="num">${r.thru === 18 ? "F" : r.thru}</td></tr>`).join("")}</table></div>`).join("")}`).join("")}
      ${b.skins.map((s) => `<h3>Skins — ${esc(s.field === "all" ? "entire field" : s.field)} <span class="pill">${s.entrants} entered · pool ${money(s.pool_cents)}</span></h3>
        <div class="card scroll"><table><tr><th>Hole</th><th class="num">Birdies</th><th class="num">Eagles</th><th>Result</th></tr>
        ${s.holes.map((h) => `<tr><td>${h.hole}</td><td class="num">${h.counts.birdie || 0}</td><td class="num">${(h.counts.eagle || 0) + (h.counts.albatross || 0)}</td>
          <td>${h.status === "won" ? `<b>${esc(h.winner)}</b>${h.units > 1 ? ` ×${h.units}` : ""}` : { cut: "Cut", no_skin: "No skin", pending: "—" }[h.status]}
          ${h.provisional && h.status !== "pending" ? '<span class="muted small">provisional</span>' : ""}</td></tr>`).join("")}</table>
        <p><b>${s.total_skins} skins</b> · ${money(s.value_per_skin_cents)} each: ${s.payouts.map((p) => `${esc(names[p.golfer_id] || p.golfer_id)} ${p.skins} (${money(p.amount_cents)})`).join(" · ") || "none yet"}</p></div>`).join("")}`;
    bindPlayed("boardEvent", "board");
  };
  await render();
  S.timer = setInterval(() => render().catch(() => {}), 15000);
}

/* ---------------- league pages ---------------- */
const STARTED = ["live", "calculated", "approved", "closed"];
const noLeague = (v) => (v.innerHTML = '<div class="card">Create or join a league first.</div>');
const day = (d) => new Date(String(d).slice(0, 10) + "T12:00").toLocaleDateString([], { weekday: "short", month: "short", day: "numeric", year: "numeric" });
const shortDay = (d) => new Date(String(d).slice(0, 10) + "T12:00").toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" });
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const toPar = (n) => (n === 0 ? "E" : n > 0 ? `+${n}` : String(n));

/* dates that have been played, newest first; the one being played today comes first */
async function playedPicker(key) {
  const list = (await api(`/api/organizations/${S.org}/events`)).filter((e) => STARTED.includes(e.status)).reverse();
  if (!list.find((e) => e.id === S[key])) S[key] = (list.find((e) => e.status === "live") || list[0] || {}).id || null;
  return { list, html: `<select id="playedSel">${list.map((e) => `<option value="${e.id}" ${e.id === S[key] ? "selected" : ""}>
    ${esc(when(e.start_at))} · ${esc(e.name)}${e.status === "live" ? " (live)" : ""}</option>`).join("")}</select>` };
}
function bindPlayed(key, view) {
  const sel = $("#playedSel");
  if (sel) sel.onchange = () => { S[key] = Number(sel.value); go(view); };
}
async function seasonPicker(all) {
  const key = all ? "seasonAll" : "seasonOne";  // pages with "All seasons" keep their own choice
  const seasons = (await api(`/api/organizations/${S.org}/seasons`)).sort((a, b) => a.start_date.localeCompare(b.start_date));
  const today = new Date().toISOString().slice(0, 10);
  if (S[key] !== 0 && !seasons.find((s) => s.id === S[key])) {
    const current = seasons.find((s) => s.start_date <= today && today <= s.end_date);  // otherwise: every season, or the latest one
    S[key] = current ? current.id : all ? 0 : seasons[seasons.length - 1]?.id || null;
  }
  if (!all && !S[key]) S[key] = seasons[seasons.length - 1]?.id || null;
  S.season = S[key];
  return { seasons, html: `<select id="seasonSel">${all ? `<option value="0" ${!S[key] ? "selected" : ""}>All seasons</option>` : ""}
    ${seasons.map((s) => `<option value="${s.id}" ${s.id === S[key] ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select>` };
}
function bindSeason(view) { const s = $("#seasonSel"); if (s) s.onchange = () => { S[view === "points" ? "seasonOne" : "seasonAll"] = Number(s.value); go(view); }; }

async function infoView(v) {
  if (!S.org) return noLeague(v);
  const render = async () => {
    const d = await api(`/api/organizations/${S.org}/info`);
    if (S.view !== "info") return;
    const L = d.latest, live = L?.event.status === "live";
    v.innerHTML = `<h2>League info</h2>
      <h3>Latest round ${L ? `<span class="pill">${live ? "Live now" : "Final"}</span>` : ""}</h3>
      ${L ? `<div class="card scroll"><p style="margin-top:0"><b>${esc(L.event.name)}</b> · ${esc(when(L.event.start_at))} · ${esc(L.event.course)}</p>
        <table><tr><th>Golfer</th><th class="num">Thru</th><th class="num">Gross</th><th class="num">To par</th><th class="num hide-sm">Net</th><th class="num">Points</th></tr>
        ${L.rows.map((r) => `<tr><td class="nm">${esc(r.name)}</td><td class="num">${r.complete ? "F" : r.thru}</td><td class="num"><b>${r.gross}</b></td>
          <td class="num">${toPar(r.to_par)}</td><td class="num hide-sm">${r.net}</td><td class="num">${r.points} / ${r.quota ?? "—"}</td></tr>`).join("")
          || '<tr><td colspan="6" class="muted">No scores yet</td></tr>'}</table>
        ${live ? '<p class="muted small">Updates every 30 seconds.</p>' : ""}</div>` : '<div class="card muted">No rounds played yet.</div>'}
      <h3>All-time league low scores</h3>
      <div class="card scroll"><table><tr><th>#</th><th>Golfer</th><th class="num">Low</th><th>Date</th><th class="hide-sm">Course</th></tr>
        ${d.low_scores.map((r, i) => `<tr><td>${i + 1}</td><td class="nm">${esc(r.name)}</td>
          <td class="num"><b>${r.gross}</b>${r.holes !== 18 ? ` <span class="muted small">(${r.holes} holes)</span>` : ""}</td>
          <td class="nm">${esc(shortDay(r.date))}</td><td class="hide-sm">${esc(r.course)}</td></tr>`).join("") || '<tr><td colspan="5" class="muted">No finished rounds yet</td></tr>'}</table>
        <p class="muted small">Each player's lowest gross score in a finished round, lowest first.</p></div>
      <h3>Dougie Award</h3>
      <div class="card dougie">${d.dougie ? `<div class="award">${esc(d.dougie.names.length > 1 ? `${d.dougie.names.slice(0, -1).join(", ")} and ${d.dougie.names.at(-1)}` : d.dougie.names[0])}</div>
        <p>Highest score in the last round: <b>${d.dougie.gross}</b> · ${esc(d.dougie.event.name)}, ${esc(day(d.dougie.event.start_at))}</p>`
        : '<span class="muted">Awarded after the first finished round.</span>'}</div>`;
  };
  await render();
  S.timer = setInterval(() => !document.hidden && render().catch(() => {}), 30000);
}

async function signupView(v) {
  if (!S.org) return noLeague(v);
  const d = await api(`/api/organizations/${S.org}/signup`);
  const closes = (t) => new Date(t).toLocaleString([], { weekday: "long", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const can = (e) => e.open || d.admin;  // administrators can sign up and cancel even after sign-up closes
  const teeSel = (e, chosen, attrs, label) => `<select ${attrs} aria-label="${esc(label)}">${e.tees.map((t) =>
    `<option value="${t.id}" ${t.id === chosen ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select>`;
  const myTee = (e) => {  // pick your tees before signing up, or change them while sign-up is open
    const name = e.tees.find((t) => t.id === e.my_tee_id)?.name || "";
    return can(e) ? `<label class="small row" style="gap:.3rem;flex-wrap:nowrap">Tees ${teeSel(e, e.my_tee_id, `data-mytee="${e.id}"`, "My tees")}</label>`
      : `<span class="muted small">${esc(name)} tees</span>`;
  };
  const action = (e) => {
    if (e.mine === "confirmed") return `<span class="pill ok">You're playing</span>${can(e) ? `<button class="small" data-leave="${e.id}">Cancel</button>` : ""}`;
    if (e.mine === "waitlist") return `<span class="pill">On the waiting list</span>${can(e) ? `<button class="small" data-leave="${e.id}">Cancel</button>` : ""}`;
    return can(e) ? `<button class="primary" data-join="${e.id}">Sign up</button>` : "";
  };
  const groupBox = (e) => {  // sign up alone, or as a twosome, threesome or foursome
    if (["confirmed", "waitlist"].includes(e.mine) || !can(e) || e.status === "locked") return "";
    const taken = new Set(e.field.filter((x) => x.group).map((x) => x.golfer_id));
    const opts = d.partners.filter((p) => !taken.has(p.golfer_id)).map((p) =>
      `<option value="${p.golfer_id}">${esc(p.name)}${p.substitute ? " (substitute)" : ""}</option>`).join("");
    return `<div class="group-signup" data-group="${e.id}"><div class="row"><span class="small">Sign up as</span>${segmented(`size${e.id}`,
        [[1, "Individual"], [2, "Twosome"], [3, "Threesome"], [4, "Foursome"]], 1)}</div>
      <div class="row partners">${[2, 3, 4].map((n) => `<select data-partner="${n}" aria-label="Player ${n}" hidden><option value="">Player ${n}…</option>${opts}</select>`).join("")}</div>
      <p class="muted small" hidden>Everyone you choose is signed up with you and told about it. The pairings keep you together.</p></div>`;
  };
  const adminBox = (e) => {
    const inField = new Set(e.entries.map((x) => x.golfer_id));
    const free = d.roster.filter((m) => !inField.has(m.golfer_id));
    return `<div class="admin-signup"><b>Administrator</b> <span class="muted small">Sign up any roster player at any time until play starts,
        even after sign-up closes${e.status === "locked" ? ". The field is locked: a player you add gets a handicap and quota and joins a group" : ""}.</span>
      <div class="row" style="margin:.5rem 0"><select data-pick="${e.id}" aria-label="Player to sign up"><option value="">Choose a roster player…</option>
        ${free.map((m) => `<option value="${m.golfer_id}">${esc(m.name)}${m.substitute ? " (substitute)" : ""}</option>`).join("")}</select>
        <button class="primary small" data-add="${e.id}">Sign up player</button></div>
      ${e.entries.length ? `<table class="small"><tr><th>Signed up</th><th>Tees</th><th></th><th></th></tr>${e.entries.map((x) => `<tr><td>${esc(x.name)}</td>
        <td>${teeSel(e, x.tee_id, `data-etee="${e.id}" data-gid="${x.golfer_id}"`, `Tees for ${x.name}`)}</td>
        <td>${x.status === "waitlist" ? '<span class="pill">Waiting list</span>' : ""}</td>
        <td class="num"><button class="small danger" data-remove="${e.id}" data-gid="${x.golfer_id}" data-name="${esc(x.name)}">Remove</button></td></tr>`).join("")}</table>`
        : '<p class="muted small">Nobody signed up yet.</p>'}</div>`;
  };
  v.innerHTML = `<h2>Sign up for next week</h2>
    <p class="muted">Sign-up closes at 12 noon the day before play. After that, if you can't play, ask for a substitute on the Substitutes page.</p>
    ${d.dates.map((e) => `<div class="card">
      <div class="row"><div><b>${esc(e.name)}</b><br>${esc(when(e.start_at))} · ${esc(e.course)} · ${esc(e.tee)} tees</div>
        <div class="row" style="margin-left:auto">${myTee(e)}${action(e)}</div></div>
      <p class="small ${e.open ? "" : "neg"}">${e.open ? `Sign-up closes ${esc(closes(e.deadline))}` : `Sign-up closed ${esc(closes(e.deadline))}`}</p>
      <div class="row" style="margin-bottom:.5rem"><button class="small" data-field="${e.id}">Players & groups</button>
        <span class="muted small">${e.players.length}${e.max_players ? ` of ${e.max_players}` : ""} signed up${e.waitlist.length ? ` · ${e.waitlist.length} waiting` : ""}${
        e.my_group ? ` · you're in a group of ${e.field.filter((x) => x.group === e.my_group).length}` : ""}</span></div>
      ${groupBox(e)}
      ${d.admin ? adminBox(e) : ""}
    </div>`).join("") || '<div class="card muted">No playing dates in the coming week.</div>'}
    ${d.later ? `<p class="muted small">${d.later} later date(s) are on the Schedule page.</p>` : ""}`;
  v.querySelectorAll("[data-add]").forEach((b) => (b.onclick = () => {
    const sel = v.querySelector(`[data-pick="${b.dataset.add}"]`);
    if (!sel.value) return toast("Choose a player first", true);
    const name = sel.options[sel.selectedIndex].text;
    busy(b, async () => {
      const [r] = await api(`/api/events/${b.dataset.add}/registrations`, { method: "POST", json: { golfer_ids: [Number(sel.value)] } });
      toast(r.status === "waitlist" ? `The field is full: ${name} is on the waiting list` : `${name} is signed up`); go("signup");
    });
  }));
  v.querySelectorAll("[data-remove]").forEach((b) => (b.onclick = () => confirm(`Remove ${b.dataset.name} from this date?`) && busy(b, async () => {
    await api(`/api/events/${b.dataset.remove}/registrations/${b.dataset.gid}`, { method: "DELETE" }); toast(`${b.dataset.name} removed`); go("signup"); })));
  const changeTee = async (sel, eventId, golferId, who) => {
    sel.disabled = true;
    try {
      const r = await api(`/api/events/${eventId}/registrations/${golferId}/tee`, { method: "PUT", json: { tee_id: Number(sel.value) } });
      toast(`${who}: ${r.tee} tees${r.course_handicap != null ? ` · handicap ${r.playing_handicap}` : ""}`);
      sel.disabled = false;
    } catch (err) { toast(err.message, true); go("signup"); }  // show the tees that were kept
  };
  v.querySelectorAll("[data-mytee]").forEach((sel) => (sel.onchange = () => {
    const e = d.dates.find((x) => x.id === Number(sel.dataset.mytee));
    if (["confirmed", "waitlist"].includes(e.mine)) changeTee(sel, e.id, S.me.id, "You");  // not signed up yet: used by Sign up
  }));
  v.querySelectorAll("[data-etee]").forEach((sel) => (sel.onchange = () =>
    changeTee(sel, sel.dataset.etee, sel.dataset.gid, sel.closest("tr").firstElementChild.textContent)));
  const sizeOf = (box) => Number(box?.querySelector("input:checked")?.value || 1);
  const partnersOf = (box) => [...box.querySelectorAll("[data-partner]")].filter((s) => !s.hidden);
  v.querySelectorAll("[data-group]").forEach((box) => {
    const update = () => {
      const n = sizeOf(box);
      box.querySelectorAll("[data-partner]").forEach((s) => { s.hidden = Number(s.dataset.partner) > n; if (s.hidden) s.value = ""; });
      $("p", box).hidden = n === 1;
      const chosen = partnersOf(box).map((s) => s.value).filter(Boolean);  // nobody twice
      box.querySelectorAll("[data-partner] option").forEach((o) => (o.disabled = !!o.value && chosen.includes(o.value) && !o.selected));
      v.querySelector(`[data-join="${box.dataset.group}"]`).textContent = n === 1 ? "Sign up" : `Sign up ${GROUP_SIZE[n].toLowerCase()}`;
    };
    box.onchange = update; update();
  });
  v.querySelectorAll("[data-join]").forEach((b) => (b.onclick = () => busy(b, async () => {
    const tee = v.querySelector(`[data-mytee="${b.dataset.join}"]`);
    const box = v.querySelector(`[data-group="${b.dataset.join}"]`), n = sizeOf(box);
    if (n > 1) {
      const ids = partnersOf(box).map((s) => Number(s.value)).filter(Boolean);
      if (ids.length !== n - 1) throw new Error(`Choose ${n - 1} other player${n > 2 ? "s" : ""}, or a smaller group`);
      await api(`/api/events/${b.dataset.join}/group-signup`, { method: "POST", json: { golfer_ids: ids, tee_id: tee ? Number(tee.value) : null } });
      toast(`Your ${GROUP_SIZE[n].toLowerCase()} is signed up`); return go("signup");
    }
    const [r] = await api(`/api/events/${b.dataset.join}/registrations`, { method: "POST", json: tee ? { tee_id: Number(tee.value) } : {} });
    toast(r.status === "waitlist" ? "The field is full: you're on the waiting list" : "You're signed up"); go("signup"); })));
  v.querySelectorAll("[data-leave]").forEach((b) => (b.onclick = () => confirm("Cancel your sign-up for this date?") && busy(b, async () => {
    await api(`/api/events/${b.dataset.leave}/registrations/${S.me.id}`, { method: "DELETE" }); toast("Sign-up cancelled"); go("signup"); })));
  v.querySelectorAll("[data-field]").forEach((b) => (b.onclick = () => openField(Number(b.dataset.field), d)));
}

/* Sign Up pop-up: who is signed up and who plays together; a signed-up player picks up to 3 others to play with */
async function openField(eventId, data) {
  const e = data.dates.find((x) => x.id === eventId);
  if (!e) return go("signup");
  const startText = (p) => (e.start_type !== "shotgun" && p.tee_time
    ? new Date(p.tee_time).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : `Hole ${p.label}`);
  const groups = {};
  e.field.forEach((x) => { if (x.group) (groups[x.group] ||= []).push(x); });
  const loners = e.field.filter((x) => !x.group);
  const mine = new Set(e.my_group ? (groups[e.my_group] || []).map((x) => x.golfer_id) : []);
  const pickable = e.field.filter((x) => x.golfer_id !== S.me.id && (!x.group || x.group === e.my_group));
  const list = (xs) => xs.map((x) => `<li>${esc(x.name || x)}${x.golfer_id === S.me.id ? ' <span class="pill ok">you</span>' : ""}</li>`).join("");
  const box = document.createElement("div");
  box.className = "slides-modal";
  box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true"); box.setAttribute("aria-label", "Players and groups");
  box.innerHTML = `<div class="slides-panel field-panel">
    <div class="row slides-head"><div><b>${esc(e.name)}</b><br><span class="muted small">${esc(when(e.start_at))} · ${esc(e.course)}</span></div>
      <button class="small" id="fdClose" style="margin-left:auto">Close ✕</button></div>
    ${e.pairings.length ? `<h3>Pairings</h3><div class="field-groups">${e.pairings.map((p) => `<div class="field-group"><b>Group ${p.group}</b>
        <span class="muted small">${esc(startText(p))}</span><ul>${list(p.names)}</ul></div>`).join("")}</div>`
      : `<h3>Playing together <span class="pill">${Object.keys(groups).length} group${Object.keys(groups).length === 1 ? "" : "s"}</span></h3>
        ${Object.keys(groups).length ? `<div class="field-groups">${Object.values(groups).map((g, i) => `<div class="field-group">
          <b>Group ${i + 1}</b><span class="muted small">${g.length} player${g.length === 1 ? "" : "s"}</span><ul>${list(g)}</ul></div>`).join("")}</div>
          <p class="muted small">The administrator keeps each group together when making the pairings.</p>` : '<p class="muted small">No groups yet.</p>'}
        <h3>Not in a group <span class="pill">${loners.length}</span></h3>
        ${loners.length ? `<ul class="field-list">${list(loners)}</ul>` : '<p class="muted small">Everyone signed up is in a group.</p>'}`}
    ${e.waitlist.length ? `<h3>Waiting list</h3><ul class="field-list">${list(e.waitlist)}</ul>` : ""}
    ${e.can_group ? `<h3>My group</h3><p class="small muted" style="margin-top:0">Choose up to 3 signed-up players to play with. Anyone in the group can change it.</p>
      ${pickable.length ? `<div class="field-pick">${pickable.map((x) => `<label class="small"><input type="checkbox" value="${x.golfer_id}" ${mine.has(x.golfer_id) ? "checked" : ""}> ${esc(x.name)}</label>`).join("")}</div>`
        : '<p class="muted small">Nobody else is free to join a group yet.</p>'}
      <div class="row" style="margin-top:.6rem">${pickable.length ? '<button class="primary small" id="fdSave">Save my group</button>' : ""}
        ${e.my_group ? '<button class="small" id="fdLeave">Leave my group</button>' : ""}</div>` : ""}
  </div>`;
  document.body.append(box);
  const keys = (ev) => { if (ev.key === "Escape") close(); };
  const close = () => { document.removeEventListener("keydown", keys); box.remove(); };
  document.addEventListener("keydown", keys);
  box.onclick = (ev) => { if (ev.target === box) close(); };
  $("#fdClose", box).onclick = close;
  $("#fdClose", box).focus();
  const boxes = [...box.querySelectorAll(".field-pick input")];
  const limit = () => { const n = boxes.filter((c) => c.checked).length; boxes.forEach((c) => (c.disabled = !c.checked && n >= 3)); };
  boxes.forEach((c) => (c.onchange = limit)); limit();
  const save = (ids, msg) => async (ev) => {
    ev.currentTarget.disabled = true;
    try {
      await api(`/api/events/${eventId}/my-playing-group`, { method: "PUT", json: { golfer_ids: ids() } });
      toast(msg());
    } catch (err) { toast(err.message, true); }
    close();
    go("signup");  // the page's counts change too; the pop-up opens again with the saved groups
    const fresh = await api(`/api/organizations/${S.org}/signup`);
    if (S.view === "signup") openField(eventId, fresh);
  };
  if ($("#fdSave", box)) $("#fdSave", box).onclick = save(() => boxes.filter((c) => c.checked).map((c) => Number(c.value)),
    () => { const n = boxes.filter((c) => c.checked).length; return n ? `Your group of ${n + 1} is saved` : "You're not in a group"; });
  if ($("#fdLeave", box)) $("#fdLeave", box).onclick = save(() => [], () => "You left your group");
}

async function scoresView(v) {
  if (!S.org) return noLeague(v);
  const { html } = await playedPicker("scoresEvent");
  if (!S.scoresEvent) return (v.innerHTML = '<h2>Scores</h2><div class="card">No rounds played yet.</div>');
  const d = await api(`/api/events/${S.scoresEvent}/scores`);
  const cls = (g, par) => (g == null ? "" : g <= par - 2 ? "eagle" : g === par - 1 ? "birdie" : g >= par + 2 ? "double" : "");
  const parTotal = d.holes.reduce((a, h) => a + h.par, 0);
  v.innerHTML = `<h2>Scores</h2><div class="row" style="margin-bottom:.75rem">${html}<span class="muted small">${esc(d.event.course)} · ${esc(d.event.tee)} tees</span></div>
    <div class="card scroll"><table class="sc"><tr><th>Golfer</th>${d.holes.map((h) => `<th class="num">${h.hole}</th>`).join("")}
      <th class="num">Gross</th><th class="num">Net</th><th class="num">Pts</th></tr>
      <tr class="par"><td>Par</td>${d.holes.map((h) => `<td class="num">${h.par}</td>`).join("")}<td class="num">${parTotal}</td><td></td><td></td></tr>
      ${d.rows.map((r) => `<tr><td>${esc(r.name)}</td>${r.holes.map((g, i) => `<td class="num ${cls(g, d.holes[i].par)}">${g ?? ""}</td>`).join("")}
        <td class="num"><b>${r.gross}</b>${r.complete ? "" : ` <span class="muted small">thru ${r.thru}</span>`}</td><td class="num">${r.net}</td><td class="num">${r.points}</td></tr>`).join("")
        || `<tr><td colspan="${d.holes.length + 4}" class="muted">No scores yet</td></tr>`}</table>
      <p class="muted small"><span class="birdie">Birdie</span> · <span class="eagle">Eagle or better</span> · <span class="double">Double bogey or worse</span></p></div>`;
  bindPlayed("scoresEvent", "scores");
}

async function pointsView(v) {
  if (!S.org) return noLeague(v);
  const [{ html, seasons }, bases] = await Promise.all([seasonPicker(false), api("/api/standings/bases")]);
  if (!seasons.length) return (v.innerHTML = '<h2>Points</h2><div class="card">No season has been set up yet.</div>');
  S.basis = S.basis || "dogfight_cumulative";
  const r = await api(`/api/seasons/${S.season}/standings?basis=${encodeURIComponent(S.basis)}`);
  v.innerHTML = `<h2>Points standings</h2><div class="row" style="margin-bottom:.75rem">${html}
      <select id="basisSel">${Object.entries(bases).map(([k, l]) => `<option value="${k}" ${k === S.basis ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></div>
    <div class="card scroll"><table><tr><th>Pos</th><th>Golfer</th><th class="num">${S.basis.startsWith("dogfight") ? "Points vs quota" : "Value"}</th><th class="num">Rounds</th></tr>
      ${r.rows.map((x) => `<tr class="${x.qualified ? "" : "muted"}"><td>${x.qualified ? `${x.tied ? "T" : ""}${x.position}` : "—"}</td><td>${esc(x.name)}</td>
        <td class="num"><b>${S.basis.startsWith("dogfight") ? signed(x.value) : esc(x.value)}</b></td><td class="num">${x.rounds}</td></tr>`).join("")
        || '<tr><td colspan="4" class="muted">No closed rounds in this season yet</td></tr>'}</table>
      <p class="muted small">Counts rounds after the administrator closes the day. Greyed players have not played enough rounds to qualify yet.</p></div>`;
  bindSeason("points");
  $("#basisSel").onchange = (e) => { S.basis = e.target.value; go("points"); };
}

async function prizesView(v) {
  if (!S.org) return noLeague(v);
  const { html } = await seasonPicker(true);
  const d = await api(`/api/organizations/${S.org}/prizes${S.season ? `?season_id=${S.season}` : ""}`);
  const kind = (w) => (w.kind === "skins" ? "Skins" : w.position ? `Game, ${w.position}${["th", "st", "nd", "rd"][w.position % 10 > 3 || [11, 12, 13].includes(w.position % 100) ? 0 : w.position % 10]} place` : "Game");
  v.innerHTML = `<h2>Prizes</h2><div class="row" style="margin-bottom:.75rem">${html}</div>
    <h3>Prize money list</h3>
    <div class="card scroll"><table><tr><th>Golfer</th><th class="num">Prizes</th><th class="num">Total</th></tr>
      ${d.totals.map((t) => `<tr><td>${esc(t.name)}</td><td class="num">${t.wins}</td><td class="num"><b>${money(t.amount_cents)}</b>${t.hidden ? " *" : ""}</td></tr>`).join("")
        || '<tr><td colspan="3" class="muted">No approved prizes yet</td></tr>'}</table>
      ${d.totals.some((t) => t.hidden) ? '<p class="muted small">* Some amounts are private to the league treasurer.</p>' : ""}</div>
    <h3>By date</h3>
    ${d.dates.map((x) => `<div class="card"><b>${esc(x.event.name)}</b> · ${esc(day(x.event.start_at))}
      <table>${x.winners.map((w) => `<tr><td>${esc(w.name)}</td><td>${esc(kind(w))}</td><td class="num">${money(w.amount_cents)}</td></tr>`).join("")}</table></div>`).join("")
      || '<div class="card muted">Prizes appear here after the administrator approves a day\'s results.</div>'}`;
  bindSeason("prizes");
}

async function statsView(v) {
  if (!S.org) return noLeague(v);
  const { html } = await seasonPicker(true);
  const rows = await api(`/api/organizations/${S.org}/statistics${S.season ? `?season_id=${S.season}` : ""}`);
  v.innerHTML = `<h2>Statistics</h2><div class="row" style="margin-bottom:.75rem">${html}</div>
    <div class="card scroll"><table><tr><th>Golfer</th><th class="num">Rounds</th><th class="num">Avg</th><th class="num">Low</th><th class="num">Avg net</th>
      <th class="num">Eagles</th><th class="num">Birdies</th><th class="num">Pars</th><th class="num">Bogeys</th><th class="num">Dbl+</th><th class="num">Skins</th><th class="num">Avg vs quota</th></tr>
      ${rows.map((r) => `<tr><td>${esc(r.name)}</td><td class="num">${r.rounds}</td><td class="num"><b>${r.avg_gross}</b></td><td class="num">${r.low_gross}</td>
        <td class="num">${r.avg_net}</td><td class="num">${r.eagles}</td><td class="num">${r.birdies}</td><td class="num">${r.pars}</td><td class="num">${r.bogeys}</td>
        <td class="num">${r.doubles}</td><td class="num">${r.skins}</td><td class="num">${r.avg_vs_quota == null ? "—" : signed(r.avg_vs_quota)}</td></tr>`).join("")
        || '<tr><td colspan="12" class="muted">No closed rounds yet</td></tr>'}</table>
      <p class="muted small">From rounds the administrator has closed. Your own totals and winnings are on My Page.</p></div>`;
  bindSeason("stats");
}

async function subsView(v) {
  if (!S.org) return noLeague(v);
  const admin = isLeagueAdmin();
  const [d, members] = await Promise.all([api(`/api/organizations/${S.org}/substitutes`), admin ? api(`/api/organizations/${S.org}/members`) : []]);
  v.innerHTML = `<h2>Substitutes</h2>
    <h3>Can't play?</h3>
    <div class="card">${d.my_dates.length ? `<div class="row"><select id="subDate">${d.my_dates.map((e) => `<option value="${e.id}">${esc(when(e.start_at))} · ${esc(e.name)}</option>`).join("")}</select>
        <input id="subNote" maxlength="200" placeholder="Note (optional)" style="flex:1"><button class="primary" id="subAsk">Ask for a substitute</button></div>
      <p class="muted small">The substitutes and administrators are notified. You stay signed up until someone takes your spot.</p>`
      : '<span class="muted">You are not signed up for any upcoming dates.</span>'}</div>
    <h3>Spots needing a substitute</h3>
    <div class="card scroll"><table><tr><th>Date</th><th>Player</th><th>Note</th><th></th></tr>
      ${d.requests.map((r) => `<tr><td>${esc(when(r.event.start_at))}<br><span class="muted small">${esc(r.event.name)}</span></td><td>${esc(r.name)}</td><td class="small">${esc(r.note || "")}</td>
        <td>${r.status === "filled" ? `<span class="pill ok">${esc(r.filled_by)} is playing</span>`
          : r.golfer_id === S.me.id ? `<button class="small" data-cancel="${r.id}">Cancel request</button>`
          : `<button class="primary small" data-take="${r.id}" data-when="${esc(when(r.event.start_at))}" data-name="${esc(r.name)}">I'll play</button>`}</td></tr>`).join("")
        || '<tr><td colspan="4" class="muted">No open requests</td></tr>'}</table></div>
    <h3>Substitute list</h3>
    <div class="card scroll"><table><tr><th>Substitute</th>${admin ? "<th>Phone</th><th>Email</th><th></th>" : ""}</tr>
      ${d.substitutes.map((s) => `<tr><td>${esc(s.name)}</td>${admin ? `<td>${esc(s.phone || "")}</td><td>${esc(s.email || "")}</td>
        <td><button class="small" data-unsub="${s.golfer_id}">Take off the list</button></td>` : ""}</tr>`).join("")
        || `<tr><td colspan="${admin ? 4 : 1}" class="muted">No substitutes yet</td></tr>`}</table>
      ${admin ? `<div class="row" style="margin-top:.75rem"><select id="subAdd"><option value="">Add a league member to the list…</option>
        ${members.filter((m) => m.status === "active").map((m) => `<option value="${m.golfer_id}">${esc(m.last_name)}, ${esc(m.first_name)}</option>`).join("")}</select>
        <span class="muted small">To add someone new, add them on the Roster page first.</span></div>` : ""}</div>`;
  if ($("#subAsk")) $("#subAsk").onclick = (e) => busy(e.currentTarget, async () => {
    await api(`/api/events/${$("#subDate").value}/substitute-request`, { method: "POST", json: { note: $("#subNote").value.trim() || null } });
    toast("Substitutes have been notified"); go("subs"); });
  v.querySelectorAll("[data-take]").forEach((b) => (b.onclick = () => confirm(`Play on ${b.dataset.when} in place of ${b.dataset.name}?`) && busy(b, async () => {
    await api(`/api/substitute-requests/${b.dataset.take}/fill`, { method: "POST", json: {} }); toast("You're playing. Thanks!"); go("subs"); })));
  v.querySelectorAll("[data-cancel]").forEach((b) => (b.onclick = () => busy(b, async () => {
    await api(`/api/substitute-requests/${b.dataset.cancel}`, { method: "DELETE" }); toast("Request cancelled"); go("subs"); })));
  const setStatus = (gid, status) => api(`/api/organizations/${S.org}/members/${gid}`, { method: "PATCH", json: { status } }).then(() => go("subs"), (e) => toast(e.message, true));
  v.querySelectorAll("[data-unsub]").forEach((b) => (b.onclick = () => setStatus(b.dataset.unsub, "active")));
  if ($("#subAdd")) $("#subAdd").onchange = (e) => e.target.value && setStatus(e.target.value, "guest");
}

async function messagesView(v) {
  if (!S.org) return noLeague(v);
  const d = await api(`/api/organizations/${S.org}/messages`);
  const at = (t) => new Date(t).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  v.innerHTML = `<h2>Messages</h2>
    <div class="card"><textarea id="msgBody" rows="3" maxlength="2000" style="width:100%" placeholder="Write a message to the whole league"></textarea>
      <div class="row" style="margin-top:.5rem"><button class="primary" id="msgPost">Post</button><span class="muted small">Everyone in the league can read it.</span></div></div>
    ${d.posts.map((p) => `<div class="card post"><div class="row"><b>${esc(p.name)}</b><span class="muted small">${esc(at(p.at))}</span>
      ${p.can_delete ? `<button class="small link" data-delmsg="${p.id}" style="margin-left:auto">Delete</button>` : ""}</div><p>${esc(p.body)}</p></div>`).join("")
      || '<div class="card muted">No messages yet.</div>'}
    <h3>Notices from GolfLeagueIQ</h3>
    <div class="card">${d.notices.map((n) => `<div class="notice-row"><b>${esc(n.subject)}</b> <span class="muted small">${esc(at(n.at))}</span><div class="small">${esc(n.body)}</div></div>`).join("")
      || '<span class="muted">No notices.</span>'}</div>`;
  $("#msgPost").onclick = (e) => {
    const body = $("#msgBody").value.trim();
    if (!body) return toast("Write a message first", true);
    busy(e.currentTarget, async () => { await api(`/api/organizations/${S.org}/messages`, { method: "POST", json: { body } }); go("messages"); });
  };
  v.querySelectorAll("[data-delmsg]").forEach((b) => (b.onclick = () => confirm("Delete this message?") && busy(b, async () => {
    await api(`/api/messages/${b.dataset.delmsg}`, { method: "DELETE" }); go("messages"); })));
}

async function photosView(v) {
  if (!S.org) return noLeague(v);
  (S.photoUrls || []).forEach(URL.revokeObjectURL); S.photoUrls = [];
  const photos = await api(`/api/organizations/${S.org}/photos`);
  const image = async (id, thumb) => { const u = URL.createObjectURL(await (await api(`/api/photos/${id}${thumb ? "?thumb=1" : ""}`)).blob()); S.photoUrls.push(u); return u; };
  v.innerHTML = `<h2>Photos</h2>
    <div class="card row"><input type="file" id="phFile" accept="image/jpeg,image/png,image/webp"><input id="phCap" maxlength="200" placeholder="Caption (optional)" style="flex:1">
      <button class="primary" id="phUp">Share photo</button></div>
    <p class="muted small">Photos are shared with this league only. Location details are removed when you upload.</p>
    <div class="photos">${photos.map((p) => `<figure><button class="ph" data-ph="${p.id}" aria-label="Open photo"><img alt="${esc(p.caption || "League photo")}"></button>
      <figcaption>${esc(p.caption || "")}<span class="muted small">${esc(p.name)} · ${esc(day(p.at))}</span>
      ${p.can_delete ? `<button class="small link" data-delph="${p.id}">Delete</button>` : ""}</figcaption></figure>`).join("")}</div>
    ${photos.length ? "" : '<div class="card muted">No photos yet.</div>'}`;
  $("#phUp").onclick = (e) => {
    const file = $("#phFile").files[0];
    if (!file) return toast("Choose a photo first", true);
    const fd = new FormData(); fd.append("file", file); fd.append("caption", $("#phCap").value.trim());
    busy(e.currentTarget, async () => { await api(`/api/organizations/${S.org}/photos`, { method: "POST", body: fd }); toast("Photo shared"); go("photos"); });
  };
  v.querySelectorAll("[data-delph]").forEach((b) => (b.onclick = () => confirm("Delete this photo?") && busy(b, async () => {
    await api(`/api/photos/${b.dataset.delph}`, { method: "DELETE" }); go("photos"); })));
  v.querySelectorAll("[data-ph]").forEach((b) => {
    image(b.dataset.ph, true).then((u) => ($("img", b).src = u)).catch(() => {});
    b.onclick = async () => {
      const box = document.createElement("div");
      box.className = "lightbox"; box.innerHTML = `<img alt="${esc($("img", b).alt)}">`; box.onclick = () => box.remove();
      document.body.append(box);
      $("img", box).src = await image(b.dataset.ph, false);
    };
  });
}

/* ---------------- rules ---------------- */
async function rulesView(v) {
  if (!S.org) return (v.innerHTML = '<div class="card">Create or join a league first.</div>');
  const r = await api(`/api/organizations/${S.org}/rules`);
  const admin = isLeagueAdmin();
  const p = r.dogfight.points;
  const ptsKeys = [["triple_bogey_or_worse", "Triple bogey or worse"], ["double_bogey", "Double bogey"], ["bogey", "Bogey"], ["par", "Par"],
    ["birdie", "Birdie"], ["eagle", "Eagle"], ["albatross", "Albatross"]];
  const sk = r.skins, q = r.quota, gp = r.game_payout;
  v.innerHTML = `<h2>Competition rules <span class="pill">version ${r.version}</span></h2>
    <p class="muted small">Changes apply to future playing dates only. Each event keeps a snapshot, so April results never change when July rules do.</p>
    <div class="card"><h3 style="margin-top:0">Dogfight</h3>
      <label>Scoring<select id="dfMethod"><option value="make_points">108 minus the score, with points to make</option>
        <option value="per_hole">Points for each hole</option></select></label>
      <div id="dfMake"><p class="small muted">Points = 108 − gross score + bonuses. Each player's score is the points over their points to make
        (Quota on the Roster page). Only players who make their points can win game money, and each flight has its own pool.</p>
        <div class="grid"><label>Bonus for a birdie<input type="number" id="dfBirdie" value="${r.dogfight.birdie_bonus ?? 1}"></label>
        <label>Bonus for an eagle or better<input type="number" id="dfEagle" value="${r.dogfight.eagle_bonus ?? 2}"></label>
        <label>A flight: points to make at least<input type="number" id="dfCut" value="${r.dogfight.flight_cutoff ?? 28}"></label></div>
        <label>Tees flighted together, one group per line (other tees get their own flights)
          <textarea id="dfTees" rows="3">${esc((r.dogfight.flight_tees || [["White", "Blue"], ["Silver"]]).map((g) => g.join(", ")).join("\n"))}</textarea></label></div>
      <div class="grid" id="dfHole">${ptsKeys.map(([k, l]) => `<label>${l}<input type="number" data-pt="${k}" value="${p[k]}"></label>`).join("")}
      <label>Hole scoring basis<select id="dfBasis"><option value="gross">Gross</option><option value="net">Net handicap</option></select></label></div></div>
    <div class="card"><h3 style="margin-top:0">Points quota</h3><div class="grid">
      <label>Method<select id="qMethod">${["manual", "fixed", "handicap_based", "rolling_average", "season_average", "performance"].map((m) => `<option>${m}</option>`).join("")}</select></label>
      <label>Base points (36 − hcp)<input type="number" id="qBase" value="${q.base_points ?? 36}"></label>
      <label>Rolling rounds<input type="number" id="qRoll" value="${q.rolling_rounds ?? 5}"></label>
      <label>Max adjustment / round<input type="number" id="qMax" value="${q.max_adjustment ?? 2}"></label>
      <label>Minimum quota<input type="number" id="qMin" value="${q.min_quota ?? 0}"></label>
      <label>Maximum quota<input type="number" id="qMaxQ" value="${q.max_quota ?? 45}"></label></div></div>
    <div class="card"><h3 style="margin-top:0">Skins</h3><div class="grid">
      <label>Scoring<select id="skBasis"><option>gross</option><option>net</option></select></label>
      <label>Minimum qualifying<select id="skMin"><option>par</option><option>birdie</option><option>eagle</option></select></label>
      <label>Field<select id="skField"><option value="all">Entire field</option><option value="division">By division</option></select></label>
      <label>Weighting<select id="skW"><option>equal</option><option>weighted</option></select></label>
      <label>Carryover<select id="skCarry"><option value="false">Disabled</option><option value="true">Enabled</option></select></label>
      <label>Max strokes / hole (net)<input type="number" id="skMaxS" value="${sk.max_strokes_per_hole ?? 1}"></label></div></div>
    <div class="card"><h3 style="margin-top:0">Money & payouts</h3><div class="grid">
      <label>Game entry ($)<input type="number" step="0.01" id="feeGame" value="${(r.game_fee_cents / 100).toFixed(2)}"></label>
      <label>Skins entry ($)<input type="number" step="0.01" id="feeSkins" value="${(r.skins_fee_cents / 100).toFixed(2)}"></label>
      <label>Payout basis<select id="gpBasis"><option value="division">By division</option><option value="field">Entire field</option></select></label>
      <label>Payout mode<select id="gpMode"><option value="percent">Percent</option><option value="fixed">Fixed dollars</option></select></label>
      <label>Places (e.g. 50,30,20)<input id="gpPlaces" value="${esc(gp.places.join(","))}"></label>
      <label>Admin deduction ($/event)<input type="number" step="0.01" id="gpDed" value="${((gp.admin_deduction_cents || 0) / 100).toFixed(2)}"></label>
      <label>Unawarded prizes<select id="gpUn"><option value="carryover">Carryover</option><option value="refund">Refund</option></select></label>
      <label>Handicap allowance (%)<input type="number" id="allow" value="${r.handicap_allowance_pct}"></label></div></div>
    <div class="card"><h3 style="margin-top:0">Divisions</h3>
      <label>Basis<select id="divBasis"><option value="handicap">Handicap index</option><option value="quota">Points quota</option><option value="manual">Manual</option></select></label>
      <label>One per line: Name, minimum, maximum (blank = open-ended; plus handicaps negative)
        <textarea id="divs" rows="5">${esc(r.divisions.map((d) => `${d.name}, ${d.minimum ?? ""}, ${d.maximum ?? ""}`).join("\n"))}</textarea></label></div>
    ${admin ? '<button class="primary" id="saveRules">Save rules</button>' : '<p class="muted">Only league administrators can change rules.</p>'}`;
  const setSel = (id, val) => ($("#" + id).value = String(val));
  setSel("dfMethod", r.dogfight.method || "per_hole");
  const showMethod = () => { const make = $("#dfMethod").value === "make_points"; $("#dfMake").hidden = !make; $("#dfHole").hidden = make; };
  $("#dfMethod").onchange = showMethod; showMethod();
  setSel("dfBasis", r.dogfight.scoring_basis); setSel("qMethod", q.method || "manual"); setSel("skBasis", sk.scoring_basis || "gross");
  setSel("skMin", sk.minimum_qualifying || "birdie"); setSel("skField", sk.field || "all"); setSel("skW", sk.weighting || "equal");
  setSel("skCarry", !!sk.carryover); setSel("gpBasis", r.game_payout_basis); setSel("gpMode", gp.mode || "percent");
  setSel("gpUn", gp.unawarded || "carryover"); setSel("divBasis", r.division_basis);
  if (!admin) return v.querySelectorAll("input,select,textarea").forEach((x) => (x.disabled = true));
  $("#saveRules").onclick = async () => {
    const num = (id) => ($("#" + id).value === "" ? null : Number($("#" + id).value));
    const points = {}; v.querySelectorAll("[data-pt]").forEach((i) => (points[i.dataset.pt] = Number(i.value)));
    const divisions = $("#divs").value.split("\n").map((l) => l.split(",").map((x) => x.trim())).filter((x) => x[0])
      .map(([name, mn, mx]) => ({ name, minimum: mn === "" || mn == null ? null : Number(mn), maximum: mx === "" || mx == null ? null : Number(mx) }));
    try {
      const out = await api(`/api/organizations/${S.org}/rules`, { method: "PUT", json: {
        dogfight: { points, scoring_basis: $("#dfBasis").value, method: $("#dfMethod").value, birdie_bonus: num("dfBirdie"),
          eagle_bonus: num("dfEagle"), flight_cutoff: num("dfCut"),
          flight_tees: $("#dfTees").value.split("\n").map((l) => l.split(",").map((x) => x.trim()).filter(Boolean)).filter((g) => g.length) },
        quota: { method: $("#qMethod").value, base_points: num("qBase"), rolling_rounds: num("qRoll"), max_adjustment: num("qMax"),
          min_quota: num("qMin"), max_quota: num("qMaxQ") },
        skins: { scoring_basis: $("#skBasis").value, minimum_qualifying: $("#skMin").value, field: $("#skField").value,
          weighting: $("#skW").value, carryover: $("#skCarry").value === "true", max_strokes_per_hole: num("skMaxS") },
        game_payout: { mode: $("#gpMode").value, places: $("#gpPlaces").value.split(",").map(Number).filter((x) => !isNaN(x)),
          admin_deduction_cents: Math.round(num("gpDed") * 100), unawarded: $("#gpUn").value },
        game_fee_cents: Math.round(num("feeGame") * 100), skins_fee_cents: Math.round(num("feeSkins") * 100),
        game_payout_basis: $("#gpBasis").value, handicap_allowance_pct: num("allow"), division_basis: $("#divBasis").value, divisions } });
      toast(`Saved rules version ${out.version}`);
      out.warnings.forEach((w) => toast(w, true));
    } catch (e) { toast(e.message, true); }
  };
}

/* ---------------- calendar playing schedule ---------------- */
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const toLocalInput = (d) => String(d).slice(0, 16);
const GAMES = [["dogfight", "Dogfight"], ["net_stroke", "Net stroke play"], ["gross_stroke", "Gross stroke play"], ["stableford", "Stableford"]];
const gameName = (code) => (GAMES.find(([c]) => c === code) || [code, code])[1];

/* Type of game and shotgun switches used when dates are scheduled. p is the id prefix ("rs" or "sd"). */
function playOptions(p) {
  return `<div class="play-options"><div class="row"><span class="small">Type of game</span>${segmented(`${p}Game`, GAMES, "dogfight")}</div>
    <label class="switch"><input type="checkbox" role="switch" id="${p}Shotgun"><span>Shotgun start</span></label>
    <div id="${p}Holes" hidden><label class="small row">Number of groups <input id="${p}Groups" type="number" min="1" max="36" value="4" style="width:5rem"></label>
      <div class="start-holes" id="${p}HoleList"></div>
      <p class="muted small">Choose each group's starting hole. Groups on the same hole become A and B. Extra groups take the next open holes, and you can still change any hole on League Day.</p></div></div>`;
}
function bindPlayOptions(p, holesOnCourse) {
  if (!$(`#${p}Shotgun`)) return;
  const draw = () => {
    $(`#${p}Holes`).hidden = !$(`#${p}Shotgun`).checked;
    const old = [...document.querySelectorAll(`#${p}HoleList select`)].map((s) => Number(s.value));
    const count = holesOnCourse(), n = Math.min(36, Math.max(1, Number($(`#${p}Groups`).value) || 1));
    $(`#${p}HoleList`).innerHTML = Array.from({ length: n }, (_, i) => {
      const at = old[i] && old[i] <= count ? old[i] : (i % count) + 1;
      return `<label class="small row">Group ${i + 1}<select aria-label="Starting hole for group ${i + 1}">${Array.from({ length: count }, (_, h) =>
        `<option value="${h + 1}" ${h + 1 === at ? "selected" : ""}>Hole ${h + 1}</option>`).join("")}</select></label>`;
    }).join("");
  };
  $(`#${p}Shotgun`).onchange = $(`#${p}Groups`).onchange = draw;
  $(`#${p}Course`).addEventListener("change", draw);
  draw();
}
function readPlayOptions(p) {
  const shotgun = $(`#${p}Shotgun`).checked;
  return { start_type: shotgun ? "shotgun" : "tee_times",
    start_holes: shotgun ? [...document.querySelectorAll(`#${p}HoleList select`)].map((s) => Number(s.value)) : null,
    competitions: [{ competition_type: $(`input[name="${p}Game"]:checked`).value, is_money_game: true }] };
}

async function scheduleView(v) {
  if (!S.org) return (v.innerHTML = '<div class="card">Create or join a league first.</div>');
  const admin = isAdmin();
  const [events, schedules, seasons, courses] = await Promise.all([
    api(`/api/organizations/${S.org}/events`), api(`/api/organizations/${S.org}/schedules`),
    api(`/api/organizations/${S.org}/seasons`), admin ? api("/api/courses") : Promise.resolve([])]);
  const courseOpts = courses.map((c) => `<option value="${c.id}">${esc(c.facility)} · ${esc(c.name)}</option>`).join("");
  const teeOpts = (cid, sel) => ((courses.find((c) => c.id === Number(cid)) || courses[0] || { tees: [] }).tees)
    .map((t) => `<option value="${t.id}" ${t.id === sel ? "selected" : ""}>${esc(teeLabel(t))}</option>`).join("");
  const courseName = (id) => { const c = courses.find((x) => x.id === id); return c ? `${c.facility} · ${c.name}` : ""; };
  const editable = (e) => ["scheduled", "registration_open", "locked"].includes(e.status);
  let month = "";
  const rows = events.map((e) => {
    const m = new Date(e.start_at).toLocaleString([], { month: "long", year: "numeric" });
    const head = m !== month ? `<tr><th colspan="7" style="background:var(--tint);color:var(--green)">${esc((month = m))}</th></tr>` : "";
    return head + `<tr data-ev="${e.id}"><td>${esc(when(e.start_at))}</td><td>${esc(e.name)}</td><td class="hide-sm">${esc(e.course)}</td>
      <td class="hide-sm">${esc(e.games.map(gameName).join(", "))}${e.start_type === "shotgun" ? ' <span class="pill">Shotgun</span>' : ""}</td>
      <td>${esc(e.status)}</td><td class="num">${e.registered}</td>
      <td>${admin && editable(e) ? `<button class="small" data-edit="${e.id}">Change</button> <button class="small" data-delev="${e.id}">Delete</button>`
        : admin && e.status === "cancelled" ? `<button class="small" data-delev="${e.id}">Delete</button>` : ""}</td></tr>`;
  }).join("");
  v.innerHTML = `<h2>Playing schedule <span class="pill">${events.length} dates</span></h2>
    ${admin && !courses.length ? '<div class="card">Add a golf course on the Courses tab first.</div>' : ""}
    ${admin && courses.length ? `
    <div class="card"><h3 style="margin-top:0">Set up a recurring weekly schedule</h3>
      <div class="row">
        <input id="rsName" placeholder="Name, e.g. Wednesday Dogfight" value="Weekly League">
        <select id="rsSeason">${seasons.map((s) => `<option value="${s.id}">${esc(s.name)} (${s.start_date} to ${s.end_date})</option>`).join("")}
          <option value="new">+ New season…</option></select>
        <span id="rsNewSeason" class="row" hidden><input id="nsName" placeholder="Season name" size="10">
          <input id="nsStart" type="date"><input id="nsEnd" type="date"></span>
        <select id="rsDay">${WEEKDAYS.map((d, i) => `<option value="${i}">${d}</option>`).join("")}</select>
        <input id="rsTime" type="time" value="08:00">
        <select id="rsCourse">${courseOpts}</select><select id="rsTee">${teeOpts(courses[0].id)}</select>
      </div>
      ${playOptions("rs")}
      <label style="margin-top:.5rem">Skip dates (holidays), comma separated YYYY-MM-DD<input id="rsSkip" placeholder="2027-05-31, 2027-07-05"></label>
      <div class="row" style="margin-top:.5rem"><button class="primary" id="rsCreate">Create schedule</button></div>
    </div>
    <div class="card"><h3 style="margin-top:0">Add a single playing date</h3><div class="row">
      <input id="sdName" placeholder="Name" value="League Day"><input id="sdStart" type="datetime-local">
      <select id="sdCourse">${courseOpts}</select><select id="sdTee">${teeOpts(courses[0].id)}</select>
      </div>${playOptions("sd")}
      <div class="row" style="margin-top:.5rem"><button class="primary" id="sdAdd">Add date</button></div></div>` : ""}
    ${schedules.length ? `<h3>Recurring schedules</h3><div class="card scroll"><table>
      <tr><th>Name</th><th>Day</th><th>Time</th><th class="hide-sm">Course</th><th class="num">Upcoming</th>${admin ? "<th></th>" : ""}</tr>
      ${schedules.map((s) => `<tr><td>${esc(s.name)}</td>
        <td>${admin ? `<select data-rsday="${s.id}">${WEEKDAYS.map((d, i) => `<option value="${i}" ${i === s.weekday ? "selected" : ""}>${d}</option>`).join("")}</select>` : esc(s.weekday_name)}</td>
        <td>${admin ? `<input type="time" data-rstime="${s.id}" value="${esc(s.start_time)}">` : esc(s.start_time)}</td>
        <td class="hide-sm">${esc(courseName(s.course_id))}</td><td class="num">${s.upcoming_dates}</td>
        ${admin ? `<td><button class="small" data-rssave="${s.id}">Apply to future dates</button>
          <button class="small" data-rsdel="${s.id}">Delete</button></td>` : ""}</tr>`).join("")}</table>
      <p class="muted small">Changes move every upcoming date that hasn't started. Played dates are never changed.</p></div>` : ""}
    <h3>Playing dates <button data-dl="/api/me/calendar.ics" data-name="golfleagueiq.ics">My calendar (.ics)</button></h3>
    <div class="card scroll"><table><tr><th>When</th><th>Name</th><th class="hide-sm">Course</th><th class="hide-sm">Game</th><th>Status</th><th class="num">Registered</th><th></th></tr>
      ${rows || '<tr><td colspan="7" class="muted">No playing dates yet.</td></tr>'}</table></div>`;
  if (!admin) return;
  const pairTee = (c, t) => { if ($(c)) $(c).onchange = () => ($(t).innerHTML = teeOpts($(c).value)); };
  pairTee("#rsCourse", "#rsTee"); pairTee("#sdCourse", "#sdTee");
  ["rs", "sd"].forEach((p) => bindPlayOptions(p, () => courses.find((c) => c.id === Number($(`#${p}Course`).value))?.holes.length || 18));
  if ($("#rsSeason")) {
    const toggle = () => ($("#rsNewSeason").hidden = $("#rsSeason").value !== "new");
    $("#rsSeason").onchange = toggle; toggle();
  }
  const guard = (fn) => async (ev) => { const b = ev.currentTarget; b.disabled = true;
    try { await fn(b); } catch (e) { toast(e.message, true); } b.disabled = false; };
  if ($("#rsCreate")) $("#rsCreate").onclick = guard(async () => {
    let seasonId = $("#rsSeason").value;
    if (seasonId === "new") {
      const s = await api(`/api/organizations/${S.org}/seasons`, { method: "POST", json: {
        name: $("#nsName").value || "Season", start_date: $("#nsStart").value, end_date: $("#nsEnd").value } });
      seasonId = s.id;
    }
    const skip = $("#rsSkip").value.split(",").map((x) => x.trim()).filter(Boolean);
    const r = await api(`/api/organizations/${S.org}/schedules`, { method: "POST", json: {
      name: $("#rsName").value, season_id: Number(seasonId), weekday: Number($("#rsDay").value), start_time: $("#rsTime").value,
      course_id: Number($("#rsCourse").value), tee_id: Number($("#rsTee").value), skip_dates: skip,
      ...readPlayOptions("rs") } });
    toast(`Created ${r.events_created} playing dates`); go("schedule");
  });
  if ($("#sdAdd")) $("#sdAdd").onclick = guard(async () => {
    if (!$("#sdStart").value) throw new Error("Choose a date and time");
    await api(`/api/organizations/${S.org}/events`, { method: "POST", json: {
      name: $("#sdName").value, start_at: $("#sdStart").value, course_id: Number($("#sdCourse").value), tee_id: Number($("#sdTee").value),
      ...readPlayOptions("sd") } });
    toast("Playing date added"); go("schedule");
  });
  v.querySelectorAll("[data-rssave]").forEach((b) => (b.onclick = guard(async () => {
    const id = b.dataset.rssave;
    const change = { weekday: Number(v.querySelector(`[data-rsday="${id}"]`).value), start_time: v.querySelector(`[data-rstime="${id}"]`).value };
    const save = (extra) => api(`/api/schedules/${id}`, { method: "PATCH", json: { ...change, ...extra } });
    let r;
    try { r = await save({}); } catch (e) {
      if (!e.confirm) throw e;
      if (!confirm(`${e.message}\n\nOK: delete those playing dates and move the rest. Registered golfers are notified.\nCancel: change nothing.`)) return;
      r = await save({ [e.confirm]: true });
    }
    toast(`Moved ${r.dates_updated} upcoming dates${r.dates_removed ? `, deleted ${r.dates_removed}` : ""}${r.dates_kept ? `. ${r.dates_kept} kept: the new time has already passed` : ""}`); go("schedule");
  })));
  v.querySelectorAll("[data-rsdel]").forEach((b) => (b.onclick = guard(async () => {
    if (!confirm("Delete this recurring schedule and all of its upcoming dates? Played dates are kept.")) return;
    const r = await api(`/api/schedules/${b.dataset.rsdel}`, { method: "DELETE" });
    toast(`Deleted ${r.dates_deleted} upcoming dates`); go("schedule");
  })));
  v.querySelectorAll("[data-delev]").forEach((b) => (b.onclick = guard(async () => {
    if (!confirm("Delete this playing date? Registered golfers will be notified.")) return;
    await api(`/api/events/${b.dataset.delev}`, { method: "DELETE" }); toast("Playing date deleted"); go("schedule");
  })));
  v.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = async () => {
    const ev = await api(`/api/events/${b.dataset.edit}`);
    const tr = v.querySelector(`tr[data-ev="${ev.id}"]`);
    tr.insertAdjacentHTML("afterend", `<tr class="editrow"><td colspan="7"><div class="row">
      <input id="edName" value="${esc(ev.name)}"><input id="edStart" type="datetime-local" value="${esc(toLocalInput(ev.start_at))}">
      <select id="edCourse">${courseOpts}</select><select id="edTee"></select>
      <input id="edMax" type="number" min="1" placeholder="Max players" value="${ev.max_players ?? ""}" size="5">
      <button class="primary" id="edSave">Save change</button><button id="edCancel">Cancel</button></div>
      <p class="muted small">Registered golfers are notified when the date or time changes. Changing tees on a locked date reopens registration.</p></td></tr>`);
    $("#edCourse").value = ev.course.id; $("#edTee").innerHTML = teeOpts(ev.course.id, ev.tee.id);
    $("#edCourse").onchange = () => ($("#edTee").innerHTML = teeOpts($("#edCourse").value));
    $("#edCancel").onclick = () => go("schedule");
    $("#edSave").onclick = guard(async () => {
      await api(`/api/events/${ev.id}`, { method: "PATCH", json: {
        name: $("#edName").value, start_at: $("#edStart").value, course_id: Number($("#edCourse").value),
        tee_id: Number($("#edTee").value), max_players: $("#edMax").value ? Number($("#edMax").value) : null } });
      toast("Playing date changed"); go("schedule");
    });
  }));
}

/* ---------------- administration ---------------- */
async function adminView(v) {
  const orgs = await api("/api/admin/organizations");
  if (!S.me.is_superadmin) return leagueAdminView(v, orgs);
  v.innerHTML = `<h2>GolfLeagueIQ administration</h2>${TRAINING_CARD}
    <div class="card"><h3 style="margin-top:0">Create a league or group</h3><div class="row">
      <input id="alName" placeholder="League name">
      <select id="alKind"><option value="league">League</option><option value="group">Golf group</option><option value="association">Association</option></select>
      <select id="alPlan"><option value="golf_group">Golf Group (25)</option><option value="golf_league">Golf League (100)</option>
        <option value="golf_association" selected>Golf Association (200)</option></select></div>
      <p class="muted small" style="margin:.6rem 0 .3rem">League Administrator</p>
      <div class="row"><input id="alEmail" type="email" placeholder="Administrator email"><input id="alFirst" placeholder="First name">
        <input id="alLast" placeholder="Last name"><button class="primary" id="alCreate">Create league</button></div>
      <p class="muted small">If the email already has an account, that golfer is appointed. Otherwise a new account is created.
        Either way they get an invitation email with a link to sign in and set up the league.</p></div>
    <h3>Leagues & League Administrators</h3>
    ${orgs.map((o) => `<div class="card">
      <div class="row"><b>${esc(o.name)}</b><span class="pill">${esc(o.kind)}</span><span class="muted small">${esc(o.plan)} · ${o.members}/${o.max_golfers} golfers</span>
        <button class="small" data-open="${o.id}">Open league</button>
        <button class="small danger" data-delorg="${o.id}" data-name="${esc(o.name)}" data-size="${plural(o.members, "golfer")}, ${plural(o.playing_dates, "playing date")} and ${plural(o.rounds, "round")}" style="margin-left:auto">Delete league</button></div>
      <table style="margin-top:.5rem"><tr><th>League Administrator</th><th>Email</th><th></th></tr>
        ${o.administrators.map((a) => `<tr><td>${esc(a.name)}</td><td>${esc(a.email || "")}${a.signed_up ? "" : ' <span class="muted small">(not signed in yet)</span>'}</td>
          <td class="row">${a.email && !a.signed_up ? `<button class="small" data-ainvite="${o.id}:${a.golfer_id}">Invite again</button>` : ""}<button class="small" data-revoke="${o.id}:${a.golfer_id}" data-name="${esc(a.name)}">Remove administrator</button></td></tr>`).join("")
          || '<tr><td colspan="3" class="neg">No League Administrator assigned</td></tr>'}</table>
      <div class="row" style="margin-top:.5rem"><input data-ae="${o.id}" type="email" placeholder="Email">
        <input data-af="${o.id}" placeholder="First name"><input data-al="${o.id}" placeholder="Last name">
        <button data-add="${o.id}">Add League Administrator</button></div></div>`).join("") || '<div class="card">No leagues yet.</div>'}
    <h3>All golfers</h3>
    <div class="card"><div class="row"><input id="gq" placeholder="Search name or email"><button id="gqGo">Search</button></div><div id="gRes"></div></div>`;
  $("#alCreate").onclick = async () => {
    const email = $("#alEmail").value.trim();
    try {
      const r = await api("/api/admin/organizations", { method: "POST", json: {
        name: $("#alName").value, kind: $("#alKind").value, plan: $("#alPlan").value,
        administrator: email ? { email, first_name: $("#alFirst").value || null, last_name: $("#alLast").value || null } : null } });
      toast(`League created. ${inviteNote(r.invitation)}`, r.invitation && !r.invitation.sent); boot();
    } catch (e) { toast(e.message, true); }
  };
  v.querySelectorAll("[data-add]").forEach((b) => (b.onclick = async () => {
    const id = b.dataset.add, val = (k) => v.querySelector(`[data-${k}="${id}"]`).value.trim() || null;
    try { const r = await api(`/api/admin/organizations/${id}/administrators`, { method: "POST", json: { email: val("ae"), first_name: val("af"), last_name: val("al") } });
      toast(`League Administrator added. ${inviteNote(r.invitation)}`, !r.invitation.sent); go("admin"); } catch (e) { toast(e.message, true); }
  }));
  v.querySelectorAll("[data-ainvite]").forEach((b) => (b.onclick = () => busy(b, async () => {
    const [oid, gid] = b.dataset.ainvite.split(":");
    if ((await invite(gid, oid)).sent) b.textContent = "Sent";
  })));
  v.querySelectorAll("[data-revoke]").forEach((b) => (b.onclick = async () => {
    if (!confirm(`Remove ${b.dataset.name} as League Administrator? They stay on the roster as a player.`)) return;
    const [oid, gid] = b.dataset.revoke.split(":");
    try { await api(`/api/admin/organizations/${oid}/administrators/${gid}`, { method: "DELETE" }); go("admin"); }
    catch (e) { toast(e.message, true); }
  }));
  bindOpen(v);
  bindTraining(v);
  v.querySelectorAll("[data-delorg]").forEach((b) => (b.onclick = async () => {
    const name = prompt(`Delete ${b.dataset.name} permanently?\n\nThis removes its roster, schedule, ${b.dataset.size}, prize money, messages and photos. `
      + "It cannot be undone. Players keep their accounts and their other leagues.\n\nType the league's name to confirm:");
    if (name === null) return;
    try {
      await api(`/api/admin/organizations/${b.dataset.delorg}?confirm_name=${encodeURIComponent(name)}`, { method: "DELETE" });
      toast(`${b.dataset.name} deleted`); if (S.org === Number(b.dataset.delorg)) S.org = null; await boot(); go("admin");
    } catch (e) { toast(e.message, true); }
  }));
  const search = async () => {
    const gs = await api(`/api/admin/golfers?q=${encodeURIComponent($("#gq").value)}`);
    $("#gRes").innerHTML = `<div class="scroll"><table><tr><th>Golfer</th><th>Email</th><th class="num">Index</th><th>Leagues</th><th></th></tr>
      ${gs.map((g) => `<tr><td>${esc(g.name)}${g.is_superadmin ? ' <span class="pill">Super Admin</span>' : ""}</td><td>${esc(g.email || "")}</td>
        <td class="num">${fmtHi(g.handicap_index)}</td><td class="small">${g.leagues.map((l) => esc(l.name) + (l.roles.includes("league_admin") ? " (admin)" : "")).join(", ")}</td>
        <td class="row">${g.is_superadmin ? "" : `<select data-assign="${g.id}"><option value="">Make League Administrator of…</option>
          ${orgs.filter((o) => !g.leagues.some((l) => l.id === o.id && l.roles.includes("league_admin"))).map((o) => `<option value="${o.id}">${esc(o.name)}</option>`).join("")}</select>
          <button class="small" data-gdel="${g.id}" data-name="${esc(g.name)}">Delete account</button>`}</td></tr>`).join("")}</table></div>`;
    $("#gRes").querySelectorAll("[data-assign]").forEach((s) => (s.onchange = async () => {
      if (!s.value) return;
      const league = s.options[s.selectedIndex].text;
      try { const r = await api(`/api/admin/organizations/${s.value}/administrators`, { method: "POST", json: { golfer_id: Number(s.dataset.assign) } });
        toast(`Now League Administrator of ${league}. ${r.invitation.sent ? inviteNote(r.invitation) : ""}`); go("admin"); } catch (e) { toast(e.message, true); s.value = ""; }
    }));
    $("#gRes").querySelectorAll("[data-gdel]").forEach((b) => (b.onclick = async () => {
      if (!confirm(`Permanently delete ${b.dataset.name}'s account? Golfers with playing history cannot be deleted.`)) return;
      try { await api(`/api/admin/golfers/${b.dataset.gdel}`, { method: "DELETE" }); toast("Deleted"); search(); }
      catch (e) { toast(e.message, true); }
    }));
  };
  $("#gqGo").onclick = () => search().catch((e) => toast(e.message, true));
}

function bindOpen(v) {
  v.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => {
    S.org = Number(b.dataset.open); localStorage.setItem("gliq_org", S.org); $("#orgSelect").value = S.org; showTabs(); go("roster");
  }));
}
function leagueAdminView(v, orgs) {
  v.innerHTML = `<h2>My leagues</h2>${TRAINING_CARD}
    <p class="muted">The leagues you run. To add or remove a League Administrator, or to add or delete a league, contact the GolfLeagueIQ Super Administrator.</p>
    ${orgs.map((o) => `<div class="card"><div class="row"><b>${esc(o.name)}</b><span class="pill">${esc(o.kind)}</span>
        <span class="muted small">${o.members}/${o.max_golfers} golfers · ${o.playing_dates} playing dates</span>
        <button class="small" data-open="${o.id}">Open league</button></div>
      <table style="margin-top:.5rem"><tr><th>League Administrators</th><th>Email</th></tr>
        ${o.administrators.map((a) => `<tr><td>${esc(a.name)}</td><td>${esc(a.email || "")}</td></tr>`).join("")}</table></div>`).join("")}`;
  bindOpen(v);
  bindTraining(v);
}

/* ---- training slides for League Administrators: a pop-up on the Administration page only ---- */
const TRAINING_CARD = `<div class="card row training-card"><div style="flex:1 1 16rem"><b>New League Administrator?</b><br>
  <span class="muted small">Short training slides: setting up your season and running league day, with screenshots.</span></div>
  <button class="primary" id="trainBtn">Training slides</button></div>`;
function bindTraining(v) {
  const b = $("#trainBtn", v);
  if (b) b.onclick = () => busy(b, openTraining);
}
async function openTraining() {
  const info = await api("/api/admin/training");
  if (!info.slides) return toast("The training slides are not on the server", true);
  let n = 1;
  const urls = {};
  const box = document.createElement("div");
  box.className = "slides-modal";
  box.setAttribute("role", "dialog"); box.setAttribute("aria-modal", "true"); box.setAttribute("aria-label", info.title);
  box.innerHTML = `<div class="slides-panel">
    <div class="row slides-head"><b>${esc(info.title)}</b><span class="muted small" id="slNum"></span>
      <span class="row" style="margin-left:auto">${info.deck ? '<button class="small" id="slDl">Download PowerPoint</button>' : ""}
      <button class="small" id="slClose">Close ✕</button></span></div>
    <div class="slides-stage"><button id="slPrev" aria-label="Previous slide">‹</button>
      <img id="slImg" alt=""><button id="slNext" aria-label="Next slide">›</button></div>
    <p class="muted small" style="margin:.5rem 0 0">Use the arrow keys or the ‹ › buttons. Esc closes.</p></div>`;
  document.body.append(box);
  const img = $("#slImg", box), prev = $("#slPrev", box), next = $("#slNext", box);
  const load = async (i) => (urls[i] ||= URL.createObjectURL(await (await api(`/api/admin/training/slides/${i}`)).blob()));
  const show = async () => {
    const want = n;
    $("#slNum", box).textContent = `Slide ${n} of ${info.slides}`;
    prev.disabled = n === 1; next.disabled = n === info.slides;
    try {
      const url = await load(want);
      if (want !== n) return;  // a newer slide was asked for while this one loaded
      img.src = url; img.alt = `Training slide ${want} of ${info.slides}`;
      if (want < info.slides) load(want + 1).catch(() => {});  // have the next slide ready
    } catch (e) { toast(e.message, true); }
  };
  const move = (d) => { const to = Math.min(info.slides, Math.max(1, n + d)); if (to !== n) { n = to; show(); } };
  const keys = (e) => {
    if (e.key === "ArrowRight" || e.key === "PageDown") move(1);
    else if (e.key === "ArrowLeft" || e.key === "PageUp") move(-1);
    else if (e.key === "Escape") close();
  };
  const close = () => { document.removeEventListener("keydown", keys); box.remove(); Object.values(urls).forEach(URL.revokeObjectURL); };
  prev.onclick = () => move(-1);
  next.onclick = () => move(1);
  $("#slClose", box).onclick = close;
  box.onclick = (e) => { if (e.target === box) close(); };
  if ($("#slDl", box)) $("#slDl", box).onclick = () => download("/api/admin/training/deck", "GolfLeagueIQ League Administrator Training.pptx");
  document.addEventListener("keydown", keys);
  next.focus();
  await show();
}

/* ---------------- golf courses ---------------- */
const STATES = "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(" ");

async function coursesView(v) {
  if (!isAdmin()) return (v.innerHTML = '<div class="card">Only administrators can add courses.</div>');
  const [courses, info] = await Promise.all([api("/api/courses"), api("/api/courses/directory")]);
  const place = (c) => [c.city, c.state].filter(Boolean).join(", ");
  v.innerHTML = `<h2>Golf courses <span class="pill">${courses.length} ready to play</span></h2>
    <div class="card"><h3 style="margin-top:0">Find a course to add</h3>
      ${info.courses ? "" : `<p>The US course list has not been loaded yet. ${S.me.is_superadmin ? "Use the button below to load it." : "Ask your Super Administrator to load it."} You can still search online.</p>`}
      <div class="row"><input id="cq" placeholder="Course name or city" style="flex:1 1 14rem">
        <select id="cState" aria-label="State"><option value="">All states</option>${STATES.map((s) => `<option>${s}</option>`).join("")}</select>
        <button class="primary" id="cGo">Search</button><button id="cOnline" title="Looks for newer courses on OpenGolfAPI">Search online</button></div>
      <div id="cRes"></div>
      <p class="muted small">${info.courses ? `${info.courses.toLocaleString()} US courses · release ${esc(info.release)} · ` : ""}Course data ${esc(info.attribution)}
        (<a href="https://opengolfapi.org/attribution" target="_blank" rel="noopener">sources</a>).</p>
      <div class="row"><button class="small" id="cHand18">Enter 18 holes by hand</button><button class="small" id="cHand9">Enter 9 holes by hand</button>
        ${S.me.is_superadmin ? `<button class="small" id="cLoad">${info.courses ? "Update" : "Load"} US course list</button>` : ""}</div></div>
    <div id="cEdit"></div>
    <h3>Courses you can schedule</h3>
    <div class="card scroll"><table><tr><th>Course</th><th class="hide-sm">Location</th><th class="num">Par</th><th>Tees (rating/slope)</th><th></th></tr>
      ${courses.map((c) => `<tr><td>${esc(c.facility)} · ${esc(c.name)}</td><td class="hide-sm">${esc(c.city || "")}</td>
        <td class="num">${c.holes.reduce((t, h) => t + h.par, 0)}</td><td class="small">${c.tees.map((t) => esc(teeLabel(t))).join(" · ")}</td>
        <td><button class="small" data-edit="${c.id}">Edit</button></td></tr>`).join("")
        || '<tr><td colspan="5" class="muted">None yet. Search above to add your first course.</td></tr>'}</table></div>`;

  v.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => {
    const c = courses.find((x) => x.id === Number(b.dataset.edit));
    courseEditor($("#cEdit"), { ...c, editing: c.id, issues: [], facility_name: c.facility, course_name: c.name, tees: c.tees.map((t) => ({ ...t })) });
  }));
  let shown = [];
  const search = async (online, more) => {
    const q = $("#cq").value.trim(), state = $("#cState").value;
    if (!q && !state) return toast("Enter a course name or city, or choose a state", true);
    if (!more) { shown = []; $("#cRes").innerHTML = '<p class="muted">Searching…</p>'; }
    const r = await api(`/api/courses/directory?q=${encodeURIComponent(q)}&state=${state}&online=${online}&offset=${shown.length}`);
    shown = shown.concat(r.results);
    $("#cRes").innerHTML = `<p class="small">${r.total.toLocaleString()} found${online ? " online" : ""}</p>
      <div class="scroll"><table>${shown.map((c) => `<tr><td><b>${esc(c.name)}</b><br><span class="muted small">${esc(place(c))}</span></td>
        <td class="small">${[[9, 18, 27, 36].includes(c.holes_count) && `${c.holes_count} holes`, c.par && `par ${c.par}`, c.kind].filter(Boolean).map(esc).join(" · ")}</td>
        <td class="num">${c.added_course_id ? '<span class="pill">Added</span>' : `<button class="small" data-pick="${esc(c.source_id)}">Add</button>`}</td></tr>`).join("")
        || '<tr><td class="muted">Nothing matched. Check the spelling, try Search online, or enter the course by hand.</td></tr>'}</table></div>
      ${shown.length < r.total && r.results.length ? '<button class="small" id="cMore">Show more</button>' : ""}`;
    if ($("#cMore")) $("#cMore").onclick = (e) => busy(e.currentTarget, () => search(online, true));
    v.querySelectorAll("[data-pick]").forEach((b) => (b.onclick = () => busy(b, async () =>
      courseEditor($("#cEdit"), await api(`/api/courses/directory/${b.dataset.pick}`)))));
  };
  $("#cGo").onclick = (e) => busy(e.currentTarget, () => search(false));
  $("#cOnline").onclick = (e) => busy(e.currentTarget, () => search(true));
  $("#cq").onkeydown = (e) => { if (e.key === "Enter") $("#cGo").click(); };
  const byHand = (n) => courseEditor($("#cEdit"), { issues: [], course_name: `${n} holes`, tees: [],
    holes: Array.from({ length: n }, (_, i) => ({ number: i + 1, par: null, stroke_index: null })) });
  $("#cHand18").onclick = () => byHand(18);
  $("#cHand9").onclick = () => byHand(9);
  if ($("#cLoad")) $("#cLoad").onclick = (e) => busy(e.currentTarget, async () => {
    toast("Downloading the course list…");
    const r = await api("/api/courses/directory/load", { method: "POST" });
    toast(`${r.courses.toLocaleString()} courses loaded`); go("courses");
  });
}

async function busy(button, fn) {
  button.disabled = true;
  try { await fn(); } catch (e) { toast(e.message, true); }
  button.disabled = false;
}

/* Review form: an administrator checks every course against its scorecard before it can be scheduled. */
function courseEditor(el, d) {
  const tees = d.tees.length ? d.tees : [{ name: "", gender: "M", yardages: {} }];
  const val = (x) => esc(x ?? "");
  el.innerHTML = `<div class="card" id="courseForm"><h3 style="margin-top:0">${d.editing ? `Edit ${esc(d.facility_name)}` : d.source_id ? `Check and save: ${esc(d.facility_name)}` : "New course"}</h3>
    ${d.issues.length ? `<div class="notice"><b>Please check these against the scorecard:</b><ul>${d.issues.map((i) => `<li>${esc(i)}</li>`).join("")}</ul></div>` : ""}
    <p class="muted small">Course rating, slope and hole handicaps decide how many strokes every golfer gets, so compare them with the club's scorecard.
      ${d.editing ? "Changes apply to playing dates that have not started. Rounds already played keep their results." : ""}</p>
    <div class="grid"><label>Facility<input id="ceFac" value="${val(d.facility_name)}"></label><label>Course name<input id="ceName" value="${val(d.course_name)}"></label>
      <label>City<input id="ceCity" value="${val(d.city)}"></label><label>State<input id="ceState" maxlength="10" value="${val(d.region_code)}"></label></div>
    <h3>Holes <span class="pill" id="cePar"></span></h3>
    <div class="scroll"><table class="holes"><tr><th>Hole</th>${d.holes.map((h) => `<th class="num">${h.number}</th>`).join("")}</tr>
      <tr><td>Par</td>${d.holes.map((h) => `<td><input inputmode="numeric" aria-label="Par, hole ${h.number}" data-par="${h.number}" value="${val(h.par)}"></td>`).join("")}</tr>
      <tr><td>Handicap</td>${d.holes.map((h) => `<td><input inputmode="numeric" aria-label="Handicap, hole ${h.number}" data-si="${h.number}" value="${val(h.stroke_index)}"></td>`).join("")}</tr></table></div>
    <h3>Tees</h3><div class="scroll"><table id="ceTees"></table></div>
    <div class="row" style="margin-top:.5rem"><button class="small" id="ceAddTee">+ Add tee</button></div>
    <div class="row" style="margin-top:1rem"><button class="primary" id="ceSave">${d.editing ? "Save changes" : "Save course"}</button><button id="ceCancel">Cancel</button></div></div>`;
  const num = (i) => (i.value.trim() === "" ? null : Number(i.value));
  const pars = () => [...el.querySelectorAll("[data-par]")].map(num);
  const total = () => pars().reduce((t, p) => t + (p || 0), 0);
  const mark = () => {
    el.querySelectorAll(".holes input, #ceTees input").forEach((i) => i.classList.toggle("bad", i.value.trim() === "" || (i.dataset.t !== "name" && isNaN(Number(i.value)))));
    const seen = {};
    el.querySelectorAll("[data-si]").forEach((i) => { if (i.value.trim()) (seen[Number(i.value)] ||= []).push(i); });
    Object.values(seen).filter((s) => s.length > 1).flat().forEach((i) => i.classList.add("bad"));
    $("#cePar").textContent = `Par ${total()}`;
  };
  const readTees = () => el.querySelectorAll("#ceTees [data-t]").forEach((i) => {
    tees[i.dataset.i][i.dataset.t] = ["name", "gender"].includes(i.dataset.t) ? i.value.trim() : num(i); });
  const drawTees = () => {
    $("#ceTees").innerHTML = `<tr><th>Name</th><th>For</th><th>Course rating</th><th>Slope</th><th>Par</th><th></th></tr>
      ${tees.map((t, i) => { const f = (k, size, label) => `<td><input data-t="${k}" data-i="${i}" size="${size}" aria-label="${label}" value="${val(t[k])}"></td>`;
        return `<tr>${f("name", 12, "Tee name")}<td><select data-t="gender" data-i="${i}" aria-label="Rated for"><option value="M">Men</option><option value="F" ${t.gender === "F" ? "selected" : ""}>Women</option></select></td>
          ${f("course_rating", 5, "Course rating")}${f("slope", 4, "Slope")}${f("par", 3, "Tee par")}
          <td><button class="small" data-rm="${i}">Remove</button></td></tr>`; }).join("")}`;
    el.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = () => { readTees(); tees.splice(Number(b.dataset.rm), 1); drawTees(); }));
    mark();
  };
  drawTees();
  $("#courseForm").addEventListener("input", mark);
  $("#ceAddTee").onclick = () => { readTees(); tees.push({ name: "", gender: "M", par: total() || null, yardages: {} }); drawTees(); };
  $("#ceCancel").onclick = () => (el.innerHTML = "");
  $("#ceSave").onclick = (e) => busy(e.currentTarget, async () => {
    readTees(); mark();
    if (!$("#ceFac").value.trim() || !$("#ceName").value.trim()) throw new Error("Enter the facility and course name");
    if (!tees.length) throw new Error("Add at least one tee");
    if (el.querySelector(".bad")) throw new Error("Fill in or correct the boxes outlined in red. Tees you don't play can be removed.");
    const si = [...el.querySelectorAll("[data-si]")].map(num), p = pars();
    const text = (id) => $("#" + id).value.trim() || null;
    const c = await api(d.editing ? `/api/courses/${d.editing}` : "/api/courses", { method: d.editing ? "PUT" : "POST", json: { source_id: d.source_id || null, facility_name: text("ceFac"), course_name: text("ceName"),
      city: text("ceCity"), region_code: text("ceState")?.toUpperCase() || null, address: d.address || null, phone: d.phone || null, website: d.website || null,
      holes: p.map((par, i) => ({ number: i + 1, par, stroke_index: si[i] })), tees } });
    toast(!d.editing ? `${c.facility} is ready to schedule` : c.dates_reopened
      ? `Saved. ${c.dates_reopened} locked playing date(s) were reopened: lock them again and redo the pairings.` : "Course changes saved"); go("courses");
  });
  el.scrollIntoView({ block: "start" });
}

const VIEWS = { info: infoView, signup: signupView, scores: scoresView, points: pointsView, prizes: prizesView, stats: statsView,
  subs: subsView, messages: messagesView, photos: photosView, home: homeView, courses: coursesView, roster: rosterView, schedule: scheduleView, day: dayView,
  score: (v) => { // pick up scores entered on the group's other phones
    S.drawn = null; S.timer = setInterval(() => !S.dirty && !document.hidden && scoreView(v, true).catch(() => {}), 20000);
    return scoreView(v);
  },
  board: boardView, rules: rulesView, admin: adminView };
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
boot();

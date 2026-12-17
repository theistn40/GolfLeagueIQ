/* GolfLeagueIQ web client: mobile-first, no build step. */
"use strict";

const S = {
  user: localStorage.getItem("gliq_user"),
  org: Number(localStorage.getItem("gliq_org")) || null,
  event: Number(localStorage.getItem("gliq_event")) || null,
  view: "home", hole: 1, timer: null,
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

async function api(path, opts = {}) {
  const headers = { "X-User-Id": S.user, ...(opts.headers || {}) };
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const res = await fetch(path, { ...opts, headers });
  if (res.status === 401) { logout(); throw new Error("Please sign in"); }
  if (!res.ok) {
    let msg = res.statusText;
    try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch (_) {}
    throw new Error(msg);
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("json") ? res.json() : res;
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
function logout() { localStorage.removeItem("gliq_user"); S.user = null; showLogin(); }
function showLogin() { $("#login").hidden = false; $("main").hidden = true; $("#tabs").hidden = true; $(".topbar").hidden = true; }
$("#loginBtn").onclick = () => { S.user = $("#loginId").value; localStorage.setItem("gliq_user", S.user); boot(); };
$("#logoutBtn").onclick = logout;
$("#tabs").onclick = (e) => { const b = e.target.closest("button"); if (b) go(b.dataset.view); };
$("#orgSelect").onchange = (e) => { S.org = Number(e.target.value); localStorage.setItem("gliq_org", S.org); S.event = null; go(S.view); };

async function boot() {
  if (!S.user) return showLogin();
  try {
    S.me = await api("/api/me");
  } catch (e) { return; }
  $("#login").hidden = true; $("main").hidden = false; $("#tabs").hidden = false; $(".topbar").hidden = false;
  const orgs = await api("/api/organizations");
  S.orgs = orgs;
  if (!orgs.find((o) => o.id === S.org)) S.org = orgs[0]?.id || null;
  $("#orgSelect").innerHTML = orgs.map((o) => `<option value="${o.id}" ${o.id === S.org ? "selected" : ""}>${esc(o.name)}</option>`).join("")
    || "<option>No leagues yet</option>";
  updateSyncBadge();
  $("#adminTab").hidden = !S.me.is_superadmin;
  if (S.view === "admin" && !S.me.is_superadmin) S.view = "home";
  go(S.view);
}

function orgRoles() { return ((S.orgs || []).find((x) => x.id === S.org) || {}).roles || []; }
/* events, schedule, scoring: league or tournament administrators, and the Super Administrator */
function isAdmin() {
  return !!S.me?.is_superadmin || orgRoles().some((r) => ["league_admin", "tournament_admin"].includes(r));
}
/* players, handicaps, uploads, emails: League Administrators and the Super Administrator */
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
  const [stats, cal] = await Promise.all([api("/api/me/stats"), api("/api/me/calendar")]);
  const conflictIds = new Set(cal.conflicts.flat());
  const f = stats.financial;
  v.innerHTML = `
    <h2>Welcome, ${esc(S.me.name)}</h2>
    <div class="grid">
      <div class="stat"><div class="v">${fmtHi(S.me.handicap_index) || "—"}</div><div class="l">Handicap Index</div></div>
      <div class="stat"><div class="v">${stats.rounds}</div><div class="l">Rounds played</div></div>
      <div class="stat"><div class="v">${signed(stats.points_vs_quota)}</div><div class="l">Points vs quota</div></div>
      <div class="stat"><div class="v">${stats.birdies}</div><div class="l">Birdies</div></div>
      <div class="stat"><div class="v">${stats.skins_won}</div><div class="l">Skins won</div></div>
      <div class="stat"><div class="v">${money(f.net_cents)}</div><div class="l">Net competition results</div></div>
    </div>
    <h3>My leagues</h3>
    <div class="card scroll"><table><tr><th>League</th><th>Roles</th><th class="num">Quota</th><th>Division</th></tr>
      ${S.me.memberships.map((m) => `<tr><td>${esc(m.organization)}</td><td>${esc(m.roles.join(", "))}</td>
        <td class="num">${m.points_quota ?? ""}</td><td>${esc(m.division || "")}</td></tr>`).join("")}</table></div>
    <h3>My calendar <button data-dl="/api/me/calendar.ics" data-name="golfleagueiq.ics">Export .ics</button></h3>
    <div class="card scroll"><table><tr><th>When</th><th>Event</th><th>Course</th></tr>
      ${cal.entries.map((e) => `<tr><td>${when(e.start)} ${conflictIds.has(e.uid) ? '<span class="badge">Conflict</span>' : ""}</td>
        <td>${esc(e.title)}</td><td>${esc(e.location)}</td></tr>`).join("") || '<tr><td colspan="3" class="muted">Nothing scheduled</td></tr>'}</table></div>
    <h3>Personal financial summary</h3>
    <div class="grid">
      <div class="stat"><div class="v">${money(f.entry_fees_cents)}</div><div class="l">Entry fees paid</div></div>
      <div class="stat"><div class="v">${money(f.game_winnings_cents)}</div><div class="l">Game winnings</div></div>
      <div class="stat"><div class="v">${money(f.skins_winnings_cents)}</div><div class="l">Skins winnings</div></div>
    </div>
    <p class="muted small">Private to you. Excludes greens fees, cart fees and other golf expenses.</p>
    <h3>New league or group</h3>
    <div class="card row"><input id="newOrg" placeholder="League or group name">
      <select id="newPlan"><option value="golf_group">Golf Group (25)</option><option value="golf_league">Golf League (100)</option>
      <option value="golf_association" selected>Golf Association (200)</option></select>
      <button class="primary" id="createOrg">Create</button></div>`;
  $("#createOrg").onclick = async () => {
    try {
      const o = await api("/api/organizations", { method: "POST", json: { name: $("#newOrg").value, plan: $("#newPlan").value } });
      S.org = o.id; localStorage.setItem("gliq_org", o.id); toast("Created " + o.name); boot();
    } catch (e) { toast(e.message, true); }
  };
}

/* ---------------- roster + import/export ---------------- */
async function rosterView(v) {
  if (!S.org) return (v.innerHTML = '<div class="card">Create or join a league first.</div>');
  const members = await api(`/api/organizations/${S.org}/members`);
  const admin = isLeagueAdmin();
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
      <p class="muted small">If the email already has a GolfLeagueIQ account, that golfer joins this league with their existing profile.</p></div>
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
        <th class="num">League Hcp</th><th class="num">Quota</th><th>Division</th><th class="hide-sm">Roles</th><th>Status</th>${admin ? "<th></th>" : ""}</tr>
      ${members.map((m) => `<tr>${admin ? `<td><input type="checkbox" class="sel" value="${m.golfer_id}"></td>` : ""}
        <td>${esc(m.last_name)}, ${esc(m.first_name)}${m.email && !admin ? ` <span class="muted small">${esc(m.email)}</span>` : ""}</td>
        ${admin ? `<td><input data-f="email" data-g="${m.golfer_id}" type="email" value="${esc(m.email || "")}" size="22" placeholder="add email"></td>
          <td class="hide-sm"><input data-f="phone" data-g="${m.golfer_id}" value="${esc(m.phone || "")}" size="10"></td>` : ""}
        <td>${admin ? `<input data-f="ghin_number" data-g="${m.golfer_id}" value="${esc(m.ghin_number || "")}" size="8">` : esc(m.ghin_number || "")}</td>
        <td class="num">${admin ? `<input data-f="handicap_index" data-g="${m.golfer_id}" value="${fmtHi(m.handicap_index)}" size="4">` : fmtHi(m.handicap_index)}</td>
        <td class="num">${admin ? `<input data-f="league_handicap" data-g="${m.golfer_id}" value="${fmtHi(m.league_handicap)}" size="4">` : fmtHi(m.league_handicap)}</td>
        <td class="num">${admin ? `<input data-f="points_quota" data-g="${m.golfer_id}" value="${m.points_quota ?? ""}" size="3">` : m.points_quota ?? ""}</td>
        <td>${admin ? `<input data-f="division" data-g="${m.golfer_id}" value="${esc(m.division || "")}" size="9">` : esc(m.division || "")}</td>
        <td class="hide-sm small">${esc(m.roles.join(", "))}</td><td>${esc(m.status)}</td>
        ${admin ? `<td><button class="small" data-del="${m.golfer_id}" data-name="${esc(m.first_name + " " + m.last_name)}" title="Remove from league">Remove</button></td>` : ""}</tr>`).join("")}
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
      await api(`/api/organizations/${S.org}/members`, { method: "POST", json: {
        first_name: $("#mFirst").value, last_name: $("#mLast").value, email: $("#mEmail").value || null, phone: $("#mPhone").value || null,
        ghin_number: $("#mGhin").value || null, handicap_index: $("#mHi").value ? parseHi($("#mHi").value) : null } });
      toast("Player added"); go("roster");
    } catch (e) { toast(e.message, true); }
  };
  // inline edits: contact details, GHIN, handicaps, quota, division
  v.querySelectorAll("input[data-f]").forEach((inp) => inp.addEventListener("change", async () => {
    const f = inp.dataset.f, raw = inp.value.trim();
    let val = raw === "" ? null : raw;
    if (val !== null && (f === "handicap_index" || f === "league_handicap")) val = parseHi(val);
    if (val !== null && f === "points_quota") val = Number(val);
    try { await api(`/api/organizations/${S.org}/members/${inp.dataset.g}`, { method: "PATCH", json: { [f]: val } }); toast("Saved"); }
    catch (e) { toast(e.message, true); }
  }));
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
const parseHi = (s) => (String(s).trim().startsWith("+") ? -parseFloat(s.slice(1)) : parseFloat(s));

/* ---------------- league day ---------------- */
const STEPS = ["registration_open", "locked", "live", "calculated", "approved", "closed"];
const STEP_LABEL = { registration_open: "Registration", locked: "Handicaps & divisions", live: "Live play",
  calculated: "Results", approved: "Approved", closed: "Closed" };

async function eventPicker(filter) {
  const evs = S.org ? await api(`/api/organizations/${S.org}/events`) : [];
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
          ${ev.status === "locked" ? `<select id="pairMode"><option value="random">Random</option><option value="balanced">Balanced (A/B/C/D)</option>
            <option value="similar">Similar ability</option></select><button id="pairBtn">Generate pairings</button>
            <input id="flightN" type="number" min="1" max="8" value="4" size="2"><button id="flightBtn">Equal flights</button>
            <button class="primary" id="startBtn" ${ev.pairings.length ? "" : "disabled"}>Start live play</button>` : ""}
          ${["live", "calculated"].includes(ev.status) ? `<button class="primary" id="calcBtn">Calculate results & payouts</button>` : ""}
          ${ev.status === "calculated" ? `<button class="primary" id="approveBtn">Approve final results</button>` : ""}
          ${ev.status === "approved" ? `<button class="primary" id="closeBtn">Close playing date</button>` : ""}
        </div>` : ""}
        ${!admin && ["registration_open", "scheduled"].includes(ev.status) ? `<button class="primary" id="regMe">Register me</button>` : ""}
        <div id="calcOut"></div>
      </div>
      <h3>Reports</h3>
      <div class="card">
        ${["registrations", "pairings", "results", "skins", "payouts"].map((k) => `<div class="row" style="margin-bottom:.4rem">
          <span style="min-width:7.5rem">${k[0].toUpperCase() + k.slice(1)}</span>${fmtButtons(`/api/events/${ev.id}/reports/${k}`, `${ev.name}-${k}`)}</div>`).join("")}
      </div>
      ${ev.pairings.length ? `<h3>Pairings & tee times</h3><div class="card scroll"><table><tr><th>Group</th><th>Start</th><th>Players</th></tr>
        ${ev.pairings.map((p) => `<tr><td>${p.group}</td><td>${p.tee_time && ev.start_type !== "shotgun" ? esc(new Date(p.tee_time).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })) : "Hole " + esc(p.label)}</td>
          <td>${p.golfer_ids.map((g) => esc(names[g] || g)).join(", ")}</td></tr>`).join("")}</table></div>` : ""}
      <h3>Field <span class="pill">${confirmed.length} confirmed</span></h3>
      <div class="card scroll"><table><tr><th>Golfer</th><th>Status</th><th class="num">Index</th><th class="num">Course</th><th class="num">Playing</th><th class="num">Quota</th><th>Division</th><th>Game</th><th>Skins</th></tr>
        ${ev.registrations.map((r) => `<tr><td>${esc(r.name)}</td><td>${esc(r.status)}</td><td class="num">${fmtHi(r.handicap_index)}</td>
          <td class="num">${r.course_handicap ?? ""}</td><td class="num">${r.playing_handicap ?? ""}</td><td class="num">${r.quota ?? ""}</td>
          <td>${esc(r.division || "")}</td><td>${r.in_game ? "✓" : ""}</td><td>${r.in_skins ? "✓" : ""}</td></tr>`).join("")}</table></div>`;
  }
  v.innerHTML = `<h2>League day</h2><div class="row" style="margin-bottom:1rem">${html}
    ${admin ? '<button id="newEvBtn">+ New playing date</button>' : ""}</div><div id="newEv"></div>${body || '<div class="card">No events yet.</div>'}`;
  bindPicker("day");
  if (admin) $("#newEvBtn").onclick = () => newEventForm($("#newEv"));
  if (!ev) return;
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

async function newEventForm(el) {
  const courses = await api("/api/courses");
  if (!courses.length) return (el.innerHTML = '<div class="card">Add a course first (POST /api/courses, see /docs).</div>');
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
    $("#neTee").innerHTML = c.tees.map((t) => `<option value="${t.id}">${esc(t.name)} ${t.course_rating}/${t.slope}</option>`).join(""); };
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
function enqueue(entry) {
  const q = queue().filter((x) => !(x.event === entry.event && x.golfer_id === entry.golfer_id && x.hole === entry.hole));
  q.push(entry); localStorage.setItem(QKEY, JSON.stringify(q)); updateSyncBadge();
}
function updateSyncBadge() { const n = queue().length; const b = $("#syncBadge"); b.hidden = !n; b.textContent = `${n} unsynced`; }
async function syncScores() {
  const q = queue();
  if (!q.length) return true;
  const byEvent = {};
  q.forEach((x) => (byEvent[x.event] ||= []).push(x));
  try {
    for (const [eid, entries] of Object.entries(byEvent)) {
      await api(`/api/events/${eid}/scores`, { method: "PUT", json: { scores: entries.map(({ event, ...rest }) => rest) } });
      localStorage.setItem(QKEY, JSON.stringify(queue().filter((x) => String(x.event) !== eid)));
    }
    updateSyncBadge(); return true;
  } catch (e) {
    if (e instanceof TypeError || !navigator.onLine) { updateSyncBadge(); return false; } // offline: keep queue
    toast(e.message, true); return false;
  }
}
window.addEventListener("online", () => syncScores().then((ok) => ok && S.view === "score" && go("score")));
setInterval(() => queue().length && navigator.onLine && syncScores(), 20000);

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

async function scoreView(v) {
  const { html } = await eventPicker((e) => ["live", "calculated"].includes(e.status));
  if (!S.event) return (v.innerHTML = `<h2>Live scoring</h2><div class="card">No live events. Start live play on the League Day screen.</div>`);
  let data;
  const cacheKey = `gliq_group_${S.event}_${S.user}`;
  const groupQ = S.group ? `?group=${S.group}` : "";
  try { await syncScores(); data = await api(`/api/events/${S.event}/my-group${groupQ}`); localStorage.setItem(cacheKey, JSON.stringify(data)); }
  catch (e) {
    data = JSON.parse(localStorage.getItem(cacheKey) || "null");
    if (!data) return (v.innerHTML = `<h2>Live scoring</h2><div class="row">${html}</div><div class="card">${esc(e.message)}</div>`);
    toast("Offline — scores will sync when reception returns");
  }
  // overlay unsynced local scores
  const pending = queue().filter((x) => x.event === S.event);
  pending.forEach((p) => { const c = data.cards.find((c) => c.golfer_id === p.golfer_id); if (c) c.holes[p.hole - 1].gross = p.gross; });
  if (S.scoreStartFor !== `${S.event}-${data.group}`) {  // first open: jump to the group's starting hole
    S.hole = parseInt(data.label, 10) || 1;
    S.scoreStartFor = `${S.event}-${data.group}`;
  }
  const groupSel = isAdmin() ? `<select id="grpSel">${(data.all_groups || []).map((g) =>
    `<option value="${g}" ${g === data.group ? "selected" : ""}>Group ${g}</option>`).join("")}</select>` : "";
  const n = data.cards[0].holes.length;
  const h = data.cards[0].holes[S.hole - 1];
  v.innerHTML = `<div class="row" style="margin-bottom:.75rem">${html}${groupSel}</div>
    <div class="hole-head"><button id="prevH" aria-label="Previous hole">‹</button>
      <div style="text-align:center"><div class="big">Hole ${h.hole}</div><div>Par ${h.par} · ${h.yardage ?? "—"} yds · SI ${h.stroke_index}</div>
      <div class="small">Group ${data.group} · ${S.hole}/${n}</div></div>
      <button id="nextH" aria-label="Next hole">›</button></div>
    ${data.cards.map((c) => { const ch = c.holes[S.hole - 1]; const val = ch.gross ?? ch.par; const isPending = pending.some((p) => p.golfer_id === c.golfer_id && p.hole === ch.hole);
      return `<div class="player"><div><div class="name">${esc(c.name)}</div><div class="muted small">${esc(c.division || "")} · Hcp ${c.playing_handicap ?? 0} · Quota ${c.quota ?? "—"}</div></div>
      <div class="stepper"><button data-d="-1" data-g="${c.golfer_id}">−</button><span class="gross" id="g${c.golfer_id}" style="${ch.gross == null ? "opacity:.35" : ""}">${val}</span>
        <button data-d="1" data-g="${c.golfer_id}">+</button></div>
      <div class="calc"><span>Strokes <b>${ch.strokes}</b></span><span>Net <b>${ch.net ?? "—"}</b></span><span>Points <b>${ch.points ?? "—"}</b></span>
        <span>Total points <b>${c.total_points}</b> / ${c.quota ?? "—"}</span>${isPending ? '<span class="badge">unsynced</span>' : ""}</div></div>`; }).join("")}
    <div class="row"><button class="primary" id="saveH" style="flex:1;padding:1rem;font-size:1.1rem">Save hole ${h.hole} & next</button></div>
    ${totalsTable(data.cards)}
    <p class="muted small">Enter gross scores only. Handicap strokes, net scores, Dogfight points and skins are calculated automatically.</p>`;
  bindPicker("score");
  if ($("#grpSel")) $("#grpSel").onchange = (e) => { S.group = Number(e.target.value); go("score"); };
  const vals = {};
  data.cards.forEach((c) => { const ch = c.holes[S.hole - 1]; vals[c.golfer_id] = ch.gross ?? ch.par; });
  v.querySelectorAll(".stepper button").forEach((b) => (b.onclick = () => {
    const g = b.dataset.g; vals[g] = Math.max(1, vals[g] + Number(b.dataset.d));
    const span = $("#g" + g); span.textContent = vals[g]; span.style.opacity = 1;
  }));
  const move = (d) => { S.hole = ((S.hole - 1 + d + n) % n) + 1; go("score"); };
  $("#prevH").onclick = () => move(-1);
  $("#nextH").onclick = () => move(1);
  $("#saveH").onclick = async () => {
    const ts = new Date().toISOString();
    data.cards.forEach((c) => enqueue({ event: S.event, golfer_id: c.golfer_id, hole: h.hole, gross: vals[c.golfer_id],
      client_timestamp: ts, client_mutation_id: `${S.user}-${c.golfer_id}-${h.hole}-${ts}` }));
    const synced = await syncScores();
    const complete = data.cards.every((c) => c.holes.every((x) => x.gross != null || x.hole === h.hole));
    if (complete && synced) {  // last hole of the round: stay here and show the totals
      await scoreView(v);
      $("#totals")?.scrollIntoView({ block: "center" });
      return toast("Round complete — all scores saved");
    }
    move(1);
  };
}

/* ---------------- leaderboard ---------------- */
async function boardView(v) {
  const { html } = await eventPicker();
  if (!S.event) return (v.innerHTML = '<div class="card">No events.</div>');
  const render = async () => {
    const b = await api(`/api/events/${S.event}/leaderboard`);
    const names = {};
    b.competitions.forEach((c) => c.divisions.forEach((d) => d.rows.forEach((r) => (names[r.golfer_id] = r.name))));
    v.innerHTML = `<h2>Live leaderboards</h2><div class="row" style="margin-bottom:1rem">${html}<span class="muted small">Auto-refresh every 15 s · ${esc(b.status)}</span></div>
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
    bindPicker("board");
  };
  await render();
  S.timer = setInterval(() => render().catch(() => {}), 15000);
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
    <div class="card"><h3 style="margin-top:0">Dogfight points</h3>
      <div class="grid">${ptsKeys.map(([k, l]) => `<label>${l}<input type="number" data-pt="${k}" value="${p[k]}"></label>`).join("")}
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
        dogfight: { points, scoring_basis: $("#dfBasis").value },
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

async function scheduleView(v) {
  if (!S.org) return (v.innerHTML = '<div class="card">Create or join a league first.</div>');
  const admin = isAdmin();
  const [events, schedules, seasons, courses] = await Promise.all([
    api(`/api/organizations/${S.org}/events`), api(`/api/organizations/${S.org}/schedules`),
    api(`/api/organizations/${S.org}/seasons`), admin ? api("/api/courses") : Promise.resolve([])]);
  const courseOpts = courses.map((c) => `<option value="${c.id}">${esc(c.facility)} · ${esc(c.name)}</option>`).join("");
  const teeOpts = (cid, sel) => ((courses.find((c) => c.id === Number(cid)) || courses[0] || { tees: [] }).tees)
    .map((t) => `<option value="${t.id}" ${t.id === sel ? "selected" : ""}>${esc(t.name)} ${t.course_rating}/${t.slope}</option>`).join("");
  const courseName = (id) => { const c = courses.find((x) => x.id === id); return c ? `${c.facility} · ${c.name}` : ""; };
  const editable = (e) => ["scheduled", "registration_open", "locked"].includes(e.status);
  let month = "";
  const rows = events.map((e) => {
    const m = new Date(e.start_at).toLocaleString([], { month: "long", year: "numeric" });
    const head = m !== month ? `<tr><th colspan="6" style="background:var(--tint);color:var(--green)">${esc((month = m))}</th></tr>` : "";
    return head + `<tr data-ev="${e.id}"><td>${esc(when(e.start_at))}</td><td>${esc(e.name)}</td><td class="hide-sm">${esc(e.course)}</td>
      <td>${esc(e.status)}</td><td class="num">${e.registered}</td>
      <td>${admin && editable(e) ? `<button class="small" data-edit="${e.id}">Change</button> <button class="small" data-delev="${e.id}">Delete</button>`
        : admin && e.status === "cancelled" ? `<button class="small" data-delev="${e.id}">Delete</button>` : ""}</td></tr>`;
  }).join("");
  v.innerHTML = `<h2>Playing schedule <span class="pill">${events.length} dates</span></h2>
    ${admin && !courses.length ? '<div class="card">Add a golf course first (POST /api/courses; see /docs).</div>' : ""}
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
        <select id="rsGame"><option value="dogfight">Dogfight</option><option value="net_stroke">Net stroke play</option>
          <option value="gross_stroke">Gross stroke play</option><option value="stableford">Stableford</option></select>
      </div>
      <label style="margin-top:.5rem">Skip dates (holidays), comma separated YYYY-MM-DD<input id="rsSkip" placeholder="2027-05-31, 2027-07-05"></label>
      <div class="row" style="margin-top:.5rem"><button class="primary" id="rsCreate">Create schedule</button></div>
    </div>
    <div class="card"><h3 style="margin-top:0">Add a single playing date</h3><div class="row">
      <input id="sdName" placeholder="Name" value="League Day"><input id="sdStart" type="datetime-local">
      <select id="sdCourse">${courseOpts}</select><select id="sdTee">${teeOpts(courses[0].id)}</select>
      <select id="sdGame"><option value="dogfight">Dogfight</option><option value="net_stroke">Net stroke play</option>
        <option value="gross_stroke">Gross stroke play</option><option value="stableford">Stableford</option></select>
      <button class="primary" id="sdAdd">Add date</button></div></div>` : ""}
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
    <div class="card scroll"><table><tr><th>When</th><th>Name</th><th class="hide-sm">Course</th><th>Status</th><th class="num">Registered</th><th></th></tr>
      ${rows || '<tr><td colspan="6" class="muted">No playing dates yet.</td></tr>'}</table></div>`;
  if (!admin) return;
  const pairTee = (c, t) => { if ($(c)) $(c).onchange = () => ($(t).innerHTML = teeOpts($(c).value)); };
  pairTee("#rsCourse", "#rsTee"); pairTee("#sdCourse", "#sdTee");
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
      competitions: [{ competition_type: $("#rsGame").value, is_money_game: true }] } });
    toast(`Created ${r.events_created} playing dates`); go("schedule");
  });
  if ($("#sdAdd")) $("#sdAdd").onclick = guard(async () => {
    if (!$("#sdStart").value) throw new Error("Choose a date and time");
    await api(`/api/organizations/${S.org}/events`, { method: "POST", json: {
      name: $("#sdName").value, start_at: $("#sdStart").value, course_id: Number($("#sdCourse").value), tee_id: Number($("#sdTee").value),
      competitions: [{ competition_type: $("#sdGame").value, is_money_game: true }] } });
    toast("Playing date added"); go("schedule");
  });
  v.querySelectorAll("[data-rssave]").forEach((b) => (b.onclick = guard(async () => {
    const id = b.dataset.rssave;
    const r = await api(`/api/schedules/${id}`, { method: "PATCH", json: {
      weekday: Number(v.querySelector(`[data-rsday="${id}"]`).value), start_time: v.querySelector(`[data-rstime="${id}"]`).value } });
    toast(`Moved ${r.dates_updated} upcoming dates`); go("schedule");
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
    tr.insertAdjacentHTML("afterend", `<tr class="editrow"><td colspan="6"><div class="row">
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

/* ---------------- Super Administrator ---------------- */
async function adminView(v) {
  if (!S.me.is_superadmin) return (v.innerHTML = '<div class="card">GolfLeagueIQ Super Administrator only.</div>');
  const orgs = await api("/api/admin/organizations");
  v.innerHTML = `<h2>GolfLeagueIQ administration</h2>
    <div class="card"><h3 style="margin-top:0">Create a league or group</h3><div class="row">
      <input id="alName" placeholder="League name">
      <select id="alKind"><option value="league">League</option><option value="group">Golf group</option><option value="association">Association</option></select>
      <select id="alPlan"><option value="golf_group">Golf Group (25)</option><option value="golf_league">Golf League (100)</option>
        <option value="golf_association" selected>Golf Association (200)</option></select></div>
      <p class="muted small" style="margin:.6rem 0 .3rem">League Administrator</p>
      <div class="row"><input id="alEmail" type="email" placeholder="Administrator email"><input id="alFirst" placeholder="First name">
        <input id="alLast" placeholder="Last name"><button class="primary" id="alCreate">Create league</button></div>
      <p class="muted small">If the email already has an account, that golfer is appointed. Otherwise a new account is created.</p></div>
    <h3>Leagues & League Administrators</h3>
    ${orgs.map((o) => `<div class="card">
      <div class="row"><b>${esc(o.name)}</b><span class="pill">${esc(o.kind)}</span><span class="muted small">${esc(o.plan)} · ${o.members}/${o.max_golfers} golfers</span>
        <button class="small" data-open="${o.id}">Open league</button></div>
      <table style="margin-top:.5rem"><tr><th>League Administrator</th><th>Email</th><th></th></tr>
        ${o.administrators.map((a) => `<tr><td>${esc(a.name)}</td><td>${esc(a.email || "")}</td>
          <td><button class="small" data-revoke="${o.id}:${a.golfer_id}" data-name="${esc(a.name)}">Remove administrator</button></td></tr>`).join("")
          || '<tr><td colspan="3" class="neg">No League Administrator assigned</td></tr>'}</table>
      <div class="row" style="margin-top:.5rem"><input data-ae="${o.id}" type="email" placeholder="Email">
        <input data-af="${o.id}" placeholder="First name"><input data-al="${o.id}" placeholder="Last name">
        <button data-add="${o.id}">Add League Administrator</button></div></div>`).join("") || '<div class="card">No leagues yet.</div>'}
    <h3>All golfers</h3>
    <div class="card"><div class="row"><input id="gq" placeholder="Search name or email"><button id="gqGo">Search</button></div><div id="gRes"></div></div>`;
  $("#alCreate").onclick = async () => {
    const email = $("#alEmail").value.trim();
    try {
      await api("/api/admin/organizations", { method: "POST", json: {
        name: $("#alName").value, kind: $("#alKind").value, plan: $("#alPlan").value,
        administrator: email ? { email, first_name: $("#alFirst").value || null, last_name: $("#alLast").value || null } : null } });
      toast("League created"); boot();
    } catch (e) { toast(e.message, true); }
  };
  v.querySelectorAll("[data-add]").forEach((b) => (b.onclick = async () => {
    const id = b.dataset.add, val = (k) => v.querySelector(`[data-${k}="${id}"]`).value.trim() || null;
    try { await api(`/api/admin/organizations/${id}/administrators`, { method: "POST", json: { email: val("ae"), first_name: val("af"), last_name: val("al") } });
      toast("League Administrator added"); go("admin"); } catch (e) { toast(e.message, true); }
  }));
  v.querySelectorAll("[data-revoke]").forEach((b) => (b.onclick = async () => {
    if (!confirm(`Remove ${b.dataset.name} as League Administrator? They stay on the roster as a player.`)) return;
    const [oid, gid] = b.dataset.revoke.split(":");
    try { await api(`/api/admin/organizations/${oid}/administrators/${gid}`, { method: "DELETE" }); go("admin"); }
    catch (e) { toast(e.message, true); }
  }));
  v.querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => {
    S.org = Number(b.dataset.open); localStorage.setItem("gliq_org", S.org); $("#orgSelect").value = S.org; go("roster");
  }));
  const search = async () => {
    const gs = await api(`/api/admin/golfers?q=${encodeURIComponent($("#gq").value)}`);
    $("#gRes").innerHTML = `<div class="scroll"><table><tr><th>Golfer</th><th>Email</th><th class="num">Index</th><th>Leagues</th><th></th></tr>
      ${gs.map((g) => `<tr><td>${esc(g.name)}${g.is_superadmin ? ' <span class="pill">Super Admin</span>' : ""}</td><td>${esc(g.email || "")}</td>
        <td class="num">${fmtHi(g.handicap_index)}</td><td class="small">${g.leagues.map((l) => esc(l.name) + (l.roles.includes("league_admin") ? " (admin)" : "")).join(", ")}</td>
        <td>${g.is_superadmin ? "" : `<button class="small" data-gdel="${g.id}" data-name="${esc(g.name)}">Delete account</button>`}</td></tr>`).join("")}</table></div>`;
    $("#gRes").querySelectorAll("[data-gdel]").forEach((b) => (b.onclick = async () => {
      if (!confirm(`Permanently delete ${b.dataset.name}'s account? Golfers with playing history cannot be deleted.`)) return;
      try { await api(`/api/admin/golfers/${b.dataset.gdel}`, { method: "DELETE" }); toast("Deleted"); search(); }
      catch (e) { toast(e.message, true); }
    }));
  };
  $("#gqGo").onclick = () => search().catch((e) => toast(e.message, true));
}

const VIEWS = { home: homeView, roster: rosterView, schedule: scheduleView, day: dayView, score: scoreView, board: boardView, rules: rulesView, admin: adminView };
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
boot();

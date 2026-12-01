/* Basil & Brass RSVP Desk — talks only to the real /api. All dynamic text goes through esc(). */
"use strict";
const $ = (s, r = document) => r.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (iso) => iso ? new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: true }) + " IST" : "—";
const view = $("#view");
let CONFIG = {}, timer = null, tokenPrompted = false;

/* ---------- api ---------- */
async function api(path, opts = {}) {
  const headers = Object.assign({}, opts.headers || {});
  const tok = sessionStorageGet("bb_token");
  if (tok) headers["Authorization"] = "Bearer " + tok;
  const res = await fetch("/api" + path, Object.assign({}, opts, { headers }));
  if (res.status === 401 && !tokenPrompted) {
    tokenPrompted = true;
    const t = prompt("This deployment requires an access token:");
    if (t) { sessionStorageSet("bb_token", t); tokenPrompted = false; return api(path, opts); }
  }
  const ct = res.headers.get("content-type") || "";
  const body = ct.includes("json") ? await res.json() : await res.text();
  if (!res.ok && !(body && body.validation)) {
    const msg = body && body.error ? body.error.message : (body && body.detail) || res.statusText;
    const e = new Error(msg); e.status = res.status; e.body = body; throw e;
  }
  return { status: res.status, body };
}
function sessionStorageGet(k) { try { return sessionStorage.getItem(k); } catch { return null; } }
function sessionStorageSet(k, v) { try { sessionStorage.setItem(k, v); } catch { /* private mode */ } }
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast._t); toast._t = setTimeout(() => t.hidden = true, 3800); }
function modal(html) { $("#modalBody").innerHTML = html; $("#modal").hidden = false; $("#modalClose").focus(); }
const closeModal = () => { $("#modal").hidden = true; $("#modalBody").innerHTML = ""; };
$("#modalClose").onclick = closeModal;
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

/* ---------- small renderers ---------- */
const STATUS_CLS = { ATTENDING: "p-ok", CONFIRMED: "p-ok", DECLINED: "p-mute", WAITLISTED: "p-warn", NO_REPLY: "p-bad", INVITED: "p-info", MAYBE: "p-warn", CLARIFICATION_PENDING: "p-warn",
  ACTIVE: "p-ok", COMPLETED: "p-mute", DRAFT: "p-info", SENT: "p-ok", SIMULATED: "p-info", FAILED: "p-bad", RECEIVED: "p-ok", UNMATCHED: "p-bad", LATE: "p-warn", IGNORED: "p-mute", QUEUED: "p-info" };
const pill = (s) => `<span class="pill ${STATUS_CLS[s] || "p-mute"}">${esc(String(s).replace(/_/g, " "))}</span>`;
const stat = (n, l, d = "", cls = "") => `<div class="card stat ${cls}"><div class="n">${esc(n)}</div><div class="l">${esc(l)}</div>${d ? `<div class="d">${esc(d)}</div>` : ""}</div>`;
const bar = (used, cap) => { const p = Math.min(100, cap ? Math.round(100 * used / cap) : 0); return `<div class="bar ${used >= cap ? "full" : ""}" role="progressbar" aria-valuenow="${used}" aria-valuemax="${cap}" aria-label="Seats used"><i style="width:${p}%"></i></div>`; };
const empty = (t) => `<div class="empty">${esc(t)}</div>`;
const countdown = (s) => s == null ? "" : s <= 0 ? "closing…" : `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s left`;

/* ---------- routing ---------- */
const panel = $("#panel");
function route() {
  clearInterval(timer);
  const h = location.hash.replace(/^#/, "") || "/";
  const parts = h.split("/").filter(Boolean);
  const open = parts.length > 0;
  panel.hidden = !open;
  document.documentElement.classList.toggle("panel-open", open);
  if (!open) { view.innerHTML = ""; markNav(null); return; }          // "#/" = the lantern scene only
  panel.scrollTop = 0;
  if (parts[0] === "e" && parts[1]) {
    const code = decodeURIComponent(parts[1]);
    sessionStorageSet("bb_last_event", code);
    markNav(parts[2] || "overview");
    loadNav();
    const tab = parts[2] || "overview";
    return ({ overview, guests, emails, report, audit }[tab] || overview)(code);
  }
  loadNav();
  if (parts[0] === "create") { markNav("create"); return createEvent(); }
  if (parts[0] === "events") { markNav("events"); return dashboard(); }
  view.innerHTML = empty("Page not found.");
}
function markNav(tab) {
  document.querySelectorAll(".nav a").forEach((a) => a.classList.toggle("on", a.dataset.act === (tab === "overview" ? "events" : tab)));
}
// nav words that need an event (guests/emails/report/audit) open the event you were last looking at
async function currentEvent() {
  const m = location.hash.match(/^#\/e\/([^/]+)/);
  if (m) return decodeURIComponent(m[1]);
  const last = sessionStorageGet("bb_last_event");
  try {
    const list = (await api("/events")).body;
    if (last && list.some((e) => e.event_code === last)) return last;
    return list.length ? list[0].event_code : null;
  } catch { return last; }
}
document.querySelectorAll(".nav a").forEach((a) => a.addEventListener("click", async (ev) => {
  const act = a.dataset.act;
  if (act === "events" || act === "create") return;                  // plain hash links
  ev.preventDefault();
  const code = await currentEvent();
  if (!code) { toast("Create an event first"); location.hash = "#/create"; return; }
  location.hash = "#/e/" + encodeURIComponent(code) + (act === "guests" || act === "emails" || act === "report" || act === "audit" ? "/" + act : "");
}));
window.addEventListener("hashchange", route);

async function loadNav() {
  try {
    const { body } = await api("/events");
    $("#navEvents").innerHTML = body.length ? body.map((e) => `<a href="#/e/${encodeURIComponent(e.event_code)}">${esc(e.event_code)} · ${esc(e.name)}</a>`).join("") : `<div class="muted small" style="padding:0 10px">No events yet</div>`;
  } catch { /* ignore */ }
}
function live(fn, ms = 5000) { timer = setInterval(() => fn().catch(() => {}), ms); }

/* ---------- Screen 1: dashboard ---------- */
async function dashboard() {
  const render = async () => {
    const { body: d } = await api("/dashboard");
    view.innerHTML = `
      <div class="head"><div><h1>Dashboard</h1><div class="sub">Every event, every guest, straight from the database.</div></div><a class="btn primary" href="#/create">Create event</a></div>
      <div class="grid">
        ${stat(d.total_events, "Total events")}${stat(d.active_events, "Active events")}${stat(d.completed_events, "Completed events")}${stat(d.total_guests, "Total guests invited")}
        ${stat(d.confirmed_attendance, "Confirmed attendance", "including plus-ones", "accent")}${stat(d.pending_responses, "Pending responses", "active events only")}
        ${stat(d.waitlisted_guests, "Waitlisted guests")}${stat(d.attention.length, "Events requiring attention", "", d.attention.length ? "warn" : "")}
      </div>
      <div class="section"><h2>Requiring attention</h2>${d.attention.length ? d.attention.map((a) => `<div class="banner b-warn"><a href="#/e/${encodeURIComponent(a.event_code)}"><b>${esc(a.event_code)} · ${esc(a.name)}</b></a><ul style="margin:6px 0 0 18px;padding:0">${a.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></div>`).join("") : empty("Nothing needs your attention right now.")}</div>
      <div class="section"><h2>Events</h2>${d.events.length ? `<div class="tw"><table><thead><tr><th>Event</th><th>Status</th><th>Capacity</th><th>Invited</th><th>Headcount</th><th>Pending</th><th>Waitlist</th><th>Closes</th></tr></thead><tbody>${d.events.map((e) => `
        <tr class="click" tabindex="0" data-go="${esc(e.event_code)}"><td><b>${esc(e.name)}</b><div class="muted small">${esc(e.event_code)}</div></td><td>${pill(e.status)}</td><td>${e.venue_capacity}</td><td>${e.counts.invited}</td><td>${e.counts.headcount}</td><td>${e.counts.pending}</td><td>${e.counts.waitlisted}</td><td class="small">${e.status === "ACTIVE" ? esc(countdown(e.seconds_remaining)) : esc(e.closes_at_ist)}</td></tr>`).join("")}</tbody></table></div>` : empty("No events yet. Upload a guest list to begin.")}</div>`;
    view.querySelectorAll("[data-go]").forEach((r) => { const go = () => location.hash = "#/e/" + encodeURIComponent(r.dataset.go); r.onclick = go; r.onkeydown = (e) => e.key === "Enter" && go(); });
  };
  await render(); live(render);
}

/* ---------- Screen 2: create event ---------- */
function createEvent() {
  view.innerHTML = `
    <div class="head"><div><h1>Create event</h1><div class="sub">Upload the Basil &amp; Brass workbook (sheets <b>Guests</b> and <b>Event</b>). The whole file is checked before anything is sent.</div></div>
      <a class="btn" href="/samples/BasilBrass_Input_Template.xlsx" download>Download template</a></div>
    <label class="drop" id="drop" for="file"><b>Drop the .xlsx here</b><div class="muted small" style="margin:6px 0 12px">or choose a file</div><input type="file" id="file" accept=".xlsx,.xlsm"></label>
    <div id="result"></div>`;
  const drop = $("#drop"), input = $("#file");
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => { if (e.dataTransfer.files[0]) handle(e.dataTransfer.files[0]); });
  input.onchange = () => input.files[0] && handle(input.files[0]);

  async function handle(file) {
    const out = $("#result");
    out.innerHTML = `<div class="banner b-info">Validating <b>${esc(file.name)}</b>…</div>`;
    const fd = new FormData(); fd.append("file", file);
    let v;
    try { v = (await api("/uploads/validate", { method: "POST", body: fd })).body; } catch (e) { out.innerHTML = `<div class="banner b-bad">${esc(e.message)}</div>`; return; }
    if (!v.ok) {
      // Re-submit to the create endpoint: it rejects the file again and (when the host address is readable) emails the host what is wrong.
      let notified = false;
      try { const fd2 = new FormData(); fd2.append("file", file); const r = await api("/events", { method: "POST", body: fd2 }); notified = !!(r.body && r.body.host_notified); } catch { /* shown below anyway */ }
      out.innerHTML = `<div class="banner b-bad"><b>This file cannot be used — ${v.errors.length} problem${v.errors.length === 1 ? "" : "s"} found.</b> Nothing was sent to any guest. Fix the file and upload it again.${notified ? ` The host (${esc(v.host_email_hint)}) has been emailed the same list.` : ""}</div>
        <div class="tw"><table><thead><tr><th>Sheet</th><th>Row</th><th>Column</th><th>Problem</th></tr></thead><tbody>${v.errors.map((e) => `<tr><td>${esc(e.sheet || "File")}</td><td>${e.row ?? "—"}</td><td>${esc(e.column || "—")}</td><td>${esc(e.message)}</td></tr>`).join("")}</tbody></table></div>
        <p><button id="again">Choose another file</button></p>`;
      $("#again").onclick = () => { input.value = ""; out.innerHTML = ""; input.click(); };
      return;
    }
    const ev = v.event;
    const canLive = !!CONFIG.live_available, liveDefault = !!CONFIG.live_default;
    const isLive = () => canLive && (liveDefault || !!($("#liveChk") && $("#liveChk").checked));
    out.innerHTML = `
      <div class="banner b-ok"><b>File is valid.</b> ${v.guest_count} guest${v.guest_count === 1 ? "" : "s"} (${v.vip_count} VIP). Review the details, then confirm.</div>
      ${v.warnings.length ? `<div class="banner b-warn"><b>Warnings</b><ul style="margin:6px 0 0 18px;padding:0">${v.warnings.map((w) => `<li>${esc(w.message)}</li>`).join("")}</ul></div>` : ""}
      <div class="section two"><div class="card"><h3>Event details</h3><table><tbody>
        <tr><th>Event ID</th><td>${esc(ev.event_code)}</td></tr><tr><th>Name</th><td>${esc(ev.name)}</td></tr><tr><th>Venue capacity</th><td>${ev.venue_capacity}</td></tr><tr><th>Host email</th><td>${esc(ev.host_email)}</td></tr>
        <tr><th>Reminder gap</th><td>${ev.reminder_gap_minutes} min (max 2 reminders)</td></tr><tr><th>RSVP window</th><td>${ev.rsvp_window_minutes} min after the first email</td></tr></tbody></table></div>
        <div class="card"><h3>What happens next</h3><p class="small">Each guest gets one personalised invitation. Replies are read automatically, non-responders are reminded, and when the window closes the host (${esc(ev.host_email)}) receives the final headcount. <b>The caterer is never contacted.</b></p>
        ${canLive && !liveDefault ? `<label class="check"><input type="checkbox" id="liveChk"><span><b>Send real emails</b> through ${esc(String(CONFIG.live_provider).toUpperCase())} to these ${v.guest_count} guests (max ${CONFIG.live_max_guests}). Leave unticked to simulate.</span></label>${CONFIG.live_requires_code ? `<input id="liveCode" type="password" placeholder="Access code for real emails" autocomplete="off" style="width:100%;margin-bottom:10px">` : ""}` : ""}
        <div class="banner b-info" id="modeBanner"></div>
        <button class="primary" id="confirm"></button></div></div>
      <div class="section"><h2>Guest list</h2><div class="tw"><table><thead><tr><th>Guest ID</th><th>Name</th><th>Email</th><th>VIP</th></tr></thead><tbody>${v.guests.map((g) => `<tr><td>${esc(g.guest_code)}</td><td>${esc(g.name)}</td><td>${esc(g.email)}</td><td>${g.is_vip ? '<span class="vip">VIP</span>' : "No"}</td></tr>`).join("")}</tbody></table></div></div>`;
    const paint = () => {
      const l = isLive();
      $("#modeBanner").className = "banner " + (l ? "b-bad" : "b-info");
      $("#modeBanner").textContent = l ? "REAL email: invitations will be sent to the guests' actual addresses." : "Simulation: emails are recorded as SIMULATED and nothing leaves the system.";
      $("#confirm").textContent = l ? "Confirm & send real invitations" : "Confirm & start (simulation)";
    };
    paint(); if ($("#liveChk")) $("#liveChk").onchange = paint;
    $("#confirm").onclick = async (e) => {
      const live = isLive();
      if (live && !confirm(`Send ${v.guest_count} real invitation emails now? This cannot be undone.`)) return;
      e.target.disabled = true;
      const fd3 = new FormData(); fd3.append("file", file); fd3.append("launch", "true");
      if (live) { fd3.append("live", "true"); if ($("#liveCode")) fd3.append("live_code", $("#liveCode").value); }
      try { const r = await api("/events", { method: "POST", body: fd3 }); toast("Event created"); location.hash = "#/e/" + encodeURIComponent(r.body.event_code); }
      catch (err) { e.target.disabled = false; out.insertAdjacentHTML("afterbegin", `<div class="banner b-bad">${esc(err.message)}</div>`); }
    };
  }
}

/* ---------- event shell ---------- */
function eventHead(e, tab) {
  const c = encodeURIComponent(e.event_code);
  const t = (id, label) => `<a href="#/e/${c}/${id === "overview" ? "" : id}" class="${tab === id ? "on" : ""}">${label}</a>`;
  return `<div class="head"><div><h1>${esc(e.name)}</h1><div class="sub">${esc(e.event_code)} · ${pill(e.status)} · capacity ${e.venue_capacity} · host ${esc(e.host_email)}${e.status === "ACTIVE" ? ` · <b>${esc(countdown(e.seconds_remaining))}</b>` : ""}</div></div></div>
    ${e.live ? `<div class="banner b-bad"><b>Live event.</b> Real emails are being sent to guests and replies are read from the connected mailbox.</div>` : `<div class="banner b-info"><b>Simulation mode.</b> No real email is sent; emails are recorded as SIMULATED. ${e.simulated_clock_offset_seconds ? `Event clock is advanced by ${Math.round(e.simulated_clock_offset_seconds / 60)} min.` : ""}</div>`}
    <div class="tabs">${t("overview", "Overview")}${t("guests", "Guests")}${t("emails", "Email activity")}${t("report", "Final report")}${t("audit", "Audit log")}</div>`;
}
async function getEvent(code) {
  try { return (await api("/events/" + encodeURIComponent(code))).body; }
  catch (e) { view.innerHTML = `<div class="banner b-bad">${esc(e.message)}</div><a href="#/events">Back to dashboard</a>`; throw e; }
}

/* ---------- Screen 3: overview ---------- */
async function overview(code) {
  let simState = { guest: "", text: "" };
  const render = async () => {
    const e = await getEvent(code); const c = e.counts;
    const keep = view.querySelector("#simBody") ? { guest: $("#simGuest")?.value, text: $("#simBody")?.value } : simState;
    simState = keep;
    view.innerHTML = eventHead(e, "overview") + `
      ${e.attention.length ? `<div class="banner b-warn"><b>Needs attention</b><ul style="margin:6px 0 0 18px;padding:0">${e.attention.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></div>` : ""}
      ${e.status === "DRAFT" ? `<div class="banner b-info">Invitations have not been sent yet. <button class="primary" id="launch">Send invitations</button></div>` : ""}
      <div class="grid">
        ${stat(e.venue_capacity, "Venue capacity")}${stat(c.invited, "Total invited")}${stat(c.attending_guests, "Total attending", "guests holding seats", "accent")}${stat(c.plus_ones, "Total plus-ones")}
        ${stat(c.headcount, "Headcount", `${c.seats_left} seat${c.seats_left === 1 ? "" : "s"} left`, "accent")}${stat(c.pending, "Pending responses")}
        ${stat(`${c.vip_attending + c.vip_declined + c.vip_waitlisted}/${c.vip_total}`, "VIP responses", `${c.vip_attending} attending · ${c.vip_pending} pending`)}${stat(c.waitlisted, "Waitlist", `${c.waitlisted_seats} seats requested`)}
      </div>
      <div class="card section"><div class="row" style="justify-content:space-between"><b>Seats</b><span class="muted small">${c.headcount} of ${e.venue_capacity} used · RSVP deadline ${esc(e.closes_at_ist)}</span></div><div style="margin-top:8px">${bar(c.headcount, e.venue_capacity)}</div></div>
      <div class="section"><h2>Breakdown</h2><div class="grid">${stat(c.declined, "Declined")}${stat(c.no_reply, "No reply / unclear")}${stat(c.do_not_contact, "Do-not-contact")}${stat(`${e.reminder_gap_minutes} min`, "Reminder gap", "max 2 reminders")}${stat(`${e.rsvp_window_minutes} min`, "RSVP window")}</div></div>
      ${!e.live && e.status === "ACTIVE" ? `<div class="card section"><h2>Simulation tools</h2><p class="small muted">Mock mode only. A simulated reply goes through exactly the same pipeline as a real inbound email (matching, AI interpretation, business rules).</p>
        <div class="two"><div><label class="small" for="simGuest">Guest</label><br><select id="simGuest"></select><br><label class="small" for="simBody" style="display:block;margin-top:8px">Reply text</label><textarea id="simBody" placeholder="e.g. Yes, I'll bring my wife. We are both vegetarian.">${esc(simState.text || "")}</textarea><button class="primary" id="simSend" style="margin-top:8px">Send simulated reply</button></div>
        <div><b>Advance event clock</b><p class="small muted">Runs the scheduler minute by minute, so reminders, the deadline, escalations and the final report happen as they would in real time.</p><div class="row"><button data-adv="5">+5 min</button><button data-adv="15">+15 min</button><button data-adv="${Math.max(1, Math.ceil((e.seconds_remaining || 60) / 60) + 1)}" id="advClose">Jump to window close</button></div></div></div></div>` : ""}`;
    $("#launch")?.addEventListener("click", async () => { try { await api(`/events/${encodeURIComponent(code)}/launch`, { method: "POST" }); toast("Invitations queued"); render(); } catch (er) { toast(er.message); } });
    if ($("#simGuest")) {
      const gs = (await api(`/events/${encodeURIComponent(code)}/guests`)).body.guests;
      $("#simGuest").innerHTML = gs.map((g) => `<option value="${esc(g.guest_code)}">${esc(g.guest_code)} · ${esc(g.name)} (${esc(g.status)})</option>`).join("");
      if (simState.guest) $("#simGuest").value = simState.guest;
      $("#simSend").onclick = async () => {
        const body = $("#simBody").value.trim(); if (!body) return toast("Type a reply first");
        try { const r = (await api(`/events/${encodeURIComponent(code)}/simulate-reply`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ guest_code: $("#simGuest").value, body }) })).body;
          toast(r.outcome || r.note || r.status); $("#simBody").value = ""; simState.text = ""; render(); } catch (er) { toast(er.message); }
      };
      view.querySelectorAll("[data-adv]").forEach((b) => b.onclick = async () => {
        b.disabled = true; toast("Advancing the clock…");
        try { await api(`/events/${encodeURIComponent(code)}/advance-clock`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ minutes: Number(b.dataset.adv) }) }); } catch (er) { toast(er.message); }
        $("#toast").hidden = true; render();
      });
    }
  };
  await render(); live(async () => { if (document.activeElement && ["simBody", "simGuest"].includes(document.activeElement.id)) return; await render(); });
}

/* ---------- Screen 4: guests ---------- */
async function guests(code) {
  const e = await getEvent(code);
  view.innerHTML = eventHead(e, "guests") + `<div class="row" style="margin-bottom:12px"><input id="q" type="search" placeholder="Search name, email or ID" aria-label="Search guests" style="min-width:240px"><select id="st" aria-label="Filter by status"><option value="">All statuses</option>${["INVITED", "ATTENDING", "CONFIRMED", "DECLINED", "MAYBE", "CLARIFICATION_PENDING", "WAITLISTED", "NO_REPLY"].map((s) => `<option>${s}</option>`).join("")}</select><span class="muted small" id="cnt"></span></div><div id="tbl"></div>`;
  const load = async () => {
    const q = $("#q").value, st = $("#st").value;
    const d = (await api(`/events/${encodeURIComponent(code)}/guests?q=${encodeURIComponent(q)}&status=${st}`)).body;
    $("#cnt").textContent = `${d.guests.length} of ${d.total}`;
    $("#tbl").innerHTML = d.guests.length ? `<div class="tw"><table style="min-width:980px"><thead><tr><th>ID</th><th>Name</th><th>Email</th><th>RSVP</th><th>Plus-ones</th><th>Dietary</th><th>Last response</th><th>Last email</th></tr></thead><tbody>${d.guests.map((g) => `
      <tr class="click" tabindex="0" data-g="${esc(g.guest_code)}"><td>${esc(g.guest_code)}</td><td>${esc(g.name)}${g.vip ? '<span class="vip">VIP</span>' : ""}${g.do_not_contact ? ' <span class="pill p-bad" title="Asked not to be contacted">DNC</span>' : ""}</td><td class="small">${esc(g.email)}</td>
      <td>${pill(g.status)}${g.status === "WAITLISTED" ? `<div class="small muted">party of ${g.party_size}</div>` : ""}</td><td>${g.plus_ones}</td><td class="small">${g.dietary.length ? g.dietary.map((x) => esc(x.label) + (x.persons ? ` ×${x.persons}` : " (all)")).join(", ") : "—"}</td>
      <td class="small">${g.last_reply ? `“${esc(g.last_reply.slice(0, 70))}${g.last_reply.length > 70 ? "…" : ""}”<div class="muted">${esc(fmt(g.last_reply_at))}</div>` : "—"}</td>
      <td class="small">${g.last_email_kind ? `${esc(g.last_email_kind.toLowerCase())}<div class="muted">${esc(fmt(g.last_email_at))}</div>` : "—"}</td></tr>`).join("")}</tbody></table></div>` : empty("No guests match.");
    view.querySelectorAll("[data-g]").forEach((r) => { const open = () => guestModal(code, r.dataset.g); r.onclick = open; r.onkeydown = (ev) => ev.key === "Enter" && open(); });
  };
  let t; $("#q").oninput = () => { clearTimeout(t); t = setTimeout(load, 200); }; $("#st").onchange = load;
  await load(); live(async () => { if (document.activeElement?.id !== "q") await load(); }, 6000);
}
async function guestModal(code, gc) {
  const d = (await api(`/events/${encodeURIComponent(code)}/guests/${encodeURIComponent(gc)}`)).body, g = d.guest;
  modal(`<h2 id="modalTitle">${esc(g.guest_code)} · ${esc(g.name)} ${g.vip ? '<span class="vip">VIP</span>' : ""}</h2><p class="muted">${esc(g.email)} · ${pill(g.status)} · party of ${g.party_size} · reminders sent ${g.reminders_sent}/2 · clarification ${g.clarification_sent ? "sent" : "not sent"}${g.do_not_contact ? " · <b>do-not-contact</b>" : ""}</p>
    ${g.status_reason ? `<div class="banner b-info">${esc(g.status_reason)}</div>` : ""}${g.waitlist_reason ? `<div class="banner b-warn">Waitlist reason: ${esc(g.waitlist_reason)}</div>` : ""}
    <h3>What the AI extracted</h3>${d.responses.length ? d.responses.map((r) => `<div class="card" style="margin-bottom:8px"><div class="small muted">${esc(fmt(r.received_at))} · ${esc(r.interpreter)} · confidence ${r.confidence} · decision ${esc(r.decision)}</div><pre class="mail" style="margin:8px 0">${esc(JSON.stringify(r.extraction, null, 2))}</pre><div class="small"><b>Effect:</b> ${esc(r.outcome)}</div></div>`).join("") : '<p class="muted">No replies yet.</p>'}
    <h3>Messages</h3>${d.emails.map((m) => `<details><summary>${esc(m.direction)} · ${esc(m.kind)} · ${pill(m.status)} · ${esc(m.subject)}</summary><pre class="mail">${esc(m.body)}</pre></details>`).join("") || '<p class="muted">None.</p>'}
    <h3 style="margin-top:14px">Audit trail</h3><div class="tw"><table><tbody>${d.audit.map((a) => `<tr><td class="small nowrap">${esc(fmt(a.at))}</td><td class="small">${esc(a.actor)}</td><td class="small"><b>${esc(a.action)}</b> ${esc(summ(a.detail))}</td></tr>`).join("")}</tbody></table></div>`);
}
const summ = (o) => { try { return JSON.stringify(o).slice(0, 300); } catch { return ""; } };

/* ---------- Screen 5: email activity ---------- */
async function emails(code) {
  const e = await getEvent(code);
  const kinds = ["", "INVITATION", "REMINDER", "CLARIFICATION", "REPLY", "WAITLIST", "ESCALATION", "FINAL_REPORT"];
  view.innerHTML = eventHead(e, "emails") + `<div class="row" style="margin-bottom:12px" id="chips">${kinds.map((k) => `<button data-k="${k}">${k ? k.replace("_", " ").toLowerCase() : "all"}</button>`).join("")}<span class="muted small" id="queue"></span></div><div id="tbl"></div>`;
  let kind = "";
  const load = async () => {
    const d = (await api(`/events/${encodeURIComponent(code)}/emails?kind=${kind}`)).body;
    $("#queue").textContent = "Queue: " + (Object.entries(d.queue).map(([k, v]) => `${v} ${k.toLowerCase()}`).join(", ") || "empty");
    $("#tbl").innerHTML = d.emails.length ? `<div class="tw"><table style="min-width:860px"><thead><tr><th>Time</th><th>Dir</th><th>Type</th><th>Status</th><th>Guest</th><th>To / From</th><th>Subject</th></tr></thead><tbody>${d.emails.map((m) => `
      <tr><td class="small nowrap">${esc(fmt(m.at))}</td><td>${esc(m.direction)}</td><td>${esc(m.kind.replace("_", " ").toLowerCase())}</td><td>${pill(m.status)}${m.simulated ? '<div class="small muted">not actually sent</div>' : ""}</td><td>${esc(m.guest_code || "—")}</td><td class="small">${esc(m.direction === "OUT" ? m.to : m.from)}</td>
      <td><details><summary>${esc(m.subject || "(no subject)")}</summary><pre class="mail">${esc(m.body)}</pre>${m.note ? `<div class="small muted">${esc(m.note)}</div>` : ""}${m.error ? `<div class="small" style="color:var(--bad)">${esc(m.error)}</div>` : ""}</details></td></tr>`).join("")}</tbody></table></div>` : empty("No emails yet.");
  };
  $("#chips").onclick = (ev) => { if (ev.target.dataset.k !== undefined) { kind = ev.target.dataset.k; load(); } };
  await load(); live(load, 6000);
}

/* ---------- Screen 6: final report ---------- */
async function report(code) {
  const e = await getEvent(code);
  const render = async () => {
    const { body: r } = await api(`/events/${encodeURIComponent(code)}/report`); const R = r.report, t = R.totals, cap = R.capacity;
    const c = encodeURIComponent(code);
    view.innerHTML = eventHead(e, "report") + (r.final ? `<div class="banner b-ok"><b>Final.</b> This report was generated from the persisted database when the window closed and emailed to the host only.</div>` : `<div class="banner b-warn"><b>Provisional preview.</b> The RSVP window is still open; the final headcount is only issued when it closes.</div>`) + `
      <div class="row" style="margin-bottom:14px"><a class="btn" href="/api/events/${c}/report.csv" download>Download CSV</a><a class="btn" href="/api/events/${c}/report.txt" download>Download text</a></div>
      <div class="grid">${stat(t.headcount, "Total headcount", "including plus-ones", "accent")}${stat(t.attending_guests, "Attending guests")}${stat(t.additional_attendees, "Additional attendees")}${stat(t.declined, "Declined")}${stat(t.waitlisted, "Waitlisted")}${stat(t.no_reply, "No reply")}${stat(cap.utilisation_pct + "%", "Capacity utilisation", `${cap.used} of ${cap.capacity} seats`)}</div>
      <div class="card section">${bar(cap.used, cap.capacity)}</div>
      <div class="section two"><div><h2>Guest by guest</h2><div class="tw"><table><thead><tr><th>Guest</th><th>Status</th><th class="right">Party</th></tr></thead><tbody>${R.lines.map((l) => `<tr><td>${esc(l.guest_code)} · ${esc(l.name)}${l.vip ? '<span class="vip">VIP</span>' : ""}</td><td>${pill(l.status)}${l.raw_status !== l.status && !R.provisional ? "" : ""}</td><td class="right">${l.party_size}</td></tr>`).join("")}</tbody></table></div></div>
      <div><h2>Dietary summary</h2><p class="small muted">Confirmed attendees only. A person with two requirements appears under both.</p>${Object.keys(R.dietary_counts).length ? `<table><tbody>${Object.entries(R.dietary_counts).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="right"><b>${v}</b></td></tr>`).join("")}</tbody></table>` : empty("No dietary requirements reported.")}
        ${R.dietary_detail.length ? `<details style="margin-top:10px"><summary>Guest-level dietary detail</summary><table><tbody>${R.dietary_detail.map((d) => `<tr><td>${esc(d.guest_code)} · ${esc(d.name)}</td><td class="small">${d.requirements.map((x) => esc(x.label) + " ×" + x.persons).join(", ")}<div class="muted">${esc(d.requirements.map((x) => x.raw).filter(Boolean).join(" / "))}</div></td></tr>`).join("")}</tbody></table></details>` : ""}</div></div>
      <div class="section two"><div><h2>Waitlist</h2>${R.waitlist.length ? `<table><tbody>${R.waitlist.map((w) => `<tr><td>${esc(w.guest_code)} · ${esc(w.name)}${w.vip ? '<span class="vip">VIP</span>' : ""}<div class="small muted">${esc(w.reason)}</div></td></tr>`).join("")}</tbody></table>` : empty("Nobody is waitlisted.")}</div>
      <div><h2>VIP exceptions</h2>${R.vip_escalations.length || R.vip_waitlisted.length ? `<table><tbody>${R.vip_escalations.map((x) => `<tr><td><span class="pill p-bad">ESCALATION</span> ${esc(x.guest_code)} · ${esc(x.name)}<div class="small muted">${esc(x.reason)}</div></td></tr>`).join("")}${R.vip_waitlisted.map((x) => `<tr><td><span class="pill p-warn">WAITLISTED VIP</span> ${esc(x.guest_code)} · ${esc(x.name)}<div class="small muted">${esc(x.reason)}</div></td></tr>`).join("")}</tbody></table>` : empty("No VIP exceptions.")}</div></div>
      ${R.late_replies.length ? `<div class="section"><h2>Late replies (not counted)</h2><table><tbody>${R.late_replies.map((l) => `<tr><td>${esc(l.guest_code)}</td><td>${esc(l.from)}</td><td class="small">${esc(fmt(l.received_at))}</td></tr>`).join("")}</tbody></table></div>` : ""}
      ${r.emailed_text ? `<div class="section"><h2>Email sent to the host</h2><pre class="mail">${esc(r.emailed_text)}</pre></div>` : ""}`;
  };
  await render(); live(render, 8000);
}

/* ---------- audit / activity log ---------- */
async function audit(code) {
  const e = await getEvent(code);
  const render = async () => {
    const d = (await api(`/events/${encodeURIComponent(code)}/audit`)).body;
    view.innerHTML = eventHead(e, "audit") + `<p class="muted small">Every decision the system made: who was invited, what was sent, what the AI extracted, state changes, waitlisting and escalations.</p>` +
      (d.entries.length ? `<div class="tw"><table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Detail</th></tr></thead><tbody>${d.entries.map((a) => `<tr><td class="small nowrap">${esc(fmt(a.at))}</td><td>${esc(a.actor)}</td><td><b class="small">${esc(a.action)}</b></td><td class="small" style="word-break:break-word">${esc(summ(a.detail))}</td></tr>`).join("")}</tbody></table></div>` : empty("No activity yet."));
  };
  await render(); live(render, 8000);
}

/* ---------- boot ---------- */
(async function boot() {
  try {
    CONFIG = (await api("/config")).body;
    $("#modeBadge").innerHTML = `<b>${CONFIG.live_available ? "Real email ready" : "Simulation"}</b>${CONFIG.live_available ? "opt in per event" : "no real email is sent"} · ${esc(CONFIG.interpreter)}${CONFIG.ephemeral_storage ? ` · <span style="color:var(--bad)">temporary storage</span>` : ""}`;
  } catch { $("#modeBadge").textContent = "API unreachable"; }
  route();
})();

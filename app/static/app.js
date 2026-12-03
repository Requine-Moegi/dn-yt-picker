"use strict";
const params = new URLSearchParams(location.search);
if (params.get("t")) { sessionStorage.setItem("tok", params.get("t")); history.replaceState(null, "", "/"); }
const TOKEN = sessionStorage.getItem("tok") || "";
let S = null, lastJson = "", sel = null, filterText = "", filterKind = "all", openEmbed = null, polling = null;

const $ = (id) => document.getElementById(id);
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") e.className = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, ""); else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
async function api(path, body) {
  const r = await fetch(path, { method: body === undefined ? "GET" : "POST", headers: { "X-Token": TOKEN, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: "bad answer" }));
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
function toast(msg, err) { const t = $("toast"); t.textContent = msg; t.className = err ? "err" : ""; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => t.hidden = true, err ? 9000 : 3500); }
async function act(path, body, ok) { try { const r = await api(path, body); if (ok) toast(typeof ok === "function" ? ok(r) : ok); await refresh(true); return r; } catch (e) { toast(e.message, true); await refresh(true); } }
const dur = (s) => s || s === 0 ? Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0") : "?";

function entryProgress(e) {
  const n = e.tracks.length, picked = e.tracks.filter(t => t.state.pick).length, done = e.tracks.filter(t => t.state.status === "done").length;
  return { n, picked, done };
}
function entryDone(e) { const p = entryProgress(e); return p.n > 0 && p.done === p.n; }


function showBanner() {
  const b = $("banner"); if (!b || !S) return;
  const dn = S.dn || {};
  if (dn.fetching && !S.order.length) {
    b.hidden = false; b.className = "banner"; b.textContent = "Loading the Wanted list from DroppedNeedle…";
    return;
  }
  if (dn.last_error) {
    b.hidden = false; b.className = "banner err";
    b.textContent = dn.last_error + (dn.configured ? "" : " Open Settings to enter your admin login.");
    return;
  }
  if (!dn.configured && !S.order.length) {
    b.hidden = false; b.className = "banner";
    b.textContent = "First time: open Settings, enter your DroppedNeedle admin username and password, then Save and load list.";
    return;
  }
  b.hidden = true; b.textContent = "";
}
async function refresh(force) {
  let st;
  try { st = await api("/api/state"); } catch (e) { $("ver").textContent = "disconnected: " + e.message; return; }
  const j = JSON.stringify(st);
  S = st; $("ver").textContent = "v" + (st.version || "") + " · yt-dlp " + st.ytdlp; showBanner();
  if (j !== lastJson || force) {
    lastJson = j;
    const ae = document.activeElement;
    if (!(ae && ae.tagName === "INPUT" && ae.closest("#detail"))) render();
  }
  clearTimeout(polling); polling = setTimeout(refresh, st.busy ? 1200 : 4000);
}

function render() { renderList(); renderDetail(); }

function renderList() {
  const box = $("list"); box.replaceChildren();
  const q = filterText.toLowerCase();
  for (const id of S.order) {
    const e = S.entries[id];
    if (filterKind === "album" && e.type !== "album") continue;
    if (filterKind === "single" && e.type !== "single") continue;
    if (filterKind === "todo" && entryDone(e)) continue;
    if (q && !(e.artist + " " + e.album + " " + e.title).toLowerCase().includes(q)) continue;
    const p = entryProgress(e);
    box.append(h("div", { class: "item" + (id === sel ? " sel" : ""), onclick: () => { sel = id; openEmbed = null; render(); } },
      h("div", { class: "t" }, e.type === "single" ? e.title : e.album || e.title),
      h("div", { class: "s" }, e.artist + " · " + (e.type === "single" ? "song" : "album") + " · " + (p.n ? `${p.done}/${p.n} done, ${p.picked} picked` : "no track list"))));
  }
  if (!box.children.length) box.append(h("p", { class: "muted" }, S.order.length ? "Nothing matches the filter." : "No items yet."));
}

function candRow(e, ti, c, picked) {
  const t = e.tracks[ti], exp = t.length_seconds;
  const d = c.duration, diff = exp && d ? d - exp : null;
  const dcls = diff == null ? "" : Math.abs(diff) <= 3 ? "good" : Math.abs(diff) <= 15 ? "warn" : "bad";
  return h("div", { class: "cand" + (picked ? " pick" : "") },
    h("input", { type: "radio", name: `p-${ti}`, checked: picked, onchange: () => act("/api/pick", { entry: e.id, track: ti, id: c.id }) }),
    h("img", { src: `https://i.ytimg.com/vi/${encodeURIComponent(c.id)}/mqdefault.jpg`, loading: "lazy", alt: "" }),
    h("div", { class: "meta" },
      h("div", { class: "ct" }, c.title),
      h("div", { class: "cs" }, c.channel + " · ", h("span", { class: dcls }, dur(d) + (diff != null ? ` (${diff > 0 ? "+" : ""}${diff}s)` : "")),
        c.views ? ` · ${Number(c.views).toLocaleString()} views` : "", ` · ${c.source} · score ${c.score ?? "-"}`)),
    h("div", { class: "acts" },
      h("button", { onclick: () => { openEmbed = openEmbed === `${ti}:${c.id}` ? null : `${ti}:${c.id}`; renderDetail(); } }, "Play here"),
      S.mpv ? h("button", { onclick: () => act("/api/preview", { url: c.url }) }, "Play in mpv") : null,
      h("a", { href: c.url, target: "_blank", rel: "noopener" }, h("button", {}, "Open on YouTube"))));
}

function trackBlock(e, ti) {
  const t = e.tracks[ti], s = t.state || {};
  const status = s.status === "done" ? "done" : s.status === "error" ? "error" : s.pick ? "picked" : s.status || "";
  const q = h("input", { placeholder: "search text", value: s.query || `${e.artist} ${t.title}`.trim() });
  const link = h("input", { placeholder: "…or paste a YouTube / YouTube Music link for this song" });
  const wrap = h("div", { class: "track" + (s.status === "done" ? " done" : "") },
    h("div", { class: "thead" },
      h("span", { class: "tno" }, t.disc > 1 ? `${t.disc}-` : "", t.no ?? ti + 1),
      h("span", { class: "ttitle" }, t.title || "(untitled)"), h("span", { class: "muted" }, dur(t.length_seconds)),
      status ? h("span", { class: "chipst " + status }, status === "picked" ? "picked" : status + (s.progress ? ": " + s.progress : "")) : null,
      s.pick && status !== "done" ? h("button", { onclick: () => act("/api/pick", { entry: e.id, track: ti, id: null }) }, "Clear pick") : null),
    s.error ? h("div", { class: "bad" }, s.error) : null, s.warning ? h("div", { class: "warn" }, s.warning) : null,
    s.file ? h("div", { class: "path" }, s.file) : null,
    h("div", { class: "row" }, q, h("button", { onclick: () => act("/api/search", { entry: e.id, track: ti, query: q.value }) }, s.cands ? "Search again" : "Search"),
      link, h("button", { onclick: () => link.value.trim() && act("/api/paste", { entry: e.id, track: ti, url: link.value }, "Link added and picked") }, "Use link")));
  if (s.cands && s.cands.length) {
    const box = h("div", { class: "cands" });
    for (const c of s.cands) {
      box.append(candRow(e, ti, c, s.pick && s.pick.id === c.id));
      if (openEmbed === `${ti}:${c.id}`) box.append(h("iframe", { src: `https://www.youtube-nocookie.com/embed/${encodeURIComponent(c.id)}?autoplay=1`, allow: "autoplay; encrypted-media", allowfullscreen: true }));
    }
    wrap.append(box);
  } else if (s.status === "none") wrap.append(h("div", { class: "muted" }, "No results. Edit the search text or paste a link."));
  return wrap;
}

function renderDetail() {
  const d = $("detail");
  const e = sel && S.entries[sel];
  if (!e) {
    let msg = "Pick an item on the left.";
    if (!S.order.length) {
      if (S.dn && S.dn.fetching) msg = "Loading the Wanted list from DroppedNeedle…";
      else if (S.dn && S.dn.configured) msg = "No wanted albums just now. Press Refresh list if that seems wrong.";
      else msg = "Enter your DroppedNeedle admin username and password in Settings, then press Save and load list.";
    }
    d.replaceChildren(h("p", { class: "muted pad" }, msg));
    return;
  }
  const p = entryProgress(e);
  const needDl = e.tracks.filter(t => t.state.pick && t.state.status !== "done").length;
  const pl = h("input", { placeholder: "playlist link (an album playlist on YouTube / YouTube Music)" });
  const kids = [
    h("h2", {}, e.artist + " — " + (e.type === "single" ? e.title : e.album)),
    h("div", { class: "muted" }, `${e.type === "single" ? "Song" : "Album"}${e.year ? " · " + e.year : ""}${e.status ? " · DN status: " + e.status : ""}${e.requested_by ? " · requested by " + e.requested_by : ""}`),
    e.last_error ? h("div", { class: "muted" }, "DN said: " + e.last_error) : null,
  ];
  const bar = h("div", { class: "bar" });
  if (!e.tracks.length) bar.append(h("button", { class: "primary", onclick: () => act("/api/musicbrainz-tracks", { entry: e.id }, r => `${r.tracks} tracks loaded`) }, "Get track list from MusicBrainz"));
  else {
    bar.append(h("button", { onclick: () => act("/api/search", { entry: e.id }, r => `Searching ${r.queued} tracks…`) }, "Search all tracks"),
      h("button", { onclick: autoPick }, "Pick top match for the unpicked"),
      h("button", { class: "primary", disabled: !e.tracks.some(t => t.state.pick), onclick: () => act("/api/download", { entry: e.id }, "Downloading a zip of the picked tracks") }, "Download picked as zip"));
  }
  bar.append(h("button", { onclick: () => confirm("Remove this item from the app's list? A zip already made stays in the zips folder.") && act("/api/remove", { entries: [e.id] }).then(() => { sel = null; render(); }) }, "Remove from list"));
  kids.push(bar);
  if (e.tracks.length > 1) kids.push(h("div", { class: "row" }, pl, h("button", { onclick: () => pl.value.trim() && act("/api/playlist", { entry: e.id, url: pl.value }, r => `Loaded ${r.entries} playlist entries as candidates`) }, "Load playlist as candidates")));
  if (e.zip) kids.push(h("div", { class: "zipbox" }, "Zip for DroppedNeedle upload: ", h("span", { class: "path" }, e.zip),
    h("button", { onclick: () => act("/api/open-folder", { which: "zips_dir" }) }, "Open folder")));
  if (e.zip_error) kids.push(h("div", { class: "bad" }, e.zip_error));
  e.tracks.forEach((_, ti) => kids.push(trackBlock(e, ti)));
  d.replaceChildren(...kids.filter(Boolean));
}

async function autoPick() {
  const e = S.entries[sel];
  for (let ti = 0; ti < e.tracks.length; ti++) {
    const s = e.tracks[ti].state;
    if (!s.pick && s.cands && s.cands.length) await api("/api/pick", { entry: e.id, track: ti, id: s.cands[0].id });
  }
  toast("Top matches picked. Check each one before downloading."); refresh(true);
}

$("file").addEventListener("change", async (ev) => {
  const f = ev.target.files[0]; if (!f) return;
  const text = await f.text();
  await act("/api/import", { text }, r => `Loaded ${r.total} items (${r.added} new, ${r.updated} updated)`);
  ev.target.value = "";
  if (!sel && S.order.length) { sel = S.order[0]; render(); }
});
$("filter").addEventListener("input", (e) => { filterText = e.target.value; renderList(); });
$("chips").addEventListener("click", (e) => { const b = e.target.closest("button"); if (!b) return; filterKind = b.dataset.f; document.querySelectorAll(".chip").forEach(c => c.classList.toggle("on", c === b)); renderList(); });
$("btn-settings").onclick = () => {
  const p = $("settings"); p.hidden = !p.hidden;
  const dn = S.dn || {};
  $("s-base").value = dn.base_url || S.settings.dn_base || "";
  $("s-user").value = dn.username || "";
  $("s-pass").value = "";
  $("s-pass").placeholder = dn.has_password ? "saved; leave blank to keep" : "admin password";
  $("s-zips").value = S.settings.zips_dir;
  $("s-mb").checked = S.settings.tag_mbids;
};
$("s-save").onclick = async () => {
  const body = { zips_dir: $("s-zips").value, tag_mbids: $("s-mb").checked, dn_base: $("s-base").value, dn_username: $("s-user").value };
  if ($("s-pass").value) body.dn_password = $("s-pass").value;
  $("s-pass").value = "";
  const saved = await act("/api/settings", body, "Saved");
  if (saved && S.dn && S.dn.configured) {
    const r = await act("/api/fetch", { refresh: false }, r => `Loaded ${r.total} items from DroppedNeedle (${r.added} new, ${r.updated} updated)`);
    if (r && S.order.length) { sel = sel && S.entries[sel] ? sel : S.order[0]; render(); }
  }
};
$("btn-refresh").onclick = async () => {
  const r = await act("/api/fetch", { refresh: true }, r => `Loaded ${r.total} items from DroppedNeedle (${r.added} new, ${r.updated} updated)`);
  if (r && S.order.length) { sel = sel && S.entries[sel] ? sel : S.order[0]; render(); }
};
$("btn-zips").onclick = () => act("/api/open-folder", { which: "zips_dir" });
$("btn-quit").onclick = async () => { if (confirm("Quit the picker? Running downloads stop.")) { try { await api("/api/quit", {}); } catch (e) {} document.body.innerHTML = "<p style='padding:30px'>Stopped. You can close this tab.</p>"; } };
try { const boot = JSON.parse($("boot").textContent); if (boot) { S = boot; lastJson = JSON.stringify(boot); $("ver").textContent = "v" + (boot.version || "") + " · yt-dlp " + boot.ytdlp; showBanner(); if (S.order.length) sel = S.order[0]; render(); } } catch (e) {}
refresh(true).then(() => { if (!sel && S && S.order.length) { sel = S.order[0]; render(); } });

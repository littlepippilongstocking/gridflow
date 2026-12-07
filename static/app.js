/* GridFlow front-end: plain JS talking to the FastAPI backend. */
const $ = (sel) => document.querySelector(sel);
const state = { settings: null, grid: null, posts: [], queue: null, current: null, view: "edited" };

// ------------------------------------------------------------ helpers
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (_) {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
}
const json = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

let toastTimer;
function toast(msg, isError = false) {
  const el = $("#toast");
  el.textContent = msg; el.className = "toast" + (isError ? " error" : "");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.add("hidden"), isError ? 6000 : 2600);
}
function busy(el, on) { el.classList.toggle("busy", on); }
function ratioCSS(r) { return `${r} / 1`; }
function fmt(n, d = 0) { return Number(n).toFixed(d); }
function jumpLabel(d) { return d < 0.25 ? ["smooth", "var(--ok)"] : d < 0.5 ? ["ok", "var(--accent-2)"] : ["jump", "var(--danger)"]; }

// ------------------------------------------------------------ settings
async function loadSettings() {
  const data = await api("/api/settings");
  state.settings = data.settings;
  const f = $("#filter"); f.innerHTML = data.filters.map((x) => `<option>${x}</option>`).join("");
  const r = $("#ratio"); r.innerHTML = data.ratios.map((x) => `<option>${x}</option>`).join("");
  renderSettings();
}
function renderSettings() {
  const s = state.settings;
  $("#strength").value = s.strength; $("#strength-val").textContent = fmt(s.strength, 2);
  $("#filter").value = s.filter; $("#ratio").value = s.output_ratio;
  $("#match-contrast").checked = s.match_contrast; $("#grid-window").value = s.grid_window;
}
async function saveSettings(update) {
  state.settings = await api("/api/settings", json("PUT", update));
  renderSettings();
}
$("#settings-toggle").onclick = () => $("#settings").classList.toggle("hidden");
$("#strength").oninput = (e) => { $("#strength-val").textContent = fmt(e.target.value, 2); };
$("#strength").onchange = (e) => saveSettings({ strength: parseFloat(e.target.value) });
$("#filter").onchange = (e) => saveSettings({ filter: e.target.value });
$("#ratio").onchange = (e) => saveSettings({ output_ratio: e.target.value });
$("#match-contrast").onchange = (e) => saveSettings({ match_contrast: e.target.checked });
$("#grid-window").onchange = async (e) => { await saveSettings({ grid_window: parseInt(e.target.value, 10) || 9 }); loadGrid(); };

// ------------------------------------------------------------ grid
async function loadGrid() {
  state.grid = await api("/api/grid");
  renderGrid();
}
function tileHTML(url, cls = "", label = "") {
  return `<div class="tile ${cls}" data-label="${label}"><img src="${url}" loading="lazy" alt=""></div>`;
}
function renderGrid() {
  const g = state.grid;
  const box = $("#grid-tiles");
  box.style.setProperty("--tile-ratio", ratioCSS(g.tile_ratio));
  box.innerHTML = g.tiles.length
    ? g.tiles.map((t, i) => `<div class="tile ${t.pinned ? "pinned" : ""} ${t.pending ? "pending" : ""}" data-i="${i}" data-label="${t.pending ? "pending" : ""}" title="Click to mark your pinned posts">
        ${t.pinned ? '<span class="pin">📌</span>' : ""}
        <img src="${t.url}" loading="lazy" alt=""></div>`).join("")
    : `<div class="empty">No grid yet. Upload a screenshot of your profile grid.</div>`;
  // Click a tile to set how many leading tiles are pinned (they stay on top).
  box.querySelectorAll(".tile[data-i]").forEach((el) => el.onclick = () => {
    const i = parseInt(el.dataset.i, 10);
    const count = (i + 1 === g.pinned_count) ? i : i + 1;  // click the last pinned one to unpin
    setPins(count);
  });
  $("#pin-hint").innerHTML = g.tiles.length
    ? (g.pinned_count
        ? `${g.pinned_auto ? "Auto-detected " : ""}<b>${g.pinned_count}</b> pinned post${g.pinned_count === 1 ? "" : "s"} kept on top. New posts are placed below them. ${g.pinned_auto ? "Wrong? Click" : "Click"} a tile to change.`
        : "No pinned posts detected. Have some? Click the last pinned tile (top row) so new posts go below them.")
    : "";
  const t = g.target;
  $("#target").innerHTML = t ? `
    <div class="lead">New photos are matched to this look, taken from your ${t.count} most recent tiles:</div>
    <div class="swatches">${t.palette.map(([hex]) => `<div class="swatch" style="background:${hex}" title="${hex}"></div>`).join("")}</div>
    <div class="stats">
      <span>Brightness <b>${fmt(t.brightness)}</b>/100</span>
      <span>Warmth <b>${t.warmth >= 0 ? "warm +" : "cool "}${fmt(t.warmth, 1)}</b></span>
      <span>Saturation <b>${fmt(t.saturation)}</b></span>
    </div>` : `<div class="lead">Upload a grid screenshot above and GridFlow will learn the look to match your photos to.</div>`;
}
async function uploadGrid(file) {
  if (!file || !file.type.startsWith("image/")) { toast("Drop an image of your grid.", true); return; }
  const fd = new FormData(); fd.append("file", file);
  busy($("#grid-panel"), true);
  try {
    state.grid = await api("/api/grid/screenshot", { method: "POST", body: fd });
    renderGrid(); toast(`Grid updated: ${state.grid.tiles.length} tiles found.`); loadQueue();
  } catch (err) { toast(err.message, true); }
  finally { busy($("#grid-panel"), false); }
}
$("#grid-file").onchange = async (e) => { if (e.target.files[0]) await uploadGrid(e.target.files[0]); e.target.value = ""; };

// Drag a grid screenshot straight from Photos or Finder onto the grid panel.
wireFileDrop($("#grid-panel"), async (e) => {
  const { files } = await collectDropped(e.dataTransfer);
  if (files.length > 1) { toast("Drop a single grid screenshot here, not a folder.", true); return; }
  if (files[0]) await uploadGrid(files[0]);
});
$("#grid-clear").onclick = async () => {
  if (!confirm("Forget the current grid?")) return;
  state.grid = await api("/api/grid", { method: "DELETE" }); renderGrid(); loadQueue();
};
async function setPins(count) {
  try { state.grid = await api("/api/grid/pins", json("PUT", { count })); renderGrid(); loadQueue(); }
  catch (err) { toast(err.message, true); }
}

// ------------------------------------------------------------ queue
async function loadQueue() {
  state.queue = await api("/api/queue");
  const q = state.queue;
  $("#queue").innerHTML = q.queue.length ? q.queue.map((item) => `
    <li data-id="${item.post_id}">
      <span class="pos">${item.position}</span>
      <img src="${item.cover_url}" alt="">
      <div><div>${esc(item.title)}</div><div class="meta">${item.photos} photo${item.photos === 1 ? "" : "s"}
        ${item.processed ? "" : '<span class="warn"> · not processed yet</span>'}</div></div>
    </li>`).join("") : `<li class="placeholder">Add photos to a post to see its place in the queue.</li>`;
  $("#queue").querySelectorAll("li[data-id]").forEach((li) => li.onclick = () => openPost(li.dataset.id));
  const box = $("#preview");
  box.style.setProperty("--tile-ratio", ratioCSS(q.tile_ratio));
  box.innerHTML = q.preview.length
    ? q.preview.map((t) => `<div class="tile ${t.new ? "new" : ""} ${t.pinned ? "pinned" : ""}" data-label="${t.new ? "new" : "pinned"}">
        ${t.pinned ? '<span class="pin">📌</span>' : ""}
        <img src="${t.url}" loading="lazy" alt=""></div>`).join("")
    : `<div class="empty">Nothing to preview yet.</div>`;
}
function esc(s) { return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

// ------------------------------------------------------------ posts
async function loadPosts() {
  state.posts = await api("/api/posts");
  renderPostList();
}
function renderPostList() {
  const list = $("#post-list");
  const posts = [...state.posts].sort((a, b) => (a.published - b.published) || (b.created - a.created));
  const statusOf = (p) => p.published ? "posted" : p.flow ? "processed" : "draft";
  list.innerHTML = posts.length ? posts.map((p) => {
    const st = statusOf(p);
    return `
    <li data-id="${p.id}" class="${p.published ? "published" : ""} ${state.current && state.current.id === p.id ? "active" : ""}">
      <div class="title">${esc(p.title)}</div>
      <div class="meta"><span class="dot ${st}"></span>${p.photos.length} photo${p.photos.length === 1 ? "" : "s"} · ${st}</div>
    </li>`; }).join("") : `<li class="placeholder">No posts yet. Create one above, then add photos.</li>`;
  list.querySelectorAll("li[data-id]").forEach((li) => {
    li.onclick = () => openPost(li.dataset.id);
    // Drop photos or a folder directly onto a post card to add them there.
    wireFileDrop(li, async (e) => {
      const { files } = await collectDropped(e.dataTransfer);
      if (files.length) await uploadPhotos(files, li.dataset.id);
    }, { stop: true });
  });
}
$("#new-post").onsubmit = async (e) => {
  e.preventDefault();
  const title = $("#new-title").value.trim(); if (!title) return;
  const post = await api("/api/posts", json("POST", { title }));
  $("#new-title").value = "";
  await loadPosts(); await openPost(post.id);
  // Go straight to picking photos for the new post.
  $("#photo-files").click();
};

async function openPost(id) {
  state.current = await api(`/api/posts/${id}`);
  $("#detail-panel").classList.remove("hidden");
  renderPostList(); renderDetail();
  $("#detail-panel").scrollIntoView({ behavior: "smooth", block: "start" });
}
function setCurrent(post) {
  state.current = post;
  const i = state.posts.findIndex((p) => p.id === post.id);
  if (i >= 0) state.posts[i] = post;
  renderPostList(); renderDetail();
}
// A short plain-language summary of how editing changed a photo.
function changeSummary(orig, edited) {
  if (!orig || !edited) return "";
  const bits = [];
  const db = edited.brightness - orig.brightness;
  const dw = edited.warmth - orig.warmth;
  const ds = edited.saturation - orig.saturation;
  if (db <= -2) bits.push("darker"); else if (db >= 2) bits.push("brighter");
  if (dw >= 2) bits.push("warmer"); else if (dw <= -2) bits.push("cooler");
  if (ds <= -2) bits.push("softer"); else if (ds >= 2) bits.push("richer");
  return bits.length ? `Editing made it <b>${bits.join(" · ")}</b>` : "Already close to your grid";
}

function renderDetail() {
  const p = state.current; if (!p) return;
  const processed = p.photos.some((ph) => ph.edited_url);
  const status = p.published ? "posted" : processed ? "processed" : "draft";

  $("#detail-title").textContent = p.title;
  const badge = $("#detail-badge");
  badge.className = `badge ${status}`;
  badge.textContent = status === "posted" ? "Posted" : status === "processed" ? "Edited & ordered" : "Draft";

  $("#publish").textContent = p.published ? "Mark not posted" : "Mark posted";
  $("#process").disabled = !p.photos.length;
  $("#process").textContent = processed ? "Re-process" : "Process";
  $("#export").href = `/api/posts/${p.id}/export`;
  $("#export").classList.toggle("disabled", !processed);

  $("#detail-status").innerHTML = p.published
    ? "This post is marked as posted. Upload a fresh grid screenshot so your grid reflects it."
    : processed
      ? `Each photo has been toned to your grid and the order below is the smoothest flow. The <b>cover</b> is what lands on your grid. Happy with it? <b>Export</b>, post on Instagram, then <b>Mark posted</b>.`
      : p.photos.length
        ? `${p.photos.length} photo${p.photos.length === 1 ? "" : "s"} added. Press <b>Process</b> to tone them to your grid and order them for a smooth flow.`
        : "Add photos to this post to get started.";

  $("#flow").innerHTML = processed && p.flow && p.flow.steps.length
    ? `<span>Flow <b>${p.flow.mean_jump < 0.25 ? "smooth" : p.flow.mean_jump < 0.5 ? "ok" : "choppy"}</b></span>`
    : "";

  $("#editor-bar").classList.toggle("hidden", !processed);
  $("#photos-empty").classList.toggle("hidden", p.photos.length > 0);
  if (!processed) state.view = "edited";
  $("#view-seg").querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.view === state.view));

  const byId = Object.fromEntries(p.photos.map((ph) => [ph.id, ph]));
  const order = p.order.filter((id) => byId[id]);
  const steps = p.flow ? p.flow.steps : [];
  const v = Math.floor(p.updated);
  $("#photos").innerHTML = order.map((id, i) => {
    const ph = byId[id];
    const editedUrl = ph.edited_url ? ph.edited_url + "?v=" + v : null;
    const shown = state.view === "edited" && editedUrl ? editedUrl : ph.original_url;
    const canPeek = !!editedUrl && state.view === "edited";
    const jump = i > 0 && steps[i - 1] != null ? jumpLabel(steps[i - 1]) : null;
    const isCover = i === 0;
    return `<div class="photo ${isCover ? "cover" : ""} ${canPeek ? "peekable" : ""}" draggable="true" data-id="${id}">
      <div class="frame">
        ${canPeek ? `<img class="under" src="${ph.original_url}" alt="">` : ""}
        <img class="over" src="${shown}" alt="">
        ${isCover ? `<span class="cover-tag">★ Cover</span>` : `<span class="num">${i + 1}</span>`}
        ${jump ? `<span class="jump" style="color:${jump[1]}" title="How different this photo looks from the one before it">${jump[0]}</span>` : ""}
        ${ph.low_res ? `<span class="lowres" title="This photo exports at ${ph.export_w}×${ph.export_h}px — below Instagram's 1080px width, so it will look soft once posted. Upload a larger version.">⚠ Low-res</span>` : ""}
      </div>
      <div class="change">${processed ? changeSummary(ph.profile, ph.edited_profile) : "&nbsp;"}</div>
      <div class="row">
        ${isCover ? `<span class="mini cover-btn" style="opacity:.6;cursor:default">★ Cover</span>`
                  : `<button class="mini cover-btn" data-cover="${id}">Make cover</button>`}
        <button class="mini del" data-del="${id}" title="Remove photo">×</button>
      </div>
    </div>`;
  }).join("");
  // Snapshot what the lightbox shows: original + edited (if processed) per photo, in order.
  state.lb = order.map((id, i) => {
    const ph = byId[id];
    return { orig: ph.original_full_url || ph.original_url,   // full resolution for the large view
             edited: ph.edited_url ? ph.edited_url + "?v=" + v : null,
             label: i === 0 ? "★ Cover" : "Photo " + (i + 1), name: ph.name || "",
             lowRes: ph.low_res, exportW: ph.export_w, exportH: ph.export_h };
  });
  // Click a photo (not its buttons) to open the before/after view.
  $("#photos").querySelectorAll(".photo .frame").forEach((fr, i) => {
    fr.style.cursor = "zoom-in";
    fr.title = "Click to see the original and edited side by side";
    fr.onclick = () => openLightbox(i);
  });
  wireDrag();
  $("#photos").querySelectorAll("[data-del]").forEach((b) => b.onclick = async (e) => {
    e.stopPropagation();
    setCurrent(await api(`/api/posts/${p.id}/photos/${b.dataset.del}`, { method: "DELETE" })); loadQueue();
  });
  $("#photos").querySelectorAll("[data-cover]").forEach((b) => b.onclick = (e) => { e.stopPropagation(); makeCover(b.dataset.cover); });
}

// Move a photo to the front so it becomes the grid cover.
async function makeCover(photoId) {
  const p = state.current; if (!p) return;
  const order = [photoId, ...p.order.filter((id) => id !== photoId)];
  try { setCurrent(await api(`/api/posts/${p.id}/order`, json("PUT", { order }))); toast("Cover updated."); loadQueue(); }
  catch (err) { toast(err.message, true); }
}

$("#view-seg").querySelectorAll("button").forEach((b) => b.onclick = () => { state.view = b.dataset.view; renderDetail(); });

// ------------------------------------------------------------ lightbox (before/after)
function renderLightbox() {
  const list = state.lb || [];
  const ph = list[state.lbIndex];
  if (!ph) return;
  const panel = (src, tag) => `<figure class="lb-panel"><img src="${src}" alt=""><figcaption>${tag}</figcaption></figure>`;
  $("#lb-stage").innerHTML = ph.edited
    ? panel(ph.orig, "Original") + panel(ph.edited, "Edited")
    : `${panel(ph.orig, "Original")}<figure class="lb-panel empty"><div class="lb-note">Not processed yet.<br>Press <b>Process</b> to tone this photo to your grid.</div><figcaption>Edited</figcaption></figure>`;
  $("#lb-caption").innerHTML = `<b>${esc(ph.label)}</b>${ph.name ? " · " + esc(ph.name) : ""} <span class="lb-count">${state.lbIndex + 1} / ${list.length}</span>`
    + (ph.lowRes ? `<div class="lb-lowres">⚠ Exports at ${ph.exportW}×${ph.exportH}px — below Instagram's 1080px width. Upload a larger version for a sharp post.</div>` : "");
  const multi = list.length > 1;
  $("#lb-prev").classList.toggle("hidden", !multi);
  $("#lb-next").classList.toggle("hidden", !multi);
}
function openLightbox(i) {
  if (!state.lb || !state.lb.length) return;
  state.lbIndex = i;
  const lb = $("#lightbox");
  lb.classList.remove("hidden"); lb.setAttribute("aria-hidden", "false");
  document.body.classList.add("lb-open");
  renderLightbox();
}
function closeLightbox() {
  const lb = $("#lightbox");
  lb.classList.add("hidden"); lb.setAttribute("aria-hidden", "true");
  document.body.classList.remove("lb-open");
}
function stepLightbox(d) {
  const n = (state.lb || []).length; if (!n) return;
  state.lbIndex = (state.lbIndex + d + n) % n;
  renderLightbox();
}
$("#lb-close").onclick = closeLightbox;
$("#lb-prev").onclick = () => stepLightbox(-1);
$("#lb-next").onclick = () => stepLightbox(1);
// Click the dim backdrop (but not the images/buttons) to close.
$("#lightbox").onclick = (e) => { if (e.target.id === "lightbox" || e.target.id === "lb-stage") closeLightbox(); };
document.addEventListener("keydown", (e) => {
  if ($("#lightbox").classList.contains("hidden")) return;
  if (e.key === "Escape") closeLightbox();
  else if (e.key === "ArrowLeft") stepLightbox(-1);
  else if (e.key === "ArrowRight") stepLightbox(1);
});

// Collect dropped files, descending into any dropped folders (recursively).
// The webkitGetAsEntry handles must be read synchronously during the drop
// event, before any await, so we snapshot entries and files up front.
function readEntry(entry) {
  return new Promise((resolve) => {
    if (entry.isFile) {
      entry.file((f) => resolve([f]), () => resolve([]));
    } else if (entry.isDirectory) {
      const reader = entry.createReader();
      const collected = [];
      const readBatch = () => reader.readEntries(async (batch) => {
        if (!batch.length) {
          const nested = await Promise.all(collected.map(readEntry));
          resolve(nested.flat());
        } else { collected.push(...batch); readBatch(); } // readEntries returns ~100 at a time
      }, () => resolve([]));
      readBatch();
    } else { resolve([]); }
  });
}
// Returns { files, folderName }. Must read the webkitGetAsEntry handles
// synchronously during the drop event (done before the first await below).
async function collectDropped(dataTransfer) {
  const plain = dataTransfer.files ? [...dataTransfer.files] : [];
  const entries = dataTransfer.items
    ? [...dataTransfer.items].filter((it) => it.kind === "file")
        .map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null)).filter(Boolean)
    : [];
  const folderName = (entries.find((e) => e && e.isDirectory) || {}).name || null;
  if (!entries.length) return { files: plain, folderName: null };  // older browsers
  const nested = await Promise.all(entries.map(readEntry));
  const out = nested.flat();
  return { files: out.length ? out : plain, folderName };
}

async function uploadPhotos(fileList, postId) {
  postId = postId || (state.current && state.current.id);
  if (!postId) { toast("Open or create a post first.", true); return; }
  const files = [...fileList].filter((f) => f.type.startsWith("image/"));
  if (!files.length) { toast("No image files found in what you dropped.", true); return; }
  const fd = new FormData(); files.forEach((f) => fd.append("files", f));
  const panel = $("#detail-panel"); busy(panel, true);
  try {
    const post = await api(`/api/posts/${postId}/photos`, { method: "POST", body: fd });
    if (state.current && state.current.id === postId) setCurrent(post); else await loadPosts();
    toast(`${files.length} photo(s) added to "${post.title}".`); loadQueue();
  } catch (err) { toast(err.message, true); }
  finally { busy(panel, false); }
}
$("#photo-files").onchange = async (e) => { if (e.target.files.length) await uploadPhotos(e.target.files); e.target.value = ""; };

// Shared drag-and-drop wiring for a drop zone. `handler(e)` runs on drop;
// `active()` gates whether the zone accepts a drop right now; `stop` stops the
// event bubbling to an enclosing zone (so a card wins over the panel behind it).
function wireFileDrop(zone, handler, opts = {}) {
  let depth = 0;
  const active = opts.active || (() => true);
  const has = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  const target = opts.highlight ? (typeof opts.highlight === "function" ? opts.highlight : () => opts.highlight) : () => zone;
  zone.addEventListener("dragenter", (e) => { if (!has(e) || !active()) return; e.preventDefault(); if (opts.stop) e.stopPropagation(); depth++; target(e).classList.add("droptarget"); });
  zone.addEventListener("dragover", (e) => { if (!has(e) || !active()) return; e.preventDefault(); if (opts.stop) e.stopPropagation(); e.dataTransfer.dropEffect = "copy"; });
  zone.addEventListener("dragleave", (e) => { if (!active()) return; if (--depth <= 0) { depth = 0; target(e).classList.remove("droptarget"); } });
  zone.addEventListener("drop", async (e) => {
    if (!has(e) || !active()) return;
    e.preventDefault(); if (opts.stop) e.stopPropagation(); depth = 0; target(e).classList.remove("droptarget");
    await handler(e);
  });
}

// Drop photos (or a folder) onto an open post.
wireFileDrop($("#detail-panel"), async (e) => {
  const { files } = await collectDropped(e.dataTransfer);
  if (files.length) await uploadPhotos(files);
}, { active: () => !!state.current });

// Drop onto the Posts section: into the open post, else into a new post named
// after the dropped folder. Dropping onto a specific card adds to that card.
wireFileDrop($("#posts-panel"), async (e) => {
  const { files, folderName } = await collectDropped(e.dataTransfer);
  const images = files.filter((f) => f.type.startsWith("image/"));
  if (!images.length) { toast("No image files found in what you dropped.", true); return; }
  let postId = state.current && state.current.id;
  if (!postId) {
    const post = await api("/api/posts", json("POST", { title: folderName || "New post" }));
    await loadPosts(); await openPost(post.id); postId = post.id;
  }
  await uploadPhotos(images, postId);
});

// Safety net: never leave a drop highlight stuck after the drag ends anywhere.
["drop", "dragend"].forEach((t) => window.addEventListener(t, () =>
  document.querySelectorAll(".droptarget").forEach((el) => el.classList.remove("droptarget"))));

$("#process").onclick = async () => {
  busy($("#detail-panel"), true); $("#detail-status").textContent = "Processing…";
  try { setCurrent(await api(`/api/posts/${state.current.id}/process`, { method: "POST" })); toast("Photos matched and ordered."); loadQueue(); }
  catch (err) { toast(err.message, true); renderDetail(); }
  finally { busy($("#detail-panel"), false); }
};
$("#publish").onclick = async () => {
  const p = state.current;
  try {
    setCurrent(await api(`/api/posts/${p.id}/${p.published ? "unpublish" : "publish"}`, { method: "POST" }));
    toast(p.published ? "Marked as unpublished." : "Marked as published. Upload a new grid screenshot when you can.");
    loadGrid(); loadQueue();
  } catch (err) { toast(err.message, true); }
};
$("#delete-post").onclick = async () => {
  const p = state.current;
  if (!confirm(`Delete "${p.title}" and its photos from GridFlow?`)) return;
  await api(`/api/posts/${p.id}`, { method: "DELETE" });
  state.current = null; $("#detail-panel").classList.add("hidden");
  await loadPosts(); loadQueue();
};
$("#detail-title").onblur = async (e) => {
  const title = e.target.textContent.trim();
  if (state.current && title && title !== state.current.title) setCurrent(await api(`/api/posts/${state.current.id}`, json("PUT", { title })));
};
$("#detail-title").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); e.target.blur(); } };

// drag to reorder
function wireDrag() {
  const box = $("#photos");
  let dragged = null;
  box.querySelectorAll(".photo").forEach((el) => {
    el.ondragstart = () => { dragged = el; el.classList.add("dragging"); };
    el.ondragend = () => { el.classList.remove("dragging"); box.querySelectorAll(".over").forEach((o) => o.classList.remove("over")); };
    el.ondragover = (e) => { e.preventDefault(); el.classList.add("over"); };
    el.ondragleave = () => el.classList.remove("over");
    el.ondrop = async (e) => {
      e.preventDefault(); el.classList.remove("over");
      if (!dragged || dragged === el) return;
      const items = [...box.children];
      if (items.indexOf(dragged) < items.indexOf(el)) el.after(dragged); else el.before(dragged);
      const order = [...box.children].map((c) => c.dataset.id);
      try { setCurrent(await api(`/api/posts/${state.current.id}/order`, json("PUT", { order }))); loadQueue(); }
      catch (err) { toast(err.message, true); }
    };
  });
}

// ------------------------------------------------------------ boot
(async function boot() {
  try { await Promise.all([loadSettings(), loadGrid(), loadPosts(), loadQueue()]); }
  catch (err) { toast("Could not reach the server: " + err.message, true); }
})();

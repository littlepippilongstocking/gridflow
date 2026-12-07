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
    ? g.tiles.map((t) => tileHTML(t.url, t.pending ? "pending" : "", "pending")).join("")
    : `<div class="empty">No grid yet. Upload a screenshot of your profile grid.</div>`;
  const t = g.target;
  $("#target").innerHTML = t ? `
    <div class="swatches">${t.palette.map(([hex]) => `<div class="swatch" style="background:${hex}" title="${hex}"></div>`).join("")}</div>
    <div class="stats">
      <span>Brightness <b>${fmt(t.brightness)}</b>/100</span>
      <span>Contrast <b>${fmt(t.contrast)}</b></span>
      <span>Warmth <b>${t.warmth >= 0 ? "+" : ""}${fmt(t.warmth, 1)}</b></span>
      <span>Saturation <b>${fmt(t.saturation)}</b></span>
      <span>from <b>${t.count}</b> tiles</span>
    </div>` : "";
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
    </li>`).join("") : `<li class="meta" style="cursor:default">No unpublished posts with photos.</li>`;
  $("#queue").querySelectorAll("li[data-id]").forEach((li) => li.onclick = () => openPost(li.dataset.id));
  const box = $("#preview");
  box.style.setProperty("--tile-ratio", ratioCSS(q.tile_ratio));
  box.innerHTML = q.preview.length
    ? q.preview.map((url, i) => tileHTML(url, i < q.new_count ? "new" : "", `post ${q.new_count - i}`)).join("")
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
  list.innerHTML = posts.length ? posts.map((p) => `
    <li data-id="${p.id}" class="${p.published ? "published" : ""} ${state.current && state.current.id === p.id ? "active" : ""}">
      <div class="title">${esc(p.title)}</div>
      <div class="meta">${p.photos.length} photo${p.photos.length === 1 ? "" : "s"} · ${p.published ? "published" : p.flow ? "processed" : "draft"}</div>
    </li>`).join("") : `<li style="cursor:default" class="meta">Create a post, then add photos to it.</li>`;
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
function renderDetail() {
  const p = state.current; if (!p) return;
  $("#detail-title").textContent = p.title;
  $("#publish").textContent = p.published ? "Mark unpublished" : "Mark published";
  $("#process").disabled = !p.photos.length;
  $("#export").href = `/api/posts/${p.id}/export`;
  $("#export").classList.toggle("disabled", !p.photos.length);
  const pw = p.processed_with;
  $("#detail-status").textContent = p.published
    ? "Published. Upload a new grid screenshot so the grid reflects it."
    : p.flow ? `Processed with strength ${pw.strength}, filter ${pw.filter}, crop ${pw.output_ratio}.`
    : p.photos.length ? "Not processed yet. Press Process to tone-match and order." : "Add photos to get started.";
  $("#flow").innerHTML = p.flow && p.flow.steps.length ? `
    <span>Flow: mean jump <b>${fmt(p.flow.mean_jump, 2)}</b></span>
    <span>largest jump <b>${fmt(p.flow.max_jump, 2)}</b></span>
    <span class="hint" style="margin:0">(0 = identical neighbours, 1 = very different)</span>` : "";

  const processed = p.photos.some((ph) => ph.edited_url);
  $("#view-row").classList.toggle("hidden", !processed);
  if (!processed) state.view = "edited";
  const byId = Object.fromEntries(p.photos.map((ph) => [ph.id, ph]));
  const order = p.order.filter((id) => byId[id]);
  const steps = p.flow ? p.flow.steps : [];
  $("#photos").innerHTML = order.map((id, i) => {
    const ph = byId[id];
    const url = state.view === "edited" && ph.edited_url ? ph.edited_url + "?v=" + Math.floor(p.updated) : ph.original_url;
    const jump = i > 0 && steps[i - 1] != null ? jumpLabel(steps[i - 1]) : null;
    return `<div class="photo" draggable="true" data-id="${id}">
      <span class="num ${i === 0 ? "cover" : ""}">${i === 0 ? "cover" : i + 1}</span>
      ${jump ? `<span class="jump" style="color:${jump[1]}">${jump[0]}</span>` : ""}
      <img src="${url}" alt="">
      <button class="remove" title="Remove photo">×</button>
      <div class="name" title="${esc(ph.name)}">${esc(ph.name)}</div>
    </div>`;
  }).join("");
  wireDrag();
  $("#photos").querySelectorAll(".remove").forEach((b) => b.onclick = async (e) => {
    e.stopPropagation();
    const id = b.closest(".photo").dataset.id;
    setCurrent(await api(`/api/posts/${p.id}/photos/${id}`, { method: "DELETE" })); loadQueue();
  });
}
document.querySelectorAll('input[name=view]').forEach((r) => r.onchange = (e) => { state.view = e.target.value; renderDetail(); });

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

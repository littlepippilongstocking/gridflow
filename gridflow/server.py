"""FastAPI server: JSON API + static single-page UI."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from . import imaging, ordering, store
from .grid import slice_grid, detect_pinned_count

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="GridFlow", version="0.1.0")
store.ensure_dirs()

THUMB_SIDE = 480
LOWRES_MIN = 1080   # Instagram displays feed posts 1080 px wide; warn below this


def _predict_export(w: int, h: int, ratio: Optional[float], max_side: int) -> tuple:
    """Dimensions a photo will export at (mirrors crop_to_ratio then resize_max)."""
    if w <= 0 or h <= 0:
        return (0, 0)
    if ratio is not None and abs((w / h) - ratio) >= 1e-3:
        if (w / h) > ratio:
            w = round(h * ratio)
        else:
            h = round(w / ratio)
    m = max(w, h)
    if m > max_side:
        s = max_side / m
        w, h = round(w * s), round(h * s)
    return (int(w), int(h))


def _source_dims(ph: Dict[str, Any], pid: str) -> tuple:
    """(width, height) of a photo's stored original; reads the header if not cached."""
    if ph.get("w") and ph.get("h"):
        return int(ph["w"]), int(ph["h"])
    try:
        with Image.open(store.original_path(pid, ph["id"], ph.get("ext", "jpg"))) as im:
            return im.size
    except Exception:  # noqa: BLE001
        return (0, 0)
ALLOWED_EXT = {"jpg", "jpeg", "png", "webp", "heic", "heif", "tif", "tiff", "bmp"}


def _ext(filename: str) -> str:
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "jpg").lower()
    return ext if ext in ALLOWED_EXT else "jpg"


def _open_upload(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Could not read image: {e}")
    from PIL import ImageOps
    icc = img.info.get("icc_profile")       # keep wide-gamut (Display P3) profile
    img = ImageOps.exif_transpose(img).convert("RGB")
    if icc:
        img.info["icc_profile"] = icc
    return img


def _save_thumb(img: Image.Image, path: Path) -> None:
    small = imaging.resize_max(img, THUMB_SIDE)
    icc = img.info.get("icc_profile")       # carry the colour profile so thumbs aren't duller
    small.save(path, "JPEG", quality=85, icc_profile=icc) if icc else small.save(path, "JPEG", quality=85)


# ------------------------------------------------------------------ settings

class SettingsIn(BaseModel):
    strength: Optional[float] = None
    filter: Optional[str] = None
    match_contrast: Optional[bool] = None
    output_ratio: Optional[str] = None
    columns: Optional[int] = None
    grid_window: Optional[int] = None
    max_side: Optional[int] = None


@app.get("/api/settings")
def api_get_settings():
    return {"settings": store.get_settings(), "filters": list(imaging.FILTERS.keys()),
            "ratios": ["4:5", "1:1", "3:4", "original"]}


@app.put("/api/settings")
def api_put_settings(body: SettingsIn):
    update = {k: v for k, v in body.dict().items() if v is not None}
    if "filter" in update and update["filter"] not in imaging.FILTERS:
        raise HTTPException(400, "unknown filter")
    if "strength" in update:
        update["strength"] = max(0.0, min(1.0, float(update["strength"])))
    return store.save_settings(update)


# ------------------------------------------------------------------ grid

def _target_profile(grid: Dict[str, Any], settings: Dict[str, Any]) -> Optional[imaging.Profile]:
    tiles = grid.get("tiles", [])[: int(settings.get("grid_window", 9))]
    if not tiles:
        return None
    # newest tiles weigh a bit more: the look may drift over time
    weights = [1.0 + 0.5 * (len(tiles) - i) / len(tiles) for i in range(len(tiles))]
    return imaging.average_profile([t["profile"] for t in tiles], weights)


def _grid_payload() -> Dict[str, Any]:
    grid = store.get_grid()
    settings = store.get_settings()
    target = _target_profile(grid, settings)
    pinned = int(grid.get("pinned_count", 0))
    return {
        "tiles": [{"id": t["id"], "url": f"/files/grid/tiles/{t['id']}.jpg", "profile": t["profile"],
                   "pending": t.get("pending", False), "pinned": i < pinned}
                  for i, t in enumerate(grid.get("tiles", []))],
        "tile_ratio": grid.get("tile_ratio", 0.75),
        "updated": grid.get("updated"),
        "pinned_count": pinned,
        "pinned_auto": bool(grid.get("pinned_auto", False)),
        "target": target,
    }


@app.get("/api/grid")
def api_get_grid():
    return _grid_payload()


@app.post("/api/grid/screenshot")
async def api_grid_screenshot(file: UploadFile = File(...)):
    """Replace the known grid with the tiles sliced from a fresh screenshot."""
    data = await file.read()
    img = _open_upload(data)
    settings = store.get_settings()
    old = store.get_grid()
    tiles, ratio = slice_grid(img, columns=int(settings.get("columns", 3)), ratio_hint=old.get("tile_ratio"))
    if not tiles:
        raise HTTPException(400, "No tiles found. Crop the screenshot to the grid area and try again.")
    store.screenshot_path(_ext(file.filename or "png")).write_bytes(data)
    store.clear_grid_tiles()
    state_tiles = []
    for t in tiles:
        tid = store.new_id("t")
        _save_thumb(t, store.grid_tile_path(tid))
        state_tiles.append({"id": tid, "profile": imaging.analyze(t)})
    # Auto-detect the pinned posts (the pushpin glyph on the leading tiles). It
    # is only a guess — the UI lets the user correct it with a click. If nothing
    # is detected, fall back to the previous count so a manual choice is not lost.
    pinned = detect_pinned_count(tiles)
    if pinned == 0:
        pinned = min(int(old.get("pinned_count", 0)), len(state_tiles), 3)
    pinned = min(pinned, len(state_tiles), 3)
    store.save_grid({"tiles": state_tiles, "tile_ratio": ratio,
                     "pinned_count": pinned, "pinned_auto": True})
    return _grid_payload()


class PinsIn(BaseModel):
    count: int


@app.put("/api/grid/pins")
def api_set_pins(body: PinsIn):
    """Set how many leading tiles are pinned (0-3). New posts are placed below them."""
    grid = store.get_grid()
    grid["pinned_count"] = max(0, min(int(body.count), len(grid.get("tiles", [])), 3))
    grid["pinned_auto"] = False   # the user has set it by hand now
    store.save_grid(grid)
    return _grid_payload()


@app.delete("/api/grid")
def api_clear_grid():
    store.clear_grid_tiles()
    store.save_grid({"tiles": [], "tile_ratio": 0.75, "pinned_count": 0})
    return _grid_payload()


# ------------------------------------------------------------------ posts

class PostIn(BaseModel):
    title: str = ""


class OrderIn(BaseModel):
    order: List[str]


def _post_payload(post: Dict[str, Any]) -> Dict[str, Any]:
    pid = post["id"]
    settings = store.get_settings()
    ratio = imaging.parse_ratio(settings.get("output_ratio", "4:5"))
    max_side = int(settings.get("max_side", 2160))
    photos = []
    for ph in post["photos"]:
        sw, sh = _source_dims(ph, pid)
        ew, eh = _predict_export(sw, sh, ratio, max_side)
        low_res = bool(ew and eh and min(ew, eh) < LOWRES_MIN)
        photos.append({
            "id": ph["id"], "name": ph["name"],
            "original_url": f"/files/posts/{pid}/thumbs/{ph['id']}.jpg",          # 480px, for the grid cards
            "original_full_url": f"/files/posts/{pid}/originals/{ph['id']}.{ph.get('ext', 'jpg')}",  # full res, for the lightbox
            "edited_url": f"/files/posts/{pid}/edited/{ph['id']}.jpg" if store.edited_path(pid, ph["id"]).exists() else None,
            "profile": ph.get("profile"), "edited_profile": ph.get("edited_profile"),
            "src_w": sw, "src_h": sh, "export_w": ew, "export_h": eh, "low_res": low_res,
        })
    out = dict(post)
    out["photos"] = photos
    return out


@app.get("/api/posts")
def api_list_posts():
    return [_post_payload(p) for p in store.list_posts()]


@app.post("/api/posts")
def api_create_post(body: PostIn):
    return _post_payload(store.create_post(body.title.strip()))


@app.get("/api/posts/{post_id}")
def api_get_post(post_id: str):
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    return _post_payload(post)


@app.put("/api/posts/{post_id}")
def api_rename_post(post_id: str, body: PostIn):
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    post["title"] = body.title.strip() or post["title"]
    store.save_post(post)
    return _post_payload(post)


@app.delete("/api/posts/{post_id}")
def api_delete_post(post_id: str):
    store.delete_post(post_id)
    return {"ok": True}


@app.post("/api/posts/{post_id}/photos")
async def api_add_photos(post_id: str, files: List[UploadFile] = File(...)):
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    for f in files:
        data = await f.read()
        img = _open_upload(data)
        ext = _ext(f.filename or "jpg")
        phid = store.new_id("ph")
        store.original_path(post_id, phid, ext).write_bytes(data)
        _save_thumb(img, store.thumb_path(post_id, phid))
        post["photos"].append({"id": phid, "name": f.filename or phid, "ext": ext,
                               "w": img.size[0], "h": img.size[1], "profile": imaging.analyze(img)})
        post["order"].append(phid)
    post["flow"] = None
    store.save_post(post)
    return _post_payload(post)


@app.delete("/api/posts/{post_id}/photos/{photo_id}")
def api_delete_photo(post_id: str, photo_id: str):
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    ph = next((p for p in post["photos"] if p["id"] == photo_id), None)
    if ph:
        for path in (store.original_path(post_id, photo_id, ph["ext"]), store.edited_path(post_id, photo_id),
                     store.thumb_path(post_id, photo_id)):
            if path.exists():
                path.unlink()
    post["photos"] = [p for p in post["photos"] if p["id"] != photo_id]
    post["order"] = [i for i in post["order"] if i != photo_id]
    store.save_post(post)
    return _post_payload(post)


@app.put("/api/posts/{post_id}/order")
def api_set_order(post_id: str, body: OrderIn):
    """Manual override of the order (drag and drop in the UI)."""
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    ids = {p["id"] for p in post["photos"]}
    if set(body.order) != ids or len(body.order) != len(ids):
        raise HTTPException(400, "order must contain every photo exactly once")
    post["order"] = body.order
    profiles = {p["id"]: p.get("edited_profile") or p["profile"] for p in post["photos"]}
    post["flow"] = ordering.flow_report([profiles[i] for i in body.order], list(range(len(body.order))))
    store.save_post(post)
    return _post_payload(post)


@app.post("/api/posts/{post_id}/process")
def api_process_post(post_id: str):
    """Tone-match every photo to the grid, then order them for smooth flow."""
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    if not post["photos"]:
        raise HTTPException(400, "add photos first")
    settings = store.get_settings()
    grid = store.get_grid()
    target = _target_profile(grid, settings)
    ratio = imaging.parse_ratio(settings["output_ratio"])

    edited_profiles: List[imaging.Profile] = []
    for ph in post["photos"]:
        img = imaging.load_image(str(store.original_path(post_id, ph["id"], ph["ext"])))
        icc = img.info.get("icc_profile")   # Display P3 etc. — tone_match returns a fresh image, so re-embed it
        img = imaging.crop_to_ratio(img, ratio)
        img = imaging.resize_max(img, int(settings["max_side"]))
        img = imaging.tone_match(img, target, strength=float(settings["strength"]),
                                 filter_name=settings["filter"], match_contrast=bool(settings["match_contrast"]))
        save_kw = {"quality": 92, "subsampling": 0}
        if icc:
            save_kw["icc_profile"] = icc
        img.save(store.edited_path(post_id, ph["id"]), "JPEG", **save_kw)
        ph["edited_profile"] = imaging.analyze(img)
        edited_profiles.append(ph["edited_profile"])

    # The cover lands in the first unpinned slot, so anchor the flow to that tile.
    tiles = grid.get("tiles", [])
    pinned = int(grid.get("pinned_count", 0))
    anchor_tile = tiles[pinned] if len(tiles) > pinned else (tiles[0] if tiles else None)
    anchor = anchor_tile["profile"] if anchor_tile else None
    idx = ordering.order_photos(edited_profiles, anchor=anchor)
    post["order"] = [post["photos"][i]["id"] for i in idx]
    post["flow"] = ordering.flow_report(edited_profiles, idx)
    post["processed_with"] = {k: settings[k] for k in ("strength", "filter", "output_ratio", "match_contrast")}
    store.save_post(post)
    return _post_payload(post)


@app.post("/api/posts/{post_id}/publish")
def api_publish_post(post_id: str):
    """Mark as published. The cover becomes a pending grid tile until the next screenshot."""
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    if not post["order"]:
        raise HTTPException(400, "post has no photos")
    post["published"] = True
    post["published_at"] = store._ts()
    store.save_post(post)
    cover_id = post["order"][0]
    cover = next(p for p in post["photos"] if p["id"] == cover_id)
    src = store.edited_path(post_id, cover_id)
    if not src.exists():
        src = store.original_path(post_id, cover_id, cover["ext"])
    grid = store.get_grid()
    tid = store.new_id("t")
    img = imaging.load_image(str(src))
    img = imaging.crop_to_ratio(img, grid.get("tile_ratio") or 0.75)
    _save_thumb(img, store.grid_tile_path(tid))
    # New posts appear right after the pinned tiles, which stay at the top.
    pinned = min(int(grid.get("pinned_count", 0)), len(grid["tiles"]))
    grid["tiles"].insert(pinned, {"id": tid, "profile": cover.get("edited_profile") or cover["profile"], "pending": True})
    store.save_grid(grid)
    return _post_payload(post)


@app.post("/api/posts/{post_id}/unpublish")
def api_unpublish_post(post_id: str):
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    post["published"] = False
    post["published_at"] = None
    store.save_post(post)
    grid = store.get_grid()
    pinned = int(grid.get("pinned_count", 0))
    # Remove the pending tile this post added (it sits just after the pinned block).
    if len(grid["tiles"]) > pinned and grid["tiles"][pinned].get("pending"):
        t = grid["tiles"].pop(pinned)
        p = store.grid_tile_path(t["id"])
        if p.exists():
            p.unlink()
        store.save_grid(grid)
    return _post_payload(post)


@app.get("/api/posts/{post_id}/export")
def api_export_post(post_id: str):
    """Zip of the edited photos, numbered in posting order."""
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "post not found")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, phid in enumerate(post["order"], start=1):
            ph = next((p for p in post["photos"] if p["id"] == phid), None)
            if not ph:
                continue
            path = store.edited_path(post_id, phid)
            if not path.exists():
                path = store.original_path(post_id, phid, ph["ext"])
            zf.write(path, f"{n:02d}_{Path(ph['name']).stem}.jpg")
    buf.seek(0)
    safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in post["title"]).strip() or post_id
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{safe}.zip"'})


# ------------------------------------------------------------------ queue

@app.get("/api/queue")
def api_queue():
    """Suggested publishing order for all unpublished posts, plus a preview of the resulting grid."""
    settings = store.get_settings()
    grid = store.get_grid()
    posts = [p for p in store.list_posts() if not p["published"] and p["order"]]
    covers = []
    for p in posts:
        cover = next(ph for ph in p["photos"] if ph["id"] == p["order"][0])
        covers.append(cover.get("edited_profile") or cover["profile"])
    tiles = grid.get("tiles", [])
    pinned = min(int(grid.get("pinned_count", 0)), len(tiles))
    grid_profiles = [t["profile"] for t in tiles]
    idx = ordering.order_posts(covers, grid_profiles, columns=int(settings.get("columns", 3)), pinned=pinned)
    queue = []
    for n, i in enumerate(idx, start=1):
        p = posts[i]
        cover_id = p["order"][0]
        url = f"/files/posts/{p['id']}/edited/{cover_id}.jpg" if store.edited_path(p["id"], cover_id).exists() \
            else f"/files/posts/{p['id']}/thumbs/{cover_id}.jpg"
        queue.append({"position": n, "post_id": p["id"], "title": p["title"], "cover_url": url,
                      "photos": len(p["photos"]), "processed": p.get("flow") is not None})
    # preview grid: pinned tiles stay on top, then new posts (last published first), then the rest
    def tile_url(t):
        return f"/files/grid/tiles/{t['id']}.jpg"
    preview = [{"url": tile_url(t), "pinned": True, "new": False} for t in tiles[:pinned]]
    preview += [{"url": q["cover_url"], "pinned": False, "new": True} for q in reversed(queue)]
    preview += [{"url": tile_url(t), "pinned": False, "new": False} for t in tiles[pinned:]]
    return {"queue": queue, "preview": preview, "new_count": len(queue),
            "pinned_count": pinned, "tile_ratio": grid.get("tile_ratio", 0.75)}


# ------------------------------------------------------------------ files & UI

@app.get("/files/{path:path}")
def api_files(path: str):
    full = (store.DATA_DIR / path).resolve()
    if store.DATA_DIR.resolve() not in full.parents or not full.is_file():
        raise HTTPException(404)
    return FileResponse(full)


app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

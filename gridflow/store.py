"""File-based storage. Everything lives under DATA_DIR (gitignored):

data/
  settings.json
  grid/state.json          tiles (newest first) with colour profiles
  grid/tiles/<id>.jpg
  grid/screenshots/<ts>.png
  posts/<post_id>/meta.json
  posts/<post_id>/originals/<photo_id>.<ext>
  posts/<post_id>/edited/<photo_id>.jpg
  posts/<post_id>/thumbs/<photo_id>.jpg
"""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

DATA_DIR = Path(os.environ.get("GRIDFLOW_DATA", Path(__file__).resolve().parent.parent / "data"))

DEFAULT_SETTINGS: Dict[str, Any] = {
    "strength": 0.6,          # 0..1 how strongly to pull photos toward the grid look
    "filter": "none",         # see imaging.FILTERS
    "match_contrast": True,
    "output_ratio": "4:5",    # crop for exported photos: 4:5, 1:1, 3:4, original
    "columns": 3,
    "grid_window": 9,         # how many recent tiles define the target look
    "max_side": 2160,         # export resolution (long side)
}


def _ts() -> float:
    return time.time()


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:10]


def ensure_dirs() -> None:
    for sub in ("grid/tiles", "grid/screenshots", "posts"):
        (DATA_DIR / sub).mkdir(parents=True, exist_ok=True)


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    tmp.replace(path)


# ------------------------------------------------------------------ settings

def get_settings() -> Dict[str, Any]:
    s = dict(DEFAULT_SETTINGS)
    s.update(_read_json(DATA_DIR / "settings.json", {}))
    return s


def save_settings(update: Dict[str, Any]) -> Dict[str, Any]:
    s = get_settings()
    for k, v in update.items():
        if k in DEFAULT_SETTINGS:
            s[k] = v
    _write_json(DATA_DIR / "settings.json", s)
    return s


# ------------------------------------------------------------------ grid

def get_grid() -> Dict[str, Any]:
    grid = _read_json(DATA_DIR / "grid" / "state.json", {"tiles": [], "tile_ratio": 0.75, "updated": None})
    grid.setdefault("pinned_count", 0)  # how many leading tiles are pinned (stay on top)
    return grid


def save_grid(state: Dict[str, Any]) -> None:
    state["updated"] = _ts()
    _write_json(DATA_DIR / "grid" / "state.json", state)


def clear_grid_tiles() -> None:
    d = DATA_DIR / "grid" / "tiles"
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)


def grid_tile_path(tile_id: str) -> Path:
    return DATA_DIR / "grid" / "tiles" / f"{tile_id}.jpg"


def screenshot_path(ext: str = "png") -> Path:
    return DATA_DIR / "grid" / "screenshots" / f"{int(_ts())}.{ext}"


# ------------------------------------------------------------------ posts

def post_dir(post_id: str) -> Path:
    return DATA_DIR / "posts" / post_id


def list_posts() -> List[Dict[str, Any]]:
    posts = []
    root = DATA_DIR / "posts"
    if root.exists():
        for d in root.iterdir():
            meta = d / "meta.json"
            if meta.exists():
                posts.append(_read_json(meta, {}))
    posts.sort(key=lambda p: p.get("created", 0))
    return posts


def get_post(post_id: str) -> Optional[Dict[str, Any]]:
    meta = post_dir(post_id) / "meta.json"
    return _read_json(meta, None) if meta.exists() else None


def save_post(post: Dict[str, Any]) -> None:
    post["updated"] = _ts()
    _write_json(post_dir(post["id"]) / "meta.json", post)


def create_post(title: str) -> Dict[str, Any]:
    post = {
        "id": new_id("p"),
        "title": title or "Untitled post",
        "created": _ts(),
        "updated": _ts(),
        "published": False,
        "published_at": None,
        "photos": [],       # [{id, name, ext, profile, edited_profile}]
        "order": [],        # photo ids in suggested/manual order
        "flow": None,       # flow report from the last processing
        "processed_with": None,
    }
    for sub in ("originals", "edited", "thumbs"):
        (post_dir(post["id"]) / sub).mkdir(parents=True, exist_ok=True)
    save_post(post)
    return post


def delete_post(post_id: str) -> None:
    d = post_dir(post_id)
    if d.exists():
        shutil.rmtree(d)


def original_path(post_id: str, photo_id: str, ext: str) -> Path:
    return post_dir(post_id) / "originals" / f"{photo_id}.{ext}"


def edited_path(post_id: str, photo_id: str) -> Path:
    return post_dir(post_id) / "edited" / f"{photo_id}.jpg"


def thumb_path(post_id: str, photo_id: str) -> Path:
    return post_dir(post_id) / "thumbs" / f"{photo_id}.jpg"

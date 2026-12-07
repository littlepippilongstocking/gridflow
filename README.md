# GridFlow

A small local app that helps you keep an Instagram grid cohesive.

You create posts, drop photos into them, and GridFlow:

1. **Tone-matches** every photo to the look of your current grid (brightness, contrast, warmth, tint and saturation). It never adds, removes or retouches content: it is a global colour adjustment, like a gentle preset built from your own grid.
2. **Orders the photos inside a post** for a smooth visual flow, so the carousel drifts gradually from one mood to the next (sea, sea, coast, forest, autumn) instead of jumping around. The first photo is the cover that lands on the grid, so it is chosen to sit well next to your most recent tile.
3. **Orders your unpublished posts** so that, once they are all published, the grid reads well both across rows and down columns.

Everything runs offline on your machine with simple colour statistics. No AI service, no account, no uploads anywhere.

Your photos, grid screenshots and posts live in a local `data/` folder that is ignored by git, so this repository only ever contains code.

## Requirements

- Python 3.9 or newer
- macOS, Linux or Windows (with a bash shell for `run.sh`, or run the uvicorn command below directly)

## Run it

```bash
git clone https://github.com/littlepippilongstocking/gridflow.git
cd gridflow
./run.sh
```

Then open <http://127.0.0.1:8765>. The first run creates a virtual environment and installs the dependencies.

Without the script:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn gridflow.server:app --port 8765
```

## Workflow

1. **Upload a grid screenshot.** Take a screenshot of your profile page on your phone and upload it as is. GridFlow finds the grid (status bar, header and tab bar are ignored), slices it into tiles and computes the "target look" (palette and tone stats shown under the grid). A screenshot already cropped to the grid works too.
2. **Create a post** and **add photos** to it.
3. Press **Process**. Each photo is cropped (4:5 by default), tone-matched toward the target look, and the photos are ordered for smooth flow. Use *Show: After matching / Before* to compare with what you uploaded. Drag photos to override the order; the flow score updates.
4. **Export zip** gives you the edited photos numbered in posting order, ready to upload to Instagram from your phone or desktop.
5. Check the **Posting queue** for the suggested order of your unpublished posts, with a preview of the grid once they are all posted.
6. After you publish, press **Mark published**. The cover is added to the top of the grid as a *pending* tile. Then **upload a fresh screenshot** so the grid reflects what is really there.

> **Pinned posts:** if you keep posts pinned to the top of your profile (Instagram allows up to three), click those tiles in *Your grid* to mark them. GridFlow keeps them on top and places new posts in the row below them.

## Settings

| Setting | Default | What it does |
| --- | --- | --- |
| Match strength | 0.6 | 0 leaves photos untouched, 1 adopts the grid's tone fully. Shifts are capped so a blue sea gets warmer but never turns brown. |
| Filter | none | Optional creative look applied after matching: warm, cool, faded, vivid, moody, mono. |
| Output crop | 4:5 | Crop for exported photos: 4:5, 1:1, 3:4 or original. |
| Match contrast | on | Also pulls contrast and colour spread toward the grid, gently. |
| Grid window | 9 | How many recent tiles define the target look. Newer tiles weigh slightly more. |

Changing settings does not re-edit existing posts. Press *Process* again.

## How it works

- Colour work is done in CIE L\*a\*b\*. Each image gets a profile: mean and spread of L, a and b, mean chroma, a saturation-weighted hue histogram and a small k-means palette.
- The target look is a weighted average of the profiles of your most recent tiles.
- Tone matching works in Lab and makes small, bounded moves rather than a full statistics transfer (which pulls every photo toward a dull average):
  - **Exposure** is only nudged toward the grid — a fraction of the gap, capped — so a bright photo stays brighter than a dark one instead of everything collapsing to one brightness. Contrast is only ever increased toward a punchier grid, never compressed.
  - **White balance** aligns the colour cast toward the grid, but the shift is scaled down the more colourful a photo already is, so a vivid blue sky or teal lagoon barely moves.
  - **Vibrancy** is protected per pixel: no region is allowed to end up less colourful than it started, so a sky's hue can nudge toward the grid while its colour stays. When the grid as a whole is more vivid than the photo, saturation is gently lifted toward it. Saturation is never reduced.
- "Distance" between two images combines mean colour, contrast, saturation and a circular earth-mover distance between hue histograms. Similar scenes score low, sea versus autumn scores high.
- Ordering minimises the sum of distances between neighbours: exhaustive for up to 8 items, nearest-neighbour plus 2-opt beyond that. The post queue scores horizontal neighbours fully and vertical neighbours at 70%.
- Grid screenshots are sliced by finding the app background colour from the image border, then the thin background-only gap columns between tiles, then the tall runs of non-background rows inside the grid. Status bar text and icons are too short to count as tile rows. If nothing is detected, the image is treated as a cropped grid and split evenly.

## Data layout

```
data/
  settings.json
  grid/state.json, grid/tiles/, grid/screenshots/
  posts/<id>/meta.json, originals/, edited/, thumbs/
```

Delete `data/` to start from scratch. Set `GRIDFLOW_DATA=/some/path` to keep it elsewhere.

## Licence

MIT

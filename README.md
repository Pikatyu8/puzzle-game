# Grid Puzzle Game

A grid-based puzzle game with directional barriers, lethal poison edges, pushable and connected boxes, optional box grabbing, and a built-in visual level editor.

## Quick Start

### Running from Source

- Make sure Python 3.10+ and `pygame` are installed (`pip install pygame`).
- Run `python main.py` from the project root directory.

## Running with .exe
- Download updater from [releases](https://github.com/Pikatyu8/puzzle-game/releases/download/updater/updater.exe) and run it.
- When new version is aviable, run it again.

### Startup Modes

- `1` — Play built-in levels from `level_files/levels.json`.
- `2` — Play custom user levels from `level_files/user_levels.json` (falls back to `levels.json` if empty or missing).
- `3` — Editor playtest mode using `level_files/edit_user_level.json` (press `Enter` in-game to hot-reload changes).
- `4` — Open the Visual Level Editor directly in a separate window.

### Building with PyInstaller (Optional)

- Keep the console enabled (do not pass `--noconsole`) because the startup menu and developer console read from standard input.
- Windows build command: `pyinstaller --onefile --name PuzzleGame --add-data "level_files/levels.json;level_files" main.py`
- Place custom `user_levels.json` and `edit_user_level.json` inside a `level_files` folder next to the compiled executable.

## Gameplay Controls

### Movement and Hotkeys

- `Arrow Keys` — Move one cell (`up`, `down`, `left`, `right`) or push boxes and connected box groups in front of you.
- `Z` — Undo the last step (also restores box positions and grab state).
- `R` — Soft reset the current level (keeps undo history and manual save).
- `Shift + R` — Full reset of the current level (clears undo history and manual save).
- `S` — Save current state to the manual slot.
- `L` — Load the manual save slot.
- `X` — Toggle cell and side-panel condition overlays.
- `Enter` — Reload `level_files/edit_user_level.json` while in Editor playtest mode.
- `F2` — Open the Visual Level Editor in a separate window at any time.

### Grabbing and Dragging Boxes

- Box grabbing is enabled per level when `gamemodes.grab_boxes` is set to `true` (and allowed per box via `can_grapple`).
1. Hold down `Shift`.
2. While holding `Shift`, press an arrow key toward an adjacent box with `can_grapple: true` (and no player-blocking wall between you and the box) to grab it without spending a move step; the player gets an orange outline.
3. Keep holding `Shift` and press any arrow key to pull, slide sideways, or push the grabbed box (or its connected group) with you.
4. Release `Shift` to let go of the box.

## Visual Level Editor

You can launch the Visual Level Editor by choosing mode `4` at startup, pressing `F2` inside the game, or running `python -m src.visual_editor`.

### Interface Overview

- **Top Toolbar** — Create a new level (`New`), open or save JSON files (`Open JSON...`, `Save`, `Save As...`), write directly to the playtest file (`Save to Edit Level`), check for mistakes (`Validate`), launch a playtest window (`Test in Game`), switch between tree and grid editing (`Layout View`), or toggle live rendering (`Fast Preview`).
- **Left Panel (Level Object Tree / Layout View)** — Displays the level hierarchy cleanly like a browser console inspector without JSON syntax clutter, or switches to the interactive Layout grid and synchronized ASCII rows.
- **Right Panel (Value Editor & Documentation)** — Auto-saves every edit immediately, provides inline multi-number editors for `grid`, `start`, `step_range`, `area`, and `crop`, and displays live documentation for the selected field and its valid values.

### Editing Workflow

- **Left-click** any field in the tree to inspect or edit it; all edits auto-save into memory immediately without an Apply button.
- **Right-click** any field in the tree to open a context menu with every valid option for that field, add optional attributes, insert typed conditions/barriers/boxes, duplicate/reorder items, or open the node in a popup window.
- **Adding items** — Right-click `conditions`, `walls`, `poison`, `movable`, or `individual_cells` (or use the right-panel controls) to insert pre-structured templates.
- **Deleting fields or items** — Press `Delete` while an item is selected in the tree, click `Delete Field` / `Delete Item` in the right panel, or choose `Delete field` / `Delete item` from the right-click menu.

### Detached Popups and Layout View

- **Detached Subtree Popups** — Right-click any object or list in the tree and choose `Open in Popup Window` to open a synchronized tree window rooted at that field.
- **Layout View** — Click `Layout View` in the toolbar to switch the left panel to an interactive square-button grid (with orange bars linking adjacent tiles of the same `connected` box group) and synchronized editable ASCII rows below it.
- **Layout Symbols** — `.` empty, `S` start, `#` wall, `!` poison, `$` standalone box, `A-Z` (except `S`, `X`, `V`, `C`) connected box group, `V` visit, `~` avoid (`visit count == 0`), `X` end cell, `C` other conditions (`at_steps`, `order`, `consecutive`, `no_revisit` exceptions), `?` overlapping entities on the same cell.
- **Cell Inspection and Focus** — Left-click any square tile in Layout View to list and edit all entities on that cell; right-click a tile to replace/stack/clear symbols or jump focus to a specific entity or property (focuses inside an open Popup if present, otherwise switches to the main Object Tree).
- **Differential Sync** — Editing ASCII rows updates added, moved, and removed cells while preserving fine-tuned attributes on unchanged cells and `?` overlaps.

### Fast Preview Window

- Click **Fast Preview** in the top toolbar to open a live viewport pinned in the bottom-right corner at half the screen resolution.
- The preview updates automatically in real time as you edit fields, edit Layout View, or switch between levels.
- No active player is drawn in Fast Preview; instead, the `start` position is shown as a circle half the size of the in-game player.
- Selecting any field or value in the Object Tree (or a Popup) overlays the corresponding grid cells in semi-transparent purple inside Fast Preview.
- Click the **Hints: ON / OFF** button in the top-right header above the preview to toggle condition overlays and global requirements.

## Level Structure in the Visual Editor

### Top-Level Level Fields

- `name` — Display title of the level.
- `type` — Win rule: `condition` (satisfy all items in `conditions`) or `sequence` (match `ans` exactly).
- `grid` — Playfield size (`cols` and `rows`); defaults to `16x12` if omitted or empty.
- `start` — Starting `[x, y]` cell coordinate (0-indexed from the top-left corner).
- `gamemodes` — Optional gameplay toggles (`grab_boxes`: `true` or `false`).
- `ans` — Expected move string (for example `u r d l`) when `type` is `sequence`.
- `conditions` — List of victory conditions when `type` is `condition`.
- `movable` — List of pushable boxes and connected box groups.
- `walls` — List of solid edge barriers blocking player movement (and optionally boxes).
- `poison` — List of lethal edge barriers that kill the player if crossed (and optionally block boxes).
- `hint` — Optional hint text stored with the level.
- `layout` — Optional legacy ASCII grid strings (`S`, `#`, `!`, `~`, `X`, `V`, `C`, `$`, and group letters).

### Selecting Cells (`cells` and `except_cells`)

- `individual_cells` — List of explicit `[x, y]` coordinates (or `{cell, use_global_fill, ...}` objects inside barriers); order is preserved for `order` conditions.
- `area` — Inclusive rectangle `{"from": [x1, y1], "to": [x2, y2]}` (also accepts a list of rectangles, and `use_global_fill` inside barriers).
- `crop` — Rectangle `{"from": [x1, y1], "to": [x2, y2]}` (or nested selector) subtracted from the selection.
- `preset` — Grid-based shortcut: `corners`, `edges`, or `center`.

### Condition Types (`check`)

- `visit` — Checks how many times target `cells` are visited using `count` + `operator` (`==`, `>=`, `<=`, `>`, `<`, `!=`) or `min`/`max`, with `match` set to `all` or `any`.
- `at_steps` — Requires (`rule: "require"`) or forbids (`rule: "avoid"`) stepping on target `cells` at specific `step`, `steps`, `step_range` (`from`/`to`), or `step_expr`.
- `end_at` — Requires finishing on one of the target `cells`.
- `order` — Requires first visits to target `cells` to happen in the exact listed order.
- `consecutive` — Requires staying on target `cells` for at least `count` consecutive steps.
- `no_revisit` — Forbids visiting any cell more than once, except cells listed in `except_cells`.
- `total_steps` — Checks total steps taken using `count` and `operator`.
- `sequence` — Checks move history against `moves`, `any`, or `all` with `mode` (`contains`, `exact`, `starts_with`, `ends_with`, `not_contains`), `overlapping`, `count`/`operator`, or `min`/`max`.
- `group` — Combines nested `items` conditions using `logic` (`AND`, `OR`, `NOT`, `XOR`).

### Step Expressions (`step_expr`)

- Combine terms with `|` (OR), `&` (AND), and `!` (NOT).
- Supported tokens: `even`, `odd`, `prime`, `div:N`, `mod:N:R`, `range:A:B`, `gt:N`, `lt:N`, `gte:N`, `lte:N`.

### Barriers (`walls` and `poison`)

- `cells` — Target cells or areas where edges are placed.
- `mode` — `fill` applies `sides` to every selected cell; `perimeter` applies `sides` only around the outer border of `area` rectangles (excluding `crop`).
- `sides` — Any combination of `up`, `down`, `left`, `right`.
- `blocks` — Direction affecting the player: `both`, `exit_only` (blocks leaving the cell), or `entry_only` (blocks entering the cell).
- `box_blocks` — Direction affecting boxes (drawn as orange triangles): `both`, `exit_only`, `entry_only`, or `none` (passable for boxes from any side).
- `use_global_fill` — Available on barrier `area` and `individual_cells` items (`true` by default to inherit global `sides`, `blocks`, and `box_blocks`; set to `false` to edit local overrides per cell or area).

### Movable Objects (`movable`)

- `cells` — Initial coordinates of the box or boxes.
- `blocked_push_from` — Sides (`up`, `down`, `left`, `right`) from which the player or other boxes cannot push this box.
- `connected` — If `true`, all boxes in this entry form a rigid group that moves together.
- `can_push_others` — If `true`, this box or group can push other boxes and connected groups ahead of it.
- `can_be_pushed_by_box` — If `true`, another box or group can push this box (if `false`, only the player can push it directly).
- `can_grapple` — If `true`, the player can grab and drag this box with `Shift` when `gamemodes.grab_boxes` is enabled (always present on boxes, ignored when `grab_boxes` is `false`).
# Grid Puzzle Game

A grid-based puzzle game with directional barriers, lethal poison edges, pushable and connected boxes, optional box grabbing, and a built-in visual level editor.

## Quick Start

### Running from Source

- Make sure Python 3.10+ and `pygame` are installed (`pip install pygame`).
- Run `python main.py` from the project root directory.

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

- `Arrow Keys` — Move one cell (`up`, `down`, `left`, `right`) or push boxes in front of you.
- `Z` — Undo the last step (also restores box positions and grab state).
- `R` — Soft reset the current level (keeps undo history and manual save).
- `Shift + R` — Full reset of the current level (clears undo history and manual save).
- `S` — Save current state to the manual slot.
- `L` — Load the manual save slot.
- `X` — Toggle cell and side-panel condition overlays.
- `Enter` — Reload `level_files/edit_user_level.json` while in Editor playtest mode.
- `F2` — Open the Visual Level Editor in a separate window at any time.

### Grabbing and Dragging Boxes

- Box grabbing is enabled per level when `gamemodes.grab_boxes` is set to `true`.
- 1. Hold down `Shift`.
- 2. While holding `Shift`, press an arrow key toward an adjacent box (with no wall between you and the box) to grab it without spending a move step; the player gets an orange outline.
- 3. Keep holding `Shift` and press any arrow key to pull, slide sideways, or push the grabbed box (or its connected group) with you.
- 4. Release `Shift` to let go of the box.

## Visual Level Editor

You can launch the Visual Level Editor by choosing mode `4` at startup, pressing `F2` inside the game, or running `python -m src.visual_editor`.

### Interface Overview

- **Top Toolbar** — Create a new level (`New`), open or save JSON files (`Open JSON...`, `Save`, `Save As...`), write directly to the playtest file (`Save to Edit Level`), check for mistakes (`Validate`), launch a playtest window (`Test in Game`), or toggle live rendering (`Fast Preview`).
- **Left Panel (Level Object Tree)** — Displays the level hierarchy cleanly like a browser console inspector without braces, quotes, or JSON clutter; opens with all fields of Level 1 ready to edit.
- **Right Panel (Value Editor & Documentation)** — Automatically saves any changes you type or toggle and displays live documentation for the selected field, its valid attributes, and all accepted values.

### Editing Workflow

- **Left-click** any field in the tree to edit its value and view its documentation in the right panel; all edits auto-save into memory immediately.
- **Right-click** any field in the tree to open a context menu listing every option the game accepts for that field (condition types, operators, sides, boolean values, optional fields, duplicate/reorder/delete actions).
- **Adding items** — Right-click `conditions`, `walls`, `poison`, `movable`, or `individual_cells` (or use the button in the right panel) to insert pre-structured templates.
- **Deleting fields or items** — Press the `Delete` key while an item is selected in the tree, click `Delete Field` / `Delete Item` in the right panel, or choose `Delete field` / `Delete item` from the right-click menu.

### Fast Preview Window

- Click **Fast Preview** in the top toolbar to open a live viewport pinned in the bottom-right corner at half the screen resolution.
- The preview updates automatically in real time as you edit fields or switch between levels in the tree.
- No active player is drawn in Fast Preview; instead, the `start` position is shown as a circle half the size of the in-game player.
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
- `walls` — List of solid edge barriers blocking movement of both players and boxes.
- `poison` — List of lethal edge barriers that kill the player if crossed and block boxes.
- `hint` — Optional hint text stored with the level.
- `layout` — Optional ASCII grid strings (`S` start, `#` wall, `~` avoid, `X` end, `V` visit, `$` box, letters for connected groups).

### Selecting Cells (`cells` and `except_cells`)

- `individual_cells` — List of explicit `[x, y]` coordinates; order is preserved for `order` conditions.
- `area` — Inclusive rectangle `{"from": [x1, y1], "to": [x2, y2]}` (also accepts a list of rectangles).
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
- `blocks` — Direction affected: `both`, `exit_only` (blocks leaving the cell), or `entry_only` (blocks entering the cell).

### Movable Objects (`movable`)

- `cells` — Initial coordinates of the box or boxes.
- `blocked_push_from` — Sides (`up`, `down`, `left`, `right`) from which the player or other boxes cannot push this box.
- `connected` — If `true`, all boxes in this entry form a rigid group that moves together.
- `can_push_others` — If `true`, this box can push other standalone boxes ahead of it.
- `can_be_pushed_by_box` — If `true`, other boxes can push this box (if `false`, only the player can push it directly).
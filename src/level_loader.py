"""Level loading, ASCII layout parsing, and data normalization."""

import json
import traceback

from .barriers import BarrierParser
from .config import DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS
from .geometry import (
    direction_delta,
    extract_target_cells,
    in_bounds,
    is_coord,
    move_char_to_direction,
    normalize_moves,
    parse_bool,
    parse_grid_dims,
    to_coord,
)
from .paths import get_level_file_path


def parse_ascii_layout(level_data: dict) -> None:
    """Convert an ASCII 'layout' map inside level_data into structured grid/object fields."""
    if "layout" not in level_data:
        return

    layout = level_data["layout"]
    if not layout:
        return

    cols = max((len(row) for row in layout), default=0)
    rows = len(layout)
    if cols > 0 and rows > 0:
        level_data["grid"] = (cols, rows)

    level_data.setdefault("walls", [])
    level_data.setdefault("poison", [])
    level_data.setdefault("movable", [])
    level_data.setdefault("conditions", [])

    groups: dict[str, list[list[int]]] = {}

    for y, row in enumerate(layout):
        for x, char in enumerate(row):
            if char in (" ", "."):
                continue
            if char == "S":
                level_data["start"] = (x, y)
            elif char == "#":
                level_data["walls"].append({"cell": [x, y], "sides": "all", "type": "both"})
            elif char == "!":
                level_data["poison"].append({"cell": [x, y], "sides": "all", "type": "both"})
            elif char == "~":
                level_data["conditions"].append({"check": "visit", "cells": [[x, y]], "count": 0})
            elif char == "X":
                level_data["conditions"].append({"check": "end_at", "cells": [[x, y]]})
            elif char == "V":
                level_data["conditions"].append(
                    {"check": "visit", "cells": [[x, y]], "count": 1, "operator": ">="}
                )
            elif char == "C":
                level_data["conditions"].append({"check": "at_steps", "cells": [[x, y]], "step": 1})
            elif char == "$":
                level_data["movable"].append({"cell": [x, y]})
            elif char.isalpha() and char not in ("S", "X", "V", "C"):
                groups.setdefault(char, []).append([x, y])

    for cells in groups.values():
        level_data["movable"].append({"cells": cells, "connected": True})


def _normalize_condition_targets(cond: dict) -> None:
    """Normalize legacy coordinate lists/ranges while preserving structured 'cells' dicts."""
    if not isinstance(cond, dict):
        return

    if cond.get("check") == "group":
        for item in cond.get("items", []):
            _normalize_condition_targets(item)
        return

    if isinstance(cond.get("cells"), dict):
        return

    if any(key in cond for key in ("cell", "range", "ranges")):
        generated = extract_target_cells(cond, include_cells_list=False)
        if "cells" not in cond or not isinstance(cond["cells"], list):
            cond["cells"] = []
        cond["cells"].extend(generated)

    if "cells" in cond:
        raw_cells = cond["cells"]
        if isinstance(raw_cells, list) and len(raw_cells) > 0:
            if is_coord(raw_cells):
                cond["cells"] = [to_coord(raw_cells)]
            else:
                cond["cells"] = [to_coord(item) for item in raw_cells if is_coord(item)]


def parse_gamemodes(raw_gamemodes) -> dict[str, bool]:
    """Normalize level 'gamemodes' settings into explicit boolean flags."""
    flags = {"grab_boxes": False}
    if isinstance(raw_gamemodes, dict):
        flags["grab_boxes"] = parse_bool(raw_gamemodes.get("grab_boxes", False), default=False)
    elif isinstance(raw_gamemodes, list):
        tokens = {str(item).strip().lower() for item in raw_gamemodes}
        if tokens & {"grab_boxes", "grab", "pull", "pulling"}:
            flags["grab_boxes"] = True
    return flags


def process_level_data(data: list[dict]) -> list[dict]:
    """Normalize raw JSON level dicts into ready-to-play level structures."""
    for lvl in data:
        parse_ascii_layout(lvl)

        if "grid" in lvl:
            lvl["grid"] = parse_grid_dims(
                lvl["grid"], default=(DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS)
            )
        if "start" in lvl and is_coord(lvl["start"]):
            lvl["start"] = to_coord(lvl["start"])

        lvl["gamemodes"] = parse_gamemodes(lvl.get("gamemodes"))

        if "conditions" in lvl:
            lvl["conditions"] = [
                c for c in lvl["conditions"] if isinstance(c, dict) and c.get("check")
            ]
            for cond in lvl["conditions"]:
                _normalize_condition_targets(cond)

        grid_val = lvl.get("grid")
        g_cols, g_rows = (
            grid_val
            if isinstance(grid_val, tuple) and len(grid_val) == 2
            else (DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS)
        )
        for key in ("poison", "walls"):
            if key in lvl:
                lvl[key] = BarrierParser.parse_list(lvl[key], grid_cols=g_cols, grid_rows=g_rows)

    return data


def load_levels_from_file(filename: str, is_internal: bool = True) -> list[dict] | None:
    """Load and process levels from a JSON file inside level_files/."""
    path = get_level_file_path(filename, is_internal=is_internal)

    if not path.exists():
        print(f"[ERROR] File not found: {path}")
        return None

    try:
        print(f"[LOAD] {path}")
        with open(path, "r", encoding="utf-8") as f:
            raw_content = f.read().strip()
        if not raw_content:
            print(f"[WARN] Level file is empty: {path}")
            return None
        data = json.loads(raw_content)
        if isinstance(data, dict):
            data = [data]
        return process_level_data(data)
    except Exception as exc:
        print(f"[ERROR] Failed to parse JSON: {exc}")
        traceback.print_exc()
        return None


def calculate_target_pos(
    start: tuple[int, int] | list[int],
    ans_str: str,
    cols: int,
    rows: int,
) -> tuple[int, int]:
    """Simulate a sequence answer string to compute the expected end cell."""
    x, y = start
    for move in normalize_moves(ans_str):
        direction = move_char_to_direction(move)
        if not direction:
            continue
        dx, dy = direction_delta(direction)
        if in_bounds((x + dx, y + dy), cols, rows):
            x += dx
            y += dy
    return (x, y)
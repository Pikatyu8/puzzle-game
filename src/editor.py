"""Level editor mode helpers: template generation, validation, and hot-reload."""

import json
from pathlib import Path

from .config import DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS, EDIT_LEVEL_FILENAME
from .geometry import has_target_spec, in_bounds, is_coord, is_valid_grid_spec, parse_grid_dims, to_coord
from .level_schema import CONDITION_CHECKS, LEVEL_TYPES
from .paths import ensure_external_level_dir, get_level_file_path, get_level_style_path


def _resolve_edit_path(filename: str | Path | None = None) -> Path:
    if filename is None:
        return get_level_file_path(EDIT_LEVEL_FILENAME, is_internal=False)
    return get_level_file_path(str(filename), is_internal=False)


def create_template(filename: str | Path | None = None) -> bool:
    """Create a starter level JSON template inside level_files/."""
    ensure_external_level_dir()
    target_path = _resolve_edit_path(filename)

    template = """{
  "name": "Full Example",
  "type": "condition",
  "grid": {"cols": 10, "rows": 11},
  "start": [0, 0],
  "conditions": [
    {"check": "total_steps", "count": 136, "operator": ">="},

    {
      "check": "no_revisit",
      "except_cells": {
        "individual_cells": [
          [0,1], [0,2], [5,4], [6,4], [2,6], [2,7], [5,5], [4,7], [4,8], [5,7], [5,8]
        ]
      }
    },
    {"check": "order", "cells": {"individual_cells": [[0,2], [4,0], [7,2], [7,1], [6,1], [6,2]]}},

    {"check": "visit", "cells": {"individual_cells": [[8,1], [3,5], [4,5]]}, "count": 0, "operator": "=="},
    {"check": "visit", "cells": {"individual_cells": [[5,4]]}, "count": 8, "operator": "=="},
    {"check": "visit", "cells": {"individual_cells": [[6,4]]}, "count": 7, "operator": "=="},
    {"check": "visit", "cells": {"individual_cells": [[5,5]]}, "count": 2, "operator": "=="},
    {"check": "visit", "cells": {"individual_cells": [[2,6], [2,7]]}, "count": 2, "operator": "=="},
    {"check": "visit", "cells": {"individual_cells": [[4,7], [4,8], [5,7], [5,8]]}, "count": 5, "operator": "=="},

    {"check": "visit", "cells": {"individual_cells": [[9,10]]}},
    {"check": "visit", "cells": {"individual_cells": [[2,8]]}, "count": 1, "operator": "=="},

    {"check": "consecutive", "cells": {"individual_cells": [[0,1], [0,2]]}, "count": 3}
  ],

  "movable": [
    {
      "cells": {"area": {"from": [2, 8], "to": [3, 8]}},
      "blocked_push_from": ["up"],
      "connected": true
    }
  ],

  "walls": [
    {
      "cells": {"individual_cells": [[4,0], [4,1], [4,2]]},
      "sides": ["right"],
      "blocks": "both"
    }
  ],

  "poison": [
    {"cells": {"area": {"from": [0,5], "to": [9,10]}}, "mode": "perimeter", "sides": ["left", "down", "right"], "blocks": "both"},

    {"cells": {"area": {"from": [5,5], "to": [9,7]}},  "sides": ["down", "right"], "blocks": "entry_only"},
    {"cells": {"area": {"from": [5,8], "to": [9,10]}}, "sides": ["down", "left"],  "blocks": "entry_only"},
    {"cells": {"area": {"from": [0,8], "to": [4,10]}}, "sides": ["up", "left"],    "blocks": "entry_only"},
    {"cells": {"area": {"from": [0,5], "to": [4,7]}},  "sides": ["up", "right"],   "blocks": "entry_only"},

    {"cells": {"individual_cells": [[0,2], [1,2], [3,2], [4,2]]}, "sides": ["down"], "blocks": "both"},
    {"cells": {"individual_cells": [[2,2]]}, "sides": ["down"], "blocks": "entry_only"},

    {"cells": {"area": {"from": [5,5], "to": [9,5]}}, "sides": ["up"], "blocks": "exit_only"}
  ],

  "hint": ""
}
"""

    try:
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(template)
        print(f"[EDITOR] Template created: {target_path}")
        print("[EDITOR] Edit the file and press Enter in-game to reload.")
        return True
    except Exception as exc:
        print(f"[EDITOR] Failed to create template: {exc}")
        return False


def load_edit_level(filename: str | Path | None = None) -> list[dict] | None:
    """Load the user-editable level JSON file, creating a template if missing."""
    target_path = _resolve_edit_path(filename)
    try:
        if not target_path.exists():
            print(f"[EDITOR] File {target_path} not found. Creating template...")
            if not create_template(target_path):
                return None

        with open(target_path, "r", encoding="utf-8") as f:
            raw_content = f.read().strip()

        if not raw_content:
            print(f"[EDITOR] File is empty: {target_path}")
            return None

        data = json.loads(raw_content)
        if isinstance(data, dict):
            data = [data]

        print(f"[EDITOR] Loaded levels: {len(data)}")
        return data

    except json.JSONDecodeError as exc:
        print(f"[EDITOR] JSON syntax error: {exc}")
        print(f"[EDITOR] Please check syntax in {target_path}")
        return None
    except Exception as exc:
        print(f"[EDITOR] Load error: {exc}")
        return None


def collect_validation_messages(level_data: dict) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for a raw level dict."""
    errors: list[str] = []
    warnings: list[str] = []
    has_layout = "layout" in level_data and bool(level_data["layout"])

    if not has_layout:
        if "start" not in level_data or not is_coord(level_data["start"]):
            errors.append("Missing or invalid required field 'start' (expected [x, y] integers)")

        if "grid" not in level_data:
            warnings.append(
                f"Missing 'grid', defaulting to {DEFAULT_GRID_COLS}x{DEFAULT_GRID_ROWS}"
            )
        elif not is_valid_grid_spec(level_data["grid"]):
            errors.append("Field 'grid' must contain positive integer cols and rows")

    level_type = level_data.get("type")
    if not level_type:
        errors.append("Missing required field 'type' ('condition' or 'sequence')")
    elif level_type == "sequence":
        if not level_data.get("ans"):
            errors.append("Non-empty 'ans' is required for type='sequence'")
    elif level_type == "condition":
        if "conditions" not in level_data and not has_layout:
            errors.append("Field 'conditions' is required for type='condition'")
    elif level_type not in LEVEL_TYPES:
        warnings.append(f"Unknown level type: {level_type}")

    if not has_layout and is_coord(level_data.get("start")) and is_valid_grid_spec(level_data.get("grid")):
        gx, gy = parse_grid_dims(level_data["grid"])
        sx, sy = to_coord(level_data["start"])
        if not in_bounds((sx, sy), gx, gy):
            errors.append(f"start {[sx, sy]} is outside grid {(gx, gy)}")

    if "conditions" in level_data:
        for i, cond in enumerate(level_data["conditions"]):
            if not isinstance(cond, dict):
                errors.append(f"conditions[{i}] must be an object")
                continue
            check = cond.get("check")
            if not check:
                errors.append(f"conditions[{i}] is missing 'check'")
            elif check not in CONDITION_CHECKS:
                warnings.append(f"conditions[{i}] has unknown check '{check}'")

    if "gamemodes" in level_data and not isinstance(level_data["gamemodes"], (dict, list)):
        errors.append("Field 'gamemodes' must be an object (e.g., {'grab_boxes': true})")

    style_ref = level_data.get("style", level_data.get("level_style"))
    if style_ref is not None and not isinstance(style_ref, str):
        errors.append("Field 'style' must be a string filename inside level_styles/")
    elif isinstance(style_ref, str) and style_ref.strip():
        if not get_level_style_path(style_ref.strip()).is_file():
            warnings.append(f"Style file not found in level_styles/: '{style_ref.strip()}'")

    if "movable" in level_data:
        for i, item in enumerate(level_data["movable"]):
            if not isinstance(item, dict):
                errors.append(f"movable[{i}] must be a JSON object")
                continue
            if not has_target_spec(item):
                errors.append(f"movable[{i}] is missing target cells (e.g., 'cells')")

    return errors, warnings


def validate_level(level_data: dict) -> bool:
    """Run structural validation on a raw level dict and log results."""
    errors, warnings = collect_validation_messages(level_data)

    if errors:
        print("[EDITOR] ERRORS:")
        for err in errors:
            print(f"  - {err}")

    if warnings:
        print("[EDITOR] WARNINGS:")
        for warn in warnings:
            print(f"  - {warn}")

    if not errors and not warnings:
        print("[EDITOR] Validation passed.")

    return len(errors) == 0


def reload_edit_level(process_func, target_idx: int | None = None) -> list[dict] | None:
    """Reload, validate, and process the level(s) from edit_user_level.json."""
    print("\n" + "=" * 40)
    print("[EDITOR] Reloading level...")
    print("=" * 40)

    data = load_edit_level()
    if data is None:
        return None

    for level in data:
        level.pop("_comment", None)
        level.pop("_examples", None)
        level.pop("_note", None)

    if target_idx is not None and 0 <= target_idx < len(data):
        indices_to_validate = [target_idx]
    else:
        indices_to_validate = list(range(len(data)))

    for i in indices_to_validate:
        level = data[i]
        print(f"\n[EDITOR] Validating level {i + 1}: {level.get('name', 'Unnamed')}")
        if not validate_level(level):
            print("[EDITOR] Level contains validation errors!")
            return None

    try:
        processed = process_func(data)
        print("\n[EDITOR] Level loaded successfully!")
        return processed
    except Exception as exc:
        print(f"[EDITOR] Processing error: {exc}")
        return None


def print_editor_help() -> None:
    """Print controls and developer console commands for editor mode."""
    help_text = """
╔══════════════════════════════════════════════════════════════╗
║                         EDITOR MODE                          ║
╠══════════════════════════════════════════════════════════════╣
║  Enter    - Reload level from level_files/edit_user_level.json
║  F2       - Open Visual Level Editor window                  ║
║  R        - Soft reset player & boxes (Shift+R = full reset) ║
║  Z        - Undo last move                                   ║
║  S        - Save manual state                                ║
║  L        - Load manual state                                ║
║  X        - Toggle condition requirements overlay            ║
║  F9+F11   - Unlock developer console                         ║
╠══════════════════════════════════════════════════════════════╣
║  Console commands (after unlocking dev mode):                ║
║  1 - Print recorded move path (ans)                          ║
║  2 - Clear recorded move path                                ║
║  3 - Toggle cell coordinate overlay                          ║
║  4 - Print visited cells step table                          ║
║  5 - Toggle victory detection                                ║
╚══════════════════════════════════════════════════════════════╝
"""
    print(help_text)
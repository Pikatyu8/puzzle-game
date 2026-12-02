"""Level editor mode helpers: template generation, validation, and hot-reload."""

import json
from pathlib import Path

from .config import DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS, EDIT_LEVEL_FILENAME
from .geometry import has_target_spec, in_bounds
from .paths import ensure_external_level_dir, get_level_file_path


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
  "grid": [10, 11],
  "start": [0, 0],
  "conditions": [
    {"check": "total_steps", "count": 136, "operator": ">="},

    {"check": "no_revisit", "except": [
      [0,1], [0,2], [5,4], [6,4], [2,6], [2,7], [5,5], [4,7], [4,8], [5,7], [5,8]
    ]},
    {"check": "order", "cells": [[0,2], [4,0], [7,2], [7,1], [6,1], [6,2]]},

    {"check": "visit", "cells": [[8,1], [3,5], [4,5]], "count": 0, "operator": "=="},
    {"check": "visit", "cells": [[5,4]], "count": 8, "operator": "=="},
    {"check": "visit", "cells": [[6,4]], "count": 7, "operator": "=="},
    {"check": "visit", "cells": [[5,5]], "count": 2, "operator": "=="},
    {"check": "visit", "cells": [[2,6], [2,7]], "count": 2, "operator": "=="},
    {"check": "visit", "cells": [[4,7], [4,8], [5,7], [5,8]], "count": 5, "operator": "=="},

    {"check": "visit", "cells": [[9,10]]},
    {"check": "visit", "cells": [[2,8]], "count": 1, "operator": "=="},

    {"check": "consecutive", "cells": [[0,1], [0,2]], "count": 3}
  ],

  "movable": [
    {"range": [[2, 8], [3, 8]], "blocked": "u", "connected": true}
  ],

  "walls": [
    {"cells": [[4,0], [4,1], [4,2]], "sides": "r", "type": "both"}
  ],

  "poison": [
    {"range": [[0,5], [9,10]], "mode": "perimeter", "sides": "ldr", "type": "both"},

    {"range": [[5,5], [9,7]],  "sides": "dr", "type": "outer"},
    {"range": [[5,8], [9,10]], "sides": "dl", "type": "outer"},
    {"range": [[0,8], [4,10]], "sides": "ul", "type": "outer"},
    {"range": [[0,5], [4,7]],  "sides": "ur", "type": "outer"},

    {"cells": [[0,2], [1,2], [3,2], [4,2]], "sides": "d", "type": "both"},
    {"cell": [2,2], "sides": "d", "type": "outer"},

    {"range": [[5,5], [9,5]], "sides": "u", "type": "inner"}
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
            data = json.load(f)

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


def validate_level(level_data: dict) -> bool:
    """Run basic structural validation on a raw level dict."""
    errors: list[str] = []
    warnings: list[str] = []
    has_layout = "layout" in level_data

    if "start" not in level_data and not has_layout:
        errors.append("Missing required field 'start'")

    if "grid" not in level_data and not has_layout:
        warnings.append(
            f"Missing 'grid', defaulting to {DEFAULT_GRID_COLS}x{DEFAULT_GRID_ROWS}"
        )

    level_type = level_data.get("type", "sequence")
    if level_type == "sequence":
        if "ans" not in level_data:
            errors.append("Field 'ans' is required for type='sequence'")
    elif level_type == "condition":
        if "conditions" not in level_data and not has_layout:
            errors.append("Field 'conditions' is required for type='condition'")
    else:
        warnings.append(f"Unknown level type: {level_type}")

    if "start" in level_data and "grid" in level_data:
        gx, gy = level_data["grid"]
        if not in_bounds(level_data["start"], gx, gy):
            errors.append(f"start {level_data['start']} is outside grid {level_data['grid']}")

    if "movable" in level_data:
        for i, item in enumerate(level_data["movable"]):
            if not isinstance(item, dict):
                errors.append(f"movable[{i}] must be a JSON object")
                continue
            if not has_target_spec(item):
                errors.append(f"movable[{i}] is missing target coordinates (cell/cells/range/ranges)")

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


def reload_edit_level(process_func) -> list[dict] | None:
    """Reload, validate, and process the level from edit_user_level.json."""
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

    for i, level in enumerate(data):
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
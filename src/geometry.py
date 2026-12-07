"""Grid coordinates, directions, sides, and unified cell-selector utilities."""

from typing import Iterable, TypeGuard

UP = "up"
DOWN = "down"
LEFT = "left"
RIGHT = "right"
ALL_SIDES = (UP, DOWN, LEFT, RIGHT)

SIDE_MAP = {
    "u": UP,
    "d": DOWN,
    "l": LEFT,
    "r": RIGHT,
    "up": UP,
    "down": DOWN,
    "left": LEFT,
    "right": RIGHT,
}

OPPOSITE_SIDE = {
    UP: DOWN,
    DOWN: UP,
    LEFT: RIGHT,
    RIGHT: LEFT,
}

DIRECTION_DELTA = {
    UP: (0, -1),
    DOWN: (0, 1),
    LEFT: (-1, 0),
    RIGHT: (1, 0),
}

MOVE_TO_DIR = {
    "u": UP,
    "d": DOWN,
    "l": LEFT,
    "r": RIGHT,
}

MOVE_ALIASES = {
    "up": "u",
    "down": "d",
    "left": "l",
    "right": "r",
    "u": "u",
    "d": "d",
    "l": "l",
    "r": "r",
}

MOVE_ARROWS = {
    "u": "↑",
    "d": "↓",
    "l": "←",
    "r": "→",
}

NAMED_CELL_PRESETS = ("corners", "edges", "center")


def _is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def parse_bool(value, default: bool = False) -> bool:
    """Safely parse boolean flags that may arrive as booleans or strings from JSON."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("true", "1", "yes"):
            return True
        if normalized in ("false", "0", "no", ""):
            return False
    if value is None:
        return default
    return bool(value)


def in_bounds(pos: tuple[int, int] | list[int], cols: int, rows: int) -> bool:
    """Return True if (x, y) lies within grid dimensions [0..cols-1, 0..rows-1]."""
    return 0 <= pos[0] < cols and 0 <= pos[1] < rows


def is_coord(item) -> bool:
    """Return True if item represents a valid 2D numeric coordinate [x, y] or {x, y}."""
    if isinstance(item, (list, tuple)) and len(item) == 2:
        return _is_number(item[0]) and _is_number(item[1])
    if isinstance(item, dict) and "x" in item and "y" in item:
        return _is_number(item["x"]) and _is_number(item["y"])
    return False


def to_coord(item) -> tuple[int, int]:
    """Convert [x, y] or {'x': x, 'y': y} into an integer (x, y) tuple."""
    if isinstance(item, dict) and "x" in item and "y" in item:
        if not (_is_number(item["x"]) and _is_number(item["y"])):
            raise ValueError(f"Invalid coordinate object: {item}")
        return (int(item["x"]), int(item["y"]))
    if isinstance(item, (list, tuple)) and len(item) == 2:
        if not (_is_number(item[0]) and _is_number(item[1])):
            raise ValueError(f"Invalid coordinate pair: {item}")
        return (int(item[0]), int(item[1]))
    raise ValueError(f"Unsupported coordinate format: {item}")


def _to_positive_int(value: object, fallback: int) -> int:
    if _is_number(value):
        num = int(value)
        return num if num > 0 else fallback
    if isinstance(value, str):
        try:
            num = int(value.strip())
            return num if num > 0 else fallback
        except ValueError:
            return fallback
    return fallback


def parse_grid_dims(grid_spec, default: tuple[int, int] = (16, 12)) -> tuple[int, int]:
    """Parse grid size from [cols, rows] or {'cols': ..., 'rows': ...} with per-axis fallback."""
    def_cols, def_rows = default
    raw_cols: object = None
    raw_rows: object = None

    if isinstance(grid_spec, (list, tuple)) and len(grid_spec) == 2:
        raw_cols, raw_rows = grid_spec[0], grid_spec[1]
    elif isinstance(grid_spec, dict):
        raw_cols = grid_spec.get("cols", grid_spec.get("width"))
        raw_rows = grid_spec.get("rows", grid_spec.get("height"))

    return (
        _to_positive_int(raw_cols, def_cols),
        _to_positive_int(raw_rows, def_rows),
    )


def is_valid_grid_spec(grid_spec) -> bool:
    """Return True if grid_spec defines positive integer cols and rows."""
    if isinstance(grid_spec, (list, tuple)) and len(grid_spec) == 2:
        return _is_number(grid_spec[0]) and _is_number(grid_spec[1]) and grid_spec[0] > 0 and grid_spec[1] > 0
    if isinstance(grid_spec, dict):
        cols = grid_spec.get("cols", grid_spec.get("width"))
        rows = grid_spec.get("rows", grid_spec.get("height"))
        return _is_number(cols) and _is_number(rows) and cols > 0 and rows > 0
    return False


def parse_direction(value) -> str | None:
    """Convert a direction alias ('u', 'up', etc.) to canonical direction string."""
    if isinstance(value, str):
        return SIDE_MAP.get(value.strip().lower())
    return None


def parse_sides(sides_raw, default_all: bool = True) -> list[str]:
    """Parse side specifications from a string ('ud', 'all', 'left') or list."""
    if not sides_raw:
        return list(ALL_SIDES) if default_all else []

    if isinstance(sides_raw, str):
        normalized = sides_raw.strip().lower()
        if normalized in ("all", "box", "square", "lrud", "udlr"):
            return list(ALL_SIDES)
        if normalized in SIDE_MAP:
            return [SIDE_MAP[normalized]]

        result = []
        for ch in normalized:
            if ch in SIDE_MAP:
                side = SIDE_MAP[ch]
                if side not in result:
                    result.append(side)
        if result:
            return result
        return list(ALL_SIDES) if default_all else []

    if isinstance(sides_raw, Iterable):
        result = []
        for entry in sides_raw:
            side = parse_direction(entry)
            if side and side not in result:
                result.append(side)
        if result:
            return result
        return list(ALL_SIDES) if default_all else []

    return list(ALL_SIDES) if default_all else []


def opposite_side(side: str) -> str:
    """Return the opposite side for a canonical direction."""
    return OPPOSITE_SIDE.get(side, side)


def direction_delta(direction: str) -> tuple[int, int]:
    """Return the (dx, dy) step vector for a canonical direction."""
    return DIRECTION_DELTA[direction]


def move_char_to_direction(move_char: str) -> str | None:
    """Convert a short move code ('u', 'd', 'l', 'r') to a canonical direction."""
    return MOVE_TO_DIR.get(move_char)


def get_step_direction(current_pos: tuple[int, int], next_pos: tuple[int, int]) -> str | None:
    """Determine the movement direction between two adjacent grid cells."""
    cx, cy = current_pos
    nx, ny = next_pos
    if nx > cx:
        return RIGHT
    if nx < cx:
        return LEFT
    if ny > cy:
        return DOWN
    if ny < cy:
        return UP
    return None


def normalize_moves(moves_spec) -> list[str]:
    """Normalize a string or list of move names into ['u', 'd', 'l', 'r'] codes."""
    if isinstance(moves_spec, str):
        tokens = moves_spec.lower().split()
    elif isinstance(moves_spec, list):
        tokens = [str(m).lower() for m in moves_spec]
    else:
        return []

    return [MOVE_ALIASES[token] for token in tokens if token in MOVE_ALIASES]


def are_neighbors(pos1: tuple[int, int], pos2: tuple[int, int]) -> bool:
    """Return True if two cells are orthogonally adjacent."""
    dx = abs(pos1[0] - pos2[0])
    dy = abs(pos1[1] - pos2[1])
    return (dx == 1 and dy == 0) or (dx == 0 and dy == 1)


def generate_rect_cells(start, end) -> list[tuple[int, int]]:
    """Generate all integer cell coordinates inside an inclusive rectangle."""
    sx, sy = to_coord(start)
    ex, ey = to_coord(end)
    return [
        (x, y)
        for x in range(min(sx, ex), max(sx, ex) + 1)
        for y in range(min(sy, ey), max(sy, ey) + 1)
    ]


def generate_perimeter_edges(start, end, sides: Iterable[str]) -> list[tuple[tuple[int, int], str]]:
    """Generate (cell, side) pairs along the outer perimeter of a rectangle."""
    sx, sy = to_coord(start)
    ex, ey = to_coord(end)
    x1, x2 = min(sx, ex), max(sx, ex)
    y1, y2 = min(sy, ey), max(sy, ey)

    sides_set = set(sides)
    result = []
    if LEFT in sides_set:
        result.extend(((x1, y), LEFT) for y in range(y1, y2 + 1))
    if RIGHT in sides_set:
        result.extend(((x2, y), RIGHT) for y in range(y1, y2 + 1))
    if UP in sides_set:
        result.extend(((x, y1), UP) for x in range(x1, x2 + 1))
    if DOWN in sides_set:
        result.extend(((x, y2), DOWN) for x in range(x1, x2 + 1))
    return result


def resolve_named_cells(cells_spec, grid_cols: int, grid_rows: int) -> list[tuple[int, int]]:
    """Resolve named cell presets ('corners', 'edges', 'center') or coordinate lists."""
    if isinstance(cells_spec, list):
        return [to_coord(c) for c in cells_spec if is_coord(c)]
    if cells_spec == "corners" and grid_cols > 0 and grid_rows > 0:
        return [
            (0, 0),
            (grid_cols - 1, 0),
            (0, grid_rows - 1),
            (grid_cols - 1, grid_rows - 1),
        ]
    if cells_spec == "edges" and grid_cols > 0 and grid_rows > 0:
        edges = set()
        for x in range(grid_cols):
            edges.add((x, 0))
            edges.add((x, grid_rows - 1))
        for y in range(grid_rows):
            edges.add((0, y))
            edges.add((grid_cols - 1, y))
        return list(edges)
    if cells_spec == "center" and grid_cols > 0 and grid_rows > 0:
        return [(grid_cols // 2, grid_rows // 2)]
    return []


def extract_area_rects(area_spec) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Extract valid (from_coord, to_coord) pairs from an area dict or list of area dicts."""
    rects: list[tuple[tuple[int, int], tuple[int, int]]] = []
    if isinstance(area_spec, dict):
        if "from" in area_spec and "to" in area_spec:
            if is_coord(area_spec["from"]) and is_coord(area_spec["to"]):
                rects.append((to_coord(area_spec["from"]), to_coord(area_spec["to"])))
    elif isinstance(area_spec, list):
        for entry in area_spec:
            if isinstance(entry, dict) and "from" in entry and "to" in entry:
                if is_coord(entry["from"]) and is_coord(entry["to"]):
                    rects.append((to_coord(entry["from"]), to_coord(entry["to"])))
            elif (
                isinstance(entry, (list, tuple))
                and len(entry) == 2
                and is_coord(entry[0])
                and is_coord(entry[1])
            ):
                rects.append((to_coord(entry[0]), to_coord(entry[1])))
    return rects


def extract_cell_coord(entry) -> tuple[int, int] | None:
    """Extract (x, y) from either a coordinate [x, y] or a barrier cell dict {'cell': [x, y], ...}."""
    if is_coord(entry):
        return to_coord(entry)
    if isinstance(entry, dict) and is_coord(entry.get("cell")):
        return to_coord(entry["cell"])
    return None


def resolve_cell_selector(spec, grid_cols: int = 0, grid_rows: int = 0) -> list[tuple[int, int]]:
    """
    Resolve either the structured 'cells' dict or legacy cell specifications.

    Structured dict format:
        {
            "individual_cells": [[0, 0], [1, 1]],
            "area": {"from": [2, 2], "to": [5, 5]},   # or list of {"from", "to"}
            "crop": {"from": [3, 3], "to": [4, 4]},   # or list / nested selector
            "preset": "corners"                        # "corners" | "edges" | "center"
        }
    """
    if spec is None:
        return []

    if isinstance(spec, str):
        return resolve_named_cells(spec, grid_cols, grid_rows)

    if isinstance(spec, list):
        if is_coord(spec):
            return [to_coord(spec)]
        collected: list[tuple[int, int]] = []
        for item in spec:
            collected.extend(resolve_cell_selector(item, grid_cols, grid_rows))
        return list(dict.fromkeys(collected))

    if isinstance(spec, dict):
        cells: list[tuple[int, int]] = []

        if "from" in spec and "to" in spec:
            if is_coord(spec["from"]) and is_coord(spec["to"]):
                cells.extend(generate_rect_cells(spec["from"], spec["to"]))

        if "x" in spec and "y" in spec and is_coord(spec):
            cells.append(to_coord(spec))

        if "cell" in spec and is_coord(spec["cell"]):
            cells.append(to_coord(spec["cell"]))

        for c in spec.get("individual_cells", []) or []:
            coord = extract_cell_coord(c)
            if coord is not None:
                cells.append(coord)

        for area_key in ("area", "areas"):
            if area_key in spec and spec[area_key] is not None:
                for start, end in extract_area_rects(spec[area_key]):
                    cells.extend(generate_rect_cells(start, end))

        for range_key in ("range", "ranges"):
            raw_range = spec.get(range_key)
            if raw_range is None:
                continue
            if (
                isinstance(raw_range, (list, tuple))
                and len(raw_range) == 2
                and is_coord(raw_range[0])
                and is_coord(raw_range[1])
            ):
                cells.extend(generate_rect_cells(raw_range[0], raw_range[1]))
            else:
                for start, end in extract_area_rects(raw_range):
                    cells.extend(generate_rect_cells(start, end))

        preset = spec.get("preset")
        if isinstance(preset, str) and preset:
            cells.extend(resolve_named_cells(preset, grid_cols, grid_rows))
        elif isinstance(preset, list):
            for p in preset:
                if isinstance(p, str) and p:
                    cells.extend(resolve_named_cells(p, grid_cols, grid_rows))

        cropped: set[tuple[int, int]] = set()
        for crop_key in ("crop", "crops"):
            if crop_key in spec and spec[crop_key] is not None:
                cropped.update(resolve_cell_selector(spec[crop_key], grid_cols, grid_rows))

        return list(dict.fromkeys(c for c in cells if c not in cropped))

    return []


def has_target_spec(item) -> bool:
    """Return True if a dict contains any standard target coordinate keys."""
    return isinstance(item, dict) and any(
        key in item for key in ("cell", "cells", "range", "ranges")
    )


def extract_target_shapes(item: dict) -> list[tuple]:
    """Extract normalized ('cell', (x, y)) and ('range', start, end) targets from a dict."""
    targets = []

    if "cell" in item and is_coord(item["cell"]):
        targets.append(("cell", to_coord(item["cell"])))

    if "cells" in item and isinstance(item["cells"], list):
        for coord in item["cells"]:
            if is_coord(coord):
                targets.append(("cell", to_coord(coord)))

    if "range" in item:
        r = item["range"]
        if isinstance(r, (list, tuple)) and len(r) == 2 and is_coord(r[0]) and is_coord(r[1]):
            targets.append(("range", to_coord(r[0]), to_coord(r[1])))

    if "ranges" in item and isinstance(item["ranges"], list):
        for r in item["ranges"]:
            if isinstance(r, (list, tuple)) and len(r) == 2 and is_coord(r[0]) and is_coord(r[1]):
                targets.append(("range", to_coord(r[0]), to_coord(r[1])))

    return targets


def extract_target_cells(
    item: dict,
    include_cells_list: bool = True,
    grid_cols: int = 0,
    grid_rows: int = 0,
) -> list[tuple[int, int]]:
    """Expand 'cell', 'cells' (dict/list/str), 'range', and 'ranges' into cell tuples."""
    cells: list[tuple[int, int]] = []

    if "cell" in item and is_coord(item["cell"]):
        cells.append(to_coord(item["cell"]))

    if "cells" in item:
        cells_spec = item["cells"]
        if isinstance(cells_spec, dict):
            cells.extend(resolve_cell_selector(cells_spec, grid_cols, grid_rows))
        elif include_cells_list and isinstance(cells_spec, list):
            cells.extend(resolve_cell_selector(cells_spec, grid_cols, grid_rows))

    if "range" in item:
        r = item["range"]
        if isinstance(r, (list, tuple)) and len(r) == 2 and is_coord(r[0]) and is_coord(r[1]):
            cells.extend(generate_rect_cells(r[0], r[1]))

    if "ranges" in item and isinstance(item["ranges"], list):
        for r in item["ranges"]:
            if isinstance(r, (list, tuple)) and len(r) == 2 and is_coord(r[0]) and is_coord(r[1]):
                cells.extend(generate_rect_cells(r[0], r[1]))

    return list(dict.fromkeys(cells))
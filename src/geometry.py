"""Grid coordinates, directions, sides, and target selector utilities."""

from typing import Iterable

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


def in_bounds(pos: tuple[int, int] | list[int], cols: int, rows: int) -> bool:
    """Return True if (x, y) lies within grid dimensions [0..cols-1, 0..rows-1]."""
    return 0 <= pos[0] < cols and 0 <= pos[1] < rows


def is_coord(item) -> bool:
    """Return True if item represents a 2D numeric coordinate [x, y]."""
    return (
        isinstance(item, (list, tuple))
        and len(item) == 2
        and isinstance(item[0], (int, float))
        and isinstance(item[1], (int, float))
    )


def to_coord(item) -> tuple[int, int]:
    """Convert a 2-element sequence into an integer (x, y) tuple."""
    return (int(item[0]), int(item[1]))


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
    x1, y1 = int(start[0]), int(start[1])
    x2, y2 = int(end[0]), int(end[1])
    return [
        (x, y)
        for x in range(min(x1, x2), max(x1, x2) + 1)
        for y in range(min(y1, y2), max(y1, y2) + 1)
    ]


def generate_perimeter_edges(start, end, sides: Iterable[str]) -> list[tuple[tuple[int, int], str]]:
    """Generate (cell, side) pairs along the outer perimeter of a rectangle."""
    x1 = min(int(start[0]), int(end[0]))
    y1 = min(int(start[1]), int(end[1]))
    x2 = max(int(start[0]), int(end[0]))
    y2 = max(int(start[1]), int(end[1]))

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


def has_target_spec(item) -> bool:
    """Return True if a dict contains any standard target coordinate keys."""
    return isinstance(item, dict) and any(
        key in item for key in ("cell", "cells", "range", "ranges")
    )


def extract_target_shapes(item: dict) -> list[tuple]:
    """Extract normalized ('cell', (x, y)) and ('range', start, end) targets from a dict."""
    targets = []

    if "cell" in item:
        targets.append(("cell", to_coord(item["cell"])))

    if "cells" in item and isinstance(item["cells"], list):
        for coord in item["cells"]:
            targets.append(("cell", to_coord(coord)))

    if "range" in item:
        r = item["range"]
        targets.append(("range", to_coord(r[0]), to_coord(r[1])))

    if "ranges" in item:
        for r in item["ranges"]:
            targets.append(("range", to_coord(r[0]), to_coord(r[1])))

    return targets


def extract_target_cells(item: dict, include_cells_list: bool = True) -> list[tuple[int, int]]:
    """Expand 'cell', 'cells', 'range', and 'ranges' fields into a list of cell tuples."""
    cells = []

    if "cell" in item:
        cells.append(to_coord(item["cell"]))

    if include_cells_list and "cells" in item and isinstance(item["cells"], list):
        for coord in item["cells"]:
            cells.append(to_coord(coord))

    if "range" in item:
        r = item["range"]
        cells.extend(generate_rect_cells(r[0], r[1]))

    if "ranges" in item:
        for r in item["ranges"]:
            cells.extend(generate_rect_cells(r[0], r[1]))

    return cells


def resolve_named_cells(cells_spec, grid_cols: int, grid_rows: int) -> list[tuple[int, int]]:
    """Resolve cell lists or named cell presets ('corners', 'edges', 'center')."""
    if isinstance(cells_spec, list):
        return [tuple(c) for c in cells_spec]
    if cells_spec == "corners":
        return [
            (0, 0),
            (grid_cols - 1, 0),
            (0, grid_rows - 1),
            (grid_cols - 1, grid_rows - 1),
        ]
    if cells_spec == "edges":
        edges = set()
        for x in range(grid_cols):
            edges.add((x, 0))
            edges.add((x, grid_rows - 1))
        for y in range(grid_rows):
            edges.add((0, y))
            edges.add((grid_cols - 1, y))
        return list(edges)
    if cells_spec == "center":
        return [(grid_cols // 2, grid_rows // 2)]
    return []
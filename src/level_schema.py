"""Single source of truth for level JSON schema, empty templates, and editor documentation."""

import copy
from dataclasses import dataclass
from typing import Any, Callable

from .geometry import ALL_SIDES, parse_bool

LEVEL_TYPES = ("condition", "sequence")

CONDITION_CHECKS = (
    "visit",
    "at_steps",
    "end_at",
    "order",
    "consecutive",
    "no_revisit",
    "total_steps",
    "sequence",
    "group",
)

OPERATORS = {
    "==": lambda a, b: a == b,
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    "<": lambda a, b: a < b,
    "!=": lambda a, b: a != b,
    "=": lambda a, b: a == b,
}

OP_SYMBOLS = {
    "==": "=",
    "=": "=",
    ">=": "≥",
    "<=": "≤",
    ">": ">",
    "<": "<",
    "!=": "≠",
}

OPERATORS_LIST = ("==", ">=", "<=", ">", "<", "!=")
MATCH_MODES = ("all", "any")
STEP_RULES = ("require", "avoid")

SEQUENCE_MODE_SYMBOLS = {
    "contains": "",
    "exact": "= ",
    "starts_with": "start ",
    "ends_with": "end ",
    "not_contains": "no ",
}
SEQUENCE_MODES = tuple(SEQUENCE_MODE_SYMBOLS.keys())

GROUP_LOGICS = ("AND", "OR", "NOT", "XOR")
BARRIER_BLOCK_MODES = ("both", "exit_only", "entry_only")
BARRIER_BOX_BLOCK_MODES = ("both", "exit_only", "entry_only", "none")

BLOCK_TYPE_MAP = {
    "both": "both",
    "both_ways": "both",
    "inner": "inner",
    "exit": "inner",
    "exit_only": "inner",
    "outer": "outer",
    "entry": "outer",
    "entry_only": "outer",
    "none": "none",
    "passable": "none",
}

BARRIER_FILL_MODES = ("fill", "perimeter")
SIDE_NAMES = ALL_SIDES


@dataclass(frozen=True)
class FieldSpec:
    """Schema metadata describing a JSON field or sub-attribute."""

    name: str
    value_type: str
    description: str
    enum_options: tuple[tuple[str, str], ...] = ()
    default_factory: Callable[[], Any] | None = None
    optional_children: tuple[str, ...] = ()
    extra_notes: str = ""


def create_empty_cells_selector() -> dict:
    """Create a blank self-explanatory cells selector object."""
    return {
        "individual_cells": [],
        "area": {"from": [None, None], "to": [None, None]},
        "crop": {"from": [None, None], "to": [None, None]},
    }


def create_empty_barrier_cells_selector() -> dict:
    """Create a blank cells selector for walls/poison with per-area use_global_fill."""
    return {
        "individual_cells": [],
        "area": {"from": [None, None], "to": [None, None], "use_global_fill": True},
        "crop": {"from": [None, None], "to": [None, None]},
    }


def create_empty_barrier_cell_item(pos: tuple[int, int] = (0, 0)) -> dict:
    """Create a barrier individual_cells entry inheriting global rules by default."""
    return {
        "cell": [pos[0], pos[1]],
        "use_global_fill": True,
    }


def create_empty_condition(check_type: str = "") -> dict:
    """Create an empty condition object pre-populated for the given check type."""
    if check_type == "visit":
        return {
            "check": "visit",
            "cells": create_empty_cells_selector(),
            "count": 1,
            "operator": ">=",
            "match": "all",
        }
    if check_type == "at_steps":
        return {
            "check": "at_steps",
            "cells": create_empty_cells_selector(),
            "rule": "require",
            "step": None,
            "steps": [],
            "step_range": {"from": None, "to": None},
            "step_expr": "",
            "match": "all",
        }
    if check_type == "end_at":
        return {
            "check": "end_at",
            "cells": create_empty_cells_selector(),
        }
    if check_type == "order":
        return {
            "check": "order",
            "cells": {"individual_cells": []},
        }
    if check_type == "consecutive":
        return {
            "check": "consecutive",
            "cells": create_empty_cells_selector(),
            "count": 2,
            "match": "all",
        }
    if check_type == "no_revisit":
        return {
            "check": "no_revisit",
            "except_cells": create_empty_cells_selector(),
        }
    if check_type == "total_steps":
        return {
            "check": "total_steps",
            "count": 0,
            "operator": "==",
        }
    if check_type == "sequence":
        return {
            "check": "sequence",
            "mode": "contains",
            "moves": "",
            "count": 1,
            "operator": ">=",
            "overlapping": False,
        }
    if check_type == "group":
        return {
            "check": "group",
            "logic": "AND",
            "items": [],
        }
    return {
        "check": "",
        "cells": create_empty_cells_selector(),
    }


def create_empty_barrier() -> dict:
    """Create an empty wall or poison barrier object."""
    return {
        "cells": create_empty_barrier_cells_selector(),
        "mode": "fill",
        "sides": ["up", "down", "left", "right"],
        "blocks": "both",
        "box_blocks": "both",
    }


def create_empty_movable() -> dict:
    """Create an empty movable object definition."""
    return {
        "cells": create_empty_cells_selector(),
        "blocked_push_from": [],
        "connected": False,
        "can_push_others": True,
        "can_be_pushed_by_box": True,
        "can_grapple": True,
    }


def create_empty_gamemodes() -> dict:
    """Create default gameplay mode toggles for a level."""
    return {
        "grab_boxes": False,
    }


def create_empty_level() -> dict:
    """Create a blank first-level skeleton with all top-level fields initialized."""
    return {
        "name": "",
        "type": "",
        "grid": {"cols": None, "rows": None},
        "start": [None, None],
        "gamemodes": create_empty_gamemodes(),
        "ans": "",
        "conditions": [],
        "movable": [],
        "walls": [],
        "poison": [],
        "hint": "",
    }


CONDITION_CHECK_OPTIONS: tuple[tuple[str, str], ...] = (
    ("visit", "Require cells to be visited a specific number of times (count + operator or min/max)."),
    ("at_steps", "Require or forbid visiting cells at specific step indices or step_expr patterns."),
    ("end_at", "Player must finish the level standing on one of the selected cells."),
    ("order", "First visits to cells must occur strictly in the listed sequence."),
    ("consecutive", "Player must remain on target cells for N consecutive steps."),
    ("no_revisit", "Forbid visiting any cell more than once (except cells in except_cells)."),
    ("total_steps", "Constrain the total number of steps taken before winning."),
    ("sequence", "Constrain the move sequence ('u d l r') using contains/exact/starts_with/ends_with/not_contains."),
    ("group", "Combine multiple nested conditions using AND, OR, NOT, or XOR logic."),
)

CONDITION_ATTR_DOCS: dict[str, tuple[str, ...]] = {
    "visit": ("check", "cells", "count", "operator", "min", "max", "match"),
    "at_steps": ("check", "cells", "rule", "step", "steps", "step_range", "step_expr", "match"),
    "end_at": ("check", "cells"),
    "order": ("check", "cells"),
    "consecutive": ("check", "cells", "count", "match"),
    "no_revisit": ("check", "except_cells"),
    "total_steps": ("check", "count", "operator"),
    "sequence": ("check", "mode", "moves", "any", "all", "overlapping", "count", "operator", "min", "max"),
    "group": ("check", "logic", "items"),
}

FIELD_SPECS: dict[str, FieldSpec] = {
    "level": FieldSpec(
        name="level",
        value_type="dict",
        description=(
            "A single puzzle level definition containing grid dimensions, start position, barriers, movables, and win conditions.\n\n"
            "Editor QoL (Fast Preview click-to-fill):\n"
            "  • Open 'Fast Preview' and select any coordinate field (start, from, to, cell, or an item in individual_cells), "
            "then click any cell on the preview grid to fill its [x, y] coordinates automatically.\n"
            "  • For rectangles (area / crop): select 'from' -> click a cell, then select 'to' -> click a cell.\n"
            "  • Select an 'individual_cells' list and click cells on the preview grid to append them one by one."
        ),
        optional_children=("name", "type", "style", "grid", "start", "gamemodes", "ans", "conditions", "movable", "walls", "poison", "hint", "layout"),
    ),
    "name": FieldSpec(
        name="name",
        value_type="string",
        description="Type the name of your map here.",
        default_factory=lambda: "",
    ),
    "type": FieldSpec(
        name="type",
        value_type="enum",
        description="Defines how the player wins the level.",
        enum_options=(
            ("condition", "Win when all rules in 'conditions' are satisfied simultaneously."),
            ("sequence", "Win when the player's entire move history matches 'ans' exactly."),
        ),
        default_factory=lambda: "condition",
    ),
    "grid": FieldSpec(
        name="grid",
        value_type="grid_size",
        description="Playfield grid size in cells (columns and rows). Defaults to 16x12 if omitted.",
        optional_children=("cols", "rows"),
        default_factory=lambda: {"cols": None, "rows": None},
    ),
    "cols": FieldSpec(
        name="cols",
        value_type="int",
        description="Number of columns (horizontal width) of the grid.",
        default_factory=lambda: 10,
    ),
    "rows": FieldSpec(
        name="rows",
        value_type="int",
        description="Number of rows (vertical height) of the grid.",
        default_factory=lambda: 10,
    ),
    "start": FieldSpec(
        name="start",
        value_type="coord",
        description="Starting cell coordinate [x, y] where the player spawns (0-indexed from top-left).",
        default_factory=lambda: [0, 0],
    ),
    "cell": FieldSpec(
        name="cell",
        value_type="coord",
        description="Grid coordinate [x, y] for this barrier cell entry.",
        default_factory=lambda: [0, 0],
    ),
    "use_global_fill": FieldSpec(
        name="use_global_fill",
        value_type="bool",
        description="If true, uses global sides, blocks, and box_blocks from the parent barrier. Set to false to configure local values (switching back to true deletes local overrides).",
        default_factory=lambda: True,
    ),
    "ans": FieldSpec(
        name="ans",
        value_type="moves",
        description="Expected move solution string (e.g., 'u d l r' or 'up right down') used when type is 'sequence'.",
        default_factory=lambda: "",
    ),
    "style": FieldSpec(
        name="style",
        value_type="string",
        description="Optional custom style filename (e.g., 'dim_poison_white_walls') loaded from the level_styles/ directory.",
        default_factory=lambda: "",
    ),
    "hint": FieldSpec(
        name="hint",
        value_type="string",
        description="Optional hint text stored with the level.",
        default_factory=lambda: "",
    ),
    "layout": FieldSpec(
        name="layout",
        value_type="list",
        description="Optional ASCII grid strings: S=start, #=wall, !=poison, ~=avoid, X=end_at, V=visit, C=other condition, $=box, other letters=connected box group.",
        default_factory=list,
    ),
    "conditions": FieldSpec(
        name="conditions",
        value_type="list",
        description="List of victory conditions that must all be satisfied when type is 'condition'. Right-click to add a condition by type.",
        default_factory=list,
    ),
    "condition_item": FieldSpec(
        name="condition",
        value_type="dict",
        description="A single victory condition rule. Set 'check' first to see its specific attributes.",
        optional_children=("check", "cells", "count", "operator", "min", "max", "match", "rule", "step", "steps", "step_range", "step_expr", "except_cells", "mode", "moves", "any", "all", "overlapping", "logic", "items"),
        default_factory=create_empty_condition,
    ),
    "check": FieldSpec(
        name="check",
        value_type="enum",
        description="Condition type specifying what rule is evaluated.",
        enum_options=CONDITION_CHECK_OPTIONS,
        default_factory=lambda: "visit",
    ),
    "cells": FieldSpec(
        name="cells",
        value_type="cells",
        description=(
            "Target cells selector. Combines individual_cells + area + preset and removes crop.\n"
            "  - individual_cells: explicit list of [x, y] points (or cell rule objects on barriers).\n"
            "  - area: inclusive rectangle {from: [x1, y1], to: [x2, y2]} (or list of areas).\n"
            "  - crop: rectangle {from: [x1, y1], to: [x2, y2]} (or selector) subtracted from the selection.\n"
            "  - preset: named shortcut ('corners', 'edges', 'center')."
        ),
        optional_children=("individual_cells", "area", "crop", "preset"),
        default_factory=create_empty_cells_selector,
    ),
    "except_cells": FieldSpec(
        name="except_cells",
        value_type="cells",
        description="Cells excluded from the no_revisit rule (revisiting these cells is allowed). Uses the same structure as 'cells'.",
        optional_children=("individual_cells", "area", "crop", "preset"),
        default_factory=create_empty_cells_selector,
    ),
    "except": FieldSpec(
        name="except",
        value_type="list",
        description="Legacy exclusion list for barriers or no_revisit. Prefer 'crop' inside 'cells' or 'except_cells' for new levels.",
        default_factory=list,
    ),
    "individual_cells": FieldSpec(
        name="individual_cells",
        value_type="list",
        description="List of individual [x, y] cell coordinates (or {cell, use_global_fill} objects inside barriers). Order is preserved for 'order' conditions.",
        default_factory=list,
    ),
    "area": FieldSpec(
        name="area",
        value_type="rect",
        description="Inclusive rectangular region defined by 'from' and 'to' corners. Can also be a list of {from, to} rectangles.",
        optional_children=("from", "to"),
        default_factory=lambda: {"from": [None, None], "to": [None, None]},
    ),
    "areas": FieldSpec(
        name="areas",
        value_type="list",
        description="List of inclusive rectangular regions [{from: [x1, y1], to: [x2, y2]}, ...].",
        default_factory=list,
    ),
    "crop": FieldSpec(
        name="crop",
        value_type="rect",
        description=(
            "Region(s) subtracted from the cells selected by individual_cells/area/preset.\n"
            "Supports a single {from, to} rect, a list of multiple {from, to} ranges and [x, y] cells, "
            "or a nested selector {individual_cells, area, preset, crop}."
        ),
        optional_children=("from", "to", "individual_cells", "area", "preset", "crop"),
        default_factory=lambda: {"from": [None, None], "to": [None, None]},
    ),
    "crops": FieldSpec(
        name="crops",
        value_type="list",
        description="List of rectangular regions or coordinates subtracted from the cell selection.",
        default_factory=list,
    ),
    "from": FieldSpec(
        name="from",
        value_type="coord",
        description="First corner coordinate [x, y] of a rectangle (inclusive).",
        default_factory=lambda: [0, 0],
    ),
    "to": FieldSpec(
        name="to",
        value_type="coord",
        description="Opposite corner coordinate [x, y] of a rectangle (inclusive).",
        default_factory=lambda: [0, 0],
    ),
    "preset": FieldSpec(
        name="preset",
        value_type="enum",
        description="Named cell shortcut calculated from the grid size.",
        enum_options=(
            ("corners", "All four corner cells of the grid."),
            ("edges", "All border cells along the outer edge of the grid."),
            ("center", "Center cell [cols // 2, rows // 2]."),
        ),
        default_factory=lambda: "corners",
    ),
    "count": FieldSpec(
        name="count",
        value_type="int",
        description="Target numeric count (visit count, step count, consecutive steps, or sequence occurrences).",
        default_factory=lambda: 1,
    ),
    "operator": FieldSpec(
        name="operator",
        value_type="enum",
        description="Comparison operator applied between actual value and 'count'.",
        enum_options=(
            ("==", "Equal to count."),
            (">=", "Greater than or equal to count."),
            ("<=", "Less than or equal to count."),
            (">", "Strictly greater than count."),
            ("<", "Strictly less than count."),
            ("!=", "Not equal to count."),
        ),
        default_factory=lambda: ">=",
    ),
    "min": FieldSpec(
        name="min",
        value_type="int",
        description="Minimum allowed count (inclusive). Overrides 'count'/'operator' when specified.",
        default_factory=lambda: 1,
    ),
    "max": FieldSpec(
        name="max",
        value_type="int",
        description="Maximum allowed count (inclusive). Overrides 'count'/'operator' when specified.",
        default_factory=lambda: 3,
    ),
    "match": FieldSpec(
        name="match",
        value_type="enum",
        description="Determines how multiple target cells are evaluated.",
        enum_options=(
            ("all", "Every cell in 'cells' must satisfy the rule."),
            ("any", "At least one cell in 'cells' must satisfy the rule."),
        ),
        default_factory=lambda: "all",
    ),
    "rule": FieldSpec(
        name="rule",
        value_type="enum",
        description="Whether stepping onto target cells at the specified steps is required or forbidden.",
        enum_options=(
            ("require", "Player must step onto the target cell(s) at these steps."),
            ("avoid", "Player must NOT step onto the target cell(s) at these steps."),
        ),
        default_factory=lambda: "require",
    ),
    "step": FieldSpec(
        name="step",
        value_type="int",
        description="Single step number (0 = starting position before first move).",
        default_factory=lambda: 1,
    ),
    "steps": FieldSpec(
        name="steps",
        value_type="list",
        description="List of specific step indices (integers).",
        default_factory=list,
    ),
    "step_range": FieldSpec(
        name="step_range",
        value_type="int_range",
        description="Inclusive range of step indices ({from: start, to: end} or [start, end]).",
        optional_children=("from", "to"),
        default_factory=lambda: {"from": 1, "to": 5},
    ),
    "step_expr": FieldSpec(
        name="step_expr",
        value_type="step_expr",
        description=(
            "Boolean step filter expression combining terms with '|' (OR), '&' (AND), '!' (NOT).\n"
            "  Supported terms: even, odd, prime, div:N, mod:N:R, range:A:B, gt:N, lt:N, gte:N, lte:N."
        ),
        enum_options=(
            ("even", "Even step indices (0, 2, 4, ...)."),
            ("odd", "Odd step indices (1, 3, 5, ...)."),
            ("prime", "Prime step indices (2, 3, 5, 7, ...)."),
            ("div:3", "Step indices divisible by 3 (example)."),
            ("range:2:5", "Steps from 2 to 5 inclusive (example)."),
        ),
        default_factory=lambda: "",
    ),
    "mode": FieldSpec(
        name="mode",
        value_type="enum",
        description="Behavior mode (meaning depends on parent: sequence matching or barrier shape).",
        enum_options=(),
        default_factory=lambda: "fill",
    ),
    "moves": FieldSpec(
        name="moves",
        value_type="moves",
        description="Move sequence string ('u d l r' or 'up down left right') or list of move tokens.",
        default_factory=lambda: "",
    ),
    "any": FieldSpec(
        name="any",
        value_type="list",
        description="List of alternative move sequences; condition passes if ANY matches.",
        default_factory=list,
    ),
    "all": FieldSpec(
        name="all",
        value_type="list",
        description="List of move sequences; condition passes only if ALL match.",
        default_factory=list,
    ),
    "overlapping": FieldSpec(
        name="overlapping",
        value_type="bool",
        description="If true, overlapping matches in move history are counted separately.",
        default_factory=lambda: False,
    ),
    "logic": FieldSpec(
        name="logic",
        value_type="enum",
        description="Boolean combiner applied to the nested conditions in 'items'.",
        enum_options=(
            ("AND", "All conditions in 'items' must pass."),
            ("OR", "At least one condition in 'items' must pass."),
            ("NOT", "Inverts the result of the first condition in 'items'."),
            ("XOR", "Exactly one condition in 'items' must pass."),
        ),
        default_factory=lambda: "AND",
    ),
    "items": FieldSpec(
        name="items",
        value_type="list",
        description="Nested list of condition objects evaluated by this group.",
        default_factory=list,
    ),
    "walls": FieldSpec(
        name="walls",
        value_type="list",
        description="List of solid wall barriers that block movement of players and boxes.",
        default_factory=list,
    ),
    "poison": FieldSpec(
        name="poison",
        value_type="list",
        description="List of lethal poison barriers that kill the player if crossed (and optionally block boxes).",
        default_factory=list,
    ),
    "barrier_item": FieldSpec(
        name="barrier",
        value_type="dict",
        description="Directional barrier definition placed on cell edges.",
        optional_children=("cells", "mode", "sides", "blocks", "box_blocks"),
        default_factory=create_empty_barrier,
    ),
    "sides": FieldSpec(
        name="sides",
        value_type="sides",
        description="Which edges of each selected cell (or perimeter) receive this barrier: up, down, left, right.",
        enum_options=(
            ("up", "Top edge of the cell."),
            ("down", "Bottom edge of the cell."),
            ("left", "Left edge of the cell."),
            ("right", "Right edge of the cell."),
        ),
        default_factory=lambda: ["up", "down", "left", "right"],
    ),
    "blocks": FieldSpec(
        name="blocks",
        value_type="enum",
        description="Direction of player movement blocked/triggered by this barrier edge.",
        enum_options=(
            ("both", "Blocks/kills player when crossing the edge in either direction."),
            ("exit_only", "Blocks/kills player only when exiting the cell through this edge (legacy: 'inner')."),
            ("entry_only", "Blocks/kills player only when entering the cell through this edge (legacy: 'outer')."),
        ),
        default_factory=lambda: "both",
    ),
    "box_blocks": FieldSpec(
        name="box_blocks",
        value_type="enum",
        description="Controls how this barrier blocks movable boxes (shown as orange triangular indicators).",
        enum_options=(
            ("both", "Blocks boxes from crossing in either direction (default)."),
            ("exit_only", "Blocks boxes only when exiting the cell (orange inward triangle; boxes can enter)."),
            ("entry_only", "Blocks boxes only when entering the cell (orange outward triangle; boxes can exit)."),
            ("none", "Passable for boxes from any side (double orange triangles)."),
        ),
        default_factory=lambda: "both",
    ),
    "type_barrier": FieldSpec(
        name="type",
        value_type="enum",
        description="Legacy alias for 'blocks' on barriers.",
        enum_options=(
            ("both", "Blocks/kills in both directions."),
            ("inner", "Blocks/kills only when exiting the cell (same as 'exit_only')."),
            ("outer", "Blocks/kills only when entering the cell (same as 'entry_only')."),
        ),
        default_factory=lambda: "both",
    ),
    "movable": FieldSpec(
        name="movable",
        value_type="list",
        description="List of pushable boxes or connected box groups.",
        default_factory=list,
    ),
    "movable_item": FieldSpec(
        name="movable_item",
        value_type="dict",
        description="Pushable box or connected group definition.",
        optional_children=("cells", "blocked_push_from", "connected", "can_push_others", "can_be_pushed_by_box", "can_grapple"),
        default_factory=create_empty_movable,
    ),
    "blocked_push_from": FieldSpec(
        name="blocked_push_from",
        value_type="sides",
        description="Box faces that cannot be pushed against (e.g., ['up'] prevents pushing the box downward from its top face).",
        enum_options=(
            ("up", "Cannot push from the top side (cannot push downward)."),
            ("down", "Cannot push from the bottom side (cannot push upward)."),
            ("left", "Cannot push from the left side (cannot push right)."),
            ("right", "Cannot push from the right side (cannot push left)."),
        ),
        default_factory=list,
    ),
    "connected": FieldSpec(
        name="connected",
        value_type="bool",
        description="If true, all cells in this entry move together as a single rigid connected group.",
        default_factory=lambda: False,
    ),
    "can_push_others": FieldSpec(
        name="can_push_others",
        value_type="bool",
        description="If true, this box can push other boxes/groups in front of it.",
        default_factory=lambda: True,
    ),
    "can_be_pushed_by_box": FieldSpec(
        name="can_be_pushed_by_box",
        value_type="bool",
        description="If true, another box or group can push this box (if false, only the player can push it directly).",
        default_factory=lambda: True,
    ),
    "can_grapple": FieldSpec(
        name="can_grapple",
        value_type="bool",
        description="If true, the player can grab and drag this box using Shift when gamemodes.grab_boxes is enabled.",
        default_factory=lambda: True,
    ),
    "gamemodes": FieldSpec(
        name="gamemodes",
        value_type="dict",
        description="Optional gameplay mechanics toggles enabled for this level.",
        optional_children=("grab_boxes",),
        default_factory=create_empty_gamemodes,
    ),
    "grab_boxes": FieldSpec(
        name="grab_boxes",
        value_type="bool",
        description="If true, hold Shift + press an arrow toward an adjacent box to grab it, then move while holding Shift to drag or pull it.",
        default_factory=lambda: False,
    ),
}

FIELD_ALIASES = {
    "blocked": "blocked_push_from",
    "can_push": "can_push_others",
    "can_be_pushed_by": "can_be_pushed_by_box",
    "fill_mode": "mode",
    "block": "blocks",
    "level_style": "style",
}


def is_barrier_tree_path(path: tuple) -> bool:
    """Return True if path points inside a 'walls' or 'poison' barrier entry."""
    return len(path) >= 2 and path[1] in ("walls", "poison")


def get_value_at_path(root: Any, path: tuple) -> Any:
    """Traverse root data along a tuple of dict keys / list indices."""
    curr = root
    for part in path:
        if isinstance(curr, list) and isinstance(part, int):
            if 0 <= part < len(curr):
                curr = curr[part]
            else:
                return None
        elif isinstance(curr, dict) and isinstance(part, str):
            curr = curr.get(part)
        else:
            return None
    return curr


def set_value_at_path(root: Any, path: tuple, value: Any) -> None:
    """Assign value at the specified path inside root."""
    if not path:
        return
    parent = get_value_at_path(root, path[:-1])
    key = path[-1]
    if isinstance(parent, dict) and isinstance(key, str):
        parent[key] = value
    elif isinstance(parent, list) and isinstance(key, int) and 0 <= key < len(parent):
        parent[key] = value


def _build_barrier_target_spec(
    name: str,
    val: Any,
    value_type: str,
    description: str,
    base_children: tuple[str, ...],
) -> FieldSpec:
    use_global = True
    if isinstance(val, dict):
        use_global = parse_bool(val.get("use_global_fill", True), default=True)
    children = (
        base_children + ("use_global_fill",)
        if use_global
        else base_children + ("use_global_fill", "sides", "blocks", "box_blocks")
    )
    return FieldSpec(
        name=name,
        value_type=value_type,
        description=description,
        optional_children=children,
    )


def resolve_node_spec(root: Any, path: tuple) -> FieldSpec:
    """Resolve the schema FieldSpec for any node in the level tree."""
    if len(path) == 0:
        return FieldSpec(
            name="levels",
            value_type="list",
            description="Root list of puzzle levels in this JSON file.",
            default_factory=list,
        )

    if len(path) == 1 and isinstance(path[0], int):
        return FIELD_SPECS["level"]

    last = path[-1]
    parent_path = path[:-1]
    parent_val = get_value_at_path(root, parent_path)
    curr_val = get_value_at_path(root, path)
    in_barrier = is_barrier_tree_path(path)

    if isinstance(last, int):
        parent_key = parent_path[-1] if parent_path and isinstance(parent_path[-1], str) else ""
        if parent_key in ("conditions", "items"):
            return _build_condition_item_spec(curr_val)
        if parent_key in ("walls", "poison"):
            return FIELD_SPECS["barrier_item"]
        if parent_key == "movable":
            return FIELD_SPECS["movable_item"]
        if parent_key == "individual_cells":
            if isinstance(curr_val, dict):
                return _build_barrier_target_spec(
                    name=f"[{last}]",
                    val=curr_val,
                    value_type="dict",
                    description="Per-cell barrier rule. Toggle use_global_fill to false to customize sides, blocks, and box_blocks for this cell.",
                    base_children=("cell",),
                )
            return FieldSpec(
                name=f"[{last}]",
                value_type="coord",
                description="Grid coordinate [x, y] (0-indexed).",
                default_factory=lambda: [0, 0],
            )
        if parent_key in ("area", "areas"):
            if in_barrier:
                return _build_barrier_target_spec(
                    name=f"[{last}]",
                    val=curr_val,
                    value_type="rect",
                    description="Barrier rectangle area. Toggle use_global_fill to false to customize local sides, blocks, and box_blocks.",
                    base_children=("from", "to"),
                )
            return FIELD_SPECS["area"]
        if parent_key in ("crop", "crops"):
            if isinstance(curr_val, list):
                return FieldSpec(
                    name=f"[{last}]",
                    value_type="coord",
                    description="Single cell coordinate [x, y] subtracted from the selection.",
                    default_factory=lambda: [0, 0],
                )
            return FIELD_SPECS["crop"]
        if parent_key == "steps":
            return FieldSpec(
                name=f"[{last}]",
                value_type="int",
                description="Step index integer (0 = initial position).",
                default_factory=lambda: 1,
            )
        if parent_key in ("any", "all"):
            return FIELD_SPECS["moves"]
        if parent_key == "sides":
            return FIELD_SPECS["sides"]
        if parent_key == "grid":
            axis = "Columns (width)" if last == 0 else "Rows (height)"
            return FieldSpec(
                name=f"grid[{last}]",
                value_type="int",
                description=f"{axis} of the playfield grid.",
                default_factory=lambda: 10,
            )
        if parent_key == "step_range":
            bound_name = "Start step" if last == 0 else "End step"
            return FieldSpec(
                name=f"step_range[{last}]",
                value_type="int",
                description=f"{bound_name} of the inclusive step range.",
                default_factory=lambda: 1,
            )
        if parent_key == "start":
            axis = "X (column)" if last == 0 else "Y (row)"
            return FieldSpec(
                name=f"start[{last}]",
                value_type="int",
                description=f"{axis} coordinate of the player's starting position.",
                default_factory=lambda: 0,
            )
        if parent_key in ("from", "to", "cell"):
            axis = "X (column)" if last == 0 else "Y (row)"
            return FieldSpec(
                name=f"[{last}]",
                value_type="int",
                description=f"{axis} coordinate.",
                default_factory=lambda: 0,
            )

    key = FIELD_ALIASES.get(str(last), str(last))

    if key in ("area", "areas") and in_barrier and isinstance(curr_val, dict):
        return _build_barrier_target_spec(
            name=key,
            val=curr_val,
            value_type="rect",
            description="Barrier rectangle area. Toggle use_global_fill to false to customize local sides, blocks, and box_blocks.",
            base_children=("from", "to"),
        )

    if key in ("crop", "crops"):
        if isinstance(curr_val, list):
            return FieldSpec(
                name=key,
                value_type="list",
                description="List of crop ranges ({from, to}) and/or individual [x, y] cells subtracted from the selection.",
                default_factory=list,
            )
        if isinstance(curr_val, dict) and not ("from" in curr_val and "to" in curr_val):
            return FieldSpec(
                name=key,
                value_type="dict",
                description="Nested selector subtracted from the selected cells.",
                optional_children=("individual_cells", "area", "preset", "crop"),
            )

    if key == "mode":
        if in_barrier or (isinstance(parent_val, dict) and ("blocks" in parent_val or "box_blocks" in parent_val or "sides" in parent_val)):
            return FieldSpec(
                name="mode",
                value_type="enum",
                description="Controls whether barriers cover all cells inside the selection or only the outer rectangle perimeter.",
                enum_options=(
                    ("fill", "Apply barrier sides to every cell in the selection."),
                    ("perimeter", "Apply barrier sides only along the outer perimeter of 'area' rectangles."),
                ),
                default_factory=lambda: "fill",
            )
        if isinstance(parent_val, dict) and parent_val.get("check") == "at_steps":
            return FIELD_SPECS["rule"]
        return FieldSpec(
            name="mode",
            value_type="enum",
            description="Sequence matching rule evaluated against the player's move history.",
            enum_options=(
                ("contains", "Move sequence appears at least once (or count times) anywhere in history."),
                ("exact", "Entire move history matches the sequence identically."),
                ("starts_with", "Move history begins with this sequence."),
                ("ends_with", "Move history ends with this sequence."),
                ("not_contains", "Sequence must never appear in move history."),
            ),
            default_factory=lambda: "contains",
        )

    if key == "type":
        if len(path) == 2:
            return FIELD_SPECS["type"]
        return FIELD_SPECS["type_barrier"]

    if key in FIELD_SPECS:
        return FIELD_SPECS[key]

    return FieldSpec(
        name=str(last),
        value_type="string",
        description=f"Field '{last}'.",
    )


def _build_condition_item_spec(cond_val: Any) -> FieldSpec:
    """Build a dynamic FieldSpec for a condition item based on its selected 'check'."""
    base = FIELD_SPECS["condition_item"]
    if not isinstance(cond_val, dict):
        return base

    check = cond_val.get("check", "")
    if check and check in CONDITION_ATTR_DOCS:
        attrs = CONDITION_ATTR_DOCS[check]
        lines = [f"Condition type '{check}'. Supported attributes:"]
        for attr in attrs:
            spec = FIELD_SPECS.get(attr)
            desc = spec.description.splitlines()[0] if spec else ""
            lines.append(f"  • {attr}: {desc}")
        return FieldSpec(
            name="condition",
            value_type="dict",
            description="\n".join(lines),
            optional_children=attrs,
            default_factory=lambda: create_empty_condition(check),
        )
    return base


def format_spec_documentation(root: Any, path: tuple) -> str:
    """Render full documentation text for the visual editor's right-side help panel."""
    spec = resolve_node_spec(root, path)
    val = get_value_at_path(root, path)

    lines: list[str] = []
    lines.append(f"Field: {spec.name}   [{spec.value_type}]")
    lines.append("-" * 44)
    lines.append(spec.description)

    if spec.name == "check" and isinstance(val, str) and val in CONDITION_ATTR_DOCS:
        lines.append("")
        lines.append(f"Active '{val}' attributes:")
        for attr in CONDITION_ATTR_DOCS[val]:
            attr_spec = FIELD_SPECS.get(attr)
            short_desc = attr_spec.description.splitlines()[0] if attr_spec else ""
            lines.append(f"  • {attr}: {short_desc}")

    if spec.enum_options:
        lines.append("")
        lines.append("Possible values:")
        for opt_val, opt_desc in spec.enum_options:
            lines.append(f"  • {opt_val}: {opt_desc}")

    if spec.optional_children:
        lines.append("")
        lines.append("Child attributes:")
        for child_key in spec.optional_children:
            child_spec = FIELD_SPECS.get(child_key)
            if child_spec:
                short_desc = child_spec.description.splitlines()[0]
                lines.append(f"  • {child_key} ({child_spec.value_type}): {short_desc}")

    if spec.extra_notes:
        lines.append("")
        lines.append(spec.extra_notes)

    return "\n".join(lines)


def get_missing_optional_fields(root: Any, path: tuple) -> list[str]:
    """Return optional child field names not yet present on the selected dict node."""
    val = get_value_at_path(root, path)
    if not isinstance(val, dict):
        return []
    spec = resolve_node_spec(root, path)
    return [k for k in spec.optional_children if k not in val]


def create_default_child_value(field_name: str, parent_val: Any = None, parent_path: tuple = ()) -> Any:
    """Create an appropriate initial value when adding a field to a dict."""
    if field_name == "mode" and isinstance(parent_val, dict) and parent_val.get("check") == "sequence":
        return "contains"
    if field_name == "cells" and is_barrier_tree_path(parent_path):
        return copy.deepcopy(create_empty_barrier_cells_selector())
    if field_name == "area" and is_barrier_tree_path(parent_path):
        return {"from": [None, None], "to": [None, None], "use_global_fill": True}
    spec = FIELD_SPECS.get(field_name)
    if spec and spec.default_factory is not None:
        return copy.deepcopy(spec.default_factory())
    return ""
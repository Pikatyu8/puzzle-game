"""Custom level display styles, conditional cell/barrier rules, and persistent global settings."""

from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any, NamedTuple, Sequence

from .barriers import BarrierParser
from .config import (
    COLOR_BG,
    COLOR_BLOCKED_MARK,
    COLOR_CONDITION_HINT,
    COLOR_GRID,
    COLOR_GROUP_LINK,
    COLOR_MOVABLE,
    COLOR_MOVABLE_BORDER,
    COLOR_PANEL_BG,
    COLOR_PLAYER,
    COLOR_PLAYER_DIM_BORDER,
    COLOR_POISON,
    COLOR_TARGET,
    COLOR_TEXT,
    COLOR_WALL,
)
from .geometry import ALL_SIDES, parse_bool, parse_sides
from .paths import (
    ensure_external_level_styles_dir,
    get_level_style_path,
    get_level_styles_dir,
    get_settings_file_path,
)

NEIGHBOR_OFFSETS: dict[str, tuple[int, int]] = {
    "up": (0, -1),
    "u": (0, -1),
    "down": (0, 1),
    "d": (0, 1),
    "left": (-1, 0),
    "l": (-1, 0),
    "right": (1, 0),
    "r": (1, 0),
    "up_left": (-1, -1),
    "ul": (-1, -1),
    "up_right": (1, -1),
    "ur": (1, -1),
    "down_left": (-1, 1),
    "dl": (-1, 1),
    "down_right": (1, 1),
    "dr": (1, 1),
    "self": (0, 0),
    "current": (0, 0),
}


@dataclass(frozen=True)
class StylePalette:
    """Resolved RGB color palette used by the renderer."""

    bg: tuple[int, int, int] = COLOR_BG
    grid: tuple[int, int, int] = COLOR_GRID
    player: tuple[int, int, int] = COLOR_PLAYER
    player_dim_border: tuple[int, int, int] = COLOR_PLAYER_DIM_BORDER
    target: tuple[int, int, int] = COLOR_TARGET
    text: tuple[int, int, int] = COLOR_TEXT
    condition_hint: tuple[int, int, int] = COLOR_CONDITION_HINT
    poison: tuple[int, int, int] = COLOR_POISON
    wall: tuple[int, int, int] = COLOR_WALL
    panel_bg: tuple[int, int, int] = COLOR_PANEL_BG
    movable: tuple[int, int, int] = COLOR_MOVABLE
    movable_border: tuple[int, int, int] = COLOR_MOVABLE_BORDER
    blocked_mark: tuple[int, int, int] = COLOR_BLOCKED_MARK
    group_link: tuple[int, int, int] = COLOR_GROUP_LINK


DEFAULT_PALETTE = StylePalette()


@dataclass
class GameSettings:
    """User-configurable global display settings persisted in settings.json."""

    allow_level_styles: bool = True
    override_level_styles: bool = False
    local_style: str = ""


@dataclass
class LevelStyle:
    """Parsed custom display style loaded from a JSON file in level_styles/."""

    name: str = "Default"
    description: str = ""
    palette: StylePalette = field(default_factory=StylePalette)
    presets: dict[str, dict[str, Any]] = field(default_factory=dict)
    rules: list[dict[str, Any]] = field(default_factory=list)


class StyledBarrierEdge(NamedTuple):
    """Single barrier edge ready for priority-sorted rendering."""

    pos: tuple[int, int]
    side: str
    barrier_type: str
    box_barrier_type: str
    color: tuple[int, int, int]
    priority: int
    order_idx: int


@dataclass
class StyleRenderPlan:
    """Precomputed cell background fills and priority-ordered barrier edges for a level."""

    cell_fills: list[tuple[tuple[int, int], tuple[int, int, int]]] = field(default_factory=list)
    barrier_edges: list[StyledBarrierEdge] = field(default_factory=list)


def parse_color(raw: Any, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    """Parse hex color ('600000', '#ffffff', '#fff') or [r, g, b] sequence."""
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        try:
            return (
                max(0, min(255, int(raw[0]))),
                max(0, min(255, int(raw[1]))),
                max(0, min(255, int(raw[2]))),
            )
        except (TypeError, ValueError):
            return fallback

    if isinstance(raw, str):
        cleaned = raw.strip().lstrip("#")
        if len(cleaned) == 3:
            cleaned = "".join(ch * 2 for ch in cleaned)
        if len(cleaned) == 6:
            try:
                return (
                    int(cleaned[0:2], 16),
                    int(cleaned[2:4], 16),
                    int(cleaned[4:6], 16),
                )
            except ValueError:
                return fallback
    return fallback


def load_settings() -> GameSettings:
    """Load global settings from settings.json, returning defaults if missing."""
    path = get_settings_file_path()
    if not path.is_file():
        return GameSettings()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return GameSettings()
        return GameSettings(
            allow_level_styles=parse_bool(raw.get("allow_level_styles", True), default=True),
            override_level_styles=parse_bool(raw.get("override_level_styles", False), default=False),
            local_style=str(raw.get("local_style", "") or "").strip(),
        )
    except Exception as exc:
        print(f"[WARN] Failed to load settings from {path}: {exc}")
        return GameSettings()


def save_settings(settings: GameSettings) -> bool:
    """Persist global settings to settings.json."""
    path = get_settings_file_path()
    payload = {
        "allow_level_styles": settings.allow_level_styles,
        "override_level_styles": settings.override_level_styles,
        "local_style": settings.local_style,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return True
    except Exception as exc:
        print(f"[ERROR] Failed to save settings to {path}: {exc}")
        return False


def list_available_styles() -> list[str]:
    """Return sorted style filenames available across external and internal level_styles/."""
    ensure_external_level_styles_dir()
    names: set[str] = set()
    for is_internal in (False, True):
        s_dir = get_level_styles_dir(is_internal=is_internal)
        if s_dir.is_dir():
            for p in s_dir.glob("*.json"):
                names.add(p.name)
    return sorted(names)


def load_style_from_file(path: Path) -> LevelStyle | None:
    """Load and parse a LevelStyle JSON file."""
    if not path.is_file():
        return None

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[WARN] Failed to parse style file {path}: {exc}")
        return None

    if not isinstance(raw, dict):
        return None

    raw_colors = raw.get("colors", {})
    if not isinstance(raw_colors, dict):
        raw_colors = {}

    palette = StylePalette(
        bg=parse_color(raw_colors.get("bg"), COLOR_BG),
        grid=parse_color(raw_colors.get("grid"), COLOR_GRID),
        player=parse_color(raw_colors.get("player"), COLOR_PLAYER),
        player_dim_border=parse_color(raw_colors.get("player_dim_border"), COLOR_PLAYER_DIM_BORDER),
        target=parse_color(raw_colors.get("target"), COLOR_TARGET),
        text=parse_color(raw_colors.get("text"), COLOR_TEXT),
        condition_hint=parse_color(raw_colors.get("condition_hint"), COLOR_CONDITION_HINT),
        poison=parse_color(raw_colors.get("poison"), COLOR_POISON),
        wall=parse_color(raw_colors.get("wall"), COLOR_WALL),
        panel_bg=parse_color(raw_colors.get("panel_bg"), COLOR_PANEL_BG),
        movable=parse_color(raw_colors.get("movable"), COLOR_MOVABLE),
        movable_border=parse_color(raw_colors.get("movable_border"), COLOR_MOVABLE_BORDER),
        blocked_mark=parse_color(raw_colors.get("blocked_mark"), COLOR_BLOCKED_MARK),
        group_link=parse_color(raw_colors.get("group_link"), COLOR_GROUP_LINK),
    )

    raw_presets = raw.get("presets", {})
    presets: dict[str, dict[str, Any]] = {}
    if isinstance(raw_presets, dict):
        for k, v in raw_presets.items():
            if isinstance(v, dict):
                presets[str(k)] = v

    raw_rules = raw.get("rules", [])
    rules = [r for r in raw_rules if isinstance(r, dict)] if isinstance(raw_rules, list) else []

    return LevelStyle(
        name=str(raw.get("name") or path.stem),
        description=str(raw.get("description") or ""),
        palette=palette,
        presets=presets,
        rules=rules,
    )


def resolve_active_style(level_data: dict, settings: GameSettings | None = None) -> LevelStyle | None:
    """Resolve the active LevelStyle for level_data according to global settings."""
    cfg = settings if settings is not None else load_settings()
    level_ref = str(level_data.get("style") or level_data.get("level_style") or "").strip()

    chosen_ref = ""
    if cfg.override_level_styles:
        chosen_ref = cfg.local_style
    elif cfg.allow_level_styles and level_ref:
        chosen_ref = level_ref
    elif cfg.local_style:
        chosen_ref = cfg.local_style

    if not chosen_ref:
        return None

    style_path = get_level_style_path(chosen_ref)
    if not style_path.is_file():
        print(f"[WARN] Style not found: {chosen_ref} ({style_path})")
        return None
    return load_style_from_file(style_path)


def _index_barriers(
    walls_data: Sequence[Any],
    poison_data: Sequence[Any],
) -> dict[tuple[int, int], dict[str, dict[str, str]]]:
    """Build per-cell lookup: cell_map[pos]['walls'|'poison'][side] -> barrier_type."""
    cell_map: dict[tuple[int, int], dict[str, dict[str, str]]] = {}
    for kind, items in (("walls", walls_data), ("poison", poison_data)):
        for barrier in items or ():
            pos = (int(barrier[0][0]), int(barrier[0][1]))
            side = str(barrier[1])
            b_type = str(barrier[2])
            bucket = cell_map.setdefault(pos, {"walls": {}, "poison": {}})
            bucket[kind][side] = b_type
    return cell_map


def _normalize_block_filter(raw_blocks: Any) -> set[str] | None:
    if raw_blocks is None:
        return None
    items = raw_blocks if isinstance(raw_blocks, (list, tuple, set)) else [raw_blocks]
    normalized: set[str] = set()
    for item in items:
        mapped = BarrierParser.normalize_barrier_type(item, default_type="", allow_none=False)
        if mapped:
            normalized.add(mapped)
    return normalized or None


def _match_kind_spec(cell_kinds: dict[str, dict[str, str]], kind: str, spec: Any) -> bool:
    """Evaluate a single barrier-kind matcher ('walls' or 'poison') for one cell."""
    sides_dict = cell_kinds.get(kind, {})

    if isinstance(spec, bool):
        return bool(sides_dict) if spec else not bool(sides_dict)

    if isinstance(spec, (list, str)):
        req_sides = set(parse_sides(spec, default_all=False))
        return req_sides.issubset(sides_dict.keys())

    if not isinstance(spec, dict):
        return False

    block_filter = _normalize_block_filter(spec.get("blocks", spec.get("block", spec.get("block_types"))))
    if block_filter is not None:
        present_sides = {s for s, b_type in sides_dict.items() if b_type in block_filter}
    else:
        present_sides = set(sides_dict.keys())

    raw_op = str(spec.get("sides_op", spec.get("operator", spec.get("mode", "AND")))).strip().upper()
    has_sides_key = "sides" in spec and spec["sides"] is not None
    req_sides = set(parse_sides(spec.get("sides"), default_all=False)) if has_sides_key else set(ALL_SIDES)

    if raw_op in ("AND", "ALL"):
        return req_sides.issubset(present_sides)
    if raw_op in ("OR", "ANY"):
        return bool(req_sides & present_sides)
    if raw_op in ("EXACT", "ONLY"):
        return present_sides == (req_sides if has_sides_key else set())
    if raw_op in ("NONE", "NOT"):
        if not has_sides_key:
            return len(present_sides) == 0
        return not bool(req_sides & present_sides)

    return req_sides.issubset(present_sides)


def _normalize_legacy_type_matcher(matcher: dict[str, Any]) -> dict[str, Any]:
    """Adapt optional {'type': {'operator': ..., 'type': [...]}, 'sides': {...}} form."""
    if "walls" in matcher or "poison" in matcher or "none" in matcher or "empty" in matcher:
        return matcher

    raw_type = matcher.get("type")
    if raw_type is None:
        return matcher

    if isinstance(raw_type, str) and raw_type.strip().lower() == "none":
        return {"none": True, "out_of_bounds": matcher.get("out_of_bounds", True)}

    if not isinstance(raw_type, dict):
        return matcher

    type_op = str(raw_type.get("operator", "AND")).strip().upper()
    type_list = [str(t).strip().lower() for t in (raw_type.get("type") or [])]
    if type_op == "NONE" or type_list == ["none"]:
        return {"none": True, "out_of_bounds": matcher.get("out_of_bounds", True)}

    raw_sides = matcher.get("sides", {})
    if isinstance(raw_sides, dict):
        sides_op = str(raw_sides.get("operator", "AND")).strip().upper()
        sides_val = raw_sides.get("sides", list(ALL_SIDES))
    else:
        sides_op = "AND"
        sides_val = raw_sides

    converted: dict[str, Any] = {"type_op": type_op}
    kind_spec = {"sides": sides_val, "sides_op": sides_op}
    for t in type_list:
        if t in ("wall", "walls"):
            converted["walls"] = kind_spec
        elif t in ("poison",):
            converted["poison"] = kind_spec
    return converted


def _match_cell(
    pos: tuple[int, int],
    cols: int,
    rows: int,
    cell_map: dict[tuple[int, int], dict[str, dict[str, str]]],
    matcher_raw: Any,
    presets: dict[str, dict[str, Any]],
) -> bool:
    """Evaluate a cell condition dict (or preset name) at grid coordinates pos."""
    if isinstance(matcher_raw, str):
        resolved = presets.get(matcher_raw)
        if resolved is None:
            return False
        matcher_raw = resolved

    if not isinstance(matcher_raw, dict):
        return False

    matcher = _normalize_legacy_type_matcher(matcher_raw)
    in_grid = 0 <= pos[0] < cols and 0 <= pos[1] < rows
    cell_kinds = cell_map.get(pos, {"walls": {}, "poison": {}})

    if parse_bool(matcher.get("none", False), default=False) or parse_bool(
        matcher.get("empty", False), default=False
    ):
        if not in_grid:
            return parse_bool(matcher.get("out_of_bounds", True), default=True)
        return not cell_kinds["walls"] and not cell_kinds["poison"]

    if not in_grid and not parse_bool(matcher.get("allow_out_of_bounds", False), default=False):
        return False

    checks: list[bool] = []
    if "walls" in matcher:
        checks.append(_match_kind_spec(cell_kinds, "walls", matcher["walls"]))
    if "poison" in matcher:
        checks.append(_match_kind_spec(cell_kinds, "poison", matcher["poison"]))

    if not checks:
        return True

    type_op = str(matcher.get("type_op", matcher.get("match", "AND"))).strip().upper()
    if type_op == "OR":
        return any(checks)
    if type_op == "NONE":
        return not any(checks)
    return all(checks)


def _parse_neighbor_offset(key: str) -> tuple[int, int] | None:
    norm = key.strip().lower()
    if norm in NEIGHBOR_OFFSETS:
        return NEIGHBOR_OFFSETS[norm]
    if "," in norm:
        parts = norm.split(",", 1)
        try:
            return (int(parts[0].strip()), int(parts[1].strip()))
        except ValueError:
            return None
    return None


def _rule_matches_cell(
    pos: tuple[int, int],
    cols: int,
    rows: int,
    cell_map: dict[tuple[int, int], dict[str, dict[str, str]]],
    rule: dict[str, Any],
    style_presets: dict[str, dict[str, Any]],
) -> bool:
    """Evaluate a rule's 'when' block at cell pos."""
    when = rule.get("when")
    if not isinstance(when, dict):
        return True

    merged_presets = dict(style_presets)
    raw_local_presets = when.get("presets")
    if isinstance(raw_local_presets, dict):
        for k, v in raw_local_presets.items():
            if isinstance(v, dict):
                merged_presets[str(k)] = v

    raw_neighbors = when.get("neighbors", when.get("cells_around_current", when.get("around")))
    if isinstance(raw_neighbors, dict) and isinstance(raw_neighbors.get("preset_this"), dict):
        merged_presets["preset_this"] = raw_neighbors["preset_this"]

    current_spec = when.get("current", when.get("this", when.get("self")))
    if current_spec is not None:
        if not _match_cell(pos, cols, rows, cell_map, current_spec, merged_presets):
            return False

    if isinstance(raw_neighbors, dict):
        neighbor_results: list[bool] = []
        for key, n_spec in raw_neighbors.items():
            if key in ("preset_this", "operator", "match"):
                continue
            offset = _parse_neighbor_offset(str(key))
            if offset is None:
                continue
            npos = (pos[0] + offset[0], pos[1] + offset[1])
            neighbor_results.append(
                _match_cell(npos, cols, rows, cell_map, n_spec, merged_presets)
            )
        if neighbor_results:
            n_op = str(when.get("neighbors_op", raw_neighbors.get("operator", "AND"))).strip().upper()
            if n_op == "OR" and not any(neighbor_results):
                return False
            if n_op != "OR" and not all(neighbor_results):
                return False

    return True


def _all_sides_set() -> set[str]:
    """Return all canonical side names as a mutable set[str]."""
    return {str(s) for s in ALL_SIDES}


def _extract_where_targets(rule: dict[str, Any]) -> dict[str, tuple[set[str], set[str] | None]]:
    """
    Determine which barrier kinds/sides/block-types on a matched cell should be recolored.

    Returns mapping: {'walls'|'poison': (target_sides, optional_block_filter)}
    """
    where = rule.get("where")
    targets: dict[str, tuple[set[str], set[str] | None]] = {}

    if isinstance(where, dict):
        for kind in ("walls", "poison"):
            if kind in where:
                spec = where[kind]
                if isinstance(spec, dict):
                    sides: set[str] = (
                        set(parse_sides(spec["sides"], default_all=False))
                        if "sides" in spec
                        else _all_sides_set()
                    )
                    b_filter = _normalize_block_filter(spec.get("blocks", spec.get("block")))
                    targets[kind] = (sides, b_filter)
                elif isinstance(spec, (list, str)):
                    targets[kind] = (set(parse_sides(spec, default_all=False)), None)
                elif spec is True:
                    targets[kind] = (_all_sides_set(), None)

        if not targets and "kind" in where:
            raw_kind = where["kind"]
            kinds_raw = raw_kind if isinstance(raw_kind, (list, tuple)) else [raw_kind]
            sides = (
                set(parse_sides(where["sides"], default_all=False))
                if "sides" in where
                else _all_sides_set()
            )
            b_filter = _normalize_block_filter(where.get("blocks", where.get("block")))
            for k in kinds_raw:
                ks = str(k).strip().lower()
                if ks in ("wall", "walls"):
                    targets["walls"] = (sides, b_filter)
                elif ks == "poison":
                    targets["poison"] = (sides, b_filter)
                elif ks in ("both", "all"):
                    targets["walls"] = (sides, b_filter)
                    targets["poison"] = (sides, b_filter)

    if not targets:
        when = rule.get("when")
        current = when.get("current", when.get("this", when.get("self"))) if isinstance(when, dict) else None
        if isinstance(current, dict):
            for kind in ("walls", "poison"):
                if kind in current:
                    targets[kind] = (_all_sides_set(), None)

    if not targets:
        targets["walls"] = (_all_sides_set(), None)
        targets["poison"] = (_all_sides_set(), None)

    return targets


def build_style_render_plan(
    style: LevelStyle | None,
    walls_data: Sequence[Any],
    poison_data: Sequence[Any],
    cols: int,
    rows: int,
) -> StyleRenderPlan:
    """Evaluate style rules once for the level layout and return cached fills + barrier edges."""
    palette = style.palette if style is not None else DEFAULT_PALETTE
    cell_map = _index_barriers(walls_data, poison_data)

    # Track per-cell background fill overrides: pos -> (priority, rule_order, color)
    fill_overrides: dict[tuple[int, int], tuple[int, int, tuple[int, int, int]]] = {}
    # Track per-edge barrier color overrides: (kind, pos, side) -> (priority, rule_order, color)
    edge_overrides: dict[tuple[str, tuple[int, int], str], tuple[int, int, tuple[int, int, int]]] = {}

    if style is not None and style.rules:
        for rule_idx, rule in enumerate(style.rules):
            target_mode = str(rule.get("target", "barriers")).strip().lower()
            color = parse_color(rule.get("color"), palette.wall)
            default_prio = 0 if target_mode == "cell" else 10
            try:
                priority = int(rule.get("priority", default_prio))
            except (TypeError, ValueError):
                priority = default_prio

            where_targets = _extract_where_targets(rule) if target_mode in ("barriers", "both") else {}

            for y in range(rows):
                for x in range(cols):
                    pos = (x, y)
                    if not _rule_matches_cell(pos, cols, rows, cell_map, rule, style.presets):
                        continue

                    if target_mode in ("cell", "both"):
                        prev_fill = fill_overrides.get(pos)
                        if prev_fill is None or (priority, rule_idx) >= (prev_fill[0], prev_fill[1]):
                            fill_overrides[pos] = (priority, rule_idx, color)

                    if target_mode in ("barriers", "both"):
                        cell_kinds = cell_map.get(pos, {})
                        for kind, (target_sides, b_filter) in where_targets.items():
                            sides_dict = cell_kinds.get(kind, {})
                            for side, b_type in sides_dict.items():
                                if side not in target_sides:
                                    continue
                                if b_filter is not None and b_type not in b_filter:
                                    continue
                                key = (kind, pos, side)
                                prev_edge = edge_overrides.get(key)
                                if prev_edge is None or (priority, rule_idx) >= (prev_edge[0], prev_edge[1]):
                                    edge_overrides[key] = (priority, rule_idx, color)

    cell_fills = [
        (pos, data[2])
        for pos, data in sorted(
            fill_overrides.items(),
            key=lambda kv: (kv[1][0], kv[1][1], kv[0][1], kv[0][0]),
        )
    ]

    edges: list[StyledBarrierEdge] = []
    seq = 0
    for kind, base_prio, base_color, items in (
        ("walls", 0, palette.wall, walls_data),
        ("poison", 1, palette.poison, poison_data),
    ):
        for barrier in items or ():
            pos = (int(barrier[0][0]), int(barrier[0][1]))
            side = str(barrier[1])
            b_type = str(barrier[2])
            box_type = str(barrier[3]) if len(barrier) >= 4 else "both"

            override = edge_overrides.get((kind, pos, side))
            if override is not None:
                edge_prio = override[0]
                edge_color = override[2]
            else:
                edge_prio = base_prio
                edge_color = base_color

            edges.append(
                StyledBarrierEdge(
                    pos=pos,
                    side=side,
                    barrier_type=b_type,
                    box_barrier_type=box_type,
                    color=edge_color,
                    priority=edge_prio,
                    order_idx=seq,
                )
            )
            seq += 1

    edges.sort(key=lambda e: (e.priority, e.order_idx))
    return StyleRenderPlan(cell_fills=cell_fills, barrier_edges=edges)
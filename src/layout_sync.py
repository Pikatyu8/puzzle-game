"""Bidirectional ASCII layout sync and per-cell inspection API for the visual editor."""

from dataclasses import dataclass, field
from typing import Any

from .barriers import BarrierParser
from .config import DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS
from .geometry import (
    ALL_SIDES,
    extract_cell_coord,
    extract_target_cells,
    generate_rect_cells,
    is_coord,
    parse_bool,
    parse_grid_dims,
    parse_sides,
    resolve_cell_selector,
    resolve_named_cells,
    to_coord,
)
from .level_schema import (
    create_empty_barrier_cell_item,
    create_empty_condition,
    create_empty_movable,
)

# Uppercase letters excluding reserved markers S (start), X (end_at), V (visit), C (other conditions)
GROUP_LETTERS = "ABDEFGHIJKLMNOPQRTUWYZabdefghijklmnopqrtuwyz"


@dataclass
class CellEntityRef:
    """Reference linking a visual grid cell back to a specific JSON node."""

    symbol: str
    category: str  # "start", "walls", "poison", "movable", "conditions"
    tree_path: tuple
    item_ref: dict | list | None
    label: str
    focus_properties: tuple[str, ...] = ()
    group_key: tuple[str, int] | None = None
    sub_path: tuple | None = None


@dataclass
class LayoutSnapshot:
    """Computed ASCII grid, per-cell entity references, and connected group positions."""

    cols: int
    rows: int
    cell_entries: dict[tuple[int, int], list[CellEntityRef]] = field(default_factory=dict)
    cell_symbol: dict[tuple[int, int], str] = field(default_factory=dict)
    group_cells: dict[tuple[str, int], set[tuple[int, int]]] = field(default_factory=dict)
    group_letters: dict[int, str] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)


def _format_sides_summary(sides: set[str]) -> str:
    if set(ALL_SIDES).issubset(sides):
        return "all"
    ordered = [s for s in ALL_SIDES if s in sides]
    return ", ".join(ordered) if ordered else "none"


def _resolve_condition_cells_raw(cond: dict, cols: int, rows: int) -> list[tuple[int, int]]:
    if any(k in cond for k in ("cell", "range", "ranges")):
        return extract_target_cells(cond, include_cells_list=True, grid_cols=cols, grid_rows=rows)
    return resolve_cell_selector(cond.get("cells"), cols, rows)


def _inspect_condition(
    cond: dict,
    cond_path: tuple,
    cols: int,
    rows: int,
    cell_entries: dict[tuple[int, int], list[CellEntityRef]],
) -> None:
    check = cond.get("check", "")
    if check == "group":
        for sub_idx, sub_item in enumerate(cond.get("items", []) or []):
            if isinstance(sub_item, dict):
                _inspect_condition(sub_item, cond_path + ("items", sub_idx), cols, rows, cell_entries)
        return

    if check == "no_revisit":
        key = "except_cells" if "except_cells" in cond else "except"
        cells = resolve_cell_selector(cond.get(key), cols, rows)
        for pos in cells:
            cell_entries.setdefault(pos, []).append(
                CellEntityRef(
                    symbol="C",
                    category="conditions",
                    tree_path=cond_path,
                    item_ref=cond,
                    label=f"{_short_path_name(cond_path)} (no_revisit except)",
                    focus_properties=("check", key),
                    sub_path=cond_path + (key,),
                )
            )
        return

    cells = _resolve_condition_cells_raw(cond, cols, rows)
    if not cells:
        return

    if check == "end_at":
        sym = "X"
        props: tuple[str, ...] = ("check", "cells")
    elif check == "visit":
        raw_count = cond.get("count")
        raw_min = cond.get("min")
        raw_max = cond.get("max")
        if raw_count == 0 and raw_min is None and raw_max is None:
            sym = "~"
        else:
            sym = "V"
        props = ("check", "count", "operator", "min", "max", "match", "cells")
    elif check == "at_steps":
        sym = "C"
        props = ("check", "rule", "step", "steps", "step_range", "step_expr", "match", "cells")
    elif check == "consecutive":
        sym = "C"
        props = ("check", "count", "match", "cells")
    elif check == "order":
        sym = "C"
        props = ("check", "cells")
    else:
        sym = "C"
        props = ("check", "cells")

    desc = f"{_short_path_name(cond_path)} ({check or 'condition'})"
    for pos in cells:
        cell_entries.setdefault(pos, []).append(
            CellEntityRef(
                symbol=sym,
                category="conditions",
                tree_path=cond_path,
                item_ref=cond,
                label=desc,
                focus_properties=props,
                sub_path=cond_path + ("cells",) if "cells" in cond else None,
            )
        )


def _short_path_name(path: tuple) -> str:
    parts: list[str] = []
    for p in path[1:]:
        if isinstance(p, int):
            if parts:
                parts[-1] = f"{parts[-1]}[{p}]"
            else:
                parts.append(f"[{p}]")
        else:
            parts.append(str(p))
    return ".".join(parts) if parts else "level"


def inspect_level_data(
    level_data: dict,
    level_idx: int = 0,
    letter_overrides: dict[int, str] | None = None,
) -> LayoutSnapshot:
    """Inspect a raw level dict and build cell mappings, connected groups, and ASCII lines."""
    cols, rows = parse_grid_dims(level_data.get("grid"), (DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS))
    cols = max(1, cols)
    rows = max(1, rows)

    cell_entries: dict[tuple[int, int], list[CellEntityRef]] = {}
    group_cells: dict[tuple[str, int], set[tuple[int, int]]] = {}
    group_letters: dict[int, str] = {}
    used_letters: set[str] = set()

    if letter_overrides:
        for letter in letter_overrides.values():
            used_letters.add(letter)

    raw_start = level_data.get("start")
    if is_coord(raw_start):
        s_pos = to_coord(raw_start)
        cell_entries.setdefault(s_pos, []).append(
            CellEntityRef(
                symbol="S",
                category="start",
                tree_path=(level_idx, "start"),
                item_ref=level_data,
                label="start",
                focus_properties=(),
            )
        )

    for field_name, sym in (("walls", "#"), ("poison", "!")):
        items = level_data.get(field_name, [])
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, (dict, list)):
                continue
            parsed = BarrierParser.parse_list([item], grid_cols=cols, grid_rows=rows)
            pos_sides: dict[tuple[int, int], set[str]] = {}
            for b in parsed:
                pos_sides.setdefault(b.pos, set()).add(b.side)
            for pos, sides in pos_sides.items():
                cell_entries.setdefault(pos, []).append(
                    CellEntityRef(
                        symbol=sym,
                        category=field_name,
                        tree_path=(level_idx, field_name, idx),
                        item_ref=item,
                        label=f"{field_name}[{idx}] ({_format_sides_summary(sides)})",
                        focus_properties=("sides", "blocks", "box_blocks", "mode", "cells"),
                    )
                )

    movables = level_data.get("movable", [])
    if isinstance(movables, list):
        for idx, item in enumerate(movables):
            if not isinstance(item, dict):
                continue
            cells = extract_target_cells(item, grid_cols=cols, grid_rows=rows)
            if not cells:
                continue
            connected = parse_bool(item.get("connected", False), default=False)
            if connected:
                letter = (letter_overrides or {}).get(idx)
                if not letter:
                    for ch in GROUP_LETTERS:
                        if ch not in used_letters:
                            letter = ch
                            break
                    if not letter:
                        letter = "A"
                used_letters.add(letter)
                group_letters[idx] = letter
                sym = letter
                g_key: tuple[str, int] | None = ("movable", idx)
                group_cells[g_key] = set(cells)
                desc = f"movable[{idx}] (group '{letter}')"
            else:
                sym = "$"
                g_key = None
                desc = f"movable[{idx}] (box '$')"

            for pos in cells:
                cell_entries.setdefault(pos, []).append(
                    CellEntityRef(
                        symbol=sym,
                        category="movable",
                        tree_path=(level_idx, "movable", idx),
                        item_ref=item,
                        label=desc,
                        focus_properties=(
                            "connected",
                            "can_push_others",
                            "can_be_pushed_by_box",
                            "can_grapple",
                            "blocked_push_from",
                            "cells",
                        ),
                        group_key=g_key,
                    )
                )

    conditions = level_data.get("conditions", [])
    if isinstance(conditions, list):
        for idx, cond in enumerate(conditions):
            if isinstance(cond, dict):
                _inspect_condition(cond, (level_idx, "conditions", idx), cols, rows, cell_entries)

    cell_symbol: dict[tuple[int, int], str] = {}
    lines: list[str] = []
    for y in range(rows):
        row_chars: list[str] = []
        for x in range(cols):
            entries = cell_entries.get((x, y), [])
            if not entries:
                cell_symbol[(x, y)] = "."
                row_chars.append(".")
            elif len(entries) == 1:
                sym = entries[0].symbol
                cell_symbol[(x, y)] = sym
                row_chars.append(sym)
            else:
                cell_symbol[(x, y)] = "?"
                row_chars.append("?")
        lines.append("".join(row_chars))

    return LayoutSnapshot(
        cols=cols,
        rows=rows,
        cell_entries=cell_entries,
        cell_symbol=cell_symbol,
        group_cells=group_cells,
        group_letters=group_letters,
        lines=lines,
    )


def _add_crop_pos(cells_dict: dict, pos: tuple[int, int]) -> None:
    """Subtract a single cell pos from a structured cells selector using 'crop'."""
    coord = [pos[0], pos[1]]
    crop = cells_dict.get("crop")
    if crop is None:
        cells_dict["crop"] = {"individual_cells": [coord]}
        return

    if isinstance(crop, dict):
        if "from" in crop and "to" in crop:
            if not (is_coord(crop["from"]) and is_coord(crop["to"])):
                cells_dict["crop"] = {"individual_cells": [coord]}
            else:
                cells_dict["crop"] = {"individual_cells": [coord], "area": crop}
            return
        ind = crop.setdefault("individual_cells", [])
        if coord not in ind:
            ind.append(coord)
        return

    if isinstance(crop, list):
        if coord not in crop:
            crop.append(coord)


def _remove_pos_from_cells_container(item: dict, pos: tuple[int, int], cols: int, rows: int) -> None:
    """Remove pos from an entity dict supporting both structured 'cells' and legacy keys."""
    cells_val = item.get("cells")
    if isinstance(cells_val, dict):
        ind = cells_val.get("individual_cells")
        if isinstance(ind, list):
            cells_val["individual_cells"] = [
                c for c in ind if extract_cell_coord(c) != pos
            ]
        if pos in resolve_cell_selector(cells_val, cols, rows):
            _add_crop_pos(cells_val, pos)
        return

    remaining = [
        [c[0], c[1]]
        for c in extract_target_cells(item, include_cells_list=True, grid_cols=cols, grid_rows=rows)
        if c != pos
    ]
    if isinstance(item.get("cells"), str):
        remaining = [
            [c[0], c[1]]
            for c in resolve_cell_selector(item["cells"], cols, rows)
            if c != pos
        ]
    for legacy_key in ("cell", "range", "ranges"):
        item.pop(legacy_key, None)
    item["cells"] = {"individual_cells": remaining}


def _add_pos_to_cells_dict(item: dict, pos: tuple[int, int], as_barrier_cell: bool = False) -> None:
    """Ensure pos is included in an entity's structured 'cells' selector."""
    coord = [pos[0], pos[1]]
    cells_val = item.get("cells")
    if not isinstance(cells_val, dict):
        existing = extract_target_cells(item) if isinstance(item, dict) else []
        initial_cells: list[Any] = [[c[0], c[1]] for c in existing]
        cells_val = {"individual_cells": initial_cells}
        for legacy_key in ("cell", "range", "ranges"):
            item.pop(legacy_key, None)
        item["cells"] = cells_val

    ind: list[Any] = cells_val.setdefault("individual_cells", [])
    if not any(extract_cell_coord(c) == pos for c in ind):
        new_entry: Any = create_empty_barrier_cell_item(pos) if as_barrier_cell else coord
        ind.append(new_entry)

    crop = cells_val.get("crop")
    if isinstance(crop, dict) and isinstance(crop.get("individual_cells"), list):
        crop["individual_cells"] = [
            c for c in crop["individual_cells"] if extract_cell_coord(c) != pos
        ]
    elif isinstance(crop, list):
        cells_val["crop"] = [c for c in crop if extract_cell_coord(c) != pos]


def _remove_entry_at_pos(level_data: dict, entry: CellEntityRef, pos: tuple[int, int], cols: int, rows: int) -> None:
    """Remove pos from the entity referenced by entry without changing list indices yet."""
    if entry.category == "start":
        level_data["start"] = [None, None]
        return

    if not isinstance(entry.item_ref, dict):
        return

    if entry.category == "conditions" and entry.item_ref.get("check") == "no_revisit":
        key = "except_cells" if "except_cells" in entry.item_ref else "except"
        exc_val = entry.item_ref.get(key)
        if isinstance(exc_val, dict):
            helper_wrapper = {"cells": exc_val}
            _remove_pos_from_cells_container(helper_wrapper, pos, cols, rows)
        elif isinstance(exc_val, list):
            entry.item_ref[key] = [c for c in exc_val if extract_cell_coord(c) != pos]
        return

    _remove_pos_from_cells_container(entry.item_ref, pos, cols, rows)


def _prune_empty_entities(level_data: dict, cols: int, rows: int) -> None:
    """Remove list entries that became empty after removing all their cells."""
    for field_name in ("walls", "poison"):
        items = level_data.get(field_name)
        if isinstance(items, list):
            level_data[field_name] = [
                item
                for item in items
                if (isinstance(item, dict) and len(BarrierParser.parse_item(item)) > 0)
                or (isinstance(item, list) and len(BarrierParser.parse_legacy_item(item)) > 0)
            ]

    movables = level_data.get("movable")
    if isinstance(movables, list):
        level_data["movable"] = [
            item
            for item in movables
            if isinstance(item, dict)
            and len(extract_target_cells(item, grid_cols=cols, grid_rows=rows)) > 0
        ]

    conditions = level_data.get("conditions")
    if isinstance(conditions, list):
        level_data["conditions"] = _prune_condition_list(conditions, cols, rows)


def _prune_condition_list(conds: list, cols: int, rows: int) -> list:
    kept: list = []
    for cond in conds:
        if not isinstance(cond, dict):
            continue
        check = cond.get("check", "")
        if check == "group":
            cond["items"] = _prune_condition_list(cond.get("items", []) or [], cols, rows)
            kept.append(cond)
        elif check in ("no_revisit", "total_steps", "sequence", ""):
            kept.append(cond)
        else:
            if len(_resolve_condition_cells_raw(cond, cols, rows)) > 0:
                kept.append(cond)
    return kept


def _has_local_barrier_overrides(item: dict) -> bool:
    cells_val = item.get("cells")
    if not isinstance(cells_val, dict):
        return False
    for entry in cells_val.get("individual_cells", []) or []:
        if isinstance(entry, dict) and not parse_bool(entry.get("use_global_fill", True), default=True):
            return True
    for area_key in ("area", "areas"):
        raw_area = cells_val.get(area_key)
        if raw_area is not None:
            entries = raw_area if isinstance(raw_area, list) else [raw_area]
            for a_entry in entries:
                if isinstance(a_entry, dict) and not parse_bool(a_entry.get("use_global_fill", True), default=True):
                    return True
    return False


def _is_simple_barrier(item: dict) -> bool:
    return (
        isinstance(item, dict)
        and isinstance(item.get("cells"), dict)
        and not _has_local_barrier_overrides(item)
        and item.get("fill_mode", item.get("mode", "fill")) == "fill"
        and set(parse_sides(item.get("sides", "all"))) == set(ALL_SIDES)
        and BarrierParser.normalize_barrier_type(item.get("blocks", item.get("block", item.get("type", "both"))))
        == "both"
        and BarrierParser.normalize_barrier_type(
            item.get("box_blocks", item.get("box_type", "both")), allow_none=True
        )
        == "both"
    )


def _place_symbol_at_pos(
    level_data: dict,
    pos: tuple[int, int],
    sym: str,
    group_map: dict[str, dict],
    letter_overrides: dict[int, str],
) -> None:
    """Create or update level entities so pos receives sym."""
    if sym in (".", " ", ""):
        return

    if sym == "S":
        level_data["start"] = [pos[0], pos[1]]
        return

    if sym in ("#", "!"):
        field_name = "walls" if sym == "#" else "poison"
        items = level_data.setdefault(field_name, [])
        target = next((it for it in reversed(items) if isinstance(it, dict) and _is_simple_barrier(it)), None)
        if target is None:
            target = {
                "cells": {"individual_cells": []},
                "mode": "fill",
                "sides": ["up", "down", "left", "right"],
                "blocks": "both",
                "box_blocks": "both",
            }
            items.append(target)
        _add_pos_to_cells_dict(target, pos, as_barrier_cell=True)
        return

    if sym == "$":
        movables = level_data.setdefault("movable", [])
        box = create_empty_movable()
        box["cells"] = {"individual_cells": [[pos[0], pos[1]]]}
        box["connected"] = False
        movables.append(box)
        return

    if sym == "X":
        conds = level_data.setdefault("conditions", [])
        target = next(
            (c for c in reversed(conds) if isinstance(c, dict) and c.get("check") == "end_at"),
            None,
        )
        if target is None:
            target = create_empty_condition("end_at")
            target["cells"] = {"individual_cells": []}
            conds.append(target)
        _add_pos_to_cells_dict(target, pos)
        return

    if sym == "V":
        conds = level_data.setdefault("conditions", [])
        target = next(
            (
                c
                for c in reversed(conds)
                if isinstance(c, dict)
                and c.get("check") == "visit"
                and c.get("count", 1) == 1
                and c.get("operator", ">=") == ">="
                and c.get("min") is None
                and c.get("max") is None
            ),
            None,
        )
        if target is None:
            target = create_empty_condition("visit")
            target["cells"] = {"individual_cells": []}
            conds.append(target)
        _add_pos_to_cells_dict(target, pos)
        return

    if sym == "~":
        conds = level_data.setdefault("conditions", [])
        target = next(
            (
                c
                for c in reversed(conds)
                if isinstance(c, dict)
                and c.get("check") == "visit"
                and c.get("count") == 0
                and c.get("min") is None
                and c.get("max") is None
            ),
            None,
        )
        if target is None:
            target = create_empty_condition("visit")
            target["cells"] = {"individual_cells": []}
            target["count"] = 0
            target["operator"] = "=="
            conds.append(target)
        _add_pos_to_cells_dict(target, pos)
        return

    if sym == "C":
        conds = level_data.setdefault("conditions", [])
        cond = create_empty_condition("at_steps")
        cond["cells"] = {"individual_cells": [[pos[0], pos[1]]]}
        conds.append(cond)
        return

    if sym.isalpha():
        movables = level_data.setdefault("movable", [])
        group_item = group_map.get(sym)
        if group_item is None or group_item not in movables:
            group_item = create_empty_movable()
            group_item["cells"] = {"individual_cells": []}
            group_item["connected"] = True
            movables.append(group_item)
            group_map[sym] = group_item
            letter_overrides[len(movables) - 1] = sym
        _add_pos_to_cells_dict(group_item, pos)


def _rebuild_letter_overrides(level_data: dict, old_letter_by_id: dict[int, str], letter_overrides: dict[int, str]) -> None:
    """Keep transient letter assignments aligned with movable indices after list pruning."""
    letter_overrides.clear()
    movables = level_data.get("movable", [])
    if not isinstance(movables, list):
        return
    for idx, item in enumerate(movables):
        if id(item) in old_letter_by_id:
            letter_overrides[idx] = old_letter_by_id[id(item)]


def clear_cell_entities(
    level_data: dict,
    pos: tuple[int, int],
    letter_overrides: dict[int, str] | None = None,
) -> None:
    """Remove all entities occupying cell pos from level_data."""
    overrides = letter_overrides if letter_overrides is not None else {}
    snap = inspect_level_data(level_data, letter_overrides=overrides)
    movables = level_data.get("movable", [])
    old_letter_by_id = {
        id(movables[idx]): letter
        for idx, letter in snap.group_letters.items()
        if isinstance(movables, list) and 0 <= idx < len(movables)
    }

    for entry in snap.cell_entries.get(pos, []):
        _remove_entry_at_pos(level_data, entry, pos, snap.cols, snap.rows)

    _prune_empty_entities(level_data, snap.cols, snap.rows)
    _rebuild_letter_overrides(level_data, old_letter_by_id, overrides)


def set_cell_symbol(
    level_data: dict,
    pos: tuple[int, int],
    new_symbol: str,
    replace_existing: bool = True,
    letter_overrides: dict[int, str] | None = None,
) -> None:
    """Place or replace an entity symbol at pos from the interactive layout grid."""
    overrides = letter_overrides if letter_overrides is not None else {}
    snap = inspect_level_data(level_data, letter_overrides=overrides)
    movables = level_data.get("movable", [])
    old_letter_by_id = {
        id(movables[idx]): letter
        for idx, letter in snap.group_letters.items()
        if isinstance(movables, list) and 0 <= idx < len(movables)
    }
    group_map: dict[str, dict] = {
        letter: movables[idx]
        for idx, letter in snap.group_letters.items()
        if isinstance(movables, list) and 0 <= idx < len(movables) and isinstance(movables[idx], dict)
    }

    if replace_existing:
        for entry in snap.cell_entries.get(pos, []):
            _remove_entry_at_pos(level_data, entry, pos, snap.cols, snap.rows)

    _place_symbol_at_pos(level_data, pos, new_symbol, group_map, overrides)
    if new_symbol.isalpha() and new_symbol not in ("S", "X", "V", "C") and new_symbol in group_map:
        old_letter_by_id[id(group_map[new_symbol])] = new_symbol

    _prune_empty_entities(level_data, snap.cols, snap.rows)
    _rebuild_letter_overrides(level_data, old_letter_by_id, overrides)


def apply_ascii_lines_to_level(
    level_data: dict,
    lines: list[str],
    letter_overrides: dict[int, str] | None = None,
) -> None:
    """Differentially sync edited ASCII lines back into level_data without losing fine-tuned fields."""
    overrides = letter_overrides if letter_overrides is not None else {}
    cleaned_lines = [line.rstrip("\r") for line in lines]
    if not cleaned_lines:
        cleaned_lines = ["."]

    new_rows = max(1, len(cleaned_lines))
    new_cols = max(1, max((len(line) for line in cleaned_lines), default=1))

    prev_snap = inspect_level_data(level_data, letter_overrides=overrides)
    movables = level_data.get("movable", [])
    old_letter_by_id: dict[int, str] = {
        id(movables[idx]): letter
        for idx, letter in prev_snap.group_letters.items()
        if isinstance(movables, list) and 0 <= idx < len(movables)
    }
    group_map: dict[str, dict] = {
        letter: movables[idx]
        for idx, letter in prev_snap.group_letters.items()
        if isinstance(movables, list) and 0 <= idx < len(movables) and isinstance(movables[idx], dict)
    }

    if isinstance(level_data.get("grid"), list):
        level_data["grid"] = [new_cols, new_rows]
    else:
        level_data["grid"] = {"cols": new_cols, "rows": new_rows}

    all_positions = set(prev_snap.cell_entries.keys())
    for y in range(new_rows):
        for x in range(new_cols):
            all_positions.add((x, y))

    additions: list[tuple[tuple[int, int], str]] = []

    for pos in sorted(all_positions, key=lambda p: (p[1], p[0])):
        px, py = pos
        old_sym = prev_snap.cell_symbol.get(pos, ".")
        if px < new_cols and py < new_rows:
            row_str = cleaned_lines[py]
            raw_ch = row_str[px] if px < len(row_str) else "."
            new_sym = "." if raw_ch == " " else raw_ch
        else:
            new_sym = "."

        if new_sym == old_sym:
            continue

        if new_sym == "?" and old_sym == "?":
            continue

        for entry in prev_snap.cell_entries.get(pos, []):
            _remove_entry_at_pos(level_data, entry, pos, prev_snap.cols, prev_snap.rows)

        if new_sym not in (".", "?"):
            additions.append((pos, new_sym))

    for pos, sym in additions:
        _place_symbol_at_pos(level_data, pos, sym, group_map, overrides)
        if sym.isalpha() and sym not in ("S", "X", "V", "C") and sym in group_map:
            old_letter_by_id[id(group_map[sym])] = sym

    _prune_empty_entities(level_data, new_cols, new_rows)
    _rebuild_letter_overrides(level_data, old_letter_by_id, overrides)


def _resolve_selector_subpath(
    selector_dict: dict,
    sub_rel: tuple,
    cols: int,
    rows: int,
) -> list[tuple[int, int]]:
    """Resolve cells represented by a structured selector or a specific child sub-path."""
    if not sub_rel:
        return resolve_cell_selector(selector_dict, cols, rows)

    head = sub_rel[0]
    if head == "individual_cells":
        ind = selector_dict.get("individual_cells")
        if isinstance(ind, list):
            if len(sub_rel) >= 2 and isinstance(sub_rel[1], int):
                idx = sub_rel[1]
                if 0 <= idx < len(ind):
                    coord = extract_cell_coord(ind[idx])
                    return [coord] if coord is not None else []
                return []
            result: list[tuple[int, int]] = []
            for entry in ind:
                coord = extract_cell_coord(entry)
                if coord is not None:
                    result.append(coord)
            return result
        return []

    if head in ("area", "areas", "crop", "crops"):
        sub_val = selector_dict.get(head)
        if isinstance(sub_val, dict):
            if len(sub_rel) == 1:
                return resolve_cell_selector(sub_val, cols, rows)
            if sub_rel[1] in ("from", "to"):
                corner = sub_val.get(sub_rel[1])
                return [to_coord(corner)] if is_coord(corner) else []
            return _resolve_selector_subpath(sub_val, sub_rel[1:], cols, rows)
        if isinstance(sub_val, list):
            if len(sub_rel) >= 2 and isinstance(sub_rel[1], int):
                idx = sub_rel[1]
                if 0 <= idx < len(sub_val):
                    elem = sub_val[idx]
                    if isinstance(elem, dict) and len(sub_rel) >= 3 and sub_rel[2] in ("from", "to"):
                        corner = elem.get(sub_rel[2])
                        return [to_coord(corner)] if is_coord(corner) else []
                    return resolve_cell_selector(elem, cols, rows)
                return []
            return resolve_cell_selector(sub_val, cols, rows)
        return []

    if head == "preset":
        preset = selector_dict.get("preset")
        return resolve_named_cells(preset, cols, rows) if isinstance(preset, str) else []

    return resolve_cell_selector(selector_dict, cols, rows)


def _collect_all_condition_cells(cond: dict, cols: int, rows: int) -> list[tuple[int, int]]:
    check = cond.get("check", "")
    if check == "group":
        collected: list[tuple[int, int]] = []
        for item in cond.get("items", []) or []:
            if isinstance(item, dict):
                collected.extend(_collect_all_condition_cells(item, cols, rows))
        return list(dict.fromkeys(collected))
    if check == "no_revisit":
        spec = cond.get("except_cells") if "except_cells" in cond else cond.get("except")
        return resolve_cell_selector(spec, cols, rows)
    return _resolve_condition_cells_raw(cond, cols, rows)


def _resolve_condition_subpath(
    cond: dict,
    sub_rel: tuple,
    cols: int,
    rows: int,
) -> list[tuple[int, int]]:
    if cond.get("check") == "group":
        if len(sub_rel) >= 2 and sub_rel[0] == "items" and isinstance(sub_rel[1], int):
            items = cond.get("items", []) or []
            idx = sub_rel[1]
            if 0 <= idx < len(items) and isinstance(items[idx], dict):
                return _resolve_condition_subpath(items[idx], sub_rel[2:], cols, rows)
        return _collect_all_condition_cells(cond, cols, rows)

    if sub_rel and sub_rel[0] == "cells" and isinstance(cond.get("cells"), dict):
        return _resolve_selector_subpath(cond["cells"], sub_rel[1:], cols, rows)

    if sub_rel and sub_rel[0] == "except_cells" and isinstance(cond.get("except_cells"), dict):
        return _resolve_selector_subpath(cond["except_cells"], sub_rel[1:], cols, rows)

    return _collect_all_condition_cells(cond, cols, rows)


def resolve_highlighted_cells_for_path(
    level_data: dict,
    level_idx: int,
    selected_path: tuple,
) -> list[tuple[int, int]]:
    """Return grid cells corresponding to the node currently selected in the object tree."""
    if not isinstance(level_data, dict) or not selected_path:
        return []
    if selected_path[0] != level_idx or len(selected_path) < 2:
        return []

    cols, rows = parse_grid_dims(level_data.get("grid"), (DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS))
    cols = max(1, cols)
    rows = max(1, rows)
    rel = selected_path[1:]
    top = rel[0]

    if top == "start":
        raw_start = level_data.get("start")
        return [to_coord(raw_start)] if is_coord(raw_start) else []

    if top in ("walls", "poison"):
        items = level_data.get(top, [])
        if not isinstance(items, list):
            return []
        if len(rel) == 1:
            return list(dict.fromkeys(b.pos for b in BarrierParser.parse_list(items, grid_cols=cols, grid_rows=rows)))
        if isinstance(rel[1], int) and 0 <= rel[1] < len(items):
            item = items[rel[1]]
            if (
                isinstance(item, dict)
                and len(rel) >= 3
                and rel[2] == "cells"
                and isinstance(item.get("cells"), dict)
            ):
                return _resolve_selector_subpath(item["cells"], rel[3:], cols, rows)
            return list(dict.fromkeys(b.pos for b in BarrierParser.parse_list([item], grid_cols=cols, grid_rows=rows)))
        return []

    if top == "movable":
        items = level_data.get("movable", [])
        if not isinstance(items, list):
            return []
        if len(rel) == 1:
            all_cells: list[tuple[int, int]] = []
            for item in items:
                if isinstance(item, dict):
                    all_cells.extend(extract_target_cells(item, grid_cols=cols, grid_rows=rows))
            return list(dict.fromkeys(all_cells))
        if isinstance(rel[1], int) and 0 <= rel[1] < len(items):
            item = items[rel[1]]
            if not isinstance(item, dict):
                return []
            if len(rel) >= 3 and rel[2] == "cells" and isinstance(item.get("cells"), dict):
                return _resolve_selector_subpath(item["cells"], rel[3:], cols, rows)
            return extract_target_cells(item, grid_cols=cols, grid_rows=rows)
        return []

    if top == "conditions":
        conds = level_data.get("conditions", [])
        if not isinstance(conds, list):
            return []
        if len(rel) == 1:
            all_cond_cells: list[tuple[int, int]] = []
            for cond in conds:
                if isinstance(cond, dict):
                    all_cond_cells.extend(_collect_all_condition_cells(cond, cols, rows))
            return list(dict.fromkeys(all_cond_cells))
        if isinstance(rel[1], int) and 0 <= rel[1] < len(conds) and isinstance(conds[rel[1]], dict):
            return _resolve_condition_subpath(conds[rel[1]], rel[2:], cols, rows)
        return []

    return []
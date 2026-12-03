"""Barrier parsing (walls and poison) and grid traversal checks."""

from typing import NamedTuple

from .geometry import (
    ALL_SIDES,
    extract_area_rects,
    extract_target_shapes,
    generate_perimeter_edges,
    generate_rect_cells,
    get_step_direction,
    in_bounds,
    is_coord,
    opposite_side,
    parse_sides,
    resolve_cell_selector,
    resolve_named_cells,
    to_coord,
)
from .level_schema import BLOCK_TYPE_MAP


class Barrier(NamedTuple):
    """Represents a directional barrier placed on a cell edge."""

    pos: tuple[int, int]
    side: str
    barrier_type: str  # "inner" (exit_only), "outer" (entry_only), or "both"
    box_barrier_type: str = "both"  # "inner", "outer", "both", or "none"


class BarrierParser:
    """Parses barrier definitions supporting both current dict and legacy list formats."""

    @classmethod
    def normalize_barrier_type(
        cls,
        raw_type,
        default_type: str = "both",
        allow_none: bool = False,
    ) -> str:
        """Map readable and legacy barrier direction labels to 'inner'/'outer'/'both' (or 'none')."""
        if not isinstance(raw_type, str):
            return default_type
        mapped = BLOCK_TYPE_MAP.get(raw_type.strip().lower(), default_type)
        if mapped == "none" and not allow_none:
            return default_type
        return mapped

    @classmethod
    def is_new_format(cls, item) -> bool:
        """Return True if item matches the dictionary-based barrier format."""
        return isinstance(item, dict) and any(
            key in item
            for key in (
                "cell",
                "cells",
                "range",
                "ranges",
                "type",
                "blocks",
                "box_blocks",
                "box_type",
                "sides",
                "mode",
                "fill_mode",
            )
        )

    @classmethod
    def parse_list(cls, items: list, default_type: str = "both") -> list[Barrier]:
        """Parse a mixed list of new and legacy barrier items."""
        parsed: list[Barrier] = []
        for item in items:
            if cls.is_new_format(item):
                parsed.extend(cls.parse_item(item, default_type=default_type))
            else:
                parsed.extend(cls.parse_legacy_item(item))
        return parsed

    @classmethod
    def _collect_except_edges(
        cls,
        except_list: list,
        default_type: str,
    ) -> set[tuple[tuple[int, int], str]]:
        """Build a set of (cell, side) pairs excluded from barrier generation."""
        except_set: set[tuple[tuple[int, int], str]] = set()
        for exc in except_list:
            if isinstance(exc, dict) and cls.is_new_format(exc):
                for barrier in cls.parse_item(exc, default_type):
                    except_set.add((barrier.pos, barrier.side))
            elif isinstance(exc, list):
                if is_coord(exc):
                    cell = to_coord(exc)
                    for side in ALL_SIDES:
                        except_set.add((cell, side))
                elif len(exc) == 2 and is_coord(exc[0]) and is_coord(exc[1]):
                    for cell in generate_rect_cells(exc[0], exc[1]):
                        for side in ALL_SIDES:
                            except_set.add((cell, side))
        return except_set

    @classmethod
    def _parse_structured_cells(
        cls,
        cells_dict: dict,
        mode: str,
        sides: list[str],
        b_type: str,
        box_type: str,
        except_set: set[tuple[tuple[int, int], str]],
    ) -> list[Barrier]:
        """Parse the self-explanatory {'individual_cells', 'area', 'crop', 'preset'} cells dict."""
        barriers: list[Barrier] = []

        crop_cells: set[tuple[int, int]] = set()
        for crop_key in ("crop", "crops"):
            if crop_key in cells_dict and cells_dict[crop_key] is not None:
                crop_cells.update(resolve_cell_selector(cells_dict[crop_key]))

        if mode == "perimeter":
            for c in cells_dict.get("individual_cells", []) or []:
                if is_coord(c):
                    cell = to_coord(c)
                    if cell not in crop_cells:
                        for side in sides:
                            if (cell, side) not in except_set:
                                barriers.append(Barrier(cell, side, b_type, box_type))

            for area_key in ("area", "areas"):
                if area_key in cells_dict and cells_dict[area_key] is not None:
                    for start, end in extract_area_rects(cells_dict[area_key]):
                        for coords, side in generate_perimeter_edges(start, end, sides):
                            if coords not in crop_cells and (coords, side) not in except_set:
                                barriers.append(Barrier(coords, side, b_type, box_type))

            preset = cells_dict.get("preset")
            if isinstance(preset, str) and preset:
                for cell in resolve_named_cells(preset, 0, 0):
                    if cell not in crop_cells:
                        for side in sides:
                            if (cell, side) not in except_set:
                                barriers.append(Barrier(cell, side, b_type, box_type))
        else:
            for cell in resolve_cell_selector(cells_dict):
                for side in sides:
                    if (cell, side) not in except_set:
                        barriers.append(Barrier(cell, side, b_type, box_type))

        return barriers

    @classmethod
    def parse_item(cls, item: dict, default_type: str = "both") -> list[Barrier]:
        """Parse a single dictionary-format barrier specification."""
        if not isinstance(item, dict):
            return []

        barriers: list[Barrier] = []
        raw_type = item.get("blocks", item.get("type", default_type))
        b_type = cls.normalize_barrier_type(raw_type, default_type=default_type, allow_none=False)
        raw_box_type = item.get("box_blocks", item.get("box_type", "both"))
        box_type = cls.normalize_barrier_type(raw_box_type, default_type="both", allow_none=True)
        mode = item.get("fill_mode", item.get("mode", "fill")) or "fill"
        sides = parse_sides(item.get("sides", "all"))
        except_set = cls._collect_except_edges(item.get("except", []) or [], b_type)

        if "cells" in item and isinstance(item["cells"], dict):
            barriers.extend(
                cls._parse_structured_cells(
                    item["cells"], mode, sides, b_type, box_type, except_set
                )
            )

        # Also handle legacy/sibling cell/range/ranges fields (and list-style 'cells')
        sibling_dict = {
            k: v
            for k, v in item.items()
            if k in ("cell", "range", "ranges") or (k == "cells" and isinstance(v, list))
        }
        for target in extract_target_shapes(sibling_dict):
            if target[0] == "cell":
                cell = target[1]
                for side in sides:
                    if (cell, side) not in except_set:
                        barriers.append(Barrier(cell, side, b_type, box_type))
            elif target[0] == "range":
                start, end = target[1], target[2]
                if mode == "perimeter":
                    for coords, side in generate_perimeter_edges(start, end, sides):
                        if (coords, side) not in except_set:
                            barriers.append(Barrier(coords, side, b_type, box_type))
                else:
                    for cell in generate_rect_cells(start, end):
                        for side in sides:
                            if (cell, side) not in except_set:
                                barriers.append(Barrier(cell, side, b_type, box_type))

        return barriers

    @classmethod
    def parse_legacy_item(cls, item) -> list[Barrier]:
        """Parse a legacy [target, {sides_key: barrier_type, ...}] barrier entry."""
        if not isinstance(item, list) or len(item) != 2:
            return []

        raw_target, sides_dict = item[0], item[1]
        if not isinstance(sides_dict, dict):
            return []

        barriers: list[Barrier] = []
        modes = sides_dict.get("modes", [])
        except_spec = sides_dict.get("except", [])
        is_perimeter = "perimeter" in modes or "box" in modes

        perimeter_sides_override = None
        if is_perimeter:
            for mode_token in modes:
                if mode_token not in ("perimeter", "box", "fill", "standart", "standard"):
                    if mode_token and all(ch.lower() in "lrud" for ch in mode_token):
                        perimeter_sides_override = parse_sides(mode_token)
                        break

        except_set = cls._collect_except_edges(except_spec, "both")

        def is_range(r) -> bool:
            return isinstance(r, list) and len(r) == 2 and is_coord(r[0]) and is_coord(r[1])

        def is_multi_range(r) -> bool:
            return isinstance(r, list) and all(is_range(x) for x in r)

        ranges = []
        if is_multi_range(raw_target):
            for r in raw_target:
                ranges.append((to_coord(r[0]), to_coord(r[1])))
        elif is_range(raw_target):
            ranges.append((to_coord(raw_target[0]), to_coord(raw_target[1])))
        elif is_coord(raw_target):
            coord = to_coord(raw_target)
            ranges.append((coord, coord))
        elif isinstance(raw_target, list):
            for c in raw_target:
                if is_coord(c):
                    coord = to_coord(c)
                    ranges.append((coord, coord))

        for sides_key, b_type in sides_dict.items():
            if sides_key in ("modes", "except"):
                continue
            if b_type not in ("inner", "outer", "both"):
                continue

            sides = parse_sides(sides_key) if sides_key else list(ALL_SIDES)
            if is_perimeter and perimeter_sides_override is not None:
                sides = perimeter_sides_override

            for start, end in ranges:
                if is_perimeter:
                    for coords, side in generate_perimeter_edges(start, end, sides):
                        if (coords, side) not in except_set:
                            barriers.append(Barrier(coords, side, b_type))
                else:
                    for cell in generate_rect_cells(start, end):
                        for side in sides:
                            if (cell, side) not in except_set:
                                barriers.append(Barrier(cell, side, b_type))

        return barriers


def _effective_barrier_type(barrier, for_box: bool = False) -> str:
    if for_box:
        return barrier[3] if len(barrier) >= 4 else barrier[2]
    return barrier[2]


def is_exit_blocked(
    current_pos: tuple[int, int] | list[int],
    move_dir: str,
    barriers_data,
    for_box: bool = False,
) -> bool:
    """Return True if exiting current_pos toward move_dir hits an inner/both barrier."""
    if not barriers_data:
        return False
    pos = tuple(current_pos)
    for barrier in barriers_data:
        b_pos = barrier[0]
        b_side = barrier[1]
        b_type = _effective_barrier_type(barrier, for_box=for_box)
        if pos == b_pos and b_side == move_dir and b_type in ("inner", "both"):
            return True
    return False


def is_entry_blocked(
    next_pos: tuple[int, int] | list[int],
    move_dir: str,
    barriers_data,
    grid_cols: int | None = None,
    grid_rows: int | None = None,
    for_box: bool = False,
) -> bool:
    """Return True if entering next_pos along move_dir hits an outer/both barrier."""
    if not barriers_data:
        return False
    if grid_cols is not None and grid_rows is not None and not in_bounds(next_pos, grid_cols, grid_rows):
        return False

    pos = tuple(next_pos)
    entry_side = opposite_side(move_dir)
    for barrier in barriers_data:
        b_pos = barrier[0]
        b_side = barrier[1]
        b_type = _effective_barrier_type(barrier, for_box=for_box)
        if pos == b_pos and b_side == entry_side and b_type in ("outer", "both"):
            return True
    return False


def is_path_clear(
    current_pos: tuple[int, int] | list[int],
    next_pos: tuple[int, int] | list[int],
    barriers_data,
    for_box: bool = False,
) -> bool:
    """Return True if moving between two adjacent cells does not cross any barrier."""
    if not barriers_data:
        return True

    move_dir = get_step_direction(to_coord(current_pos), to_coord(next_pos))
    if not move_dir:
        return True

    if is_exit_blocked(current_pos, move_dir, barriers_data, for_box=for_box):
        return False
    if is_entry_blocked(next_pos, move_dir, barriers_data, for_box=for_box):
        return False
    return True
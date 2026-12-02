"""Barrier parsing (walls and poison) and grid traversal checks."""

from typing import NamedTuple

from .geometry import (
    ALL_SIDES,
    extract_target_shapes,
    generate_perimeter_edges,
    generate_rect_cells,
    get_step_direction,
    in_bounds,
    is_coord,
    opposite_side,
    parse_sides,
    to_coord,
)


class Barrier(NamedTuple):
    """Represents a directional barrier placed on a cell edge."""

    pos: tuple[int, int]
    side: str
    barrier_type: str  # "inner", "outer", or "both"


class BarrierParser:
    """Parses barrier definitions supporting both the current dict and legacy list formats."""

    @classmethod
    def is_new_format(cls, item) -> bool:
        """Return True if item matches the dictionary-based barrier format."""
        return isinstance(item, dict) and any(
            key in item for key in ("cell", "cells", "range", "ranges", "type", "sides", "mode")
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
    def _collect_except_edges(cls, except_list: list, default_type: str) -> set[tuple[tuple[int, int], str]]:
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
    def parse_item(cls, item: dict, default_type: str = "both") -> list[Barrier]:
        """Parse a single dictionary-format barrier specification."""
        if not isinstance(item, dict):
            return []

        barriers: list[Barrier] = []
        b_type = item.get("type", default_type)
        mode = item.get("mode", "fill")
        sides = parse_sides(item.get("sides", "all"))
        targets = extract_target_shapes(item)
        except_set = cls._collect_except_edges(item.get("except", []), b_type)

        for target in targets:
            if target[0] == "cell":
                cell = target[1]
                for side in sides:
                    if (cell, side) not in except_set:
                        barriers.append(Barrier(cell, side, b_type))
            elif target[0] == "range":
                start, end = target[1], target[2]
                if mode == "perimeter":
                    for coords, side in generate_perimeter_edges(start, end, sides):
                        if (coords, side) not in except_set:
                            barriers.append(Barrier(coords, side, b_type))
                else:
                    for cell in generate_rect_cells(start, end):
                        for side in sides:
                            if (cell, side) not in except_set:
                                barriers.append(Barrier(cell, side, b_type))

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


def is_exit_blocked(current_pos: tuple[int, int] | list[int], move_dir: str, barriers_data) -> bool:
    """Return True if exiting current_pos toward move_dir hits an inner/both barrier."""
    if not barriers_data:
        return False
    pos = tuple(current_pos)
    for b_pos, b_side, b_type in barriers_data:
        if pos == b_pos and b_side == move_dir and b_type in ("inner", "both"):
            return True
    return False


def is_entry_blocked(
    next_pos: tuple[int, int] | list[int],
    move_dir: str,
    barriers_data,
    grid_cols: int | None = None,
    grid_rows: int | None = None,
) -> bool:
    """Return True if entering next_pos along move_dir hits an outer/both barrier."""
    if not barriers_data:
        return False
    if grid_cols is not None and grid_rows is not None and not in_bounds(next_pos, grid_cols, grid_rows):
        return False

    pos = tuple(next_pos)
    entry_side = opposite_side(move_dir)
    for b_pos, b_side, b_type in barriers_data:
        if pos == b_pos and b_side == entry_side and b_type in ("outer", "both"):
            return True
    return False


def is_path_clear(current_pos: tuple[int, int] | list[int], next_pos: tuple[int, int] | list[int], barriers_data) -> bool:
    """Return True if moving between two adjacent cells does not cross any barrier."""
    if not barriers_data:
        return True

    move_dir = get_step_direction(tuple(current_pos), tuple(next_pos))
    if not move_dir:
        return True

    if is_exit_blocked(current_pos, move_dir, barriers_data):
        return False
    if is_entry_blocked(next_pos, move_dir, barriers_data):
        return False
    return True
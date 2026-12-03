"""Pure game logic for movable objects (boxes and connected groups)."""

from collections import deque
from dataclasses import dataclass, field

from .barriers import is_path_clear


def _is_clear_for_box(clear_func, pos, next_pos, barriers_data) -> bool:
    """Invoke path check with for_box=True when using the built-in barrier API."""
    if clear_func is is_path_clear:
        return is_path_clear(pos, next_pos, barriers_data, for_box=True)
    return clear_func(pos, next_pos, barriers_data)
from .geometry import (
    direction_delta,
    extract_target_cells,
    in_bounds,
    move_char_to_direction,
    opposite_side,
    parse_bool,
    parse_sides,
)


@dataclass
class MoveResult:
    """Outcome of attempting a player step with movable objects."""

    can_move: bool = False
    hit_poison: bool = False
    blocked_by_wall: bool = False
    blocked_by_box: bool = False
    out_of_bounds: bool = False
    moves_made: list[tuple[tuple[int, int], tuple[int, int]]] = field(default_factory=list)
    target_pos: tuple[int, int] | None = None


class MovableObject:
    """Represents a single movable box on the grid."""

    def __init__(
        self,
        pos,
        blocked=None,
        can_push: bool = True,
        can_be_pushed_by: bool = True,
        group_id: int | None = None,
        can_grapple: bool = True,
    ):
        """
        Args:
            pos: Grid position (x, y).
            blocked: Sides from which the box cannot be pushed ('up', 'down', 'left', 'right').
            can_push: Whether this box can push other boxes ahead of it.
            can_be_pushed_by: Whether another box can push this box.
            group_id: Connected group identifier, or None if standalone.
            can_grapple: Whether this box can be grabbed with Shift when grab_boxes is enabled.
        """
        self.pos = tuple(pos)
        self.blocked = set(blocked) if blocked else set()
        self.can_push = can_push
        self.can_be_pushed_by = can_be_pushed_by
        self.group_id = group_id
        self.can_grapple = can_grapple

    def copy(self) -> "MovableObject":
        """Create an independent copy of this movable object."""
        return MovableObject(
            self.pos,
            self.blocked.copy(),
            self.can_push,
            self.can_be_pushed_by,
            self.group_id,
            self.can_grapple,
        )


class MovableManager:
    """Manages all movable objects and push resolution on a level."""

    def __init__(self):
        self.objects: dict[tuple[int, int], MovableObject] = {}
        self.initial_objects: dict[tuple[int, int], MovableObject] = {}

    def copy_state(self) -> dict[tuple[int, int], MovableObject]:
        """Return a deep copy of current movable positions for undo/savestates."""
        return {pos: obj.copy() for pos, obj in self.objects.items()}

    def restore_state(self, state) -> None:
        """Restore movable object positions from a saved copy."""
        if state is None:
            self.objects = {}
            return
        self.objects = {pos: obj.copy() for pos, obj in state.items()}

    def reset(self) -> None:
        """Reset all objects back to their initial positions."""
        self.objects = {pos: obj.copy() for pos, obj in self.initial_objects.items()}

    def clear(self) -> None:
        """Remove all objects from the manager."""
        self.objects.clear()
        self.initial_objects.clear()

    def add_object(
        self,
        pos,
        blocked=None,
        can_push: bool = True,
        can_be_pushed_by: bool = True,
        group_id: int | None = None,
        can_grapple: bool = True,
    ) -> None:
        """Register an object at the given position."""
        pos = tuple(pos)
        obj = MovableObject(pos, blocked, can_push, can_be_pushed_by, group_id, can_grapple)
        self.objects[pos] = obj
        self.initial_objects[pos] = obj.copy()

    def get_at(self, pos) -> MovableObject | None:
        """Return the object at pos, or None if the cell is empty."""
        return self.objects.get(tuple(pos))

    def has_object_at(self, pos) -> bool:
        """Return True if an object occupies pos."""
        return tuple(pos) in self.objects

    def get_group_positions(self, group_id: int | None) -> set[tuple[int, int]]:
        """Return all current grid positions belonging to group_id."""
        if group_id is None:
            return set()
        return {pos for pos, obj in self.objects.items() if obj.group_id == group_id}

    def try_push(
        self,
        player_pos,
        move_char: str,
        grid_cols: int,
        grid_rows: int,
        walls_data,
        poison_data,
        is_path_clear_func=None,
    ) -> MoveResult:
        """Attempt a player move and resolve any box or connected-group pushes."""
        clear_check = is_path_clear_func or is_path_clear
        result = MoveResult()

        direction = move_char_to_direction(move_char)
        if not direction:
            return result

        dx, dy = direction_delta(direction)
        target_pos = (player_pos[0] + dx, player_pos[1] + dy)
        result.target_pos = target_pos

        if not in_bounds(target_pos, grid_cols, grid_rows):
            result.out_of_bounds = True
            return result

        if not clear_check(tuple(player_pos), target_pos, poison_data):
            result.hit_poison = True
            return result

        if not clear_check(tuple(player_pos), target_pos, walls_data):
            result.blocked_by_wall = True
            return result

        obj = self.get_at(target_pos)
        if not obj:
            result.can_move = True
            return result

        push_side = opposite_side(direction)
        if push_side in obj.blocked:
            result.blocked_by_box = True
            return result

        return self._collect_push_wave(
            target_pos,
            direction,
            grid_cols,
            grid_rows,
            walls_data,
            poison_data,
            clear_check,
        )

    def try_grab(
        self,
        player_pos,
        move_char: str,
        walls_data,
        is_path_clear_func=None,
    ) -> str | None:
        """Attempt to grab an adjacent box in move_char's direction without stepping."""
        clear_check = is_path_clear_func or is_path_clear
        direction = move_char_to_direction(move_char)
        if not direction:
            return None

        dx, dy = direction_delta(direction)
        target_pos = (player_pos[0] + dx, player_pos[1] + dy)
        obj = self.get_at(target_pos)
        if obj is None or not obj.can_grapple:
            return None

        if not clear_check(tuple(player_pos), target_pos, walls_data):
            return None

        return direction

    def try_move(
        self,
        player_pos,
        move_char: str,
        grab_dir: str | None,
        grid_cols: int,
        grid_rows: int,
        walls_data,
        poison_data,
        is_path_clear_func=None,
    ) -> MoveResult:
        """Move player normally (try_push) or together with a currently grabbed box/group."""
        clear_check = is_path_clear_func or is_path_clear
        if not grab_dir:
            return self.try_push(
                player_pos, move_char, grid_cols, grid_rows, walls_data, poison_data, clear_check
            )

        direction = move_char_to_direction(move_char)
        if not direction:
            return MoveResult()

        gdx, gdy = direction_delta(grab_dir)
        grab_pos = (player_pos[0] + gdx, player_pos[1] + gdy)
        grabbed_obj = self.get_at(grab_pos)
        if not grabbed_obj or direction == grab_dir:
            return self.try_push(
                player_pos, move_char, grid_cols, grid_rows, walls_data, poison_data, clear_check
            )

        dx, dy = direction_delta(direction)
        player_next = (player_pos[0] + dx, player_pos[1] + dy)
        result = MoveResult(target_pos=player_next)

        if not in_bounds(player_next, grid_cols, grid_rows):
            result.out_of_bounds = True
            return result

        if not clear_check(tuple(player_pos), player_next, poison_data):
            result.hit_poison = True
            return result

        if not clear_check(tuple(player_pos), player_next, walls_data):
            result.blocked_by_wall = True
            return result

        moving_positions = (
            self.get_group_positions(grabbed_obj.group_id)
            if grabbed_obj.group_id is not None
            else {grab_pos}
        )

        occupant = self.get_at(player_next)
        if occupant and player_next not in moving_positions:
            result.blocked_by_box = True
            return result

        box_check = self._can_move_positions_atomic(
            moving_positions,
            direction,
            grid_cols,
            grid_rows,
            walls_data,
            poison_data,
            clear_check,
            forbidden_destinations={player_next},
        )
        if not box_check.can_move:
            box_check.target_pos = player_next
            return box_check

        result.moves_made = self._apply_position_moves(moving_positions, direction)
        result.can_move = True
        return result

    def _can_move_positions_atomic(
        self,
        positions: set[tuple[int, int]],
        direction: str,
        cols: int,
        rows: int,
        walls_data,
        poison_data,
        is_path_clear_func,
        forbidden_destinations: set[tuple[int, int]] | None = None,
    ) -> MoveResult:
        """Validate that every box position in positions can move one step atomically."""
        dx, dy = direction_delta(direction)
        blocked_targets = forbidden_destinations or set()
        result = MoveResult()

        for pos in positions:
            new_pos = (pos[0] + dx, pos[1] + dy)

            if not in_bounds(new_pos, cols, rows):
                result.out_of_bounds = True
                result.blocked_by_box = True
                return result

            if not _is_clear_for_box(is_path_clear_func, pos, new_pos, walls_data):
                result.blocked_by_wall = True
                result.blocked_by_box = True
                return result

            if not _is_clear_for_box(is_path_clear_func, pos, new_pos, poison_data):
                result.blocked_by_box = True
                return result

            if new_pos in blocked_targets:
                result.blocked_by_box = True
                return result

            target_obj = self.get_at(new_pos)
            if target_obj and new_pos not in positions:
                result.blocked_by_box = True
                return result

        result.can_move = True
        return result

    def _apply_position_moves(
        self,
        positions: set[tuple[int, int]],
        direction: str,
    ) -> list[tuple[tuple[int, int], tuple[int, int]]]:
        """Atomically move all objects in positions one step along direction."""
        dx, dy = direction_delta(direction)
        moves = []
        moved_objects = {}

        for pos in positions:
            moved_obj = self.objects.pop(pos)
            new_pos = (pos[0] + dx, pos[1] + dy)
            moved_obj.pos = new_pos
            moved_objects[new_pos] = moved_obj
            moves.append((pos, new_pos))

        self.objects.update(moved_objects)
        return moves

    def get_unit_positions(self, pos: tuple[int, int]) -> set[tuple[int, int]]:
        """Return all positions belonging to the rigid unit at pos (group or single box)."""
        obj = self.get_at(pos)
        if obj is None:
            return set()
        if obj.group_id is not None:
            return self.get_group_positions(obj.group_id)
        return {pos}

    def _collect_push_wave(
        self,
        start_pos: tuple[int, int],
        direction: str,
        cols: int,
        rows: int,
        walls_data,
        poison_data,
        is_path_clear_func,
    ) -> MoveResult:
        """Resolve pushing any combination of standalone boxes and connected groups."""
        dx, dy = direction_delta(direction)
        push_side = opposite_side(direction)

        initial_unit = self.get_unit_positions(start_pos)
        if not initial_unit:
            return MoveResult(target_pos=start_pos, blocked_by_box=True)

        visited: set[tuple[int, int]] = set(initial_unit)
        queue: deque[tuple[int, int]] = deque(initial_unit)

        while queue:
            pos = queue.popleft()
            obj = self.get_at(pos)
            if obj is None:
                continue

            next_pos = (pos[0] + dx, pos[1] + dy)

            if not in_bounds(next_pos, cols, rows):
                return MoveResult(out_of_bounds=True, blocked_by_box=True, target_pos=start_pos)

            if not _is_clear_for_box(is_path_clear_func, pos, next_pos, walls_data):
                return MoveResult(blocked_by_wall=True, blocked_by_box=True, target_pos=start_pos)

            if not _is_clear_for_box(is_path_clear_func, pos, next_pos, poison_data):
                return MoveResult(blocked_by_box=True, target_pos=start_pos)

            next_obj = self.get_at(next_pos)
            if next_obj is not None:
                same_group = obj.group_id is not None and next_obj.group_id == obj.group_id
                if not same_group:
                    if not obj.can_push:
                        return MoveResult(blocked_by_box=True, target_pos=start_pos)
                    if not next_obj.can_be_pushed_by:
                        return MoveResult(blocked_by_box=True, target_pos=start_pos)
                    if push_side in next_obj.blocked:
                        return MoveResult(blocked_by_box=True, target_pos=start_pos)

                    if next_pos not in visited:
                        for unit_pos in self.get_unit_positions(next_pos):
                            if unit_pos not in visited:
                                visited.add(unit_pos)
                                queue.append(unit_pos)

        moves = self._apply_position_moves(visited, direction)
        return MoveResult(can_move=True, moves_made=moves, target_pos=start_pos)

    def get_all_positions(self) -> list[tuple[int, int]]:
        """Return a list of all occupied box coordinates."""
        return list(self.objects.keys())

    def is_empty(self) -> bool:
        """Return True when no movable objects exist."""
        return len(self.objects) == 0

    def get_groups(self) -> dict[int, list[tuple[int, int]]]:
        """Return a mapping of group_id to current box positions."""
        groups: dict[int, list[tuple[int, int]]] = {}
        for pos, obj in self.objects.items():
            if obj.group_id is not None:
                groups.setdefault(obj.group_id, []).append(pos)
        return groups


def parse_movable_data(movable_list: list) -> MovableManager:
    """Build a MovableManager from level JSON 'movable' entries."""
    manager = MovableManager()
    if not movable_list:
        return manager

    group_counter = 0

    for item in movable_list:
        if not isinstance(item, dict):
            continue

        blocked_raw = item.get("blocked_push_from", item.get("blocked", []))
        blocked = parse_sides(blocked_raw, default_all=False) if blocked_raw else []
        can_push = parse_bool(item.get("can_push_others", item.get("can_push", True)), default=True)
        can_be_pushed_by = parse_bool(
            item.get("can_be_pushed_by_box", item.get("can_be_pushed_by", True)),
            default=True,
        )
        can_grapple = parse_bool(item.get("can_grapple", True), default=True)
        connected = parse_bool(item.get("connected", False), default=False)

        group_id = None
        if connected:
            group_counter += 1
            group_id = group_counter

        for cell in extract_target_cells(item):
            manager.add_object(cell, blocked, can_push, can_be_pushed_by, group_id, can_grapple)

    return manager
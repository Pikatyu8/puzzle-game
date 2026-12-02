"""Pure game logic for movable objects (boxes and connected groups)."""

from dataclasses import dataclass, field

from .barriers import is_path_clear
from .geometry import (
    direction_delta,
    extract_target_cells,
    in_bounds,
    move_char_to_direction,
    opposite_side,
    parse_sides,
)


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
    ):
        """
        Args:
            pos: Grid position (x, y).
            blocked: Sides from which the box cannot be pushed ('up', 'down', 'left', 'right').
            can_push: Whether this box can push other boxes ahead of it.
            can_be_pushed_by: Whether another box can push this box.
            group_id: Connected group identifier, or None if standalone.
        """
        self.pos = tuple(pos)
        self.blocked = set(blocked) if blocked else set()
        self.can_push = can_push
        self.can_be_pushed_by = can_be_pushed_by
        self.group_id = group_id

    def copy(self) -> "MovableObject":
        """Create an independent copy of this movable object."""
        return MovableObject(
            self.pos,
            self.blocked.copy(),
            self.can_push,
            self.can_be_pushed_by,
            self.group_id,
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
    ) -> None:
        """Register an object at the given position."""
        pos = tuple(pos)
        obj = MovableObject(pos, blocked, can_push, can_be_pushed_by, group_id)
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

        if obj.group_id is not None:
            return self._try_push_group(
                obj.group_id,
                target_pos,
                direction,
                grid_cols,
                grid_rows,
                walls_data,
                poison_data,
                clear_check,
            )

        chain = self._collect_push_chain(
            target_pos,
            direction,
            grid_cols,
            grid_rows,
            walls_data,
            poison_data,
            clear_check,
        )

        if chain is None:
            result.blocked_by_box = True
            return result

        moves = []
        for old_pos in reversed(chain):
            moved_obj = self.objects.pop(old_pos)
            new_pos = (old_pos[0] + dx, old_pos[1] + dy)
            moved_obj.pos = new_pos
            self.objects[new_pos] = moved_obj
            moves.append((old_pos, new_pos))

        result.can_move = True
        result.moves_made = moves
        return result

    def _try_push_group(
        self,
        group_id: int,
        touched_pos: tuple[int, int],
        direction: str,
        cols: int,
        rows: int,
        walls_data,
        poison_data,
        is_path_clear_func,
    ) -> MoveResult:
        """Attempt to move an entire connected group atomically."""
        result = MoveResult(target_pos=touched_pos)
        dx, dy = direction_delta(direction)
        group_positions = self.get_group_positions(group_id)

        for pos in group_positions:
            new_pos = (pos[0] + dx, pos[1] + dy)

            if not in_bounds(new_pos, cols, rows):
                result.out_of_bounds = True
                result.blocked_by_box = True
                return result

            if not is_path_clear_func(pos, new_pos, walls_data):
                result.blocked_by_wall = True
                result.blocked_by_box = True
                return result

            if not is_path_clear_func(pos, new_pos, poison_data):
                result.blocked_by_box = True
                return result

            target_obj = self.get_at(new_pos)
            if target_obj and new_pos not in group_positions:
                result.blocked_by_box = True
                return result

        moves = []
        moved_objects = {}
        for pos in group_positions:
            moved_obj = self.objects.pop(pos)
            new_pos = (pos[0] + dx, pos[1] + dy)
            moved_obj.pos = new_pos
            moved_objects[new_pos] = moved_obj
            moves.append((pos, new_pos))

        self.objects.update(moved_objects)
        result.can_move = True
        result.moves_made = moves
        return result

    def _collect_push_chain(
        self,
        start_pos: tuple[int, int],
        direction: str,
        cols: int,
        rows: int,
        walls_data,
        poison_data,
        is_path_clear_func,
    ) -> list[tuple[int, int]] | None:
        """Collect a line of standalone boxes to push; groups cannot be chained."""
        dx, dy = direction_delta(direction)
        chain = []
        current_pos = start_pos
        push_side = opposite_side(direction)

        while True:
            obj = self.get_at(current_pos)
            if not obj:
                break

            if obj.group_id is not None and current_pos != start_pos:
                return None

            chain.append(current_pos)
            next_pos = (current_pos[0] + dx, current_pos[1] + dy)

            if not in_bounds(next_pos, cols, rows):
                return None

            if not is_path_clear_func(current_pos, next_pos, walls_data):
                return None

            if not is_path_clear_func(current_pos, next_pos, poison_data):
                return None

            next_obj = self.get_at(next_pos)
            if next_obj:
                if next_obj.group_id is not None:
                    return None
                if not obj.can_push:
                    return None
                if not next_obj.can_be_pushed_by:
                    return None
                if push_side in next_obj.blocked:
                    return None

            current_pos = next_pos

        return chain if chain else None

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
        connected = parse_bool(item.get("connected", False), default=False)

        group_id = None
        if connected:
            group_counter += 1
            group_id = group_counter

        for cell in extract_target_cells(item):
            manager.add_object(cell, blocked, can_push, can_be_pushed_by, group_id)

    return manager
"""Victory condition evaluation, step expressions, sequence checks, and UI requirement extraction."""

from .geometry import MOVE_ARROWS, normalize_moves, resolve_cell_selector
from .level_schema import OP_SYMBOLS, OPERATORS, SEQUENCE_MODE_SYMBOLS


def is_prime(n: int) -> bool:
    """Return True if n is a prime integer."""
    if n < 2:
        return False
    if n == 2:
        return True
    if n % 2 == 0:
        return False
    for i in range(3, int(n ** 0.5) + 1, 2):
        if n % i == 0:
            return False
    return True


def eval_step_expr(expr: str, step: int) -> bool:
    """Evaluate a step filter expression (e.g., 'even', 'odd', 'prime', 'div:3', 'range:2:5')."""
    expr = expr.strip()
    if "|" in expr:
        return any(eval_step_expr(part.strip(), step) for part in expr.split("|"))
    if "&" in expr:
        return all(eval_step_expr(part.strip(), step) for part in expr.split("&"))
    if expr.startswith("!"):
        return not eval_step_expr(expr[1:], step)

    try:
        if expr == "even":
            return step % 2 == 0
        if expr == "odd":
            return step % 2 == 1
        if expr == "prime":
            return is_prime(step)
        if expr.startswith("div:"):
            return step % int(expr.split(":")[1]) == 0
        if expr.startswith("mod:"):
            parts = expr.split(":")
            return step % int(parts[1]) == int(parts[2])
        if expr.startswith("range:"):
            parts = expr.split(":")
            return int(parts[1]) <= step <= int(parts[2])
        if expr.startswith("gt:"):
            return step > int(expr.split(":")[1])
        if expr.startswith("lt:"):
            return step < int(expr.split(":")[1])
        if expr.startswith("gte:"):
            return step >= int(expr.split(":")[1])
        if expr.startswith("lte:"):
            return step <= int(expr.split(":")[1])
    except (ValueError, IndexError, ZeroDivisionError):
        return False
    return False


def _parse_step_range(raw_range) -> tuple[int, int] | None:
    """Parse step_range from [start, end] or {'from': start, 'to': end}."""
    if isinstance(raw_range, (list, tuple)) and len(raw_range) == 2:
        if raw_range[0] is not None and raw_range[1] is not None:
            return (int(raw_range[0]), int(raw_range[1]))
    elif isinstance(raw_range, dict):
        s, e = raw_range.get("from"), raw_range.get("to")
        if s is not None and e is not None:
            return (int(s), int(e))
    return None


def parse_steps(condition: dict, max_steps: int = 500) -> set[int]:
    """Expand step specifications inside an 'at_steps' condition into a set of step indices."""
    result: set[int] = set()
    if condition.get("step_expr"):
        expr = condition["step_expr"]
        for step in range(max_steps):
            if eval_step_expr(expr, step):
                result.add(step)
        return result
    if condition.get("step") is not None:
        result.add(int(condition["step"]))
    if condition.get("steps"):
        result.update(int(s) for s in condition["steps"] if s is not None)
    if condition.get("step_range") is not None:
        parsed_range = _parse_step_range(condition["step_range"])
        if parsed_range:
            start, end = parsed_range
            result.update(range(start, end + 1))
    return result


def format_steps(condition: dict) -> str:
    """Format step requirements into a compact display label."""
    if condition.get("step_expr"):
        expr = condition["step_expr"]
        for old, new in (("even", "2n"), ("odd", "2n+1"), ("prime", "P")):
            expr = expr.replace(old, new)
        return expr.replace("div:", "÷").replace("range:", "")

    parts = []
    if condition.get("step") is not None:
        parts.append(str(condition["step"]))
    if condition.get("steps"):
        steps = [s for s in condition["steps"] if s is not None]
        if steps:
            parts.append(",".join(map(str, steps)) if len(steps) <= 3 else f"{min(steps)}..{max(steps)}")
    if condition.get("step_range") is not None:
        parsed_range = _parse_step_range(condition["step_range"])
        if parsed_range:
            parts.append(f"{parsed_range[0]}-{parsed_range[1]}")
    return ",".join(parts) if parts else "?"


def count_sequence_occurrences(history: list[str], seq: list[str], overlapping: bool = False) -> int:
    """Count occurrences of a move sequence inside player move history."""
    if not seq or len(seq) > len(history):
        return 0

    count = 0
    i = 0
    while i <= len(history) - len(seq):
        if history[i : i + len(seq)] == seq:
            count += 1
            i += 1 if overlapping else len(seq)
        else:
            i += 1
    return count


def check_sequence_condition(cond: dict, player_history: list[str]) -> bool:
    """Evaluate a 'sequence' condition against the player's move history."""
    mode = cond.get("mode", "contains") or "contains"
    overlapping = bool(cond.get("overlapping", False))
    count_target = cond.get("count")
    if count_target is None:
        count_target = 1
    operator = cond.get("operator") or ">="
    min_count = cond.get("min", None)
    max_count = cond.get("max", None)

    def check_single_sequence(seq_spec) -> bool:
        seq = normalize_moves(seq_spec)
        if not seq:
            return True

        actual_count = count_sequence_occurrences(player_history, seq, overlapping)

        if mode == "exact":
            return player_history == seq
        if mode == "starts_with":
            return len(player_history) >= len(seq) and player_history[: len(seq)] == seq
        if mode == "ends_with":
            return len(player_history) >= len(seq) and player_history[-len(seq) :] == seq
        if mode == "not_contains":
            if max_count is not None:
                return actual_count <= max_count
            return actual_count == 0

        if min_count is not None and max_count is not None:
            return min_count <= actual_count <= max_count
        if min_count is not None:
            return actual_count >= min_count
        if max_count is not None:
            return actual_count <= max_count

        op_func = OPERATORS.get(operator, OPERATORS[">="])
        return op_func(actual_count, count_target)

    if cond.get("any"):
        return any(check_single_sequence(s) for s in cond["any"])
    if cond.get("all"):
        return all(check_single_sequence(s) for s in cond["all"])
    return check_single_sequence(cond.get("moves", ""))


def format_sequence_requirement(cond: dict) -> str:
    """Format a sequence condition into a compact side-panel string."""
    mode = cond.get("mode", "contains") or "contains"
    count = cond.get("count")
    if count is None:
        count = 1
    operator = cond.get("operator") or ">="
    min_c = cond.get("min", None)
    max_c = cond.get("max", None)

    symbol = SEQUENCE_MODE_SYMBOLS.get(mode, "")

    def format_moves(moves_spec) -> str:
        return "".join(MOVE_ARROWS.get(m, m) for m in normalize_moves(moves_spec))

    def format_count_suffix() -> str:
        if mode in ("exact", "starts_with", "ends_with", "not_contains"):
            return ""
        if min_c is not None and max_c is not None:
            return f" ×{min_c}-{max_c}"
        if min_c is not None:
            return f" ×≥{min_c}"
        if max_c is not None:
            return f" ×≤{max_c}"
        if count != 1 or operator != ">=":
            op_sym = OP_SYMBOLS.get(operator, operator)
            return f" ×{op_sym}{count}"
        return ""

    suffix = format_count_suffix()

    if cond.get("any"):
        seqs = [format_moves(s) for s in cond["any"]]
        return f"{symbol}({'/'.join(seqs)}){suffix}"
    if cond.get("all"):
        seqs = [format_moves(s) for s in cond["all"]]
        return f"{symbol}[{'&'.join(seqs)}]{suffix}"
    seq = format_moves(cond.get("moves", ""))
    return f"{symbol}{seq}{suffix}"


def _resolve_condition_cells(cond: dict, cols: int, rows: int) -> list[tuple[int, int]]:
    """Resolve target cells from a condition supporting both new dict and legacy forms."""
    return resolve_cell_selector(cond.get("cells"), cols, rows)


def _resolve_no_revisit_exceptions(cond: dict, cols: int, rows: int) -> list[tuple[int, int]]:
    """Resolve cells allowed to be revisited ('except_cells' or legacy 'except')."""
    spec = cond.get("except_cells") if "except_cells" in cond else cond.get("except")
    return resolve_cell_selector(spec, cols, rows)


def check_condition(
    cond: dict,
    path: list[tuple[int, int]],
    player_pos: list[int] | tuple[int, int],
    cols: int,
    rows: int,
    player_history: list[str] | None = None,
) -> bool:
    """Evaluate a single victory condition."""
    check = cond.get("check", "")
    cells = _resolve_condition_cells(cond, cols, rows)
    match = cond.get("match") or "all"

    if check == "group":
        logic = (cond.get("logic") or "AND").upper()
        items = cond.get("items", [])
        results = [
            check_condition(item, path, player_pos, cols, rows, player_history)
            for item in items
        ]
        if logic == "AND":
            return all(results)
        if logic == "OR":
            return any(results)
        if logic == "NOT":
            return not results[0] if results else True
        if logic == "XOR":
            return sum(results) == 1
        return False

    if check == "sequence":
        if player_history is None:
            return False
        return check_sequence_condition(cond, player_history)

    if check == "visit":
        visit_counts: dict[tuple[int, int], int] = {}
        for pos in path:
            visit_counts[pos] = visit_counts.get(pos, 0) + 1

        raw_min = cond.get("min")
        raw_max = cond.get("max")
        if raw_min is not None or raw_max is not None:
            min_c = int(raw_min) if raw_min is not None else 0
            max_c = int(raw_max) if raw_max is not None else 999999
            if match == "any":
                return any(min_c <= visit_counts.get(c, 0) <= max_c for c in cells)
            return all(min_c <= visit_counts.get(c, 0) <= max_c for c in cells)

        count = cond.get("count")
        if count is None:
            count = 1
        default_op = "==" if count == 0 else ">="
        op_key = cond.get("operator") or default_op
        op_func = OPERATORS.get(op_key, OPERATORS[default_op])

        if match == "any":
            return any(op_func(visit_counts.get(c, 0), count) for c in cells)
        return all(op_func(visit_counts.get(c, 0), count) for c in cells)

    if check == "at_steps":
        mode = cond.get("rule") or cond.get("mode") or "require"
        cells_set = set(cells)
        if cond.get("step_expr"):
            expr = cond["step_expr"]
            if mode == "avoid":
                for i, pos in enumerate(path):
                    if pos in cells_set and eval_step_expr(expr, i):
                        return False
                return True

            cell_valid = {c: False for c in cells}
            for i, pos in enumerate(path):
                if pos in cells_set and eval_step_expr(expr, i):
                    cell_valid[pos] = True
            if match == "any":
                return any(cell_valid.values())
            return all(cell_valid.get(c, False) for c in cells)

        target_steps = parse_steps(cond)
        cell_steps: dict[tuple[int, int], set[int]] = {}
        for i, pos in enumerate(path):
            cell_steps.setdefault(pos, set()).add(i)

        if mode == "avoid":
            for i, pos in enumerate(path):
                if pos in cells_set and i in target_steps:
                    return False
            return True

        if match == "any":
            return any(c in cell_steps and target_steps.issubset(cell_steps[c]) for c in cells)
        return all(c in cell_steps and target_steps.issubset(cell_steps[c]) for c in cells)

    if check == "end_at":
        return tuple(player_pos) in cells

    if check == "order":
        first_visits: dict[tuple[int, int], int] = {}
        for i, pos in enumerate(path):
            if pos not in first_visits:
                first_visits[pos] = i
        prev = -1
        for c in cells:
            if c not in first_visits or first_visits[c] <= prev:
                return False
            prev = first_visits[c]
        return True

    if check == "consecutive":
        count = cond.get("count")
        if count is None:
            count = 2

        def max_consecutive(cell: tuple[int, int]) -> int:
            max_c = current = 0
            for pos in path:
                if pos == cell:
                    current += 1
                    max_c = max(max_c, current)
                else:
                    current = 0
            return max_c

        if match == "any":
            return any(max_consecutive(c) >= count for c in cells)
        return all(max_consecutive(c) >= count for c in cells)

    if check == "no_revisit":
        exceptions = set(_resolve_no_revisit_exceptions(cond, cols, rows))
        visit_counts: dict[tuple[int, int], int] = {}
        for pos in path:
            visit_counts[pos] = visit_counts.get(pos, 0) + 1
        for pos, cnt in visit_counts.items():
            if cnt > 1 and pos not in exceptions:
                return False
        return True

    if check == "total_steps":
        count = cond.get("count")
        if count is None:
            count = 0
        op_key = cond.get("operator") or "=="
        op_func = OPERATORS.get(op_key, OPERATORS["=="])
        return op_func(len(path) - 1, count)

    return False


def check_all_conditions(
    conditions: list[dict],
    path: list[tuple[int, int]],
    player_pos: list[int] | tuple[int, int],
    cols: int,
    rows: int,
    player_history: list[str] | None = None,
) -> bool:
    """Return True if all conditions in the level are satisfied."""
    return all(
        check_condition(cond, path, player_pos, cols, rows, player_history)
        for cond in conditions
    )


def get_condition_cells(level_data: dict, cols: int, rows: int) -> list[tuple[int, int]]:
    """Collect all grid cells referenced by level conditions for highlight rendering."""
    cells: set[tuple[int, int]] = set()

    def extract(cond: dict) -> None:
        if "cells" in cond:
            cells.update(_resolve_condition_cells(cond, cols, rows))
        if cond.get("check") == "group":
            for item in cond.get("items", []):
                extract(item)

    for cond in level_data.get("conditions", []):
        extract(cond)
    return list(cells)


def get_condition_requirements(level_data: dict, cols: int, rows: int) -> tuple[dict, list]:
    """Extract cell-level and global requirement overlays for the UI."""
    requirements: dict[tuple[int, int], list[dict]] = {}
    global_reqs: list[dict] = []

    def add_req(cell: tuple[int, int], text: str, req_type: str = "normal") -> None:
        cell_pos: tuple[int, int] = (int(cell[0]), int(cell[1]))
        requirements.setdefault(cell_pos, []).append({"text": str(text), "type": req_type})

    def add_global(text: str, req_type: str = "global") -> None:
        global_reqs.append({"text": str(text), "type": req_type})

    def process(cond: dict) -> None:
        check = cond.get("check", "")
        cells = _resolve_condition_cells(cond, cols, rows)

        if check == "group":
            for item in cond.get("items", []):
                process(item)
            return

        if check == "sequence":
            text = format_sequence_requirement(cond)
            add_global(f"Moves: {text}", "sequence")
            return

        if check == "visit":
            raw_min = cond.get("min")
            raw_max = cond.get("max")
            if raw_min is not None or raw_max is not None:
                min_c = int(raw_min) if raw_min is not None else 0
                max_c = int(raw_max) if raw_max is not None else 999999
                if max_c >= 999999:
                    text = f"≥{min_c}"
                elif min_c <= 0:
                    text = f"≤{max_c}"
                else:
                    text = f"{min_c}-{max_c}"
                for c in cells:
                    add_req(c, f"×{text}", "count")
            else:
                count = cond.get("count")
                if count is None:
                    count = 1
                op = cond.get("operator") or ("==" if count == 0 else ">=")
                if count == 0:
                    for c in cells:
                        add_req(c, "✕", "avoid")
                elif count == 1 and op in (">=", "==", "="):
                    for c in cells:
                        add_req(c, "•", "visit")
                else:
                    for c in cells:
                        add_req(c, f"×{OP_SYMBOLS.get(op, op)}{count}", "count")

        elif check == "at_steps":
            step_text = format_steps(cond)
            mode = cond.get("rule") or cond.get("mode") or "require"
            for c in cells:
                add_req(
                    c,
                    f"⊘{step_text}" if mode == "avoid" else f"✓{step_text}",
                    "avoid_step" if mode == "avoid" else "require_step",
                )

        elif check == "end_at":
            for c in cells:
                add_req(c, "◎", "end")

        elif check == "order":
            for i, c in enumerate(cells):
                add_req(c, str(i + 1), "order")

        elif check == "consecutive":
            cnt = cond.get("count")
            if cnt is None:
                cnt = 2
            for c in cells:
                add_req(c, f"⟳{cnt}", "consecutive")

        elif check == "no_revisit":
            exceptions = _resolve_no_revisit_exceptions(cond, cols, rows)
            for c in exceptions:
                add_req(c, "∞", "special")
            suffix = f" (except {len(exceptions)})" if exceptions else ""
            add_global(f"No revisits{suffix}", "global")

        elif check == "total_steps":
            op_sym = OP_SYMBOLS.get(cond.get("operator") or "==", "=")
            cnt = cond.get("count")
            add_global(f"Steps: {op_sym}{cnt if cnt is not None else 0}", "steps")

    for cond in level_data.get("conditions", []):
        process(cond)

    return requirements, global_reqs
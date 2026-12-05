"""Pygame rendering utilities, font caching, layout calculation, and draw routines."""

from dataclasses import dataclass

import pygame

from .config import (
    COLOR_AVOID_STEP,
    COLOR_CONDITION_HINT,
    COLOR_DEV_COORDS,
    COLOR_EDITOR_BG,
    COLOR_EDITOR_HINT,
    COLOR_EDITOR_MODE,
    COLOR_GLOBAL_DEFAULT,
    COLOR_GLOBAL_REQ,
    COLOR_GLOBAL_SEQ,
    COLOR_REQUIRE_STEP,
    COLOR_REQUIREMENT,
    COLOR_REQUIREMENT_AVOID,
    COLOR_REQUIREMENT_CONSECUTIVE,
    COLOR_REQUIREMENT_DEFAULT,
    COLOR_REQUIREMENT_END,
    COLOR_REQUIREMENT_VISIT,
    GRID_PADDING_RATIO,
    SCREEN_FILL_RATIO,
    SIDE_PANEL_WIDTH,
)
from .geometry import DOWN, LEFT, RIGHT, UP, are_neighbors
from .level_styles import (
    DEFAULT_PALETTE,
    LevelStyle,
    StylePalette,
    StyleRenderPlan,
    StyledBarrierEdge,
    build_style_render_plan,
)

_font_cache: dict[tuple[int, bool], pygame.font.Font] = {}


@dataclass(frozen=True)
class GridLayout:
    """Computed pixel geometry for the active level window and grid."""

    grid_cols: int
    grid_rows: int
    cell_size: int
    grid_w: int
    grid_h: int
    offset_x: int
    offset_y: int
    window_w: int
    window_h: int


def ensure_font_init() -> None:
    """Ensure pygame.font is initialized (supports offscreen rendering without display)."""
    if not pygame.font.get_init():
        pygame.font.init()


def compute_grid_layout(cols: int, rows: int, screen_w: int, screen_h: int) -> GridLayout:
    """Calculate responsive cell size and window dimensions for a given grid."""
    cols = max(1, cols)
    rows = max(1, rows)
    available_w = (screen_w * SCREEN_FILL_RATIO) - SIDE_PANEL_WIDTH
    max_h = screen_h * SCREEN_FILL_RATIO
    cell_size = max(1, int(min(available_w // cols, max_h // rows)))
    grid_w = cell_size * cols
    grid_h = cell_size * rows
    offset_x = int(grid_w * GRID_PADDING_RATIO)
    offset_y = int(grid_h * GRID_PADDING_RATIO)
    window_w = grid_w + offset_x * 2 + SIDE_PANEL_WIDTH
    window_h = grid_h + offset_y * 2
    return GridLayout(
        grid_cols=cols,
        grid_rows=rows,
        cell_size=cell_size,
        grid_w=grid_w,
        grid_h=grid_h,
        offset_x=offset_x,
        offset_y=offset_y,
        window_w=window_w,
        window_h=window_h,
    )


def compute_preview_layout(
    cols: int,
    rows: int,
    container_w: int,
    container_h: int,
    panel_width: int = 0,
) -> GridLayout:
    """Calculate a centered GridLayout fitted inside a fixed-size preview viewport."""
    cols = max(1, cols)
    rows = max(1, rows)
    avail_w = max(40, container_w - panel_width)
    avail_h = max(40, container_h)
    pad_x = max(8, int(avail_w * GRID_PADDING_RATIO))
    pad_y = max(8, int(avail_h * GRID_PADDING_RATIO))
    cell_size = max(4, min((avail_w - 2 * pad_x) // cols, (avail_h - 2 * pad_y) // rows))
    grid_w = cell_size * cols
    grid_h = cell_size * rows
    offset_x = max(0, (avail_w - grid_w) // 2)
    offset_y = max(0, (avail_h - grid_h) // 2)
    return GridLayout(
        grid_cols=cols,
        grid_rows=rows,
        cell_size=cell_size,
        grid_w=grid_w,
        grid_h=grid_h,
        offset_x=offset_x,
        offset_y=offset_y,
        window_w=container_w,
        window_h=container_h,
    )


def dim_color(color: tuple[int, ...], factor: float = 0.4) -> tuple[int, int, int]:
    """Scale an RGB color's brightness while preserving hue."""
    r, g, b = color[:3]
    return (
        max(0, int(r * factor)),
        max(0, int(g * factor)),
        max(0, int(b * factor)),
    )


def get_font(size: int, bold: bool = False) -> pygame.font.Font:
    """Return a cached Pygame font matching size and boldness."""
    ensure_font_init()
    key = (size, bold)
    if key not in _font_cache:
        font_names = ["Arial", "Segoe UI", "Tahoma", "DejaVu Sans", "Liberation Sans"]
        font = None
        for name in font_names:
            try:
                candidate = pygame.font.SysFont(name, size, bold=bold)
                if candidate.get_height() > 0:
                    font = candidate
                    break
            except Exception:
                continue
        if font is None:
            font = pygame.font.Font(None, size)
        _font_cache[key] = font
    return _font_cache[key]


def wrap_text(text: str, font: pygame.font.Font, max_width: int) -> list[str]:
    """Wrap text into lines that fit within max_width pixels."""
    if font.size(text)[0] <= max_width:
        return [text]

    words = text.split(" ")
    lines: list[str] = []
    current_line = ""

    for word in words:
        test_line = f"{current_line} {word}".strip() if current_line else word
        if font.size(test_line)[0] <= max_width:
            current_line = test_line
        else:
            if current_line:
                lines.append(current_line)
            if font.size(word)[0] <= max_width:
                current_line = word
            else:
                current_line = ""
                for char in word:
                    test = current_line + char
                    if font.size(test)[0] <= max_width:
                        current_line = test
                    else:
                        if current_line:
                            lines.append(current_line)
                        current_line = char

    if current_line:
        lines.append(current_line)
    return lines if lines else [text]


def draw_condition_hints(
    surface: pygame.Surface,
    condition_cells: list,
    cell_size: int,
    color: tuple[int, int, int] = COLOR_CONDITION_HINT,
) -> None:
    """Highlight cells referenced by level conditions."""
    for cell in condition_cells:
        pygame.draw.rect(
            surface,
            color,
            (cell[0] * cell_size, cell[1] * cell_size, cell_size, cell_size),
        )


def draw_cell_fills(
    surface: pygame.Surface,
    cell_fills: list[tuple[tuple[int, int], tuple[int, int, int]]],
    cell_size: int,
) -> None:
    """Fill grid cells matched by custom style rules."""
    for pos, fill_color in cell_fills:
        pygame.draw.rect(
            surface,
            fill_color,
            (pos[0] * cell_size, pos[1] * cell_size, cell_size, cell_size),
        )


def draw_target_cell(
    surface: pygame.Surface,
    target_pos: tuple[int, int] | None,
    cell_size: int,
    palette: StylePalette = DEFAULT_PALETTE,
) -> None:
    """Draw the sequence level target destination square."""
    if not target_pos:
        return
    pygame.draw.rect(
        surface,
        palette.target,
        (target_pos[0] * cell_size, target_pos[1] * cell_size, cell_size, cell_size),
    )


def draw_grid(
    surface: pygame.Surface,
    width: int,
    height: int,
    cell_size: int,
    palette: StylePalette = DEFAULT_PALETTE,
) -> None:
    """Draw the background grid lines."""
    for x in range(0, width + 1, cell_size):
        pygame.draw.line(surface, palette.grid, (x, 0), (x, height))
    for y in range(0, height + 1, cell_size):
        pygame.draw.line(surface, palette.grid, (0, y), (width, y))


def _draw_barrier_triangle(
    surface: pygame.Surface,
    start: tuple[int, int],
    end: tuple[int, int],
    side: str,
    direction_mode: str,
    color: tuple[int, int, int],
    along_offset: float = 0.0,
) -> None:
    """Draw a directional passability triangle on a cell edge."""
    mid_x = (start[0] + end[0]) / 2
    mid_y = (start[1] + end[1]) / 2
    if side in (UP, DOWN):
        mid_x += along_offset
    elif side in (LEFT, RIGHT):
        mid_y += along_offset

    offset = 6
    if side == UP:
        dy = -offset if direction_mode == "outer" else offset
        pts = [(mid_x, mid_y + dy), (mid_x - 4, mid_y), (mid_x + 4, mid_y)]
    elif side == DOWN:
        dy = offset if direction_mode == "outer" else -offset
        pts = [(mid_x, mid_y + dy), (mid_x - 4, mid_y), (mid_x + 4, mid_y)]
    elif side == LEFT:
        dx = -offset if direction_mode == "outer" else offset
        pts = [(mid_x + dx, mid_y), (mid_x, mid_y - 4), (mid_x, mid_y + 4)]
    elif side == RIGHT:
        dx = offset if direction_mode == "outer" else -offset
        pts = [(mid_x + dx, mid_y), (mid_x, mid_y - 4), (mid_x, mid_y + 4)]
    else:
        return
    pygame.draw.polygon(surface, color, pts)


def _draw_single_barrier_edge(
    surface: pygame.Surface,
    b_pos: tuple[int, int],
    side: str,
    b_type: str,
    box_type: str,
    color: tuple[int, int, int],
    box_indicator_color: tuple[int, int, int],
    cell_size: int,
    along_shift: float,
) -> None:
    """Draw a single directional barrier edge and optional box-passability triangles."""
    px, py = b_pos
    x, y = px * cell_size, py * cell_size

    if side == UP:
        start, end = (x, y), (x + cell_size, y)
    elif side == DOWN:
        start, end = (x, y + cell_size), (x + cell_size, y + cell_size)
    elif side == LEFT:
        start, end = (x, y), (x, y + cell_size)
    elif side == RIGHT:
        start, end = (x + cell_size, y), (x + cell_size, y + cell_size)
    else:
        return

    pygame.draw.line(surface, color, start, end, 5 if b_type == "both" else 3)

    has_player_tri = b_type in ("inner", "outer")
    has_box_tri = box_type in ("inner", "outer", "none")

    player_offset = -along_shift if (has_player_tri and has_box_tri) else 0.0
    box_offset = along_shift if (has_player_tri and has_box_tri) else 0.0

    if has_player_tri:
        _draw_barrier_triangle(surface, start, end, side, b_type, color, along_offset=player_offset)

    if box_type in ("inner", "outer"):
        _draw_barrier_triangle(
            surface, start, end, side, box_type, box_indicator_color, along_offset=box_offset
        )
    elif box_type == "none":
        _draw_barrier_triangle(
            surface, start, end, side, "inner", box_indicator_color, along_offset=box_offset
        )
        _draw_barrier_triangle(
            surface, start, end, side, "outer", box_indicator_color, along_offset=box_offset
        )


def draw_barriers(
    surface: pygame.Surface,
    barriers_data,
    color: tuple[int, int, int],
    cell_size: int,
    box_indicator_color: tuple[int, int, int] = DEFAULT_PALETTE.movable,
) -> None:
    """Draw wall or poison directional barriers and optional box-passability indicators."""
    if not barriers_data:
        return

    along_shift = min(6.0, cell_size * 0.18)

    for barrier in barriers_data:
        b_pos = (int(barrier[0][0]), int(barrier[0][1]))
        side = barrier[1]
        b_type = barrier[2]
        box_type = barrier[3] if len(barrier) >= 4 else "both"
        _draw_single_barrier_edge(
            surface,
            b_pos,
            side,
            b_type,
            box_type,
            color,
            box_indicator_color,
            cell_size,
            along_shift,
        )


def draw_styled_barriers(
    surface: pygame.Surface,
    barrier_edges: list[StyledBarrierEdge],
    cell_size: int,
    palette: StylePalette = DEFAULT_PALETTE,
) -> None:
    """Draw priority-sorted barriers with per-edge color overrides."""
    if not barrier_edges:
        return

    along_shift = min(6.0, cell_size * 0.18)
    for edge in barrier_edges:
        _draw_single_barrier_edge(
            surface,
            edge.pos,
            edge.side,
            edge.barrier_type,
            edge.box_barrier_type,
            edge.color,
            palette.movable,
            cell_size,
            along_shift,
        )


def draw_step_numbers(
    surface: pygame.Surface,
    path_positions: list[tuple[int, int]],
    cell_size: int,
    palette: StylePalette = DEFAULT_PALETTE,
) -> None:
    """Render visited step numbers inside cells (up to 9 per cell)."""
    cell_data: dict[tuple[int, int], list[int]] = {}
    for step, pos in enumerate(path_positions):
        bucket = cell_data.setdefault(pos, [])
        if len(bucket) < 9:
            bucket.append(step)

    for pos, steps in cell_data.items():
        for i, val in enumerate(steps):
            font = (
                get_font(max(8, cell_size // 7))
                if val >= 100
                else get_font(max(10, cell_size // 5))
            )
            ts = font.render(str(val), True, palette.text)
            surface.blit(
                ts,
                (
                    pos[0] * cell_size + 2 + (i % 3) * (cell_size // 3),
                    pos[1] * cell_size + 2 + (i // 3) * (cell_size // 3),
                ),
            )


def draw_movable_objects(
    surface: pygame.Surface,
    manager,
    cell_size: int,
    dim: bool = False,
    palette: StylePalette = DEFAULT_PALETTE,
) -> None:
    """Render all movable boxes, group links, and directional push locks."""
    if manager is None or manager.is_empty():
        return

    factor = 0.4 if dim else 1.0
    c_movable = dim_color(palette.movable, factor)
    c_border = dim_color(palette.movable_border, factor)
    c_mark = dim_color(palette.blocked_mark, factor)
    c_link = dim_color(palette.group_link, factor)

    groups = manager.get_groups()
    for positions in groups.values():
        if len(positions) > 1:
            for i, pos1 in enumerate(positions):
                for pos2 in positions[i + 1 :]:
                    if are_neighbors(pos1, pos2):
                        x1 = pos1[0] * cell_size + cell_size // 2
                        y1 = pos1[1] * cell_size + cell_size // 2
                        x2 = pos2[0] * cell_size + cell_size // 2
                        y2 = pos2[1] * cell_size + cell_size // 2
                        pygame.draw.line(surface, c_link, (x1, y1), (x2, y2), 4)

    for pos in manager.get_all_positions():
        x, y = pos
        px = x * cell_size + cell_size // 2
        py = y * cell_size + cell_size // 2

        obj = manager.get_at(pos)
        size = int(cell_size * 0.7)
        half = size // 2

        rect = pygame.Rect(px - half, py - half, size, size)
        pygame.draw.rect(surface, c_movable, rect)

        thick_border = max(2, min(max(2, half - 1), max(6, size // 5)))
        border_width = thick_border if (obj and not obj.can_be_pushed_by) else 2
        pygame.draw.rect(surface, c_border, rect, border_width)

        if obj:
            if obj.group_id is not None:
                indicator_r = size // 6
                indicator_x = px + half - indicator_r - 2
                indicator_y = py - half + indicator_r + 2
                pygame.draw.circle(surface, c_link, (indicator_x, indicator_y), indicator_r)

            mark_len = size // 3
            mark_thick = 3

            if UP in obj.blocked:
                pygame.draw.rect(
                    surface, c_mark, (px - mark_len // 2, py - half - mark_thick, mark_len, mark_thick)
                )
            if DOWN in obj.blocked:
                pygame.draw.rect(
                    surface, c_mark, (px - mark_len // 2, py + half, mark_len, mark_thick)
                )
            if LEFT in obj.blocked:
                pygame.draw.rect(
                    surface, c_mark, (px - half - mark_thick, py - mark_len // 2, mark_thick, mark_len)
                )
            if RIGHT in obj.blocked:
                pygame.draw.rect(
                    surface, c_mark, (px + half, py - mark_len // 2, mark_thick, mark_len)
                )

            if not obj.can_push:
                cross_size = size // 4
                pygame.draw.line(
                    surface,
                    c_border,
                    (px - cross_size, py - cross_size),
                    (px + cross_size, py + cross_size),
                    2,
                )
                pygame.draw.line(
                    surface,
                    c_border,
                    (px + cross_size, py - cross_size),
                    (px - cross_size, py + cross_size),
                    2,
                )


def draw_player(
    surface: pygame.Surface,
    player_pos,
    cell_size: int,
    dim: bool = False,
    grabbing: bool = False,
    palette: StylePalette = DEFAULT_PALETTE,
) -> None:
    """Draw the player circle (with an orange outline when holding a box)."""
    px = player_pos[0] * cell_size + cell_size // 2
    py = player_pos[1] * cell_size + cell_size // 2
    radius = int(cell_size * 0.4)
    factor = 0.4 if dim else 1.0

    if grabbing:
        outer_color = dim_color(palette.movable, factor)
        inner_color = dim_color(palette.player, factor)
        inner_radius = max(1, int(radius * 0.8))
        pygame.draw.circle(surface, outer_color, (px, py), radius)
        pygame.draw.circle(surface, inner_color, (px, py), inner_radius)
    else:
        color = dim_color(palette.player, factor)
        pygame.draw.circle(surface, color, (px, py), radius)

    if dim:
        pygame.draw.circle(surface, palette.player_dim_border, (px, py), radius, 1)


def draw_start_pos(
    surface: pygame.Surface,
    start_pos,
    cell_size: int,
    dim: bool = False,
    palette: StylePalette = DEFAULT_PALETTE,
) -> None:
    """Draw a start position marker circle (half the radius of the player circle)."""
    if not start_pos:
        return
    px = start_pos[0] * cell_size + cell_size // 2
    py = start_pos[1] * cell_size + cell_size // 2
    radius = max(2, int(cell_size * 0.2))
    color = dim_color(palette.player, 0.4) if dim else palette.player
    pygame.draw.circle(surface, color, (px, py), radius)
    if dim:
        pygame.draw.circle(surface, palette.player_dim_border, (px, py), radius, 1)


def draw_requirements(surface: pygame.Surface, requirements: dict, cell_size: int) -> None:
    """Draw per-cell condition requirement icons and badges."""
    mini = max(6, cell_size // 3)
    font_size_base = max(8, int(mini * 0.65))

    colors = {
        "avoid": COLOR_REQUIREMENT_AVOID,
        "avoid_step": COLOR_AVOID_STEP,
        "require_step": COLOR_REQUIRE_STEP,
        "end": COLOR_REQUIREMENT_END,
        "visit": COLOR_REQUIREMENT_VISIT,
        "consecutive": COLOR_REQUIREMENT_CONSECUTIVE,
        "step": COLOR_REQUIREMENT,
        "order": COLOR_REQUIREMENT,
    }

    for pos, reqs in requirements.items():
        x, y = pos
        base_x, base_y = x * cell_size, y * cell_size

        for i, req in enumerate(reqs[:9]):
            text, req_type = req["text"], req["type"]
            col, row = i % 3, i // 3
            cx = base_x + col * mini + mini // 2
            cy = base_y + row * mini + mini // 2
            r = max(2, int(mini * 0.4))
            color = colors.get(req_type, COLOR_REQUIREMENT_DEFAULT)

            if req_type == "avoid":
                off = max(2, int(r * 0.8))
                pygame.draw.line(surface, color, (cx - off, cy - off), (cx + off, cy + off), 2)
                pygame.draw.line(surface, color, (cx + off, cy - off), (cx - off, cy + off), 2)
            elif req_type == "end":
                pygame.draw.circle(surface, color, (cx, cy), r, 1)
                pygame.draw.circle(surface, color, (cx, cy), max(1, r // 2))
            elif req_type == "visit":
                pygame.draw.circle(surface, color, (cx, cy), r)
            elif req_type == "consecutive":
                arc_rect = pygame.Rect(cx - r, cy - r, r * 2, r * 2)
                pygame.draw.arc(surface, color, arc_rect, 0.5, 5.8, 2)
                font = get_font(max(7, int(mini * 0.6)), bold=True)
                ts = font.render(text.replace("⟳", ""), True, color)
                surface.blit(ts, ts.get_rect(center=(cx, cy)))
            else:
                display_text = text
                for prefix in ("⊘", "✓", "①", "$"):
                    display_text = display_text.replace(prefix, "")

                if req_type == "avoid_step":
                    pygame.draw.circle(surface, color, (cx, cy), r, 1)
                    pygame.draw.line(surface, color, (cx - r + 2, cy + r - 2), (cx + r - 2, cy - r + 2), 2)
                elif req_type == "require_step":
                    pygame.draw.circle(surface, color, (cx, cy), r, 2)
                elif req_type == "order":
                    pygame.draw.circle(surface, color, (cx, cy), r, 1)

                current_font_size = max(7, int(mini * 0.45)) if len(display_text) > 2 else font_size_base
                font = get_font(current_font_size, bold=True)
                ts = font.render(display_text, True, color)
                surface.blit(ts, ts.get_rect(center=(cx, cy)))


def draw_highlight_cells(
    surface: pygame.Surface,
    highlight_cells: list[tuple[int, int]] | None,
    cell_size: int,
) -> None:
    """Overlay semi-transparent purple highlight on cells selected in the editor tree."""
    if not highlight_cells:
        return
    overlay = pygame.Surface((cell_size, cell_size), pygame.SRCALPHA)
    overlay.fill((180, 70, 255, 95))
    for cx, cy in highlight_cells:
        surface.blit(overlay, (cx * cell_size, cy * cell_size))


def draw_dev_coords(surface: pygame.Surface, cols: int, rows: int, cell_size: int) -> None:
    """Draw developer coordinate labels in the bottom-right corner of each cell."""
    font = get_font(max(12, cell_size // 3), bold=True)
    for gy in range(rows):
        for gx in range(cols):
            ts = font.render(f"{gx},{gy}", True, COLOR_DEV_COORDS)
            surface.blit(
                ts,
                (
                    (gx + 1) * cell_size - ts.get_width() - 3,
                    (gy + 1) * cell_size - ts.get_height() - 3,
                ),
            )


def draw_global_requirements(
    surface: pygame.Surface,
    global_reqs: list[dict],
    font: pygame.font.Font,
    panel_x_start: int,
    panel_width: int = SIDE_PANEL_WIDTH,
    palette: StylePalette = DEFAULT_PALETTE,
) -> None:
    """Draw global level constraints in the right side panel."""
    y = 10
    max_width = max(40, panel_width - 30)
    line_spacing = 4
    block_spacing = 12

    for req in global_reqs:
        req_type = req.get("type", "global")
        text = req["text"]

        if req_type == "steps":
            color = COLOR_GLOBAL_REQ
        elif req_type == "sequence":
            color = COLOR_GLOBAL_SEQ
        elif req_type == "global":
            color = COLOR_GLOBAL_DEFAULT
        else:
            color = (180, 180, 180)

        lines = wrap_text(text, font, max_width)
        total_height = sum(font.get_height() for _ in lines) + line_spacing * (len(lines) - 1)

        bg_rect = pygame.Rect(panel_x_start + 5, y - 3, max(20, panel_width - 10), total_height + 10)
        pygame.draw.rect(surface, palette.panel_bg, bg_rect)
        pygame.draw.rect(surface, color, bg_rect, 1)

        line_y = y
        for line in lines:
            ts = font.render(line, True, color)
            surface.blit(ts, (panel_x_start + 10, line_y))
            line_y += font.get_height() + line_spacing

        y += total_height + block_spacing


def draw_editor_indicator(
    surface: pygame.Surface,
    panel_x_start: int,
    panel_height: int,
    panel_width: int = SIDE_PANEL_WIDTH,
) -> None:
    """Draw the editor mode badge in the bottom-right side panel."""
    font = get_font(14, bold=True)
    hint_font = get_font(11, bold=False)

    x = panel_x_start + 10
    y = panel_height - 60
    bg_rect = pygame.Rect(panel_x_start + 5, y - 5, max(20, panel_width - 10), 50)

    pygame.draw.rect(surface, COLOR_EDITOR_BG, bg_rect)
    pygame.draw.rect(surface, COLOR_EDITOR_MODE, bg_rect, 2)

    title = font.render("EDITOR MODE", True, COLOR_EDITOR_MODE)
    hint = hint_font.render("Enter - reload level", True, COLOR_EDITOR_HINT)
    surface.blit(title, (x, y))
    surface.blit(hint, (x, y + 22))


def render_level_to_surface(
    target_surface: pygame.Surface,
    game_surface: pygame.Surface,
    layout: GridLayout,
    *,
    condition_cells: list,
    target_grid_pos: tuple[int, int] | None,
    walls_data,
    poison_data,
    movable_manager,
    player_pos=None,
    start_pos=None,
    path_positions: list[tuple[int, int]] | None = None,
    show_requirements: bool = True,
    level_requirements: dict | None = None,
    global_requirements: list[dict] | None = None,
    highlight_cells: list[tuple[int, int]] | None = None,
    show_dev_coords: bool = False,
    editor_mode: bool = False,
    grabbing: bool = False,
    panel_width: int = SIDE_PANEL_WIDTH,
    style: LevelStyle | None = None,
    style_plan: StyleRenderPlan | None = None,
) -> None:
    """Render an entire level frame onto target_surface (shared by game and visual preview)."""
    palette = style.palette if style is not None else DEFAULT_PALETTE

    target_surface.fill(palette.bg)
    game_surface.fill(palette.bg)

    is_preview = show_requirements and bool(level_requirements)

    draw_condition_hints(game_surface, condition_cells, layout.cell_size, color=palette.condition_hint)
    draw_target_cell(game_surface, target_grid_pos, layout.cell_size, palette=palette)

    if style is not None and style_plan is None:
        style_plan = build_style_render_plan(
            style, walls_data, poison_data, layout.grid_cols, layout.grid_rows
        )

    if style_plan is not None and style_plan.cell_fills:
        draw_cell_fills(game_surface, style_plan.cell_fills, layout.cell_size)

    draw_grid(game_surface, layout.grid_w, layout.grid_h, layout.cell_size, palette=palette)

    if style_plan is not None:
        draw_styled_barriers(game_surface, style_plan.barrier_edges, layout.cell_size, palette=palette)
    else:
        draw_barriers(game_surface, walls_data, palette.wall, layout.cell_size, palette.movable)
        draw_barriers(game_surface, poison_data, palette.poison, layout.cell_size, palette.movable)

    if path_positions and not is_preview:
        draw_step_numbers(game_surface, path_positions, layout.cell_size, palette=palette)

    draw_movable_objects(game_surface, movable_manager, layout.cell_size, dim=is_preview, palette=palette)

    if player_pos is not None:
        draw_player(
            game_surface,
            player_pos,
            layout.cell_size,
            dim=is_preview,
            grabbing=grabbing,
            palette=palette,
        )
    elif start_pos is not None:
        draw_start_pos(game_surface, start_pos, layout.cell_size, dim=is_preview, palette=palette)

    if show_requirements and level_requirements:
        draw_requirements(game_surface, level_requirements, layout.cell_size)

    if highlight_cells:
        draw_highlight_cells(game_surface, highlight_cells, layout.cell_size)

    if show_dev_coords:
        draw_dev_coords(game_surface, layout.grid_cols, layout.grid_rows, layout.cell_size)

    target_surface.blit(game_surface, (layout.offset_x, layout.offset_y))

    if global_requirements and panel_width > 0:
        req_font = get_font(max(11, layout.cell_size // 4), bold=True)
        draw_global_requirements(
            target_surface,
            global_requirements,
            req_font,
            layout.window_w - panel_width,
            panel_width=panel_width,
            palette=palette,
        )

    if editor_mode and panel_width > 0:
        draw_editor_indicator(
            target_surface,
            layout.window_w - panel_width,
            layout.window_h,
            panel_width=panel_width,
        )


def surface_to_ppm_bytes(surface: pygame.Surface) -> bytes:
    """Convert a Pygame surface into binary PPM (P6) bytes for Tkinter PhotoImage."""
    w, h = surface.get_size()
    to_bytes = getattr(pygame.image, "tobytes", None) or pygame.image.tostring
    rgb_bytes = to_bytes(surface, "RGB")
    header = f"P6\n{w} {h}\n255\n".encode("ascii")
    return header + rgb_bytes
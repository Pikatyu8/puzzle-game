"""Main game loop and CLI launcher."""

from pathlib import Path
import subprocess
import sys

import pygame

from . import editor
from .barriers import is_entry_blocked, is_exit_blocked, is_path_clear
from .conditions import (
    check_all_conditions,
    get_condition_cells,
    get_condition_requirements,
)
from .config import (
    DEFAULT_GRID_COLS,
    DEFAULT_GRID_ROWS,
    EDIT_LEVEL_FILENAME,
    FPS,
    MAIN_LEVELS_FILENAME,
    UNDO_HISTORY_LIMIT,
    USER_LEVELS_FILENAME,
)
from .dev_tools import DevTools
from .geometry import move_char_to_direction
from .level_loader import calculate_target_pos, load_levels_from_file, process_level_data
from .level_styles import (
    LevelStyle,
    StyleRenderPlan,
    build_style_render_plan,
    list_available_styles,
    load_settings,
    resolve_active_style,
    save_settings,
)
from .movable import MovableManager, parse_movable_data
from .paths import (
    build_launch_command,
    ensure_external_level_styles_dir,
    get_app_version,
    get_external_root,
    get_level_file_path,
)
from .renderer import (
    GridLayout,
    compute_grid_layout,
    render_level_to_surface,
)
from .savestates import StateManager


def _spawn_visual_editor(initial_file: str | None = None) -> None:
    """Launch the Tkinter visual level editor in a separate OS process/window."""
    extra_args = (initial_file,) if initial_file else ()
    cmd = build_launch_command("src.visual_editor", "--visual-editor", *extra_args)
    try:
        subprocess.Popen(cmd, cwd=str(get_external_root()))
        print("[EDITOR] Opened Visual Level Editor window.")
    except Exception as exc:
        print(f"[ERROR] Failed to launch Visual Level Editor: {exc}")


def _pick_local_style_file() -> str | None:
    """Open the level_styles directory via file dialog (with console fallback) to choose a style."""
    styles_dir = ensure_external_level_styles_dir()
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass

        chosen = filedialog.askopenfilename(
            parent=root,
            title="Select Local Level Style",
            initialdir=str(styles_dir),
            filetypes=[("JSON style files", "*.json"), ("All files", "*.*")],
        )
        root.destroy()

        if not chosen:
            return None

        chosen_path = Path(chosen).resolve()
        try:
            if chosen_path.parent == styles_dir.resolve():
                return chosen_path.name
        except OSError:
            pass
        return str(chosen_path)
    except Exception:
        available = list_available_styles()
        if not available:
            print(f"[INFO] No .json styles found in {styles_dir}")
            return None
        print(f"\nAvailable styles in {styles_dir}:")
        for idx, fname in enumerate(available, start=1):
            print(f"  {idx}. {fname}")
        choice = input("Select style number (Enter to cancel): ").strip()
        if not choice:
            return None
        try:
            picked_idx = int(choice) - 1
            if 0 <= picked_idx < len(available):
                return available[picked_idx]
        except ValueError:
            pass
        return None


def _run_global_settings_menu() -> None:
    """Interactive CLI menu for Global Settings (level style permissions and local style)."""
    settings = load_settings()
    ensure_external_level_styles_dir()

    while True:
        allow_str = "ON" if settings.allow_level_styles else "OFF"
        override_str = "ON" if settings.override_level_styles else "OFF"
        local_str = settings.local_style if settings.local_style else "(none / default)"

        print("\n" + "=" * 50)
        print("         GLOBAL SETTINGS (LEVEL STYLES)")
        print("=" * 50)
        print(f"  1 - Allow level styles:                [{allow_str}]")
        print(f"  2 - Override level styles with local:  [{override_str}]")
        print(f"  3 - Select local style...              [{local_str}]")
        print("  4 - Clear local style (reset to default)")
        print("  0 - Back to main menu\n")

        choice = input("Your choice: ").strip()
        if choice == "1":
            settings.allow_level_styles = not settings.allow_level_styles
            save_settings(settings)
        elif choice == "2":
            settings.override_level_styles = not settings.override_level_styles
            save_settings(settings)
        elif choice == "3":
            picked = _pick_local_style_file()
            if picked is not None:
                settings.local_style = picked
                save_settings(settings)
                print(f"[SETTINGS] Local style set to: {picked}")
        elif choice == "4":
            settings.local_style = ""
            save_settings(settings)
            print("[SETTINGS] Local style cleared.")
        elif choice in ("0", "b", "back", ""):
            return


def run_game(
    levels: list[dict],
    selected_idx: int,
    hints_enabled: bool = False,
    edit_mode_enabled: bool = False,
) -> None:
    """Run the Pygame main loop starting at selected_idx."""
    del hints_enabled  # Preserved in signature for future hint rendering.

    if not levels:
        print("[CRITICAL] No levels loaded.")
        sys.exit(1)

    pygame.init()
    pygame.font.init()

    info = pygame.display.Info()
    screen_w, screen_h = info.current_w, info.current_h

    game_running = True
    current_idx = selected_idx
    editor_mode = edit_mode_enabled

    screen: pygame.Surface | None = None
    game_surface: pygame.Surface | None = None
    layout: GridLayout | None = None

    player_pos = [0, 0]
    player_history: list[str] = []
    path_positions: list[tuple[int, int]] = []
    target_grid_pos: tuple[int, int] | None = None

    level_conditions: list[dict] = []
    condition_cells: list[tuple[int, int]] = []
    poison_data = []
    walls_data = []
    level_requirements: dict = {}
    global_requirements: list[dict] = []
    show_requirements = True
    grab_enabled = False
    grab_dir: str | None = None
    active_style: LevelStyle | None = None
    style_plan: StyleRenderPlan | None = None

    movable_manager = MovableManager()
    state_manager = StateManager(max_history=UNDO_HISTORY_LIMIT)
    dev_tools = DevTools()
    clock = pygame.time.Clock()

    dev_tools.start_console_thread(
        is_running_func=lambda: game_running,
        get_path_func=lambda: path_positions,
    )

    def load_level(idx: int, clear_history: bool = True) -> None:
        nonlocal screen, game_surface, layout
        nonlocal player_pos, player_history, path_positions, target_grid_pos
        nonlocal level_conditions, condition_cells, poison_data, walls_data
        nonlocal level_requirements, global_requirements, show_requirements
        nonlocal movable_manager, grab_enabled, grab_dir
        nonlocal active_style, style_plan

        lvl = levels[idx]
        cols, rows = lvl.get("grid", (DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS))
        layout = compute_grid_layout(cols, rows, screen_w, screen_h)

        screen = pygame.display.set_mode((layout.window_w, layout.window_h))
        game_surface = pygame.Surface((layout.grid_w + 1, layout.grid_h + 1), pygame.SRCALPHA)

        player_pos = list(lvl["start"])
        player_history = []
        dev_tools.clear_recording()
        path_positions = [(player_pos[0], player_pos[1])]
        grab_dir = None
        grab_enabled = bool(lvl.get("gamemodes", {}).get("grab_boxes", False))

        if clear_history:
            state_manager.reset()
            print("[RESET] Full reset")
        else:
            print("[RESET] Soft reset")

        poison_data = lvl.get("poison", [])[:]
        walls_data = lvl.get("walls", [])[:]

        settings = load_settings()
        active_style = resolve_active_style(lvl, settings)
        style_plan = (
            build_style_render_plan(active_style, walls_data, poison_data, cols, rows)
            if active_style is not None
            else None
        )

        if "movable" in lvl:
            movable_manager = parse_movable_data(lvl.get("movable", []))
        else:
            movable_manager.clear()

        show_requirements = True
        level_requirements, global_requirements = get_condition_requirements(lvl, cols, rows)
        level_conditions = list(lvl.get("conditions", []))
        condition_cells = get_condition_cells(lvl, cols, rows)

        if lvl.get("type") == "sequence" and "ans" in lvl:
            ans_moves = lvl.get("ans", "")
            target_grid_pos = calculate_target_pos(lvl["start"], ans_moves, cols, rows)
            if not any(c.get("check") == "sequence" for c in level_conditions):
                level_conditions.append({"check": "sequence", "moves": ans_moves, "mode": "exact"})
            if not any(c.get("check") == "end_at" for c in level_conditions):
                level_conditions.append({"check": "end_at", "cells": [list(target_grid_pos)]})
        else:
            target_grid_pos = None

        name = lvl.get("name", f"Level {idx + 1}")
        mode_prefix = "[EDIT] " if editor_mode else ""
        app_version = get_app_version()
        pygame.display.set_caption(f"{mode_prefix}{name} ({cols}x{rows}) - v{app_version}")

    def restore_snapshot(data: dict) -> None:
        nonlocal player_pos, path_positions, player_history, show_requirements, grab_dir
        player_pos = data["pos"]
        path_positions = data["path"]
        player_history = data["hist"]
        dev_tools.set_recording(data["dev"])
        movable_manager.restore_state(data.get("movable"))
        keys_now = pygame.key.get_pressed()
        shift_held = keys_now[pygame.K_LSHIFT] or keys_now[pygame.K_RSHIFT]
        grab_dir = data.get("grab_dir") if (grab_enabled and shift_held) else None
        if len(path_positions) > 1:
            show_requirements = False

    load_level(current_idx, clear_history=True)

    while game_running:
        assert layout is not None and screen is not None and game_surface is not None

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                game_running = False
                continue

            if event.type == pygame.WINDOWFOCUSLOST:
                grab_dir = None
                continue

            if event.type == pygame.KEYUP:
                if event.key in (pygame.K_LSHIFT, pygame.K_RSHIFT):
                    keys_up = pygame.key.get_pressed()
                    if not (keys_up[pygame.K_LSHIFT] or keys_up[pygame.K_RSHIFT]):
                        if grab_dir is not None:
                            grab_dir = None
                            print("[BOX] Released box")
                continue

            if event.type != pygame.KEYDOWN:
                continue

            keys = pygame.key.get_pressed()
            shift_held = keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT]
            if not shift_held:
                grab_dir = None

            if keys[pygame.K_F9] and keys[pygame.K_F11]:
                dev_tools.grant_access()

            if event.key == pygame.K_F2:
                edit_file = (
                    str(get_level_file_path(EDIT_LEVEL_FILENAME, is_internal=False))
                    if editor_mode
                    else None
                )
                _spawn_visual_editor(edit_file)
                continue

            if event.key == pygame.K_r:
                load_level(current_idx, clear_history=shift_held)
                continue

            if event.key == pygame.K_x:
                show_requirements = not show_requirements
                continue

            if event.key == pygame.K_RETURN and editor_mode:
                new_levels = editor.reload_edit_level(process_level_data, target_idx=current_idx)
                if new_levels:
                    levels = new_levels
                    current_idx = max(0, min(current_idx, len(levels) - 1))
                    load_level(current_idx, clear_history=True)
                continue

            if event.key == pygame.K_s:
                state_manager.save_manual(
                    player_pos,
                    path_positions,
                    player_history,
                    dev_tools.recording,
                    movable_manager.copy_state(),
                    grab_dir,
                )
                continue

            if event.key == pygame.K_l:
                data = state_manager.load_manual()
                if data:
                    restore_snapshot(data)
                continue

            if event.key == pygame.K_z:
                data = state_manager.pop()
                if data:
                    restore_snapshot(data)
                continue

            move = None
            if event.key == pygame.K_UP:
                move = "u"
            elif event.key == pygame.K_DOWN:
                move = "d"
            elif event.key == pygame.K_LEFT:
                move = "l"
            elif event.key == pygame.K_RIGHT:
                move = "r"

            if move:
                if show_requirements and len(path_positions) == 1:
                    show_requirements = False

                move_dir = move_char_to_direction(move)
                assert move_dir is not None

                if grab_enabled and shift_held and grab_dir is None:
                    grabbed = movable_manager.try_grab(player_pos, move, walls_data, is_path_clear)
                    if grabbed is not None:
                        grab_dir = grabbed
                        print(f"[BOX] Grabbed box ({grab_dir})")
                        continue

                if is_exit_blocked(player_pos, move_dir, poison_data):
                    state_manager.push(
                        player_pos,
                        path_positions,
                        player_history,
                        dev_tools.recording,
                        movable_manager.copy_state(),
                        grab_dir,
                    )
                    print("[DEATH] Killed by exit poison! (Z = undo, L = load)")
                    load_level(current_idx, clear_history=False)
                    continue

                movable_state_before = movable_manager.copy_state()
                result = movable_manager.try_move(
                    player_pos,
                    move,
                    grab_dir if (grab_enabled and shift_held) else None,
                    layout.grid_cols,
                    layout.grid_rows,
                    walls_data,
                    poison_data,
                    is_path_clear,
                )

                if result.hit_poison:
                    state_manager.push(
                        player_pos,
                        path_positions,
                        player_history,
                        dev_tools.recording,
                        movable_state_before,
                        grab_dir,
                    )
                    print("[DEATH] Killed by poison! (Z = undo, L = load)")
                    load_level(current_idx, clear_history=False)
                    continue

                if result.can_move and result.target_pos is not None:
                    target = result.target_pos
                    if is_entry_blocked(
                        target, move_dir, poison_data, layout.grid_cols, layout.grid_rows
                    ):
                        state_manager.push(
                            player_pos,
                            path_positions,
                            player_history,
                            dev_tools.recording,
                            movable_state_before,
                            grab_dir,
                        )
                        print("[DEATH] Killed by entry poison! (Z = undo, L = load)")
                        load_level(current_idx, clear_history=False)
                        continue

                    state_manager.push(
                        player_pos,
                        path_positions,
                        player_history,
                        dev_tools.recording,
                        movable_state_before,
                        grab_dir,
                    )
                    player_pos = list(target)
                    if result.moves_made:
                        print(f"[BOX] Moved {len(result.moves_made)} object(s)")

                player_history.append(move)
                dev_tools.record_move(move)
                path_positions.append((player_pos[0], player_pos[1]))

                if check_all_conditions(
                    level_conditions,
                    path_positions,
                    player_pos,
                    layout.grid_cols,
                    layout.grid_rows,
                    player_history,
                ):
                    if dev_tools.disable_victory:
                        print("[DEV] Victory check is disabled.")
                    else:
                        print(f"[WIN] Level {current_idx + 1} completed!")
                        if editor_mode:
                            print("[EDITOR] Completed! R = reset, Enter = reload file.")
                        else:
                            current_idx += 1
                            if current_idx < len(levels):
                                load_level(current_idx, clear_history=True)
                            else:
                                print("\n[GAME] ALL LEVELS COMPLETED!")
                                game_running = False

        if not game_running:
            break

        keys_frame = pygame.key.get_pressed()
        if grab_dir is not None and not (keys_frame[pygame.K_LSHIFT] or keys_frame[pygame.K_RSHIFT]):
            grab_dir = None

        render_level_to_surface(
            screen,
            game_surface,
            layout,
            condition_cells=condition_cells,
            target_grid_pos=target_grid_pos,
            walls_data=walls_data,
            poison_data=poison_data,
            movable_manager=movable_manager,
            player_pos=player_pos,
            path_positions=path_positions,
            show_requirements=show_requirements,
            level_requirements=level_requirements,
            global_requirements=global_requirements,
            show_dev_coords=dev_tools.show_coords,
            editor_mode=editor_mode,
            grabbing=(grab_dir is not None),
            style=active_style,
            style_plan=style_plan,
        )

        pygame.display.flip()
        clock.tick(FPS)

    pygame.quit()
    sys.exit()


def main() -> None:
    """CLI menu to select game mode and starting level."""
    if "--version" in sys.argv or "-V" in sys.argv:
        print(get_app_version())
        return

    if "--visual-editor" in sys.argv:
        from .visual_editor import launch_visual_editor

        flag_idx = sys.argv.index("--visual-editor")
        arg_file = None
        if flag_idx + 1 < len(sys.argv) and not sys.argv[flag_idx + 1].startswith("--"):
            arg_file = sys.argv[flag_idx + 1]
        launch_visual_editor(initial_file=arg_file)
        return

    if "--edit-direct" in sys.argv:
        flag_idx = sys.argv.index("--edit-direct")
        target_idx = 0
        if flag_idx + 1 < len(sys.argv) and not sys.argv[flag_idx + 1].startswith("--"):
            try:
                target_idx = int(sys.argv[flag_idx + 1])
            except ValueError:
                target_idx = 0

        editor.print_editor_help()
        levels = editor.reload_edit_level(process_level_data, target_idx=target_idx)
        if levels:
            clamped_idx = max(0, min(target_idx, len(levels) - 1))
            run_game(levels, clamped_idx, hints_enabled=True, edit_mode_enabled=True)
        else:
            print("[ERROR] Could not start editor mode.")
            sys.exit(1)
        return

    ensure_external_level_styles_dir()

    while True:
        print("\n" + "=" * 50)
        print(f"          GRID PUZZLE GAME v{get_app_version()}")
        print("=" * 50)
        print("\nSelect mode:")
        print(f"  1 - Load level_files/{MAIN_LEVELS_FILENAME} (main levels)")
        print(f"  2 - Load level_files/{USER_LEVELS_FILENAME} (user levels)")
        print("  3 - Editor playtest mode (level_files/edit_user_level.json)")
        print("  4 - Visual Level Editor (separate window)")
        print("  5 - Global Settings (level styles)\n")

        mode = input("Your choice (1/2/3/4/5): ").strip()

        if mode == "5":
            _run_global_settings_menu()
            continue

        if mode == "4":
            from .visual_editor import launch_visual_editor

            launch_visual_editor()
            return

        if mode == "3":
            editor.print_editor_help()
            levels = editor.reload_edit_level(process_level_data)
            if levels:
                run_game(levels, 0, hints_enabled=True, edit_mode_enabled=True)
            else:
                print("[ERROR] Could not start editor mode.")
                sys.exit(1)
            return

        levels = None
        if mode == "2":
            user_path = get_level_file_path(USER_LEVELS_FILENAME, is_internal=False)
            if user_path.exists():
                levels = load_levels_from_file(USER_LEVELS_FILENAME, is_internal=False)
            if not levels:
                levels = load_levels_from_file(MAIN_LEVELS_FILENAME, is_internal=True)
        else:
            levels = load_levels_from_file(MAIN_LEVELS_FILENAME, is_internal=True)

        if not levels:
            print("[ERROR] No levels available.")
            sys.exit(1)

        hints = input("Enable hints? (y/n): ").strip().lower() in ("y", "yes")
        print(f"\nLevels available: {len(levels)}")
        for i, lvl in enumerate(levels):
            print(f"  {i + 1}. {lvl.get('name', f'Level {i + 1}')}")

        try:
            choice = input(f"\nSelect level (1-{len(levels)}): ").strip()
            idx = int(choice) - 1 if choice else 0
            clamped_idx = max(0, min(idx, len(levels) - 1))
            run_game(levels, clamped_idx, hints_enabled=hints)
        except ValueError:
            run_game(levels, 0, hints_enabled=hints)
        return


if __name__ == "__main__":
    main()
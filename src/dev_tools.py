"""Developer console listener and debug flags."""

import threading
from typing import Callable


class DevTools:
    """Manages developer debug flags, move recording, and console commands."""

    def __init__(self):
        self.recording: list[str] = []
        self.access_granted: bool = False
        self.show_coords: bool = False
        self.disable_victory: bool = False

    def grant_access(self) -> None:
        """Unlock developer console commands."""
        if not self.access_granted:
            self.access_granted = True
            print("[DEV] Access granted. Type 'help' for available commands.")

    def record_move(self, move: str) -> None:
        """Append a move code ('u', 'd', 'l', 'r') to the recording buffer."""
        self.recording.append(move)

    def clear_recording(self) -> None:
        """Clear all recorded moves."""
        self.recording.clear()

    def set_recording(self, moves: list[str]) -> None:
        """Replace the current recording buffer (e.g., on undo/load)."""
        self.recording = list(moves)

    def handle_command(self, cmd: str, path_positions: list[tuple[int, int]]) -> None:
        """Execute a single developer console command."""
        if not self.access_granted:
            print("[LOCKED] Press F9+F11 in the game window to unlock dev mode.")
            return

        if cmd == "1":
            print(f"ans: {' '.join(self.recording)}\n")
        elif cmd == "2":
            self.clear_recording()
            print("[OK] Recording cleared.\n")
        elif cmd == "3":
            self.show_coords = not self.show_coords
            state = "ON" if self.show_coords else "OFF"
            print(f"[OK] Coordinates overlay: {state}\n")
        elif cmd == "4":
            cell_map: dict[tuple[int, int], list[int]] = {}
            for step, pos in enumerate(path_positions):
                cell_map.setdefault(pos, []).append(step)
            print("\n=== VISITED CELLS ===")
            for cell in sorted(cell_map.keys(), key=lambda k: (k[1], k[0])):
                print(f"{cell[0]},{cell[1]}: {cell_map[cell]}")
            print("=====================\n")
        elif cmd == "5":
            self.disable_victory = not self.disable_victory
            state = "OFF" if self.disable_victory else "ON"
            print(f"[OK] Victory check: {state}\n")
        elif cmd == "help":
            print("\n1=SHOW_ANS 2=CLEAR 3=COORDS 4=CELLS 5=TOGGLE_WIN\n")

    def start_console_thread(
        self,
        is_running_func: Callable[[], bool],
        get_path_func: Callable[[], list[tuple[int, int]]],
    ) -> threading.Thread:
        """Start the background daemon thread reading developer console commands."""

        def _listener() -> None:
            print("\n[DEV] Console ready. Press F9+F11 in the game window to unlock.")
            while is_running_func():
                try:
                    cmd = input().strip().lower()
                    if not is_running_func():
                        break
                    self.handle_command(cmd, get_path_func())
                except (EOFError, RuntimeError, OSError):
                    break

        thread = threading.Thread(target=_listener, daemon=True)
        thread.start()
        return thread
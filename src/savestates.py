"""Undo stack and manual save-slot management."""

import copy

from .config import DEFAULT_MAX_HISTORY


class StateManager:
    """Stores game snapshots for step undo and manual save/load slots."""

    def __init__(self, max_history: int = DEFAULT_MAX_HISTORY):
        self.history: list[dict] = []
        self.manual_slot: dict | None = None
        self.max_history = max_history

    def _build_snapshot(
        self,
        player_pos,
        path_positions,
        player_history,
        dev_recording,
        movable_state=None,
        grab_dir: str | None = None,
    ) -> dict:
        return {
            "pos": list(player_pos),
            "path": copy.deepcopy(path_positions),
            "hist": list(player_history),
            "dev": list(dev_recording),
            "movable": copy.deepcopy(movable_state) if movable_state is not None else None,
            "grab_dir": grab_dir,
            "step_count": len(path_positions),
        }

    def push(
        self,
        player_pos,
        path_positions,
        player_history,
        dev_recording,
        movable_state=None,
        grab_dir: str | None = None,
    ) -> None:
        """Push the current state onto the undo history stack."""
        state = self._build_snapshot(
            player_pos, path_positions, player_history, dev_recording, movable_state, grab_dir
        )
        self.history.append(state)
        if len(self.history) > self.max_history:
            self.history.pop(0)

    def pop(self) -> dict | None:
        """Pop and return the most recent undo snapshot, or None if empty."""
        if not self.history:
            return None
        return self.history.pop()

    def save_manual(
        self,
        player_pos,
        path_positions,
        player_history,
        dev_recording,
        movable_state=None,
        grab_dir: str | None = None,
    ) -> None:
        """Save the current state to the manual save slot."""
        self.manual_slot = self._build_snapshot(
            player_pos, path_positions, player_history, dev_recording, movable_state, grab_dir
        )
        print(f"[SAVE] Saved at step: {max(0, len(path_positions) - 1)}")

    def load_manual(self) -> dict | None:
        """Return a deep copy of the manual save slot, or None if empty."""
        if not self.manual_slot:
            return None
        return copy.deepcopy(self.manual_slot)

    def can_undo(self) -> bool:
        """Return True if at least one undo snapshot is available."""
        return len(self.history) > 0

    def has_manual_save(self) -> bool:
        """Return True if a manual save snapshot exists."""
        return self.manual_slot is not None

    def reset(self) -> None:
        """Clear both undo history and the manual save slot."""
        self.history.clear()
        self.manual_slot = None
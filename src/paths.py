"""File and resource path resolution utilities."""

import os
import sys
from pathlib import Path

from .config import LEVEL_FILES_DIR


def get_project_root() -> Path:
    """Return the root directory of the source project."""
    return Path(__file__).resolve().parent.parent


def get_bundle_root() -> Path:
    """Return the resource root directory (supports PyInstaller _MEIPASS)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return get_project_root()


def get_external_root() -> Path:
    """Return the base directory for user-editable external files."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return get_project_root()


def get_level_files_dir(is_internal: bool = True) -> Path:
    """Return the path to the level_files directory."""
    base = get_bundle_root() if is_internal else get_external_root()
    return base / LEVEL_FILES_DIR


def get_level_file_path(filename: str, is_internal: bool = True) -> Path:
    """Resolve a level filename inside level_files/ unless an absolute path is given."""
    if os.path.isabs(filename):
        return Path(filename)
    return get_level_files_dir(is_internal=is_internal) / filename


def ensure_external_level_dir() -> Path:
    """Ensure the external level_files directory exists and return its Path."""
    level_dir = get_level_files_dir(is_internal=False)
    level_dir.mkdir(parents=True, exist_ok=True)
    return level_dir
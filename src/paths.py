"""File and resource path resolution utilities."""

import os
import sys
from pathlib import Path

from .config import DEFAULT_APP_VERSION, LEVEL_FILES_DIR, VERSION_FILENAME


def get_project_root() -> Path:
    """Return the root directory of the source project."""
    return Path(__file__).resolve().parent.parent


def get_bundle_root() -> Path:
    """Return the resource root directory (supports PyInstaller _MEIPASS)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return get_project_root()


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller (or similar) frozen bundle."""
    return bool(getattr(sys, "frozen", False))


def get_external_root() -> Path:
    """Return the base directory for user-editable external files."""
    if is_frozen():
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
    primary = get_level_files_dir(is_internal=is_internal) / filename
    if is_internal and is_frozen() and not primary.exists():
        external_fallback = get_level_files_dir(is_internal=False) / filename
        if external_fallback.exists():
            return external_fallback
    return primary


def build_launch_command(module_name: str, frozen_flag: str, *extra_args: str) -> list[str]:
    """Build a subprocess command that works both from Python source and PyInstaller .exe."""
    if is_frozen():
        return [sys.executable, frozen_flag, *extra_args]
    return [sys.executable, "-m", module_name, *extra_args]


def ensure_external_level_dir() -> Path:
    """Ensure the external level_files directory exists and return its Path."""
    level_dir = get_level_files_dir(is_internal=False)
    level_dir.mkdir(parents=True, exist_ok=True)
    return level_dir


def get_app_version() -> str:
    """Read application version from bundled version.txt (works in PyInstaller _MEIPASS temp/_internal)."""
    candidates = (
        get_bundle_root() / VERSION_FILENAME,
        get_external_root() / VERSION_FILENAME,
    )
    for path in candidates:
        try:
            if path.is_file():
                raw = path.read_text(encoding="utf-8").strip()
                if raw:
                    return raw.lstrip("vV")
        except OSError:
            continue
    return DEFAULT_APP_VERSION
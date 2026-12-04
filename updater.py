"""Standalone auto-updater for Puzzle Game releases on GitHub."""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

GITHUB_OWNER = "Pikatyu8"
GITHUB_REPO = "puzzle-game"
RELEASE_API_URL = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
RELEASE_LATEST_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
ASSET_NAME = "puzzle-game.zip"
GAME_EXE_NAME = "puzzle-game.exe"
VERSION_FILENAME = "version.txt"
LEVEL_FILES_DIR = "level_files"
MAIN_LEVELS_FILENAME = "levels.json"
INTERNAL_DIR_NAME = "_internal"
USER_AGENT = "PuzzleGame-Updater/1.0"


def get_default_app_dir() -> Path:
    """Return the directory containing the game executable (supports nested 'puzzle-game' folder)."""
    base_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )
    if (base_dir / GAME_EXE_NAME).exists() or (base_dir / INTERNAL_DIR_NAME).exists():
        return base_dir

    nested_dir = base_dir / "puzzle-game"
    if nested_dir.is_dir() and (
        (nested_dir / GAME_EXE_NAME).exists() or (nested_dir / INTERNAL_DIR_NAME).exists()
    ):
        return nested_dir

    return base_dir


def parse_version(raw_version: str) -> tuple[int, ...]:
    """Parse a semantic version string (e.g., 'v0.2.2') into a comparable int tuple."""
    cleaned = raw_version.strip().lstrip("vV")
    match = re.match(r"^(\d+(?:\.\d+)*)", cleaned)
    if not match:
        return (0,)
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer_version(remote_ver: str, local_ver: str | None) -> bool:
    """Return True if remote_ver is strictly newer than local_ver (or local_ver is missing)."""
    if not local_ver:
        return True
    remote_parts = list(parse_version(remote_ver))
    local_parts = list(parse_version(local_ver))
    max_len = max(len(remote_parts), len(local_parts))
    remote_parts.extend([0] * (max_len - len(remote_parts)))
    local_parts.extend([0] * (max_len - len(local_parts)))
    return tuple(remote_parts) > tuple(local_parts)


def get_local_version(app_dir: Path) -> tuple[str | None, str]:
    """
    Detect currently installed game version.

    Checks bundled _internal/version.txt first, then queries puzzle-game.exe --version
    (which reads version.txt from PyInstaller temp/_MEIPASS), then root version.txt.
    """
    internal_ver_file = app_dir / INTERNAL_DIR_NAME / VERSION_FILENAME
    if internal_ver_file.is_file():
        try:
            text = internal_ver_file.read_text(encoding="utf-8").strip().lstrip("vV")
            if text:
                return (text, str(internal_ver_file))
        except OSError:
            pass

    game_exe = app_dir / GAME_EXE_NAME
    if game_exe.is_file():
        try:
            proc = subprocess.run(
                [str(game_exe), "--version"],
                cwd=str(app_dir),
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0:
                lines = [ln.strip().lstrip("vV") for ln in proc.stdout.splitlines() if ln.strip()]
                if lines and re.match(r"^\d+(?:\.\d+)*", lines[-1]):
                    return (lines[-1], f"{GAME_EXE_NAME} --version")
        except (OSError, subprocess.SubprocessError):
            pass

    root_ver_file = app_dir / VERSION_FILENAME
    if root_ver_file.is_file():
        try:
            text = root_ver_file.read_text(encoding="utf-8").strip().lstrip("vV")
            if text:
                return (text, str(root_ver_file))
        except OSError:
            pass

    return (None, "not found")


def _fetch_latest_via_api() -> tuple[str, str]:
    """Query GitHub Releases API for latest tag and puzzle-game.zip download URL."""
    req = urllib.request.Request(
        RELEASE_API_URL,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload: dict[str, Any] = json.loads(resp.read().decode("utf-8"))

    tag_name = str(payload.get("tag_name", "")).strip()
    if not tag_name:
        raise RuntimeError("GitHub API response did not include 'tag_name'.")

    download_url = ""
    assets = payload.get("assets", [])
    if isinstance(assets, list):
        for asset in assets:
            if isinstance(asset, dict) and asset.get("name") == ASSET_NAME:
                download_url = str(asset.get("browser_download_url", "")).strip()
                break
        if not download_url:
            for asset in assets:
                if isinstance(asset, dict) and str(asset.get("name", "")).lower().endswith(".zip"):
                    download_url = str(asset.get("browser_download_url", "")).strip()
                    break

    if not download_url:
        download_url = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/{tag_name}/{ASSET_NAME}"

    return (tag_name.lstrip("vV"), download_url)


def _fetch_latest_via_redirect() -> tuple[str, str]:
    """Fallback: resolve latest tag via GitHub /releases/latest HTTP redirect."""
    req = urllib.request.Request(RELEASE_LATEST_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as resp:
        final_url = resp.geturl().rstrip("/")

    if "/releases/tag/" not in final_url:
        raise RuntimeError(f"Unexpected redirect URL from GitHub: {final_url}")

    tag_name = final_url.rsplit("/", 1)[-1].strip()
    download_url = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/{tag_name}/{ASSET_NAME}"
    return (tag_name.lstrip("vV"), download_url)


def fetch_latest_release() -> tuple[str, str]:
    """Fetch (remote_version, download_url) from GitHub Releases with API + redirect fallback."""
    try:
        return _fetch_latest_via_api()
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, RuntimeError) as api_exc:
        print(f"[WARN] GitHub API check failed ({api_exc}); trying redirect fallback...")
        return _fetch_latest_via_redirect()


def download_file(url: str, dest_path: Path) -> None:
    """Download a file from url to dest_path while printing progress."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total_raw = resp.headers.get("Content-Length")
        total_bytes = int(total_raw) if total_raw and total_raw.isdigit() else 0
        downloaded = 0
        chunk_size = 65536

        with open(dest_path, "wb") as out_f:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                out_f.write(chunk)
                downloaded += len(chunk)
                if total_bytes > 0:
                    pct = min(100, int(downloaded * 100 / total_bytes))
                    print(f"\r[DOWNLOAD] {pct}% ({downloaded // 1024} / {total_bytes // 1024} KB)", end="", flush=True)
                else:
                    print(f"\r[DOWNLOAD] {downloaded // 1024} KB", end="", flush=True)
    print()


def safe_extract_zip(zip_path: Path, staging_dir: Path) -> None:
    """Extract zip_path into staging_dir after verifying against path-traversal entries."""
    resolved_root = staging_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = (staging_dir / member.filename).resolve()
            if member_path != resolved_root and resolved_root not in member_path.parents:
                raise RuntimeError(f"Unsafe path in archive: {member.filename}")
        zf.extractall(staging_dir)


def _locate_archive_root(staging_dir: Path) -> Path:
    """Unwrap a single top-level folder if the archive wrapped _internal/puzzle-game.exe inside one."""
    if (staging_dir / GAME_EXE_NAME).exists() or (staging_dir / INTERNAL_DIR_NAME).exists():
        return staging_dir

    children = [p for p in staging_dir.iterdir() if p.name != "__MACOSX"]
    if len(children) == 1 and children[0].is_dir():
        inner = children[0]
        if (inner / GAME_EXE_NAME).exists() or (inner / INTERNAL_DIR_NAME).exists():
            return inner
    return staging_dir


def _preserve_non_builtin_levels(level_dir: Path, backup_dir: Path) -> None:
    """Back up every file inside level_dir except built-in levels.json."""
    if not level_dir.is_dir():
        return
    for item in level_dir.rglob("*"):
        if item.is_file():
            rel = item.relative_to(level_dir)
            if rel.as_posix() == MAIN_LEVELS_FILENAME:
                continue
            target = backup_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def _restore_preserved_levels(backup_dir: Path, level_dir: Path) -> None:
    """Restore backed-up user level files without overwriting built-in levels.json."""
    if not backup_dir.is_dir():
        return
    for item in backup_dir.rglob("*"):
        if item.is_file():
            rel = item.relative_to(backup_dir)
            if rel.as_posix() == MAIN_LEVELS_FILENAME:
                continue
            target = level_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def _merge_copy_dir(src_dir: Path, dst_dir: Path, skip_names: set[str]) -> None:
    """Recursively copy src_dir into dst_dir, skipping specified top-level filenames."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in src_dir.iterdir():
        if item.name in skip_names:
            continue
        target = dst_dir / item.name
        if item.is_dir():
            _merge_copy_dir(item, target, set())
        else:
            shutil.copy2(item, target)


def apply_update(source_root: Path, app_dir: Path, tmp_dir: Path, remote_version: str) -> None:
    """
    Replace application binaries and _internal assets while preserving user levels.

    Only built-in levels.json is updated inside any level_files directory; user_levels.json,
    edit_user_level.json, and all custom files in level_files/ are preserved untouched.
    """
    self_name = Path(sys.executable).name if getattr(sys, "frozen", False) else Path(__file__).name
    skip_root_names = {self_name}

    src_internal = source_root / INTERNAL_DIR_NAME
    dst_internal = app_dir / INTERNAL_DIR_NAME
    backup_internal = tmp_dir / "old_internal_backup"
    preserved_internal_levels = tmp_dir / "preserved_internal_levels"

    # 1. Replace _internal cleanly (preserving any user files if placed in _internal/level_files)
    if src_internal.is_dir():
        _preserve_non_builtin_levels(dst_internal / LEVEL_FILES_DIR, preserved_internal_levels)
        moved_old_internal = False
        if dst_internal.exists():
            try:
                shutil.move(str(dst_internal), str(backup_internal))
                moved_old_internal = True
            except PermissionError as exc:
                raise RuntimeError(
                    f"Cannot update '{INTERNAL_DIR_NAME}' because files are in use. "
                    f"Please close {GAME_EXE_NAME} and try again."
                ) from exc

        try:
            shutil.copytree(src_internal, dst_internal)
            _restore_preserved_levels(preserved_internal_levels, dst_internal / LEVEL_FILES_DIR)
        except Exception:
            if dst_internal.exists():
                shutil.rmtree(dst_internal, ignore_errors=True)
            if moved_old_internal and backup_internal.exists():
                shutil.move(str(backup_internal), str(dst_internal))
            raise

    # 2. Update root executable & remaining files, touching only built-in levels.json in level_files/
    for item in source_root.iterdir():
        if item.name == INTERNAL_DIR_NAME or item.name in skip_root_names:
            continue

        if item.name == LEVEL_FILES_DIR and item.is_dir():
            src_builtin = item / MAIN_LEVELS_FILENAME
            if src_builtin.is_file():
                dst_level_dir = app_dir / LEVEL_FILES_DIR
                dst_level_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_builtin, dst_level_dir / MAIN_LEVELS_FILENAME)
            continue

        target = app_dir / item.name
        if item.is_dir():
            _merge_copy_dir(item, target, set())
        else:
            try:
                shutil.copy2(item, target)
            except PermissionError as exc:
                raise RuntimeError(
                    f"Cannot overwrite '{item.name}' because it is currently running. "
                    f"Please close {GAME_EXE_NAME} and try again."
                ) from exc

    # 3. Record version fallback only if bundled version.txt is absent from the new package
    if not (dst_internal / VERSION_FILENAME).is_file():
        (app_dir / VERSION_FILENAME).write_text(f"{remote_version}\n", encoding="utf-8")


def main() -> int:
    """Check for updates, download and install if newer, and optionally launch the game."""
    parser = argparse.ArgumentParser(description="Puzzle Game Auto-Updater")
    parser.add_argument("--dir", type=Path, default=None, help="Target game installation directory.")
    parser.add_argument("--check", action="store_true", help="Only check for updates without installing.")
    parser.add_argument("--yes", "-y", action="store_true", help="Install update without confirmation prompt.")
    parser.add_argument("--launch", action="store_true", help="Launch puzzle-game.exe after updating.")
    parser.add_argument("--no-pause", action="store_true", help="Exit immediately without waiting for Enter.")
    args = parser.parse_args()

    app_dir = args.dir.resolve() if args.dir else get_default_app_dir()
    print("=" * 50)
    print("           PUZZLE GAME AUTO-UPDATER")
    print("=" * 50)
    print(f"[INFO] Install directory: {app_dir}")

    local_ver, ver_source = get_local_version(app_dir)
    if local_ver:
        print(f"[INFO] Installed version: v{local_ver} (from {ver_source})")
    else:
        print("[INFO] Installed version: unknown (not found)")

    try:
        print("[INFO] Checking latest release on GitHub...")
        remote_ver, download_url = fetch_latest_release()
        print(f"[INFO] Latest version:    v{remote_ver}")
    except Exception as exc:
        print(f"[ERROR] Failed to check GitHub releases: {exc}")
        if not args.no_pause:
            input("\nPress Enter to exit...")
        return 1

    if not is_newer_version(remote_ver, local_ver):
        print("[OK] You already have the latest version.")
        if args.launch and (app_dir / GAME_EXE_NAME).is_file():
            subprocess.Popen([str(app_dir / GAME_EXE_NAME)], cwd=str(app_dir))
        elif not args.no_pause:
            input("\nPress Enter to exit...")
        return 0

    print(f"[UPDATE] New version available: v{remote_ver}")
    if args.check:
        return 0

    if not args.yes:
        answer = input(f"Download and install v{remote_ver}? (y/n): ").strip().lower()
        if answer not in ("y", "yes"):
            print("[CANCELLED] Update skipped.")
            return 0

    try:
        with tempfile.TemporaryDirectory(prefix="puzzle_game_update_") as tmp_name:
            tmp_dir = Path(tmp_name)
            zip_path = tmp_dir / ASSET_NAME
            staging_dir = tmp_dir / "extracted"
            staging_dir.mkdir(parents=True, exist_ok=True)

            print(f"[INFO] Downloading {download_url}")
            download_file(download_url, zip_path)

            print("[INFO] Extracting archive...")
            safe_extract_zip(zip_path, staging_dir)
            source_root = _locate_archive_root(staging_dir)

            if not ((source_root / GAME_EXE_NAME).exists() or (source_root / INTERNAL_DIR_NAME).exists()):
                raise RuntimeError(
                    f"Archive does not contain '{GAME_EXE_NAME}' or '{INTERNAL_DIR_NAME}'."
                )

            print("[INFO] Applying update (preserving user levels)...")
            apply_update(source_root, app_dir, tmp_dir, remote_ver)

        print(f"[SUCCESS] Updated to v{remote_ver}!")
        game_exe = app_dir / GAME_EXE_NAME
        if args.launch and game_exe.is_file():
            subprocess.Popen([str(game_exe)], cwd=str(app_dir))
        elif not args.yes and game_exe.is_file():
            launch_ans = input(f"Launch {GAME_EXE_NAME} now? (y/n): ").strip().lower()
            if launch_ans in ("y", "yes"):
                subprocess.Popen([str(game_exe)], cwd=str(app_dir))
    except Exception as exc:
        print(f"[ERROR] Update failed: {exc}")
        if not args.no_pause:
            input("\nPress Enter to exit...")
        return 1

    if not args.no_pause and not args.launch:
        input("\nPress Enter to exit...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
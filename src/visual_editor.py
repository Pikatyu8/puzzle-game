"""Tkinter visual JSON-tree level editor with popups, Layout View, auto-save, and Fast Preview."""

import copy
import ctypes
import json
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import pygame

from .conditions import get_condition_cells, get_condition_requirements
from .config import DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS, EDIT_LEVEL_FILENAME, SIDE_PANEL_WIDTH
from .editor import collect_validation_messages
from .geometry import ALL_SIDES, in_bounds, is_coord, parse_bool, parse_sides, to_coord
from .layout_sync import (
    GROUP_LETTERS,
    CellEntityRef,
    LayoutSnapshot,
    apply_ascii_lines_to_level,
    clear_cell_entities,
    inspect_level_data,
    resolve_highlighted_cells_for_path,
    set_cell_symbol,
)
from .level_loader import calculate_target_pos, process_level_data
from .level_schema import (
    CONDITION_CHECKS,
    create_default_child_value,
    create_empty_barrier,
    create_empty_barrier_cell_item,
    create_empty_condition,
    create_empty_level,
    create_empty_movable,
    format_spec_documentation,
    get_missing_optional_fields,
    get_value_at_path,
    is_barrier_tree_path,
    resolve_node_spec,
    set_value_at_path,
)
from .level_styles import build_style_render_plan, load_settings, resolve_active_style
from .movable import parse_movable_data
from .paths import (
    build_launch_command,
    ensure_external_level_dir,
    get_app_version,
    get_external_root,
    get_level_file_path,
)
from .renderer import (
    GridLayout,
    compute_preview_layout,
    ensure_font_init,
    render_level_to_surface,
    surface_to_ppm_bytes,
)


def _get_screen_work_area(root: tk.Tk) -> tuple[int, int, int, int]:
    """Return usable screen bounds (left, top, right, bottom), accounting for Windows taskbar."""
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    if sys.platform == "win32":
        try:
            class RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rect = RECT()
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
                return (rect.left, rect.top, rect.right, rect.bottom)
        except Exception:
            pass
    return (0, 0, screen_w, screen_h)


class TreePopupWindow:
    """Detached subtree inspector popup synchronized with the main VisualLevelEditor."""

    def __init__(self, editor: "VisualLevelEditor", root_path: tuple):
        self.editor = editor
        self.root_path = root_path
        self.iid_to_path: dict[str, tuple] = {}
        self.path_to_iid: dict[tuple, str] = {}
        self._suppress_select = False

        self.win = tk.Toplevel(editor.root)
        self.win.title(f"Subtree: {editor.format_path_breadcrumb(root_path)}")
        self.win.geometry("460x520")
        self.win.configure(bg=editor.BG_DARK)
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        hdr = tk.Label(
            self.win,
            text=f"DETACHED TREE: {editor.format_path_breadcrumb(root_path)}",
            bg=editor.BG_PANEL,
            fg=editor.FG_KEY,
            anchor=tk.W,
            padx=8,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        )
        hdr.pack(fill=tk.X)

        container = tk.Frame(self.win, bg=editor.BG_DARK)
        container.pack(fill=tk.BOTH, expand=True)

        self.tree = ttk.Treeview(container, show="tree", selectmode="browse")
        y_scroll = ttk.Scrollbar(container, orient=tk.VERTICAL, command=self.tree.yview)
        x_scroll = ttk.Scrollbar(container, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)

        self.editor.configure_tree_tags(self.tree)

        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-3>", self._on_right_click)
        self.tree.bind("<Button-2>", self._on_right_click)
        self.tree.bind("<Delete>", self._on_delete_key)

        self.refresh(expand_paths={self.root_path})

    def is_alive(self) -> bool:
        return bool(self.win.winfo_exists())

    def contains_path(self, target_path: tuple) -> bool:
        return (
            len(target_path) >= len(self.root_path)
            and target_path[: len(self.root_path)] == self.root_path
        )

    def _collect_expanded(self) -> set[tuple]:
        expanded: set[tuple] = set()
        for iid, path in self.iid_to_path.items():
            if self.tree.exists(iid) and self.tree.item(iid, "open"):
                expanded.add(path)
        return expanded

    def refresh(self, expand_paths: set[tuple] | None = None) -> bool:
        """Rebuild popup tree from editor.data[root_path]; closes if root_path no longer exists."""
        if not self.is_alive():
            return False

        parent_val = (
            self.editor.data
            if len(self.root_path) == 0
            else get_value_at_path(self.editor.data, self.root_path[:-1])
        )
        if len(self.root_path) > 0:
            key = self.root_path[-1]
            exists = (
                isinstance(parent_val, dict) and key in parent_val
            ) or (
                isinstance(parent_val, list) and isinstance(key, int) and 0 <= key < len(parent_val)
            )
            if not exists:
                self.close()
                return False

        val = get_value_at_path(self.editor.data, self.root_path)
        if expand_paths is None:
            expand_paths = self._collect_expanded()
        expand_paths = set(expand_paths)
        expand_paths.add(self.root_path)

        self._suppress_select = True
        try:
            self.tree.delete(*self.tree.get_children())
            self.iid_to_path.clear()
            self.path_to_iid.clear()
            self.editor.populate_tree_subtree(
                self.tree,
                "",
                self.root_path,
                val,
                expand_paths,
                self.iid_to_path,
                self.path_to_iid,
            )
        finally:
            self._suppress_select = False
        return True

    def refresh_node_label(self, path: tuple) -> None:
        if not self.is_alive() or not self.contains_path(path):
            return
        self.editor.refresh_tree_labels_for_path(self.tree, path, self.path_to_iid)

    def select_and_reveal(self, target_path: tuple, lift: bool = True) -> bool:
        if not self.is_alive() or not self.contains_path(target_path):
            return False

        curr = self.root_path
        for part in target_path[len(self.root_path) :]:
            iid_curr = self.path_to_iid.get(curr)
            if iid_curr and self.tree.exists(iid_curr):
                self.tree.item(iid_curr, open=True)
            curr = curr + (part,)

        iid = self.path_to_iid.get(target_path)
        if not iid or not self.tree.exists(iid):
            return False

        self._suppress_select = True
        try:
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
        finally:
            self._suppress_select = False

        if lift:
            self.win.lift()
        return True

    def _on_select(self, _event) -> None:
        if self._suppress_select:
            return
        sel = self.tree.selection()
        if not sel:
            return
        path = self.iid_to_path.get(sel[0])
        if path is not None:
            self.editor.on_popup_node_selected(path)

    def _on_right_click(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        path = self.iid_to_path.get(iid)
        if path is None:
            return
        self.editor.on_popup_node_selected(path)
        menu = self.editor.build_context_menu(path, in_popup=self)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_delete_key(self, _event) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        path = self.iid_to_path.get(sel[0])
        if path is not None and path != self.root_path:
            self.editor.delete_node(path)

    def close(self) -> None:
        if self in self.editor.popups:
            self.editor.popups.remove(self)
        try:
            if self.win.winfo_exists():
                self.win.destroy()
        except Exception:
            pass


class VisualLevelEditor:
    """Interactive tree/layout inspector and editor with popups, auto-save, and Fast Preview."""

    BG_DARK = "#1e1e1e"
    BG_PANEL = "#252526"
    BG_INPUT = "#3c3c3c"
    FG_TEXT = "#d4d4d4"
    FG_MUTED = "#858585"
    FG_ERROR = "#f48771"
    FG_KEY = "#9cdcfe"
    FG_STR = "#ce9178"
    FG_NUM = "#b5cea8"
    FG_BOOL = "#569cd6"
    ACCENT = "#0e639c"

    SYMBOL_COLORS = {
        ".": "#666666",
        "S": "#ffffff",
        "#": "#80ffb0",
        "!": "#ff5555",
        "$": "#ffffff",
        "V": "#ffff66",
        "~": "#ff7a7a",
        "X": "#66ff88",
        "C": "#66b3ff",
        "?": "#ffd966",
    }

    def __init__(self, initial_file: str | None = None):
        self.root = tk.Tk()
        self.root.title(f"Puzzle Level Visual Editor v{get_app_version()}")
        self.root.geometry("1180x760")
        self.root.configure(bg=self.BG_DARK)

        self.current_file: Path | None = None
        self.data: list[dict] = [create_empty_level()]
        self.iid_to_path: dict[str, tuple] = {}
        self.path_to_iid: dict[tuple, str] = {}
        self.selected_path: tuple = (0,)

        self.popups: list[TreePopupWindow] = []

        self.left_mode: str = "tree"
        self.selected_cell: tuple[int, int] | None = None
        self.layout_snapshot: LayoutSnapshot | None = None
        self.letter_overrides_by_level: dict[int, dict[int, str]] = {}
        self._suppress_ascii_sync: bool = False
        self._ascii_after_id: str | None = None

        self.left_host: tk.Frame | None = None
        self.tree_panel: tk.Frame | None = None
        self.layout_panel: tk.Frame | None = None
        self.layout_canvas: tk.Canvas | None = None
        self.layout_text: tk.Text | None = None
        self.layout_grid_meta: dict[str, Any] = {}

        self.preview_win: tk.Toplevel | None = None
        self.preview_canvas: tk.Canvas | None = None
        self.preview_hints_btn: tk.Button | None = None
        self.preview_status_var = tk.StringVar(value="Live Preview (No Player)")
        self.preview_hints_enabled: bool = True
        self._preview_photo: tk.PhotoImage | None = None
        self._preview_image_id: int | None = None
        self._preview_after_id: str | None = None
        self._preview_layout: GridLayout | None = None
        self._preview_level_title: str = ""

        self._configure_styles()
        self._build_ui()

        if initial_file:
            self.load_file(Path(initial_file))
        else:
            self.refresh_tree(expand_paths={(), (0,)})
            self.select_path((0,))

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "Treeview",
            background=self.BG_DARK,
            foreground=self.FG_TEXT,
            fieldbackground=self.BG_DARK,
            borderwidth=0,
            font=("Consolas", 10),
            rowheight=24,
        )
        style.map(
            "Treeview",
            background=[("selected", "#094771")],
            foreground=[("selected", "#ffffff")],
        )
        style.configure("TPanedwindow", background="#333333")

    def configure_tree_tags(self, tree_widget: ttk.Treeview) -> None:
        tree_widget.tag_configure("empty", foreground=self.FG_MUTED)
        tree_widget.tag_configure("str", foreground=self.FG_STR)
        tree_widget.tag_configure("num", foreground=self.FG_NUM)
        tree_widget.tag_configure("bool", foreground=self.FG_BOOL)
        tree_widget.tag_configure("container", foreground=self.FG_KEY)

    def _build_ui(self) -> None:
        toolbar = tk.Frame(self.root, bg="#2d2d30", pady=6, padx=8)
        toolbar.pack(fill=tk.X, side=tk.TOP)

        buttons = [
            ("New", self.on_new),
            ("Open JSON...", self.on_open),
            ("Save", self.on_save),
            ("Save As...", self.on_save_as),
            ("Save to Edit Level", self.on_save_to_edit),
            ("Validate", self.on_validate),
            ("Test in Game", self.on_launch_game),
        ]
        for label, cmd in buttons:
            tk.Button(
                toolbar,
                text=label,
                command=cmd,
                bg="#3e3e42",
                fg=self.FG_TEXT,
                activebackground=self.ACCENT,
                activeforeground="#ffffff",
                relief=tk.FLAT,
                padx=10,
                pady=4,
                font=("Segoe UI", 9),
            ).pack(side=tk.LEFT, padx=3)

        self.layout_view_btn = tk.Button(
            toolbar,
            text="Layout View",
            command=self.toggle_layout_view,
            bg="#3e3e42",
            fg=self.FG_TEXT,
            activebackground=self.ACCENT,
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            font=("Segoe UI", 9, "bold"),
        )
        self.layout_view_btn.pack(side=tk.LEFT, padx=(8, 3))

        self.fast_preview_btn = tk.Button(
            toolbar,
            text="Fast Preview",
            command=self.toggle_fast_preview,
            bg="#3e3e42",
            fg=self.FG_TEXT,
            activebackground=self.ACCENT,
            activeforeground="#ffffff",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            font=("Segoe UI", 9, "bold"),
        )
        self.fast_preview_btn.pack(side=tk.LEFT, padx=3)

        self.status_var = tk.StringVar(value="Ready (Auto-save enabled)")
        tk.Label(
            toolbar,
            textvariable=self.status_var,
            bg="#2d2d30",
            fg=self.FG_MUTED,
            font=("Segoe UI", 9),
            anchor=tk.E,
        ).pack(side=tk.RIGHT, padx=8)

        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.left_host = tk.Frame(paned, bg=self.BG_DARK)
        paned.add(self.left_host, weight=58)

        self._build_tree_panel()
        self._build_layout_panel()
        if self.tree_panel is not None:
            self.tree_panel.pack(fill=tk.BOTH, expand=True)

        right_frame = tk.Frame(paned, bg=self.BG_PANEL)
        paned.add(right_frame, weight=42)

        tk.Label(
            right_frame,
            text="INSPECTOR & DOCUMENTATION",
            bg=self.BG_PANEL,
            fg=self.FG_KEY,
            anchor=tk.W,
            padx=10,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        ).pack(fill=tk.X)

        self.path_label = tk.Label(
            right_frame,
            text="",
            bg="#2d2d30",
            fg="#ffffff",
            anchor=tk.W,
            padx=10,
            pady=4,
            font=("Consolas", 9),
        )
        self.path_label.pack(fill=tk.X, padx=8, pady=(4, 6))

        self.cell_box = tk.LabelFrame(
            right_frame,
            text="Selected Cell Fields",
            bg=self.BG_PANEL,
            fg=self.FG_TEXT,
            padx=8,
            pady=6,
            font=("Segoe UI", 9, "bold"),
        )

        self.editor_box = tk.LabelFrame(
            right_frame,
            text="Value Editor (Auto-saves as you edit)",
            bg=self.BG_PANEL,
            fg=self.FG_TEXT,
            padx=10,
            pady=8,
            font=("Segoe UI", 9, "bold"),
        )
        self.editor_box.pack(fill=tk.X, padx=8, pady=(0, 8))

        doc_box = tk.LabelFrame(
            right_frame,
            text="Field Documentation",
            bg=self.BG_PANEL,
            fg=self.FG_TEXT,
            padx=6,
            pady=6,
            font=("Segoe UI", 9, "bold"),
        )
        doc_box.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        self.doc_text = tk.Text(
            doc_box,
            wrap=tk.WORD,
            bg=self.BG_DARK,
            fg=self.FG_TEXT,
            relief=tk.FLAT,
            font=("Segoe UI", 10),
            padx=8,
            pady=8,
            state=tk.DISABLED,
        )
        doc_scroll = ttk.Scrollbar(doc_box, orient=tk.VERTICAL, command=self.doc_text.yview)
        self.doc_text.configure(yscrollcommand=doc_scroll.set)
        self.doc_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        doc_scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def _build_tree_panel(self) -> None:
        assert self.left_host is not None
        frame = tk.Frame(self.left_host, bg=self.BG_DARK)
        self.tree_panel = frame

        tk.Label(
            frame,
            text="LEVEL OBJECT TREE  (Right-click for options or Open in Popup)",
            bg=self.BG_PANEL,
            fg=self.FG_KEY,
            anchor=tk.W,
            padx=8,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        ).pack(fill=tk.X)

        tree_container = tk.Frame(frame, bg=self.BG_DARK)
        tree_container.pack(fill=tk.BOTH, expand=True)

        self.tree = ttk.Treeview(tree_container, show="tree", selectmode="browse")
        y_scroll = ttk.Scrollbar(tree_container, orient=tk.VERTICAL, command=self.tree.yview)
        x_scroll = ttk.Scrollbar(tree_container, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        tree_container.grid_rowconfigure(0, weight=1)
        tree_container.grid_columnconfigure(0, weight=1)

        self.configure_tree_tags(self.tree)

        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-3>", self._on_tree_right_click)
        self.tree.bind("<Button-2>", self._on_tree_right_click)
        self.tree.bind("<Delete>", self._on_tree_delete_key)

    def _build_layout_panel(self) -> None:
        assert self.left_host is not None
        frame = tk.Frame(self.left_host, bg=self.BG_DARK)
        self.layout_panel = frame

        tk.Label(
            frame,
            text="LAYOUT INSPECTOR  (Left-click cell = inspect, Right-click = focus / place)",
            bg=self.BG_PANEL,
            fg=self.FG_KEY,
            anchor=tk.W,
            padx=8,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        ).pack(fill=tk.X)

        split = ttk.PanedWindow(frame, orient=tk.VERTICAL)
        split.pack(fill=tk.BOTH, expand=True)

        grid_holder = tk.Frame(split, bg="#000000")
        split.add(grid_holder, weight=68)

        canvas = tk.Canvas(grid_holder, bg="#000000", highlightthickness=0, bd=0)
        gy_scroll = ttk.Scrollbar(grid_holder, orient=tk.VERTICAL, command=canvas.yview)
        gx_scroll = ttk.Scrollbar(grid_holder, orient=tk.HORIZONTAL, command=canvas.xview)
        canvas.configure(yscrollcommand=gy_scroll.set, xscrollcommand=gx_scroll.set)

        canvas.grid(row=0, column=0, sticky="nsew")
        gy_scroll.grid(row=0, column=1, sticky="ns")
        gx_scroll.grid(row=1, column=0, sticky="ew")
        grid_holder.grid_rowconfigure(0, weight=1)
        grid_holder.grid_columnconfigure(0, weight=1)

        canvas.bind("<Configure>", lambda _e: self._draw_layout_grid())
        canvas.bind("<Button-1>", self._on_layout_canvas_left_click)
        canvas.bind("<Button-3>", self._on_layout_canvas_right_click)
        canvas.bind("<Button-2>", self._on_layout_canvas_right_click)
        self.layout_canvas = canvas

        ascii_holder = tk.Frame(split, bg=self.BG_PANEL)
        split.add(ascii_holder, weight=32)

        tk.Label(
            ascii_holder,
            text="ASCII Rows (synced live):  . empty | S start | # wall | ! poison | $ box | A-Z group | V visit | ~ avoid | X end | C other | ? multi",
            bg="#2d2d30",
            fg=self.FG_MUTED,
            anchor=tk.W,
            padx=6,
            pady=3,
            font=("Segoe UI", 8),
        ).pack(fill=tk.X)

        text_wrap = tk.Frame(ascii_holder, bg=self.BG_DARK)
        text_wrap.pack(fill=tk.BOTH, expand=True)

        txt = tk.Text(
            text_wrap,
            wrap=tk.NONE,
            bg=self.BG_DARK,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Consolas", 11),
            padx=8,
            pady=6,
            undo=True,
        )
        ty_scroll = ttk.Scrollbar(text_wrap, orient=tk.VERTICAL, command=txt.yview)
        tx_scroll = ttk.Scrollbar(text_wrap, orient=tk.HORIZONTAL, command=txt.xview)
        txt.configure(yscrollcommand=ty_scroll.set, xscrollcommand=tx_scroll.set)

        txt.grid(row=0, column=0, sticky="nsew")
        ty_scroll.grid(row=0, column=1, sticky="ns")
        tx_scroll.grid(row=1, column=0, sticky="ew")
        text_wrap.grid_rowconfigure(0, weight=1)
        text_wrap.grid_columnconfigure(0, weight=1)

        txt.bind("<KeyRelease>", self._on_ascii_text_edited)
        self.layout_text = txt

    # -------------------------------------------------------------------------
    # Left panel switching (Tree View vs Layout View) & Focus routing
    # -------------------------------------------------------------------------

    def toggle_layout_view(self) -> None:
        new_mode = "layout" if self.left_mode == "tree" else "tree"
        self._set_left_mode(new_mode)

    def _set_left_mode(self, mode: str) -> None:
        if mode == self.left_mode:
            return
        self.left_mode = mode
        if self.tree_panel is not None:
            self.tree_panel.pack_forget()
        if self.layout_panel is not None:
            self.layout_panel.pack_forget()

        if mode == "layout":
            if self.layout_panel is not None:
                self.layout_panel.pack(fill=tk.BOTH, expand=True)
            self.layout_view_btn.configure(bg=self.ACCENT, fg="#ffffff")
            self.refresh_layout_view(update_ascii=True)
            if self.selected_cell is None:
                self.selected_cell = (0, 0)
            self._update_cell_inspector(self.selected_cell)
        else:
            if self.tree_panel is not None:
                self.tree_panel.pack(fill=tk.BOTH, expand=True)
            self.layout_view_btn.configure(bg="#3e3e42", fg=self.FG_TEXT)
            self.cell_box.pack_forget()
            self._update_right_panel(self.selected_path)

    def focus_target_path(self, target_path: tuple, force_main_tree: bool = False) -> None:
        """
        Switch focus to target_path.
        If target_path is present in an open detached popup (and not force_main_tree),
        focus inside the popup; otherwise focus inside the main Object Tree.
        """
        if not force_main_tree:
            for popup in self.popups:
                if popup.is_alive() and popup.contains_path(target_path):
                    if popup.select_and_reveal(target_path):
                        self.on_popup_node_selected(target_path)
                        return

        if self.left_mode != "tree":
            self._set_left_mode("tree")

        curr: tuple = ()
        for part in target_path:
            curr = curr + (part,)
            iid = self.path_to_iid.get(curr)
            if iid and self.tree.exists(iid):
                self.tree.item(iid, open=True)

        self.select_path(target_path)

        for popup in self.popups:
            if popup.is_alive() and popup.contains_path(target_path):
                popup.select_and_reveal(target_path)

    def open_popup_for_path(self, path: tuple) -> None:
        """Create a detached popup tree rooted at path."""
        for existing in self.popups:
            if existing.is_alive() and existing.root_path == path:
                existing.win.lift()
                return
        popup = TreePopupWindow(self, path)
        self.popups.append(popup)

    def on_popup_node_selected(self, path: tuple) -> None:
        prev_lvl = self._get_active_level_index()
        self.selected_path = path
        self._update_right_panel(path)
        self._sync_preview_pick_ui()
        self._schedule_preview_update()
        if self._get_active_level_index() != prev_lvl and self.left_mode == "layout":
            self.refresh_layout_view(update_ascii=True)

    # -------------------------------------------------------------------------
    # Tree rendering & shared popup sync
    # -------------------------------------------------------------------------

    def _collect_expanded_paths(self) -> set[tuple]:
        expanded: set[tuple] = set()
        for iid, path in self.iid_to_path.items():
            if self.tree.exists(iid) and self.tree.item(iid, "open"):
                expanded.add(path)
        return expanded

    def _format_node_key_label(self, path: tuple) -> str:
        if not path:
            return "levels"
        last = path[-1]
        if len(path) == 1 and isinstance(last, int):
            lvl = self.data[last] if 0 <= last < len(self.data) else None
            lvl_name = lvl.get("name") if isinstance(lvl, dict) and lvl.get("name") else f"Level {last + 1}"
            return f"[{last}] {lvl_name}"
        if isinstance(last, int):
            return f"[{last}]"
        return str(last)

    def _fmt_coord_preview(self, pair: Any) -> str:
        if isinstance(pair, list) and len(pair) == 2:
            a = "?" if pair[0] is None else str(pair[0])
            b = "?" if pair[1] is None else str(pair[1])
            return f"[{a}, {b}]"
        if isinstance(pair, dict) and "x" in pair and "y" in pair:
            a = "?" if pair["x"] is None else str(pair["x"])
            b = "?" if pair["y"] is None else str(pair["y"])
            return f"[{a}, {b}]"
        return str(pair)

    def _format_label_and_tag(self, key_label: str, val: Any) -> tuple[str, str]:
        if isinstance(val, dict):
            if "cols" in val and "rows" in val:
                c = "?" if val["cols"] is None else str(val["cols"])
                r = "?" if val["rows"] is None else str(val["rows"])
                return f"{key_label}: {c}x{r}", "container"
            if "cell" in val and "use_global_fill" in val:
                mode_tag = "global" if parse_bool(val.get("use_global_fill", True), True) else "local"
                return f"{key_label}: {self._fmt_coord_preview(val['cell'])} ({mode_tag})", "container"
            if "from" in val and "to" in val:
                f_val, t_val = val["from"], val["to"]
                if isinstance(f_val, (list, dict)) and isinstance(t_val, (list, dict)):
                    base = f"{key_label}: {self._fmt_coord_preview(f_val)}..{self._fmt_coord_preview(t_val)}"
                else:
                    fs = "?" if f_val is None else str(f_val)
                    ts = "?" if t_val is None else str(t_val)
                    base = f"{key_label}: {fs}..{ts}"
                if "use_global_fill" in val:
                    mode_tag = "global" if parse_bool(val.get("use_global_fill", True), True) else "local"
                    base = f"{base} [{mode_tag}]"
                return base, "container"
            summary = f"({val['check']})" if "check" in val and val["check"] else f"{{{len(val)}}}"
            return f"{key_label}: {summary}", "container"
        if isinstance(val, list):
            if len(val) == 2 and all(v is None or isinstance(v, (int, float)) for v in val):
                return f"{key_label}: {self._fmt_coord_preview(val)}", "container"
            return f"{key_label} [{len(val)}]", "container"
        if val is None or val == "":
            shown = '""' if val == "" else "(empty)"
            return f"{key_label}: {shown}", "empty"
        if isinstance(val, bool):
            return f"{key_label}: {'true' if val else 'false'}", "bool"
        if isinstance(val, (int, float)):
            return f"{key_label}: {val}", "num"
        return f"{key_label}: {val}", "str"

    def populate_tree_subtree(
        self,
        tree_widget: ttk.Treeview,
        parent_iid: str,
        path: tuple,
        val: Any,
        expand_paths: set[tuple],
        iid_map: dict[str, tuple],
        path_map: dict[tuple, str],
    ) -> None:
        """Recursively populate any Treeview (main or popup) starting at path."""
        key_label = self._format_node_key_label(path)
        text, tag = self._format_label_and_tag(key_label, val)
        is_open = path in expand_paths
        iid = tree_widget.insert(parent_iid, tk.END, text=text, open=is_open, tags=(tag,))
        iid_map[iid] = path
        path_map[path] = iid

        if isinstance(val, dict):
            for k, v in val.items():
                self.populate_tree_subtree(
                    tree_widget, iid, path + (k,), v, expand_paths, iid_map, path_map
                )
        elif isinstance(val, list):
            for idx, item in enumerate(val):
                self.populate_tree_subtree(
                    tree_widget, iid, path + (idx,), item, expand_paths, iid_map, path_map
                )

    def refresh_tree_labels_for_path(
        self,
        tree_widget: ttk.Treeview,
        path: tuple,
        path_map: dict[tuple, str],
    ) -> None:
        paths_to_update = [path]
        if len(path) == 2 and path[1] == "name":
            paths_to_update.append((path[0],))
        elif len(path) >= 2 and path[-1] == "check":
            paths_to_update.append(path[:-1])
        elif len(path) >= 3 and path[-1] in ("from", "to", "cell", "cols", "rows"):
            paths_to_update.append(path[:-1])

        val = get_value_at_path(self.data, path)
        if isinstance(val, dict):
            for k, child_v in val.items():
                child_p = path + (k,)
                paths_to_update.append(child_p)
                if isinstance(child_v, list):
                    for sub_i in range(len(child_v)):
                        paths_to_update.append(child_p + (sub_i,))
                elif isinstance(child_v, dict):
                    for sub_k in child_v.keys():
                        paths_to_update.append(child_p + (sub_k,))
        elif isinstance(val, list):
            for idx in range(len(val)):
                paths_to_update.append(path + (idx,))

        for target_path in paths_to_update:
            iid = path_map.get(target_path)
            if iid and tree_widget.exists(iid):
                node_val = get_value_at_path(self.data, target_path)
                key_label = self._format_node_key_label(target_path)
                text, tag = self._format_label_and_tag(key_label, node_val)
                tree_widget.item(iid, text=text, tags=(tag,))

    def _refresh_node_label_in_place(self, path: tuple) -> None:
        self.refresh_tree_labels_for_path(self.tree, path, self.path_to_iid)
        for popup in list(self.popups):
            popup.refresh_node_label(path)
        if self.left_mode == "layout":
            self.refresh_layout_view(update_ascii=True)

    def refresh_tree(self, expand_paths: set[tuple] | None = None) -> None:
        if expand_paths is None:
            expand_paths = self._collect_expanded_paths()

        self.tree.delete(*self.tree.get_children())
        self.iid_to_path.clear()
        self.path_to_iid.clear()

        for idx, lvl in enumerate(self.data):
            self.populate_tree_subtree(
                self.tree,
                "",
                (idx,),
                lvl,
                expand_paths,
                self.iid_to_path,
                self.path_to_iid,
            )

        for popup in list(self.popups):
            popup.refresh()

        if self.left_mode == "layout":
            self.refresh_layout_view(update_ascii=True)

    def select_path(self, path: tuple, lift_popups: bool = False) -> None:
        prev_lvl = self._get_active_level_index()
        self.selected_path = path
        iid = self.path_to_iid.get(path)
        if iid and self.tree.exists(iid):
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
        for popup in self.popups:
            if popup.is_alive() and popup.contains_path(path):
                popup.select_and_reveal(path, lift=lift_popups)
        self._update_right_panel(path)
        self._sync_preview_pick_ui()
        self._schedule_preview_update()
        if self._get_active_level_index() != prev_lvl and self.left_mode == "layout":
            self.refresh_layout_view(update_ascii=True)

    # -------------------------------------------------------------------------
    # Layout Inspector rendering & interaction
    # -------------------------------------------------------------------------

    def _get_level_letter_overrides(self, lvl_idx: int) -> dict[int, str]:
        return self.letter_overrides_by_level.setdefault(lvl_idx, {})

    def refresh_layout_view(self, update_ascii: bool = True) -> None:
        if not self.data:
            return
        idx = self._get_active_level_index()
        raw_level = self.data[idx]
        if not isinstance(raw_level, dict):
            return

        overrides = self._get_level_letter_overrides(idx)
        snap = inspect_level_data(raw_level, level_idx=idx, letter_overrides=overrides)
        self.layout_snapshot = snap

        if update_ascii and self.layout_text is not None:
            self._suppress_ascii_sync = True
            try:
                content = "\n".join(snap.lines)
                current_text = self.layout_text.get("1.0", "end-1c")
                if current_text != content:
                    self.layout_text.delete("1.0", tk.END)
                    self.layout_text.insert("1.0", content)
            finally:
                self._suppress_ascii_sync = False

        self._draw_layout_grid()
        if self.left_mode == "layout" and self.selected_cell is not None:
            self._update_cell_inspector(self.selected_cell, preserve_editor=True)

    def _draw_layout_grid(self) -> None:
        canvas = self.layout_canvas
        snap = self.layout_snapshot
        if canvas is None or snap is None:
            return

        canvas.delete("all")
        cols, rows = snap.cols, snap.rows
        cw = max(240, canvas.winfo_width())
        ch = max(200, canvas.winfo_height())

        pad = 16
        gap = 8
        avail_w = max(60, cw - 2 * pad)
        avail_h = max(60, ch - 2 * pad)

        raw_tile = min((avail_w - (cols - 1) * gap) // cols, (avail_h - (rows - 1) * gap) // rows)
        tile = max(26, min(56, raw_tile))
        gap = max(5, tile // 6)
        step = tile + gap

        total_grid_w = cols * tile + (cols - 1) * gap
        total_grid_h = rows * tile + (rows - 1) * gap
        origin_x = max(pad, (cw - total_grid_w) // 2)
        origin_y = max(pad, (ch - total_grid_h) // 2)

        self.layout_grid_meta = {
            "origin_x": origin_x,
            "origin_y": origin_y,
            "tile": tile,
            "step": step,
            "cols": cols,
            "rows": rows,
        }

        scroll_w = max(cw, origin_x * 2 + total_grid_w)
        scroll_h = max(ch, origin_y * 2 + total_grid_h)
        canvas.configure(scrollregion=(0, 0, scroll_w, scroll_h))

        line_w = max(5, tile // 5)
        for positions in snap.group_cells.values():
            for gx, gy in positions:
                cx1 = origin_x + gx * step + tile // 2
                cy1 = origin_y + gy * step + tile // 2
                if (gx + 1, gy) in positions:
                    cx2 = origin_x + (gx + 1) * step + tile // 2
                    canvas.create_line(cx1, cy1, cx2, cy1, fill="#ff8c00", width=line_w)
                if (gx, gy + 1) in positions:
                    cy2 = origin_y + (gy + 1) * step + tile // 2
                    canvas.create_line(cx1, cy1, cx1, cy2, fill="#ff8c00", width=line_w)

        font_size = max(10, int(tile * 0.48))
        tile_font = ("Consolas", font_size, "bold")
        for gy in range(rows):
            for gx in range(cols):
                x0 = origin_x + gx * step
                y0 = origin_y + gy * step
                x1 = x0 + tile
                y1 = y0 + tile

                sym = snap.cell_symbol.get((gx, gy), ".")
                is_selected = self.selected_cell == (gx, gy)
                fill_color = "#4a4a4a" if is_selected else "#3c3c3c"
                outline_color = "#ff8c00" if is_selected else "#505050"
                outline_w = 2 if is_selected else 1

                canvas.create_rectangle(
                    x0, y0, x1, y1,
                    fill=fill_color,
                    outline=outline_color,
                    width=outline_w,
                )

                if sym != ".":
                    txt_color = self.SYMBOL_COLORS.get(sym, "#ffffff")
                    canvas.create_text(
                        (x0 + x1) // 2,
                        (y0 + y1) // 2,
                        text=sym,
                        fill=txt_color,
                        font=tile_font,
                    )

    def _hit_test_layout_cell(self, event_x: int, event_y: int) -> tuple[int, int] | None:
        canvas = self.layout_canvas
        meta = self.layout_grid_meta
        if canvas is None or not meta:
            return None

        cx = canvas.canvasx(event_x)
        cy = canvas.canvasy(event_y)
        ox = meta["origin_x"]
        oy = meta["origin_y"]
        tile = meta["tile"]
        step = meta["step"]
        cols = meta["cols"]
        rows = meta["rows"]

        rx = cx - ox
        ry = cy - oy
        if rx < 0 or ry < 0:
            return None

        gx = int(rx // step)
        gy = int(ry // step)
        if not (0 <= gx < cols and 0 <= gy < rows):
            return None

        if (rx % step) <= tile and (ry % step) <= tile:
            return (gx, gy)
        return None

    def _on_layout_canvas_left_click(self, event) -> None:
        pos = self._hit_test_layout_cell(event.x, event.y)
        if pos is None:
            return
        self.selected_cell = pos
        self._draw_layout_grid()
        self._update_cell_inspector(pos, preserve_editor=False)

    def _on_layout_canvas_right_click(self, event) -> None:
        pos = self._hit_test_layout_cell(event.x, event.y)
        if pos is None:
            return
        self.selected_cell = pos
        self._draw_layout_grid()
        self._update_cell_inspector(pos, preserve_editor=True)

        menu = self._build_cell_context_menu(pos)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _build_cell_context_menu(self, pos: tuple[int, int]) -> tk.Menu:
        menu = tk.Menu(self.root, tearoff=0)
        snap = self.layout_snapshot
        entries = snap.cell_entries.get(pos, []) if snap else []

        if entries:
            for entry in entries:
                has_popup = any(p.is_alive() and p.contains_path(entry.tree_path) for p in self.popups)
                target_label = "Focus in Popup" if has_popup else "Focus in Object Tree"
                menu.add_command(
                    label=f"{target_label}: {entry.label}",
                    command=lambda p=entry.tree_path: self.focus_target_path(p),
                )
                if entry.focus_properties:
                    prop_menu = tk.Menu(menu, tearoff=0)
                    for prop in entry.focus_properties:
                        prop_path = entry.tree_path + (prop,)
                        prop_menu.add_command(
                            label=f"Focus '{prop}'",
                            command=lambda pp=prop_path: self.focus_target_path(pp),
                        )
                    menu.add_cascade(label=f"Focus property of {entry.label}", menu=prop_menu)
                if has_popup:
                    menu.add_command(
                        label=f"Show in Main Tree: {entry.label}",
                        command=lambda p=entry.tree_path: self.focus_target_path(p, force_main_tree=True),
                    )
            menu.add_separator()

        place_menu = tk.Menu(menu, tearoff=0)
        place_items = [
            ("Start (S)", "S"),
            ("Wall (#)", "#"),
            ("Poison (!)", "!"),
            ("Box ($)", "$"),
            ("Visit condition (V)", "V"),
            ("Avoid condition (~)", "~"),
            ("End Here (X)", "X"),
            ("Other condition (C)", "C"),
        ]
        for label, sym in place_items:
            place_menu.add_command(
                label=f"Replace cell with {label}",
                command=lambda s=sym: self._layout_place_symbol(pos, s, replace=True),
            )
        menu.add_cascade(label="Replace cell with", menu=place_menu)

        add_menu = tk.Menu(menu, tearoff=0)
        for label, sym in place_items:
            add_menu.add_command(
                label=f"Add {label} (stack)",
                command=lambda s=sym: self._layout_place_symbol(pos, s, replace=False),
            )
        menu.add_cascade(label="Add entity to cell (overlap '?')", menu=add_menu)

        group_menu = tk.Menu(menu, tearoff=0)
        used_letters = set(snap.group_letters.values()) if snap else set()
        for existing_letter in sorted(used_letters):
            group_menu.add_command(
                label=f"Add to group '{existing_letter}'",
                command=lambda l=existing_letter: self._layout_place_symbol(pos, l, replace=True),
            )
        next_letter = next((ch for ch in GROUP_LETTERS if ch not in used_letters), "A")
        group_menu.add_command(
            label=f"New connected group '{next_letter}'",
            command=lambda l=next_letter: self._layout_place_symbol(pos, l, replace=True),
        )
        menu.add_cascade(label="Connected box group", menu=group_menu)

        if entries:
            menu.add_separator()
            menu.add_command(
                label=f"Clear cell ({pos[0]}, {pos[1]})",
                command=lambda: self._layout_clear_cell(pos),
            )

        return menu

    def _layout_place_symbol(self, pos: tuple[int, int], sym: str, replace: bool) -> None:
        idx = self._get_active_level_index()
        if not (0 <= idx < len(self.data)):
            return
        overrides = self._get_level_letter_overrides(idx)
        set_cell_symbol(self.data[idx], pos, sym, replace_existing=replace, letter_overrides=overrides)
        self.refresh_tree()
        self._schedule_preview_update()
        self._update_cell_inspector(pos, preserve_editor=False)

    def _layout_clear_cell(self, pos: tuple[int, int]) -> None:
        idx = self._get_active_level_index()
        if not (0 <= idx < len(self.data)):
            return
        overrides = self._get_level_letter_overrides(idx)
        clear_cell_entities(self.data[idx], pos, letter_overrides=overrides)
        self.refresh_tree()
        self._schedule_preview_update()
        self._update_cell_inspector(pos, preserve_editor=False)

    def _on_ascii_text_edited(self, _event=None) -> None:
        if self._suppress_ascii_sync or self.layout_text is None:
            return
        if self._ascii_after_id is not None:
            try:
                self.root.after_cancel(self._ascii_after_id)
            except Exception:
                pass
        self._ascii_after_id = self.root.after(150, self._commit_ascii_text)

    def _commit_ascii_text(self) -> None:
        self._ascii_after_id = None
        if self.layout_text is None or not self.data:
            return
        idx = self._get_active_level_index()
        raw_level = self.data[idx]
        if not isinstance(raw_level, dict):
            return

        raw_text = self.layout_text.get("1.0", "end-1c")
        lines = raw_text.split("\n")
        overrides = self._get_level_letter_overrides(idx)
        apply_ascii_lines_to_level(raw_level, lines, letter_overrides=overrides)

        expanded = self._collect_expanded_paths()
        self.tree.delete(*self.tree.get_children())
        self.iid_to_path.clear()
        self.path_to_iid.clear()
        for l_idx, lvl in enumerate(self.data):
            self.populate_tree_subtree(
                self.tree, "", (l_idx,), lvl, expanded, self.iid_to_path, self.path_to_iid
            )
        for popup in list(self.popups):
            popup.refresh()
        self.refresh_layout_view(update_ascii=False)
        self._schedule_preview_update()

    def _update_cell_inspector(self, pos: tuple[int, int], preserve_editor: bool = False) -> None:
        if self.left_mode != "layout":
            return

        self.cell_box.pack_forget()
        self.cell_box.pack(fill=tk.X, padx=8, pady=(0, 8), before=self.editor_box)

        for child in self.cell_box.winfo_children():
            child.destroy()

        snap = self.layout_snapshot
        entries: list[CellEntityRef] = snap.cell_entries.get(pos, []) if snap else []
        sym = snap.cell_symbol.get(pos, ".") if snap else "."

        self.cell_box.configure(text=f"Cell ({pos[0]}, {pos[1]})  [symbol: '{sym}']")

        if not entries:
            tk.Label(
                self.cell_box,
                text="Empty cell. Choose a quick action or right-click the tile.",
                bg=self.BG_PANEL,
                fg=self.FG_MUTED,
                font=("Segoe UI", 9),
                anchor=tk.W,
            ).pack(fill=tk.X)
        else:
            for entry in entries:
                row = tk.Frame(self.cell_box, bg="#2d2d30", pady=3, padx=6)
                row.pack(fill=tk.X, pady=2)

                tk.Label(
                    row,
                    text=f"[{entry.symbol}] {entry.label}",
                    bg="#2d2d30",
                    fg="#ffffff",
                    font=("Consolas", 9),
                    anchor=tk.W,
                ).pack(side=tk.LEFT, fill=tk.X, expand=True)

                tk.Button(
                    row,
                    text="Edit",
                    command=lambda p=entry.tree_path: self._inspect_path_in_place(p),
                    bg=self.ACCENT,
                    fg="#ffffff",
                    relief=tk.FLAT,
                    font=("Segoe UI", 8),
                    padx=6,
                ).pack(side=tk.LEFT, padx=2)

                tk.Button(
                    row,
                    text="Focus",
                    command=lambda p=entry.tree_path: self.focus_target_path(p),
                    bg="#3e3e42",
                    fg=self.FG_TEXT,
                    relief=tk.FLAT,
                    font=("Segoe UI", 8),
                    padx=6,
                ).pack(side=tk.LEFT, padx=2)

        qrow = tk.Frame(self.cell_box, bg=self.BG_PANEL)
        qrow.pack(fill=tk.X, pady=(6, 0))
        tk.Label(qrow, text="Set:", bg=self.BG_PANEL, fg=self.FG_MUTED, font=("Segoe UI", 8)).pack(
            side=tk.LEFT, padx=(0, 4)
        )
        for q_sym in ("S", "#", "!", "$", "A", "V", "~", "X", "C"):
            tk.Button(
                qrow,
                text=q_sym,
                command=lambda s=q_sym: self._layout_place_symbol(pos, s, replace=True),
                bg="#3e3e42",
                fg=self.SYMBOL_COLORS.get(q_sym, "#ffffff"),
                relief=tk.FLAT,
                font=("Consolas", 9, "bold"),
                width=2,
            ).pack(side=tk.LEFT, padx=1)
        tk.Button(
            qrow,
            text="Clear",
            command=lambda: self._layout_clear_cell(pos),
            bg="#8b2626",
            fg="#ffffff",
            relief=tk.FLAT,
            font=("Segoe UI", 8),
            padx=6,
        ).pack(side=tk.RIGHT)

        if not preserve_editor:
            if len(entries) >= 1:
                self._inspect_path_in_place(entries[0].tree_path)
            else:
                self._inspect_path_in_place((self._get_active_level_index(),))

    def _inspect_path_in_place(self, path: tuple) -> None:
        self.selected_path = path
        self._update_right_panel(path)
        self._sync_preview_pick_ui()
        self._schedule_preview_update()

    # -------------------------------------------------------------------------
    # Right panel: uniform auto-saving editors & documentation
    # -------------------------------------------------------------------------

    def _on_tree_select(self, _event) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        path = self.iid_to_path.get(sel[0])
        if path is not None:
            prev_lvl = self._get_active_level_index()
            self.selected_path = path
            self._update_right_panel(path)
            self._sync_preview_pick_ui()
            self._schedule_preview_update()
            if self._get_active_level_index() != prev_lvl and self.left_mode == "layout":
                self.refresh_layout_view(update_ascii=True)

    def format_path_breadcrumb(self, path: tuple) -> str:
        if not path:
            return "levels"
        parts = ["levels"]
        for p in path:
            if isinstance(p, int):
                parts.append(f"[{p}]")
            else:
                parts.append(f".{p}")
        return "".join(parts)

    def _update_right_panel(self, path: tuple) -> None:
        self.path_label.configure(text=self.format_path_breadcrumb(path))

        doc = format_spec_documentation(self.data, path)
        self.doc_text.configure(state=tk.NORMAL)
        self.doc_text.delete("1.0", tk.END)
        self.doc_text.insert("1.0", doc)
        self.doc_text.configure(state=tk.DISABLED)

        for child in self.editor_box.winfo_children():
            child.destroy()

        val = get_value_at_path(self.data, path)
        spec = resolve_node_spec(self.data, path)

        if spec.value_type == "bool":
            self._build_bool_editor(path, val)
        elif spec.value_type == "sides":
            self._build_sides_editor(path, val)
        elif spec.value_type == "enum":
            self._build_enum_editor(path, val, spec)
        elif spec.value_type == "coord" and isinstance(val, (list, dict)):
            self._build_coord_editor(path, val)
        elif spec.value_type == "grid_size" and isinstance(val, (list, dict)):
            self._build_grid_size_editor(path, val)
        elif spec.value_type == "int_range" and isinstance(val, (list, dict)):
            self._build_int_range_editor(path, val)
        elif spec.value_type == "rect" and isinstance(val, dict) and ("from" in val and "to" in val):
            self._build_rect_editor(path, val)
            if get_missing_optional_fields(self.data, path):
                self._build_dict_editor(path, val)
        elif isinstance(val, list):
            self._build_list_editor(path, val)
        elif isinstance(val, dict):
            self._build_dict_editor(path, val)
        else:
            self._build_scalar_editor(path, val, spec)

        if self._can_delete_path(path):
            action_row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
            action_row.pack(fill=tk.X, pady=(8, 0))
            del_label = "Delete Field" if isinstance(path[-1], str) else "Delete Item"
            tk.Button(
                action_row,
                text=del_label,
                command=lambda p=path: self.delete_node(p),
                bg="#8b2626",
                fg="#ffffff",
                activebackground="#a83232",
                activeforeground="#ffffff",
                relief=tk.FLAT,
                padx=10,
                pady=3,
                font=("Segoe UI", 9),
            ).pack(side=tk.RIGHT)

    def _can_delete_path(self, path: tuple) -> bool:
        """Return True if the node at path can be safely removed."""
        if not path:
            return False
        if isinstance(path[-1], str):
            if len(path) < 2:
                return False
            parent_val = get_value_at_path(self.data, path[:-1])
            if isinstance(parent_val, dict) and path[-1] == "use_global_fill":
                return False
            if isinstance(parent_val, dict) and path[-1] == "cell" and "use_global_fill" in parent_val:
                return False
            return True
        if isinstance(path[-1], int):
            parent_path = path[:-1]
            if parent_path and resolve_node_spec(self.data, parent_path).value_type in (
                "coord",
                "grid_size",
                "int_range",
            ):
                return False
            parent_list = self.data if parent_path == () else get_value_at_path(self.data, parent_path)
            if not isinstance(parent_list, list):
                return False
            if parent_path == () and len(parent_list) <= 1:
                return False
            return 0 <= path[-1] < len(parent_list)
        return False

    def delete_node(self, path: tuple) -> None:
        """Delete a dict field or list item at path."""
        if not self._can_delete_path(path):
            return
        if isinstance(path[-1], str):
            self._remove_dict_field(path[:-1], path[-1])
        elif isinstance(path[-1], int):
            self._delete_list_item(path[:-1], path[-1])

    def _on_tree_delete_key(self, _event) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        path = self.iid_to_path.get(sel[0])
        if path is not None:
            self.delete_node(path)

    def _commit_inline_value(self, path: tuple, new_val: Any) -> None:
        """Auto-save value in memory, update tree/popup labels in-place, and refresh preview."""
        set_value_at_path(self.data, path, new_val)
        self._refresh_node_label_in_place(path)
        self._schedule_preview_update()

    def _apply_change(
        self,
        path: tuple,
        new_val: Any,
        extra_expand: tuple | None = None,
        focus_path: tuple | None = None,
        lift_popups: bool = False,
    ) -> None:
        """Apply structural/non-typing value change and refresh panels + preview."""
        if path and path[-1] == "use_global_fill" and isinstance(new_val, bool):
            self._apply_use_global_fill_toggle(path, new_val)
            return

        expanded = self._collect_expanded_paths()
        if extra_expand is not None:
            expanded.add(extra_expand)
        set_value_at_path(self.data, path, new_val)
        self.refresh_tree(expand_paths=expanded)
        self.select_path(focus_path if focus_path is not None else path, lift_popups=lift_popups)
        self._schedule_preview_update()

    def _apply_use_global_fill_toggle(self, path: tuple, use_global: bool) -> None:
        """Toggle use_global_fill and remove/restore local sides, blocks, box_blocks."""
        parent_path = path[:-1]
        parent_dict = get_value_at_path(self.data, parent_path)
        if not isinstance(parent_dict, dict):
            return

        expanded = self._collect_expanded_paths()
        parent_dict["use_global_fill"] = use_global

        if use_global:
            for local_key in ("sides", "blocks", "block", "type", "box_blocks", "box_type"):
                parent_dict.pop(local_key, None)
        else:
            barrier = get_value_at_path(self.data, path[:3]) if len(path) >= 3 else None
            default_sides = (
                copy.deepcopy(barrier.get("sides", ["up", "down", "left", "right"]))
                if isinstance(barrier, dict)
                else ["up", "down", "left", "right"]
            )
            default_blocks = (
                barrier.get("blocks", barrier.get("block", barrier.get("type", "both")))
                if isinstance(barrier, dict)
                else "both"
            )
            default_box_blocks = (
                barrier.get("box_blocks", barrier.get("box_type", "both"))
                if isinstance(barrier, dict)
                else "both"
            )
            if "sides" not in parent_dict:
                parent_dict["sides"] = default_sides
            if "blocks" not in parent_dict and "block" not in parent_dict and "type" not in parent_dict:
                parent_dict["blocks"] = default_blocks
            if "box_blocks" not in parent_dict and "box_type" not in parent_dict:
                parent_dict["box_blocks"] = default_box_blocks
            expanded.add(parent_path)

        self.refresh_tree(expand_paths=expanded)
        self.select_path(path)
        self._schedule_preview_update()

    def _build_pair_editor(
        self,
        path: tuple,
        val: Any,
        label_a: str,
        label_b: str,
        key_a: str | int,
        key_b: str | int,
        is_dict_storage: bool,
        allow_clear: bool = True,
        pick_target_path: tuple | None = None,
    ) -> None:
        """Shared inline 2-integer auto-saving editor used by coord, grid_size, and int_range."""
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X, pady=(0, 2))

        if isinstance(val, dict):
            raw_a = val.get(key_a)
            raw_b = val.get(key_b)
        elif isinstance(val, list):
            raw_a = val[0] if len(val) > 0 else None
            raw_b = val[1] if len(val) > 1 else None
        else:
            raw_a, raw_b = None, None

        var_a = tk.StringVar(value="" if raw_a is None else str(raw_a))
        var_b = tk.StringVar(value="" if raw_b is None else str(raw_b))
        err_var = tk.StringVar(value="")

        tk.Label(row, text=f"{label_a}:", bg=self.BG_PANEL, fg=self.FG_TEXT).pack(side=tk.LEFT)
        tk.Entry(
            row,
            textvariable=var_a,
            width=6,
            bg=self.BG_INPUT,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Consolas", 10),
        ).pack(side=tk.LEFT, padx=(4, 10), ipady=3)

        tk.Label(row, text=f"{label_b}:", bg=self.BG_PANEL, fg=self.FG_TEXT).pack(side=tk.LEFT)
        tk.Entry(
            row,
            textvariable=var_b,
            width=6,
            bg=self.BG_INPUT,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Consolas", 10),
        ).pack(side=tk.LEFT, padx=(4, 10), ipady=3)

        def parse_axis(raw: str) -> tuple[bool, int | None]:
            s = raw.strip()
            if s == "":
                return (True, None)
            try:
                return (True, int(s))
            except ValueError:
                return (False, None)

        def on_pair_write(*_args) -> None:
            ok_a, na = parse_axis(var_a.get())
            ok_b, nb = parse_axis(var_b.get())
            if not ok_a or not ok_b:
                err_var.set(f"{label_a} and {label_b} must be integers")
                return
            err_var.set("")
            target = get_value_at_path(self.data, path)
            if isinstance(target, dict) or is_dict_storage:
                if isinstance(target, dict):
                    target[key_a] = na
                    target[key_b] = nb
                    self._refresh_node_label_in_place(path)
                    self._schedule_preview_update()
                else:
                    self._commit_inline_value(path, {key_a: na, key_b: nb})
            else:
                self._commit_inline_value(path, [na, nb])

        var_a.trace_add("write", on_pair_write)
        var_b.trace_add("write", on_pair_write)

        if allow_clear:
            def clear_pair() -> None:
                var_a.set("")
                var_b.set("")

            tk.Button(
                row,
                text="Clear",
                command=clear_pair,
                bg="#444444",
                fg=self.FG_TEXT,
                relief=tk.FLAT,
                padx=8,
            ).pack(side=tk.LEFT)

        if pick_target_path is not None:
            tk.Button(
                row,
                text="Pick",
                command=lambda p=pick_target_path: self.focus_target_path(p),
                bg=self.ACCENT,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=8,
            ).pack(side=tk.LEFT, padx=(6, 0))

        tk.Label(
            self.editor_box,
            textvariable=err_var,
            bg=self.BG_PANEL,
            fg=self.FG_ERROR,
            font=("Segoe UI", 8),
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(2, 0))

    def _build_coord_editor(self, path: tuple, val: Any) -> None:
        if isinstance(val, dict):
            self._build_pair_editor(path, val, "X", "Y", "x", "y", is_dict_storage=True)
        else:
            self._build_pair_editor(path, val, "X", "Y", 0, 1, is_dict_storage=False)

    def _build_grid_size_editor(self, path: tuple, val: Any) -> None:
        if isinstance(val, dict):
            self._build_pair_editor(path, val, "Cols", "Rows", "cols", "rows", is_dict_storage=True)
        else:
            self._build_pair_editor(path, val, "Cols", "Rows", 0, 1, is_dict_storage=False)

    def _build_int_range_editor(self, path: tuple, val: Any) -> None:
        if isinstance(val, dict):
            self._build_pair_editor(path, val, "From", "To", "from", "to", is_dict_storage=True)
        else:
            self._build_pair_editor(path, val, "From", "To", 0, 1, is_dict_storage=False)

    def _build_rect_editor(self, path: tuple, val: dict) -> None:
        """Inline 4-number editor (From X/Y, To X/Y) for rectangle areas and crops."""
        self._build_pair_editor(
            path + ("from",),
            val.get("from"),
            "From X",
            "From Y",
            0,
            1,
            is_dict_storage=isinstance(val.get("from"), dict),
            allow_clear=True,
            pick_target_path=path + ("from",),
        )
        self._build_pair_editor(
            path + ("to",),
            val.get("to"),
            "To X",
            "To Y",
            0,
            1,
            is_dict_storage=isinstance(val.get("to"), dict),
            allow_clear=True,
            pick_target_path=path + ("to",),
        )

        key = path[-1] if path and isinstance(path[-1], str) else ""
        if key in ("crop", "crops", "area", "areas"):
            multi_row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
            multi_row.pack(fill=tk.X, pady=(4, 2))
            tk.Button(
                multi_row,
                text="+ Add Another Range",
                command=lambda p=path: self._convert_rect_to_list(p, add_cell=False),
                bg=self.ACCENT,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=8,
                pady=3,
                font=("Segoe UI", 9),
            ).pack(side=tk.LEFT)
            if key in ("crop", "crops"):
                tk.Button(
                    multi_row,
                    text="+ Add Cell",
                    command=lambda p=path: self._convert_rect_to_list(p, add_cell=True),
                    bg="#3e3e42",
                    fg=self.FG_TEXT,
                    relief=tk.FLAT,
                    padx=8,
                    pady=3,
                    font=("Segoe UI", 9),
                ).pack(side=tk.LEFT, padx=(6, 0))

    def _build_scalar_editor(self, path: tuple, val: Any, spec) -> None:
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X)

        entry_var = tk.StringVar(value="" if val is None else str(val))
        err_var = tk.StringVar(value="")

        entry = tk.Entry(
            row,
            textvariable=entry_var,
            bg=self.BG_INPUT,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Consolas", 10),
        )
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=4)

        def on_write(*_args) -> None:
            raw = entry_var.get()
            if spec.value_type == "int":
                stripped = raw.strip()
                if stripped == "":
                    err_var.set("")
                    self._commit_inline_value(path, None)
                    return
                try:
                    parsed = int(stripped)
                except ValueError:
                    err_var.set("Enter a valid integer (not yet applied)")
                    return
                err_var.set("")
                self._commit_inline_value(path, parsed)
            else:
                err_var.set("")
                self._commit_inline_value(path, raw)

        entry_var.trace_add("write", on_write)

        tk.Button(
            row,
            text="Clear",
            command=lambda: entry_var.set(""),
            bg="#444444",
            fg=self.FG_TEXT,
            relief=tk.FLAT,
            padx=8,
        ).pack(side=tk.LEFT, padx=(6, 0))

        tk.Label(
            self.editor_box,
            textvariable=err_var,
            bg=self.BG_PANEL,
            fg=self.FG_ERROR,
            font=("Segoe UI", 8),
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(2, 0))

        if spec.enum_options:
            presets_row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
            presets_row.pack(fill=tk.X, pady=(4, 0))
            tk.Label(
                presets_row,
                text="Quick examples:",
                bg=self.BG_PANEL,
                fg=self.FG_MUTED,
                font=("Segoe UI", 8),
            ).pack(side=tk.LEFT, padx=(0, 4))
            for opt_val, _ in spec.enum_options:
                tk.Button(
                    presets_row,
                    text=opt_val,
                    command=lambda v=opt_val: entry_var.set(v),
                    bg="#3e3e42",
                    fg=self.FG_TEXT,
                    relief=tk.FLAT,
                    font=("Consolas", 8),
                    padx=6,
                ).pack(side=tk.LEFT, padx=2)

    def _build_enum_editor(self, path: tuple, val: Any, spec) -> None:
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X)

        options = [opt for opt, _ in spec.enum_options]
        combo_var = tk.StringVar(value="" if val is None else str(val))
        combo = ttk.Combobox(row, textvariable=combo_var, values=options, state="readonly")
        combo.pack(side=tk.LEFT, fill=tk.X, expand=True)

        def on_selected(_evt=None) -> None:
            chosen = combo_var.get()
            parent = get_value_at_path(self.data, path[:-1])
            if path and path[-1] == "check" and isinstance(parent, dict):
                self._apply_condition_check_template(path[:-1], chosen)
            else:
                self._apply_change(path, chosen)

        combo.bind("<<ComboboxSelected>>", on_selected)

        tk.Button(
            row,
            text="Clear",
            command=lambda: self._apply_change(path, ""),
            bg="#444444",
            fg=self.FG_TEXT,
            relief=tk.FLAT,
            padx=8,
        ).pack(side=tk.LEFT, padx=(6, 0))

    def _build_bool_editor(self, path: tuple, val: Any) -> None:
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X)
        for label, target in (("True", True), ("False", False)):
            active = val is target
            tk.Button(
                row,
                text=label,
                command=lambda t=target: self._apply_change(path, t),
                bg=self.ACCENT if active else "#3e3e42",
                fg="#ffffff" if active else self.FG_TEXT,
                relief=tk.FLAT,
                padx=12,
                pady=4,
            ).pack(side=tk.LEFT, padx=3)

    def _build_sides_editor(self, path: tuple, val: Any) -> None:
        current = set(parse_sides(val, default_all=False)) if val else set()
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X)

        vars_map: dict[str, tk.BooleanVar] = {}

        def sync() -> None:
            ordered = [s for s in ALL_SIDES if vars_map[s].get()]
            self._apply_change(path, ordered, extra_expand=path)

        for side in ALL_SIDES:
            var = tk.BooleanVar(value=side in current)
            vars_map[side] = var
            tk.Checkbutton(
                row,
                text=side,
                variable=var,
                command=sync,
                bg=self.BG_PANEL,
                fg=self.FG_TEXT,
                selectcolor=self.BG_DARK,
                activebackground=self.BG_PANEL,
                activeforeground=self.FG_TEXT,
            ).pack(side=tk.LEFT, padx=4)

        tk.Button(
            row,
            text="All",
            command=lambda: self._apply_change(path, list(ALL_SIDES), extra_expand=path),
            bg="#3e3e42",
            fg=self.FG_TEXT,
            relief=tk.FLAT,
            padx=8,
        ).pack(side=tk.LEFT, padx=(8, 2))
        tk.Button(
            row,
            text="None",
            command=lambda: self._apply_change(path, [], extra_expand=path),
            bg="#3e3e42",
            fg=self.FG_TEXT,
            relief=tk.FLAT,
            padx=8,
        ).pack(side=tk.LEFT, padx=2)

    def _build_list_editor(self, path: tuple, _val: list) -> None:
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X)

        key = path[-1] if path and isinstance(path[-1], str) else ""
        if key in ("conditions", "items"):
            check_var = tk.StringVar(value="visit")
            ttk.Combobox(
                row, textvariable=check_var, values=list(CONDITION_CHECKS), state="readonly", width=16
            ).pack(side=tk.LEFT)
            tk.Button(
                row,
                text="+ Add Condition",
                command=lambda: self._append_list_item(path, create_empty_condition(check_var.get())),
                bg=self.ACCENT,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=8,
            ).pack(side=tk.LEFT, padx=(6, 0))
        elif key in ("crop", "crops"):
            tk.Button(
                row,
                text="+ Add Range",
                command=lambda: self._append_list_item(
                    path, {"from": [None, None], "to": [None, None]}
                ),
                bg=self.ACCENT,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=10,
            ).pack(side=tk.LEFT)
            tk.Button(
                row,
                text="+ Add Cell",
                command=lambda: self._append_list_item(path, [None, None]),
                bg="#3e3e42",
                fg=self.FG_TEXT,
                relief=tk.FLAT,
                padx=10,
            ).pack(side=tk.LEFT, padx=(6, 0))
        elif key in ("area", "areas"):
            in_barrier = is_barrier_tree_path(path)
            tk.Button(
                row,
                text="+ Add Range",
                command=lambda: self._append_list_item(
                    path,
                    {"from": [None, None], "to": [None, None], "use_global_fill": True}
                    if in_barrier
                    else {"from": [None, None], "to": [None, None]},
                ),
                bg=self.ACCENT,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=10,
            ).pack(side=tk.LEFT)
        else:
            tk.Button(
                row,
                text="+ Add Item",
                command=lambda: self._append_default_list_item(path),
                bg=self.ACCENT,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=10,
            ).pack(side=tk.LEFT)

    def _build_dict_editor(self, path: tuple, _val: dict) -> None:
        missing = get_missing_optional_fields(self.data, path)
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X, pady=(4, 0))

        if missing:
            field_var = tk.StringVar(value=missing[0])
            ttk.Combobox(row, textvariable=field_var, values=missing, state="readonly", width=22).pack(
                side=tk.LEFT
            )
            tk.Button(
                row,
                text="+ Add Field",
                command=lambda: self._add_dict_field(path, field_var.get()),
                bg=self.ACCENT,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=8,
            ).pack(side=tk.LEFT, padx=(6, 0))
        else:
            tk.Label(
                row,
                text="All standard attributes are present. Expand or right-click child nodes.",
                bg=self.BG_PANEL,
                fg=self.FG_MUTED,
                font=("Segoe UI", 9),
            ).pack(side=tk.LEFT)

    # -------------------------------------------------------------------------
    # Right-click context menu driven by level_schema
    # -------------------------------------------------------------------------

    def _on_tree_right_click(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        path = self.iid_to_path.get(iid)
        if path is None:
            return
        self.selected_path = path
        self._update_right_panel(path)
        self._sync_preview_pick_ui()
        self._schedule_preview_update()

        menu = self.build_context_menu(path, in_popup=None)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def build_context_menu(self, path: tuple, in_popup: TreePopupWindow | None = None) -> tk.Menu:
        parent_widget = in_popup.win if in_popup is not None else self.root
        menu = tk.Menu(parent_widget, tearoff=0)
        val = get_value_at_path(self.data, path)
        spec = resolve_node_spec(self.data, path)

        if isinstance(val, (dict, list)):
            menu.add_command(
                label="Open in Popup Window",
                command=lambda p=path: self.open_popup_for_path(p),
            )
            menu.add_separator()

        if spec.enum_options:
            for opt_val, opt_desc in spec.enum_options:
                short_desc = opt_desc if len(opt_desc) <= 45 else opt_desc[:42] + "..."
                if path and path[-1] == "check":
                    menu.add_command(
                        label=f"Set '{opt_val}' — {short_desc}",
                        command=lambda v=opt_val: self._apply_condition_check_template(path[:-1], v),
                    )
                else:
                    menu.add_command(
                        label=f"Set '{opt_val}' — {short_desc}",
                        command=lambda v=opt_val: self._apply_change(path, v),
                    )
            menu.add_separator()

        if spec.value_type == "bool":
            menu.add_command(label="Set true", command=lambda: self._apply_change(path, True))
            menu.add_command(label="Set false", command=lambda: self._apply_change(path, False))
            menu.add_separator()

        if spec.value_type == "sides":
            current_sides = set(parse_sides(val, default_all=False)) if val else set()
            for side in ALL_SIDES:
                prefix = "✓ " if side in current_sides else "   "
                menu.add_command(
                    label=f"{prefix}Toggle '{side}'",
                    command=lambda s=side: self._toggle_side(path, s),
                )
            menu.add_command(
                label="Set all sides",
                command=lambda: self._apply_change(path, list(ALL_SIDES), extra_expand=path),
            )
            menu.add_command(
                label="Clear sides",
                command=lambda: self._apply_change(path, [], extra_expand=path),
            )
            menu.add_separator()

        if isinstance(val, dict) and "from" in val and "to" in val:
            key = path[-1] if path and isinstance(path[-1], str) else ""
            if key in ("crop", "crops", "area", "areas"):
                menu.add_command(
                    label="Convert to multi-range list (+ Add Range)",
                    command=lambda p=path: self._convert_rect_to_list(p, add_cell=False),
                )
                if key in ("crop", "crops"):
                    menu.add_command(
                        label="Convert to list (+ Add Cell)",
                        command=lambda p=path: self._convert_rect_to_list(p, add_cell=True),
                    )
                menu.add_separator()

        if isinstance(val, list):
            key = path[-1] if path and isinstance(path[-1], str) else ""
            if key in ("conditions", "items"):
                add_sub = tk.Menu(menu, tearoff=0)
                for chk in CONDITION_CHECKS:
                    add_sub.add_command(
                        label=f"Add '{chk}' condition",
                        command=lambda c=chk: self._append_list_item(path, create_empty_condition(c)),
                    )
                menu.add_cascade(label="Add condition", menu=add_sub)
            elif key in ("crop", "crops"):
                menu.add_command(
                    label="Add range ({from, to})",
                    command=lambda: self._append_list_item(
                        path, {"from": [None, None], "to": [None, None]}
                    ),
                )
                menu.add_command(
                    label="Add single cell ([x, y])",
                    command=lambda: self._append_list_item(path, [None, None]),
                )
            elif spec.value_type == "coord":
                menu.add_command(label="Set [0, 0]", command=lambda: self._apply_change(path, [0, 0]))
                menu.add_command(label="Clear coordinate", command=lambda: self._apply_change(path, [None, None]))
            else:
                menu.add_command(label="Add item", command=lambda: self._append_default_list_item(path))
            menu.add_separator()

        if isinstance(val, dict):
            missing = get_missing_optional_fields(self.data, path)
            if missing:
                add_field_menu = tk.Menu(menu, tearoff=0)
                for field_name in missing:
                    add_field_menu.add_command(
                        label=f"Add '{field_name}'",
                        command=lambda fn=field_name: self._add_dict_field(path, fn),
                    )
                menu.add_cascade(label="Add optional field", menu=add_field_menu)
                menu.add_separator()

        if path and isinstance(path[-1], int):
            parent_path = path[:-1]
            idx = path[-1]
            parent_list = self.data if parent_path == () else get_value_at_path(self.data, parent_path)
            is_fixed_pair = bool(parent_path) and resolve_node_spec(self.data, parent_path).value_type in (
                "coord",
                "grid_size",
                "int_range",
            )
            if (
                isinstance(parent_list, list)
                and not is_fixed_pair
                and not (parent_path == () and len(parent_list) <= 1)
            ):
                menu.add_command(label="Duplicate item", command=lambda: self._duplicate_list_item(parent_path, idx))
                if idx > 0:
                    menu.add_command(label="Move up", command=lambda: self._move_list_item(parent_path, idx, -1))
                if idx < len(parent_list) - 1:
                    menu.add_command(label="Move down", command=lambda: self._move_list_item(parent_path, idx, 1))
                menu.add_command(label="Delete item", command=lambda: self.delete_node(path))
                menu.add_separator()

        if len(path) >= 2 and isinstance(path[-1], str):
            menu.add_command(
                label="Clear value",
                command=lambda: self._clear_field(path, spec.value_type),
            )
            if self._can_delete_path(path):
                menu.add_command(
                    label="Delete field",
                    command=lambda: self.delete_node(path),
                )

        if len(path) == 1:
            menu.add_command(label="Add new level", command=lambda: self._append_list_item((), create_empty_level()))

        return menu

    # -------------------------------------------------------------------------
    # Data mutation helpers
    # -------------------------------------------------------------------------

    def _convert_rect_to_list(self, path: tuple, add_cell: bool = False) -> None:
        val = get_value_at_path(self.data, path)
        if not isinstance(val, dict):
            return
        in_barrier = is_barrier_tree_path(path) and path[-1] in ("area", "areas")
        new_item: Any
        if add_cell:
            new_item = [None, None]
        elif in_barrier:
            new_item = {"from": [None, None], "to": [None, None], "use_global_fill": True}
        else:
            new_item = {"from": [None, None], "to": [None, None]}

        new_list = [copy.deepcopy(val), new_item]
        expanded = self._collect_expanded_paths()
        expanded.add(path)
        new_item_path = path + (1,)
        expanded.add(new_item_path)
        set_value_at_path(self.data, path, new_list)
        self.refresh_tree(expand_paths=expanded)
        select_target = new_item_path if add_cell else new_item_path + ("from",)
        self.select_path(select_target)
        self._schedule_preview_update()

    def _apply_condition_check_template(self, cond_path: tuple, check_type: str) -> None:
        current = get_value_at_path(self.data, cond_path)
        template = create_empty_condition(check_type)
        if isinstance(current, dict) and "cells" in current and "cells" in template:
            if isinstance(current["cells"], dict):
                template["cells"] = current["cells"]
        expanded = self._collect_expanded_paths()
        expanded.add(cond_path)
        set_value_at_path(self.data, cond_path, template)
        self.refresh_tree(expand_paths=expanded)
        self.select_path(cond_path + ("check",))
        self._schedule_preview_update()

    def _toggle_side(self, path: tuple, side: str) -> None:
        val = get_value_at_path(self.data, path)
        current = set(parse_sides(val, default_all=False)) if val else set()
        if side in current:
            current.remove(side)
        else:
            current.add(side)
        ordered = [s for s in ALL_SIDES if s in current]
        self._apply_change(path, ordered, extra_expand=path)

    def _append_list_item(self, list_path: tuple, item: Any) -> None:
        target_list = self.data if list_path == () else get_value_at_path(self.data, list_path)
        if not isinstance(target_list, list):
            return
        expanded = self._collect_expanded_paths()
        expanded.add(list_path)
        new_idx = len(target_list)
        target_list.append(item)
        new_path = list_path + (new_idx,)
        expanded.add(new_path)
        self.refresh_tree(expand_paths=expanded)
        self.select_path(new_path)
        self._schedule_preview_update()

    def _append_default_list_item(self, list_path: tuple) -> None:
        key = list_path[-1] if list_path and isinstance(list_path[-1], str) else ""
        in_barrier = is_barrier_tree_path(list_path)
        if list_path == ():
            item: Any = create_empty_level()
        elif key in ("walls", "poison"):
            item = create_empty_barrier()
        elif key == "movable":
            item = create_empty_movable()
        elif key == "individual_cells":
            item = create_empty_barrier_cell_item() if in_barrier else [0, 0]
        elif key in ("area", "areas"):
            item = (
                {"from": [0, 0], "to": [0, 0], "use_global_fill": True}
                if in_barrier
                else {"from": [0, 0], "to": [0, 0]}
            )
        elif key in ("crop", "crops"):
            item = {"from": [0, 0], "to": [0, 0]}
        elif key == "steps":
            item = 1
        elif key in ("conditions", "items"):
            item = create_empty_condition("visit")
        else:
            item = ""
        self._append_list_item(list_path, item)

    def _add_dict_field(self, dict_path: tuple, field_name: str) -> None:
        target_dict = get_value_at_path(self.data, dict_path)
        if not isinstance(target_dict, dict):
            return
        expanded = self._collect_expanded_paths()
        expanded.add(dict_path)
        target_dict[field_name] = create_default_child_value(field_name, target_dict, dict_path)
        new_path = dict_path + (field_name,)
        expanded.add(new_path)
        self.refresh_tree(expand_paths=expanded)
        self.select_path(new_path)
        self._schedule_preview_update()

    def _remove_dict_field(self, dict_path: tuple, key: str) -> None:
        target_dict = get_value_at_path(self.data, dict_path)
        if isinstance(target_dict, dict) and key in target_dict:
            expanded = self._collect_expanded_paths()
            del target_dict[key]
            self.refresh_tree(expand_paths=expanded)
            self.select_path(dict_path)
            self._schedule_preview_update()

    def _clear_field(self, path: tuple, value_type: str) -> None:
        if value_type == "int":
            self._apply_change(path, None)
        elif value_type == "bool":
            self._apply_change(path, False)
        elif value_type == "coord":
            val = get_value_at_path(self.data, path)
            cleared = {"x": None, "y": None} if isinstance(val, dict) else [None, None]
            self._apply_change(path, cleared)
        elif value_type == "grid_size":
            val = get_value_at_path(self.data, path)
            cleared = [None, None] if isinstance(val, list) else {"cols": None, "rows": None}
            self._apply_change(path, cleared)
        elif value_type == "int_range":
            val = get_value_at_path(self.data, path)
            cleared = [None, None] if isinstance(val, list) else {"from": None, "to": None}
            self._apply_change(path, cleared)
        elif value_type == "rect":
            val = get_value_at_path(self.data, path)
            if isinstance(val, dict):
                cleared_rect: dict[str, Any] = {"from": [None, None], "to": [None, None]}
                if "use_global_fill" in val:
                    cleared_rect["use_global_fill"] = val["use_global_fill"]
                    for k in ("sides", "blocks", "box_blocks"):
                        if k in val:
                            cleared_rect[k] = val[k]
                self._apply_change(path, cleared_rect)
            else:
                self._apply_change(path, {})
        elif value_type in ("list", "sides"):
            self._apply_change(path, [])
        elif value_type == "dict":
            self._apply_change(path, {})
        else:
            self._apply_change(path, "")

    def _duplicate_list_item(self, list_path: tuple, idx: int) -> None:
        target_list = self.data if list_path == () else get_value_at_path(self.data, list_path)
        if isinstance(target_list, list) and 0 <= idx < len(target_list):
            expanded = self._collect_expanded_paths()
            target_list.insert(idx + 1, copy.deepcopy(target_list[idx]))
            self.refresh_tree(expand_paths=expanded)
            self.select_path(list_path + (idx + 1,))
            self._schedule_preview_update()

    def _move_list_item(self, list_path: tuple, idx: int, delta: int) -> None:
        target_list = self.data if list_path == () else get_value_at_path(self.data, list_path)
        new_idx = idx + delta
        if isinstance(target_list, list) and 0 <= new_idx < len(target_list):
            expanded = self._collect_expanded_paths()
            target_list[idx], target_list[new_idx] = target_list[new_idx], target_list[idx]
            self.refresh_tree(expand_paths=expanded)
            self.select_path(list_path + (new_idx,))
            self._schedule_preview_update()

    def _delete_list_item(self, list_path: tuple, idx: int) -> None:
        target_list = self.data if list_path == () else get_value_at_path(self.data, list_path)
        if isinstance(target_list, list) and 0 <= idx < len(target_list):
            expanded = self._collect_expanded_paths()
            target_list.pop(idx)
            self.refresh_tree(expand_paths=expanded)
            if target_list:
                self.select_path(list_path + (min(idx, len(target_list) - 1),))
            else:
                self.select_path(list_path)
            self._schedule_preview_update()

    # -------------------------------------------------------------------------
    # Fast Preview window (click-to-fill coordinates & live rendering)
    # -------------------------------------------------------------------------

    def _get_active_level_index(self) -> int:
        if self.selected_path and isinstance(self.selected_path[0], int):
            idx = self.selected_path[0]
            if 0 <= idx < len(self.data):
                return idx
        return 0

    def _is_preview_open(self) -> bool:
        return self.preview_win is not None and self.preview_win.winfo_exists()

    def _resolve_preview_pick_target(self, path: tuple[Any, ...]) -> tuple[str, tuple, str] | None:
        """
        Determine whether clicking a cell in Fast Preview can input coordinates for path.

        Returns (mode, target_path, prompt_hint) or None if the node is not coordinate-pickable.
        """
        if len(path) == 0 or not self.data:
            return None

        val = get_value_at_path(self.data, path)
        spec = resolve_node_spec(self.data, path)

        if spec.value_type == "coord":
            label = ".".join(str(p) for p in path[1:]) or "coord"
            return ("set_coord", path, f"Click grid to set {label} [x, y]")

        if isinstance(val, dict) and "cell" in val and "use_global_fill" in val:
            label = ".".join(str(p) for p in path[1:]) or "cell"
            return ("set_coord", path + ("cell",), f"Click grid to set {label}.cell [x, y]")

        last_part = path[-1]
        if len(path) >= 2 and isinstance(last_part, int):
            parent_spec = resolve_node_spec(self.data, path[:-1])
            if parent_spec.value_type == "coord":
                label = ".".join(str(p) for p in path[1:-1]) or "coord"
                return ("set_coord", path[:-1], f"Click grid to set {label} [x, y]")

        if isinstance(val, list) and isinstance(last_part, str):
            if last_part == "individual_cells" or (last_part == "cells" and not is_coord(val)):
                return ("append_coord", path, f"Click grid to add cell to {last_part}")

        return None

    def _sync_preview_pick_ui(self) -> None:
        """Update Fast Preview cursor and status banner to reflect active click-to-fill target."""
        if not self._is_preview_open():
            return
        pick_info = self._resolve_preview_pick_target(self.selected_path)
        if self.preview_canvas is not None:
            self.preview_canvas.configure(cursor="crosshair" if pick_info is not None else "")
        title = self._preview_level_title or "Live Preview"
        if pick_info is not None:
            self.preview_status_var.set(f"{title} — {pick_info[2]}")
        elif self._preview_level_title:
            self.preview_status_var.set(f"{self._preview_level_title} — Live Preview (No Player)")

    def _on_preview_canvas_click(self, event) -> None:
        """Fill or append grid cell coordinates when clicking inside Fast Preview."""
        layout = self._preview_layout
        if layout is None or not self.data:
            return

        rel_x = event.x - layout.offset_x
        rel_y = event.y - layout.offset_y
        if rel_x < 0 or rel_y < 0:
            return

        gx = int(rel_x // layout.cell_size)
        gy = int(rel_y // layout.cell_size)
        if not (0 <= gx < layout.grid_cols and 0 <= gy < layout.grid_rows):
            return

        pick_info = self._resolve_preview_pick_target(self.selected_path)
        if pick_info is None:
            return

        mode, target_path, _prompt = pick_info
        if mode == "set_coord":
            curr_val = get_value_at_path(self.data, target_path)
            new_coord: Any = {"x": gx, "y": gy} if isinstance(curr_val, dict) else [gx, gy]
            self._apply_change(
                target_path,
                new_coord,
                focus_path=self.selected_path,
                lift_popups=False,
            )
            self.status_var.set(f"Picked [{gx}, {gy}] -> {self.format_path_breadcrumb(target_path)}")
        elif mode == "append_coord":
            target_list = get_value_at_path(self.data, target_path)
            if not isinstance(target_list, list):
                return
            pos = (gx, gy)
            already_exists = any(
                (is_coord(item) and to_coord(item) == pos)
                or (
                    isinstance(item, dict)
                    and is_coord(item.get("cell"))
                    and to_coord(item["cell"]) == pos
                )
                for item in target_list
            )
            if already_exists:
                self.status_var.set(f"Cell [{gx}, {gy}] is already in {target_path[-1]}")
                return
            new_entry: Any = (
                create_empty_barrier_cell_item(pos)
                if is_barrier_tree_path(target_path)
                else [gx, gy]
            )
            expanded = self._collect_expanded_paths()
            expanded.add(target_path)
            target_list.append(new_entry)
            self.refresh_tree(expand_paths=expanded)
            self.select_path(target_path, lift_popups=False)
            self._schedule_preview_update()
            self.status_var.set(f"Added [{gx}, {gy}] -> {self.format_path_breadcrumb(target_path)}")

    def toggle_fast_preview(self) -> None:
        if self._is_preview_open():
            self._close_fast_preview()
        else:
            self._open_fast_preview()

    def _open_fast_preview(self) -> None:
        ensure_font_init()

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        preview_w = max(360, screen_w // 2)
        preview_h = max(270, screen_h // 2)
        work_left, work_top, work_right, work_bottom = _get_screen_work_area(self.root)
        pos_x = max(work_left, work_right - preview_w)
        pos_y = max(work_top, work_bottom - preview_h)

        win = tk.Toplevel(self.root)
        win.title("Fast Preview")
        win.configure(bg="#000000")
        win.geometry(f"{preview_w}x{preview_h}+{pos_x}+{pos_y}")
        win.transient(self.root)
        win.protocol("WM_DELETE_WINDOW", self._close_fast_preview)

        top_bar = tk.Frame(win, bg="#141414")
        top_bar.pack(side=tk.TOP, fill=tk.X)

        tk.Label(
            top_bar,
            textvariable=self.preview_status_var,
            bg="#141414",
            fg=self.FG_MUTED,
            font=("Segoe UI", 9),
            anchor=tk.W,
            padx=8,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.preview_hints_btn = tk.Button(
            top_bar,
            text="",
            command=self.toggle_preview_hints,
            relief=tk.FLAT,
            padx=10,
            pady=3,
            font=("Segoe UI", 9, "bold"),
        )
        self.preview_hints_btn.pack(side=tk.RIGHT, anchor=tk.NE, padx=0, pady=0)

        self.preview_canvas = tk.Canvas(
            win,
            bg="#000000",
            highlightthickness=0,
            bd=0,
        )
        self._preview_image_id = None
        self.preview_canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._schedule_preview_update(delay_ms=50))
        self.preview_canvas.bind("<Button-1>", self._on_preview_canvas_click)

        self.preview_win = win
        self._sync_preview_buttons()
        win.update_idletasks()
        self._render_preview_now()

    def _close_fast_preview(self) -> None:
        if self._preview_after_id is not None:
            try:
                self.root.after_cancel(self._preview_after_id)
            except Exception:
                pass
            self._preview_after_id = None

        if self.preview_win is not None:
            try:
                self.preview_win.destroy()
            except Exception:
                pass
        self.preview_win = None
        self.preview_canvas = None
        self.preview_hints_btn = None
        self._preview_photo = None
        self._preview_image_id = None
        self._preview_layout = None
        self._preview_level_title = ""
        self._sync_preview_buttons()

    def _sync_preview_buttons(self) -> None:
        if self._is_preview_open():
            self.fast_preview_btn.configure(bg=self.ACCENT, fg="#ffffff")
        else:
            self.fast_preview_btn.configure(bg="#3e3e42", fg=self.FG_TEXT)

        if self.preview_hints_btn is not None and self.preview_hints_btn.winfo_exists():
            if self.preview_hints_enabled:
                self.preview_hints_btn.configure(
                    text="Hints: ON",
                    bg=self.ACCENT,
                    fg="#ffffff",
                    activebackground="#1177bb",
                    activeforeground="#ffffff",
                )
            else:
                self.preview_hints_btn.configure(
                    text="Hints: OFF",
                    bg="#3e3e42",
                    fg=self.FG_TEXT,
                    activebackground="#505054",
                    activeforeground="#ffffff",
                )

    def toggle_preview_hints(self) -> None:
        self.preview_hints_enabled = not self.preview_hints_enabled
        self._sync_preview_buttons()
        self._render_preview_now()

    def _schedule_preview_update(self, delay_ms: int = 30) -> None:
        if not self._is_preview_open():
            return
        if self._preview_after_id is not None:
            try:
                self.root.after_cancel(self._preview_after_id)
            except Exception:
                pass
        self._preview_after_id = self.root.after(delay_ms, self._render_preview_now)

    def _render_preview_now(self) -> None:
        self._preview_after_id = None
        preview_win = self.preview_win
        preview_canvas = self.preview_canvas
        if preview_win is None or not preview_win.winfo_exists() or preview_canvas is None:
            return

        if not self.data:
            preview_canvas.delete("all")
            self._preview_image_id = None
            self._preview_layout = None
            self._preview_level_title = ""
            self.preview_status_var.set("No level data")
            return

        idx = self._get_active_level_index()
        raw_level = self.data[idx]
        if not isinstance(raw_level, dict):
            return

        canvas_w = preview_canvas.winfo_width()
        canvas_h = preview_canvas.winfo_height()
        if canvas_w <= 1 or canvas_h <= 1:
            canvas_w = max(320, preview_win.winfo_width())
            canvas_h = max(200, preview_win.winfo_height() - 30)

        try:
            lvl_copy = copy.deepcopy(raw_level)
            processed = process_level_data([lvl_copy])[0]

            cols, rows = processed.get("grid", (DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS))
            if cols <= 0 or rows <= 0:
                cols, rows = DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS

            walls_data = processed.get("walls", [])
            poison_data = processed.get("poison", [])
            movable_manager = parse_movable_data(processed.get("movable", []))

            level_conditions = list(processed.get("conditions", []))
            target_grid_pos = None
            if processed.get("type") == "sequence" and processed.get("ans") and is_coord(processed.get("start")):
                ans_moves = processed.get("ans", "")
                target_grid_pos = calculate_target_pos(processed["start"], ans_moves, cols, rows)
                if not any(c.get("check") == "sequence" for c in level_conditions):
                    level_conditions.append({"check": "sequence", "moves": ans_moves, "mode": "exact"})
                if not any(c.get("check") == "end_at" for c in level_conditions):
                    level_conditions.append({"check": "end_at", "cells": [list(target_grid_pos)]})
                processed["conditions"] = level_conditions

            level_requirements, global_requirements = get_condition_requirements(processed, cols, rows)
            condition_cells = get_condition_cells(processed, cols, rows)

            highlighted_cells = [
                c
                for c in resolve_highlighted_cells_for_path(raw_level, idx, self.selected_path)
                if in_bounds(c, cols, rows)
            ]

            panel_width = (
                min(SIDE_PANEL_WIDTH, max(160, int(canvas_w * 0.28)))
                if global_requirements
                else 0
            )
            layout = compute_preview_layout(cols, rows, canvas_w, canvas_h, panel_width=panel_width)
            self._preview_layout = layout

            raw_start = processed.get("start")
            start_pos = to_coord(raw_start) if is_coord(raw_start) else None
            if start_pos is not None and not in_bounds(start_pos, cols, rows):
                start_pos = None

            settings = load_settings()
            active_style = resolve_active_style(raw_level, settings)
            style_plan = (
                build_style_render_plan(active_style, walls_data, poison_data, cols, rows)
                if active_style is not None
                else None
            )

            target_surface = pygame.Surface((layout.window_w, layout.window_h))
            game_surface = pygame.Surface((layout.grid_w + 1, layout.grid_h + 1))

            render_level_to_surface(
                target_surface,
                game_surface,
                layout,
                condition_cells=condition_cells,
                target_grid_pos=target_grid_pos,
                walls_data=walls_data,
                poison_data=poison_data,
                movable_manager=movable_manager,
                player_pos=None,
                start_pos=start_pos,
                path_positions=None,
                show_requirements=self.preview_hints_enabled,
                level_requirements=level_requirements,
                global_requirements=global_requirements,
                highlight_cells=highlighted_cells,
                show_dev_coords=False,
                editor_mode=False,
                panel_width=panel_width,
                style=active_style,
                style_plan=style_plan,
            )

            ppm_bytes = surface_to_ppm_bytes(target_surface)
            photo = tk.PhotoImage(data=ppm_bytes, format="PPM")
            self._preview_photo = photo

            if self._preview_image_id is None:
                self._preview_image_id = preview_canvas.create_image(0, 0, anchor=tk.NW, image=photo)
            else:
                preview_canvas.itemconfigure(self._preview_image_id, image=photo)
            preview_canvas.update_idletasks()

            lvl_name = raw_level.get("name") or f"Level {idx + 1}"
            self._preview_level_title = f"{lvl_name} ({cols}x{rows})"
            self._sync_preview_pick_ui()
        except Exception as exc:
            self.preview_status_var.set(f"Preview error: {exc}")
            print(f"[PREVIEW ERROR] {exc}")

    # -------------------------------------------------------------------------
    # Toolbar file & testing actions
    # -------------------------------------------------------------------------

    def _close_all_popups(self) -> None:
        for popup in list(self.popups):
            popup.close()

    def on_new(self) -> None:
        self._close_all_popups()
        self.letter_overrides_by_level.clear()
        self.current_file = None
        self.data = [create_empty_level()]
        self.selected_cell = (0, 0) if self.left_mode == "layout" else None
        self.refresh_tree(expand_paths={(), (0,)})
        self.select_path((0,))
        self.status_var.set("New unsaved Level 1 (Auto-save enabled)")
        self._schedule_preview_update()

    def load_file(self, path: Path) -> None:
        try:
            raw = path.read_text(encoding="utf-8").strip()
            if not raw:
                self.data = [create_empty_level()]
            else:
                loaded = json.loads(raw)
                self.data = [loaded] if isinstance(loaded, dict) else loaded
            self._close_all_popups()
            self.letter_overrides_by_level.clear()
            self.current_file = path
            self.selected_cell = (0, 0) if self.left_mode == "layout" else None
            self.refresh_tree(expand_paths={(), (0,)})
            self.select_path((0,))
            self.status_var.set(f"Loaded: {path.name} (Auto-save enabled)")
            self._schedule_preview_update()
        except Exception as exc:
            messagebox.showerror("Open Failed", f"Could not load {path}:\n{exc}")

    def on_open(self) -> None:
        initial_dir = ensure_external_level_dir()
        chosen = filedialog.askopenfilename(
            title="Open Level JSON",
            initialdir=str(initial_dir),
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if chosen:
            self.load_file(Path(chosen))

    def _write_json(self, target_path: Path, update_current: bool = True) -> bool:
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            payload = self.data[0] if len(self.data) == 1 and target_path.name == EDIT_LEVEL_FILENAME else self.data
            target_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            if update_current:
                self.current_file = target_path
                self.status_var.set(f"Saved: {target_path.name}")
            return True
        except Exception as exc:
            messagebox.showerror("Save Failed", f"Could not write {target_path}:\n{exc}")
            return False

    def on_save(self) -> None:
        if self.current_file is None:
            self.on_save_as()
            return
        self._write_json(self.current_file)

    def on_save_as(self) -> None:
        initial_dir = ensure_external_level_dir()
        chosen = filedialog.asksaveasfilename(
            title="Save Level JSON",
            initialdir=str(initial_dir),
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if chosen:
            self._write_json(Path(chosen))

    def on_save_to_edit(self) -> None:
        edit_path = get_level_file_path(EDIT_LEVEL_FILENAME, is_internal=False)
        if self._write_json(edit_path):
            messagebox.showinfo(
                "Saved",
                f"Saved to {edit_path}.\nPress Enter inside Editor Mode to hot-reload.",
            )

    def on_validate(self) -> None:
        report_lines: list[str] = []
        has_errors = False
        for i, lvl in enumerate(self.data):
            errs, warns = collect_validation_messages(lvl)
            if errs:
                has_errors = True
            title = lvl.get("name") or f"Level {i + 1}"
            report_lines.append(f"=== [{i}] {title} ===")
            for e in errs:
                report_lines.append(f"  ERROR: {e}")
            for w in warns:
                report_lines.append(f"  WARN:  {w}")
            if not errs and not warns:
                report_lines.append("  OK: Validation passed.")

        report = "\n".join(report_lines)
        if has_errors:
            messagebox.showerror("Validation Failed", report)
        else:
            messagebox.showinfo("Validation Result", report)

    def on_launch_game(self) -> None:
        if not self.data:
            return
        idx = self._get_active_level_index()
        errs, _warns = collect_validation_messages(self.data[idx])
        if errs:
            messagebox.showerror(
                "Cannot Launch Level",
                f"Level {idx + 1} has validation errors:\n\n" + "\n".join(f"- {e}" for e in errs),
            )
            return

        edit_path = get_level_file_path(EDIT_LEVEL_FILENAME, is_internal=False)
        if not self._write_json(edit_path, update_current=False):
            return
        try:
            cmd = build_launch_command("src.game", "--edit-direct", str(idx))
            subprocess.Popen(cmd, cwd=str(get_external_root()))
            self.status_var.set(f"Launched game (Level {idx + 1})")
        except Exception as exc:
            messagebox.showerror("Launch Failed", f"Could not start game:\n{exc}")

    def run(self) -> None:
        self.root.mainloop()


def launch_visual_editor(initial_file: str | None = None) -> None:
    """Create and run the Visual Level Editor window."""
    editor_app = VisualLevelEditor(initial_file=initial_file)
    editor_app.run()


if __name__ == "__main__":
    arg_file = sys.argv[1] if len(sys.argv) > 1 else None
    launch_visual_editor(initial_file=arg_file)
"""Tkinter visual JSON-tree level editor with auto-save and live Fast Preview."""

import copy
import ctypes
import json
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import pygame

from .conditions import get_condition_cells, get_condition_requirements
from .config import DEFAULT_GRID_COLS, DEFAULT_GRID_ROWS, EDIT_LEVEL_FILENAME, SIDE_PANEL_WIDTH
from .editor import collect_validation_messages
from .geometry import ALL_SIDES, in_bounds, is_coord, parse_sides, to_coord
from .level_loader import calculate_target_pos, process_level_data
from .level_schema import (
    CONDITION_CHECKS,
    create_default_child_value,
    create_empty_barrier,
    create_empty_condition,
    create_empty_level,
    create_empty_movable,
    format_spec_documentation,
    get_missing_optional_fields,
    get_value_at_path,
    resolve_node_spec,
    set_value_at_path,
)
from .movable import parse_movable_data
from .paths import build_launch_command, ensure_external_level_dir, get_external_root, get_level_file_path
from .renderer import (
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
            # SPI_GETWORKAREA = 48
            if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
                return (rect.left, rect.top, rect.right, rect.bottom)
        except Exception:
            pass
    return (0, 0, screen_w, screen_h)


class VisualLevelEditor:
    """Interactive browser-console-style tree inspector & editor for puzzle levels."""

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

    def __init__(self, initial_file: str | None = None):
        self.root = tk.Tk()
        self.root.title("Puzzle Level Visual Editor")
        self.root.geometry("1120x720")
        self.root.configure(bg=self.BG_DARK)

        self.current_file: Path | None = None
        self.data: list[dict] = [create_empty_level()]
        self.iid_to_path: dict[str, tuple] = {}
        self.path_to_iid: dict[tuple, str] = {}
        self.selected_path: tuple = (0,)

        # Live Fast Preview state
        self.preview_win: tk.Toplevel | None = None
        self.preview_canvas: tk.Canvas | None = None
        self.preview_hints_btn: tk.Button | None = None
        self.preview_status_var = tk.StringVar(value="Live Preview (No Player)")
        self.preview_hints_enabled: bool = True
        self._preview_photo: tk.PhotoImage | None = None
        self._preview_image_id: int | None = None
        self._preview_after_id: str | None = None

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
            btn = tk.Button(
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
            )
            btn.pack(side=tk.LEFT, padx=3)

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
        self.fast_preview_btn.pack(side=tk.LEFT, padx=(8, 3))

        self.status_var = tk.StringVar(value="Ready (Auto-save enabled)")
        status_lbl = tk.Label(
            toolbar,
            textvariable=self.status_var,
            bg="#2d2d30",
            fg=self.FG_MUTED,
            font=("Segoe UI", 9),
            anchor=tk.E,
        )
        status_lbl.pack(side=tk.RIGHT, padx=8)

        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        # Left panel: Hierarchical Tree Inspector
        left_frame = tk.Frame(paned, bg=self.BG_DARK)
        paned.add(left_frame, weight=55)

        left_hdr = tk.Label(
            left_frame,
            text="LEVEL OBJECT TREE  (Right-click any field for options)",
            bg=self.BG_PANEL,
            fg=self.FG_KEY,
            anchor=tk.W,
            padx=8,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        )
        left_hdr.pack(fill=tk.X)

        tree_container = tk.Frame(left_frame, bg=self.BG_DARK)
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

        self.tree.tag_configure("empty", foreground=self.FG_MUTED)
        self.tree.tag_configure("str", foreground=self.FG_STR)
        self.tree.tag_configure("num", foreground=self.FG_NUM)
        self.tree.tag_configure("bool", foreground=self.FG_BOOL)
        self.tree.tag_configure("container", foreground=self.FG_KEY)

        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-3>", self._on_tree_right_click)
        self.tree.bind("<Button-2>", self._on_tree_right_click)
        self.tree.bind("<Delete>", self._on_tree_delete_key)

        # Right panel: Inline Auto-Saving Editor + Schema Documentation
        right_frame = tk.Frame(paned, bg=self.BG_PANEL)
        paned.add(right_frame, weight=45)

        right_hdr = tk.Label(
            right_frame,
            text="INSPECTOR & DOCUMENTATION",
            bg=self.BG_PANEL,
            fg=self.FG_KEY,
            anchor=tk.W,
            padx=10,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        )
        right_hdr.pack(fill=tk.X)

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

    # -------------------------------------------------------------------------
    # Tree rendering & state preservation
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

    def _format_label_and_tag(self, key_label: str, val) -> tuple[str, str]:
        if isinstance(val, dict):
            summary = f"({val['check']})" if "check" in val and val["check"] else f"{{{len(val)}}}"
            return f"{key_label}: {summary}", "container"
        if isinstance(val, list):
            return f"{key_label} [{len(val)}]", "container"
        if val is None or val == "":
            shown = '""' if val == "" else "(empty)"
            return f"{key_label}: {shown}", "empty"
        if isinstance(val, bool):
            return f"{key_label}: {'true' if val else 'false'}", "bool"
        if isinstance(val, (int, float)):
            return f"{key_label}: {val}", "num"
        return f"{key_label}: {val}", "str"

    def _refresh_node_label_in_place(self, path: tuple) -> None:
        """Update tree item labels for path (and any related parent/children) without rebuilding."""
        paths_to_update = [path]

        if len(path) == 2 and path[1] == "name":
            paths_to_update.append((path[0],))
        elif len(path) >= 2 and path[-1] == "check":
            paths_to_update.append(path[:-1])

        val = get_value_at_path(self.data, path)
        if isinstance(val, list):
            for idx in range(len(val)):
                paths_to_update.append(path + (idx,))

        for target_path in paths_to_update:
            iid = self.path_to_iid.get(target_path)
            if iid and self.tree.exists(iid):
                node_val = get_value_at_path(self.data, target_path)
                key_label = self._format_node_key_label(target_path)
                text, tag = self._format_label_and_tag(key_label, node_val)
                self.tree.item(iid, text=text, tags=(tag,))

    def refresh_tree(self, expand_paths: set[tuple] | None = None) -> None:
        if expand_paths is None:
            expand_paths = self._collect_expanded_paths()

        self.tree.delete(*self.tree.get_children())
        self.iid_to_path.clear()
        self.path_to_iid.clear()

        def insert_node(parent_iid: str, path: tuple, key_label: str, val) -> None:
            text, tag = self._format_label_and_tag(key_label, val)
            is_open = path in expand_paths
            iid = self.tree.insert(parent_iid, tk.END, text=text, open=is_open, tags=(tag,))
            self.iid_to_path[iid] = path
            self.path_to_iid[path] = iid

            if isinstance(val, dict):
                for k, v in val.items():
                    insert_node(iid, path + (k,), str(k), v)
            elif isinstance(val, list):
                for idx, item in enumerate(val):
                    label = self._format_node_key_label(path + (idx,))
                    insert_node(iid, path + (idx,), label, item)

        for idx, lvl in enumerate(self.data):
            insert_node("", (idx,), self._format_node_key_label((idx,)), lvl)

    def select_path(self, path: tuple) -> None:
        prev_lvl = self._get_active_level_index()
        self.selected_path = path
        iid = self.path_to_iid.get(path)
        if iid and self.tree.exists(iid):
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
        self._update_right_panel(path)
        if self._get_active_level_index() != prev_lvl:
            self._schedule_preview_update()

    # -------------------------------------------------------------------------
    # Right panel: auto-saving inline editor & documentation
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
            if self._get_active_level_index() != prev_lvl:
                self._schedule_preview_update()

    def _format_path_breadcrumb(self, path: tuple) -> str:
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
        self.path_label.configure(text=self._format_path_breadcrumb(path))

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
        elif spec.value_type == "coord" and isinstance(val, list):
            self._build_coord_editor(path, val)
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
                command=lambda p=path: self._delete_node(p),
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
            return len(path) >= 2
        if isinstance(path[-1], int):
            parent_path = path[:-1]
            if parent_path and resolve_node_spec(self.data, parent_path).value_type == "coord":
                return False
            parent_list = self.data if parent_path == () else get_value_at_path(self.data, parent_path)
            if not isinstance(parent_list, list):
                return False
            if parent_path == () and len(parent_list) <= 1:
                return False
            return 0 <= path[-1] < len(parent_list)
        return False

    def _delete_node(self, path: tuple) -> None:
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
            self._delete_node(path)

    def _commit_inline_value(self, path: tuple, new_val) -> None:
        """Auto-save value in memory, update tree labels in-place, and refresh preview."""
        set_value_at_path(self.data, path, new_val)
        self._refresh_node_label_in_place(path)
        self._schedule_preview_update()

    def _apply_change(self, path: tuple, new_val, extra_expand: tuple | None = None) -> None:
        """Apply structural/non-typing value change and refresh panel + preview."""
        expanded = self._collect_expanded_paths()
        if extra_expand is not None:
            expanded.add(extra_expand)
        set_value_at_path(self.data, path, new_val)
        self.refresh_tree(expand_paths=expanded)
        self.select_path(path)
        self._schedule_preview_update()

    def _build_scalar_editor(self, path: tuple, val, spec) -> None:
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

        err_lbl = tk.Label(
            self.editor_box,
            textvariable=err_var,
            bg=self.BG_PANEL,
            fg=self.FG_ERROR,
            font=("Segoe UI", 8),
            anchor=tk.W,
        )
        err_lbl.pack(fill=tk.X, pady=(2, 0))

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

    def _build_enum_editor(self, path: tuple, val, spec) -> None:
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X)

        options = [opt for opt, _ in spec.enum_options]
        combo_var = tk.StringVar(value="" if val is None else str(val))
        combo = ttk.Combobox(row, textvariable=combo_var, values=options, state="readonly")
        combo.pack(side=tk.LEFT, fill=tk.X, expand=True)

        def on_selected(_evt=None) -> None:
            chosen = combo_var.get()
            parent = get_value_at_path(self.data, path[:-1])
            if path[-1] == "check" and isinstance(parent, dict):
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

    def _build_bool_editor(self, path: tuple, val) -> None:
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

    def _build_sides_editor(self, path: tuple, val) -> None:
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

    def _build_coord_editor(self, path: tuple, val: list) -> None:
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X)

        x_val = val[0] if len(val) > 0 and val[0] is not None else ""
        y_val = val[1] if len(val) > 1 and val[1] is not None else ""
        x_var = tk.StringVar(value=str(x_val))
        y_var = tk.StringVar(value=str(y_val))
        err_var = tk.StringVar(value="")

        tk.Label(row, text="X:", bg=self.BG_PANEL, fg=self.FG_TEXT).pack(side=tk.LEFT)
        x_entry = tk.Entry(
            row,
            textvariable=x_var,
            width=6,
            bg=self.BG_INPUT,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Consolas", 10),
        )
        x_entry.pack(side=tk.LEFT, padx=(4, 10), ipady=3)

        tk.Label(row, text="Y:", bg=self.BG_PANEL, fg=self.FG_TEXT).pack(side=tk.LEFT)
        y_entry = tk.Entry(
            row,
            textvariable=y_var,
            width=6,
            bg=self.BG_INPUT,
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
            font=("Consolas", 10),
        )
        y_entry.pack(side=tk.LEFT, padx=(4, 10), ipady=3)

        def parse_axis(raw: str) -> tuple[bool, int | None]:
            s = raw.strip()
            if s == "":
                return (True, None)
            try:
                return (True, int(s))
            except ValueError:
                return (False, None)

        def on_coord_write(*_args) -> None:
            ok_x, nx = parse_axis(x_var.get())
            ok_y, ny = parse_axis(y_var.get())
            if not ok_x or not ok_y:
                err_var.set("X and Y must be integers")
                return
            err_var.set("")
            self._commit_inline_value(path, [nx, ny])

        x_var.trace_add("write", on_coord_write)
        y_var.trace_add("write", on_coord_write)

        def clear_coord() -> None:
            x_var.set("")
            y_var.set("")

        tk.Button(
            row,
            text="Clear",
            command=clear_coord,
            bg="#444444",
            fg=self.FG_TEXT,
            relief=tk.FLAT,
            padx=8,
        ).pack(side=tk.LEFT)

        tk.Label(
            self.editor_box,
            textvariable=err_var,
            bg=self.BG_PANEL,
            fg=self.FG_ERROR,
            font=("Segoe UI", 8),
            anchor=tk.W,
        ).pack(fill=tk.X, pady=(2, 0))

    def _build_list_editor(self, path: tuple, _val: list) -> None:
        row = tk.Frame(self.editor_box, bg=self.BG_PANEL)
        row.pack(fill=tk.X)

        key = path[-1] if path and isinstance(path[-1], str) else ""
        if key in ("conditions", "items"):
            check_var = tk.StringVar(value="visit")
            combo = ttk.Combobox(
                row, textvariable=check_var, values=list(CONDITION_CHECKS), state="readonly", width=16
            )
            combo.pack(side=tk.LEFT)
            tk.Button(
                row,
                text="+ Add Condition",
                command=lambda: self._append_list_item(path, create_empty_condition(check_var.get())),
                bg=self.ACCENT,
                fg="#ffffff",
                relief=tk.FLAT,
                padx=8,
            ).pack(side=tk.LEFT, padx=(6, 0))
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
        row.pack(fill=tk.X)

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

        menu = self._build_context_menu(path)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _build_context_menu(self, path: tuple) -> tk.Menu:
        menu = tk.Menu(self.root, tearoff=0)
        val = get_value_at_path(self.data, path)
        spec = resolve_node_spec(self.data, path)

        if spec.enum_options:
            for opt_val, opt_desc in spec.enum_options:
                short_desc = opt_desc if len(opt_desc) <= 45 else opt_desc[:42] + "..."
                if path[-1] == "check":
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
            is_coord_axis = bool(parent_path) and resolve_node_spec(self.data, parent_path).value_type == "coord"
            if (
                isinstance(parent_list, list)
                and not is_coord_axis
                and not (parent_path == () and len(parent_list) <= 1)
            ):
                menu.add_command(label="Duplicate item", command=lambda: self._duplicate_list_item(parent_path, idx))
                if idx > 0:
                    menu.add_command(label="Move up", command=lambda: self._move_list_item(parent_path, idx, -1))
                if idx < len(parent_list) - 1:
                    menu.add_command(label="Move down", command=lambda: self._move_list_item(parent_path, idx, 1))
                menu.add_command(label="Delete item", command=lambda: self._delete_node(path))
                menu.add_separator()

        if len(path) >= 2 and isinstance(path[-1], str):
            menu.add_command(
                label="Clear value",
                command=lambda: self._clear_field(path, spec.value_type),
            )
            if self._can_delete_path(path):
                menu.add_command(
                    label="Delete field",
                    command=lambda: self._delete_node(path),
                )

        if len(path) == 1:
            menu.add_command(label="Add new level", command=lambda: self._append_list_item((), create_empty_level()))

        return menu

    # -------------------------------------------------------------------------
    # Data mutation helpers
    # -------------------------------------------------------------------------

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

    def _append_list_item(self, list_path: tuple, item) -> None:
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
        if list_path == ():
            item = create_empty_level()
        elif key in ("walls", "poison"):
            item = create_empty_barrier()
        elif key == "movable":
            item = create_empty_movable()
        elif key == "individual_cells":
            item = [0, 0]
        elif key in ("area", "areas", "crop", "crops"):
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
        target_dict[field_name] = create_default_child_value(field_name, target_dict)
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
            self._apply_change(path, [None, None])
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
    # Fast Preview window (bottom-right, 1/2 screen resolution, pinned on top)
    # -------------------------------------------------------------------------

    def _get_active_level_index(self) -> int:
        if self.selected_path and isinstance(self.selected_path[0], int):
            idx = self.selected_path[0]
            if 0 <= idx < len(self.data):
                return idx
        return 0

    def _is_preview_open(self) -> bool:
        return self.preview_win is not None and self.preview_win.winfo_exists()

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

        # Header bar directly above the preview viewport with hints button aligned top-right
        top_bar = tk.Frame(win, bg="#141414")
        top_bar.pack(side=tk.TOP, fill=tk.X)

        status_lbl = tk.Label(
            top_bar,
            textvariable=self.preview_status_var,
            bg="#141414",
            fg=self.FG_MUTED,
            font=("Segoe UI", 9),
            anchor=tk.W,
            padx=8,
        )
        status_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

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
        if (
            self.preview_win is None
            or not self.preview_win.winfo_exists()
            or self.preview_canvas is None
        ):
            return

        if not self.data:
            self.preview_canvas.delete("all")
            self.preview_status_var.set("No level data")
            return

        idx = self._get_active_level_index()
        raw_level = self.data[idx]
        if not isinstance(raw_level, dict):
            return

        canvas_w = self.preview_canvas.winfo_width()
        canvas_h = self.preview_canvas.winfo_height()
        if canvas_w <= 1 or canvas_h <= 1:
            canvas_w = max(320, self.preview_win.winfo_width())
            canvas_h = max(200, self.preview_win.winfo_height() - 30)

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

            panel_width = (
                min(SIDE_PANEL_WIDTH, max(160, int(canvas_w * 0.28)))
                if global_requirements
                else 0
            )
            layout = compute_preview_layout(cols, rows, canvas_w, canvas_h, panel_width=panel_width)

            raw_start = processed.get("start")
            start_pos = to_coord(raw_start) if is_coord(raw_start) else None
            if start_pos is not None and not in_bounds(start_pos, cols, rows):
                start_pos = None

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
                show_dev_coords=False,
                editor_mode=False,
                panel_width=panel_width,
            )

            ppm_bytes = surface_to_ppm_bytes(target_surface)
            photo = tk.PhotoImage(data=ppm_bytes, format="PPM")
            self._preview_photo = photo

            if self._preview_image_id is None:
                self._preview_image_id = self.preview_canvas.create_image(
                    0, 0, anchor=tk.NW, image=photo
                )
            else:
                self.preview_canvas.itemconfigure(self._preview_image_id, image=photo)
            self.preview_canvas.update_idletasks()

            lvl_name = raw_level.get("name") or f"Level {idx + 1}"
            self.preview_status_var.set(f"{lvl_name} ({cols}x{rows}) — Live Preview (No Player)")
        except Exception as exc:
            self.preview_status_var.set(f"Preview error: {exc}")
            print(f"[PREVIEW ERROR] {exc}")

    # -------------------------------------------------------------------------
    # Toolbar file & testing actions
    # -------------------------------------------------------------------------

    def on_new(self) -> None:
        self.current_file = None
        self.data = [create_empty_level()]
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
            self.current_file = path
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

    def _write_json(self, target_path: Path) -> bool:
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            payload = self.data[0] if len(self.data) == 1 and target_path.name == EDIT_LEVEL_FILENAME else self.data
            target_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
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
        edit_path = get_level_file_path(EDIT_LEVEL_FILENAME, is_internal=False)
        if not self._write_json(edit_path):
            return
        try:
            cmd = build_launch_command("src.game", "--edit-direct")
            subprocess.Popen(cmd, cwd=str(get_external_root()))
            self.status_var.set("Launched game in Editor Mode")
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
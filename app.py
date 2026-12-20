# Copyright (C) 2026 zzx0407
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

"""漫画 PDF 图片提取器 —— Windows 10 图形界面。

界面基于 Tkinter，拖拽基于 tkinterdnd2（Windows 原生 OLE 拖放）。
核心提取逻辑位于 extractor.py。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk

from extractor import (
    DEFAULT_RENDER_DPI,
    ExtractResult,
    PdfExtractionError,
    expand_pdf_paths,
    extract_pdf,
    natural_sort_key,
)

try:  # 拖拽组件：导入成功但运行期加载失败时仍可降级为按钮选文件
    import tkinterdnd2 as _tkdnd_module
    from tkinterdnd2 import COPY, DND_FILES, TkinterDnD
except Exception:  # pragma: no cover - 仅在缺少依赖时触发
    _tkdnd_module = None
    COPY = "copy"  # type: ignore[assignment]
    DND_FILES = "DND_Files"  # type: ignore[assignment]
    TkinterDnD = None  # type: ignore[assignment]


APP_TITLE = "漫画 PDF 图片提取器"
APP_VERSION = "1.0.0"

# 配色：浅色卡片风格，蓝白主色
BG = "#F2F5FA"
CARD = "#FFFFFF"
BORDER = "#DCE3EE"
TEXT = "#182235"
MUTED = "#66758B"
SUBTLE = "#94A3B8"
PRIMARY = "#2563EB"
PRIMARY_HOVER = "#1D4ED8"
PRIMARY_SOFT = "#E8F0FF"
PRIMARY_DISABLED = "#B6C8F2"
SUCCESS = "#15803D"
DANGER = "#DC2626"
DANGER_SOFT = "#FDECEC"
DROP_BG = "#F8FAFF"
DROP_ACTIVE_BG = "#ECF3FF"
DROP_BORDER = "#A8BFF0"
SEG_BG = "#EEF2F8"
SEG_ACTIVE = "#E1ECFF"

FONT_FAMILY = "Microsoft YaHei UI" if sys.platform == "win32" else "TkDefaultFont"


def ui_font(size: int, weight: str = "normal") -> tuple[str, int, str]:
    return (FONT_FAMILY, size, weight)


def resource_path(relative: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / relative
    return Path(__file__).resolve().parent / relative


def enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "Zzx.ComicPDFImageExtractor.1"
            )
        except Exception:
            pass
    except Exception:
        pass


def create_root() -> tuple[tk.Tk, bool]:
    """创建主窗口，优先启用 TkDND 拖拽；失败则退回普通 Tk。"""
    if TkinterDnD is not None:
        try:
            root = TkinterDnD.Tk()
            return root, True
        except Exception:
            try:
                if tk._default_root is not None:  # 清理半初始化窗口
                    tk._default_root.destroy()
            except Exception:
                pass
    return tk.Tk(), False


@dataclass
class QueueItem:
    iid: str
    path: Path
    status: str = "待提取"
    count_text: str = "—"
    output_text: str = "—"
    output_dir: Path | None = None
    error: str | None = None
    warning_count: int = 0
    rendered_pages: int = 0
    warning_messages: list[str] = field(default_factory=list)


class ComicExtractorApp:
    def __init__(self, root: tk.Tk, dnd_enabled: bool) -> None:
        self.root = root
        self.dnd_enabled = bool(dnd_enabled and TkinterDnD is not None)
        self.items: dict[str, QueueItem] = {}
        self.order: list[str] = []
        self._row_counter = 0
        self._alive = True
        self._poll_job: str | None = None
        self._drop_widgets_bg: list[tk.Widget] = []
        self._drop_click_widgets: list[tk.Widget] = []

        self.running = False
        self.cancel_event = threading.Event()
        self.events: queue.Queue[tuple] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.last_output_dir: Path | None = None
        self._close_when_done = False
        self._close_requested = False
        self._drag_active = False

        # 本次运行统计
        self._run_total = 0
        self._run_success = 0
        self._run_failed = 0
        self._run_images = 0
        self._run_rendered = 0
        self._run_warnings = 0

        # Tk 变量
        self.output_mode = tk.StringVar(value="same")
        self.custom_dir = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="拖入 PDF 即可开始")
        self.count_var = tk.StringVar(value="待提取列表 · 0 个 PDF")
        self.progress_var = tk.DoubleVar(value=0.0)

        # 字体度量（适配高 DPI 缩放）
        self._body_linespace = tkfont.Font(
            root=root, family=FONT_FAMILY, size=10
        ).metrics("linespace")
        self._small_linespace = tkfont.Font(
            root=root, family=FONT_FAMILY, size=9
        ).metrics("linespace")
        self._title_linespace = tkfont.Font(
            root=root, family=FONT_FAMILY, size=18, weight="bold"
        ).metrics("linespace")
        self._drop_title_linespace = tkfont.Font(
            root=root, family=FONT_FAMILY, size=11, weight="bold"
        ).metrics("linespace")

        self._configure_window()
        self._configure_styles()
        self._build_ui()
        self._setup_dnd()
        self._refresh_output_controls()
        self._update_buttons()
        self._update_count_label()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_job = self.root.after(70, self._poll_events)

    # ------------------------------------------------------------------
    # 窗口与样式
    # ------------------------------------------------------------------

    def _configure_window(self) -> None:
        self.root.title(APP_TITLE)
        self.root.configure(bg=BG)
        self.root.minsize(880, 610)
        icon = resource_path("assets/icon.ico")
        if icon.exists():
            try:
                self.root.iconbitmap(default=str(icon))
            except Exception:
                pass

        self.root.update_idletasks()
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        width = max(880, min(1000, screen_w - 80))
        height = max(620, min(710, screen_h - 110))
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 12)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        row_height = self._body_linespace + 16
        style.configure(
            "App.Treeview",
            background=CARD,
            fieldbackground=CARD,
            foreground=TEXT,
            rowheight=row_height,
            font=ui_font(10),
            borderwidth=0,
            relief="flat",
        )
        style.map(
            "App.Treeview",
            background=[("selected", PRIMARY_SOFT)],
            foreground=[("selected", TEXT)],
        )
        style.configure(
            "App.Treeview.Heading",
            background="#F1F4F9",
            foreground=MUTED,
            font=ui_font(9, "bold"),
            relief="flat",
            borderwidth=0,
            padding=(8, 8),
        )
        style.map(
            "App.Treeview.Heading",
            background=[("active", "#E8EEF7")],
            foreground=[("active", TEXT)],
        )
        style.configure(
            "App.Vertical.TScrollbar",
            background="#CBD5E1",
            troughcolor=CARD,
            bordercolor=CARD,
            arrowcolor=MUTED,
            relief="flat",
            borderwidth=0,
            arrowsize=13,
            width=12,
        )
        style.map(
            "App.Vertical.TScrollbar",
            background=[("active", "#94A3B8"), ("pressed", "#64748B")],
        )
        style.configure(
            "App.Horizontal.TProgressbar",
            troughcolor="#E7ECF4",
            background=PRIMARY,
            bordercolor="#E7ECF4",
            lightcolor=PRIMARY,
            darkcolor=PRIMARY,
            thickness=10,
            borderwidth=0,
        )

    def _make_button(
        self,
        parent: tk.Widget,
        text: str,
        command,
        kind: str = "secondary",
        *,
        padx: int = 14,
        pady: int | None = None,
        font_size: int = 10,
        width: int | None = None,
    ) -> tk.Button:
        """自绘扁平按钮，保证禁用/悬停配色统一。"""
        if pady is None:
            pady = 7 if kind == "primary" else 6
        bg = CARD if kind == "secondary" else (BG if kind == "ghost" else PRIMARY)
        fg = TEXT if kind == "secondary" else (MUTED if kind == "ghost" else "#FFFFFF")
        active_bg = "#EEF3FB" if kind == "secondary" else ("#E7EEF8" if kind == "ghost" else PRIMARY_HOVER)
        active_fg = TEXT if kind != "primary" else "#FFFFFF"
        kwargs: dict[str, Any] = dict(
            text=text,
            command=command,
            font=ui_font(font_size, "bold" if kind == "primary" else "normal"),
            bg=bg,
            fg=fg,
            activebackground=active_bg,
            activeforeground=active_fg,
            disabledforeground=SUBTLE,
            relief="flat",
            bd=0,
            highlightthickness=1 if kind == "secondary" else 0,
            highlightbackground=BORDER,
            highlightcolor=BORDER,
            padx=padx,
            pady=pady,
            cursor="hand2",
            takefocus=True,
        )
        if width is not None:
            kwargs["width"] = width
        button = tk.Button(parent, **kwargs)
        button._kind = kind  # type: ignore[attr-defined]
        button._base_parent_bg = str(parent.cget("bg"))  # type: ignore[attr-defined]
        button._enabled = True  # type: ignore[attr-defined]
        return button

    def _set_button_enabled(self, button: tk.Button, enabled: bool) -> None:
        button._enabled = bool(enabled)  # type: ignore[attr-defined]
        kind = getattr(button, "_kind", "secondary")
        parent_bg = getattr(button, "_base_parent_bg", BG)
        if enabled:
            button.configure(state=tk.NORMAL, cursor="hand2", disabledforeground=SUBTLE)
            if kind == "primary":
                button.configure(
                    bg=PRIMARY,
                    fg="#FFFFFF",
                    activebackground=PRIMARY_HOVER,
                    activeforeground="#FFFFFF",
                )
            elif kind == "secondary":
                button.configure(bg=CARD, fg=TEXT, activebackground="#EEF3FB")
            else:
                button.configure(bg=parent_bg, fg="#47566C", activebackground="#E7EEF8")
        else:
            button.configure(state=tk.DISABLED, cursor="arrow")
            if kind == "primary":
                button.configure(bg=PRIMARY_DISABLED, disabledforeground="#FFFFFF")
            elif kind == "secondary":
                button.configure(bg="#F1F4F8", disabledforeground=SUBTLE)
            else:
                button.configure(bg=parent_bg, disabledforeground="#B8C3D3")

    # ------------------------------------------------------------------
    # 界面搭建
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        main = tk.Frame(self.root, bg=BG)
        main.pack(fill=tk.BOTH, expand=True, padx=22, pady=(15, 14))

        self._build_header(main)
        self._build_drop_zone(main)
        self._build_queue_toolbar(main)
        self._build_tree(main)
        self._build_options(main)
        self._build_bottom(main)

    def _build_header(self, parent: tk.Widget) -> None:
        header = tk.Frame(parent, bg=BG)
        header.pack(fill=tk.X, pady=(0, 0))

        title_box = tk.Frame(header, bg=BG)
        title_box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            title_box,
            text=APP_TITLE,
            font=ui_font(18, "bold"),
            bg=BG,
            fg=TEXT,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="直接提取 PDF 内嵌原图，按页序自动编号 · 不重新压缩",
            font=ui_font(9),
            bg=BG,
            fg=MUTED,
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        badge = tk.Label(
            header,
            text="本地处理 · 文件不上传",
            font=ui_font(9),
            bg=PRIMARY_SOFT,
            fg=PRIMARY,
            padx=11,
            pady=5,
        )
        badge.pack(side=tk.RIGHT, anchor="n", pady=(3, 0))

    def _build_drop_zone(self, parent: tk.Widget) -> None:
        drop_height = max(
            106, self._drop_title_linespace + self._small_linespace + 48
        )
        self.drop_zone = tk.Frame(
            parent,
            bg=DROP_BG,
            height=drop_height,
            highlightthickness=2,
            highlightbackground=DROP_BORDER,
            highlightcolor=DROP_BORDER,
            cursor="hand2",
        )
        self.drop_zone.pack(fill=tk.X, pady=(11, 11))
        self.drop_zone.pack_propagate(False)

        self.drop_content = tk.Frame(self.drop_zone, bg=DROP_BG)
        self.drop_content.place(relx=0.5, rely=0.5, anchor="center")

        # PDF 小图标（用画布绘制，不依赖图片资源）
        self.drop_icon = tk.Canvas(
            self.drop_content,
            width=46,
            height=54,
            bg=DROP_BG,
            highlightthickness=0,
            bd=0,
        )
        self.drop_icon.pack(side=tk.LEFT, padx=(0, 14))
        self.drop_icon.create_polygon(
            7, 2, 29, 2, 41, 14, 41, 52, 7, 52,
            fill=PRIMARY, outline="",
        )
        self.drop_icon.create_polygon(29, 2, 29, 14, 41, 14, fill="#9DBBF7", outline="")
        self.drop_icon.create_text(
            24, 33, text="PDF", fill="#FFFFFF", font=ui_font(9, "bold")
        )

        self.drop_text_frame = tk.Frame(self.drop_content, bg=DROP_BG)
        self.drop_text_frame.pack(side=tk.LEFT, padx=(0, 18))
        self.drop_title = tk.Label(
            self.drop_text_frame,
            text="把 PDF 拖到这里，支持批量拖入",
            font=ui_font(11, "bold"),
            bg=DROP_BG,
            fg=TEXT,
            anchor="w",
        )
        self.drop_title.pack(anchor="w")
        drop_sub_text = (
            "也可以拖入整个文件夹，自动找出里面的 PDF"
            if self.dnd_enabled
            else "拖拽组件不可用，请使用右侧按钮选择文件"
        )
        self.drop_subtitle = tk.Label(
            self.drop_text_frame,
            text=drop_sub_text,
            font=ui_font(9),
            bg=DROP_BG,
            fg=MUTED,
            anchor="w",
        )
        self.drop_subtitle.pack(anchor="w", pady=(2, 0))

        self.drop_buttons = tk.Frame(self.drop_content, bg=DROP_BG)
        self.drop_buttons.pack(side=tk.LEFT)
        self.choose_pdf_btn = self._make_button(
            self.drop_buttons,
            "选择 PDF 文件",
            self._choose_pdf_files,
            kind="primary",
            padx=14,
            pady=7,
            font_size=9,
        )
        self.choose_pdf_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.choose_folder_btn = self._make_button(
            self.drop_buttons,
            "选择文件夹",
            self._choose_folder,
            kind="secondary",
            padx=12,
            pady=6,
            font_size=9,
        )
        self.choose_folder_btn.pack(side=tk.LEFT)

        self._drop_widgets_bg = [
            self.drop_zone,
            self.drop_content,
            self.drop_icon,
            self.drop_text_frame,
            self.drop_title,
            self.drop_subtitle,
            self.drop_buttons,
        ]
        self._drop_click_widgets = [
            self.drop_zone,
            self.drop_content,
            self.drop_icon,
            self.drop_text_frame,
            self.drop_title,
            self.drop_subtitle,
        ]
        for widget in self._drop_click_widgets:
            widget.bind("<Button-1>", self._on_drop_zone_click)

    def _build_queue_toolbar(self, parent: tk.Widget) -> None:
        bar = tk.Frame(parent, bg=BG)
        bar.pack(fill=tk.X, pady=(0, 6))
        tk.Label(
            bar,
            textvariable=self.count_var,
            font=ui_font(10, "bold"),
            bg=BG,
            fg=TEXT,
        ).pack(side=tk.LEFT)

        self.clear_btn = self._make_button(
            bar, "清空列表", self._clear_list, kind="ghost", padx=9, pady=3, font_size=9
        )
        self.clear_btn.pack(side=tk.RIGHT, padx=(4, 0))
        self.remove_btn = self._make_button(
            bar, "移除选中", self._remove_selected, kind="ghost", padx=9, pady=3, font_size=9
        )
        self.remove_btn.pack(side=tk.RIGHT)

    def _build_tree(self, parent: tk.Widget) -> None:
        card = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill=tk.BOTH, expand=True)
        self.tree_wrap = tk.Frame(card, bg=CARD)
        self.tree_wrap.pack(fill=tk.BOTH, expand=True, padx=1, pady=1)

        self.tree = ttk.Treeview(
            self.tree_wrap,
            columns=("#", "file", "status", "count", "output"),
            show="headings",
            style="App.Treeview",
            selectmode="extended",
            height=4,
        )
        headers = [
            ("#", "#", 42, "center", False),
            ("file", "PDF 文件", 250, "w", True),
            ("status", "状态", 148, "w", False),
            ("count", "图片", 62, "center", False),
            ("output", "输出文件夹", 340, "w", True),
        ]
        for column, heading, width, anchor, stretch in headers:
            self.tree.heading(column, text=heading, anchor=anchor)
            self.tree.column(
                column,
                width=width,
                minwidth=40 if column in ("#", "count") else 110,
                anchor=anchor,
                stretch=stretch,
            )

        self.tree.tag_configure("error", foreground=DANGER)
        self.tree.tag_configure("running", foreground=PRIMARY)
        self.tree.tag_configure("muted", foreground=SUBTLE)

        self.tree_scroll = ttk.Scrollbar(
            self.tree_wrap,
            orient=tk.VERTICAL,
            command=self.tree.yview,
            style="App.Vertical.TScrollbar",
        )
        self.tree.configure(yscrollcommand=self.tree_scroll.set)
        self.tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.empty_hint = tk.Label(
            self.tree_wrap,
            text="还没有文件，拖入 PDF 开始吧",
            font=ui_font(10),
            bg=CARD,
            fg=SUBTLE,
        )
        self.empty_hint.place(relx=0.5, rely=0.5, anchor="center")

        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_buttons())
        self.tree.bind("<Double-1>", self._on_row_double_click)
        self.tree.bind("<Delete>", lambda _e: self._remove_selected())

    def _build_options(self, parent: tk.Widget) -> None:
        card = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill=tk.X, pady=(11, 10))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill=tk.X, padx=14, pady=10)

        row = tk.Frame(inner, bg=CARD)
        row.pack(fill=tk.X)
        tk.Label(
            row,
            text="输出位置",
            font=ui_font(10, "bold"),
            bg=CARD,
            fg=TEXT,
        ).pack(side=tk.LEFT, padx=(0, 10))

        seg = tk.Frame(row, bg=SEG_BG, highlightthickness=0)
        seg.pack(side=tk.LEFT)
        self.rb_same = tk.Radiobutton(
            seg,
            text="PDF 所在文件夹",
            variable=self.output_mode,
            value="same",
            command=self._on_output_mode_change,
            indicatoron=False,
            font=ui_font(9),
            bg=SEG_BG,
            fg=TEXT,
            activebackground="#E4EBF5",
            activeforeground=TEXT,
            selectcolor=SEG_ACTIVE,
            disabledforeground=SUBTLE,
            bd=0,
            relief="flat",
            offrelief="flat",
            highlightthickness=0,
            padx=11,
            pady=5,
            cursor="hand2",
        )
        self.rb_same.pack(side=tk.LEFT, padx=3, pady=3)
        self.rb_custom = tk.Radiobutton(
            seg,
            text="统一输出到",
            variable=self.output_mode,
            value="custom",
            command=self._on_output_mode_change,
            indicatoron=False,
            font=ui_font(9),
            bg=SEG_BG,
            fg=TEXT,
            activebackground="#E4EBF5",
            activeforeground=TEXT,
            selectcolor=SEG_ACTIVE,
            disabledforeground=SUBTLE,
            bd=0,
            relief="flat",
            offrelief="flat",
            highlightthickness=0,
            padx=11,
            pady=5,
            cursor="hand2",
        )
        self.rb_custom.pack(side=tk.LEFT, padx=(0, 3), pady=3)

        self.browse_btn = self._make_button(
            row, "浏览…", self._browse_output_dir, kind="secondary", padx=10, pady=5, font_size=9
        )
        self.browse_btn.pack(side=tk.RIGHT)
        self.custom_entry = tk.Entry(
            row,
            textvariable=self.custom_dir,
            font=ui_font(9),
            bg="#F8FAFC",
            fg=TEXT,
            disabledbackground="#F1F4F8",
            disabledforeground=SUBTLE,
            insertbackground=TEXT,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=PRIMARY,
            bd=0,
        )
        self.custom_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(10, 8), ipady=5)

        hint = tk.Label(
            inner,
            text="每个 PDF 单独存到「文件名_images」文件夹；同名时自动加序号，不会覆盖旧结果。",
            font=ui_font(9),
            bg=CARD,
            fg=MUTED,
            anchor="w",
        )
        hint.pack(fill=tk.X, pady=(7, 0))

    def _build_bottom(self, parent: tk.Widget) -> None:
        bottom = tk.Frame(parent, bg=BG)
        bottom.pack(fill=tk.X, pady=(0, 0))

        buttons = tk.Frame(bottom, bg=BG)
        buttons.pack(side=tk.RIGHT, padx=(14, 0), anchor="s")
        self.open_output_btn = self._make_button(
            buttons, "打开输出文件夹", self._open_output_folder, kind="ghost", padx=10, pady=8
        )
        self.open_output_btn.pack(side=tk.LEFT, padx=(0, 4))
        self.cancel_btn = self._make_button(
            buttons, "取消", self._cancel_run, kind="secondary", padx=13, pady=7
        )
        self.cancel_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.start_btn = self._make_button(
            buttons, "开始提取", self._start_extraction, kind="primary", padx=18, pady=8
        )
        self.start_btn.pack(side=tk.LEFT)

        progress_box = tk.Frame(bottom, bg=BG)
        progress_box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.status_label = tk.Label(
            progress_box,
            textvariable=self.status_var,
            font=ui_font(10),
            bg=BG,
            fg=MUTED,
            anchor="w",
            justify="left",
        )
        self.status_label.pack(fill=tk.X, anchor="w", pady=(0, 7))
        self.progress = ttk.Progressbar(
            progress_box,
            variable=self.progress_var,
            maximum=100.0,
            mode="determinate",
            style="App.Horizontal.TProgressbar",
        )
        self.progress.pack(fill=tk.X)

    # ------------------------------------------------------------------
    # 拖拽
    # ------------------------------------------------------------------

    def _setup_dnd(self) -> None:
        if not self.dnd_enabled:
            return
        try:
            # 根窗口 + 拖拽区及其子控件全部注册，确保拖到图标/文字上也能接收
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._on_drop)
            for widget in self._drop_click_widgets:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._on_drop)
                widget.dnd_bind("<<DropEnter>>", self._on_drop_enter)
                widget.dnd_bind("<<DropPosition>>", self._on_drop_position)
                widget.dnd_bind("<<DropLeave>>", self._on_drop_leave)
        except Exception:
            # 拖拽异常不应阻塞程序启动
            self.dnd_enabled = False
            self.drop_subtitle.configure(text="拖拽组件不可用，请使用右侧按钮选择文件")

    def _set_drop_active(self, active: bool) -> None:
        if self._drag_active == active:
            return
        self._drag_active = active
        bg = DROP_ACTIVE_BG if active else DROP_BG
        border = PRIMARY if active else DROP_BORDER
        self.drop_zone.configure(highlightbackground=border, highlightcolor=border)
        for widget in self._drop_widgets_bg:
            try:
                widget.configure(bg=bg)
            except tk.TclError:
                pass
        self.drop_icon.configure(bg=bg)
        # 重新绘制图标底色区域（画布背景变化即可）

    def _on_drop_enter(self, _event: Any) -> str:
        self._set_drop_active(True)
        return COPY

    def _on_drop_position(self, _event: Any) -> str:
        return COPY

    def _on_drop_leave(self, _event: Any) -> None:
        self._set_drop_active(False)

    @staticmethod
    def _manual_split_raw_drop(raw: str) -> list[str]:
        """按花括号/引号/空白切分原始路径串，保留 Windows 路径中的反斜杠。"""
        tokens: list[str] = []
        i = 0
        n = len(raw)
        while i < n:
            while i < n and raw[i].isspace():
                i += 1
            if i >= n:
                break
            if raw[i] == "{":
                depth = 0
                i += 1
                start = i
                while i < n:
                    if raw[i] == "{":
                        depth += 1
                    elif raw[i] == "}":
                        if depth == 0:
                            break
                        depth -= 1
                    i += 1
                tokens.append(raw[start:i])
                i += 1  # 跳过右花括号
            elif raw[i] == '"':
                i += 1
                start = i
                while i < n and raw[i] != '"':
                    i += 1
                tokens.append(raw[start:i])
                i += 1
            else:
                start = i
                while i < n and not raw[i].isspace():
                    i += 1
                tokens.append(raw[start:i])
        return [token for token in tokens if token]

    def _parse_drop_paths(self, raw_data: Any) -> list[str]:
        """兼容 Windows 原生拖拽/Tk 列表格式的路径解析。

        真实 TkDND 返回的是 Tcl 列表字符串（含花括号或转义反斜杠）；
        这里同时兼容未转义的原始 Windows 路径，避免 ``C:\\a\\b.pdf``
        被 splitlist 吞掉反斜杠后变成 ``C:ab.pdf``。
        """
        if isinstance(raw_data, (tuple, list)):
            return [str(item) for item in raw_data if str(item).strip()]
        raw = str(raw_data or "").strip()
        if not raw:
            return []

        def normalize_tokens(tokens: list[str]) -> tuple[list[str], int]:
            normalized: list[str] = []
            existing = 0
            for token in tokens:
                candidate = token
                try:
                    if not Path(candidate).exists() and "\\\\" in candidate:
                        unescaped = candidate.replace("\\\\", "\\")
                        if Path(unescaped).exists():
                            candidate = unescaped
                    if Path(candidate).exists():
                        existing += 1
                except OSError:
                    pass
                normalized.append(candidate)
            return normalized, existing

        # 1) 标准 Tcl 列表解析（真实 TkDND 数据通常走这里）
        tcl_tokens: list[str] = []
        try:
            tcl_tokens = [str(item) for item in self.root.tk.splitlist(raw)]
        except Exception:
            tcl_tokens = []
        tcl_norm, tcl_existing = normalize_tokens(tcl_tokens)

        # 2) 保留反斜杠的原始切分（兼容未按 Tcl 规则转义的数据）
        manual_tokens = self._manual_split_raw_drop(raw)
        manual_norm, manual_existing = normalize_tokens(manual_tokens)

        # 3) 按换行切分（部分拖拽来源逐行返回原始路径）
        line_norm: list[str] = []
        line_existing = 0
        has_newline = "\n" in raw or "\r" in raw
        if has_newline:
            raw_lines: list[str] = []
            for line in raw.splitlines():
                text = line.strip()
                if not text:
                    continue
                if len(text) >= 2 and text[0] == "{" and text[-1] == "}":
                    text = text[1:-1]
                elif len(text) >= 2 and text[0] == '"' and text[-1] == '"':
                    text = text[1:-1]
                if text:
                    raw_lines.append(text)
            line_norm, line_existing = normalize_tokens(raw_lines)

        # 有效路径最多的方案胜出；并列时优先保留反斜杠 / 按行解析
        candidates: list[tuple[int, int, list[str]]] = [
            (manual_existing, 2, manual_norm),
            (tcl_existing, 1, tcl_norm),
        ]
        if has_newline:
            candidates.append((line_existing, 3, line_norm))
        best_existing, _priority, best_tokens = max(
            candidates, key=lambda item: (item[0], item[1])
        )
        if best_existing > 0:
            return best_tokens
        if has_newline and line_norm:
            return line_norm
        return manual_norm or tcl_norm

    def _on_drop(self, event: Any) -> str:
        self._set_drop_active(False)
        if self.running:
            self._set_status("正在提取中，请等待当前任务完成后再添加文件", "muted")
            return COPY
        raw_data = getattr(event, "data", "")
        paths = self._parse_drop_paths(raw_data)
        self._add_paths(paths)
        return COPY

    def _on_drop_zone_click(self, _event: Any = None) -> None:
        if not self.running:
            self._choose_pdf_files()

    # ------------------------------------------------------------------
    # 添加/移除列表
    # ------------------------------------------------------------------

    def _choose_pdf_files(self) -> None:
        if self.running:
            return
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="选择漫画 PDF（可多选）",
            filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")],
        )
        if paths:
            self._add_paths(list(paths))

    def _choose_folder(self) -> None:
        if self.running:
            return
        folder = filedialog.askdirectory(parent=self.root, title="选择包含 PDF 的文件夹")
        if folder:
            self._add_paths([folder])

    def _add_paths(self, raw_paths: Iterable[str]) -> None:
        if self.running:
            return
        found = expand_pdf_paths(raw_paths)
        if not found:
            self._set_status("没有找到 PDF 文件（支持 .pdf 文件或包含 PDF 的文件夹）", "muted")
            return

        existing = {
            os.path.normcase(str(item.path)) for item in self.items.values()
        }
        added = 0
        skipped = 0
        for path in sorted(found, key=lambda p: natural_sort_key(str(p))):
            key = os.path.normcase(str(path))
            if key in existing:
                skipped += 1
                continue
            existing.add(key)
            self._row_counter += 1
            iid = f"row{self._row_counter}"
            item = QueueItem(iid=iid, path=path)
            self.items[iid] = item
            self.order.append(iid)
            self.tree.insert(
                "",
                tk.END,
                iid=iid,
                values=(len(self.order), path.name, item.status, item.count_text, item.output_text),
            )
            added += 1

        self._renumber_rows()
        self.empty_hint.place_forget()
        self._update_count_label()
        self._update_buttons()
        if added:
            if skipped:
                self._set_status(f"已添加 {added} 个 PDF，跳过 {skipped} 个重复项", "normal")
            else:
                self._set_status(f"已添加 {added} 个 PDF，准备就绪", "normal")
        else:
            self._set_status("这些 PDF 已经在列表中了", "muted")

    def _remove_selected(self) -> None:
        if self.running:
            return
        selection = list(self.tree.selection())
        if not selection:
            return
        for iid in selection:
            try:
                self.tree.delete(iid)
            except tk.TclError:
                pass
            self.items.pop(iid, None)
            if iid in self.order:
                self.order.remove(iid)
        if not self.order:
            self.empty_hint.place(relx=0.5, rely=0.5, anchor="center")
        self._renumber_rows()
        self._update_count_label()
        self._update_buttons()
        self._set_status(f"已移除 {len(selection)} 个文件", "muted")

    def _clear_list(self) -> None:
        if self.running:
            return
        for iid in list(self.order):
            try:
                self.tree.delete(iid)
            except tk.TclError:
                pass
        self.items.clear()
        self.order.clear()
        self.last_output_dir = None
        self.progress_var.set(0.0)
        self.empty_hint.place(relx=0.5, rely=0.5, anchor="center")
        self._update_count_label()
        self._update_buttons()
        self._set_status("列表已清空", "muted")

    def _renumber_rows(self) -> None:
        for index, iid in enumerate(self.order, start=1):
            item = self.items.get(iid)
            if item is None:
                continue
            self.tree.set(iid, "#", str(index))

    def _refresh_row(self, item: QueueItem, tags: tuple[str, ...] = ()) -> None:
        try:
            index = self.order.index(item.iid) + 1
            self.tree.item(
                item.iid,
                values=(
                    index,
                    item.path.name,
                    item.status,
                    item.count_text,
                    item.output_text,
                ),
                tags=tags,
            )
        except (tk.TclError, ValueError):
            pass

    # ------------------------------------------------------------------
    # 输出位置
    # ------------------------------------------------------------------

    def _on_output_mode_change(self) -> None:
        self._refresh_output_controls()
        self._update_buttons()
        if self.output_mode.get() == "custom" and not self.custom_dir.get().strip():
            self.custom_entry.focus_set()

    def _refresh_output_controls(self) -> None:
        custom_selected = self.output_mode.get() == "custom"
        editable = custom_selected and not self.running
        self.custom_entry.configure(
            state=tk.NORMAL if editable else tk.DISABLED,
            bg="#FFFFFF" if editable else "#F1F4F8",
        )
        self._set_button_enabled(self.browse_btn, editable)

        # 重绘分段单选按钮配色
        same_selected = not custom_selected
        self.rb_same.configure(
            bg=SEG_ACTIVE if same_selected else SEG_BG,
            fg=PRIMARY if same_selected else TEXT,
            activeforeground=PRIMARY if same_selected else TEXT,
        )
        self.rb_custom.configure(
            bg=SEG_ACTIVE if custom_selected else SEG_BG,
            fg=PRIMARY if custom_selected else TEXT,
            activeforeground=PRIMARY if custom_selected else TEXT,
        )
        radio_state = tk.DISABLED if self.running else tk.NORMAL
        self.rb_same.configure(state=radio_state, cursor="arrow" if self.running else "hand2")
        self.rb_custom.configure(state=radio_state, cursor="arrow" if self.running else "hand2")

    def _browse_output_dir(self) -> None:
        if self.running:
            return
        initial = self.custom_dir.get().strip()
        if not initial or not Path(initial).expanduser().is_dir():
            initial = str(Path.home())
        chosen = filedialog.askdirectory(
            parent=self.root, title="选择输出文件夹", initialdir=initial
        )
        if chosen:
            self.custom_dir.set(chosen)
            self.output_mode.set("custom")
            self._on_output_mode_change()

    def _resolve_output_root(self) -> tuple[bool, Path | None]:
        if self.output_mode.get() != "custom":
            return True, None
        text = self.custom_dir.get().strip()
        if not text:
            messagebox.showinfo(
                "请选择输出文件夹",
                "已选择「统一输出到」，请先填写或浏览选择一个输出文件夹。",
                parent=self.root,
            )
            self.custom_entry.focus_set()
            return False, None
        target = Path(text).expanduser()
        try:
            target = target.resolve()
            if target.exists() and not target.is_dir():
                raise NotADirectoryError("该路径不是文件夹")
            target.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            messagebox.showerror(
                "输出文件夹不可用",
                f"无法使用这个输出文件夹：\n{target}\n\n{exc}",
                parent=self.root,
            )
            return False, None
        return True, target

    # ------------------------------------------------------------------
    # 状态与按钮
    # ------------------------------------------------------------------

    def _set_status(self, text: str, kind: str = "normal") -> None:
        colors = {
            "normal": TEXT,
            "muted": MUTED,
            "success": SUCCESS,
            "error": DANGER,
            "primary": PRIMARY,
        }
        self.status_var.set(text)
        self.status_label.configure(fg=colors.get(kind, TEXT))

    def _pending_ids(self) -> list[str]:
        return [iid for iid in self.order if self.items[iid].status != "完成"]

    def _update_count_label(self) -> None:
        total = len(self.order)
        pending = len(self._pending_ids()) if self.items else 0
        if total == 0:
            self.count_var.set("待提取列表 · 0 个 PDF")
        elif pending == total:
            self.count_var.set(f"待提取列表 · {total} 个 PDF")
        elif pending == 0:
            self.count_var.set(f"待提取列表 · {total} 个 PDF（已全部完成）")
        else:
            self.count_var.set(f"待提取列表 · 共 {total} 个 PDF（待提取 {pending}）")

    def _update_buttons(self) -> None:
        has_items = bool(self.order)
        has_pending = bool(self._pending_ids()) if has_items else False
        selection = bool(self.tree.selection()) if has_items else False

        self._set_button_enabled(self.start_btn, (not self.running) and has_pending)
        self._set_button_enabled(self.cancel_btn, self.running)
        self._set_button_enabled(self.remove_btn, (not self.running) and selection)
        self._set_button_enabled(self.clear_btn, (not self.running) and has_items)
        self._set_button_enabled(self.choose_pdf_btn, not self.running)
        self._set_button_enabled(self.choose_folder_btn, not self.running)

        can_open = (not self.running) and self.last_output_dir is not None and self.last_output_dir.exists()
        self._set_button_enabled(self.open_output_btn, can_open)
        if hasattr(self, "browse_btn"):
            editable = (not self.running) and self.output_mode.get() == "custom"
            self._set_button_enabled(self.browse_btn, editable)

    # ------------------------------------------------------------------
    # 开始 / 取消 / 工作线程
    # ------------------------------------------------------------------

    def _start_extraction(self) -> None:
        if self.running:
            return
        if not self.order:
            self._set_status("请先拖入或选择 PDF 文件", "muted")
            return
        targets = self._pending_ids()
        if not targets:
            self._set_status("列表中的 PDF 都已经提取完成，可添加新文件", "muted")
            self._update_buttons()
            return

        ok, output_root = self._resolve_output_root()
        if not ok:
            return

        self._close_when_done = False
        self._close_requested = False
        self.cancel_event = threading.Event()
        self.running = True

        self._run_total = len(targets)
        self._run_success = 0
        self._run_failed = 0
        self._run_images = 0
        self._run_rendered = 0
        self._run_warnings = 0

        snapshots: list[tuple[str, Path]] = []
        for iid in targets:
            item = self.items[iid]
            item.status = "排队中"
            item.count_text = "—"
            item.output_text = "—"
            item.output_dir = None
            item.error = None
            item.warning_count = 0
            item.rendered_pages = 0
            item.warning_messages = []
            self._refresh_row(item, tags=("muted",))
            snapshots.append((iid, item.path))

        self.progress_var.set(0.0)
        self._set_status(f"准备提取 {len(snapshots)} 个 PDF…", "normal")
        self._refresh_output_controls()
        self._update_buttons()
        self._update_count_label()
        self.cancel_btn.configure(state=tk.NORMAL, cursor="hand2")

        # 清空上一次残留事件
        while True:
            try:
                self.events.get_nowait()
            except queue.Empty:
                break

        self.worker = threading.Thread(
            target=self._worker_main,
            args=(snapshots, output_root, self.cancel_event),
            daemon=True,
            name="pdf-extract-worker",
        )
        self.worker.start()

    def _worker_main(
        self,
        snapshots: list[tuple[str, Path]],
        output_root: Path | None,
        cancel_event: threading.Event,
    ) -> None:
        total = len(snapshots)
        for pos, (iid, path) in enumerate(snapshots):
            if cancel_event.is_set():
                break
            self.events.put(("file_start", iid, pos, total, path.name))

            def on_progress(
                pages_done: int,
                pages_total: int,
                count: int,
                _iid: str = iid,
                _pos: int = pos,
                _total: int = total,
            ) -> None:
                self.events.put(
                    ("progress", _iid, _pos, _total, pages_done, pages_total, count)
                )

            try:
                result = extract_pdf(
                    path,
                    output_root=output_root,
                    render_dpi=DEFAULT_RENDER_DPI,
                    progress=on_progress,
                    cancel_event=cancel_event,
                )
            except PdfExtractionError as exc:
                self.events.put(("file_error", iid, str(exc)))
                continue
            except Exception as exc:  # pragma: no cover - 防御性兜底
                self.events.put(("file_error", iid, f"意外错误：{type(exc).__name__}: {exc}"))
                continue
            self.events.put(("file_done", iid, result))
            if result.cancelled:
                break
        self.events.put(("all_done",))

    def _cancel_run(self) -> None:
        if not self.running:
            return
        self.cancel_event.set()
        self._set_button_enabled(self.cancel_btn, False)
        self._set_status("正在取消，请稍候…", "muted")

    def _poll_events(self) -> None:
        if not self._alive:
            return
        try:
            while True:
                event = self.events.get_nowait()
                self._handle_event(event)
                if not self._alive:
                    return
        except queue.Empty:
            pass
        if self._alive:
            self._poll_job = self.root.after(70, self._poll_events)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "file_start":
            _, iid, pos, total, filename = event
            item = self.items.get(iid)
            if item is None:
                return
            item.status = "正在提取"
            self._refresh_row(item, tags=("running",))
            self.progress_var.set((pos / max(total, 1)) * 100.0)
            self._set_status(f"正在提取 {pos + 1}/{total}：{filename}", "normal")

        elif kind == "progress":
            _, iid, pos, total, pages_done, pages_total, count = event
            item = self.items.get(iid)
            if item is not None:
                if count > 0 or pages_done > 0:
                    item.count_text = str(count)
                    self._refresh_row(item, tags=("running",))
            fraction = (pages_done / pages_total) if pages_total else 0.0
            overall = ((pos + max(0.0, min(1.0, fraction))) / max(total, 1)) * 100.0
            self.progress_var.set(overall)
            if item is not None:
                self._set_status(
                    f"正在提取 {pos + 1}/{total}：{item.path.name} · 第 {pages_done}/{pages_total} 页",
                    "normal",
                )

        elif kind == "file_error":
            _, iid, message = event
            item = self.items.get(iid)
            if item is None:
                return
            item.status = "失败"
            item.error = message
            item.count_text = "—"
            item.output_text = message
            item.output_dir = None
            self._refresh_row(item, tags=("error",))
            self._run_failed += 1

        elif kind == "file_done":
            _, iid, result = event
            item = self.items.get(iid)
            if item is None:
                return
            result: ExtractResult
            self._run_images += result.image_count
            if result.cancelled:
                item.status = "已取消"
                item.count_text = str(result.image_count)
                item.output_dir = result.output_dir
                item.output_text = str(result.output_dir) if result.output_dir else "—"
                item.warning_count = result.warning_count
                item.rendered_pages = result.rendered_pages
                item.warning_messages = list(result.warnings)
                self._refresh_row(item, tags=("muted",))
                if result.output_dir is not None:
                    self.last_output_dir = result.output_dir
            else:
                item.status = "完成"
                item.error = None
                item.count_text = str(result.image_count)
                item.output_dir = result.output_dir
                item.output_text = str(result.output_dir) if result.output_dir else "—"
                item.warning_count = result.warning_count
                item.rendered_pages = result.rendered_pages
                item.warning_messages = list(result.warnings)
                self._refresh_row(item, tags=())
                self._run_success += 1
                self._run_rendered += result.rendered_pages
                self._run_warnings += result.warning_count
                if result.output_dir is not None:
                    self.last_output_dir = result.output_dir

        elif kind == "all_done":
            self._finish_run()

    def _finish_run(self) -> None:
        if not self.running:
            return
        self.running = False
        cancelled = self.cancel_event.is_set()

        # 因取消而未轮到/未写完的行统一标记为已取消
        for iid in self.order:
            item = self.items[iid]
            if item.status in ("排队中", "正在提取"):
                item.status = "已取消"
                item.count_text = "—"
                item.output_text = "—"
                item.output_dir = None
                self._refresh_row(item, tags=("muted",))

        self.progress_var.set(100.0)
        self._refresh_output_controls()
        self._update_count_label()

        if cancelled:
            pieces = [f"已取消：已完成 {self._run_success}/{self._run_total} 个文件"]
            if self._run_images:
                pieces.append(f"已保存 {self._run_images} 张图片")
            if self._run_failed:
                pieces.append(f"失败 {self._run_failed} 个")
            message = " · ".join(pieces)
            self._set_status(message, "muted")
        elif self._run_failed:
            pieces = [f"提取结束：成功 {self._run_success} 个，失败 {self._run_failed} 个"]
            if self._run_images:
                pieces.append(f"共 {self._run_images} 张图片")
            message = " · ".join(pieces)
            self._set_status(message, "error" if self._run_success == 0 else "normal")
        else:
            message = f"提取完成：{self._run_success} 个 PDF，共 {self._run_images} 张图片"
            if self._run_rendered:
                message += f"（其中 {self._run_rendered} 页无内嵌图片，已整页渲染）"
            if self._run_warnings:
                message += f"，另有 {self._run_warnings} 条提示"
            self._set_status(message, "success")

        self._update_buttons()

        if self._close_when_done:
            self._alive = False
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------
    # 打开输出文件夹 / 双击行 / 关闭
    # ------------------------------------------------------------------

    def _open_path(self, path: Path) -> bool:
        try:
            if not path.exists():
                messagebox.showwarning("文件夹不存在", f"找不到文件夹：\n{path}", parent=self.root)
                return False
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
            return True
        except Exception as exc:
            messagebox.showerror("无法打开文件夹", f"打开文件夹失败：\n{path}\n\n{exc}", parent=self.root)
            return False

    def _open_output_folder(self) -> None:
        if self.running:
            return
        selection = list(self.tree.selection())
        if len(selection) == 1:
            item = self.items.get(selection[0])
            if item is not None and item.output_dir is not None and item.output_dir.exists():
                self._open_path(item.output_dir)
                return
        if self.last_output_dir is not None and self.last_output_dir.exists():
            self._open_path(self.last_output_dir)
            return
        messagebox.showinfo("还没有输出文件夹", "完成一次提取后，就可以在这里打开输出文件夹。", parent=self.root)

    def _on_row_double_click(self, event: Any) -> None:
        if self.running:
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        item = self.items.get(iid)
        if item is None:
            return
        if item.output_dir is not None and item.output_dir.exists():
            self._open_path(item.output_dir)
        elif item.error:
            messagebox.showerror(
                "提取失败",
                f"{item.path.name}\n\n{item.error}",
                parent=self.root,
            )

    def _on_close(self) -> None:
        if self._close_requested:
            return
        if self.running:
            if not messagebox.askyesno(
                "正在提取",
                "提取尚未完成，确定要取消并退出吗？",
                parent=self.root,
            ):
                return
            self._close_requested = True
            self._close_when_done = True
            self.cancel_event.set()
            self._set_button_enabled(self.cancel_btn, False)
            self._set_status("正在取消并退出…", "muted")
            return
        self._alive = False
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except Exception:
                pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


# ---------------------------------------------------------------------------
# 自检入口（用于打包后自动验证 EXE 内部组件，不影响正常使用）
# ---------------------------------------------------------------------------


def run_selftest(pdf_path: str, output_root: str, report_path: str) -> int:
    report: dict[str, Any] = {"ok": False}
    try:
        result = extract_pdf(Path(pdf_path), output_root=Path(output_root))
        report = {
            "ok": True,
            "page_count": result.page_count,
            "image_count": result.image_count,
            "rendered_pages": result.rendered_pages,
            "output_dir": str(result.output_dir),
            "files": [
                {
                    "name": item.name,
                    "size": item.path.stat().st_size,
                    "source": item.source,
                    "width": item.width,
                    "height": item.height,
                    "page": item.page,
                }
                for item in result.files
            ],
        }
        code = 0
    except Exception as exc:
        report = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        code = 1
    try:
        Path(report_path).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        code = 1
    return code


def run_gui_selftest(report_path: str) -> int:
    report: dict[str, Any] = {"ok": False}
    root: tk.Tk | None = None
    try:
        root, dnd_enabled = create_root()
        root.withdraw()
        frame = tk.Frame(root)
        dnd_registered = False
        dnd_version = ""
        if dnd_enabled:
            frame.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
            frame.dnd_bind("<<Drop>>", lambda _e: COPY)  # type: ignore[attr-defined]
            dnd_registered = True
            dnd_version = str(
                getattr(root, "TkdndVersion", "")
                or getattr(_tkdnd_module, "TkdndVersion", "")
            )
        root.update_idletasks()
        report = {
            "ok": True,
            "dnd_enabled": dnd_enabled,
            "dnd_registered": dnd_registered,
            "dnd_version": dnd_version,
            "tk_patchlevel": str(root.tk.call("info", "patchlevel")),
            "tcl_version": str(root.tk.call("info", "tclversion")),
        }
        code = 0
    except Exception as exc:
        report = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        code = 1
    finally:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
    try:
        Path(report_path).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        code = 1
    return code


def _write_crash_log(exc: BaseException) -> None:
    try:
        import tempfile

        log_path = Path(tempfile.gettempdir()) / "ComicPDFImageExtractor_crash.log"
        log_path.write_text(
            "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
            encoding="utf-8",
        )
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 4 and args[0] == "--selftest":
        return run_selftest(args[1], args[2], args[3])
    if len(args) >= 2 and args[0] == "--gui-selftest":
        return run_gui_selftest(args[1])

    enable_dpi_awareness()
    root: tk.Tk | None = None
    try:
        root, dnd_enabled = create_root()
        ComicExtractorApp(root, dnd_enabled)
        root.mainloop()
        return 0
    except Exception as exc:
        _write_crash_log(exc)
        try:
            messagebox.showerror(
                "启动失败",
                f"{APP_TITLE} 启动失败：\n{exc}\n\n详细错误已写入临时目录的 ComicPDFImageExtractor_crash.log。",
            )
        except Exception:
            pass
        try:
            if root is not None:
                root.destroy()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

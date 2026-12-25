"""Interactive hierarchical preview window with tri-state checkboxes and live image preview."""

from __future__ import annotations

import base64
import contextlib
import io
import os
import platform
import subprocess
import threading
import tkinter as tk
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageOps

from photo_sorter.core.constants import SUPPORTED_VIDEO_EXTENSIONS
from photo_sorter.core.models import (
    DateSource,
    FileOperation,
    OperationMode,
    OperationStatus,
)
from photo_sorter.ui.dialogs import show_custom_message
from photo_sorter.ui.theme import (
    ACCENT_COLOR,
    BG_COLOR,
    ELEVATED_COLOR,
    ERROR_COLOR,
    FONT_FAMILY,
    FONT_NORMAL,
    FONT_SMALL,
    FONT_TITLE,
    FRAME_COLOR,
    MUTED_TEXT_COLOR,
    SUCCESS_COLOR,
    TEXT_COLOR,
    WARNING_COLOR,
)

ConfirmCallback = Callable[[list[FileOperation]], None]

PREVIEW_MAX_WIDTH = 340
PREVIEW_MAX_HEIGHT = 300
_THUMBNAIL_CACHE_LIMIT = 48


@dataclass(frozen=True)
class PreviewPayload:
    """Loaded thumbnail image (if image) and basic file metrics for the inspector pane."""

    image: Image.Image | None
    resolution: tuple[int, int] | None
    file_size: int
    is_video: bool
    error: str | None = None


def format_file_size(size_bytes: int) -> str:
    """Format byte size into human-readable units."""
    if size_bytes < 0:
        return "Unknown"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.2f} MB"
    return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def load_preview_payload(
    file_path: str,
    max_size: tuple[int, int] = (PREVIEW_MAX_WIDTH, PREVIEW_MAX_HEIGHT),
) -> PreviewPayload:
    """Load an EXIF-oriented PIL thumbnail and resolution for an image, or metadata for video."""
    if not os.path.isfile(file_path):
        return PreviewPayload(
            image=None,
            resolution=None,
            file_size=-1,
            is_video=False,
            error="File not found on disk.",
        )

    try:
        file_size = os.path.getsize(file_path)
    except OSError:
        file_size = -1

    ext = os.path.splitext(file_path)[1].lower()
    if ext in SUPPORTED_VIDEO_EXTENSIONS:
        return PreviewPayload(
            image=None,
            resolution=None,
            file_size=file_size,
            is_video=True,
        )

    try:
        with Image.open(file_path) as raw_img:
            img = ImageOps.exif_transpose(raw_img)
            orig_size = img.size
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            thumb = img.copy()
            thumb.thumbnail(max_size, Image.Resampling.LANCZOS)
        return PreviewPayload(
            image=thumb,
            resolution=orig_size,
            file_size=file_size,
            is_video=False,
        )
    except Exception as exc:
        return PreviewPayload(
            image=None,
            resolution=None,
            file_size=file_size,
            is_video=False,
            error=f"Could not preview ({ext or 'no extension'}): {exc}",
        )


def open_in_system_viewer(file_path: str) -> None:
    """Open a file using the operating system's default application."""
    if not os.path.exists(file_path):
        return
    system = platform.system()
    if system == "Windows":
        os.startfile(file_path)  # type: ignore[attr-defined]
    elif system == "Darwin":
        subprocess.Popen(["open", file_path])
    else:
        subprocess.Popen(["xdg-open", file_path])


def reveal_in_file_manager(file_path: str) -> None:
    """Open the containing folder and highlight the file when supported."""
    if not os.path.exists(file_path):
        return
    system = platform.system()
    abs_path = os.path.abspath(file_path)
    if system == "Windows":
        subprocess.Popen(["explorer", "/select,", abs_path])
    elif system == "Darwin":
        subprocess.Popen(["open", "-R", abs_path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(abs_path)])


def create_checkbox_images() -> dict[str, tk.PhotoImage]:
    """Generate checked, unchecked, and partial checkbox icons for ttk.Treeview."""
    images: dict[str, tk.PhotoImage] = {}
    size = 18

    def to_photo(pil_img: Image.Image) -> tk.PhotoImage:
        buf = io.BytesIO()
        pil_img.save(buf, format="PNG")
        return tk.PhotoImage(data=base64.b64encode(buf.getvalue()))

    checked = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(checked)
    draw.rectangle((2, 2, size - 2, size - 2), fill=ACCENT_COLOR, outline="white", width=2)
    images["checked"] = to_photo(checked)

    unchecked = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(unchecked)
    draw.rectangle((2, 2, size - 2, size - 2), fill=(0, 0, 0, 0), outline="white", width=2)
    images["unchecked"] = to_photo(unchecked)

    partial = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(partial)
    draw.rectangle((2, 2, size - 2, size - 2), fill=(0, 0, 0, 0), outline="white", width=2)
    draw.line((5, size // 2, size - 5, size // 2), fill="white", width=3)
    images["partial"] = to_photo(partial)

    return images


class PreviewWindow(ctk.CTkToplevel):
    """Modal preview tree allowing selective confirmation and live media inspection."""

    def __init__(
        self,
        master: tk.Misc,
        operations: list[FileOperation],
        mode: OperationMode,
        checkbox_images: dict[str, tk.PhotoImage],
        on_confirm: ConfirmCallback,
    ) -> None:
        super().__init__(master)
        self.title("Preview and Confirmation")
        self.geometry("1420x790")
        self.minsize(1060, 640)
        self.configure(fg_color=BG_COLOR)
        self.transient(master)

        self._operations = operations
        self._mode = mode
        self._checkbox_images = checkbox_images
        self._on_confirm = on_confirm
        self._item_states: dict[str, bool | None] = {}
        self._item_ops: dict[str, FileOperation] = {}

        self._preview_request_id = 0
        self._current_preview_op: FileOperation | None = None
        self._current_ctk_image: ctk.CTkImage | None = None
        self._showing_image = False
        self._thumb_cache: OrderedDict[str, PreviewPayload] = OrderedDict()

        self._build_ui()
        self._populate_tree()
        self._update_summary_label()

        self.update_idletasks()
        self.after(50, self._safe_grab)

    def _safe_grab(self) -> None:
        if self.winfo_exists():
            with contextlib.suppress(tk.TclError):
                self.grab_set()

    def _build_ui(self) -> None:
        self._configure_treeview_style()

        header_frame = ctk.CTkFrame(self, fg_color=FRAME_COLOR, corner_radius=10)
        header_frame.pack(fill="x", padx=20, pady=(16, 8))

        self.lbl_summary = ctk.CTkLabel(
            header_frame, text="", font=FONT_NORMAL, text_color=TEXT_COLOR, anchor="w"
        )
        self.lbl_summary.pack(fill="x", padx=16, pady=10)

        # Split pane: left = hierarchical tree, right = image & metadata inspector
        paned = tk.PanedWindow(
            self,
            orient=tk.HORIZONTAL,
            bg=BG_COLOR,
            sashwidth=6,
            sashrelief="flat",
            bd=0,
        )
        paned.pack(expand=True, fill="both", padx=20, pady=8)

        tree_frame = ctk.CTkFrame(paned, fg_color=FRAME_COLOR, corner_radius=10)
        paned.add(tree_frame, minsize=680, stretch="always")

        scroll_y = ttk.Scrollbar(tree_frame, orient="vertical")
        scroll_y.pack(side="right", fill="y")
        scroll_x = ttk.Scrollbar(tree_frame, orient="horizontal")
        scroll_x.pack(side="bottom", fill="x")

        self.tree = ttk.Treeview(
            tree_frame,
            columns=("DateSource", "Warning", "OriginalPath"),
            show="tree headings",
            selectmode="browse",
            yscrollcommand=scroll_y.set,
            xscrollcommand=scroll_x.set,
        )
        scroll_y.configure(command=self.tree.yview)
        scroll_x.configure(command=self.tree.xview)

        self.tree.heading("#0", text="New Hierarchical Path")
        self.tree.heading("DateSource", text="Source")
        self.tree.heading("Warning", text="Warning")
        self.tree.heading("OriginalPath", text="Original Path")

        self.tree.column("#0", width=360, stretch=tk.NO)
        self.tree.column("DateSource", width=85, anchor="center", stretch=tk.NO)
        self.tree.column("Warning", width=210, anchor="w", stretch=tk.NO)
        self.tree.column("OriginalPath", width=340, anchor="w")
        self.tree.pack(expand=True, fill="both", padx=2, pady=2)

        self.tree.tag_configure("duplicate_item", foreground=ERROR_COLOR)
        self.tree.tag_configure("already_item", foreground=SUCCESS_COLOR)
        self.tree.tag_configure("warning_item", foreground=WARNING_COLOR)

        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", self._on_tree_double_click)

        # Right pane: image preview & metadata inspector
        inspector_frame = ctk.CTkFrame(paned, fg_color=FRAME_COLOR, corner_radius=10, width=380)
        paned.add(inspector_frame, minsize=340, stretch="never")
        self._build_inspector_panel(inspector_frame)

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(pady=(8, 14))

        ctk.CTkButton(
            btn_frame,
            text="Ready Only",
            command=self.select_ready_only,
            width=115,
            font=FONT_NORMAL,
            fg_color="#333333",
            hover_color="#444444",
        ).pack(side="left", padx=5)
        ctk.CTkButton(
            btn_frame,
            text="Skip Warnings",
            command=self.deselect_warnings,
            width=125,
            font=FONT_NORMAL,
            fg_color="#333333",
            hover_color="#444444",
        ).pack(side="left", padx=5)
        ctk.CTkButton(
            btn_frame,
            text="Select All",
            command=self.select_all,
            width=125,
            font=FONT_NORMAL,
            fg_color="#333333",
            hover_color="#444444",
        ).pack(side="left", padx=5)
        ctk.CTkButton(
            btn_frame,
            text="Deselect All",
            command=self.deselect_all,
            width=130,
            font=FONT_NORMAL,
            fg_color="#333333",
            hover_color="#444444",
        ).pack(side="left", padx=5)
        ctk.CTkButton(
            btn_frame,
            text="Invert Selection",
            command=self.invert_selection,
            width=135,
            font=FONT_NORMAL,
            fg_color="#333333",
            hover_color="#444444",
        ).pack(side="left", padx=5)

        action_label = "Copy Selected" if self._mode == OperationMode.COPY else "Move Selected"
        ctk.CTkButton(
            btn_frame,
            text=action_label,
            command=self._handle_confirm,
            font=FONT_TITLE,
            width=170,
        ).pack(side="left", padx=20)

        lbl_hint = ctk.CTkLabel(
            self,
            text=(
                "Click or use ↑/↓ arrows to preview  |  Double-click to open in system viewer  |  "
                "Red: duplicate | Green: already organized | Yellow: warning"
            ),
            font=FONT_SMALL,
            text_color=MUTED_TEXT_COLOR,
        )
        lbl_hint.pack(pady=(0, 10))

    def _build_inspector_panel(self, parent: ctk.CTkFrame) -> None:
        ctk.CTkLabel(parent, text="File Inspector", font=FONT_TITLE).pack(
            anchor="w", padx=14, pady=(12, 6)
        )

        # Thumbnail display box
        thumb_box = ctk.CTkFrame(
            parent,
            fg_color=BG_COLOR,
            corner_radius=8,
            width=PREVIEW_MAX_WIDTH + 16,
            height=PREVIEW_MAX_HEIGHT + 16,
        )
        thumb_box.pack(padx=14, pady=(0, 10), fill="x")
        thumb_box.pack_propagate(False)

        self.lbl_preview_text = ctk.CTkLabel(
            thumb_box,
            text="Select a file\nto preview it here",
            font=FONT_NORMAL,
            text_color=MUTED_TEXT_COLOR,
            justify="center",
            wraplength=PREVIEW_MAX_WIDTH - 20,
        )
        self.lbl_preview_text.pack(expand=True, fill="both", padx=8, pady=8)

        self.lbl_preview_image = ctk.CTkLabel(thumb_box, text="")

        # Metadata readout box
        self.txt_meta = ctk.CTkTextbox(
            parent,
            wrap="word",
            font=FONT_SMALL,
            fg_color=ELEVATED_COLOR,
            text_color=TEXT_COLOR,
            height=175,
        )
        self.txt_meta.pack(padx=14, pady=(0, 10), fill="both", expand=True)
        self._set_meta_text("No file selected.")

        # Quick external actions
        actions_row = ctk.CTkFrame(parent, fg_color="transparent")
        actions_row.pack(fill="x", padx=14, pady=(0, 12))

        self.btn_open_file = ctk.CTkButton(
            actions_row,
            text="Open file",
            font=FONT_SMALL,
            fg_color="#2a2a2a",
            hover_color="#3c3c3c",
            state="disabled",
            command=self._open_selected_file,
        )
        self.btn_open_file.pack(side="left", expand=True, fill="x", padx=(0, 5))

        self.btn_reveal_folder = ctk.CTkButton(
            actions_row,
            text="Open folder",
            font=FONT_SMALL,
            fg_color="#2a2a2a",
            hover_color="#3c3c3c",
            state="disabled",
            command=self._reveal_selected_file,
        )
        self.btn_reveal_folder.pack(side="right", expand=True, fill="x", padx=(5, 0))

    def _set_meta_text(self, content: str) -> None:
        self.txt_meta.configure(state="normal")
        self.txt_meta.delete("0.0", "end")
        self.txt_meta.insert("0.0", content)
        self.txt_meta.configure(state="disabled")

    def _configure_treeview_style(self) -> None:
        style = ttk.Style(self)
        style.theme_use("default")
        style.configure(
            "Treeview",
            background=FRAME_COLOR,
            foreground=TEXT_COLOR,
            rowheight=28,
            font=(FONT_FAMILY, 11),
            fieldbackground=FRAME_COLOR,
            borderwidth=0,
            highlightthickness=0,
        )
        style.map("Treeview", background=[("selected", ACCENT_COLOR)])
        style.configure(
            "Treeview.Heading",
            background="#1e1e1e",
            foreground=TEXT_COLOR,
            relief="flat",
            font=(FONT_FAMILY, 11, "bold"),
        )
        style.map("Treeview.Heading", background=[("active", "#2c2c2c")])

    def _populate_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._item_states.clear()
        self._item_ops.clear()
        folder_nodes: dict[str, str] = {}

        sorted_ops = sorted(
            self._operations,
            key=lambda op: (op.display_folder_rel.lower(), op.display_filename.lower()),
        )

        for op in sorted_ops:
            parent_iid = ""
            if op.display_folder_rel:
                segments = [
                    seg for seg in op.display_folder_rel.split(os.sep) if seg and seg != "."
                ]
                running_key = ""
                for seg in segments:
                    running_key = os.path.join(running_key, seg) if running_key else seg
                    if running_key not in folder_nodes:
                        folder_iid = self.tree.insert(
                            parent_iid,
                            "end",
                            text=f"  {seg}",
                            open=True,
                            image=self._checkbox_images.get("checked", ""),
                        )
                        folder_nodes[running_key] = folder_iid
                        self._item_states[folder_iid] = True
                    parent_iid = folder_nodes[running_key]

            is_checked = op.selected_by_default
            img_key = "checked" if is_checked else "unchecked"

            tags: tuple[str, ...] = ()
            if op.status == OperationStatus.DUPLICATE:
                tags = ("duplicate_item",)
            elif op.has_warning or op.date_source == DateSource.UNKNOWN:
                tags = ("warning_item",)
            elif op.status == OperationStatus.ALREADY_ORGANIZED:
                tags = ("already_item",)

            file_iid = self.tree.insert(
                parent_iid,
                "end",
                text=f"  {op.display_filename}",
                values=(op.date_source.label, op.warning or "", op.original_path),
                image=self._checkbox_images.get(img_key, ""),
                tags=tags,
            )
            self._item_states[file_iid] = is_checked
            self._item_ops[file_iid] = op

        self._recalculate_all_folders()

    def _on_tree_click(self, event: tk.Event) -> None:
        item_iid = self.tree.identify_row(event.y)
        if not item_iid:
            return
        region = self.tree.identify_region(event.x, event.y)
        element = self.tree.identify_element(event.x, event.y)
        if region == "tree" and element == "image":
            current_state = self._item_states.get(item_iid, False)
            new_state = not current_state if current_state is not None else True
            self._set_state(item_iid, new_state)
            self._propagate_down(item_iid, new_state)
            if self.tree.parent(item_iid):
                self._recalc_parent(item_iid)
            self._update_summary_label()

    def _on_tree_select(self, _event: tk.Event | None = None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        iid = selection[0]
        op = self._item_ops.get(iid)
        if op is None:
            self._show_folder_placeholder(iid)
            return
        self._load_preview_for_operation(op)

    def _on_tree_double_click(self, event: tk.Event) -> str | None:
        item_iid = self.tree.identify_row(event.y)
        if item_iid and item_iid in self._item_ops:
            open_in_system_viewer(self._item_ops[item_iid].original_path)
            return "break"
        return None

    def _show_preview_text(self, text: str, text_color: str) -> None:
        """Show text placeholder in the inspector box without triggering CTkLabel image=None bug."""
        self.lbl_preview_image.pack_forget()
        self.lbl_preview_text.configure(text=text, text_color=text_color)
        if not self.lbl_preview_text.winfo_manager():
            self.lbl_preview_text.pack(expand=True, fill="both", padx=8, pady=8)
        self._showing_image = False

    def _show_preview_image(self, ctk_img: ctk.CTkImage) -> None:
        """Display a CTkImage thumbnail while keeping its Tk image reference alive."""
        self.lbl_preview_text.pack_forget()
        self.lbl_preview_image.configure(image=ctk_img)
        self._current_ctk_image = ctk_img
        if not self.lbl_preview_image.winfo_manager():
            self.lbl_preview_image.pack(expand=True, fill="both", padx=8, pady=8)
        self._showing_image = True

    def _show_folder_placeholder(self, folder_iid: str) -> None:
        self._preview_request_id += 1
        self._current_preview_op = None
        self._show_preview_text(
            "Folder selected\n\nSelect a file to preview it here",
            MUTED_TEXT_COLOR,
        )
        folder_name = self.tree.item(folder_iid, "text").strip()
        descendants = [d for d in self._get_descendants(folder_iid) if d in self._item_ops]
        self._set_meta_text(f"Folder: {folder_name}\nFiles in this branch: {len(descendants)}")
        self.btn_open_file.configure(state="disabled")
        self.btn_reveal_folder.configure(state="disabled")

    def _format_op_metadata(self, op: FileOperation, payload: PreviewPayload | None) -> str:
        date_str = (
            op.extracted_date.strftime("%Y-%m-%d %H:%M:%S")
            if op.extracted_date is not None
            else "No valid date"
        )
        dest_rel = (
            os.path.join(op.display_folder_rel, op.display_filename)
            if op.display_folder_rel
            else op.display_filename
        )
        lines = [
            f"Detected date: {date_str} ({op.date_source.label})",
            f"Status: {op.status.value.upper()}",
        ]
        if payload is not None:
            size_str = format_file_size(payload.file_size)
            if payload.resolution is not None:
                lines.append(
                    f"Dimensions: {payload.resolution[0]} × {payload.resolution[1]} px  |  Size: {size_str}"
                )
            else:
                lines.append(f"Size: {size_str}")
        if op.warning:
            lines.append(f"WARNING: {op.warning}")
        if op.duplicate_of:
            lines.append(f"Duplicate of: {op.duplicate_of}")
        lines.append(f"\nSource:\n{op.original_path}")
        lines.append(f"\nProposed destination:\n{dest_rel}")
        return "\n".join(lines)

    def _load_preview_for_operation(self, op: FileOperation) -> None:
        self._preview_request_id += 1
        req_id = self._preview_request_id
        self._current_preview_op = op

        self.btn_open_file.configure(state="normal")
        self.btn_reveal_folder.configure(state="normal")

        cache_key = os.path.normcase(os.path.abspath(op.original_path))
        cached = self._thumb_cache.get(cache_key)
        if cached is not None:
            self._thumb_cache.move_to_end(cache_key)
            self._apply_preview_result(req_id, op, cached)
            return

        self._show_preview_text("Loading preview...", MUTED_TEXT_COLOR)
        self._set_meta_text(self._format_op_metadata(op, None))

        def worker() -> None:
            payload = load_preview_payload(op.original_path)
            with contextlib.suppress(RuntimeError, tk.TclError):
                self.after(0, self._on_preview_loaded, req_id, cache_key, op, payload)

        threading.Thread(target=worker, daemon=True).start()

    def _on_preview_loaded(
        self,
        req_id: int,
        cache_key: str,
        op: FileOperation,
        payload: PreviewPayload,
    ) -> None:
        if not self.winfo_exists():
            return
        self._thumb_cache[cache_key] = payload
        self._thumb_cache.move_to_end(cache_key)
        while len(self._thumb_cache) > _THUMBNAIL_CACHE_LIMIT:
            self._thumb_cache.popitem(last=False)

        if req_id != self._preview_request_id:
            return
        self._apply_preview_result(req_id, op, payload)

    def _apply_preview_result(
        self,
        req_id: int,
        op: FileOperation,
        payload: PreviewPayload,
    ) -> None:
        if req_id != self._preview_request_id or not self.winfo_exists():
            return

        self._set_meta_text(self._format_op_metadata(op, payload))

        if payload.image is not None:
            ctk_img = ctk.CTkImage(
                light_image=payload.image,
                dark_image=payload.image,
                size=payload.image.size,
            )
            self._show_preview_image(ctk_img)
        elif payload.is_video:
            ext = os.path.splitext(op.original_path)[1].upper()
            self._show_preview_text(
                (
                    f"Video file ({ext})\n\n"
                    "Use 'Open file' or double-click\nto play it in the system viewer"
                ),
                TEXT_COLOR,
            )
        else:
            self._show_preview_text(
                payload.error or "Preview unavailable",
                WARNING_COLOR,
            )

    def _open_selected_file(self) -> None:
        if self._current_preview_op is not None:
            open_in_system_viewer(self._current_preview_op.original_path)

    def _reveal_selected_file(self) -> None:
        if self._current_preview_op is not None:
            reveal_in_file_manager(self._current_preview_op.original_path)

    def _set_state(self, iid: str, state: bool | None) -> None:
        self._item_states[iid] = state
        img_key = "checked" if state is True else ("partial" if state is None else "unchecked")
        img = self._checkbox_images.get(img_key)
        if img is not None:
            self.tree.item(iid, image=img)

    def _recalc_parent(self, iid: str) -> None:
        parent = self.tree.parent(iid)
        if not parent:
            return
        children = self.tree.get_children(parent)
        total = len(children)
        checked = sum(1 for c in children if self._item_states.get(c) is True)
        unchecked = sum(1 for c in children if self._item_states.get(c) is False)

        if checked == total:
            self._set_state(parent, True)
        elif unchecked == total:
            self._set_state(parent, False)
        else:
            self._set_state(parent, None)
        self._recalc_parent(parent)

    def _recalculate_all_folders(self) -> None:
        for iid in reversed(self._get_descendants("")):
            if iid not in self._item_ops:
                children = self.tree.get_children(iid)
                if not children:
                    continue
                total = len(children)
                checked = sum(1 for c in children if self._item_states.get(c) is True)
                unchecked = sum(1 for c in children if self._item_states.get(c) is False)
                if checked == total:
                    self._set_state(iid, True)
                elif unchecked == total:
                    self._set_state(iid, False)
                else:
                    self._set_state(iid, None)

    def _propagate_down(self, iid: str, state: bool) -> None:
        for child in self.tree.get_children(iid):
            self._set_state(child, state)
            self._propagate_down(child, state)

    def _get_descendants(self, iid: str) -> list[str]:
        items: list[str] = []
        for child in self.tree.get_children(iid):
            items.append(child)
            items.extend(self._get_descendants(child))
        return items

    def select_ready_only(self) -> None:
        for iid, op in self._item_ops.items():
            self._set_state(iid, op.selected_by_default)
        self._recalculate_all_folders()
        self._update_summary_label()

    def deselect_warnings(self) -> None:
        for iid, op in self._item_ops.items():
            if op.has_warning:
                self._set_state(iid, False)
        self._recalculate_all_folders()
        self._update_summary_label()

    def select_all(self) -> None:
        for iid in self.tree.get_children(""):
            self._set_state(iid, True)
            self._propagate_down(iid, True)
        self._update_summary_label()

    def deselect_all(self) -> None:
        for iid in self.tree.get_children(""):
            self._set_state(iid, False)
            self._propagate_down(iid, False)
        self._update_summary_label()

    def invert_selection(self) -> None:
        for iid in self._item_ops:
            self._set_state(iid, not bool(self._item_states.get(iid, False)))
        self._recalculate_all_folders()
        self._update_summary_label()

    def _selected_operations(self) -> list[FileOperation]:
        return [
            self._item_ops[iid]
            for iid in self._get_descendants("")
            if iid in self._item_ops and self._item_states.get(iid) is True
        ]

    def _update_summary_label(self) -> None:
        total = len(self._operations)
        ready = sum(1 for op in self._operations if op.status == OperationStatus.READY)
        dups = sum(1 for op in self._operations if op.status == OperationStatus.DUPLICATE)
        already = sum(1 for op in self._operations if op.status == OperationStatus.ALREADY_ORGANIZED)
        warnings = sum(1 for op in self._operations if op.has_warning)
        selected = len(self._selected_operations())
        mode_text = "Copy" if self._mode == OperationMode.COPY else "Move"
        self.lbl_summary.configure(
            text=(
                f"Mode: {mode_text}  |  Total: {total}  |  Ready: {ready}  |  "
                f"Duplicates: {dups}  |  Already organized: {already}  |  "
                f"Warnings: {warnings}  |  Selected: {selected}"
            )
        )

    def _handle_confirm(self) -> None:
        selected = self._selected_operations()
        if not selected:
            show_custom_message(
                self, "Warning", "No files selected to process.", "warning"
            )
            return

        verb = "copy" if self._mode == OperationMode.COPY else "move"
        confirm = show_custom_message(
            self,
            "Confirm Operation",
            f"Do you want to {verb} {len(selected)} files according to the preview?",
            "question",
        )
        if not confirm:
            return

        with contextlib.suppress(tk.TclError):
            self.grab_release()
        self.destroy()
        self._on_confirm(selected)

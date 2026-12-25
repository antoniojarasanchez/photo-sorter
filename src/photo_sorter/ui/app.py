"""Main CustomTkinter GUI window for Photo Sorter."""

from __future__ import annotations

import logging
import os
import threading
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

from photo_sorter import __version__
from photo_sorter.core.executor import execute_operations
from photo_sorter.core.models import (
    DepthOption,
    ExecutionResult,
    FileOperation,
    OperationMode,
    ScanOptions,
)
from photo_sorter.core.planner import plan_operations, validate_directories
from photo_sorter.ui.dialogs import (
    ProgressDialog,
    show_custom_message,
    show_execution_summary,
    show_manual_window,
)
from photo_sorter.ui.preview import PreviewWindow, create_checkbox_images
from photo_sorter.ui.theme import (
    BG_COLOR,
    FONT_NORMAL,
    FONT_TITLE,
    FRAME_COLOR,
    MUTED_TEXT_COLOR,
    TEXT_COLOR,
)

logger = logging.getLogger(__name__)


class PhotoSorterApp(ctk.CTk):
    """Main desktop application window."""

    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(f"Photo Sorter v{__version__}")
        self.geometry("820x670")
        self.minsize(740, 620)
        self.configure(fg_color=BG_COLOR)

        self.base_directory: str | None = None
        self.target_directory: str | None = None
        self._is_busy = False

        self.tree_checkbox_images = create_checkbox_images()
        self._build_gui()

    def _build_gui(self) -> None:
        # 1. Source directory
        frame_source = ctk.CTkFrame(self, fg_color=FRAME_COLOR, corner_radius=10)
        frame_source.pack(padx=20, pady=(16, 8), fill="x")
        ctk.CTkLabel(frame_source, text="1. Source Directory", font=FONT_TITLE).pack(
            anchor="w", padx=15, pady=(10, 0)
        )

        src_row = ctk.CTkFrame(frame_source, fg_color="transparent")
        src_row.pack(fill="x", padx=15, pady=(6, 12))
        self.lbl_source_dir = ctk.CTkLabel(
            src_row,
            text="No directory selected",
            text_color=MUTED_TEXT_COLOR,
            font=FONT_NORMAL,
            anchor="w",
        )
        self.lbl_source_dir.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(
            src_row,
            text="Browse",
            font=FONT_NORMAL,
            command=self.select_source_directory,
            width=120,
        ).pack(side="right", padx=(10, 0))

        # 2. Destination directory
        frame_dest = ctk.CTkFrame(self, fg_color=FRAME_COLOR, corner_radius=10)
        frame_dest.pack(padx=20, pady=8, fill="x")
        ctk.CTkLabel(frame_dest, text="2. Destination Directory", font=FONT_TITLE).pack(
            anchor="w", padx=15, pady=(10, 4)
        )

        self.destination_choice = tk.StringVar(value="original")
        ctk.CTkRadioButton(
            frame_dest,
            text="Keep in Original Directory",
            variable=self.destination_choice,
            value="original",
            font=FONT_NORMAL,
        ).pack(anchor="w", padx=15, pady=6)

        dest_row = ctk.CTkFrame(frame_dest, fg_color="transparent")
        dest_row.pack(fill="x", padx=15, pady=4)
        ctk.CTkRadioButton(
            dest_row,
            text="Use Custom Directory:",
            variable=self.destination_choice,
            value="custom",
            font=FONT_NORMAL,
        ).pack(side="left")
        ctk.CTkButton(
            dest_row,
            text="Browse",
            font=FONT_NORMAL,
            command=self.select_target_directory,
            width=120,
        ).pack(side="right")

        self.lbl_target_dir = ctk.CTkLabel(
            frame_dest,
            text="Not selected",
            text_color=MUTED_TEXT_COLOR,
            font=FONT_NORMAL,
            anchor="w",
        )
        self.lbl_target_dir.pack(anchor="w", padx=42, pady=(0, 12))

        # 3. Settings & hierarchy
        frame_opts = ctk.CTkFrame(self, fg_color=FRAME_COLOR, corner_radius=10)
        frame_opts.pack(padx=20, pady=8, fill="x")
        ctk.CTkLabel(frame_opts, text="3. Settings & Hierarchy", font=FONT_TITLE).pack(
            anchor="w", padx=15, pady=(10, 6)
        )

        # Operation mode (Move vs Copy)
        mode_frame = ctk.CTkFrame(frame_opts, fg_color="transparent")
        mode_frame.pack(fill="x", padx=15, pady=(4, 8))
        ctk.CTkLabel(mode_frame, text="Operation:", font=FONT_NORMAL).pack(
            side="left", padx=(0, 12)
        )
        self.mode_option = tk.StringVar(value=OperationMode.MOVE.value)
        ctk.CTkRadioButton(
            mode_frame,
            text="Move files",
            variable=self.mode_option,
            value=OperationMode.MOVE.value,
            font=FONT_NORMAL,
            command=self._on_mode_changed,
        ).pack(side="left", padx=10)
        ctk.CTkRadioButton(
            mode_frame,
            text="Copy files (preserve originals)",
            variable=self.mode_option,
            value=OperationMode.COPY.value,
            font=FONT_NORMAL,
            command=self._on_mode_changed,
        ).pack(side="left", padx=10)

        # Folder hierarchy depth
        self.depth_option = tk.StringVar(value=DepthOption.YEAR_MONTH_DAY.value)
        opt_grid = ctk.CTkFrame(frame_opts, fg_color="transparent")
        opt_grid.pack(fill="x", padx=15, pady=4)

        ctk.CTkRadioButton(
            opt_grid,
            text="Year",
            variable=self.depth_option,
            value=DepthOption.YEAR.value,
            font=FONT_NORMAL,
        ).grid(row=0, column=0, padx=10, pady=6, sticky="w")
        ctk.CTkRadioButton(
            opt_grid,
            text="Year/Month",
            variable=self.depth_option,
            value=DepthOption.YEAR_MONTH.value,
            font=FONT_NORMAL,
        ).grid(row=0, column=1, padx=10, pady=6, sticky="w")
        ctk.CTkRadioButton(
            opt_grid,
            text="Year/Month/Day",
            variable=self.depth_option,
            value=DepthOption.YEAR_MONTH_DAY.value,
            font=FONT_NORMAL,
        ).grid(row=1, column=0, padx=10, pady=6, sticky="w")
        ctk.CTkRadioButton(
            opt_grid,
            text="Rename Only",
            variable=self.depth_option,
            value=DepthOption.ONLY_RENAME.value,
            font=FONT_NORMAL,
        ).grid(row=1, column=1, padx=10, pady=6, sticky="w")

        self.cleanup_var = tk.BooleanVar(value=False)
        self.chk_cleanup = ctk.CTkCheckBox(
            frame_opts,
            text="Remove empty source subdirectories after moving",
            variable=self.cleanup_var,
            font=FONT_NORMAL,
        )
        self.chk_cleanup.pack(anchor="w", padx=25, pady=(10, 14))

        # 4. Actions
        frame_actions = ctk.CTkFrame(self, fg_color="transparent")
        frame_actions.pack(padx=20, pady=(16, 16), fill="x")

        ctk.CTkButton(
            frame_actions,
            text="?",
            width=46,
            font=FONT_TITLE,
            command=lambda: show_manual_window(self),
            fg_color="#333333",
            hover_color="#444444",
        ).pack(side="left")

        self.btn_process = ctk.CTkButton(
            frame_actions,
            text="Scan & Preview",
            command=self.start_scan,
            font=FONT_TITLE,
        )
        self.btn_process.pack(side="left", padx=12)

    def _on_mode_changed(self) -> None:
        is_copy = self.mode_option.get() == OperationMode.COPY.value
        if is_copy:
            self.cleanup_var.set(False)
            self.chk_cleanup.configure(state="disabled")
        else:
            self.chk_cleanup.configure(state="normal")

    def _set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        state = "disabled" if busy else "normal"
        self.btn_process.configure(state=state)

    def select_source_directory(self) -> None:
        initial = self.base_directory or os.path.expanduser("~")
        directory = filedialog.askdirectory(
            parent=self, title="Select Source Directory", initialdir=initial
        )
        if not directory:
            return
        self.base_directory = os.path.abspath(directory)
        self.lbl_source_dir.configure(text=self.base_directory, text_color=TEXT_COLOR)

        if self.target_directory:
            try:
                validate_directories(self.base_directory, self.target_directory)
            except ValueError:
                self.target_directory = None
                self.lbl_target_dir.configure(text="Not selected", text_color=MUTED_TEXT_COLOR)
                self.destination_choice.set("original")

    def select_target_directory(self) -> None:
        initial = self.target_directory or os.path.expanduser("~")
        directory = filedialog.askdirectory(
            parent=self, title="Select Destination Directory", initialdir=initial
        )
        if not directory:
            return
        candidate = os.path.abspath(directory)
        if self.base_directory:
            try:
                validate_directories(self.base_directory, candidate)
            except ValueError as exc:
                show_custom_message(self, "Warning", str(exc), "warning")
                return
        self.target_directory = candidate
        self.lbl_target_dir.configure(text=self.target_directory, text_color=TEXT_COLOR)
        self.destination_choice.set("custom")

    def start_scan(self) -> None:
        if self._is_busy:
            return
        if not self.base_directory:
            show_custom_message(self, "Warning", "Please select a source directory.", "warning")
            return

        selected_target: str | None = None
        if self.destination_choice.get() == "custom":
            if not self.target_directory:
                show_custom_message(
                    self, "Warning", "Please select a destination directory.", "warning"
                )
                return
            selected_target = self.target_directory

        try:
            validate_directories(self.base_directory, selected_target)
        except ValueError as exc:
            show_custom_message(self, "Warning", str(exc), "warning")
            return

        options = ScanOptions(
            source_dir=self.base_directory,
            target_dir=selected_target,
            depth=DepthOption(self.depth_option.get()),
            mode=OperationMode(self.mode_option.get()),
        )

        self._set_busy(True)
        cancel_event = threading.Event()
        progress_dialog = ProgressDialog(
            self,
            title="Scanning Library",
            initial_status="Starting file analysis...",
            cancel_event=cancel_event,
        )

        def progress_cb(current: int, total: int, filename: str) -> None:
            self.after(0, progress_dialog.update_progress, current, total, filename)

        def worker() -> None:
            try:
                proposals = plan_operations(
                    options, progress_cb=progress_cb, cancel_event=cancel_event
                )
                self.after(
                    0,
                    self._on_scan_finished,
                    progress_dialog,
                    proposals,
                    options.mode,
                    cancel_event.is_set(),
                    None,
                )
            except Exception as exc:
                logger.exception("Unexpected error during scan")
                self.after(
                    0,
                    self._on_scan_finished,
                    progress_dialog,
                    [],
                    options.mode,
                    cancel_event.is_set(),
                    str(exc),
                )

        threading.Thread(target=worker, daemon=True).start()

    def _on_scan_finished(
        self,
        progress_dialog: ProgressDialog,
        proposals: list[FileOperation],
        mode: OperationMode,
        cancelled: bool,
        error_msg: str | None,
    ) -> None:
        progress_dialog.close_safely()
        self._set_busy(False)

        if error_msg is not None:
            show_custom_message(self, "Engine Error", f"Scan failed:\n{error_msg}", "error")
            return

        if cancelled:
            show_custom_message(self, "Cancelled", "Scan cancelled by user.", "warning")
            return

        if not proposals:
            show_custom_message(self, "Information", "No compatible media files were found.")
            return

        PreviewWindow(
            self,
            operations=proposals,
            mode=mode,
            checkbox_images=self.tree_checkbox_images,
            on_confirm=lambda selected: self._start_execution(selected, mode),
        )

    def _start_execution(self, selected_ops: list[FileOperation], mode: OperationMode) -> None:
        # Read Tkinter state strictly on the main thread before spawning worker.
        cleanup_empty = bool(self.cleanup_var.get()) and mode == OperationMode.MOVE
        base_dir = self.base_directory

        self._set_busy(True)
        cancel_event = threading.Event()
        progress_dialog = ProgressDialog(
            self,
            title="Executing Operations",
            initial_status="Processing selected files...",
            cancel_event=cancel_event,
        )

        def progress_cb(current: int, total: int) -> None:
            self.after(0, progress_dialog.update_progress, current, total)

        def worker() -> None:
            try:
                result = execute_operations(
                    selected_ops,
                    mode=mode,
                    cleanup_empty_dirs=cleanup_empty,
                    base_directory=base_dir,
                    progress_cb=progress_cb,
                    cancel_event=cancel_event,
                )
                self.after(0, self._on_execution_finished, progress_dialog, result, None)
            except Exception as exc:
                logger.exception("Unexpected error during execution")
                self.after(0, self._on_execution_finished, progress_dialog, None, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_execution_finished(
        self,
        progress_dialog: ProgressDialog,
        result: ExecutionResult | None,
        error_msg: str | None,
    ) -> None:
        progress_dialog.close_safely()
        self._set_busy(False)

        if error_msg is not None or result is None:
            show_custom_message(
                self, "Error", f"Critical failure during execution:\n{error_msg}", "error"
            )
            return

        show_execution_summary(self, result)


def launch_gui() -> None:
    """Start the CustomTkinter desktop application."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    app = PhotoSorterApp()
    app.mainloop()

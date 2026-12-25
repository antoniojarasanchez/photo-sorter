"""Reusable AMOLED modal dialogs: alerts, progress, user manual, and summaries."""

from __future__ import annotations

import contextlib
import threading
import tkinter as tk

import customtkinter as ctk

from photo_sorter.core.models import ExecutionResult
from photo_sorter.ui.theme import (
    BG_COLOR,
    ERROR_COLOR,
    FONT_NORMAL,
    FONT_SMALL,
    FONT_TITLE,
    FRAME_COLOR,
    MUTED_TEXT_COLOR,
    SUCCESS_COLOR,
    TEXT_COLOR,
    WARNING_COLOR,
)


class CustomMessageBox(ctk.CTkToplevel):
    """AMOLED replacement for tkinter.messagebox."""

    def __init__(
        self,
        master: tk.Misc,
        title: str,
        message: str,
        msg_type: str = "info",
    ) -> None:
        super().__init__(master)
        self.title(title)
        self.geometry("480x230")
        self.configure(fg_color=BG_COLOR)
        self.transient(master)
        self.resizable(False, False)

        self.wait_var = tk.BooleanVar(value=False)
        self.result = False

        frame = ctk.CTkFrame(self, fg_color=FRAME_COLOR, corner_radius=10)
        frame.pack(padx=20, pady=20, fill="both", expand=True)

        text_color = TEXT_COLOR
        if msg_type == "error":
            text_color = ERROR_COLOR
        elif msg_type == "warning":
            text_color = WARNING_COLOR
        elif msg_type == "success":
            text_color = SUCCESS_COLOR

        lbl = ctk.CTkLabel(
            frame,
            text=message,
            font=FONT_NORMAL,
            text_color=text_color,
            wraplength=410,
            justify="center",
        )
        lbl.pack(pady=(25, 15), padx=20, expand=True)

        btn_frame = ctk.CTkFrame(frame, fg_color="transparent")
        btn_frame.pack(side="bottom", pady=15)

        if msg_type == "question":
            ctk.CTkButton(
                btn_frame, text="Yes", width=105, command=self._on_yes, font=FONT_TITLE
            ).pack(side="left", padx=12)
            ctk.CTkButton(
                btn_frame,
                text="No",
                width=105,
                command=self._on_no,
                fg_color="#333333",
                hover_color="#444444",
                font=FONT_NORMAL,
            ).pack(side="right", padx=12)
        else:
            ctk.CTkButton(
                btn_frame, text="OK", width=120, command=self._on_yes, font=FONT_TITLE
            ).pack()

        self.protocol("WM_DELETE_WINDOW", self._on_no)
        self.update_idletasks()
        self.after(50, self._safe_grab)

    def _safe_grab(self) -> None:
        if self.winfo_exists():
            with contextlib.suppress(tk.TclError):
                self.grab_set()

    def _on_yes(self) -> None:
        self.result = True
        self.wait_var.set(True)
        self.destroy()

    def _on_no(self) -> None:
        self.result = False
        self.wait_var.set(True)
        self.destroy()

    def get_result(self) -> bool:
        self.master.wait_variable(self.wait_var)
        return self.result


def show_custom_message(
    master: tk.Misc,
    title: str,
    message: str,
    msg_type: str = "info",
) -> bool:
    """Display an AMOLED modal dialog and wait for user response."""
    dialog = CustomMessageBox(master, title, message, msg_type)
    return dialog.get_result()


class ProgressDialog(ctk.CTkToplevel):
    """Cancelable modal progress dialog safe against premature closure."""

    def __init__(
        self,
        master: tk.Misc,
        title: str,
        initial_status: str,
        cancel_event: threading.Event,
    ) -> None:
        super().__init__(master)
        self.title(title)
        self.geometry("500x200")
        self.configure(fg_color=BG_COLOR)
        self.transient(master)
        self.resizable(False, False)

        self._cancel_event = cancel_event

        self.lbl_status = ctk.CTkLabel(self, text=initial_status, font=FONT_NORMAL)
        self.lbl_status.pack(pady=(22, 6), padx=20)

        self.lbl_detail = ctk.CTkLabel(
            self, text="", font=FONT_SMALL, text_color=MUTED_TEXT_COLOR
        )
        self.lbl_detail.pack(pady=(0, 12), padx=20)

        self.progress = ctk.CTkProgressBar(self, mode="determinate")
        self.progress.pack(fill="x", padx=30, pady=(0, 14))
        self.progress.set(0)

        self.btn_cancel = ctk.CTkButton(
            self,
            text="Cancel",
            width=120,
            fg_color="#333333",
            hover_color="#444444",
            font=FONT_NORMAL,
            command=self._request_cancel,
        )
        self.btn_cancel.pack(pady=(0, 15))

        self.protocol("WM_DELETE_WINDOW", self._request_cancel)
        self.update_idletasks()
        self.after(50, self._safe_grab)

    def _safe_grab(self) -> None:
        if self.winfo_exists():
            with contextlib.suppress(tk.TclError):
                self.grab_set()

    def _request_cancel(self) -> None:
        self._cancel_event.set()
        if self.winfo_exists():
            self.lbl_status.configure(text="Cancelling operation...")
            self.btn_cancel.configure(state="disabled")

    def update_progress(self, current: int, total: int, detail: str = "") -> None:
        if not self.winfo_exists():
            return
        ratio = current / total if total > 0 else 0.0
        self.progress.set(min(max(ratio, 0.0), 1.0))
        self.lbl_status.configure(text=f"Processing: {current} / {total}")
        if detail:
            short = detail if len(detail) <= 50 else detail[:47] + "..."
            self.lbl_detail.configure(text=short)

    def close_safely(self) -> None:
        if self.winfo_exists():
            with contextlib.suppress(tk.TclError):
                self.grab_release()
            self.destroy()


def show_execution_summary(master: tk.Misc, result: ExecutionResult) -> None:
    """Display detailed execution results including any file-level errors."""
    lines = [
        f"Requested: {result.total_requested}",
        f"Completed: {result.succeeded}",
        f"Skipped (already at destination): {result.skipped}",
        f"Errors: {len(result.errors)}",
    ]
    if result.removed_empty_dirs:
        lines.append(f"Empty subdirectories removed: {result.removed_empty_dirs}")
    if result.cancelled:
        lines.append("Status: Cancelled by user.")

    if not result.errors:
        msg_type = "warning" if result.cancelled else "success"
        show_custom_message(master, "Execution Summary", "\n".join(lines), msg_type)
        return

    _show_detailed_report_window(
        master,
        title="Execution Summary (with errors)",
        header="\n".join(lines),
        errors=[f"- {e.source_path} -> {e.target_path}\n  Reason: {e.message}" for e in result.errors],
    )


def _show_detailed_report_window(
    master: tk.Misc,
    title: str,
    header: str,
    errors: list[str],
) -> None:
    win = ctk.CTkToplevel(master)
    win.title(title)
    win.geometry("680x460")
    win.configure(fg_color=BG_COLOR)
    win.transient(master)

    lbl = ctk.CTkLabel(win, text=header, font=FONT_NORMAL, justify="left", anchor="w")
    lbl.pack(fill="x", padx=20, pady=(18, 10))

    txt = ctk.CTkTextbox(
        win, wrap="word", font=FONT_SMALL, fg_color=FRAME_COLOR, text_color=ERROR_COLOR
    )
    txt.pack(expand=True, fill="both", padx=20, pady=(0, 12))
    txt.insert("0.0", "Error details:\n\n" + "\n\n".join(errors))
    txt.configure(state="disabled")

    ctk.CTkButton(win, text="Close", width=120, command=win.destroy, font=FONT_TITLE).pack(
        pady=(0, 16)
    )


def show_manual_window(master: tk.Misc) -> None:
    """Display the built-in user guide."""
    help_win = ctk.CTkToplevel(master)
    help_win.title("User Guide - Photo Sorter")
    help_win.geometry("680x560")
    help_win.configure(fg_color=BG_COLOR)
    help_win.transient(master)

    txt = ctk.CTkTextbox(
        help_win, wrap="word", font=FONT_NORMAL, fg_color=FRAME_COLOR, text_color=TEXT_COLOR
    )
    txt.pack(expand=True, fill="both", padx=20, pady=20)

    manual_content = """========================================
USER GUIDE - Photo Sorter 2.0
========================================

Photo Sorter chronologically organizes, renames, and detects duplicates in photo and video libraries.

1. WORKFLOW
--------------------------------
- Select the source folder (scanned recursively).
- Choose whether to organize in place or move/copy to a custom target directory.
- Select mode: Move or Copy (recommended when you want to keep originals untouched).
- Review the hierarchical preview tree and image inspector, then confirm.

2. DATE EXTRACTION & SUFFIXES
--------------------------------
Output format: YYYY_MM_DD_HHMMSS[suffix].ext
Priority order (100% pure Python):
- (No suffix): Embedded native metadata:
  1) EXIF (DateTimeOriginal > DateTimeDigitized > DateTime)
  2) Video (QuickTime ©day/creationdate, MP4/MOV mvhd, AVI IDIT/ICRD, WMV/ASF, MKV/WebM)
  3) Embedded XMP, IPTC (2:55/2:60), and PNG Creation Time
  4) Sibling sidecars (.thm legacy camera thumbnails, .xmp, and Google Takeout .json)
- _GPS: Date/time obtained from EXIF GPS tags when primary date is missing.
- _FNOM: Parsed from filename (WhatsApp, Pixel, screenshots, dashed/dotted/spaced dates, or Photo Sorter output format).
- _FMOD / _FCRE: Earliest valid OS modified/created timestamp.
- Unknown: Files without any valid date (original filename preserved).

3. SUSPICIOUS DATE ALERTS
--------------------------------
Files with zeroed EXIF (0000:00:00), common reset epochs (1970/1980/2000 or Jan 1 00:xx on OS fallback), or future dates are highlighted in yellow in the preview window. Use 'Skip Warnings' to exclude them for manual review.

4. DUPLICATE DETECTION & SAFETY
--------------------------------
- Compares exact byte size first, then MD5 hash only on size matches.
- Duplicates appear inside their real destination folder marked [DUPLICATE] and unchecked by default.
- Already-organized files appear marked [ALREADY ORGANIZED] and are not needlessly renamed.
- The engine prevents accidental overwrites by appending a unique numeric suffix if a target path already exists.
"""
    txt.insert("0.0", manual_content)
    txt.configure(state="disabled")

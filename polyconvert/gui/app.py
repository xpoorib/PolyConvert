"""PolyConvert desktop GUI: source pane, target pane, diagnostics.

The module imports tkinter lazily so that headless environments (and the
CLI) keep working; :func:`main` exits with a clear message when tkinter
is not installed.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

try:  # pragma: no cover - depends on the host Python build
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    TK_AVAILABLE = True
    TK_ERROR: Optional[str] = None
except ImportError as exc:  # pragma: no cover
    tk = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]
    filedialog = None  # type: ignore[assignment]
    messagebox = None  # type: ignore[assignment]
    TK_AVAILABLE = False
    TK_ERROR = str(exc)

APP_TITLE = "PolyConvert"
DEFAULT_SOURCE = "python"
DEFAULT_TARGET = "java"


class PolyConvertApp:  # pragma: no cover - interactive
    """Main window: edit source, pick languages, convert, inspect."""

    def __init__(self, root: "tk.Tk"):
        import polyconvert.languages  # noqa: F401
        from polyconvert.core.registry import registry

        self.root = root
        self.registry = registry
        self.source_path: Optional[Path] = None
        self.result = None

        root.title(APP_TITLE)
        root.geometry("1100x700")
        root.minsize(760, 480)

        self._build_toolbar()
        self._build_panes()
        self._build_statusbar()
        self._bind_keys()

    # ----------------------------------------------------------- widgets
    def _build_toolbar(self) -> None:
        bar = ttk.Frame(self.root, padding=(8, 6))
        bar.pack(fill="x")

        ttk.Label(bar, text="From").pack(side="left")
        self.source_var = tk.StringVar(value=DEFAULT_SOURCE)
        src = ttk.Combobox(bar, textvariable=self.source_var, width=14,
                           state="readonly",
                           values=list(self.registry.ids()))
        src.pack(side="left", padx=(4, 12))
        src.bind("<<ComboboxSelected>>", lambda _e: self.detect_source())

        ttk.Label(bar, text="To").pack(side="left")
        self.target_var = tk.StringVar(value=DEFAULT_TARGET)
        tgt = ttk.Combobox(bar, textvariable=self.target_var, width=14,
                           state="readonly",
                           values=list(self.registry.ids()))
        tgt.pack(side="left", padx=(4, 12))

        ttk.Button(bar, text="Open…", command=self.open_file).pack(
            side="left", padx=(0, 4))
        ttk.Button(bar, text="Save…", command=self.save_file).pack(
            side="left", padx=(0, 4))
        ttk.Button(bar, text="Detect", command=self.detect_source).pack(
            side="left", padx=(0, 4))
        ttk.Button(bar, text="Convert ▸", command=self.convert).pack(
            side="right")

        self.auto_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="auto", variable=self.auto_var).pack(
            side="right", padx=8)

    def _build_panes(self) -> None:
        panes = ttk.PanedWindow(self.root, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=8, pady=(0, 4))

        left = ttk.Frame(panes)
        right = ttk.Frame(panes)
        panes.add(left, weight=1)
        panes.add(right, weight=1)

        ttk.Label(left, text="Source").pack(anchor="w")
        ttk.Label(right, text="Output").pack(anchor="w")

        self.source_text = tk.Text(left, wrap="none", undo=True,
                                   font=("TkFixedFont",))
        self.output_text = tk.Text(right, wrap="none",
                                   font=("TkFixedFont",), state="disabled")
        self.source_text.pack(fill="both", expand=True)
        self.output_text.pack(fill="both", expand=True)

        self.source_text.bind("<<Modified>>", self._on_edit)

    def _build_statusbar(self) -> None:
        status = ttk.Frame(self.root, padding=(8, 2))
        status.pack(fill="x", side="bottom")

        self.score_var = tk.StringVar(value="score: –")
        ttk.Label(status, textvariable=self.score_var).pack(side="left")

        # diagnostics open in a popup list (see show_diagnostics)
        self.diag_btn = ttk.Button(status, text="Diagnostics",
                                   command=self.show_diagnostics)
        self.diag_btn.pack(side="right")
        self.file_var = tk.StringVar(value="untitled")
        ttk.Label(status, textvariable=self.file_var).pack(side="right",
                                                           padx=12)

    def _bind_keys(self) -> None:
        self.root.bind("<Control-o>", lambda _e: self.open_file())
        self.root.bind("<Control-s>", lambda _e: self.save_file())
        self.root.bind("<Control-Return>", lambda _e: self.convert())
        self.root.bind("<F5>", lambda _e: self.convert())

    # ----------------------------------------------------------- actions
    def _on_edit(self, _event=None) -> None:
        if self.source_text.edit_modified():
            self.source_text.edit_modified(False)
            if self.auto_var.get():
                # debounce: one pending auto-convert, rescheduled per edit
                if getattr(self, "_after_id", None):
                    self.root.after_cancel(self._after_id)
                self._after_id = self.root.after(500, self._debounced_convert)

    def _debounced_convert(self) -> None:
        self._after_id = None
        self.convert(quiet=True)

    def open_file(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("All files", "*.*"),
                       ("Code", "*.py *.js *.ts *.php *.java *.cs "
                                "*.sql *.json"),
                       ("Web", "*.html *.css")])
        if not path:
            return
        p = Path(path)
        self.source_path = p
        self.source_text.delete("1.0", "end")
        self.source_text.insert("1.0", p.read_text(encoding="utf-8"))
        self.file_var.set(p.name)
        self.detect_source()
        if self.auto_var.get():
            self.convert(quiet=True)

    def save_file(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=self.registry.get(
                self.target_var.get()).extensions[0],
            filetypes=[("All files", "*.*")])
        if not path:
            return
        Path(path).write_text(self._output(), encoding="utf-8")
        self.file_var.set(f"saved: {Path(path).name}")

    def detect_source(self) -> None:
        from polyconvert.core.converter import detect_language

        text = self.source_text.get("1.0", "end")
        adapter = detect_language(text, str(self.source_path or ""))
        if adapter is not None:
            self.source_var.set(adapter.id)
            self.score_var.set(f"detected: {adapter.name}")

    def convert(self, quiet: bool = False) -> None:
        from polyconvert.core.converter import (
            ConversionError, ConversionOptions, convert_text,
        )

        text = self.source_text.get("1.0", "end")
        if not text.strip():
            self._set_output("")
            self.score_var.set("score: –")
            return
        try:
            result = convert_text(
                text, self.target_var.get(),
                ConversionOptions(source=self.source_var.get(),
                                 filename=str(self.source_path or "input")))
        except ConversionError as exc:
            if not quiet:
                messagebox.showerror(APP_TITLE, str(exc))
            self.score_var.set("conversion failed")
            return
        self.result = result
        self._set_output(result.output)
        d = result.diagnostics
        status = "ok" if result.success else "failed"
        self.score_var.set(
            f"{result.source_lang} → {result.target_lang}  [{status}]  "
            f"score {result.score}  ·  {len(d.errors)} errors  "
            f"{len(d.warnings)} warnings  "
            f"{len(d.unsupported_items)} unsupported")

    def show_diagnostics(self) -> None:
        if self.result is None:
            messagebox.showinfo(APP_TITLE, "Convert something first.")
            return
        win = tk.Toplevel(self.root)
        win.title("Diagnostics")
        win.geometry("640x360")
        box = tk.Listbox(win, font=("TkFixedFont", 10))
        box.pack(fill="both", expand=True, padx=6, pady=6)
        d = self.result.diagnostics
        for item in list(d.errors) + list(d.warnings) + \
                list(d.unsupported_items):
            sev = getattr(item, "severity", None)
            tag = "E" if item in d.errors else (
                "W" if item in d.warnings else "U")
            line = item.span.start.line if item.span else "?"
            box.insert("end", f"{tag} {item.code} (line {line}): "
                              f"{item.message}")

    # ----------------------------------------------------------- helpers
    def _output(self) -> str:
        return self.output_text.get("1.0", "end")

    def _set_output(self, text: str) -> None:
        self.output_text.configure(state="normal")
        self.output_text.delete("1.0", "end")
        self.output_text.insert("1.0", text)
        self.output_text.configure(state="disabled")


def main(argv: Optional[list[str]] = None) -> int:
    """Launch the GUI; exit 3 with a hint when tkinter is missing."""
    if not TK_AVAILABLE:
        print("polyconvert-gui: tkinter is not available in this Python "
              "installation.\n"
              "Install it (e.g. 'apt install python3-tk' on Debian/Ubuntu) "
              "or use the CLI:\n"
              "  polyconvert convert INPUT -t TARGET",
              file=sys.stderr)
        return 3
    root = tk.Tk()
    PolyConvertApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

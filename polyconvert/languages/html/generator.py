"""HTML generator: emits markup documents verbatim (or wrapped for CSS)."""

from __future__ import annotations

from typing import Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter
from polyconvert.core.diagnostics import DiagnosticBag


class HTMLGenerator:
    def __init__(self, diagnostics: DiagnosticBag):
        self.d = diagnostics
        self._warned = set()

    def _note_once(self, key, code, msg, span=None, hint=None):
        if key not in self._warned:
            self._warned.add(key)
            self.d.warning(code, msg, span, hint)

    def generate(self, module: I.IRModule) -> str:
        w = CodeWriter(indent_unit="  ")
        emitted = False
        for s in module.body:
            if isinstance(s, I.IRStrStmt):
                text = s.text
                stripped = text.lstrip()
                if stripped.startswith(("<", "<!")):
                    w.line(text.rstrip("\n"))
                else:
                    # stylesheet or plain text: wrap in a style block
                    w.line("<style>")
                    with w.indented():
                        for line in text.rstrip("\n").split("\n"):
                            w.line(line)
                    w.line("</style>")
                    self._note_once("style-wrap", "W8101",
                                    "input wrapped in <style> for the HTML target",
                                    s.span)
                emitted = True
            elif isinstance(s, (I.IRImport,)):
                continue
            else:
                self.d.unsupported("U8101", f"{type(s).__name__} cannot be placed "
                                           "in an HTML document", getattr(s, "span", None),
                                   construct=type(s).__name__)
        if not emitted:
            w.line("<!doctype html>")
            w.line("<html><body></body></html>")
        return w.result()

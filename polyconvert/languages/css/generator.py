"""CSS generator: emits stylesheets verbatim (with light validation)."""

from __future__ import annotations

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter
from polyconvert.core.diagnostics import DiagnosticBag


class CSSGenerator:
    def __init__(self, diagnostics: DiagnosticBag):
        self.d = diagnostics
        self._warned = set()

    def generate(self, module: I.IRModule) -> str:
        w = CodeWriter(indent_unit="  ")
        parts: List[str] = []
        for s in module.body:
            if isinstance(s, I.IRStrStmt):
                parts.append(s.text)
            elif isinstance(s, I.IRImport):
                continue
            else:
                self.d.unsupported("U8201", f"{type(s).__name__} cannot be represented "
                                           "in CSS", getattr(s, "span", None),
                                   construct=type(s).__name__)
        text = "".join(parts)
        if not text.strip():
            return "/* no stylesheet content */\n"
        if not text.endswith("\n"):
            text += "\n"
        return text

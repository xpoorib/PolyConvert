"""Deterministic code writer shared by all target generators."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator, List, Optional


class CodeWriter:
    """Indentation-aware output buffer.

    Generators emit lines through :meth:`line` inside :meth:`block` contexts;
    the writer guarantees deterministic spacing (2-space default indent,
    no trailing whitespace, single trailing newline).
    """

    def __init__(self, indent_unit: str = "    ", newline: str = "\n"):
        self.indent_unit = indent_unit
        self.newline = newline
        self._lines: List[str] = []
        self._depth = 0
        self._pending_indent = True

    @property
    def depth(self) -> int:
        return self._depth

    def line(self, text: str = "") -> "CodeWriter":
        if text:
            self._lines.append(self.indent_unit * self._depth + text)
        else:
            self._lines.append("")
        return self

    def raw(self, text: str) -> "CodeWriter":
        """Append without indentation (for multi-line embedded text)."""
        self._lines.append(text)
        return self

    @contextmanager
    def block(self, header: str = "", closer: str = "", open_brace: str = "",
              blank_after: bool = False) -> Iterator[None]:
        if header:
            self.line(header + open_brace if open_brace else header)
        elif open_brace:
            self.line(open_brace)
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1
            if closer:
                self.line(closer)
        if blank_after:
            self.line("")

    def indent(self) -> "CodeWriter":
        """Increase the indent level (pairs with :meth:`dedent`)."""
        self._depth += 1
        return self

    def dedent(self) -> "CodeWriter":
        """Decrease the indent level."""
        self._depth = max(0, self._depth - 1)
        return self

    @contextmanager
    def indented(self) -> Iterator[None]:
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1

    def blank(self) -> "CodeWriter":
        return self.line("")

    def result(self) -> str:
        # Strip trailing blank lines; ensure exactly one final newline.
        while self._lines and self._lines[-1].strip() == "":
            self._lines.pop()
        text = self.newline.join(self._lines)
        return text + self.newline if text else ""


def join_params(params: List[str], sep: str = ", ") -> str:
    return sep.join(params)


def escape_single(text: str) -> str:
    """Escape for a single-quoted literal (language-neutral helper)."""
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == "'":
            out.append("\\'")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        else:
            out.append(ch)
    return "".join(out)


def escape_double(text: str) -> str:
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        else:
            out.append(ch)
    return "".join(out)


def escape_backtick(text: str) -> str:
    out = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == "`":
            out.append("\\`")
        elif ch == "$":
            out.append("\\$")
        elif ch == "\n":
            out.append("\\n")
        else:
            out.append(ch)
    return "".join(out)

"""Character-stream lexer infrastructure.

Language lexers subclass :class:`BaseLexer` and implement :meth:`tokenize`.
The base class provides position tracking, character helpers and consistent
error reporting. Lexers treat source code as untrusted input: they never
execute it and never perform I/O beyond the text handed to them.
"""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core.diagnostics import DiagnosticBag, Position, Span
from polyconvert.core.tokens import Token, TokenKind


class BaseLexer:
    """Single-pass character scanner with line/column tracking."""

    def __init__(self, text: str, filename: Optional[str] = None, diagnostics: Optional[DiagnosticBag] = None):
        # Normalise newlines up front so spans stay consistent cross-platform.
        self.text = text.replace("\r\n", "\n").replace("\r", "\n")
        self.filename = filename
        self.diagnostics = diagnostics if diagnostics is not None else DiagnosticBag()
        self.pos = 0
        self.line = 1
        self.col = 1
        self._tokens: List[Token] = []

    # -- character helpers -------------------------------------------------
    @property
    def eof(self) -> bool:
        return self.pos >= len(self.text)

    def peek(self, offset: int = 0) -> str:
        idx = self.pos + offset
        return self.text[idx] if 0 <= idx < len(self.text) else ""

    def startswith(self, s: str) -> bool:
        return self.text.startswith(s, self.pos)

    def advance(self, n: int = 1) -> str:
        consumed = ""
        for _ in range(n):
            if self.pos >= len(self.text):
                break
            ch = self.text[self.pos]
            consumed += ch
            self.pos += 1
            if ch == "\n":
                self.line += 1
                self.col = 1
            else:
                self.col += 1
        return consumed

    def match(self, s: str) -> bool:
        if self.startswith(s):
            self.advance(len(s))
            return True
        return False

    # -- span / token helpers ----------------------------------------------
    def mark(self) -> Position:
        return Position(self.line, self.col, self.pos)

    def span_from(self, start: Position) -> Span:
        return Span(start, Position(self.line, self.col, self.pos), self.filename)

    def emit(self, kind: TokenKind, value: str, start: Position, **kw) -> Token:
        tok = Token(kind, value, self.span_from(start), **kw)
        self._tokens.append(tok)
        return tok

    def error(self, code: str, message: str, start: Position, hint: Optional[str] = None):
        self.diagnostics.error(code, message, self.span_from(start), hint)

    # -- interface ----------------------------------------------------------
    def tokenize(self) -> List[Token]:
        raise NotImplementedError

    def run(self) -> List[Token]:
        toks = self.tokenize()
        if not toks or toks[-1].kind is not TokenKind.EOF:
            start = self.mark()
            toks.append(Token(TokenKind.EOF, "", Span(start, start, self.filename)))
        return toks

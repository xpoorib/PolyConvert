"""Recursive-descent parser infrastructure shared by language front-ends."""

from __future__ import annotations

from typing import List, Optional, Sequence

from polyconvert.core.diagnostics import DiagnosticBag, Span
from polyconvert.core.tokens import Token, TokenKind


class ParseAbort(Exception):
    """Raised inside a parser when recovery is impossible."""


class ParserBase:
    """Token cursor with expectation helpers.

    Subclasses implement ``parse_module``.  On an unrecoverable syntax error
    they raise :class:`ParseAbort`; the adapter converts that into an ``E``
    diagnostic and keeps whatever was parsed so far (partial output is never
    produced from an errored parse — conversion aborts cleanly).
    """

    def __init__(self, tokens: Sequence[Token], filename: Optional[str],
                 diagnostics: DiagnosticBag):
        self.toks: List[Token] = list(tokens)
        if not self.toks or self.toks[-1].kind is not TokenKind.EOF:
            span = self.toks[-1].span if self.toks else None
            self.toks.append(Token(TokenKind.EOF, "", span))
        self.filename = filename
        self.d = diagnostics
        self.i = 0
        self.pending_comments: List[str] = []

    # -- comments ----------------------------------------------------------
    def harvest_comments(self) -> None:
        """Collect comment tokens sitting before the next construct."""
        while self.current.kind is TokenKind.COMMENT:
            self.pending_comments.append(self.current.value)
            self.next()

    def take_comment(self) -> Optional[str]:
        """Return harvested leading comments (and clear the buffer)."""
        if not self.pending_comments:
            return None
        text = "\n".join(self.pending_comments)
        self.pending_comments = []
        return text

    def attach_comment(self, node) -> None:
        c = self.take_comment()
        if c and node is not None and getattr(node, "comment", None) is None:
            node.comment = c

    # -- cursor ------------------------------------------------------------
    @property
    def current(self) -> Token:
        return self.toks[self.i]

    def peek(self, offset: int = 0) -> Token:
        idx = min(self.i + offset, len(self.toks) - 1)
        return self.toks[idx]

    def next(self) -> Token:
        tok = self.toks[self.i]
        if tok.kind is not TokenKind.EOF:
            self.i += 1
        return tok

    @property
    def at_eof(self) -> bool:
        return self.current.kind is TokenKind.EOF

    def check(self, kind: Optional[TokenKind] = None, value: Optional[str] = None) -> bool:
        tok = self.current
        if kind is not None and tok.kind is not kind:
            return False
        if value is not None and tok.value != value:
            return False
        return True

    def check_any(self, *values: str) -> bool:
        return self.current.value in values and self.current.kind in (
            TokenKind.OP, TokenKind.PUNCT, TokenKind.KEYWORD, TokenKind.IDENT)

    def accept(self, kind: Optional[TokenKind] = None, value: Optional[str] = None) -> Optional[Token]:
        if self.check(kind, value):
            return self.next()
        return None

    def accept_value(self, *values: str) -> Optional[Token]:
        if self.current.value in values and self.current.kind in (
                TokenKind.OP, TokenKind.PUNCT, TokenKind.KEYWORD, TokenKind.IDENT):
            return self.next()
        return None

    def expect(self, kind: TokenKind, value: Optional[str] = None, what: str = "") -> Token:
        if self.check(kind, value):
            return self.next()
        want = what or (value or kind.value)
        self.fail(f"expected {want}, found {self._describe(self.current)}")

    def expect_value(self, *values: str, what: str = "") -> Token:
        if self.current.value in values and self.current.kind in (
                TokenKind.OP, TokenKind.PUNCT, TokenKind.KEYWORD, TokenKind.IDENT):
            return self.next()
        want = what or " or ".join(repr(v) for v in values)
        self.fail(f"expected {want}, found {self._describe(self.current)}")

    @staticmethod
    def _describe(tok: Token) -> str:
        if tok.kind is TokenKind.EOF:
            return "end of file"
        return repr(tok.value)

    def fail(self, message: str, span: Optional[Span] = None, code: str = "E3001",
             hint: Optional[str] = None):
        self.d.error(code, message, span or self.current.span, hint)
        raise ParseAbort(message)

    # -- newline handling --------------------------------------------------
    def skip_newlines(self) -> None:
        while self.current.kind is TokenKind.NEWLINE:
            self.next()

    def nl_before(self, predicate) -> None:
        """Consume NEWLINE tokens only when ``predicate`` matches the first
        non-newline token after them (JS automatic-semicolon-insertion rules:
        an expression continues across a line break when the next token can
        continue it)."""
        j = self.i
        while j < len(self.toks) and self.toks[j].kind is TokenKind.NEWLINE:
            j += 1
        if j > self.i and j < len(self.toks) and predicate(self.toks[j]):
            self.i = j

    @staticmethod
    def is_op(tok: Token, *values: str) -> bool:
        return tok.kind in (TokenKind.OP, TokenKind.PUNCT, TokenKind.KEYWORD) and \
            tok.value in values

    def end_of_statement(self) -> None:
        """Consume the statement terminator (newline, ';' or '}' lookahead)."""
        if self.accept(TokenKind.OP, ";") or self.accept(TokenKind.PUNCT, ";"):
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            return
        # trailing comment on the same line: harvest, then re-check
        while self.current.kind is TokenKind.COMMENT:
            self.harvest_comments()
        if self.current.kind is TokenKind.NEWLINE:
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            return
        if self.check(TokenKind.PUNCT, "}") or self.at_eof:
            return
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "else":
            return  # if/else boundary: the caller handles 'else'
        self.fail(f"expected end of statement, found {self._describe(self.current)}")

    # -- interface ----------------------------------------------------------
    def parse_module(self):
        raise NotImplementedError

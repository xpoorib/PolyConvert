"""C# lexer: Java-style tokens plus interpolated/verbatim strings."""

from __future__ import annotations

import re
from typing import List

from polyconvert.core.tokens import Token, TokenKind
from polyconvert.languages.java.lexer import (
    JavaLexer, _IDENT_RE, _NUM_RE, _OPERATORS as JAVA_OPS,
)

KEYWORDS = frozenset("""
abstract as base bool break byte case catch char checked class const
continue decimal default delegate do double else enum event explicit
extern false finally fixed float for foreach goto if implicit in int
interface internal is lock long namespace new null object operator out
override params private protected public readonly ref return sbyte sealed
short sizeof stackalloc static string struct switch this throw true
try typeof uint ulong unchecked unsafe ushort using var virtual void
volatile while get set add remove partial where yield async await
record required init
""".split())

# C# uses '=>' for lambdas and expression bodies
_OPERATORS = [op for op in JAVA_OPS if op != "->"] + ["=>", "->", "?."]
# keep longest-first ordering: rebuild
_OPERATORS = sorted(set(_OPERATORS), key=len, reverse=True)

_VERBATIM_ESCAPES = {'""': '"'}


class CSharpLexer(JavaLexer):
    """Tokenizes C# source; strings may be interpolated (``$``) or verbatim
    (``@``).  Interpolated strings are emitted as a single STRING token whose
    value is the raw text (holes are re-lexed by the parser)."""

    def run(self) -> List[Token]:
        self._pending_nl = False
        while not self.eof:
            ch = self.peek()
            if ch in " \t\r":
                self.advance()
                continue
            if ch == "\n":
                self._newline()
                continue
            if self.text.startswith("//", self.pos):
                self._line_comment("//")
                continue
            if self.text.startswith("/*", self.pos):
                self._block_comment()
                continue
            if ch == "$" and self.peek(1) == '"':
                self._cs_string(interpolated=True, verbatim=False)
                continue
            if ch == "@" and self.peek(1) == '"':
                self._cs_string(interpolated=False, verbatim=True)
                continue
            if ch == "$" and self.peek(1) == "@" and self.peek(2) == '"':
                self.advance(2)
                self._cs_string(interpolated=True, verbatim=True)
                continue
            if ch == '"':
                self._cs_string(interpolated=False, verbatim=False)
                continue
            if ch == "'":
                self._char()
                continue
            m = _NUM_RE.match(self.text, self.pos)
            if m and not ch.isalpha():
                self._number(m)
                continue
            m = _IDENT_RE.match(self.text, self.pos)
            if m:
                self._identifier(m)
                continue
            if self._operator():
                continue
            start = self.mark()
            c = self.advance()
            self._push(Token(TokenKind.PUNCT, c, self.span_from(start)))
        self._push(Token(TokenKind.EOF, "", self.span_from(self.mark())))
        return self._tokens

    def _identifier(self, m: re.Match) -> None:
        start = self.mark()
        value = m.group(0)
        self.advance(len(value))
        kind = TokenKind.KEYWORD if value in KEYWORDS else TokenKind.IDENT
        self._push(Token(kind, value, self.span_from(start)))

    def _operator(self) -> bool:
        for op in _OPERATORS:
            if self.text.startswith(op, self.pos):
                # '->' still valid; '??' etc. handled by list
                start = self.mark()
                self.advance(len(op))
                self._push(Token(TokenKind.OP, op, self.span_from(start)))
                return True
        return False

    def _cs_string(self, interpolated: bool, verbatim: bool) -> None:
        start = self.mark()
        if interpolated:
            self.advance()  # '$'
        if verbatim:
            self.advance()  # '@'
        self.advance()  # '"'
        parts: List[str] = []
        while not self.eof:
            ch = self.peek()
            if verbatim:
                if ch == '"':
                    if self.peek(1) == '"':
                        parts.append('""')
                        self.advance(2)
                        continue
                    self.advance()
                    break
                if ch == "\n":
                    parts.append(self.advance())
                    continue
                parts.append(self.advance())
                continue
            # regular / interpolated: track braces so holes stay raw
            if ch == "\\":
                parts.append(self.advance())
                if not self.eof:
                    parts.append(self.advance())
                continue
            if ch == '"':
                self.advance()
                break
            if ch == "\n":
                break
            parts.append(self.advance())
        else:
            self.error("E7401", "unterminated string literal",
                       self.span_from(start))
        raw = self.text[start.offset:self.pos]
        if interpolated or verbatim:
            # the parser strips prefixes/quotes itself (interpolation holes,
            # @"..." escapes)
            value = raw
        else:
            value = raw[1:-1] if raw.startswith('"') and raw.endswith('"') \
                and len(raw) >= 2 else raw
        self._push(Token(TokenKind.STRING, value, self.span_from(start)))

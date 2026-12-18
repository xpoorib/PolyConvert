"""Java lexer: identifiers, keywords, literals, operators, comments."""

from __future__ import annotations

import re
from typing import List, Optional

from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind

KEYWORDS = frozenset("""
abstract assert boolean break byte case catch char class const continue
default do double else enum extends final finally float for goto if
implements import instanceof int interface long native new package
private protected public return short static strictfp super switch
synchronized this throw throws transient try void volatile while
var yield record sealed permits non-sealed module opens requires
exports to uses true false null
""".split())

CONTEXTUAL = frozenset("permits record sealed open opens requires exports "
                       "to uses var yield".split())

_NUM_RE = re.compile(
    r"0[xX][0-9a-fA-F_]+[lL]?|0[bB][01_]+[lL]?|"
    r"\d[\d_]*\.?[\d_]*(?:[eE][+-]?\d+)?[fFdDlL]?|"
    r"\.\d[\d_]*(?:[eE][+-]?\d+)?[fFdDlL]?"
)

_IDENT_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")

_OPERATORS = [
    ">>>=", ">>>", "===", "!==", "...", "<<=", ">>=", "&&", "||", "==", "!=",
    "<=", ">=", "++", "--", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=",
    "<<", ">>", "->", "::", "?:", ".",
    "=", "<", ">", "+", "-", "*", "/", "%", "!", "~", "&", "|", "^", "?", ":",
    "@", "\\",
]


class JavaLexer(BaseLexer):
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
            if ch == '"':
                if self.text.startswith('"""', self.pos):
                    self._text_block()
                else:
                    self._string('"')
                continue
            if ch == "'":
                self._char()
                continue
            m = _NUM_RE.match(self.text, self.pos)
            if m and (not ch.isalpha()):
                self._number(m)
                continue
            m = _IDENT_RE.match(self.text, self.pos)
            if m:
                self._identifier(m)
                continue
            if ch in "$":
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

    def _push(self, tok: Token) -> Token:
        if tok.kind is TokenKind.NEWLINE:
            self._pending_nl = True
            return tok
        if self._pending_nl and tok.kind not in (
                TokenKind.COMMENT, TokenKind.NEWLINE, TokenKind.EOF):
            self._tokens.append(Token(TokenKind.NEWLINE, "\n",
                                      self.span_from(self.mark())))
            self._pending_nl = False
        self._tokens.append(tok)
        return tok

    def _newline(self) -> None:
        start = self.mark()
        self.advance()
        self._pending_nl = True
        self._cur_nl = Token(TokenKind.NEWLINE, "\n", self.span_from(start))

    def _identifier(self, m: re.Match) -> None:
        start = self.mark()
        value = m.group(0)
        self.advance(len(value))
        kind = TokenKind.KEYWORD if value in KEYWORDS else TokenKind.IDENT
        self._push(Token(kind, value, self.span_from(start)))

    def _number(self, m: re.Match) -> None:
        start = self.mark()
        value = m.group(0)
        self.advance(len(value))
        self._push(Token(TokenKind.NUMBER, value, self.span_from(start)))

    def _string(self, quote: str) -> None:
        start = self.mark()
        self.advance()
        parts: List[str] = []
        while not self.eof:
            ch = self.peek()
            if ch == "\\":
                parts.append(self.advance())
                if not self.eof:
                    parts.append(self.advance())
                continue
            if ch == quote:
                self.advance()
                break
            if ch == "\n":
                break
            parts.append(self.advance())
        else:
            self.error("E7301", "unterminated string literal", self.span_from(start))
        self._push(Token(TokenKind.STRING, "".join(parts), self.span_from(start)))

    def _char(self) -> None:
        start = self.mark()
        self.advance()
        while not self.eof and self.peek() != "'":
            if self.peek() == "\\":
                self.advance()
                if not self.eof:
                    self.advance()
                continue
            if self.peek() == "\n":
                break
            self.advance()
        if self.peek() == "'":
            self.advance()
        else:
            self.error("E7302", "unterminated char literal", self.span_from(start))
        self._push(Token(TokenKind.STRING, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _text_block(self) -> None:
        start = self.mark()
        self.advance(3)
        while not self.eof and not self.text.startswith('"""', self.pos):
            self.advance()
        if self.text.startswith('"""', self.pos):
            self.advance(3)
        else:
            self.error("E7303", "unterminated text block", self.span_from(start))
        self._push(Token(TokenKind.STRING, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _line_comment(self, marker: str) -> None:
        start = self.mark()
        while not self.eof and self.peek() != "\n":
            self.advance()
        self._push(Token(TokenKind.COMMENT, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _block_comment(self) -> None:
        start = self.mark()
        self.advance(2)
        while not self.eof and not self.text.startswith("*/", self.pos):
            self.advance()
        if self.text.startswith("*/", self.pos):
            self.advance(2)
        else:
            self.error("E7304", "unterminated block comment", self.span_from(start))
        self._push(Token(TokenKind.COMMENT, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _operator(self) -> bool:
        for op in _OPERATORS:
            if self.text.startswith(op, self.pos):
                start = self.mark()
                self.advance(len(op))
                self._push(Token(TokenKind.OP, op, self.span_from(start)))
                return True
        return False

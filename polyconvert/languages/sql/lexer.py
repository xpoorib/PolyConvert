"""SQL lexer: keywords (case-insensitive), identifiers, literals, operators."""

from __future__ import annotations

import re
from typing import List

from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind

KEYWORDS = frozenset("""
select from where group by having join left right inner full outer on
order asc desc limit offset insert into values update set delete create
table drop alter add column primary key references not null default
unique check constraint view index union all distinct as and or in is
like between exists case when then else end asc desc cross lateral
using interval true false null unknown cascade restrict
""".split())

_NUM_RE = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_OPERATORS = sorted(
    ["<>", "!=", "<=", ">=", "||", "::", "=", "<", ">", "+", "-", "*", "/",
     "%", "^"],
    key=len, reverse=True,
)


class SQLLexer(BaseLexer):
    def _push(self, tok: Token) -> Token:
        self._tokens.append(tok)
        return tok

    def run(self) -> List[Token]:
        # Newlines inside parentheses are insignificant in SQL: track depth
        # and swallow them so multi-line column/value lists parse cleanly.
        depth = 0
        while not self.eof:
            ch = self.peek()
            if ch in " \t\r":
                self.advance()
                continue
            if ch == "\n":
                start = self.mark()
                self.advance()
                if depth == 0:
                    self._push(Token(TokenKind.NEWLINE, "\n",
                                     self.span_from(start)))
                continue
            if self.text.startswith("--", self.pos):
                start = self.mark()
                while not self.eof and self.peek() != "\n":
                    self.advance()
                self._push(Token(TokenKind.COMMENT,
                                 self.text[start.offset:self.pos],
                                 self.span_from(start)))
                continue
            if self.text.startswith("/*", self.pos):
                start = self.mark()
                self.advance(2)
                while not self.eof and not self.text.startswith("*/", self.pos):
                    self.advance()
                if not self.eof:
                    self.advance(2)
                self._push(Token(TokenKind.COMMENT,
                                 self.text[start.offset:self.pos],
                                 self.span_from(start)))
                continue
            if ch in "'\"":
                self._quoted(ch)
                continue
            if ch == "`":
                self._backtick()
                continue
            m = _NUM_RE.match(self.text, self.pos)
            if m and (ch.isdigit() or (ch == "." and self.peek(1).isdigit())):
                start = self.mark()
                value = m.group(0)
                self.advance(len(value))
                self._push(Token(TokenKind.NUMBER, value, self.span_from(start)))
                continue
            m = _IDENT_RE.match(self.text, self.pos)
            if m:
                start = self.mark()
                value = m.group(0)
                self.advance(len(value))
                kind = (TokenKind.KEYWORD if value.lower() in KEYWORDS
                        else TokenKind.IDENT)
                # keep original spelling for keywords (parser lowercases)
                self._push(Token(kind, value, self.span_from(start)))
                continue
            matched = False
            for op in _OPERATORS:
                if self.text.startswith(op, self.pos):
                    start = self.mark()
                    self.advance(len(op))
                    self._push(Token(TokenKind.OP, op, self.span_from(start)))
                    matched = True
                    break
            if matched:
                continue
            if ch in "(),;.":
                start = self.mark()
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth = max(0, depth - 1)
                self.advance()
                self._push(Token(TokenKind.PUNCT, ch, self.span_from(start)))
                continue
            start = self.mark()
            c = self.advance()
            self.error("E9101", f"unexpected character {c!r}", start)
            self._push(Token(TokenKind.PUNCT, c, self.span_from(start)))
        self._push(Token(TokenKind.EOF, "", self.span_from(self.mark())))
        return self._tokens

    def _quoted(self, quote: str) -> None:
        start = self.mark()
        self.advance()
        buf: List[str] = []
        while not self.eof:
            ch = self.peek()
            if ch == quote:
                if self.peek(1) == quote:  # '' escape
                    buf.append(quote)
                    self.advance(2)
                    continue
                self.advance()
                break
            if ch == "\\" and quote == '"':
                self.advance()
                if not self.eof:
                    buf.append(self.advance())
                continue
            buf.append(self.advance())
        else:
            self.error("E9102", "unterminated string literal", start)
        self._push(Token(TokenKind.STRING, "".join(buf),
                         self.span_from(start)))

    def _backtick(self) -> None:
        start = self.mark()
        self.advance()
        buf: List[str] = []
        while not self.eof and self.peek() != "`":
            buf.append(self.advance())
        if not self.eof:
            self.advance()
        else:
            self.error("E9102", "unterminated quoted identifier", start)
        self._push(Token(TokenKind.IDENT, "".join(buf),
                         self.span_from(start)))

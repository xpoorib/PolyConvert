"""CSS lexer: coarse stylesheet tokens for validation and reassembly."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind

_SPECIAL = "{}[]():;,~>+*"


class CSSLexer(BaseLexer):
    def run(self) -> List[Token]:
        while not self.eof:
            if self.peek() == "\n":
                start = self.mark()
                self.advance()
                self._push(Token(TokenKind.NEWLINE, "\n", self.span_from(start)))
                continue
            if self.text.startswith("/*", self.pos):
                self._comment()
            elif self.peek() == '"' or self.peek() == "'":
                self._string()
            elif self.peek() in _SPECIAL:
                start = self.mark()
                ch = self.advance()
                self._push(Token(TokenKind.PUNCT, ch, self.span_from(start)))
            elif self.peek() == "@":
                self._at_keyword()
            else:
                self._run()
        self._push(Token(TokenKind.EOF, "", self.span_from(self.mark())))
        return self._tokens

    def _push(self, tok: Token) -> Token:
        self._tokens.append(tok)
        return tok

    def _comment(self) -> None:
        start = self.mark()
        self.advance(2)
        while not self.eof and not self.text.startswith("*/", self.pos):
            self.advance()
        if self.text.startswith("*/", self.pos):
            self.advance(2)
        else:
            self.error("E8201", "unterminated CSS comment", self.span_from(start))
        self._push(Token(TokenKind.COMMENT, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _string(self) -> None:
        start = self.mark()
        quote = self.advance()
        while not self.eof:
            ch = self.peek()
            if ch == "\\":
                self.advance()
                if not self.eof:
                    self.advance()
                continue
            if ch == quote:
                self.advance()
                break
            if ch == "\n":
                break
            self.advance()
        else:
            self.error("E8202", "unterminated CSS string", self.span_from(start))
        self._push(Token(TokenKind.STRING, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _at_keyword(self) -> None:
        start = self.mark()
        self.advance()  # '@'
        while not self.eof and (self.peek().isalnum() or self.peek() == "-"):
            self.advance()
        self._push(Token(TokenKind.KEYWORD, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _run(self) -> None:
        start = self.mark()
        buf: List[str] = []
        while not self.eof:
            ch = self.peek()
            if ch in _SPECIAL or ch in "\"'" or self.text.startswith("/*", self.pos) \
                    or ch == "@":
                break
            if ch == "\n":
                break
            buf.append(self.advance())
        if buf:
            self._push(Token(TokenKind.OTHER, "".join(buf), self.span_from(start)))

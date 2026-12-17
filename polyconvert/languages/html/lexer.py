"""HTML lexer: coarse markup tokens (tags, comments, text, doctype)."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind


class HTMLLexer(BaseLexer):
    """Splits HTML into TAG / COMMENT / OTHER tokens preserving exact text."""

    def run(self) -> List[Token]:
        while not self.eof:
            if self.text.startswith("<!--", self.pos):
                self._comment()
            elif self.text.startswith("<!", self.pos) or \
                    self.text.startswith("<?", self.pos):
                self._declaration()
            elif self.peek() == "<" and (self.peek(1).isalpha() or self.peek(1) in "/"):
                self._tag()
            else:
                self._text()
        self._push(Token(TokenKind.EOF, "", self.span_from(self.mark())))
        return self._tokens

    def _push(self, tok: Token) -> Token:
        self._tokens.append(tok)
        return tok

    def _comment(self) -> None:
        start = self.mark()
        self.advance(4)
        while not self.eof and not self.text.startswith("-->", self.pos):
            self.advance()
        if self.text.startswith("-->", self.pos):
            self.advance(3)
        else:
            self.error("E8101", "unterminated HTML comment", self.span_from(start))
        self._push(Token(TokenKind.COMMENT, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _declaration(self) -> None:
        # <!doctype ...> / <?php ... ?> / <![CDATA[...]]>
        start = self.mark()
        self.advance(2)
        quote: Optional[str] = None
        while not self.eof:
            ch = self.peek()
            if quote:
                if ch == quote:
                    quote = None
                self.advance()
                continue
            if ch in "\"'":
                quote = ch
                self.advance()
                continue
            if ch == ">":
                self.advance()
                break
            self.advance()
        else:
            self.error("E8102", "unterminated declaration", self.span_from(start))
        self._push(Token(TokenKind.TAG, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _tag(self) -> None:
        start = self.mark()
        self.advance()  # '<'
        if self.peek() == "/":
            self.advance()
        while not self.eof and self.peek() not in ">":
            self.advance()
        if self.peek() == ">":
            self.advance()
        else:
            self.error("E8103", "unterminated tag", self.span_from(start))
        self._push(Token(TokenKind.TAG, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _text(self) -> None:
        start = self.mark()
        buf: List[str] = []
        while not self.eof:
            if self.peek() == "<" and (self.peek(1).isalpha() or self.peek(1) in "/!"
                                       or self.text.startswith("<!--", self.pos)
                                       or self.text.startswith("<?", self.pos)):
                break
            buf.append(self.advance())
        if buf:
            self._push(Token(TokenKind.OTHER, "".join(buf), self.span_from(start)))

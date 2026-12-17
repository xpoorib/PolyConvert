"""JSON lexer: strict JSON tokens."""

from __future__ import annotations

import re
from typing import List, Optional

from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind

_PUNCT = "{}[]:,"

_NUM_RE = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")

_ESCAPES = {
    '"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f",
    "n": "\n", "r": "\r", "t": "\t",
}


class JSONLexer(BaseLexer):
    def __init__(self, text: str, filename: Optional[str], diagnostics: DiagnosticBag):
        super().__init__(text, filename, diagnostics)

    def run(self) -> List[Token]:
        while not self.eof:
            ch = self.peek()
            if ch in " \t\r\n":
                self.advance()
                continue
            if ch in _PUNCT:
                start = self.mark()
                self.advance()
                self._push(Token(TokenKind.PUNCT, ch, self.span_from(start)))
                continue
            if ch == '"':
                self._string()
                continue
            if ch == "-" or ch.isdigit():
                self._number()
                continue
            m = re.match(r"true|false|null", self.text[self.pos:])
            if m:
                start = self.mark()
                word = m.group(0)
                self.advance(len(word))
                self._push(Token(TokenKind.KEYWORD, word, self.span_from(start)))
                continue
            self.error("E7101", f"unexpected character {ch!r} in JSON",
                       self.span_from(self.mark()))
            self.advance()
        self._push(Token(TokenKind.EOF, "", self.span_from(self.mark())))
        return self._tokens

    def _push(self, tok: Token) -> Token:
        self._tokens.append(tok)
        return tok

    def _number(self) -> None:
        start = self.mark()
        m = _NUM_RE.match(self.text, self.pos)
        if not m:
            self.error("E7102", "invalid JSON number", self.span_from(start))
            self.advance()
            return
        self.advance(len(m.group(0)))
        self._push(Token(TokenKind.NUMBER, m.group(0), self.span_from(start)))

    def _string(self) -> None:
        start = self.mark()
        self.advance()  # opening quote
        buf: List[str] = []
        while not self.eof:
            ch = self.peek()
            if ch == '"':
                self.advance()
                self._push(Token(TokenKind.STRING, "".join(buf),
                                 self.span_from(start)))
                return
            if ch == "\\":
                self.advance()
                esc = self.peek()
                if esc == "u":
                    self.advance()
                    hexs = self.text[self.pos:self.pos + 4]
                    if re.fullmatch(r"[0-9a-fA-F]{4}", hexs):
                        buf.append(chr(int(hexs, 16)))
                        self.advance(4)
                    else:
                        self.error("E7103", "invalid \\u escape", self.span_from(start))
                    continue
                if esc in _ESCAPES:
                    buf.append(_ESCAPES[esc])
                    self.advance()
                    continue
                self.error("E7104", f"invalid escape \\{esc or ''}",
                           self.span_from(start))
                if esc:
                    self.advance()
                continue
            if ch == "\n":
                break  # unterminated
            buf.append(self.advance())
        self.error("E7105", "unterminated JSON string", self.span_from(start))
        self._push(Token(TokenKind.STRING, "".join(buf), self.span_from(start)))

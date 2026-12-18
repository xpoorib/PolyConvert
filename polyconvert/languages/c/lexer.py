"""C lexer: preprocessor lines, literals with suffixes, longest-first ops."""

from __future__ import annotations

import re
from typing import List

from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind

KEYWORDS = frozenset("""
auto break case char const continue default do double else enum extern
float for goto if inline int long register restrict return short signed
sizeof static struct switch typedef union unsigned void volatile while
_Bool _Alignof _Generic _Noreturn _Static_assert true false NULL
""".split())

_NUM_RE = re.compile(
    r"0[xX][0-9a-fA-F]+[uUlL]*"
    r"|\d+\.\d*(?:[eE][+-]?\d+)?[fFlL]?"
    r"|\.\d+(?:[eE][+-]?\d+)?[fFlL]?"
    r"|\d+(?:[eE][+-]?\d+)?[uUlL]*")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OPERATORS = sorted(
    ["<<=", ">>=", "...", "->", "++", "--", "<<", ">>", "<=", ">=", "==",
     "!=", "&&", "||", "*=", "/=", "%=", "+=", "-=", "&=", "^=", "|=",
     ".", "+", "-", "*", "/", "%", "=", "<", ">", "!", "~", "&", "|",
     "^", "?", ":"],
    key=len, reverse=True,
)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "a": "\a",
            "b": "\b", "f": "\f", "v": "\v", "\\": "\\", "'": "'",
            '"': '"', "?": "?"}


class CLexer(BaseLexer):
    def _push(self, tok: Token) -> Token:
        self._tokens.append(tok)
        return tok

    def run(self) -> List[Token]:
        while not self.eof:
            ch = self.peek()
            if ch in " \t\r\f\v":
                self.advance()
                continue
            if ch == "\n":
                self.advance()
                continue  # C statements are ';'-terminated; no NEWLINE tokens
            if ch == "\\" and self.peek(1) == "\n":  # line continuation
                self.advance(2)
                continue
            if ch == "/":
                if self.peek(1) == "/":
                    start = self.mark()
                    while not self.eof and self.peek() != "\n":
                        self.advance()
                    self._push(Token(TokenKind.COMMENT,
                                     self.text[start.offset:self.pos],
                                     self.span_from(start)))
                    continue
                if self.peek(1) == "*":
                    start = self.mark()
                    self.advance(2)
                    while not self.eof and not \
                            self.text.startswith("*/", self.pos):
                        self.advance()
                    if not self.eof:
                        self.advance(2)
                    else:
                        self.error("E7601", "unterminated comment", start)
                    self._push(Token(TokenKind.COMMENT,
                                     self.text[start.offset:self.pos],
                                     self.span_from(start)))
                    continue
            if ch == "#":  # preprocessor directive (to end of logical line)
                start = self.mark()
                while not self.eof:
                    if self.peek() == "\\" and self.peek(1) == "\n":
                        self.advance(2)
                        continue
                    if self.peek() == "\n":
                        break
                    self.advance()
                self._push(Token(TokenKind.COMMENT,
                                 self.text[start.offset:self.pos],
                                 self.span_from(start),
                                 meta={"preproc": True}))
                continue
            if ch == '"':
                self._string(ch)
                continue
            if ch == "'":
                self._char()
                continue
            m = _NUM_RE.match(self.text, self.pos)
            if m and (ch.isdigit() or (ch == "." and self.peek(1).isdigit())):
                start = self.mark()
                value = m.group(0)
                self.advance(len(value))
                self._push(Token(TokenKind.NUMBER, value,
                                 self.span_from(start)))
                continue
            m = _IDENT_RE.match(self.text, self.pos)
            if m:
                start = self.mark()
                value = m.group(0)
                self.advance(len(value))
                kind = (TokenKind.KEYWORD if value in KEYWORDS
                        else TokenKind.IDENT)
                self._push(Token(kind, value, self.span_from(start)))
                continue
            matched = False
            for op in _OPERATORS:
                if self.text.startswith(op, self.pos):
                    start = self.mark()
                    self.advance(len(op))
                    kind = (TokenKind.PUNCT if op in ("?", ":", ",")
                            else TokenKind.OP)
                    if op in ("?", ":"):
                        kind = TokenKind.OP if op == "?" else TokenKind.PUNCT
                    self._push(Token(kind, op, self.span_from(start)))
                    matched = True
                    break
            if matched:
                continue
            if ch in "(),;{}[]":
                start = self.mark()
                self.advance()
                self._push(Token(TokenKind.PUNCT, ch, self.span_from(start)))
                continue
            start = self.mark()
            c = self.advance()
            self.error("E7602", f"unexpected character {c!r}", start)
            self._push(Token(TokenKind.PUNCT, c, self.span_from(start)))
        self._push(Token(TokenKind.EOF, "", self.span_from(self.mark())))
        return self._tokens

    def _string(self, quote: str) -> None:
        start = self.mark()
        self.advance()
        buf: List[str] = []
        while not self.eof:
            ch = self.peek()
            if ch == "\\" and not self.eof:
                self.advance()
                if self.eof:
                    break
                esc = self.advance()
                buf.append(_ESCAPES.get(esc, esc))
                continue
            if ch == '"':
                self.advance()
                break
            if ch == "\n":
                self.error("E7603", "unterminated string literal", start)
                break
            buf.append(self.advance())
        else:
            self.error("E7603", "unterminated string literal", start)
        self._push(Token(TokenKind.STRING, "".join(buf),
                         self.span_from(start), meta={"str": True}))

    def _char(self) -> None:
        start = self.mark()
        self.advance()
        buf: List[str] = []
        while not self.eof:
            ch = self.peek()
            if ch == "\\" and not self.eof:
                self.advance()
                if self.eof:
                    break
                esc = self.advance()
                buf.append(_ESCAPES.get(esc, esc))
                continue
            if ch == "'":
                self.advance()
                break
            if ch == "\n":
                self.error("E7604", "unterminated character literal", start)
                break
            buf.append(self.advance())
        else:
            self.error("E7604", "unterminated character literal", start)
        self._push(Token(TokenKind.STRING, "".join(buf),
                         self.span_from(start), meta={"char": True}))

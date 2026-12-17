"""PHP lexer: open/close tags, $variables, interpolated strings, heredocs."""

from __future__ import annotations

import re
from typing import List, Optional

from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind

KEYWORDS = frozenset((
    "abstract and array as break callable case catch class clone const continue "
    "declare default do echo else elseif empty enddeclare endfor endforeach endif "
    "endswitch endwhile enum extends final finally fn for foreach function global "
    "goto if implements include include_once instanceof insteadof interface isset "
    "list match namespace new or print private protected public readonly require "
    "require_once return static switch throw trait try unset use var while xor "
    "yield true false null"
).split())

# operators longest-first
_OPERATORS = [
    "===", "!==", "<=>", "**=", "...", "<<=", ">>=", "??=", " instanceof ",
    "->", "=>", "==", "!=", "<>", "<=", ">=", "&&", "||", "??", "++", "--",
    "**", "+=", "-=", "*=", "/=", ".=", "%=", "&=", "|=", "^=", "<<", ">>",
    "<<", ">>", "=", "<", ">", "+", "-", "*", "/", "%", "!", "~", "&", "|",
    "^", ".", "?", ":", "@", "$", "\\",
]

_PUNCT = set("()[]{};,")

_NUM_RE = re.compile(
    r"0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*\.?[\d_]*(?:[eE][+-]?\d+)?|"
    r"\.\d[\d_]*(?:[eE][+-]?\d+)?"
)
_IDENT_RE = re.compile(r"[A-Za-z_\x80-\xff][A-Za-z0-9_\x80-\xff]*(?:\\[A-Za-z_][A-Za-z0-9_]*)*")
_VARNAME_RE = re.compile(r"[A-Za-z_\x80-\xff][A-Za-z0-9_\x80-\xff]*")


class PHPLexer(BaseLexer):
    """Tokenizes PHP source (with or without ``<?php`` tags)."""

    def __init__(self, text: str, filename: Optional[str], diagnostics: DiagnosticBag):
        super().__init__(text, filename, diagnostics)
        stripped = text.lstrip()
        # snippets without markup start in PHP mode; files starting with markup
        # (including <?php) start in HTML mode so the open tag is consumed there
        self.in_php = not stripped.startswith("<")
        self._saw_open = False
        self._after_dollar = False

    def run(self) -> List[Token]:
        while not self.eof:
            if not self.in_php:
                self._scan_html()
                continue
            self._scan_php()
        self._push(Token(TokenKind.EOF, "", self.span_from(self.mark())))
        return self._tokens

    def _push(self, tok: Token) -> Token:
        self._tokens.append(tok)
        return tok

    # ------------------------------------------------------------------ html
    def _scan_html(self) -> None:
        start = self.mark()
        buf: List[str] = []
        while not self.eof:
            if self.text.startswith("<?", self.pos):
                if buf:
                    self._push(Token(TokenKind.TAG, "".join(buf), self.span_from(start)))
                    buf = []
                if self.text.startswith("<?php", self.pos):
                    self.advance(5)
                elif self.text.startswith("<?=", self.pos):
                    self.advance(3)
                    # <?= expr  =>  echo expr
                    self._push(Token(TokenKind.KEYWORD, "echo", self.span_from(start)))
                else:
                    self.advance(2)
                self.in_php = True
                self._saw_open = True
                return
            buf.append(self.advance())
        if buf:
            self._push(Token(TokenKind.TAG, "".join(buf), self.span_from(start)))

    # ------------------------------------------------------------------- php
    def _scan_php(self) -> None:
        while not self.eof:
            ch = self.peek()
            if ch in " \t\r":
                self.advance()
                continue
            if ch in "\n":
                start = self.mark()
                self.advance()
                self._push(Token(TokenKind.NEWLINE, "\n", self.span_from(start)))
                return
            if self.text.startswith("?>", self.pos):
                self.advance(2)
                self.in_php = False
                # a newline directly after ?> is consumed with the tag
                if self.peek() == "\n":
                    self.advance()
                continue
            if ch == "#":
                # comment, unless PHP 8 attribute #[...]
                if self.peek(1) == "[":
                    self._scan_attribute()
                    continue
                self._line_comment("#")
                continue
            if self.text.startswith("//", self.pos):
                self._line_comment("//")
                continue
            if self.text.startswith("/*", self.pos):
                self._block_comment()
                continue
            if ch == "$":
                start = self.mark()
                self.advance()
                self._push(Token(TokenKind.OP, "$", self.span_from(start)))
                self._after_dollar = True
                return
            if ch in "\"'":
                self._scan_string(ch)
                return
            if self.text.startswith("<<<", self.pos):
                self._scan_heredoc()
                return
            if ch.isdigit() or (ch == "." and (self.peek(1) or "").isdigit()):
                self._scan_number()
                return
            if ch.isalpha() or ch == "_" or ord(ch) > 127:
                self._scan_ident()
                return
            if ch in _PUNCT:
                start = self.mark()
                self.advance()
                self._push(Token(TokenKind.PUNCT, ch, self.span_from(start)))
                return
            if ch in ")]}":
                start = self.mark()
                self.advance()
                self._push(Token(TokenKind.PUNCT, ch, self.span_from(start)))
                return
            # operators
            for op in _OPERATORS:
                op = op.strip()
                if op and self.text.startswith(op, self.pos):
                    start = self.mark()
                    self.advance(len(op))
                    self._push(Token(TokenKind.OP, op, self.span_from(start)))
                    return
            self.error("E4101", f"unexpected character {ch!r}", self.span_from(self.mark()))
            self.advance()

    def _line_comment(self, prefix: str) -> None:
        start = self.mark()
        while not self.eof and self.peek() not in "\r\n":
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
            self.error("E4102", "unterminated block comment", self.span_from(start))
        self._push(Token(TokenKind.COMMENT, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _scan_attribute(self) -> None:
        """PHP 8 attribute: #[...] — skipped with a warning once."""
        start = self.mark()
        depth = 0
        while not self.eof:
            ch = self.advance()
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    break
        self._push(Token(TokenKind.COMMENT, self.text[start.offset:self.pos],
                         self.span_from(start)))

    def _scan_ident(self) -> None:
        start = self.mark()
        if getattr(self, "_after_dollar", False):
            self._after_dollar = False
            m = _VARNAME_RE.match(self.text, self.pos)
        else:
            m = _IDENT_RE.match(self.text, self.pos)
        assert m
        word = m.group(0)
        self.advance(len(word))
        kind = TokenKind.KEYWORD if word.lower() in KEYWORDS else TokenKind.IDENT
        value = word if kind is TokenKind.KEYWORD else word
        self._push(Token(kind, value, self.span_from(start)))

    def _scan_number(self) -> None:
        start = self.mark()
        m = _NUM_RE.match(self.text, self.pos)
        assert m
        num = m.group(0)
        self.advance(len(num))
        self._push(Token(TokenKind.NUMBER, num.replace("_", ""),
                         self.span_from(start)))

    # ---------------------------------------------------------------- strings
    def _scan_string(self, quote: str) -> None:
        start = self.mark()
        self.advance()  # opening quote
        if quote == "'":
            buf: List[str] = []
            while not self.eof:
                ch = self.peek()
                if ch == "\\":
                    self.advance()
                    nxt = self.peek()
                    if nxt in ("\\", "'"):
                        buf.append(self.advance())
                    elif nxt:
                        buf.append("\\")
                        self.advance()
                    continue
                if ch == "'":
                    self.advance()
                    break
                if ch == "\n":
                    break  # unterminated single-quoted string ends at newline
                buf.append(self.advance())
            else:
                self.error("E4103", "unterminated string literal", self.span_from(start))
            self._push(Token(TokenKind.STRING, "".join(buf), self.span_from(start)))
            return
        # double-quoted: build parts (str / (str, expr-code)) for interpolation
        parts: List[object] = []
        buf = []
        lit_open = False

        def flush():
            nonlocal lit_open
            if buf:
                if lit_open and parts:
                    parts[-1] += "".join(buf)  # type: ignore[index]
                else:
                    parts.append("".join(buf))
                buf.clear()
                lit_open = True

        while not self.eof:
            ch = self.peek()
            if ch == "\\":
                self.advance()
                esc = self.peek()
                buf.append({"n": "\n", "t": "\t", "r": "\r", "e": "\x1b",
                            "$": "$", '"': '"', "\\": "\\"}.get(esc, "\\" + (esc or "")))
                if esc:
                    self.advance()
                continue
            if ch == '"':
                self.advance()
                break
            if ch == "$" and re.match(r"[A-Za-z_]", self.peek(1) or ""):
                flush()
                lit_open = False
                code_start = self.mark()
                self.advance()
                m = _VARNAME_RE.match(self.text, self.pos)
                assert m
                name = m.group(0)
                self.advance(len(name))
                # simple variable: $name
                parts.append(("$var", name))
                # array/property access after the variable
                while self.peek() in ("[", "->") or (
                        self.peek() == "-" and self.peek(1) == ">"):
                    if self.text.startswith("->", self.pos):
                        self.advance(2)
                        m2 = _IDENT_RE.match(self.text, self.pos)
                        if m2:
                            self.advance(len(m2.group(0)))
                            parts.append((".", m2.group(0)))
                            continue
                        break
                    if self.peek() == "[":
                        self.advance()
                        depth = 1
                        code: List[str] = []
                        while not self.eof and depth:
                            c = self.peek()
                            if c == "[":
                                depth += 1
                            elif c == "]":
                                depth -= 1
                                if depth == 0:
                                    break
                            code.append(self.advance())
                        if self.peek() == "]":
                            self.advance()
                        parts.append(("[", "".join(code)))
                        continue
                    break
                continue
            if ch == "{" and self.peek(1) == "$":
                flush()
                lit_open = False
                self.advance()
                code: List[str] = []
                depth = 1
                while not self.eof and depth:
                    c = self.peek()
                    if c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                        if depth == 0:
                            break
                    code.append(self.advance())
                if self.peek() == "}":
                    self.advance()
                parts.append(("expr", "".join(code)))
                continue
            buf.append(self.advance())
        else:
            self.error("E4103", "unterminated string literal", self.span_from(start))
        flush()
        self._push(Token(TokenKind.TEMPLATE, self.text[start.offset:self.pos],
                         self.span_from(start), parts=parts,
                         meta={"quote": quote}))

    def _scan_heredoc(self) -> None:
        start = self.mark()
        self.advance(3)
        while self.peek() in (" ", "\t"):
            self.advance()
        quote = ""
        if self.peek() in ("'", '"'):
            quote = self.advance()
        m = _IDENT_RE.match(self.text, self.pos)
        if not m:
            self.error("E4104", "invalid heredoc/nowdoc label", self.span_from(start))
            return
        label = m.group(0)
        self.advance(len(label))
        if quote:
            if self.peek() == quote:
                self.advance()
        while not self.eof and self.peek() not in "\r\n":
            self.advance()
        if self.peek() in "\r\n":
            self.advance()
            if self.peek() == "\n" and self.text[self.pos - 1] == "\r":
                pass
        body: List[str] = []
        while not self.eof:
            line_start = self.pos
            line = []
            while not self.eof and self.peek() not in "\r\n":
                line.append(self.advance())
            line_text = "".join(line)
            if line_text.strip() == label:
                # consume label line
                while not self.eof and self.peek() not in "\r\n":
                    self.advance()
                if self.peek() in "\r\n":
                    self.advance()
                break
            body.append(line_text)
            if self.peek() == "\r":
                self.advance()
            if self.peek() == "\n":
                self.advance()
                body.append("\n")
            elif self.eof:
                break
        else:
            self.error("E4105", f"unterminated heredoc {label}", self.span_from(start))
        # nowdoc (single-quoted label) is a plain string; heredoc keeps interpolation
        if quote == "'":
            self._push(Token(TokenKind.STRING, "".join(body),
                             self.span_from(start)))
            return
        text = "".join(body)
        # very simple interpolation: $var and {$expr}
        parts: List[object] = []
        pos = 0
        while pos < len(text):
            m = re.search(r"\$[A-Za-z_][A-Za-z0-9_]*|\{\$[^}]*\}", text[pos:])
            if not m:
                parts.append(text[pos:])
                break
            if m.start():
                parts.append(text[pos:pos + m.start()])
            tok = m.group(0)
            if tok.startswith("{$"):
                parts.append(("expr", tok[2:-1]))
            else:
                parts.append(("$var", tok[1:]))
            pos += m.end()
        self._push(Token(TokenKind.TEMPLATE, self.text[start.offset:self.pos],
                         self.span_from(start), parts=parts, meta={"heredoc": True}))

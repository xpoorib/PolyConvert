"""Python lexer: indentation-sensitive tokenizer with f-string support."""

from __future__ import annotations

import keyword
from typing import List, Optional

from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind

KEYWORDS = frozenset(keyword.kwlist) | {"match", "case"}

_STRING_PREFIXES = {
    "r", "b", "u", "f", "rb", "br", "fr", "rf",
    "R", "B", "U", "F", "RB", "BR", "FR", "RF",
    "Rb", "rB", "Br", "bR", "FR", "fr", "Rf", "rF", "Br", "bR",
}

_OPERATORS = sorted([
    "**=", "//=", ">>=", "<<=", "...", "==", "!=", "<=", ">=",
    "->", ":=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "@=",
    "**", "//", ">>", "<<",
    "+", "-", "*", "/", "%", "&", "|", "^", "~", "<", ">", "=", "@", "!",
], key=len, reverse=True)

_PUNCT = set("()[]{},;:.")


class PythonLexer(BaseLexer):
    def __init__(self, text, filename=None, diagnostics=None):
        super().__init__(text, filename, diagnostics)
        self.indent_stack: List[int] = [0]
        self.at_line_start = True
        self.paren_depth = 0
        self.line_has_code = False

    # -- helpers -----------------------------------------------------------
    def _indent_width(self) -> int:
        width = 0
        while self.peek() in (" ", "\t"):
            if self.peek() == "\t":
                width = (width // 8 + 1) * 8
            else:
                width += 1
            self.advance()
        return width

    def _line_is_blank_or_comment(self) -> bool:
        rest = self.text[self.pos:].split("\n", 1)[0]
        return rest.strip() == "" or rest.lstrip().startswith("#")

    def _process_line_start(self) -> None:
        """Emit INDENT/DEDENT for a real code line; skip blank lines."""
        while not self.eof:
            save = (self.pos, self.line, self.col)
            width = self._indent_width()
            if self.eof:
                self.pos, self.line, self.col = save
                return
            ch = self.peek()
            if ch == "\n":                      # blank line: no tokens
                self.advance()
                continue
            if ch == "#":                       # comment-only line: ignore indent
                self.at_line_start = False
                return
            # real code line
            top = self.indent_stack[-1]
            start = self.mark()
            if width > top:
                self.indent_stack.append(width)
                self.emit(TokenKind.INDENT, "", start)
            elif width < top:
                while self.indent_stack and width < self.indent_stack[-1]:
                    self.indent_stack.pop()
                    self.emit(TokenKind.DEDENT, "", start)
                if self.indent_stack[-1] != width:
                    self.error("E3101", f"unindent does not match any outer indentation level "
                                        f"(column {width})", start)
            self.at_line_start = False
            self.line_has_code = False
            return

    # -- strings -----------------------------------------------------------
    @staticmethod
    def _cook(raw: str, is_raw: bool) -> str:
        if is_raw:
            return raw
        out: List[str] = []
        i = 0
        simple = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"',
                  "0": "\0", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "e": "\x1b"}
        while i < len(raw):
            ch = raw[i]
            if ch != "\\" or i + 1 >= len(raw):
                out.append(ch)
                i += 1
                continue
            nxt = raw[i + 1]
            if nxt in simple:
                out.append(simple[nxt])
                i += 2
            elif nxt == "x" and i + 3 < len(raw):
                try:
                    out.append(chr(int(raw[i + 2:i + 4], 16)))
                    i += 4
                except ValueError:
                    out.append(ch)
                    i += 1
            elif nxt == "u" and i + 5 < len(raw):
                try:
                    out.append(chr(int(raw[i + 2:i + 6], 16)))
                    i += 6
                except ValueError:
                    out.append(ch)
                    i += 1
            elif nxt in "01234567":
                j = i + 1
                while j < len(raw) and j < i + 4 and raw[j] in "01234567":
                    j += 1
                out.append(chr(int(raw[i + 1:j], 8) & 0xFF))
                i = j
            elif nxt == "\n":                   # line continuation
                i += 2
            else:
                out.append(nxt)                 # unknown escape: keep the char
                i += 2
        return "".join(out)

    def _scan_string(self, prefix: str) -> None:
        start = self.mark()
        is_raw = "r" in prefix.lower()
        is_f = "f" in prefix.lower()
        quote_char = self.peek()
        triple = self.peek(1) == quote_char and self.peek(2) == quote_char
        quote = quote_char * (3 if triple else 1)
        self.advance(len(quote))
        buf: List[str] = []
        parts: List[object] = []
        specs: dict = {}
        lit_open = False          # True when parts[-1] is a literal we may extend

        def flush_lit():
            nonlocal lit_open
            if buf:
                if lit_open and parts:
                    parts[-1] += "".join(buf)  # type: ignore[index]
                else:
                    parts.append("".join(buf))
                buf.clear()
                lit_open = True

        def end_lit():
            nonlocal lit_open
            lit_open = False

        while True:
            if self.eof:
                self.error("E3104", "unterminated string literal", start)
                break
            if self.startswith(quote):
                # ensure a triple quote isn't cut short by a single char
                self.advance(len(quote))
                break
            ch = self.peek()
            if ch == "\\" and not triple and self.peek(1) == "\n":
                self.advance(2)                 # line continuation
                continue
            if ch == "\\":
                # keep escapes verbatim in raw text; cooking happens per segment
                esc_start = self.pos
                self.advance()
                if not self.eof:
                    self.advance()
                seg = self.text[esc_start:self.pos]
                buf.append(self._cook(seg, is_raw))
                continue
            if is_f and ch == "{" and self.peek(1) == "{":
                buf.append("{")
                self.advance(2)
                continue
            if is_f and ch == "}" and self.peek(1) == "}":
                buf.append("}")
                self.advance(2)
                continue
            if is_f and ch == "{":
                flush_lit()
                end_lit()
                code_start = self.pos + 1
                idx = len(parts)
                spec = self._scan_fstring_field()
                parts.append(self.text[code_start:self.pos - 1])  # code without braces
                specs[idx] = spec
                continue
            if ch == "\n" and not triple:
                self.pos -= 0  # no-op guard
            buf.append(self._cook(ch, is_raw) if not is_raw else ch)
            self.advance()

        flush_lit()
        value = "".join(p for p in parts if isinstance(p, str))
        meta = {}
        if is_f:
            meta["fstring"] = True
            meta["specs"] = specs
            self.emit(TokenKind.TEMPLATE, self.text[start.offset:self.pos], start,
                      parts=parts, meta=meta)
        else:
            self.emit(TokenKind.STRING, value, start, meta=meta)

    def _scan_fstring_field(self) -> str:
        """Scan ``{expr!conv:spec}``; positioned at '{'. Returns the suffix
        (``!conv:spec``) after the expression; consumes the closing '}'."""
        self.advance()  # '{'
        depth = 1
        expr_chars: List[str] = []
        suffix = ""
        mode = "expr"          # expr | conv | spec
        conv_chars: List[str] = []
        spec_chars: List[str] = []
        spec_depth = 0
        quote: Optional[str] = None
        while not self.eof:
            ch = self.peek()
            if quote:
                expr_chars.append(ch) if mode == "expr" else (
                    spec_chars.append(ch) if mode == "spec" else conv_chars.append(ch))
                self.advance()
                if ch == "\\" and mode == "expr":
                    if not self.eof:
                        (expr_chars if mode == "expr" else spec_chars).append(self.peek())
                        self.advance()
                    continue
                if len(quote) == 1 and ch == quote:
                    quote = None
                elif len(quote) == 3 and self.text.startswith(quote, self.pos - 3):
                    quote = None
                continue
            if mode == "spec":
                if ch == "{":
                    spec_depth += 1
                    spec_chars.append(ch)
                    self.advance()
                    continue
                if ch == "}":
                    if spec_depth == 0:
                        self.advance()
                        break
                    spec_depth -= 1
                    spec_chars.append(ch)
                    self.advance()
                    continue
                spec_chars.append(ch)
                self.advance()
                continue
            # expr or conv mode, outside quotes
            if ch in "'\"":
                quote = ch * (3 if self.text.startswith(ch * 3, self.pos) else 1)
                (expr_chars if mode == "expr" else conv_chars).append(quote)
                self.advance(len(quote))
                continue
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                if ch == "}" and depth == 1:
                    self.advance()
                    break
                depth -= 1
            if mode == "expr" and ch == "!" and self.peek(1) != "=" and depth == 1:
                mode = "conv"
                self.advance()
                continue
            if mode == "expr" and ch == ":" and depth == 1:
                mode = "spec"
                self.advance()
                continue
            (expr_chars if mode == "expr" else conv_chars).append(ch)
            self.advance()
        if conv_chars:
            suffix += "!" + "".join(conv_chars)
        if spec_chars:
            suffix += ":" + "".join(spec_chars)
        return suffix

    # -- main loop ----------------------------------------------------------
    def tokenize(self) -> List[Token]:
        while not self.eof:
            if self.at_line_start and self.paren_depth == 0:
                self._process_line_start()
                if self.eof:
                    break
            ch = self.peek()
            if ch in (" ", "\t"):
                self.advance()
                continue
            if ch == "\n":
                self.advance()
                if self.paren_depth == 0 and self.line_has_code:
                    start = self.mark()
                    self.emit(TokenKind.NEWLINE, "\n", start)
                self.at_line_start = True
                self.line_has_code = False
                continue
            if ch == "\\" and self.peek(1) == "\n":
                self.advance(2)
                continue
            if ch == "#":
                start = self.mark()
                end = self.text.find("\n", self.pos)
                if end == -1:
                    end = len(self.text)
                comment = self.text[self.pos:end]
                self.advance(end - self.pos)
                self.emit(TokenKind.COMMENT, comment.rstrip(), start)
                continue

            start = self.mark()
            self.line_has_code = True

            # identifiers / keywords / string prefixes
            if ch.isalpha() or ch == "_":
                j = self.pos
                while j < len(self.text) and (self.text[j].isalnum() or self.text[j] == "_"):
                    j += 1
                word = self.text[self.pos:j]
                nxt = self.text[j] if j < len(self.text) else ""
                if word.lower() in {p.lower() for p in _STRING_PREFIXES} and nxt in "'\"":
                    self.advance(j - self.pos)
                    self._scan_string(word)
                    continue
                self.advance(j - self.pos)
                kind = TokenKind.KEYWORD if word in KEYWORDS else TokenKind.IDENT
                self.emit(kind, word, start)
                continue

            # numbers
            if ch.isdigit() or (ch == "." and self.peek(1).isdigit()):
                self._scan_number(start)
                continue

            # strings
            if ch in "'\"":
                self._scan_string("")
                continue

            # operators
            matched = None
            for op in _OPERATORS:
                if self.startswith(op):
                    matched = op
                    break
            if matched:
                if matched in ("(", "[", "{"):
                    self.paren_depth += 1
                elif matched in (")", "]", "}"):
                    self.paren_depth = max(0, self.paren_depth - 1)
                self.advance(len(matched))
                self.emit(TokenKind.OP if matched not in _PUNCT else TokenKind.PUNCT, matched, start)
                continue
            if ch in _PUNCT:
                if ch in "([{":
                    self.paren_depth += 1
                elif ch in ")]}":
                    self.paren_depth = max(0, self.paren_depth - 1)
                self.advance()
                self.emit(TokenKind.PUNCT, ch, start)
                continue

            self.error("E3102", f"unexpected character {ch!r}", start)
            self.advance()

        # file ended without a final newline: synthesise one before dedents
        start = self.mark()
        if self.line_has_code and not self.at_line_start:
            self.emit(TokenKind.NEWLINE, "\n", start)
        while len(self.indent_stack) > 1:
            self.indent_stack.pop()
            self.emit(TokenKind.DEDENT, "", start)
        self.emit(TokenKind.EOF, "", start)
        return self._tokens

    def _scan_number(self, start) -> None:
        text = self.text
        i = self.pos
        n = len(text)
        if text[i] == "0" and i + 1 < n and text[i + 1] in "xXoObB":
            i += 2
            while i < n and (text[i].isalnum() or text[i] == "_"):
                i += 1
        else:
            while i < n and (text[i].isdigit() or text[i] == "_"):
                i += 1
            if i < n and text[i] == "." and not text.startswith("...", i):
                i += 1
                while i < n and (text[i].isdigit() or text[i] == "_"):
                    i += 1
            if i < n and text[i] in "eE" and (i + 1 < n and (text[i + 1].isdigit() or text[i + 1] in "+-")):
                i += 2
                while i < n and (text[i].isdigit() or text[i] == "_"):
                    i += 1
            if i < n and text[i] in "jJ":
                i += 1
        raw = text[self.pos:i]
        self.advance(i - self.pos)
        self.emit(TokenKind.NUMBER, raw, start)

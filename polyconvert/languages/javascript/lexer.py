"""JavaScript lexer (ES2020 subset): brace-based, template literals, regex."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core.lexer import BaseLexer
from polyconvert.core.tokens import Token, TokenKind

KEYWORDS = frozenset({
    "break", "case", "catch", "class", "const", "continue", "debugger", "default",
    "delete", "do", "else", "export", "extends", "finally", "for", "function",
    "if", "import", "in", "instanceof", "new", "return", "super", "switch",
    "this", "throw", "try", "typeof", "var", "void", "while", "with", "yield",
    "let", "static", "async", "await", "get", "set", "of",
    "true", "false", "null",
})

# contextual keywords that are ordinary identifiers in most positions
CONTEXTUAL = frozenset({"get", "set", "of", "async", "await", "let", "static", "from", "as"})

_OPERATORS = sorted([
    ">>>=", "...", "===", "!==", "**=", "&&=", "||=", "??=",
    "<<=", ">>=", ">>>", "=>", "==", "!=", "<=", ">=", "&&", "||", "??",
    "?.", "++", "--", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=",
    "**", "<<", ">>", ">>>",
    "+", "-", "*", "/", "%", "&", "|", "^", "~", "!", "<", ">", "=", "?", ":",
], key=len, reverse=True)

_PUNCT = set("()[]{},;.")


class JSLexer(BaseLexer):
    def __init__(self, text, filename=None, diagnostics=None):
        super().__init__(text, filename, diagnostics)
        self.prev_significant: Optional[Token] = None

    def _regex_allowed(self) -> bool:
        prev = self.prev_significant
        if prev is None:
            return True
        if prev.kind is TokenKind.KEYWORD:
            return prev.value in ("return", "typeof", "case", "delete", "void", "in",
                                  "instanceof", "new", "do", "else", "yield", "await",
                                  "throw")
        if prev.kind in (TokenKind.NUMBER, TokenKind.STRING, TokenKind.TEMPLATE,
                         TokenKind.IDENT, TokenKind.REGEX):
            return False
        if prev.kind in (TokenKind.OP, TokenKind.PUNCT):
            return prev.value not in (")", "]", "}")
        return True

    def _push(self, tok: Token) -> Token:
        if tok.kind not in (TokenKind.COMMENT, TokenKind.NEWLINE):
            self.prev_significant = tok
        self._tokens.append(tok)
        return tok

    def _scan_string(self, quote: str) -> None:
        start = self.mark()
        self.advance()
        buf: List[str] = []
        while True:
            if self.eof or self.peek() == "\n":
                self.error("E3201", "unterminated string literal", start)
                break
            ch = self.peek()
            if ch == "\\":
                self.advance()
                if self.eof:
                    break
                esc = self.advance()
                if esc == "x" and len(self.text) >= self.pos + 2:
                    try:
                        buf.append(chr(int(self.text[self.pos:self.pos + 2], 16)))
                        self.advance(2)
                        continue
                    except ValueError:
                        pass
                    buf.append("\\x")
                    continue
                if esc == "u" and self.peek() == "{":
                    self.advance()
                    hexs = ""
                    while not self.eof and self.peek() != "}":
                        hexs += self.advance()
                    if self.peek() == "}":
                        self.advance()
                    try:
                        buf.append(chr(int(hexs, 16)))
                    except ValueError:
                        buf.append("\\u{" + hexs + "}")
                    continue
                if esc == "u":
                    hexs = self.text[self.pos:self.pos + 4]
                    self.advance(min(4, len(self.text) - self.pos))
                    try:
                        buf.append(chr(int(hexs, 16)))
                    except ValueError:
                        buf.append("\\u" + hexs)
                    continue
                mapping = {"n": "\n", "t": "\t", "r": "\r", "'": "'", '"': '"',
                           "\\": "\\", "0": "\0", "b": "\b", "f": "\f", "v": "\v"}
                if esc in mapping:
                    buf.append(mapping[esc])
                elif esc == "\n":
                    pass                      # line continuation
                else:
                    buf.append("\\" + esc)
                continue
            if ch == quote:
                self.advance()
                break
            buf.append(ch)
            self.advance()
        self._push(Token(TokenKind.STRING, "".join(buf), self.span_from(start)))

    def _scan_template(self) -> None:
        start = self.mark()
        self.advance()  # `
        parts: List[object] = []
        buf: List[str] = []
        field_specs: dict = {}
        lit_open = False          # True when parts[-1] is a literal we may extend

        def flush():
            nonlocal lit_open
            if buf:
                if lit_open and parts:
                    parts[-1] += "".join(buf)  # type: ignore[index]
                else:
                    parts.append("".join(buf))
                buf.clear()
                lit_open = True

        while True:
            if self.eof:
                self.error("E3202", "unterminated template literal", start)
                break
            ch = self.peek()
            if ch == "\\":
                self.advance()
                if not self.eof:
                    esc = self.advance()
                    buf.append({"n": "\n", "t": "\t", "r": "\r", "`": "`",
                                "\\": "\\", "$": "$"}.get(esc, "\\" + esc))
                continue
            if ch == "`":
                self.advance()
                break
            if ch == "$" and self.peek(1) == "{":
                flush()
                lit_open = False
                idx = len(parts)
                self.advance(2)
                code_start = self.pos
                depth = 1
                quote: Optional[str] = None
                while not self.eof and depth > 0:
                    c = self.peek()
                    if quote:
                        if c == "\\":
                            self.advance()
                            if not self.eof:
                                self.advance()
                            continue
                        if c == quote:
                            quote = None
                        self.advance()
                        continue
                    if c in "'\"":
                        quote = c
                    elif c in "{([":
                        depth += 1
                    elif c in ")]}":
                        depth -= 1
                        if depth == 0:
                            break
                    self.advance()
                code = self.text[code_start:self.pos]
                if self.peek() == "}":
                    self.advance()
                parts.append(code)
                field_specs[idx] = ""
                continue
            buf.append(ch)
            self.advance()
        flush()
        tok = Token(TokenKind.TEMPLATE, self.text[start.offset:self.pos],
                    self.span_from(start), parts=parts, meta={"specs": field_specs})
        self._push(tok)

    def _scan_regex(self) -> None:
        start = self.mark()
        self.advance()  # '/'
        buf: List[str] = []
        in_class = False
        while True:
            if self.eof or self.peek() == "\n":
                self.error("E3203", "unterminated regular expression", start)
                break
            ch = self.peek()
            if ch == "\\":
                buf.append(self.advance())
                if not self.eof:
                    buf.append(self.advance())
                continue
            if ch == "[":
                in_class = True
            elif ch == "]":
                in_class = False
            elif ch == "/" and not in_class:
                self.advance()
                break
            buf.append(ch)
            self.advance()
        flags = ""
        while not self.eof and self.peek() in "dgimsuy":
            flags += self.advance()
        self._push(Token(TokenKind.REGEX, "".join(buf), self.span_from(start),
                         meta={"flags": flags}))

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
            if i < n and text[i] == ".":
                i += 1
                while i < n and (text[i].isdigit() or text[i] == "_"):
                    i += 1
            if i < n and text[i] in "eE":
                j = i + 1
                if j < n and text[j] in "+-":
                    j += 1
                if j < n and text[j].isdigit():
                    i = j
                    while i < n and text[i].isdigit():
                        i += 1
            if i < n and text[i] in "nN" and not (i + 1 < n and text[i + 1].isalpha()):
                i += 1  # BigInt suffix
        raw = text[self.pos:i]
        self.advance(i - self.pos)
        self._push(Token(TokenKind.NUMBER, raw, self.span_from(start)))

    def tokenize(self) -> List[Token]:
        while not self.eof:
            ch = self.peek()
            if ch in " \t\f\v ":
                self.advance()
                continue
            if ch == "\n":
                start = self.mark()
                self.advance()
                self._push(Token(TokenKind.NEWLINE, "\n", self.span_from(start)))
                continue
            if ch == "/" and self.peek(1) == "/":
                start = self.mark()
                end = self.text.find("\n", self.pos)
                if end == -1:
                    end = len(self.text)
                comment = self.text[self.pos:end]
                self.advance(end - self.pos)
                self._push(Token(TokenKind.COMMENT, comment.rstrip(), self.span_from(start)))
                continue
            if ch == "/" and self.peek(1) == "*":
                start = self.mark()
                self.advance(2)
                while not self.eof and not (self.peek() == "*" and self.peek(1) == "/"):
                    self.advance()
                if not self.eof:
                    self.advance(2)
                self._push(Token(TokenKind.COMMENT, self.text[start.offset:self.pos],
                                 self.span_from(start)))
                continue
            start = self.mark()

            if ch in "'\"":
                self._scan_string(ch)
                continue
            if ch == "`":
                self._scan_template()
                continue
            if ch == "/" and self._regex_allowed():
                self._scan_regex()
                continue
            if ch.isdigit() or (ch == "." and self.peek(1).isdigit()):
                self._scan_number(start)
                continue
            if ch.isalpha() or ch in "_$":
                j = self.pos
                while j < len(self.text) and (self.text[j].isalnum() or self.text[j] in "_$"):
                    j += 1
                word = self.text[self.pos:j]
                self.advance(j - self.pos)
                if word in KEYWORDS and word not in CONTEXTUAL:
                    kind = TokenKind.KEYWORD
                else:
                    kind = TokenKind.IDENT
                self._push(Token(kind, word, self.span_from(start)))
                continue
            if ch == "#":  # private class fields
                j = self.pos + 1
                while j < len(self.text) and (self.text[j].isalnum() or self.text[j] in "_$"):
                    j += 1
                if j > self.pos + 1:
                    word = self.text[self.pos:j]
                    self.advance(j - self.pos)
                    self._push(Token(TokenKind.IDENT, word, self.span_from(start),
                                     meta={"private": True}))
                    continue
            matched = None
            for op in _OPERATORS:
                if self.startswith(op):
                    matched = op
                    break
            if matched:
                self.advance(len(matched))
                kind = TokenKind.PUNCT if matched in _PUNCT else TokenKind.OP
                self._push(Token(kind, matched, self.span_from(start)))
                continue
            if ch in _PUNCT:
                self.advance()
                self._push(Token(TokenKind.PUNCT, ch, self.span_from(start)))
                continue
            self.error("E3204", f"unexpected character {ch!r}", start)
            self.advance()

        self._push(Token(TokenKind.EOF, "", self.span_from(self.mark())))
        return self._tokens

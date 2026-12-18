"""JSON parser: JSON text → generic AST (a single data value)."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ast_nodes as A
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.parser import ParserBase
from polyconvert.core.tokens import Token, TokenKind


class JSONParser(ParserBase):
    def parse_module(self) -> A.Module:
        self.skip_ws()
        if self.at_eof:
            return A.Module([])
        value = self.parse_value()
        self.skip_ws()
        if not self.at_eof:
            self.d.error("E7101", f"unexpected trailing input "
                                  f"{self._describe(self.current)}", self.current.span)
        # data modules are wrapped so downstream stages see a statement list;
        # the JSON generator unwraps it back to bare JSON
        stmt: A.Stmt = A.VarDecl(A.Name("data", span=value.span), value,
                                 kind="const", span=value.span)
        return A.Module([stmt])

    def skip_ws(self) -> None:
        while self.current.kind in (TokenKind.NEWLINE, TokenKind.COMMENT):
            self.next()

    def parse_value(self) -> A.Expr:
        self.skip_ws()
        tok = self.current
        if tok.kind is TokenKind.PUNCT and tok.value == "{":
            return self._object()
        if tok.kind is TokenKind.PUNCT and tok.value == "[":
            return self._array()
        if tok.kind is TokenKind.STRING:
            self.next()
            return A.Str([tok.value], span=tok.span)
        if tok.kind is TokenKind.NUMBER:
            self.next()
            text = tok.value
            if any(c in text for c in ".eE"):
                return A.Const(float(text), "float", span=tok.span)
            return A.Const(int(text), "int", span=tok.span)
        if tok.kind is TokenKind.KEYWORD:
            if tok.value == "true":
                self.next()
                return A.Const(True, "bool", span=tok.span)
            if tok.value == "false":
                self.next()
                return A.Const(False, "bool", span=tok.span)
            if tok.value == "null":
                self.next()
                return A.Const(None, "none", span=tok.span)
        self.fail(f"expected JSON value, found {self._describe(tok)}")

    def _object(self) -> A.Expr:
        tok = self.next()  # {
        keys: List[A.Expr] = []
        values: List[A.Expr] = []
        self.skip_ws()
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            self.skip_ws()
            key_tok = self.expect(TokenKind.STRING)
            keys.append(A.Str([key_tok.value], span=key_tok.span))
            self.skip_ws()
            self.expect(TokenKind.PUNCT, ":")
            values.append(self.parse_value())
            self.skip_ws()
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        self.skip_ws()
        self.expect(TokenKind.PUNCT, "}")
        return A.DictLit(keys, values, span=tok.span)

    def _array(self) -> A.Expr:
        tok = self.next()  # [
        items: List[A.Expr] = []
        self.skip_ws()
        while not self.at_eof and not self.check(TokenKind.PUNCT, "]"):
            items.append(self.parse_value())
            self.skip_ws()
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        self.skip_ws()
        self.expect(TokenKind.PUNCT, "]")
        return A.ArrayLit(items, span=tok.span)

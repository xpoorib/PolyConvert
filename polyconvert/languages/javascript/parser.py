"""JavaScript parser — recursive descent producing the generic AST.

Supported subset: var/let/const (incl. destructuring), functions & arrows
(sync/async/generator), classes (extends, static, get/set, fields), if/else,
while, do-while, for (C-style / for-of / for-in), switch (with fallthrough),
try/catch/finally, throw, return, break/continue, imports/exports (subset),
object/array literals, template literals, optional chaining (approximated),
nullish coalescing, regex literals, new-expressions, sequence expressions.
Labeled statements, `with` and `debugger` are parsed and reported
unsupported.  ASI is approximated with newline lookahead.
"""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ast_nodes as A
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.parser import ParserBase, ParseAbort
from polyconvert.core.tokens import Token, TokenKind
from polyconvert.languages.javascript.lexer import JSLexer

AUGOPS = {"+=", "-=", "*=", "/=", "%=", "**=", "&=", "|=", "^=", "<<=", ">>=", ">>>=",
          "&&=", "||=", "??="}
CMPOPS = ("==", "!=", "===", "!==", "<", "<=", ">", ">=")
ASSIGN_OPS = ("=",) + tuple(AUGOPS)
IDENT_LIKE = ("get", "set", "from", "as", "async", "of", "let", "static", "await")


class JSParser(ParserBase):
    # ------------------------------------------------------------------ module
    def parse_module(self) -> A.Module:
        body: List[A.Stmt] = []
        while not self.at_eof:
            self.harvest_comments()
            if self.current.kind is TokenKind.NEWLINE:
                self.next()
                continue
            leading = self.take_comment()
            stmts = self.parse_statement()
            for idx, s in enumerate(stmts):
                if idx == 0 and leading and getattr(s, "comment", None) is None:
                    s.comment = leading
                body.append(s)
        leftover = self.take_comment()
        return A.Module(body=body, file=self.filename, source_lang="javascript",
                        comments=[leftover] if leftover else [])

    # -------------------------------------------------------------- statements
    def parse_statement(self) -> List[A.Stmt]:
        tok = self.current
        # empty statement
        if tok.kind is TokenKind.PUNCT and tok.value == ";":
            self.next()
            return []
        # `let` is contextual: a declaration when followed by a binding
        if tok.value == "let" and tok.kind in (TokenKind.IDENT, TokenKind.KEYWORD) and \
                self.peek(1).kind in (TokenKind.IDENT, TokenKind.PUNCT) and \
                self.peek(1).value in ("[", "{") or (
                    tok.value == "let" and self.peek(1).kind is TokenKind.IDENT and
                    self.peek(1).value not in (":",)):
            if self.peek(1).value != ":":
                return self._parse_var_stmt()
        if tok.kind is TokenKind.KEYWORD:
            v = tok.value
            if v in ("var", "const"):
                return self._parse_var_stmt()
            if v == "function":
                return [self._parse_function(is_async=False)]
            if v == "async" and self.peek(1).kind is TokenKind.KEYWORD \
                    and self.peek(1).value == "function":
                self.next()
                return [self._parse_function(is_async=True)]
            if v == "class":
                return [self._parse_class()]
            if v == "if":
                return [self._parse_if()]
            if v == "while":
                return [self._parse_while()]
            if v == "do":
                return [self._parse_do()]
            if v == "for":
                return [self._parse_for()]
            if v == "switch":
                return [self._parse_switch()]
            if v == "try":
                return [self._parse_try()]
            if v == "throw":
                return [self._parse_throw()]
            if v == "return":
                return [self._parse_return()]
            if v == "break":
                self.next()
                label = None
                if self.current.kind is TokenKind.IDENT and self.current.value not in \
                        ("in", "of") and self._on_same_statement_line():
                    label = self.next().value
                if label:
                    self.d.warning("W3210", f"break label '{label}' converted to plain break",
                                   tok.span)
                self.end_of_statement()
                return [A.Break(span=tok.span)]
            if v == "continue":
                self.next()
                label = None
                if self.current.kind is TokenKind.IDENT and self._on_same_statement_line():
                    label = self.next().value
                if label:
                    self.d.warning("W3211", f"continue label '{label}' converted to plain "
                                            "continue", tok.span)
                self.end_of_statement()
                return [A.Continue(span=tok.span)]
            if v == "import":
                if self.peek(1).kind is TokenKind.PUNCT and self.peek(1).value == "(":
                    return self._expr_stmt_list()
                return [self._parse_import()]
            if v == "export":
                return self._parse_export()
            if v == "debugger":
                self.next()
                self.end_of_statement()
                return [A.UnsupportedStmt("debugger-statement",
                                         "debugger statements are not converted",
                                         span=tok.span)]
            if v == "with":
                self.next()
                self._parse_paren_expr()
                self._parse_block_or_stmt()
                return [A.UnsupportedStmt("with-statement",
                                         "with-statements are not converted",
                                         span=tok.span)]
            if v in ("else", "case", "default"):
                self.fail(f"unexpected '{v}' outside of its block")
        # contextual `async function`
        if tok.value == "async" and tok.kind in (TokenKind.IDENT, TokenKind.KEYWORD) \
                and self.peek(1).kind is TokenKind.KEYWORD \
                and self.peek(1).value == "function":
            self.next()
            return [self._parse_function(is_async=True)]
        # labeled statement: ident ':' stmt
        if tok.kind is TokenKind.IDENT and self.peek(1).value == ":" \
                and self.peek(1).kind in (TokenKind.PUNCT, TokenKind.OP):
            label = self.next().value
            self.next()
            inner = self.parse_statement()
            self.d.warning("W3212", f"label '{label}' dropped from converted output", tok.span)
            return inner
        return self._expr_stmt_list()

    def _on_same_statement_line(self) -> bool:
        return self.current.kind not in (TokenKind.NEWLINE, TokenKind.EOF)

    def _expr_stmt_list(self) -> List[A.Stmt]:
        stmt = self._parse_expr_stmt()
        return stmt if isinstance(stmt, list) else [stmt]

    def _parse_expr_stmt(self):
        # object literal at statement start is a block
        if self.check(TokenKind.PUNCT, "{"):
            return self._parse_block()
        expr = self.parse_conditional()
        # assignment statement (incl. destructuring patterns)
        if self.current.kind is TokenKind.OP and self.current.value in ASSIGN_OPS:
            op = self.next().value
            value = self.parse_expression()
            self.end_of_statement()
            if op == "=":
                targets = expr if isinstance(expr, A.TupleExpr) else [expr]
                return A.Assign(targets, value, span=expr.span)
            return A.Assign([expr], value, op=op, span=expr.span)
        self.end_of_statement()
        return A.ExprStmt(expr, span=expr.span)

    def _parse_block(self) -> List[A.Stmt]:
        self.expect(TokenKind.PUNCT, "{")
        stmts: List[A.Stmt] = []
        while True:
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            if self.check(TokenKind.COMMENT):
                self.harvest_comments()
                continue
            if self.check(TokenKind.PUNCT, "}"):
                self.next()
                break
            if self.at_eof:
                self.fail("expected '}' before end of file")
            leading = self.take_comment()
            parsed = self.parse_statement()
            for idx, s in enumerate(parsed):
                if idx == 0 and leading and getattr(s, "comment", None) is None:
                    s.comment = leading
                stmts.append(s)
        return stmts

    def _parse_block_or_stmt(self) -> List[A.Stmt]:
        if self.check(TokenKind.PUNCT, "{"):
            return self._parse_block()
        return self.parse_statement()

    def _parse_if(self) -> A.If:
        tok = self.next()
        test = self._parse_paren_expr()
        is_block = self.check(TokenKind.PUNCT, "{")
        body = self._parse_block_or_stmt()
        orelse: List[A.Stmt] = []
        if self._accept_keyword("else"):
            if self.check(TokenKind.KEYWORD, "if"):
                orelse = [self._parse_if()]
            else:
                is_orelse_block = self.check(TokenKind.PUNCT, "{")
                orelse = self._parse_block_or_stmt()
                if is_orelse_block:
                    self.end_of_statement()
        elif is_block:
            self.end_of_statement()
        return A.If(test, body, orelse, span=tok.span)

    def _parse_paren_expr(self) -> A.Expr:
        self.expect(TokenKind.PUNCT, "(")
        expr = self.parse_expression()
        self.expect(TokenKind.PUNCT, ")")
        self._last_test = expr
        return expr

    def _parse_while(self) -> A.While:
        tok = self.next()
        test = self._parse_paren_expr()
        is_block = self.check(TokenKind.PUNCT, "{")
        body = self._parse_block_or_stmt()
        if is_block:
            self.end_of_statement()
        return A.While(test, body, span=tok.span)

    def _parse_do(self) -> A.DoWhile:
        tok = self.next()
        body = self._parse_block_or_stmt()
        if not self._accept_keyword("while"):
            self.fail("expected 'while' after do-block")
        test = self._parse_paren_expr()
        self.end_of_statement()
        return A.DoWhile(body, test, span=tok.span)

    def _parse_for(self) -> A.Stmt:
        tok = self.next()
        self.expect(TokenKind.PUNCT, "(")
        while self.current.kind is TokenKind.NEWLINE:
            self.next()

        init: Optional[A.Stmt] = None
        target: Optional[A.Expr] = None
        decl_kind: Optional[str] = None

        if self.current.value in ("var", "let", "const") and self.current.kind in (
                TokenKind.KEYWORD, TokenKind.IDENT):
            decl_kind = self.next().value
            first_target, first_value = self._parse_declarator()
            target = first_target
            if first_value is not None:
                init = A.VarDecl(first_target, first_value, kind=decl_kind, span=tok.span)
        else:
            expr = self.parse_expression()
            target = expr

        if self.current.value in ("of", "in") and self.current.kind in (
                TokenKind.KEYWORD, TokenKind.IDENT):
            self.next()
            iter_ = self.parse_expression()
            self.expect(TokenKind.PUNCT, ")")
            body = self._parse_block_or_stmt()
            self.end_of_statement()
            return A.For(target or A.Name("_"), iter_, body, span=tok.span)

        # C-style for
        if decl_kind is not None and init is None:
            init = A.VarDecl(target or A.Name("_"), None, kind=decl_kind, span=tok.span)
        elif init is None and target is not None:
            init = A.ExprStmt(target, span=tok.span)
        # additional declarators in for-init: parse & report
        while self.accept(TokenKind.PUNCT, ","):
            t2, v2 = self._parse_declarator()
            self.d.unsupported("U3201", "additional declarators in a C-style for-init are "
                                       "not representable; only the first is kept",
                               tok.span, construct="for-multiple-declarators")
        self.expect(TokenKind.PUNCT, ";")
        test = None if self.check(TokenKind.PUNCT, ";") else self.parse_expression()
        self.expect(TokenKind.PUNCT, ";")
        update = None if self.check(TokenKind.PUNCT, ")") else self.parse_expression()
        self.expect(TokenKind.PUNCT, ")")
        is_block = self.check(TokenKind.PUNCT, "{")
        body = self._parse_block_or_stmt()
        if is_block:
            self.end_of_statement()
        return A.ForC(init, test, update, body, span=tok.span)

    def _parse_switch(self) -> A.Switch:
        tok = self.next()
        subject = self._parse_paren_expr()
        self.expect(TokenKind.PUNCT, "{")
        cases: List[A.SwitchCase] = []
        while True:
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            if self.check(TokenKind.COMMENT):
                self.harvest_comments()
                continue
            if self.check(TokenKind.PUNCT, "}"):
                self.next()
                break
            if self.at_eof:
                self.fail("expected '}' to close switch")
            if self._accept_keyword("case"):
                test = self.parse_expression()
                self.expect_value(":")
                body = self._parse_case_body()
                cases.append(A.SwitchCase(test, body, span=tok.span))
                continue
            if self._accept_keyword("default"):
                self.expect_value(":")
                body = self._parse_case_body()
                cases.append(A.SwitchCase(None, body, span=tok.span))
                continue
            self.fail("expected 'case' or 'default' in switch")
        return A.Switch(subject, cases, span=tok.span)

    def _parse_case_body(self) -> List[A.Stmt]:
        body: List[A.Stmt] = []
        while True:
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            if self.check(TokenKind.COMMENT):
                self.harvest_comments()
                continue
            if self.check(TokenKind.PUNCT, "}") or self.at_eof:
                break
            if self.current.kind is TokenKind.KEYWORD and self.current.value in ("case", "default"):
                break
            leading = self.take_comment()
            parsed = self.parse_statement()
            for idx, s in enumerate(parsed):
                if idx == 0 and leading and getattr(s, "comment", None) is None:
                    s.comment = leading
                body.append(s)
        return body

    def _parse_try(self) -> A.Try:
        tok = self.next()
        body = self._parse_block()
        handlers: List[A.ExceptHandler] = []
        finalbody: List[A.Stmt] = []
        if self._accept_keyword("catch"):
            name = None
            type_: Optional[A.Expr] = None
            if self.check(TokenKind.PUNCT, "("):
                self.next()
                if self.current.kind is TokenKind.IDENT:
                    name = self.next().value
                if self.accept(TokenKind.PUNCT, ")"):
                    pass
                else:
                    # catch (e) with a type annotation subset: unsupported
                    self.d.unsupported("U3202", "catch parameter patterns are not converted",
                                       self.current.span, construct="catch-pattern")
                    while not self.check(TokenKind.PUNCT, ")") and not self.at_eof:
                        self.next()
                    self.accept(TokenKind.PUNCT, ")")
            handlers.append(A.ExceptHandler(None, name, self._parse_block(), span=tok.span))
        if self._accept_keyword("finally"):
            finalbody = self._parse_block()
        if not handlers and not finalbody:
            self.fail("try requires catch or finally")
        self.end_of_statement()
        return A.Try(body, handlers, [], finalbody, span=tok.span)

    def _parse_throw(self) -> A.Raise:
        tok = self.next()
        exc = self.parse_expression()
        self.end_of_statement()
        return A.Raise(exc, span=tok.span)

    def _parse_return(self) -> A.Return:
        tok = self.next()
        if self.current.kind in (TokenKind.NEWLINE, TokenKind.EOF) or \
                self.check(TokenKind.PUNCT, "}"):
            self.end_of_statement()
            return A.Return(None, span=tok.span)
        value = self.parse_expression()
        self.end_of_statement()
        return A.Return(value, span=tok.span)

    def _parse_var_stmt(self) -> List[A.Stmt]:
        kind = self.next().value
        out: List[A.Stmt] = []
        while True:
            target, value = self._parse_declarator()
            out.append(A.VarDecl(target, value, kind=kind, span=target.span))
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.end_of_statement()
        return out

    def _parse_declarator(self):
        target = self._parse_binding_target()
        value = None
        if self.check(TokenKind.OP, "="):
            self.next()
            value = self.parse_expression()
        return target, value

    def _parse_binding_target(self) -> A.Expr:
        if self.check(TokenKind.PUNCT, "["):
            self.next()
            elts: List[A.Expr] = []
            while not self.check(TokenKind.PUNCT, "]"):
                if self.check(TokenKind.PUNCT, ","):
                    self.next()
                    elts.append(A.Const(None, "undefined", span=self.current.span))
                    continue
                if self.check(TokenKind.OP, "..."):
                    tok = self.next()
                    elts.append(A.Spread(self._parse_binding_target(), span=tok.span))
                else:
                    elts.append(self._parse_binding_target())
                if not self.accept(TokenKind.PUNCT, ","):
                    break
            self.expect(TokenKind.PUNCT, "]")
            return A.ArrayLit(elts, span=self.current.span)
        if self.check(TokenKind.PUNCT, "{"):
            self.next()
            keys: List[A.Expr] = []
            values: List[A.Expr] = []
            while not self.check(TokenKind.PUNCT, "}"):
                if self.check(TokenKind.OP, "..."):
                    tok = self.next()
                    keys.append(A.Spread(self._parse_binding_target(), span=tok.span))
                    values.append(A.Const(None, "none", span=tok.span))
                elif self.check(TokenKind.PUNCT, "["):
                    self.next()
                    k = self.parse_expression()
                    self.expect(TokenKind.PUNCT, "]")
                    self.expect_value("=")
                    keys.append(k)
                    values.append(self.parse_assignment())
                elif self.current.kind is TokenKind.IDENT and self.peek(1).value == ":" \
                        and self.peek(1).kind in (TokenKind.PUNCT, TokenKind.OP):
                    k = self.next().value
                    self.next()  # ':'
                    keys.append(A.Name(k, span=self.current.span))
                    target = self._parse_binding_target()
                    if self.check(TokenKind.OP, "="):
                        self.next()
                        default = self.parse_assignment()
                        values.append(A.AssignExpr(target, default, span=target.span))
                    else:
                        values.append(target)
                elif self.current.kind is TokenKind.IDENT and self.peek(1).kind is TokenKind.OP \
                        and self.peek(1).value == "=":
                    k = self.next().value
                    self.next()
                    keys.append(A.Name(k, span=self.current.span))
                    values.append(self.parse_assignment())
                else:
                    k = self.next()
                    keys.append(A.Name(k.value, span=k.span))
                    values.append(A.Name(k.value, span=k.span))
                if not self.accept(TokenKind.PUNCT, ","):
                    break
            self.expect(TokenKind.PUNCT, "}")
            return A.DictLit(keys, values, span=self.current.span)
        if self.current.kind in (TokenKind.IDENT,) or \
                (self.current.kind is TokenKind.KEYWORD and self.current.value in IDENT_LIKE):
            tok = self.next()
            return A.Name(tok.value, span=tok.span)
        if self.check(TokenKind.PUNCT, "[") is False and self.current.kind is TokenKind.KEYWORD:
            # e.g. destructuring with defaults is handled above; keywords as names
            tok = self.next()
            return A.Name(tok.value, span=tok.span)
        self.fail(f"expected binding target, found {self._describe(self.current)}")

    def _parse_function(self, is_async: bool) -> A.FuncDef:
        tok = self.next()  # function
        is_gen = bool(self.accept(TokenKind.OP, "*"))
        name = None
        if self.current.kind in (TokenKind.IDENT,) or \
                (self.current.kind is TokenKind.KEYWORD and self.current.value in IDENT_LIKE):
            name = self.next().value
        params = self._parse_params()
        body = self._parse_block()
        return A.FuncDef(name or "", params, body, is_async=is_async,
                         is_generator=is_gen, span=tok.span)

    def _parse_params(self) -> List[A.Param]:
        self.expect(TokenKind.PUNCT, "(")
        params: List[A.Param] = []
        while not self.check(TokenKind.PUNCT, ")"):
            kind = "pos"
            if self.check(TokenKind.OP, "..."):
                self.next()
                kind = "var"
            if self.check(TokenKind.PUNCT, "{") or self.check(TokenKind.PUNCT, "["):
                pattern = self._parse_binding_target()
                self.d.unsupported("U3203", "destructured parameter converted to a placeholder "
                                           "parameter; the original pattern is lost",
                                   pattern.span, construct="destructured-parameter")
                params.append(A.Param("_pattern", kind=kind, span=pattern.span))
            elif self.current.kind is TokenKind.IDENT or (
                    self.current.kind is TokenKind.KEYWORD and self.current.value in IDENT_LIKE):
                tok = self.next()
                default = None
                if self.check(TokenKind.OP, "="):
                    self.next()
                    default = self.parse_assignment()
                params.append(A.Param(tok.value, default=default, kind=kind, span=tok.span))
            else:
                self.fail(f"expected parameter, found {self._describe(self.current)}")
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.expect(TokenKind.PUNCT, ")")
        return params

    def _parse_class(self) -> A.ClassDef:
        tok = self.next()  # class
        name = None
        if self.current.kind is TokenKind.IDENT:
            name = self.next().value
        bases: List[A.Expr] = []
        if self._accept_keyword("extends"):
            bases.append(self.parse_left_hand_side())
        self.expect(TokenKind.PUNCT, "{")
        body: List[A.Stmt] = []
        while True:
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            if self.check(TokenKind.COMMENT):
                self.harvest_comments()
                continue
            if self.check(TokenKind.PUNCT, "}"):
                self.next()
                break
            if self.at_eof:
                self.fail("expected '}' to close class body")
            if self.accept(TokenKind.PUNCT, ";"):
                continue
            leading = self.take_comment()
            member = self._parse_class_member()
            for m in (member if isinstance(member, list) else [member]):
                if leading and getattr(m, "comment", None) is None:
                    m.comment = leading
                    leading = None
                body.append(m)
        return A.ClassDef(name or "", bases, body, span=tok.span)

    def _parse_class_member(self):
        decorators: List[A.Expr] = []
        while self.check(TokenKind.OP, "@"):
            self.next()
            decorators.append(self.parse_left_hand_side())
            self.end_of_statement()
        is_static = False
        is_async = False
        is_gen = False
        prop_kind = ""
        while True:
            if self.current.value == "static" and self.current.kind in (
                    TokenKind.IDENT, TokenKind.KEYWORD) \
                    and not is_static and self._modifier_applies():
                is_static = True
                self.next()
                continue
            if self.current.value == "async" and self.current.kind in (
                    TokenKind.IDENT, TokenKind.KEYWORD) \
                    and not is_async and self._modifier_applies():
                is_async = True
                self.next()
                continue
            break
        if self.check(TokenKind.OP, "*"):
            self.next()
            is_gen = True
        # accessors
        if self.current.kind is TokenKind.IDENT and self.current.value in ("get", "set") \
                and self.peek(1).kind is TokenKind.IDENT:
            prop_kind = self.next().value
        # private field / method
        private = bool((self.current.meta or {}).get("private")) if self.current.kind is TokenKind.IDENT else False
        name_tok = self.current
        if name_tok.kind in (TokenKind.IDENT, TokenKind.NUMBER) or (
                name_tok.kind is TokenKind.KEYWORD and name_tok.value in IDENT_LIKE):
            self.next()
            name = name_tok.value
        elif self.check(TokenKind.PUNCT, "["):
            self.next()
            self.parse_expression()
            self.expect(TokenKind.PUNCT, "]")
            name = "_computed"
            self.d.unsupported("U3204", "computed class member name converted to '_computed'",
                               name_tok.span, construct="computed-member-name")
        else:
            self.fail(f"expected class member, found {self._describe(name_tok)}")

        if private:
            # consume the member, report honestly
            if self.check(TokenKind.PUNCT, "("):
                self._parse_params()
                self._parse_block()
            else:
                if self.check(TokenKind.OP, "="):
                    self.next()
                    self.parse_expression()
                self.accept(TokenKind.PUNCT, ";")
            # lowering emits the U2001 diagnostic for UnsupportedStmt
            return A.UnsupportedStmt("private-class-member", f"{name}",
                                    span=name_tok.span)

        if self.check(TokenKind.PUNCT, "("):
            params = self._parse_params()
            body = self._parse_block()
            self.end_of_statement()
            return A.FuncDef(name, params, body, is_async=is_async, is_static=is_static,
                             is_generator=is_gen, property_kind=prop_kind,
                             decorators=decorators, span=name_tok.span)
        # field
        value = None
        if self.check(TokenKind.OP, "="):
            self.next()
            value = self.parse_expression()
        self.accept(TokenKind.PUNCT, ";")
        self.end_of_statement()
        return A.VarDecl(A.Name(name, span=name_tok.span), value, kind="field",
                         span=name_tok.span)

    def _modifier_applies(self) -> bool:
        """True when 'static'/'async' is a modifier, not the member name.

        ``static = 5`` / ``static;`` / ``async(...)`` declare a member *named*
        static/async; ``static name(...)`` / ``async name = ...`` use it as a
        modifier in front of the real member.
        """
        j = self.i + 1
        while j < len(self.toks) and self.toks[j].kind is TokenKind.NEWLINE:
            j += 1
        if j >= len(self.toks):
            return False
        tok = self.toks[j]
        if tok.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
            return True
        if tok.kind is TokenKind.PUNCT and tok.value == "[":
            return True
        if tok.kind is TokenKind.OP and tok.value == "*":
            return True
        return False

    def _member_is_field(self) -> bool:
        # 'static x' / 'async x' field vs method: lookahead for '(' or '='
        j = self.i + 1
        while j < len(self.toks) and self.toks[j].kind is TokenKind.NEWLINE:
            j += 1
        if j >= len(self.toks):
            return False
        tok = self.toks[j]
        if tok.kind is TokenKind.PUNCT and tok.value == "(":
            return False
        return True

    def _parse_import(self) -> A.Import:
        tok = self.next()  # import
        if self.current.kind in (TokenKind.STRING,):
            spec = self.next().value
            self.end_of_statement()
            return A.Import(spec, [], 0, raw=f"import '{spec}'", span=tok.span)
        names: List[tuple] = []
        default_name = None
        namespace = None
        if self.current.kind is TokenKind.IDENT and self.peek(1).kind is TokenKind.OP \
                and self.peek(1).value == "," :
            default_name = self.next().value
            self.next()
        elif self.current.kind is TokenKind.IDENT and self.peek(1).kind is TokenKind.KEYWORD \
                and self.peek(1).value == "from":
            default_name = self.next().value
        if self.current.kind is TokenKind.IDENT and self.peek(1).kind is TokenKind.KEYWORD \
                and self.peek(1).value == "from":
            default_name = self.next().value
        if self.check(TokenKind.PUNCT, "{"):
            self.next()
            while not self.check(TokenKind.PUNCT, "}"):
                orig = self.expect_any_ident().value
                alias = None
                if self._accept_keyword("as"):
                    alias = self.expect_any_ident().value
                names.append((orig, alias))
                if not self.accept(TokenKind.PUNCT, ","):
                    break
            self.expect(TokenKind.PUNCT, "}")
            if self.check(TokenKind.OP, ","):
                self.next()
        if self.check(TokenKind.OP, "*"):
            self.next()
            if self._accept_keyword("as"):
                namespace = self.expect_any_ident().value
        if default_name:
            names.insert(0, ("default", default_name))
        if namespace:
            names.append(("*", namespace))
        if self._accept_keyword("from"):
            spec = self.expect(TokenKind.STRING).value
        else:
            self.fail("expected module specifier in import")
        self.end_of_statement()
        return A.Import(spec, names, 0, raw=f"import ... from '{spec}'", span=tok.span)

    def _parse_export(self) -> List[A.Stmt]:
        tok = self.next()  # export
        if self._accept_keyword("default"):
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "function":
                fn = self._parse_function(is_async=False)
                fn.exported = "default"
                return [fn]
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "async" and \
                    self.peek(1).value == "function":
                self.next()
                fn = self._parse_function(is_async=True)
                fn.exported = "default"
                return [fn]
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "class":
                cls = self._parse_class()
                cls.exported = "default"
                return [cls]
            expr = self.parse_expression()
            self.end_of_statement()
            return [A.VarDecl(A.Name("__default__", span=tok.span), expr, kind="const",
                              exported="default", span=tok.span)]
        if self.check(TokenKind.OP, "*"):
            self.next()
            if self._accept_keyword("from"):
                self.expect(TokenKind.STRING)
            self.end_of_statement()
            return [A.UnsupportedStmt("export-all", "export * from is not converted",
                                     span=tok.span)]
        if self.check(TokenKind.PUNCT, "{"):
            self.next()
            exported = []
            while not self.check(TokenKind.PUNCT, "}"):
                exported.append(self.expect_any_ident().value)
                if self._accept_keyword("as"):
                    self.expect_any_ident()
                if not self.accept(TokenKind.PUNCT, ","):
                    break
            self.expect(TokenKind.PUNCT, "}")
            if self._accept_keyword("from"):
                self.expect(TokenKind.STRING)
            self.end_of_statement()
            return [A.UnsupportedStmt(
                "export-list", "export { " + ", ".join(exported) + " } list is not converted",
                span=tok.span)]
        # export declaration
        stmts = self.parse_statement()
        for s in stmts:
            if isinstance(s, (A.FuncDef, A.ClassDef, A.VarDecl)):
                s.exported = "named"
        return stmts

    def expect_any_ident(self) -> Token:
        if self.current.kind is TokenKind.IDENT or (
                self.current.kind is TokenKind.KEYWORD and self.current.value in IDENT_LIKE):
            return self.next()
        self.fail(f"expected identifier, found {self._describe(self.current)}")

    def _accept_keyword(self, value: str) -> bool:
        if self.current.kind is TokenKind.KEYWORD and self.current.value == value:
            self.next()
            return True
        # contextual keywords lexed as IDENT
        if self.current.kind is TokenKind.IDENT and self.current.value == value:
            self.next()
            return True
        return False

    # ------------------------------------------------------------- expressions
    def parse_expression(self) -> A.Expr:
        """Full expression including assignment and arrow functions."""
        return self.parse_assignment()

    def parse_assignment(self) -> A.Expr:
        left = self.parse_conditional()
        if self.current.kind is TokenKind.OP and self.current.value in ASSIGN_OPS:
            op = self.next().value
            right = self.parse_assignment()
            if op == "=":
                return A.AssignExpr(left, right, span=left.span)
            return A.AssignExpr(left, right, op=op, span=left.span)
        return left

    def parse_conditional(self) -> A.Expr:
        # arrow functions bind looser than ternary
        test = self.parse_nullish()
        if self._arrow_ahead():
            return self._finish_arrow(test)
        if self.check(TokenKind.OP, "?"):
            self.next()
            body = self.parse_assignment()
            self.expect_value(":")
            orelse = self.parse_assignment()
            return A.IfExpr(test, body, orelse, span=test.span)
        return test

    def _arrow_ahead(self) -> bool:
        if not self.check(TokenKind.OP, "=>"):
            return False
        return True

    def _finish_arrow(self, left: A.Expr) -> A.Expr:
        self.expect(TokenKind.OP, "=>")
        is_async = False
        params: List[A.Param] = []
        if isinstance(left, A.Name):
            if left.id == "async":
                is_async = True
            else:
                params = [A.Param(left.id, span=left.span)]
        elif isinstance(left, A.TupleExpr):
            for elt in left.elts:
                if isinstance(elt, A.Name):
                    params.append(A.Param(elt.id, span=elt.span))
                elif isinstance(elt, A.Spread):
                    params.append(A.Param(elt.value.id if isinstance(elt.value, A.Name) else "_rest",
                                         kind="var", span=elt.span))
                else:
                    self.d.unsupported("U3206", "complex arrow parameter converted to placeholder",
                                       left.span, construct="arrow-parameter")
                    params.append(A.Param("_pattern", span=left.span))
        elif isinstance(left, A.Call) and isinstance(left.func, A.Name) and left.func.id == "async":
            is_async = True
            for a in left.args:
                if isinstance(a, A.Name):
                    params.append(A.Param(a.id, span=a.span))
                else:
                    params.append(A.Param("_pattern", span=left.span))
        else:
            self.d.unsupported("U3206", "complex arrow parameter converted to placeholder",
                               left.span, construct="arrow-parameter")
            params.append(A.Param("_pattern", span=left.span))
        if self.check(TokenKind.PUNCT, "{"):
            body_stmts = self._parse_block()
            return A.FuncExpr(params, body_stmts, is_async=is_async, span=left.span)
        value = self.parse_assignment()
        return A.FuncExpr(params, [A.Return(value, span=value.span)], is_async=is_async,
                         span=left.span)

    def parse_nullish(self) -> A.Expr:
        left = self.parse_or()
        while self.check(TokenKind.OP, "??"):
            tok = self.next()
            right = self.parse_or()
            left = A.BinOp("??", left, right, span=tok.span)
        return left

    def parse_or(self) -> A.Expr:
        left = self.parse_and()
        while self.check(TokenKind.OP, "||"):
            tok = self.next()
            left = A.BinOp("or", left, self.parse_and(), span=tok.span)
        return left

    def parse_and(self) -> A.Expr:
        left = self.parse_bitor()
        while self.check(TokenKind.OP, "&&"):
            tok = self.next()
            left = A.BinOp("and", left, self.parse_bitor(), span=tok.span)
        return left

    def parse_bitor(self) -> A.Expr:
        left = self.parse_bitxor()
        while True:
            self.nl_before(lambda t: self.is_op(t, "|"))
            if self.check(TokenKind.OP, "|"):
                tok = self.next()
                left = A.BinOp("|", left, self.parse_bitxor(), span=tok.span)
            else:
                return left

    def parse_bitxor(self) -> A.Expr:
        left = self.parse_bitand()
        while True:
            self.nl_before(lambda t: self.is_op(t, "^"))
            if self.check(TokenKind.OP, "^"):
                tok = self.next()
                left = A.BinOp("^", left, self.parse_bitand(), span=tok.span)
            else:
                return left

    def parse_bitand(self) -> A.Expr:
        left = self.parse_equality()
        while True:
            self.nl_before(lambda t: self.is_op(t, "&"))
            if self.check(TokenKind.OP, "&"):
                tok = self.next()
                left = A.BinOp("&", left, self.parse_equality(), span=tok.span)
            else:
                return left

    def parse_equality(self) -> A.Expr:
        left = self.parse_relational()
        while True:
            self.nl_before(lambda t: self.is_op(t, *CMPOPS))
            if self.current.kind is TokenKind.OP and self.current.value in CMPOPS:
                tok = self.next()
                left = A.BinOp(tok.value, left, self.parse_relational(), span=tok.span)
            else:
                return left

    def parse_relational(self) -> A.Expr:
        left = self.parse_shift()
        while True:
            self.nl_before(lambda t: self.is_op(t, "<", ">", "<=", ">=") or
                           (t.kind is TokenKind.KEYWORD and t.value in ("instanceof", "in")))
            if self.current.kind is TokenKind.OP and self.current.value in ("<", ">", "<=", ">="):
                tok = self.next()
                left = A.BinOp(tok.value, left, self.parse_shift(), span=tok.span)
            elif self.current.kind is TokenKind.KEYWORD and self.current.value in ("instanceof", "in"):
                tok = self.next()
                op = "in" if tok.value == "in" else "instanceof"
                left = A.BinOp(op, left, self.parse_shift(), span=tok.span)
            else:
                return left

    def parse_shift(self) -> A.Expr:
        left = self.parse_additive()
        while True:
            self.nl_before(lambda t: self.is_op(t, "<<", ">>", ">>>"))
            if self.current.kind is TokenKind.OP and self.current.value in ("<<", ">>", ">>>"):
                tok = self.next()
                left = A.BinOp(tok.value, left, self.parse_additive(), span=tok.span)
            else:
                return left

    def parse_additive(self) -> A.Expr:
        left = self.parse_multiplicative()
        while True:
            self.nl_before(lambda t: self.is_op(t, "+", "-"))
            if self.current.kind is TokenKind.OP and self.current.value in ("+", "-"):
                tok = self.next()
                left = A.BinOp(tok.value, left, self.parse_multiplicative(), span=tok.span)
            else:
                return left

    def parse_multiplicative(self) -> A.Expr:
        left = self.parse_exponent()
        while True:
            self.nl_before(lambda t: self.is_op(t, "*", "/", "%"))
            if self.current.kind is TokenKind.OP and self.current.value in ("*", "/", "%"):
                tok = self.next()
                left = A.BinOp(tok.value, left, self.parse_exponent(), span=tok.span)
            else:
                return left

    def parse_exponent(self) -> A.Expr:
        left = self.parse_unary()
        if self.check(TokenKind.OP, "**"):
            tok = self.next()
            return A.BinOp("**", left, self.parse_exponent(), span=tok.span)
        return left

    def parse_unary(self) -> A.Expr:
        if self.current.kind is TokenKind.OP and self.current.value in ("+", "-", "~", "!", "++", "--"):
            tok = self.next()
            if tok.value in ("++", "--"):
                operand = self.parse_unary()
                aug = "+=" if tok.value == "++" else "-="
                self.d.warning("W3213", f"'{tok.value}' as an expression approximated as "
                                        f"'{aug} 1' (result value differs)", tok.span)
                return A.AssignExpr(operand, A.Const(1, "num", span=tok.span), op=aug,
                                    span=tok.span)
            return A.UnaryOp(tok.value, self.parse_unary(), span=tok.span)
        if self.current.kind is TokenKind.KEYWORD and self.current.value in ("typeof", "void", "delete"):
            tok = self.next()
            return A.UnaryOp(tok.value, self.parse_unary(), span=tok.span)
        if self._accept_keyword("await"):
            tok = self.current
            return A.AwaitExpr(self.parse_unary(), span=tok.span)
        if self.check(TokenKind.KEYWORD, "new"):
            tok = self.next()
            if self.check(TokenKind.KEYWORD, "new"):  # new new X()
                callee = self.parse_unary()
                return A.NewExpr(callee, [], span=tok.span)
            callee = self.parse_left_hand_side_no_call()
            args: List[A.Expr] = []
            if self.check(TokenKind.PUNCT, "("):
                args = self._parse_arg_list()
            node: A.Expr = A.NewExpr(callee, args, span=tok.span)
            # member access after new: new A().b
            return self._parse_postfix_tail(node)
        return self.parse_postfix()

    def parse_left_hand_side(self) -> A.Expr:
        node = self.parse_primary()
        return self._parse_postfix_tail(node)

    def parse_left_hand_side_no_call(self) -> A.Expr:
        node = self.parse_primary()
        while True:
            if self.check_any("."):
                self.next()
                if self.check(TokenKind.OP, "?"):
                    self.next()
                tok = self.expect_any_ident()
                node = A.Attribute(node, tok.value, span=tok.span)
            elif self.check(TokenKind.PUNCT, "["):
                node = self._parse_index(node)
            else:
                return node

    def parse_postfix(self) -> A.Expr:
        node = self.parse_left_hand_side()
        if self.current.kind is TokenKind.OP and self.current.value in ("++", "--"):
            tok = self.next()
            aug = "+=" if tok.value == "++" else "-="
            self.d.warning("W3213", f"'{tok.value}' as an expression approximated as "
                                    f"'{aug} 1' (result value differs)", tok.span)
            return A.AssignExpr(node, A.Const(1, "num", span=tok.span), op=aug, span=tok.span)
        return node

    def _parse_postfix_tail(self, node: A.Expr) -> A.Expr:
        while True:
            self.nl_before(lambda t: self.is_op(t, ".", "?.") or
                           (t.kind is TokenKind.PUNCT and t.value in ("[", "(")))
            if self.check_any(".", "?."):
                if self.check(TokenKind.OP, "?."):
                    self.d.warning("W3214", "optional chaining '?'.' converted to plain "
                                            "member access (null-safety lost)", node.span)
                self.next()
                if self.check(TokenKind.OP, "?"):  # ?. mistaken as '?' '.'
                    self.next()
                tok = self.expect_any_ident()
                node = A.Attribute(node, tok.value, span=tok.span)
            elif self.check(TokenKind.PUNCT, "["):
                node = self._parse_index(node)
            elif self.check(TokenKind.PUNCT, "("):
                args = self._parse_arg_list()
                node = A.Call(node, args, span=node.span)
            elif self.check(TokenKind.OP, "?.") or (
                    self.check(TokenKind.OP, "?") and self.peek(1).value == "("):
                # optional call f?.()
                if self.check(TokenKind.OP, "?"):
                    self.next()
                self.next()
                self.d.warning("W3215", "optional call '?.' converted to a plain call",
                               node.span)
                args = self._parse_arg_list()
                node = A.Call(node, args, span=node.span)
            else:
                return node

    def _parse_index(self, value: A.Expr) -> A.Expr:
        self.expect(TokenKind.PUNCT, "[")
        index = self.parse_expression()
        self.expect(TokenKind.PUNCT, "]")
        return A.Index(value, index, span=value.span)

    def _parse_arg_list(self) -> List[A.Expr]:
        self.expect(TokenKind.PUNCT, "(")
        args: List[A.Expr] = []
        while self.current.kind is TokenKind.NEWLINE:
            self.next()
        while not self.check(TokenKind.PUNCT, ")"):
            if self.check(TokenKind.OP, "..."):
                tok = self.next()
                args.append(A.Spread(self.parse_assignment(), span=tok.span))
            else:
                arg = self.parse_assignment()
                if self.check(TokenKind.OP, "=>"):
                    arg = self._finish_arrow(arg)
                args.append(arg)
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            if not self.accept(TokenKind.PUNCT, ","):
                break
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
        self.expect(TokenKind.PUNCT, ")")
        return args

    # -- primary ------------------------------------------------------------
    def parse_primary(self) -> A.Expr:
        tok = self.current
        if tok.kind is TokenKind.NUMBER:
            self.next()
            raw = tok.value.replace("_", "")
            try:
                if raw[:2].lower() in ("0x", "0o", "0b"):
                    return A.Const(int(raw, 0), "num", span=tok.span)
                if raw.endswith("n"):
                    return A.Const(int(raw[:-1]), "num", span=tok.span)
                return A.Const(float(raw) if any(c in raw for c in ".eE") else int(raw),
                               "num", span=tok.span)
            except ValueError:
                return A.UnsupportedExpr("malformed numeric literal", raw, raw, span=tok.span)
        if tok.kind is TokenKind.STRING:
            self.next()
            return A.Str([tok.value], span=tok.span)
        if tok.kind is TokenKind.TEMPLATE:
            self.next()
            return self._template(tok)
        if tok.kind is TokenKind.REGEX:
            self.next()
            return A.RegexLit(tok.value, (tok.meta or {}).get("flags", ""), span=tok.span)
        if tok.kind is TokenKind.IDENT:
            self.next()
            if tok.value == "undefined":
                return A.Const(None, "undefined", span=tok.span)
            return A.Name(tok.value, span=tok.span)
        if tok.kind is TokenKind.KEYWORD:
            if tok.value == "this":
                self.next()
                return A.Name("this", span=tok.span)
            if tok.value == "super":
                self.next()
                return A.Name("super", span=tok.span)
            if tok.value == "true":
                self.next()
                return A.Const(True, "bool", span=tok.span)
            if tok.value == "false":
                self.next()
                return A.Const(False, "bool", span=tok.span)
            if tok.value == "null":
                self.next()
                return A.Const(None, "none", span=tok.span)
            if tok.value == "function":
                return self._parse_function_expr()
            if tok.value == "class":
                cls = self._parse_class()
                return A.UnsupportedExpr("class-expression", cls.name, span=tok.span)
            if tok.value == "new":
                # reached via parse_unary normally; keep a fallback
                self.next()
                callee = self.parse_left_hand_side_no_call()
                args = self._parse_arg_list() if self.check(TokenKind.PUNCT, "(") else []
                return A.NewExpr(callee, args, span=tok.span)
            if tok.value in IDENT_LIKE or tok.value in ("get", "set", "from", "as"):
                self.next()
                return A.Name(tok.value, span=tok.span)
        if tok.kind is TokenKind.PUNCT and tok.value == "(":
            return self._parse_paren_or_arrow()
        if tok.kind is TokenKind.PUNCT and tok.value == "[":
            return self._parse_array()
        if tok.kind is TokenKind.PUNCT and tok.value == "{":
            return self._parse_object()
        self.fail(f"expected expression, found {self._describe(tok)}")

    def _parse_function_expr(self) -> A.Expr:
        tok = self.next()  # function
        is_gen = bool(self.accept(TokenKind.OP, "*"))
        name = None
        if self.current.kind is TokenKind.IDENT:
            name = self.next().value
        params = self._parse_params()
        body = self._parse_block()
        return A.FuncExpr(params, body, name=name, is_generator=is_gen if False else False,
                         span=tok.span)

    def _parse_paren_or_arrow(self) -> A.Expr:
        tok = self.next()  # '('
        if self.check(TokenKind.PUNCT, ")"):
            close = self.next()
            # () => x
            if self.check(TokenKind.OP, "=>"):
                return self._finish_arrow(A.TupleExpr([], span=close.span))
            return A.TupleExpr([], span=close.span)
        first = self.parse_assignment()
        if self.check(TokenKind.PUNCT, ","):
            elts = [first]
            while self.accept(TokenKind.PUNCT, ","):
                if self.check(TokenKind.PUNCT, ")"):
                    break
                elts.append(self.parse_assignment())
            self.expect(TokenKind.PUNCT, ")")
            seq = A.TupleExpr(elts, span=tok.span)
            if self.check(TokenKind.OP, "=>"):
                return self._finish_arrow(seq)
            return seq
        self.expect(TokenKind.PUNCT, ")")
        if self.check(TokenKind.OP, "=>"):
            return self._finish_arrow(first)
        return first

    def _parse_array(self) -> A.Expr:
        tok = self.next()  # '['
        elts: List[A.Expr] = []
        while not self.check(TokenKind.PUNCT, "]"):
            if self.current.kind is TokenKind.NEWLINE:
                self.next()
                continue
            if self.check(TokenKind.PUNCT, ","):
                elts.append(A.Const(None, "undefined", span=self.current.span))
                self.next()
                continue
            if self.check(TokenKind.OP, "..."):
                st = self.next()
                elts.append(A.Spread(self.parse_assignment(), span=st.span))
            else:
                elts.append(self.parse_assignment())
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            if not self.accept(TokenKind.PUNCT, ","):
                break
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
        self.expect(TokenKind.PUNCT, "]")
        return A.ArrayLit(elts, span=tok.span)

    def _parse_object(self) -> A.Expr:
        tok = self.next()  # '{'
        keys: List[A.Expr] = []
        values: List[A.Expr] = []
        while not self.check(TokenKind.PUNCT, "}"):
            if self.current.kind is TokenKind.NEWLINE:
                self.next()
                continue
            if self.check(TokenKind.COMMENT):
                self.harvest_comments()
                continue
            self._parse_object_member(keys, values)
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
            if not self.accept(TokenKind.PUNCT, ","):
                break
            while self.current.kind is TokenKind.NEWLINE:
                self.next()
        self.expect(TokenKind.PUNCT, "}")
        return A.DictLit(keys, values, span=tok.span)

    def _parse_object_member(self, keys: List[A.Expr], values: List[A.Expr]) -> None:
        if self.check(TokenKind.OP, "..."):
            tok = self.next()
            keys.append(A.Spread(self.parse_assignment(), span=tok.span))
            values.append(A.Const(None, "none", span=tok.span))
            return
        # get/set accessors
        if self.current.kind is TokenKind.IDENT and self.current.value in ("get", "set") \
                and self.peek(1).kind in (TokenKind.IDENT, TokenKind.PUNCT) and \
                self.peek(1).value not in (":",):
            acc = self.next().value
            if self.current.kind is TokenKind.IDENT:
                name = self.next().value
                params = self._parse_params()
                body = self._parse_block()
                self.d.unsupported("U3208", f"object {acc} accessor converted to a plain "
                                           "method-like function value",
                                   span=name and None, construct="object-accessor")
                keys.append(A.Name(name, span=self.current.span))
                values.append(A.FuncExpr(params, body, name=name, span=self.current.span))
                return
        # computed key
        if self.check(TokenKind.PUNCT, "["):
            self.next()
            key = self.parse_assignment()
            self.expect(TokenKind.PUNCT, "]")
            self.expect_value(":")
            val = self._parse_object_value()
            keys.append(key)
            values.append(val)
            return
        # regular / shorthand / method
        if self.current.kind in (TokenKind.IDENT, TokenKind.STRING, TokenKind.NUMBER) or \
                (self.current.kind is TokenKind.KEYWORD and self.current.value in IDENT_LIKE):
            tok = self.next()
            if self.check(TokenKind.PUNCT, "("):
                params = self._parse_params()
                body = self._parse_block()
                keys.append(A.Name(tok.value, span=tok.span))
                values.append(A.FuncExpr(params, body, name=tok.value, span=tok.span))
                return
            if self.check(TokenKind.OP, ":"):
                self.next()
                keys.append(self._key_expr(tok))
                values.append(self._parse_object_value())
                return
            # shorthand
            keys.append(self._key_expr(tok))
            if tok.kind is TokenKind.STRING:
                values.append(A.Str([tok.value], span=tok.span))
            else:
                values.append(A.Name(tok.value, span=tok.span))
            return
        if self.check(TokenKind.PUNCT, "{") or self.check(TokenKind.PUNCT, "["):
            key = self._parse_binding_target()
            self.expect_value(":")
            keys.append(key)
            values.append(self._parse_object_value())
            return
        self.fail(f"expected object member, found {self._describe(self.current)}")

    @staticmethod
    def _key_expr(tok: Token) -> A.Expr:
        if tok.kind is TokenKind.STRING:
            return A.Str([tok.value], span=tok.span)
        if tok.kind is TokenKind.NUMBER:
            return A.Const(float(tok.value) if "." in tok.value else int(tok.value), "num",
                           span=tok.span)
        return A.Name(tok.value, span=tok.span)

    def _parse_object_value(self) -> A.Expr:
        val = self.parse_assignment()
        if self.check(TokenKind.OP, "=>"):
            val = self._finish_arrow(val)
        return val

    def _parse_function_expr(self):  # noqa: F811 - single implementation
        tok = self.next()  # function
        self.accept(TokenKind.OP, "*")
        if self.current.kind is TokenKind.IDENT:
            self.next()
        params = self._parse_params()
        body = self._parse_block()
        return A.FuncExpr(params, body, span=tok.span)

    def _template(self, tok: Token) -> A.Str:
        parts: List[object] = []
        field_specs = (tok.meta or {}).get("specs", {}) or {}
        raw_parts = tok.parts if tok.parts else [tok.value]
        for idx, part in enumerate(raw_parts):
            if idx not in field_specs:
                parts.append(part)
                continue
            code = str(part).strip()
            if not code:
                parts.append("")
                continue
            parts.append(self._parse_embedded(code, tok))
        return A.Str(parts, span=tok.span)

    def _parse_embedded(self, code: str, outer: Token) -> A.Expr:
        try:
            toks = JSLexer(code, self.filename, self.d).run()
            sub = JSParser(toks, self.filename, self.d)
            expr = sub.parse_expression()
            sub.skip_newlines()
            if not sub.at_eof:
                sub.fail("unexpected input in template field", sub.current.span)
            return expr
        except ParseAbort:
            self.d.error("E3206", f"cannot parse template field: {code}", outer.span)
            return A.Name("__invalid_template__", span=outer.span)

"""Python parser — recursive descent producing the generic AST.

Supported subset (documented in SUPPORTED_LANGUAGES.md): modules, imports,
functions (incl. decorators, annotations, defaults, *args/**kwargs), classes,
assignments/augmented/annotated/chained, if/elif/else, while, for (+else),
C-level constructs desugared at IR time, try/except/finally, raise, assert,
del, global/nonlocal, pass, break/continue, with/match (parsed, reported as
unsupported), lambdas, comprehensions, f-strings, slices, ternaries, walrus,
generator expressions, yield, await.
"""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ast_nodes as A
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.parser import ParserBase, ParseAbort
from polyconvert.core.tokens import Token, TokenKind
from polyconvert.languages.python.lexer import PythonLexer

AUGOPS = {
    "+=", "-=", "*=", "/=", "//=", "%=", "**=", "&=", "|=", "^=", "<<=", ">>=", "@=",
}
CMPOPS = {"==", "!=", "<", "<=", ">", ">=", "in", "not in", "is", "is not"}
SOFT_KEYWORDS = {"match", "case"}


class PythonParser(ParserBase):
    # ------------------------------------------------------------------ module
    def parse_module(self) -> A.Module:
        body: List[A.Stmt] = []
        while not self.at_eof:
            self.harvest_comments()
            if self.current.kind is TokenKind.NEWLINE:
                self.next()
                continue
            if self.current.kind in (TokenKind.DEDENT, TokenKind.INDENT):
                self.next()
                continue
            leading = self.take_comment()
            stmts = self.parse_statement()
            for idx, s in enumerate(stmts):
                if idx == 0 and leading and getattr(s, "comment", None) is None:
                    s.comment = leading
                body.append(s)
        leftover = self.take_comment()
        return A.Module(body=body, file=self.filename, source_lang="python",
                        comments=[leftover] if leftover else [])

    # -------------------------------------------------------------- statements
    def parse_statement(self) -> List[A.Stmt]:
        tok = self.current
        if tok.kind is TokenKind.OP and tok.value == "@":
            return self._after_decorators(self._parse_decorators())
        if tok.kind is TokenKind.KEYWORD:
            v = tok.value
            if v == "def":
                return [self._parse_func_def([], is_async=False)]
            if v == "class":
                return [self._parse_class_def([])]
            if v == "async":
                return self._parse_async()
            if v in ("if", "while", "for", "try", "with", "match"):
                if v == "match" and not self._looks_like_match():
                    return self.parse_small_stmts()
                return [self._parse_compound()]
        return self.parse_small_stmts()

    def _parse_async(self) -> List[A.Stmt]:
        self.next()  # async
        if self.check(TokenKind.KEYWORD, "def"):
            return [self._parse_func_def([], is_async=True)]
        if self.check(TokenKind.KEYWORD, "for"):
            self.next()
            self._consume_for_header()
            self._parse_block()
            return [A.UnsupportedStmt("async-for", "async for loops are not converted",
                                     span=self.toks[self.i - 1].span)]
        if self.check(TokenKind.KEYWORD, "with"):
            self.next()
            self._consume_with_header()
            self._parse_block()
            return [A.UnsupportedStmt("async-with", "async with statements are not converted",
                                     span=self.toks[self.i - 1].span)]
        self.fail("expected 'def', 'for' or 'with' after 'async'")

    def _after_decorators(self, decorators: List[A.Expr]) -> List[A.Stmt]:
        if self.check(TokenKind.KEYWORD, "def"):
            return [self._parse_func_def(decorators, is_async=False)]
        if self.check(TokenKind.KEYWORD, "async"):
            self.next()
            if self.check(TokenKind.KEYWORD, "def"):
                return [self._parse_func_def(decorators, is_async=True)]
            self.fail("expected 'def' after 'async'")
        if self.check(TokenKind.KEYWORD, "class"):
            return [self._parse_class_def(decorators)]
        self.fail("expected 'def' or 'class' after decorator")

    def _parse_decorators(self) -> List[A.Expr]:
        decs: List[A.Expr] = []
        while self.check(TokenKind.OP, "@"):
            self.next()
            expr = self._parse_dotted_name()
            if self.check(TokenKind.PUNCT, "("):
                expr = self._parse_call_args_after(expr)
            decs.append(expr)
            self.end_of_statement()
            self.harvest_comments()
        return decs

    def _parse_dotted_name(self) -> A.Expr:
        tok = self.expect_any_name()
        node: A.Expr = A.Name(tok.value, span=tok.span)
        while self.check_any("."):
            self.next()
            nxt = self.expect_any_name()
            node = A.Attribute(node, nxt.value, span=nxt.span)
        return node

    def expect_any_name(self) -> Token:
        if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD) and \
                self.current.value not in ("in", "is", "not", "and", "or", "if", "else"):
            return self.next()
        self.fail(f"expected identifier, found {self._describe(self.current)}")

    def _parse_compound(self) -> A.Stmt:
        v = self.current.value
        if v == "if":
            return self._parse_if()
        if v == "while":
            return self._parse_while()
        if v == "for":
            self.next()
            return self._parse_for_body()
        if v == "try":
            return self._parse_try()
        if v == "with":
            self.next()
            return self._parse_with()
        if v == "match":
            return self._parse_match()
        self.fail(f"unexpected compound statement {v!r}")

    def _parse_if(self) -> A.If:
        self.next()  # if/elif
        test = self.parse_expr()
        self.expect_value(":")
        body = self._parse_block()
        orelse: List[A.Stmt] = []
        if self.check(TokenKind.KEYWORD, "elif"):
            orelse = [self._parse_if()]
        elif self.check(TokenKind.KEYWORD, "else"):
            self.next()
            self.expect_value(":")
            orelse = self._parse_block()
        return A.If(test, body, orelse, span=test.span)

    def _parse_while(self) -> A.While:
        self.next()
        test = self.parse_expr()
        self.expect_value(":")
        body = self._parse_block()
        orelse: List[A.Stmt] = []
        if self.check(TokenKind.KEYWORD, "else"):
            self.next()
            self.expect_value(":")
            orelse = self._parse_block()
        return A.While(test, body, orelse=orelse, span=test.span)

    def _parse_for_body(self) -> A.Stmt:
        target = self.parse_target_list()
        self.expect_value("in")
        iter_ = self.parse_expr()
        self.expect_value(":")
        body = self._parse_block()
        orelse: List[A.Stmt] = []
        if self.check(TokenKind.KEYWORD, "else"):
            self.next()
            self.expect_value(":")
            orelse = self._parse_block()
        return A.For(target, iter_, body, orelse=orelse, span=iter_.span)

    def _consume_for_header(self) -> None:
        self.parse_target_list()
        self.expect_value("in")
        self.parse_expr()
        self.expect_value(":")

    def _consume_with_header(self) -> None:
        while True:
            self.parse_expr()
            if self.check(TokenKind.KEYWORD, "as"):
                self.next()
                self.parse_target_list()
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.expect_value(":")

    def _parse_with(self) -> A.Stmt:
        self._consume_with_header()
        self._parse_block()
        return A.UnsupportedStmt("with-statement",
                                "context managers (with) are not representable in PolyIR",
                                span=self.current.span)

    def _parse_try(self) -> A.Try:
        self.next()
        self.expect_value(":")
        body = self._parse_block()
        handlers: List[A.ExceptHandler] = []
        orelse: List[A.Stmt] = []
        finalbody: List[A.Stmt] = []
        while self.check(TokenKind.KEYWORD, "except"):
            self.next()
            type_: Optional[A.Expr] = None
            name: Optional[str] = None
            if not self.check(TokenKind.PUNCT, ":"):
                type_ = self.parse_expr()
                if self.check(TokenKind.KEYWORD, "as"):
                    self.next()
                    tok = self.expect_any_name()
                    name = tok.value
            self.expect_value(":")
            hbody = self._parse_block()
            handlers.append(A.ExceptHandler(type_, name, hbody, span=type_.span if type_ else None))
        if self.check(TokenKind.KEYWORD, "else"):
            self.next()
            self.expect_value(":")
            orelse = self._parse_block()
        if self.check(TokenKind.KEYWORD, "finally"):
            self.next()
            self.expect_value(":")
            finalbody = self._parse_block()
        if not handlers and not finalbody:
            self.fail("try statement requires except or finally")
        return A.Try(body, handlers, orelse, finalbody, span=body[0].span if body else None)

    def _parse_match(self) -> A.Stmt:
        self.next()  # match
        self.parse_expr()
        self.expect_value(":")
        if not self.check(TokenKind.INDENT):
            self.fail("expected indented match block")
        self.next()
        clauses = 0
        while not self.check(TokenKind.DEDENT) and not self.at_eof:
            self.harvest_comments()
            if self.current.kind is TokenKind.NEWLINE:
                self.next()
                continue
            if not self.check(TokenKind.KEYWORD, "case"):
                self.fail("expected 'case' clause in match statement")
            self.next()
            self.parse_expr()
            if self.check(TokenKind.KEYWORD, "if"):
                self.next()
                self.parse_expr()
            self.expect_value(":")
            self._parse_block()
            clauses += 1
        if self.check(TokenKind.DEDENT):
            self.next()
        return A.UnsupportedStmt(
            "match-statement",
            f"pattern matching ({clauses} case clause(s)) is not converted",
            span=self.current.span)

    def _looks_like_match(self) -> bool:
        depth = 0
        j = self.i + 1
        while j < len(self.toks):
            tok = self.toks[j]
            if tok.kind is TokenKind.NEWLINE:
                return False
            if tok.kind is TokenKind.EOF:
                return False
            if tok.value in ("(", "[", "{"):
                depth += 1
            elif tok.value in (")", "]", "}"):
                depth -= 1
            elif tok.value == ":" and depth == 0:
                return True
            elif tok.value in ("=",) and depth == 0 and tok.kind is TokenKind.OP:
                return False
            j += 1
        return False

    # -- block / small statements ------------------------------------------
    def _parse_block(self) -> List[A.Stmt]:
        if self.check(TokenKind.NEWLINE):
            while True:
                while self.current.kind is TokenKind.NEWLINE:
                    self.next()
                if self.current.kind is TokenKind.COMMENT:
                    self.harvest_comments()
                    continue
                break
            if not self.check(TokenKind.INDENT):
                self.fail("expected indented block")
            self.next()
            stmts: List[A.Stmt] = []
            while True:
                while self.current.kind is TokenKind.NEWLINE:
                    self.next()
                if self.check(TokenKind.COMMENT):
                    self.harvest_comments()
                    continue
                if self.check(TokenKind.DEDENT) or self.at_eof:
                    break
                leading = self.take_comment()
                parsed = self.parse_statement()
                for idx, s in enumerate(parsed):
                    if idx == 0 and leading and getattr(s, "comment", None) is None:
                        s.comment = leading
                    stmts.append(s)
            if self.check(TokenKind.DEDENT):
                self.next()
            return stmts
        return self.parse_small_stmts()

    def parse_small_stmts(self) -> List[A.Stmt]:
        stmts: List[A.Stmt] = []
        while True:
            stmts.append(self.parse_small_stmt())
            if self.accept(TokenKind.PUNCT, ";"):
                self.harvest_comments()
                if self.current.kind in (TokenKind.NEWLINE, TokenKind.EOF) or \
                        self.check(TokenKind.PUNCT, "}"):
                    break
                continue
            break
        self.end_of_statement()
        return stmts

    def parse_small_stmt(self) -> A.Stmt:
        tok = self.current
        if tok.kind is TokenKind.KEYWORD:
            v = tok.value
            if v == "return":
                self.next()
                if self.current.kind in (TokenKind.NEWLINE, TokenKind.EOF) or \
                        self.check(TokenKind.PUNCT, ";"):
                    return A.Return(None, span=tok.span)
                return A.Return(self.parse_exprlist(), span=tok.span)
            if v == "raise":
                self.next()
                if self.current.kind in (TokenKind.NEWLINE, TokenKind.EOF) or \
                        self.check(TokenKind.PUNCT, ";"):
                    return A.Raise(None, span=tok.span)
                exc = self.parse_expr()
                cause = None
                if self.check(TokenKind.KEYWORD, "from"):
                    self.next()
                    cause = self.parse_expr()
                return A.Raise(exc, cause, span=tok.span)
            if v == "pass":
                self.next()
                return A.Pass(span=tok.span)
            if v == "break":
                self.next()
                return A.Break(span=tok.span)
            if v == "continue":
                self.next()
                return A.Continue(span=tok.span)
            if v == "del":
                self.next()
                return A.Delete(self.parse_exprlist_multiple(), span=tok.span)
            if v in ("global", "nonlocal"):
                self.next()
                names = [self.expect_any_name().value]
                while self.accept(TokenKind.PUNCT, ","):
                    names.append(self.expect_any_name().value)
                if v == "nonlocal":
                    self.d.warning("W3100", "'nonlocal' converted to 'global'; behaviour may differ",
                                   tok.span)
                return A.Global(names, span=tok.span)
            if v == "import":
                return self._parse_import()
            if v == "from":
                return self._parse_from_import()
            if v == "assert":
                self.next()
                test = self.parse_expr()
                msg = None
                if self.accept(TokenKind.PUNCT, ","):
                    msg = self.parse_expr()
                return A.Assert(test, msg, span=tok.span)
        return self._parse_expr_stmt()

    def _parse_import(self) -> A.Import:
        tok = self.next()  # import
        names: List[tuple] = []
        while True:
            dotted = self._parse_dotted_string()
            alias = None
            if self.check(TokenKind.KEYWORD, "as"):
                self.next()
                alias = self.expect_any_name().value
            names.append((dotted, alias))
            if not self.accept(TokenKind.PUNCT, ","):
                break
        return A.Import(None, names, 0, raw="import " + ", ".join(
            n + (f" as {a}" if a else "") for n, a in names), span=tok.span)

    def _parse_from_import(self) -> A.Import:
        tok = self.next()  # from
        level = 0
        while self.check_any("."):
            self.next()
            level += 1
        module = None
        if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
            module = self._parse_dotted_string()
        self.expect_value("import")
        names: List[tuple] = []
        if self.check(TokenKind.OP, "*"):
            self.next()
            names.append(("*", None))
        else:
            while True:
                name = self.expect_any_name().value
                alias = None
                if self.check(TokenKind.KEYWORD, "as"):
                    self.next()
                    alias = self.expect_any_name().value
                names.append((name, alias))
                if not self.accept(TokenKind.PUNCT, ","):
                    break
        return A.Import(module, names, level,
                        raw=f"from {'.' * level}{module or ''} import "
                            + ", ".join(n + (f" as {a}" if a else "") for n, a in names),
                        span=tok.span)

    def _parse_dotted_string(self) -> str:
        parts = [self.expect_any_name().value]
        while self.check_any("."):
            self.next()
            parts.append(self.expect_any_name().value)
        return ".".join(parts)

    def _parse_expr_stmt(self) -> A.Stmt:
        left = self.parse_expr()
        # augmented assignment
        if self.current.kind is TokenKind.OP and self.current.value in AUGOPS:
            op_tok = self.next()
            value = self.parse_expr()
            return A.Assign([left], value, op=op_tok.value, span=op_tok.span)
        # annotated assignment
        if self.check(TokenKind.PUNCT, ":"):
            self.next()
            ann = self.parse_expr()
            value = None
            if self.accept(TokenKind.OP, "="):
                value = self.parse_expr()
            return A.AnnAssign(left, ann, value, span=left.span)
        # chained assignment
        if self.check(TokenKind.OP, "="):
            targets = [left]
            value = None
            while self.accept(TokenKind.OP, "="):
                val = self.parse_expr()
                if self.check(TokenKind.OP, "="):
                    targets.append(val)
                    continue
                value = val
                break
            return A.Assign(targets, value, span=left.span)
        return A.ExprStmt(left, span=left.span)

    # --------------------------------------------------------------- functions
    def _parse_func_def(self, decorators: List[A.Expr], is_async: bool) -> A.FuncDef:
        tok = self.next()  # def
        name = self.expect_any_name().value
        params = self._parse_params()
        returns = None
        if self.check(TokenKind.OP, "->"):
            self.next()
            returns = self.parse_expr()
        self.expect_value(":")
        body = self._parse_block()
        return A.FuncDef(name, params, body, returns, decorators, is_async=is_async,
                         span=tok.span)

    def _parse_params(self) -> List[A.Param]:
        self.expect(TokenKind.PUNCT, "(")
        params: List[A.Param] = []
        while not self.check(TokenKind.PUNCT, ")"):
            if self.check(TokenKind.PUNCT, "/"):
                self.next()  # positional-only marker: semantics preserved (all pos)
                self.d.warning("W3101", "positional-only parameter marker '/' is dropped; "
                                       "parameters remain positional", self.current.span)
                if self.accept(TokenKind.PUNCT, ","):
                    continue
                break
            kind = "pos"
            spread = False
            if self.check(TokenKind.OP, "**"):
                self.next()
                kind = "kwvar"
            elif self.check(TokenKind.OP, "*"):
                self.next()
                kind = "var"
                if self.check(TokenKind.PUNCT, ","):
                    params.append(A.Param("*", kind=kind, span=self.current.span))
                    self.next()
                    continue
            tok = self.expect_any_name()
            annotation = None
            if self.accept(TokenKind.PUNCT, ":"):
                annotation = self.parse_expr()
            default = None
            if self.accept(TokenKind.OP, "="):
                default = self.parse_expr()
            params.append(A.Param(tok.value, annotation, default, kind=kind, spread=spread,
                                  span=tok.span))
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.expect(TokenKind.PUNCT, ")")
        return params

    def _parse_class_def(self, decorators: List[A.Expr]) -> A.ClassDef:
        tok = self.next()  # class
        name = self.expect_any_name().value
        bases: List[A.Expr] = []
        if self.check(TokenKind.PUNCT, "("):
            self.next()
            while not self.check(TokenKind.PUNCT, ")"):
                if self.current.kind is TokenKind.IDENT and self.peek(1).value == "=":
                    kw = self.next().value
                    self.next()
                    self.parse_expr()
                    self.d.warning("W3102", f"class keyword argument '{kw}' is not converted",
                                   self.current.span)
                else:
                    bases.append(self.parse_expr())
                if not self.accept(TokenKind.PUNCT, ","):
                    break
            self.expect(TokenKind.PUNCT, ")")
        self.expect_value(":")
        body = self._parse_block()
        return A.ClassDef(name, bases, body, decorators, span=tok.span)

    # ------------------------------------------------------------- expressions
    def parse_exprlist(self) -> A.Expr:
        first = self.parse_expr()
        if not self.check(TokenKind.PUNCT, ","):
            return first
        elts = [first]
        while self.accept(TokenKind.PUNCT, ","):
            if self.current.kind in (TokenKind.NEWLINE, TokenKind.EOF) or \
                    self.current.value in (")", "]", "}", ":"):
                break
            elts.append(self._parse_star_element())
        return A.TupleExpr(elts, span=first.span)

    def parse_target_list(self) -> A.Expr:
        """Assignment/loop target list — parsed *below* comparison level so
        ``in`` is not swallowed as an operator (mirrors CPython's exprlist)."""
        first = self._parse_target_elem()
        if not self.check(TokenKind.PUNCT, ","):
            return first
        elts = [first]
        while self.accept(TokenKind.PUNCT, ","):
            if self.current.kind in (TokenKind.NEWLINE, TokenKind.EOF) or \
                    self.current.value in (")", "]", "}", ":"):
                break
            elts.append(self._parse_target_elem())
        return A.TupleExpr(elts, span=first.span)

    def _parse_target_elem(self) -> A.Expr:
        if self.check(TokenKind.OP, "*"):
            tok = self.next()
            return A.Spread(self.parse_bitor(), span=tok.span)
        return self.parse_bitor()

    def parse_exprlist_multiple(self) -> List[A.Expr]:
        """del a, b  /  multiple targets without tuple semantics."""
        out = [self._parse_star_element()]
        while self.accept(TokenKind.PUNCT, ","):
            if self.current.kind in (TokenKind.NEWLINE, TokenKind.EOF) or \
                    self.current.value in (")", "]", "}"):
                break
            out.append(self._parse_star_element())
        return out

    def _parse_star_element(self) -> A.Expr:
        if self.check(TokenKind.OP, "*"):
            tok = self.next()
            return A.Spread(self.parse_expr(), span=tok.span)
        return self.parse_expr()

    def parse_expr(self) -> A.Expr:
        left = self.parse_conditional()
        if self.check(TokenKind.OP, ":="):
            tok = self.next()
            right = self.parse_expr()
            return A.AssignExpr(left, right, span=tok.span)
        return left

    def parse_conditional(self) -> A.Expr:
        if self.check(TokenKind.KEYWORD, "lambda"):
            tok = self.next()
            params = self._parse_lambda_params()
            self.expect_value(":")
            body = self.parse_conditional()
            return A.Lambda(params, body, span=tok.span)
        if self.check(TokenKind.KEYWORD, "yield"):
            tok = self.next()
            from_iter = False
            value = None
            if self.check(TokenKind.KEYWORD, "from"):
                self.next()
                from_iter = True
                value = self.parse_expr()
            elif self.current.kind not in (TokenKind.NEWLINE, TokenKind.EOF) and \
                    self.current.value not in (";", ")", "]", "}", ","):
                value = self.parse_expr()
            return A.YieldExpr(value, from_iter, span=tok.span)
        body = self.parse_or()
        if self.check(TokenKind.KEYWORD, "if"):
            self.next()
            test = self.parse_or()
            self.expect_value("else")
            orelse = self.parse_conditional()
            return A.IfExpr(test, body, orelse, span=body.span)
        return body

    def _parse_lambda_params(self) -> List[A.Param]:
        if not self.check(TokenKind.PUNCT, ":"):
            params: List[A.Param] = []
            while not self.check(TokenKind.PUNCT, ":"):
                if self.check(TokenKind.OP, "*"):
                    self.next()
                    if not self.check(TokenKind.PUNCT, ":"):
                        t = self.expect_any_name()
                        params.append(A.Param(t.value, kind="var", span=t.span))
                elif self.check(TokenKind.OP, "**"):
                    self.next()
                    t = self.expect_any_name()
                    params.append(A.Param(t.value, kind="kwvar", span=t.span))
                else:
                    t = self.expect_any_name()
                    default = None
                    if self.accept(TokenKind.OP, "="):
                        default = self.parse_expr()
                    params.append(A.Param(t.value, default=default, span=t.span))
                if not self.accept(TokenKind.PUNCT, ","):
                    break
            return params
        return []

    def parse_or(self) -> A.Expr:
        left = self.parse_and()
        while self.check(TokenKind.KEYWORD, "or"):
            tok = self.next()
            right = self.parse_and()
            left = A.BinOp("or", left, right, span=tok.span)
        return left

    def parse_and(self) -> A.Expr:
        left = self.parse_not()
        while self.check(TokenKind.KEYWORD, "and"):
            tok = self.next()
            right = self.parse_not()
            left = A.BinOp("and", left, right, span=tok.span)
        return left

    def parse_not(self) -> A.Expr:
        if self.check(TokenKind.KEYWORD, "not"):
            tok = self.next()
            return A.UnaryOp("not", self.parse_not(), span=tok.span)
        return self.parse_comparison()

    def parse_comparison(self) -> A.Expr:
        left = self.parse_bitor()
        ops: List[str] = []
        comps: List[A.Expr] = []
        while True:
            op = None
            if self.current.kind is TokenKind.OP and self.current.value in ("==", "!=", "<", "<=", ">", ">="):
                op = self.next().value
            elif self.check(TokenKind.KEYWORD, "in"):
                self.next()
                op = "in"
            elif self.check(TokenKind.KEYWORD, "is"):
                self.next()
                if self.check(TokenKind.KEYWORD, "not"):
                    self.next()
                    op = "is not"
                else:
                    op = "is"
            elif self.check(TokenKind.KEYWORD, "not") and self.peek(1).kind is TokenKind.KEYWORD \
                    and self.peek(1).value == "in":
                self.next()
                self.next()
                op = "not in"
            if op is None:
                break
            ops.append(op)
            comps.append(self.parse_bitor())
        if not ops:
            return left
        if len(ops) == 1:
            return A.BinOp(_cmp_to_binop(ops[0]), left, comps[0], span=left.span)
        return A.Compare(left, ops, comps, span=left.span)

    def parse_bitor(self) -> A.Expr:
        left = self.parse_bitxor()
        while self.check(TokenKind.OP, "|"):
            tok = self.next()
            left = A.BinOp("|", left, self.parse_bitxor(), span=tok.span)
        return left

    def parse_bitxor(self) -> A.Expr:
        left = self.parse_bitand()
        while self.check(TokenKind.OP, "^"):
            tok = self.next()
            left = A.BinOp("^", left, self.parse_bitand(), span=tok.span)
        return left

    def parse_bitand(self) -> A.Expr:
        left = self.parse_shift()
        while self.check(TokenKind.OP, "&"):
            tok = self.next()
            left = A.BinOp("&", left, self.parse_shift(), span=tok.span)
        return left

    def parse_shift(self) -> A.Expr:
        left = self.parse_arith()
        while self.current.value in ("<<", ">>") and self.current.kind is TokenKind.OP:
            tok = self.next()
            left = A.BinOp(tok.value, left, self.parse_arith(), span=tok.span)
        return left

    def parse_arith(self) -> A.Expr:
        left = self.parse_term()
        while self.current.value in ("+", "-") and self.current.kind is TokenKind.OP:
            tok = self.next()
            left = A.BinOp(tok.value, left, self.parse_term(), span=tok.span)
        return left

    def parse_term(self) -> A.Expr:
        left = self.parse_unary()
        while self.current.value in ("*", "/", "//", "%", "@") and self.current.kind is TokenKind.OP:
            tok = self.next()
            left = A.BinOp(tok.value, left, self.parse_unary(), span=tok.span)
        return left

    def parse_unary(self) -> A.Expr:
        if self.current.value in ("+", "-", "~") and self.current.kind is TokenKind.OP:
            tok = self.next()
            return A.UnaryOp(tok.value, self.parse_unary(), span=tok.span)
        if self.check(TokenKind.KEYWORD, "await"):
            tok = self.next()
            return A.AwaitExpr(self.parse_unary(), span=tok.span)
        return self.parse_power()

    def parse_power(self) -> A.Expr:
        base = self.parse_postfix()
        if self.check(TokenKind.OP, "**"):
            tok = self.next()
            return A.BinOp("**", base, self.parse_unary(), span=tok.span)
        return base

    def parse_postfix(self) -> A.Expr:
        node = self.parse_atom()
        while True:
            if self.check(TokenKind.PUNCT, "("):
                node = self._parse_call_args_after(node)
            elif self.check_any("."):
                self.next()
                tok = self.expect_any_name()
                node = A.Attribute(node, tok.value, span=tok.span)
            elif self.check(TokenKind.PUNCT, "["):
                node = self._parse_subscript_after(node)
            elif self.current.kind in (TokenKind.STRING, TokenKind.TEMPLATE) and \
                    isinstance(node, A.Str):
                # adjacent string literal concatenation
                nxt = self._parse_string_token()
                node = A.Str(node.parts + nxt.parts, span=node.span)
            else:
                break
        return node

    def _parse_call_args_after(self, func: A.Expr) -> A.Call:
        self.expect(TokenKind.PUNCT, "(")
        args: List[A.Expr] = []
        keywords: List[tuple] = []
        while not self.check(TokenKind.PUNCT, ")"):
            if self.check(TokenKind.OP, "*"):
                tok = self.next()
                args.append(A.Spread(self.parse_expr(), span=tok.span))
            elif self.check(TokenKind.OP, "**"):
                tok = self.next()
                keywords.append(("**", A.Spread(self.parse_expr(), span=tok.span)))
            elif self.current.kind is TokenKind.IDENT and self.peek(1).value == "=" and \
                    self.peek(1).kind is TokenKind.OP:
                name = self.next().value
                self.next()
                keywords.append((name, self.parse_expr()))
            else:
                arg = self._parse_star_element()
                if self.check(TokenKind.KEYWORD, "for"):
                    # bare generator expression as the (only) call argument:
                    # f(x for x in y) — the tail consumes the closing ')'
                    arg = self._parse_comprehension_tail(arg, "gen", self.current)
                    args.append(arg)
                    return A.Call(func, args, keywords, span=func.span)
                args.append(arg)
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.expect(TokenKind.PUNCT, ")")
        return A.Call(func, args, keywords, span=func.span)

    def _parse_subscript_after(self, value: A.Expr) -> A.Expr:
        self.expect(TokenKind.PUNCT, "[")
        lower = None
        if not self.check(TokenKind.PUNCT, ":"):
            lower = self.parse_expr()
            if self.check(TokenKind.PUNCT, ","):  # tuple index a[x, y]
                elts = [lower]
                while self.accept(TokenKind.PUNCT, ","):
                    if self.check(TokenKind.PUNCT, "]"):
                        break
                    elts.append(self.parse_expr())
                self.expect(TokenKind.PUNCT, "]")
                return A.Index(value, A.TupleExpr(elts, span=value.span), span=value.span)
        if self.check(TokenKind.PUNCT, ":"):
            self.next()
            upper = None
            step = None
            if self.current.value not in (":", "]"):
                upper = self.parse_expr()
            if self.accept(TokenKind.PUNCT, ":"):
                if not self.check(TokenKind.PUNCT, "]"):
                    step = self.parse_expr()
            self.expect(TokenKind.PUNCT, "]")
            return A.Index(value, A.SliceExpr(lower, upper, step, span=value.span),
                           span=value.span)
        self.expect(TokenKind.PUNCT, "]")
        return A.Index(value, lower, span=value.span)

    # -- atoms ---------------------------------------------------------------
    def parse_atom(self) -> A.Expr:
        tok = self.current
        if tok.kind is TokenKind.NUMBER:
            self.next()
            return self._number_const(tok)
        if tok.kind is TokenKind.STRING:
            self.next()
            return A.Str([tok.value], span=tok.span)
        if tok.kind is TokenKind.TEMPLATE:
            self.next()
            return self._template_str(tok)
        if tok.kind is TokenKind.IDENT:
            self.next()
            return A.Name(tok.value, span=tok.span)
        if tok.kind is TokenKind.KEYWORD:
            if tok.value == "True":
                self.next()
                return A.Const(True, "bool", span=tok.span)
            if tok.value == "False":
                self.next()
                return A.Const(False, "bool", span=tok.span)
            if tok.value == "None":
                self.next()
                return A.Const(None, "none", span=tok.span)
            if tok.value in SOFT_KEYWORDS:
                self.next()
                return A.Name(tok.value, span=tok.span)
            if tok.value == "...":
                self.next()
                return A.Const(Ellipsis, "ellipsis", span=tok.span)
        if tok.kind is TokenKind.OP and tok.value == "...":
            self.next()
            return A.Const(Ellipsis, "ellipsis", span=tok.span)
        if tok.kind is TokenKind.PUNCT and tok.value == "(":
            return self._parse_paren_atom()
        if tok.kind is TokenKind.PUNCT and tok.value == "[":
            return self._parse_list_atom()
        if tok.kind is TokenKind.PUNCT and tok.value == "{":
            return self._parse_dict_or_set_atom()
        self.fail(f"expected expression, found {self._describe(tok)}")

    def _number_const(self, tok: Token) -> A.Expr:
        raw = tok.value.replace("_", "")
        try:
            if raw[:2].lower() in ("0x", "0o", "0b"):
                return A.Const(int(raw, 0), "num", span=tok.span)
            if raw.endswith(("j", "J")):
                return A.UnsupportedExpr("complex literal", raw, raw, span=tok.span)
            if any(c in raw for c in ".eE") and not raw.isdigit():
                return A.Const(float(raw), "num", span=tok.span)
            return A.Const(int(raw), "num", span=tok.span)
        except ValueError:
            return A.UnsupportedExpr("malformed numeric literal", raw, raw, span=tok.span)

    def _string_token(self) -> A.Str:
        tok = self.next()
        if tok.kind is TokenKind.TEMPLATE:
            return self._template_str(tok)
        return A.Str([tok.value], span=tok.span)

    def _template_str(self, tok: Token) -> A.Str:
        parts: List[object] = []
        specs: dict = {}
        field_specs = (tok.meta or {}).get("specs", {}) or {}
        raw_parts = tok.parts if tok.parts else [tok.value]
        for idx, part in enumerate(raw_parts):
            if idx not in field_specs:
                parts.append(part)          # literal segment
                continue
            code = str(part).strip()
            if not code:
                self.d.error("E3105", "empty f-string field", tok.span)
                parts.append("")
                continue
            expr = self._parse_embedded(code, tok)
            parts.append(expr)
            suffix = field_specs.get(idx)
            if suffix:
                specs[len(parts) - 1] = suffix
        return A.Str(parts, specs, span=tok.span)

    def _parse_embedded(self, code: str, outer: Token) -> A.Expr:
        try:
            toks = PythonLexer(code, self.filename, self.d).run()
            sub = PythonParser(toks, self.filename, self.d)
            expr = sub.parse_expr()
            sub.skip_newlines()
            if not sub.at_eof:
                sub.fail("unexpected input in f-string field", sub.current.span)
            return expr
        except ParseAbort:
            self.d.error("E3106", f"cannot parse f-string field: {code}", outer.span)
            return A.Name("__invalid_fstring__", span=outer.span)

    def _parse_paren_atom(self) -> A.Expr:
        tok = self.next()  # '('
        if self.check(TokenKind.PUNCT, ")"):
            close = self.next()
            return A.TupleExpr([], span=close.span)
        first = self.parse_expr()
        if self.check(TokenKind.KEYWORD, "for"):
            # generator expression
            return self._parse_comprehension_tail(first, "gen", tok)
        if self.check(TokenKind.PUNCT, ","):
            elts = [first]
            while self.accept(TokenKind.PUNCT, ","):
                if self.check(TokenKind.PUNCT, ")"):
                    break
                elts.append(self._parse_star_element())
            self.expect(TokenKind.PUNCT, ")")
            return A.TupleExpr(elts, span=tok.span)
        self.expect(TokenKind.PUNCT, ")")
        return first

    def _parse_list_atom(self) -> A.Expr:
        tok = self.next()  # '['
        if self.check(TokenKind.PUNCT, "]"):
            close = self.next()
            return A.ArrayLit([], span=close.span)
        first = self._parse_star_element()
        if self.check(TokenKind.KEYWORD, "for"):
            return self._parse_comprehension_tail(first, "list", tok)
        elts = [first]
        while self.accept(TokenKind.PUNCT, ","):
            if self.check(TokenKind.PUNCT, "]"):
                break
            elts.append(self._parse_star_element())
        self.expect(TokenKind.PUNCT, "]")
        return A.ArrayLit(elts, span=tok.span)

    def _parse_dict_or_set_atom(self) -> A.Expr:
        tok = self.next()  # '{'
        if self.check(TokenKind.PUNCT, "}"):
            close = self.next()
            return A.DictLit([], [], span=close.span)
        if self.check(TokenKind.OP, "**"):
            star = self.next()
            val = self.parse_expr()
            if self.check(TokenKind.KEYWORD, "for"):
                self.fail("generator inside dict unpacking is not supported", star.span)
            keys: List[A.Expr] = [A.Spread(val, span=star.span)]
            values: List[A.Expr] = [A.Const(None, "none", span=star.span)]
            while self.accept(TokenKind.PUNCT, ","):
                if self.check(TokenKind.PUNCT, "}"):
                    break
                k, v = self._parse_dict_item()
                keys.append(k)
                values.append(v)
            self.expect(TokenKind.PUNCT, "}")
            return A.DictLit(keys, values, span=tok.span)
        first_key = self.parse_expr()
        if self.check(TokenKind.PUNCT, ":"):
            self.next()
            first_val = self.parse_expr()
            if self.check(TokenKind.KEYWORD, "for"):
                return self._parse_dict_comprehension_tail(first_key, first_val, tok)
            keys = [first_key]
            values = [first_val]
            while self.accept(TokenKind.PUNCT, ","):
                if self.check(TokenKind.PUNCT, "}"):
                    break
                if self.check(TokenKind.OP, "**"):
                    star = self.next()
                    keys.append(A.Spread(self.parse_expr(), span=star.span))
                    values.append(A.Const(None, "none", span=star.span))
                    continue
                k, v = self._parse_dict_item()
                keys.append(k)
                values.append(v)
            self.expect(TokenKind.PUNCT, "}")
            return A.DictLit(keys, values, span=tok.span)
        # set literal
        if self.check(TokenKind.KEYWORD, "for"):
            return self._parse_comprehension_tail(first_key, "set", tok)
        elts = [first_key]
        while self.accept(TokenKind.PUNCT, ","):
            if self.check(TokenKind.PUNCT, "}"):
                break
            elts.append(self._parse_star_element())
        self.expect(TokenKind.PUNCT, "}")
        return A.SetLit(elts, span=tok.span)

    def _parse_dict_item(self):
        if self.check(TokenKind.OP, "**"):
            star = self.next()
            return A.Spread(self.parse_expr(), span=star.span), A.Const(None, "none")
        k = self.parse_expr()
        self.expect(TokenKind.PUNCT, ":")
        v = self.parse_expr()
        return k, v

    def _parse_comprehension_tail(self, first: A.Expr, kind: str, tok: Token) -> A.Expr:
        self.expect_value("for")
        target = self.parse_target_list()
        self.expect_value("in")
        iter_ = self.parse_or()
        ifs: List[A.Expr] = []
        while self.check(TokenKind.KEYWORD, "if"):
            self.next()
            ifs.append(self.parse_or())
        extra = 0
        while self.check(TokenKind.KEYWORD, "for"):   # multiple generators: parse, keep first
            self.next()
            self.parse_target_list()
            self.expect_value("in")
            self.parse_or()
            while self.check(TokenKind.KEYWORD, "if"):
                self.next()
                self.parse_or()
            extra += 1
        if extra:
            self.d.unsupported(
                "U2110", f"comprehension has {extra + 1} 'for' clauses; only the first "
                         f"clause is converted (result shape may differ)",
                tok.span, construct="comprehension-nested-for",
                hint="rewrite nested comprehensions as explicit loops before converting")
        closer = {"gen": ")", "list": "]", "set": "}", "dict": "}"}[kind]
        self.expect(TokenKind.PUNCT, closer)
        return A.Comprehension(kind=kind, elt=first, target=target, iter=iter_, ifs=ifs,
                               span=tok.span)

    def _parse_dict_comprehension_tail(self, key: A.Expr, value: A.Expr, tok: Token) -> A.Expr:
        self.expect_value("for")
        target = self.parse_target_list()
        self.expect_value("in")
        iter_ = self.parse_or()
        ifs: List[A.Expr] = []
        while self.check(TokenKind.KEYWORD, "if"):
            self.next()
            ifs.append(self.parse_or())
        self.expect(TokenKind.PUNCT, "}")
        return A.Comprehension(kind="dict", elt=value, key=key, target=target, iter=iter_,
                               ifs=ifs, span=tok.span)


def _cmp_to_binop(op: str) -> str:
    return {"is": "===", "is not": "!=="}.get(op, op)

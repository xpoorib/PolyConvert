"""C parser: flat translation units (functions, globals, structs, enums)."""

from __future__ import annotations

from typing import List, Optional, Tuple

from polyconvert.core import ast_nodes as A
from polyconvert.core.parser import ParserBase, ParseAbort
from polyconvert.core.tokens import Token, TokenKind

_CTRL = frozenset("""
if else while for do switch case default break continue return goto
typedef struct enum union
""".split())

_TYPE_KW = frozenset("""
int char float double void long short signed unsigned const volatile
restrict _Bool struct enum union static extern auto register inline
""".split())

_BASE_TYPES = ("char", "short", "int", "long", "float", "double",
               "void", "_Bool")

_ASSIGN_OPS = ("=", "+=", "-=", "*=", "/=", "%=", "<<=", ">>=", "&=",
               "^=", "|=")


class CParser(ParserBase):
    # ------------------------------------------------------------ helpers
    def kw(self, *values: str) -> bool:
        t = self.current
        return (t.kind is TokenKind.KEYWORD
                and t.value in values)

    def eat_kw(self, *values: str) -> bool:
        if self.kw(*values):
            self.next()
            return True
        return False

    def note(self, key: str, code: str, msg: str, span=None) -> None:
        if not hasattr(self, "_noted"):
            self._noted = set()
        if key not in self._noted:
            self._noted.add(key)
            self.d.warning(code, msg, span)

    # ------------------------------------------------------------ module
    def parse_module(self) -> A.Module:
        stmts: List[A.Stmt] = []
        while not self.at_eof:
            if self.check(TokenKind.COMMENT):
                s = self._comment_stmt()
                if s:
                    stmts.extend(s if isinstance(s, list) else [s])
                continue
            if self.check(TokenKind.NEWLINE):
                self.next()
                continue
            before = self.i
            s = self.statement()
            if s:
                stmts.extend(s if isinstance(s, list) else [s])
            if self.i == before:
                self.next()
        mod = A.Module(stmts)
        mod.comments = list(getattr(self, "pending_comments", []))
        return mod

    def _comment_stmt(self) -> List[A.Stmt]:
        tok = self.next()
        text = tok.value
        if tok.meta.get("preproc"):
            return self._preproc(tok, text)
        self.harvest_comments()
        return []

    def _preproc(self, tok: Token, text: str) -> List[A.Stmt]:
        body = text[1:].strip()
        low = body.lower()
        if low.startswith("include"):
            spec = body[7:].strip()  # skip 'include' + separator
            module = spec.strip('<>"')
            return [A.Import(module, [], 0, raw=text.strip(), span=tok.span)]
        if low.startswith("define"):
            self.note("define", "W7620",
                      "macro definitions are not expanded; the name is "
                      "treated as a plain identifier", tok.span)
            return []
        if low.startswith(("ifdef", "ifndef", "if ", "if\t", "elif",
                           "else", "endif", "pragma", "error", "warning",
                           "undef", "line")):
            self.note("cond", "W7621",
                      "preprocessor conditionals/directives are flattened "
                      "(all branches kept as plain code)", tok.span)
            return []
        self.note("pp", "W7621",
                  f"unhandled preprocessor directive dropped", tok.span)
        return []

    # ------------------------------------------------------- statements
    def statement(self) -> List[A.Stmt]:
        t = self.current
        if t.kind is TokenKind.COMMENT:
            return self._comment_stmt()
        if t.kind is TokenKind.PUNCT and t.value == "{":
            return self.block()
        if t.kind is TokenKind.KEYWORD and t.value in _CTRL:
            return getattr(self, "_kw_" + t.value)()
        # label: ident ':' (statement position only)
        if (t.kind is TokenKind.IDENT and self.peek(1).kind is TokenKind.PUNCT
                and self.peek(1).value == ":"
                and not self.kw("case", "default")):
            self.next()
            self.next()
            self.note("label", "W7622",
                      "goto labels are not preserved; the labelled "
                      "statement is kept", t.span)
            if self.check(TokenKind.PUNCT, "}"):
                return []
            return self.statement()
        if self._decl_ahead():
            return self.declaration()
        return self.expr_statement()

    def block(self) -> List[A.Stmt]:
        self.expect(TokenKind.PUNCT, "{", what="block")
        out: List[A.Stmt] = []
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            before = self.i
            s = self.statement()
            if s:
                out.extend(s if isinstance(s, list) else [s])
            if self.i == before:
                self.next()
        self.expect(TokenKind.PUNCT, "}", what="block end")
        return out

    def _type_kw_ahead(self) -> bool:
        return self.current.kind is TokenKind.KEYWORD and \
            self.current.value in _TYPE_KW

    def _decl_ahead(self) -> bool:
        """Heuristic: type-keyword, or IDENT IDENT / IDENT * ..."""
        if self._type_kw_ahead():
            return True
        t = self.current
        if t.kind is not TokenKind.IDENT:
            return False
        p1 = self.peek(1)
        if p1.kind is TokenKind.IDENT:
            return True
        if p1.kind is TokenKind.OP and p1.value == "*":
            # 'x * y' (multiply) vs 'int *p' — decl only when a name follows
            p2 = self.peek(2)
            return p2.kind in (TokenKind.IDENT, TokenKind.OP)
        if (p1.kind is TokenKind.PUNCT and p1.value == "["):
            return True
        return False

    # ------------------------------------------------------ declarations
    def parse_type(self) -> str:
        parts: List[str] = []
        while self.current.kind is TokenKind.KEYWORD and \
                self.current.value in _TYPE_KW:
            parts.append(self.next().value)
        # struct/enum/union tag or typedef'd name(s) before the declarator
        while self.current.kind is TokenKind.IDENT:
            p1 = self.peek(1)
            if p1.kind is TokenKind.IDENT or (
                    p1.kind is TokenKind.OP and p1.value == "*"):
                parts.append(self.next().value)
                continue
            break
        if not parts:
            return "int"
        # normalise: drop qualifiers, keep the base type word(s)
        words = [w for w in parts if w not in
                 ("const", "volatile", "restrict", "static", "extern",
                  "register", "inline", "auto", "signed", "unsigned",
                  "short", "long")]
        base = " ".join(parts)
        if not words:
            return "int"
        # single canonical base for cross-target safety
        for w in words:
            if w in _BASE_TYPES:
                return w
        return words[-1] if words else base

    def declaration(self) -> List[A.Stmt]:
        span = self.current.span
        modifiers = set()
        while self.current.kind is TokenKind.KEYWORD and \
                self.current.value in ("static", "extern", "register",
                                       "inline", "auto"):
            v = self.next().value
            if v in ("static", "extern", "inline"):
                modifiers.add(v)
        if self.kw("typedef"):
            return self._typedef()
        if self.kw("struct", "union"):
            kw = self.next().value
            return self._struct(kw, span)
        if self.kw("enum"):
            return self._enum()
        type_text = self.parse_type()
        out: List[A.Stmt] = []
        while True:
            stars = 0
            while self.check(TokenKind.OP, "*"):
                self.next()
                stars += 1
                if self.current.kind is TokenKind.KEYWORD and \
                        self.current.value in ("const", "volatile",
                                               "restrict"):
                    self.next()
            if self.check(TokenKind.PUNCT, "("):
                # function pointer parameter/declarator: skip honestly
                self.d.unsupported("U7601", "function pointers are not "
                                   "supported; declarator skipped",
                                   self.current.span, construct="funcptr")
                depth = 0
                while not self.at_eof:
                    t = self.next()
                    if t.kind is TokenKind.PUNCT and t.value == "(":
                        depth += 1
                    elif t.kind is TokenKind.PUNCT and t.value == ")":
                        depth -= 1
                        if depth <= 0:
                            break
                self.skip_declarator_tail()
                self.accept_value(";")
                return out
            if not self.check(TokenKind.IDENT):
                self.fail(f"expected declarator, found "
                          f"{self._describe(self.current)}")
            name_tok = self.next()
            if stars:
                self.note("ptr", "W7623",
                          "pointer/array declarator detail dropped from "
                          "the type annotation", name_tok.span)
            # array dimensions
            while self.check(TokenKind.PUNCT, "["):
                self.next()
                while not self.check(TokenKind.PUNCT, "]") and \
                        not self.at_eof:
                    if self.check(TokenKind.PUNCT, "{"):
                        self._skip_braces_inner()
                        continue
                    self.next()
                self.expect(TokenKind.PUNCT, "]", what="array size")
                self.note("arr", "W7623",
                          "pointer/array declarator detail dropped from "
                          "the type annotation", name_tok.span)
            # function definition or prototype
            if self.check(TokenKind.PUNCT, "("):
                params = self.parse_params()
                ret = A.Name(type_text, span=span)
                # old-style (K&R) parameter declarations
                if not self.check(TokenKind.PUNCT, "{") and \
                        (self._type_kw_ahead() or self._decl_ahead()):
                    self.note("kr", "W7624",
                              "K&R parameter declarations are dropped",
                              name_tok.span)
                    while not self.check(TokenKind.PUNCT, "{") and \
                            not self.at_eof:
                        self.next()
                body: List[A.Stmt] = []
                if self.check(TokenKind.PUNCT, "{"):
                    body = self.block()
                else:
                    self.accept_value(";")
                fn = A.FuncDef(name=name_tok.value, params=params,
                               body=body, returns=ret,
                               visibility=next(iter(modifiers), None),
                               span=name_tok.span)
                return [fn]
            value: Optional[A.Expr] = None
            if self.accept_value("="):
                value = self.parse_expr()
            out.append(A.VarDecl(A.Name(name_tok.value, span=name_tok.span),
                                 value, kind="let",
                                 annotation=A.Name(type_text, span=span),
                                 modifiers=sorted(modifiers),
                                 span=name_tok.span))
            if self.accept_value(","):
                continue
            break
        self.end_of_statement()
        return out

    def skip_declarator_tail(self) -> None:
        while not self.at_eof and not self.check(TokenKind.PUNCT, ";") and \
                not self.check(TokenKind.PUNCT, ",") and \
                not self.check(TokenKind.PUNCT, ")"):
            self.next()

    def _skip_braces_inner(self) -> None:
        depth = 0
        while not self.at_eof:
            t = self.next()
            if t.kind is TokenKind.PUNCT and t.value == "{":
                depth += 1
            elif t.kind is TokenKind.PUNCT and t.value == "}":
                if depth <= 0:
                    return
                depth -= 1

    def parse_params(self) -> List[A.Param]:
        self.expect(TokenKind.PUNCT, "(", what="parameter list")
        params: List[A.Param] = []
        if (self.check(TokenKind.IDENT)
                and self.peek(1).kind is TokenKind.PUNCT
                and self.peek(1).value == ","
                and self.peek(2).kind is TokenKind.IDENT):
            # K&R names: (a, b) — identifiers separated by commas, no types
            while not self.check(TokenKind.PUNCT, ")") and not self.at_eof:
                if self.check(TokenKind.COMMENT):
                    self.next()
                    continue
                if self.check(TokenKind.IDENT):
                    params.append(A.Param(self.next().value))
                    continue
                if not self.accept_value(","):
                    break
            self.expect(TokenKind.PUNCT, ")", what="parameter list")
            return params
        if self.check(TokenKind.KEYWORD, "void") and self.peek(1).kind is \
                TokenKind.PUNCT and self.peek(1).value == ")":
            self.next()
            self.next()
            return params
        while not self.check(TokenKind.PUNCT, ")") and not self.at_eof:
            if self.check(TokenKind.COMMENT):
                self.next()
                continue
            if self.check(TokenKind.OP, "..."):
                self.next()
                self.note("va", "W7625",
                          "variadic (...) parameters dropped", None)
                break
            if self.check(TokenKind.OP, "*") or (
                    self.check(TokenKind.PUNCT, "(")):
                # pointer / function-pointer parameter
                depth = 0
                while not self.at_eof:
                    t = self.next()
                    if t.kind is TokenKind.PUNCT and t.value in "([":
                        depth += 1
                    elif t.kind is TokenKind.PUNCT and t.value in ")]":
                        depth -= 1
                        if depth <= 0:
                            break
                name = "arg" + str(len(params))
                params.append(A.Param(name))
                self.note("fpptr", "W7626",
                          "pointer/function-pointer parameter simplified",
                          None)
                self.accept_value(",")
                continue
            type_text = self.parse_type()
            stars = 0
            while self.check(TokenKind.OP, "*"):
                self.next()
                stars += 1
            if self.check(TokenKind.PUNCT, "["):
                while not self.check(TokenKind.PUNCT, ")") and \
                        not self.at_eof and self.check(TokenKind.PUNCT, "["):
                    self.next()
                    while not self.check(TokenKind.PUNCT, "]") and \
                            not self.at_eof:
                        self.next()
                    self.accept_value("]")
                params.append(A.Param("arg" + str(len(params)),
                                      annotation=A.Name(type_text)))
                self.accept_value(",")
                continue
            if not self.check(TokenKind.IDENT):
                break
            pname = self.next().value
            if stars:
                self.note("ptr", "W7623",
                          "pointer/array declarator detail dropped from "
                          "the type annotation", None)
            while self.check(TokenKind.PUNCT, "["):
                self.next()
                self.note("arrp", "W7623",
                          "array parameter suffix dropped from the type "
                          "annotation", None)
                if not self.check(TokenKind.PUNCT, "]"):
                    self.parse_expr()
                self.expect(TokenKind.PUNCT, "]", what="array suffix")
            default: Optional[A.Expr] = None
            if self.accept_value("="):
                default = self.parse_expr()
            params.append(A.Param(pname,
                                  annotation=A.Name(type_text),
                                  default=default))
            if self.accept_value(","):
                continue
            break
        self.expect(TokenKind.PUNCT, ")", what="parameter list")
        return params

    def _typedef(self) -> List[A.Stmt]:
        span = self.next().span  # typedef
        if self.kw("struct", "union"):
            kw = self.next().value
            out = self._struct(kw, span)
            # trailing alias: typedef struct {...} Name;
            if self.check(TokenKind.IDENT) and self.peek(1).kind is \
                    TokenKind.PUNCT and self.peek(1).value == ";":
                alias = self.next().value
                self.next()
                for s in out:
                    if isinstance(s, A.ClassDef):
                        s.name = alias
                return out
        self.d.unsupported("U7602", "typedef aliases are not preserved; "
                           "the name remains usable as a plain type",
                           span, construct="typedef")
        while not self.at_eof and not self.check(TokenKind.PUNCT, ";"):
            if self.check(TokenKind.PUNCT, "{"):
                self._skip_braces_inner()
                continue
            self.next()
        self.accept_value(";")
        return []

    def _struct(self, kw: str, span) -> List[A.Stmt]:
        # struct/union Name { ... };  |  struct Name;  |  struct { ... } v;
        name = ""
        if self.check(TokenKind.IDENT):
            name = self.next().value
        if kw == "union":
            self.note("union", "W7627",
                      "union lowered to a struct-like record (layout "
                      "semantics lost)", span)
        if self.check(TokenKind.PUNCT, ";"):  # forward declaration
            self.next()
            self.note("fwd", "W7628",
                      "forward struct declaration dropped", span)
            return []
        if not self.check(TokenKind.PUNCT, "{"):
            # usage as a type: `struct Foo x;` / `struct Foo *p = q;`
            if not name:
                return []
            return self._typed_declarators(name, span)
        self.next()  # {
        fields: List[A.Stmt] = []
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            if self.check(TokenKind.COMMENT):
                self.next()
                continue
            before = self.i
            s = self.statement()
            if s:
                fields.extend(s if isinstance(s, list) else [s])
            if self.i == before:
                self.next()
        self.expect(TokenKind.PUNCT, "}", what="struct end")
        if not name:
            # anonymous: typedef struct {...} Name; or struct {...} var;
            if self.check(TokenKind.IDENT) and self.peek(1).kind is \
                    TokenKind.PUNCT and self.peek(1).value == ";":
                name = self.next().value
                self.next()
            else:
                self.d.unsupported("U7603", "anonymous struct without a "
                                   "typedef name is skipped",
                                   span, construct="struct")
                self.skip_declarator_tail()
                self.accept_value(";")
                return []
        else:
            self.accept_value(";")
        for s in fields:
            if isinstance(s, A.VarDecl):
                s.kind = "field"   # struct members are class fields
        return [A.ClassDef(name=name, body=fields, kind="class",
                           visibility="static", span=span)]

    def _typed_declarators(self, type_text: str, span) -> List[A.Stmt]:
        out: List[A.Stmt] = []
        while True:
            stars = 0
            while self.check(TokenKind.OP, "*"):
                self.next()
                stars += 1
                if self.current.kind is TokenKind.KEYWORD and \
                        self.current.value in ("const", "volatile",
                                               "restrict"):
                    self.next()
            if self.check(TokenKind.PUNCT, "("):
                params = self.parse_params()
                body = (self.block()
                        if self.check(TokenKind.PUNCT, "{") else [])
                if not body:
                    self.accept_value(";")
                return [A.FuncDef(name="_fn", params=params, body=body,
                                  returns=A.Name(type_text, span=span),
                                  span=span)]
            if not self.check(TokenKind.IDENT):
                self.fail(f"expected declarator, found "
                          f"{self._describe(self.current)}")
            name_tok = self.next()
            if stars:
                self.note("ptr", "W7623",
                          "pointer/array declarator detail dropped from "
                          "the type annotation", name_tok.span)
            while self.check(TokenKind.PUNCT, "["):
                self.next()
                while not self.check(TokenKind.PUNCT, "]") and \
                        not self.at_eof:
                    self.next()
                self.expect(TokenKind.PUNCT, "]", what="array size")
                self.note("arr", "W7623",
                          "pointer/array declarator detail dropped from "
                          "the type annotation", name_tok.span)
            value: Optional[A.Expr] = None
            if self.accept_value("="):
                value = self.parse_expr()
            out.append(A.VarDecl(A.Name(name_tok.value, span=name_tok.span),
                                 value, kind="let",
                                 annotation=A.Name(type_text, span=span),
                                 span=name_tok.span))
            if self.accept_value(","):
                continue
            break
        self.end_of_statement()
        return out

    def _enum(self) -> List[A.Stmt]:
        span = self.next().span  # enum
        name = ""
        if self.check(TokenKind.IDENT):
            name = self.next().value
        if self.check(TokenKind.PUNCT, ";"):
            self.next()
            return []
        fields: List[A.Stmt] = []
        self.expect(TokenKind.PUNCT, "{", what="enum body")
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            if self.check(TokenKind.COMMENT) or \
                    self.check(TokenKind.NEWLINE):
                self.next()
                continue
            if not self.check(TokenKind.IDENT):
                self.next()
                continue
            mtok = self.next()
            mname = mtok.value
            mspan = mtok.span
            if self.accept_value("="):
                self.parse_expr()
                self.note("enumval", "W7629",
                          "explicit enum values dropped (members kept as "
                          "names)", mspan)
            fields.append(A.VarDecl(A.Name(mname), None, kind="field",
                                    span=mspan))
            if not self.accept_value(","):
                break
        self.expect(TokenKind.PUNCT, "}", what="enum end")
        self.accept_value(";")
        if not name:
            name = "enum_anon"
            self.note("enon", "W7629",
                      "anonymous enum given a generated name", span)
        return [A.ClassDef(name=name, body=fields, kind="enum", span=span)]

    # -------------------------------------------------- control keywords
    def _kw_if(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(", what="if condition")
        test = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")", what="if condition")
        body = self.statement()
        if not isinstance(body, list):
            body = [body]
        orelse: List[A.Stmt] = []
        if self.kw("else"):
            self.next()
            orelse = self.statement()
            if not isinstance(orelse, list):
                orelse = [orelse]
        return [A.If(test, body, orelse, span=span)]

    def _kw_while(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(", what="while condition")
        test = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")", what="while condition")
        body = self.statement()
        if not isinstance(body, list):
            body = [body]
        return [A.While(test, body, span=span)]

    def _kw_do(self) -> List[A.Stmt]:
        span = self.next().span
        body = self.statement()
        if not isinstance(body, list):
            body = [body]
        if not self.eat_kw("while"):
            self.fail("expected 'while' after do-body")
        self.expect(TokenKind.PUNCT, "(", what="do-while condition")
        test = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")", what="do-while condition")
        self.accept_value(";")
        return [A.DoWhile(body, test, span=span)]

    def _kw_for(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(", what="for header")
        init: Optional[A.Stmt] = None
        if not self.check(TokenKind.PUNCT, ";"):
            if self._decl_ahead():
                decls = self.declaration()
                init = decls[0] if decls else None
                for extra in decls[1:]:
                    self.note("for2", "W7630",
                              "extra for-init declarations dropped", span)
            else:
                e = self.parse_expr()
                init = (e if isinstance(e, A.Stmt)
                        else A.ExprStmt(e, span=span))
                self.accept_value(";")
        else:
            self.next()
        test: Optional[A.Expr] = None
        if not self.check(TokenKind.PUNCT, ";"):
            test = self.parse_expr()
        self.expect(TokenKind.PUNCT, ";", what="for header")
        update: Optional[A.Expr] = None
        if not self.check(TokenKind.PUNCT, ")"):
            update = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")", what="for header")
        body = self.statement()
        if not isinstance(body, list):
            body = [body]
        if isinstance(update, A.AssignExpr):
            op, val = update.op, update.value
            if op in ("++", "--"):  # core lowering has no ++ operator
                op = "+=" if op == "++" else "-="
                val = A.Const(1, span=update.span)
                update = A.AssignExpr(update.target, val, op=op,
                                      span=update.span)
        return [A.ForC(init, test, update, body, span=span)]

    def _kw_switch(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(", what="switch")
        subject = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")", what="switch")
        cases: List[A.SwitchCase] = []
        self.expect(TokenKind.PUNCT, "{", what="switch body")
        cur_vals: List[A.Expr] = []
        cur_body: List[A.Stmt] = []
        in_default = False

        def flush():
            nonlocal cur_vals, cur_body, in_default
            if cur_vals or in_default:
                cases.append(A.SwitchCase(
                    test=cur_vals[0] if cur_vals else None,
                    body=list(cur_body)))
            cur_vals = []
            cur_body = []
            in_default = False

        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            if self.check(TokenKind.COMMENT):
                self.next()
                continue
            if self.kw("case"):
                cspan = self.next().span
                flush()
                cur_vals = [self.parse_case_value()]
                self.expect(TokenKind.PUNCT, ":", what="case colon")
                continue
            if self.kw("default"):
                flush()
                self.next()
                in_default = True
                self.expect(TokenKind.PUNCT, ":", what="default colon")
                continue
            before = self.i
            s = self.statement()
            if s:
                cur_body.extend(s if isinstance(s, list) else [s])
            if self.i == before:
                self.next()
        flush()
        self.expect(TokenKind.PUNCT, "}", what="switch end")
        return [A.Switch(subject, cases, span=span)]

    def parse_case_value(self) -> A.Expr:
        neg = False
        if self.check(TokenKind.OP, "-"):
            self.next()
            neg = True
        e = self.parse_unary()
        if neg and isinstance(e, A.Const) and e.kind == "num":
            return A.Const(-e.value, "num", span=e.span)
        return e

    def _kw_return(self) -> List[A.Stmt]:
        span = self.next().span
        value: Optional[A.Expr] = None
        if not self.check(TokenKind.PUNCT, ";") and \
                not self.check(TokenKind.PUNCT, "}"):
            value = self.parse_expr()
        self.accept_value(";")
        return [A.Return(value, span=span)]

    def _kw_break(self) -> List[A.Stmt]:
        span = self.next().span
        self.accept_value(";")
        return [A.Break(span=span)]

    def _kw_continue(self) -> List[A.Stmt]:
        span = self.next().span
        self.accept_value(";")
        return [A.Continue(span=span)]

    def _kw_goto(self) -> List[A.Stmt]:
        span = self.next().span
        self.d.unsupported("U7604", "goto is not supported; the jump is "
                           "dropped", span, construct="goto")
        while not self.at_eof and not self.check(TokenKind.PUNCT, ";"):
            self.next()
        self.accept_value(";")
        return []

    def _kw_case(self) -> List[A.Stmt]:
        # stray case outside switch — recover
        return self.statement_after_label()

    def statement_after_label(self) -> List[A.Stmt]:
        return []

    def _kw_default(self) -> List[A.Stmt]:
        return []

    def _kw_typedef(self) -> List[A.Stmt]:
        return self._typedef()

    def _kw_struct(self) -> List[A.Stmt]:
        span = self.next().span
        return self._struct("struct", span)

    def _kw_union(self) -> List[A.Stmt]:
        span = self.next().span
        return self._struct("union", span)

    def _kw_enum(self) -> List[A.Stmt]:
        return self._enum()

    def _kw_else(self) -> List[A.Stmt]:
        self.fail("unexpected 'else'")

    def expr_statement(self) -> List[A.Stmt]:
        span = self.current.span
        e = self.parse_expr()
        out: List[A.Stmt]
        if isinstance(e, A.AssignExpr):
            op, val = e.op, e.value
            if op in ("++", "--"):  # core lowering has no ++ operator
                op = "+=" if op == "++" else "-="
                val = A.Const(1, span=e.span)
            out = [A.Assign(targets=[e.target], value=val, op=op,
                            span=e.span)]
        else:
            out = [A.ExprStmt(e, span=span)]
        self.end_of_statement()
        return out

    # ------------------------------------------------------- expressions
    def parse_expr(self) -> A.Expr:
        return self.parse_assign()

    def parse_assign(self) -> A.Expr:
        left = self.parse_ternary()
        t = self.current
        if t.kind is TokenKind.OP and t.value in _ASSIGN_OPS:
            self.next()
            right = self.parse_assign()
            return A.AssignExpr(left, right, op=t.value, span=t.span)
        return left

    def parse_ternary(self) -> A.Expr:
        test = self.parse_binary(0)
        if self.check(TokenKind.OP, "?"):
            qspan = self.next().span
            body = self.parse_expr()
            if not self.accept_value(":"):
                self.fail("expected ':' in conditional expression")
            orelse = self.parse_assign()
            return A.IfExpr(test, body, orelse, span=qspan)
        return test

    _LEVELS = [
        ("||",), ("&&",), ("|",), ("^",), ("&",),
        ("==", "!="), ("<", "<=", ">", ">="),
        ("<<", ">>"), ("+", "-"), ("*", "/", "%"),
    ]

    def parse_binary(self, level: int) -> A.Expr:
        if level >= len(self._LEVELS):
            return self.parse_unary()
        left = self.parse_binary(level + 1)
        while self.current.kind is TokenKind.OP and \
                self.current.value in self._LEVELS[level]:
            t = self.next()
            right = self.parse_binary(level + 1)
            op = t.value
            if op in ("&&", "||"):
                op = "and" if op == "&&" else "or"
            left = A.BinOp(op, left, right, span=t.span)
        return left

    def parse_unary(self) -> A.Expr:
        t = self.current
        if t.kind is TokenKind.OP and t.value in (
                "!", "~", "-", "+", "*", "&", "++", "--"):
            self.next()
            if t.value == "!":
                return A.UnaryOp("not", self.parse_unary(), span=t.span)
            if t.value == "~":
                return A.UnaryOp("bitnot", self.parse_unary(), span=t.span)
            if t.value == "-":
                return A.UnaryOp("neg", self.parse_unary(), span=t.span)
            if t.value == "+":
                return A.UnaryOp("pos", self.parse_unary(), span=t.span)
            if t.value == "*":
                operand = self.parse_unary()
                return A.Call(A.Name("deref", span=t.span), [operand],
                              span=t.span)
            if t.value == "&":
                operand = self.parse_unary()
                return A.Call(A.Name("addressof", span=t.span), [operand],
                              span=t.span)
            operand = self.parse_unary()
            return A.AssignExpr(operand, A.Const(1, "num", span=t.span),
                                op="++" if t.value == "++" else "--",
                                span=t.span)
        if self.kw("sizeof"):
            span = self.next().span
            if self.check(TokenKind.PUNCT, "(") and (
                    self._type_kw_ahead() or self.kw("struct", "enum",
                                                     "union")):
                self.next()
                type_text = self.parse_type()
                self.expect(TokenKind.PUNCT, ")", what="sizeof type")
                return A.Call(A.Name("sizeof", span=span),
                              [A.Name(type_text, span=span)], span=span)
            operand = self.parse_unary()
            return A.Call(A.Name("sizeof", span=span), [operand],
                          span=span)
        return self.parse_postfix()

    def parse_postfix(self) -> A.Expr:
        e = self.parse_primary()
        while True:
            if self.check(TokenKind.PUNCT, "("):
                e = self._call_args(e)
                continue
            if self.check(TokenKind.PUNCT, "["):
                lspan = self.next().span
                idx = self.parse_expr()
                self.expect(TokenKind.PUNCT, "]", what="index")
                e = A.Index(e, idx, span=lspan)
                continue
            if self.check(TokenKind.OP, "."):
                self.next()
                part = self.expect(TokenKind.IDENT, what="member")
                e = A.Attribute(e, part.value, span=part.span)
                continue
            if self.check(TokenKind.OP, "->"):
                self.next()
                part = self.expect(TokenKind.IDENT, what="member")
                inner = A.Call(A.Name("deref", span=e.span), [e],
                               span=e.span)
                e = A.Attribute(inner, part.value, span=part.span)
                continue
            if self.check(TokenKind.OP, "++") or \
                    self.check(TokenKind.OP, "--"):
                t = self.next()
                e = A.AssignExpr(e, A.Const(1, "num", span=t.span),
                                 op=t.value, span=t.span)
                continue
            break
        return e

    def _call_args(self, func: A.Expr) -> A.Call:
        lspan = self.next().span  # (
        args: List[A.Expr] = []
        while not self.check(TokenKind.PUNCT, ")") and not self.at_eof:
            args.append(self.parse_expr())
            if self.accept_value(","):
                continue
            break
        self.expect(TokenKind.PUNCT, ")", what="arguments")
        return A.Call(func, args, span=lspan)

    def parse_primary(self) -> A.Expr:
        t = self.current
        if t.kind is TokenKind.NUMBER:
            self.next()
            return A.Const(self._num_value(t.value), "num", span=t.span)
        if t.kind is TokenKind.STRING:
            self.next()
            if t.meta.get("char"):
                return A.Const(t.value, "str", span=t.span)
            return A.Str([t.value], span=t.span)
        if t.kind is TokenKind.KEYWORD and t.value in ("true", "false"):
            self.next()
            return A.Const(t.value == "true", "bool", span=t.span)
        if t.kind is TokenKind.KEYWORD and t.value == "NULL":
            self.next()
            return A.Const(None, "none", span=t.span)
        if t.kind is TokenKind.PUNCT and t.value == "(":
            # cast or grouping
            if self._cast_ahead():
                self.next()
                type_text = self.parse_type()
                while self.check(TokenKind.OP, "*"):
                    self.next()
                    self.note("castptr", "W7631",
                              "pointer cast simplified to base type", t.span)
                self.expect(TokenKind.PUNCT, ")", what="cast type")
                operand = self.parse_unary()
                base = type_text.split()[-1]
                return A.Call(A.Name(base, span=t.span), [operand],
                              span=t.span)
            self.next()
            if self.check(TokenKind.PUNCT, "{"):
                # compound literal — skip honestly
                self.d.unsupported("U7605", "compound literals are not "
                                   "supported", t.span, construct="compound")
                depth = 0
                while not self.at_eof:
                    tok = self.next()
                    if tok.kind is TokenKind.PUNCT and tok.value == "{":
                        depth += 1
                    elif tok.kind is TokenKind.PUNCT and tok.value == "}":
                        depth -= 1
                        if depth <= 0:
                            break
                self.expect(TokenKind.PUNCT, ")", what="compound literal")
                return A.Const(None, "none", span=t.span)
            expr = self.parse_expr()
            self.expect(TokenKind.PUNCT, ")", what="expression")
            return expr
        if t.kind is TokenKind.IDENT:
            self.next()
            return A.Name(t.value, span=t.span)
        self.fail(f"unexpected {self._describe(t)} in expression")

    def _cast_ahead(self) -> bool:
        # current is '(' — look at what follows
        p = self.peek(1)
        if p.kind is TokenKind.KEYWORD and p.value in _TYPE_KW:
            return True
        if p.kind is TokenKind.KEYWORD and p.value in ("struct", "enum",
                                                       "union"):
            return True
        return False

    @staticmethod
    def _num_value(raw: str) -> object:
        s = raw
        for suf in ("ul", "ll", "u", "l", "f", "UL", "LL", "U", "L", "F"):
            if s.endswith(suf) and len(s) > len(suf):
                s = s[: -len(suf)]
                break
        try:
            if s.startswith(("0x", "0X")):
                return int(s, 16)
            if s.startswith(("0b", "0B")):
                return int(s, 2)
            if len(s) > 1 and s.startswith("0") and s[1].isdigit():
                return int(s, 8)
            if any(c in s for c in ".eE") and not s.startswith("0x"):
                return float(s)
            return int(s)
        except ValueError:
            try:
                return float(s)
            except ValueError:
                return 0

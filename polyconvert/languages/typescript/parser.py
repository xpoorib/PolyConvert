"""TypeScript parser: JSParser + type-system constructs (types erased)."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ast_nodes as A
from polyconvert.core.tokens import Token, TokenKind
from polyconvert.languages.javascript.parser import IDENT_LIKE, JSParser

_TS_MODIFIERS = ("public", "private", "protected", "readonly", "abstract",
                 "override", "declare", "accessor")


class TSParser(JSParser):
    """JavaScript parser extended with TypeScript syntax.

    Types are erased during parsing (they carry no runtime meaning); complex
    or unusual annotations are simplified with a warning.
    """

    # ------------------------------------------------------------ statements
    def parse_statement(self) -> List[A.Stmt]:
        tok = self.current
        if tok.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
            v = tok.value
            if v == "interface" and self.peek(1).kind is TokenKind.IDENT:
                return self._parse_interface()
            if v == "enum" or (v == "const" and self.peek(1).value == "enum"
                               and self.peek(1).kind in (TokenKind.IDENT, TokenKind.KEYWORD)):
                if v == "const":
                    self.next()
                return [self._parse_enum()]
            if v == "type" and self.peek(1).kind is TokenKind.IDENT and \
                    self.peek(2).kind is TokenKind.OP and self.peek(2).value == "=":
                return self._parse_type_alias()
            if v == "declare":
                return self._parse_declare()
            if v == "abstract" and self.peek(1).value == "class":
                self.next()
                cls = self._parse_class()
                cls.is_abstract = True
                return [cls]
            if v in _TS_MODIFIERS and v != "declare" and \
                    self.peek(1).value in ("class", "function", "const", "let",
                                           "var", "async"):
                # `public function`-style is invalid TS; modifier before class handled above
                pass
        return super().parse_statement()

    def _parse_interface(self) -> List[A.Stmt]:
        tok = self.next()  # interface
        self.expect_any_ident()
        if self._accept_keyword("extends"):
            while True:
                self.parse_left_hand_side()
                if not self.accept(TokenKind.PUNCT, ","):
                    break
        self.expect(TokenKind.PUNCT, "{")
        depth = 1
        while not self.at_eof and depth:
            if self.check(TokenKind.PUNCT, "{"):
                depth += 1
            elif self.check(TokenKind.PUNCT, "}"):
                depth -= 1
            self.next()
        self.d.warning("W6001", "interface erased: TypeScript interfaces have no "
                                "runtime representation", tok.span)
        return []

    def _parse_type_alias(self) -> List[A.Stmt]:
        tok = self.next()  # type
        self.expect_any_ident()
        # generic parameters <T>
        if self.check(TokenKind.OP, "<"):
            self._skip_type_args()
        self.expect(TokenKind.OP, "=")
        self._ts_type()
        self.end_of_statement()
        self.d.warning("W6005", "type alias erased (type-only declaration)", tok.span)
        return []

    def _parse_declare(self) -> List[A.Stmt]:
        tok = self.next()  # declare
        # ambient declaration: consume the whole statement, nothing at runtime
        if self.current.kind is TokenKind.IDENT and self.current.value == "global":
            self.next()
            if self.check(TokenKind.PUNCT, "{"):
                self._skip_braces()
            self.end_of_statement()
            return []
        if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD) or \
                self.check(TokenKind.OP, "("):
            # declare const x: T;  /  declare function f(): void;
            try:
                stmts = self.parse_statement()
            except Exception:
                stmts = []
                while not self.at_eof and not self.check(TokenKind.PUNCT, ";"):
                    self.next()
                self.accept(TokenKind.PUNCT, ";")
        else:
            stmts = []
        self.d.warning("W6006", "declare (ambient) declaration erased", tok.span)
        return []

    def _parse_enum(self) -> A.Stmt:
        tok = self.next()  # enum (const already consumed by caller when present)
        name = self.expect_any_ident()
        self.expect(TokenKind.PUNCT, "{")
        keys: List[A.Expr] = []
        values: List[A.Expr] = []
        index = 0
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            while self.current.kind in (TokenKind.NEWLINE, TokenKind.COMMENT):
                self.next()
            if self.check(TokenKind.PUNCT, "}"):
                break
            member = self.expect_any_ident()
            val: A.Expr = A.Const(index, "int", span=member.span)
            if self.check(TokenKind.OP, "="):
                self.next()
                val = self.parse_assignment()
                # string-valued enums keep their value; numeric index resets
                if isinstance(val, A.Const) and isinstance(val.value, (int, float)):
                    index = int(val.value)
            keys.append(A.Name(member.value, span=member.span))
            values.append(val)
            index += 1
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.expect(TokenKind.PUNCT, "}")
        self.end_of_statement()
        self.d.warning("W6007", "enum converted to a plain object literal; reverse "
                                "mapping is not generated", tok.span)
        return A.VarDecl(A.Name(name.value, span=name.span),
                         A.DictLit(keys, values, span=tok.span),
                         kind="const", span=tok.span)

    def _skip_braces(self) -> None:
        self.expect(TokenKind.PUNCT, "{")
        depth = 1
        while not self.at_eof and depth:
            if self.check(TokenKind.PUNCT, "{"):
                depth += 1
            elif self.check(TokenKind.PUNCT, "}"):
                depth -= 1
            self.next()

    # ------------------------------------------------------- declarations
    def _parse_declarator(self):
        target = self._parse_binding_target()
        if self.check(TokenKind.OP, "?"):
            self.next()
        if self.check(TokenKind.OP, ":"):
            self._ts_type_expr()   # annotation dropped in for-loop context
        value = None
        if self.check(TokenKind.OP, "="):
            self.next()
            value = self.parse_expression()
        return target, value

    def _parse_var_stmt(self) -> List[A.Stmt]:
        kind = self.next().value
        out: List[A.Stmt] = []
        while True:
            target = self._parse_binding_target()
            annotation: Optional[A.Expr] = None
            if self.check(TokenKind.OP, ":"):
                annotation = self._ts_type_expr()
            value = None
            if self.check(TokenKind.OP, "="):
                self.next()
                value = self.parse_expression()
            out.append(A.VarDecl(target, value, kind=kind, annotation=annotation,
                                 span=target.span))
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.end_of_statement()
        return out

    def _parse_function(self, is_async: bool) -> A.FuncDef:
        tok = self.next()  # function
        is_gen = bool(self.accept(TokenKind.OP, "*"))
        name = None
        if self.current.kind is TokenKind.IDENT or (
                self.current.kind is TokenKind.KEYWORD
                and self.current.value in IDENT_LIKE):
            name = self.next().value
        if self.check(TokenKind.OP, "<"):
            self._skip_type_args()
        params = self._parse_params()
        returns: Optional[A.Expr] = None
        if self.check(TokenKind.OP, ":"):
            returns = self._ts_type_expr()
        body = self._parse_block()
        return A.FuncDef(name or "", params, body, returns=returns,
                         is_async=is_async, is_generator=is_gen, span=tok.span)

    def _parse_params(self) -> List[A.Param]:
        self.expect(TokenKind.PUNCT, "(")
        params: List[A.Param] = []
        while not self.check(TokenKind.PUNCT, ")"):
            kind = "pos"
            # constructor parameter properties: public/private/readonly
            while self.current.kind is TokenKind.IDENT and \
                    self.current.value in ("public", "private", "protected",
                                           "readonly"):
                self.next()
            if self.check(TokenKind.OP, "..."):
                self.next()
                kind = "var"
            if self.check(TokenKind.PUNCT, "{") or self.check(TokenKind.PUNCT, "["):
                pattern = self._parse_binding_target()
                self.d.unsupported("U6001", "destructured parameter converted to a "
                                            "placeholder parameter",
                                   pattern.span, construct="destructured-parameter")
                params.append(A.Param("_pattern", kind=kind, span=pattern.span))
            elif self.current.kind is TokenKind.IDENT or (
                    self.current.kind is TokenKind.KEYWORD
                    and self.current.value in IDENT_LIKE):
                tok = self.next()
                if self.check(TokenKind.OP, "?"):
                    self.next()   # optional parameter without default
                annotation: Optional[A.Expr] = None
                if self.check(TokenKind.OP, ":"):
                    annotation = self._ts_type_expr()
                default = None
                if self.check(TokenKind.OP, "="):
                    self.next()
                    default = self.parse_assignment()
                params.append(A.Param(tok.value, annotation=annotation,
                                      default=default, kind=kind, span=tok.span))
            else:
                self.fail(f"expected parameter, found {self._describe(self.current)}")
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.expect(TokenKind.PUNCT, ")")
        return params

    # ------------------------------------------------------------- classes
    def _parse_class(self) -> A.ClassDef:
        tok = self.next()  # class
        name = None
        if self.current.kind is TokenKind.IDENT:
            name = self.next().value
        if self.check(TokenKind.OP, "<"):
            self._skip_type_args()
        bases: List[A.Expr] = []
        if self._accept_keyword("extends"):
            bases.append(self.parse_left_hand_side())
            if self.check(TokenKind.OP, "<"):
                self._skip_type_args()
        if self._accept_keyword("implements"):
            while True:
                self.parse_left_hand_side()
                if not self.accept(TokenKind.PUNCT, ","):
                    break
            self.d.warning("W6008", "implements clause erased (type-only)", tok.span)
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
            if self.accept(TokenKind.PUNCT, ";") or self.accept(TokenKind.PUNCT, ","):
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
        # TypeScript visibility / modifier keywords
        while self.current.kind is TokenKind.IDENT and self.current.value in (
                "public", "private", "protected", "readonly", "abstract",
                "override", "declare", "accessor"):
            self.next()
        while True:
            if self.current.value == "static" and self.current.kind in (
                    TokenKind.IDENT, TokenKind.KEYWORD) and not is_static:
                is_static = True
                self.next()
                continue
            if self.current.value == "async" and self.current.kind in (
                    TokenKind.IDENT, TokenKind.KEYWORD) and not is_async:
                is_async = True
                self.next()
                continue
            break
        if self.check(TokenKind.OP, "*"):
            self.next()
            is_gen = True
        if self.current.kind is TokenKind.IDENT and self.current.value in ("get", "set") \
                and self.peek(1).kind is TokenKind.IDENT:
            prop_kind = self.next().value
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
            self.d.unsupported("U6002", "computed class member name converted to "
                                        "'_computed'", name_tok.span,
                               construct="computed-member-name")
        else:
            self.fail(f"expected class member, found {self._describe(name_tok)}")
        # optional / definite markers
        if self.check(TokenKind.OP, "?") or (
                self.current.kind is TokenKind.OP and self.current.value == "!"):
            self.next()
        if self.check(TokenKind.OP, "<"):
            self._skip_type_args()
        if self.check(TokenKind.PUNCT, "("):
            params = self._parse_params()
            returns: Optional[A.Expr] = None
            if self.check(TokenKind.OP, ":"):
                returns = self._ts_type_expr()
            body = self._parse_block()
            self.end_of_statement()
            return A.FuncDef(name, params, body, returns=returns, is_async=is_async,
                             is_static=is_static, is_generator=is_gen,
                             property_kind=prop_kind, decorators=decorators,
                             span=name_tok.span)
        # field with optional type annotation
        annotation: Optional[A.Expr] = None
        if self.check(TokenKind.OP, ":"):
            annotation = self._ts_type_expr()
        value = None
        if self.check(TokenKind.OP, "="):
            self.next()
            value = self.parse_expression()
        self.accept(TokenKind.PUNCT, ";")
        self.end_of_statement()
        return A.VarDecl(A.Name(name, span=name_tok.span), value, kind="field",
                         annotation=annotation, span=name_tok.span)

    # --------------------------------------------------------- arrow fns
    def _parse_paren_or_arrow(self) -> A.Expr:
        # typed parameter list: (x: T, y?: U): R => ...
        if self._typed_params_ahead():
            return self._parse_typed_arrow()
        return super()._parse_paren_or_arrow()

    def _typed_params_ahead(self) -> bool:
        if not self.check(TokenKind.PUNCT, "("):
            return False
        depth = 0
        j = self.i
        while j < len(self.toks):
            t = self.toks[j]
            if t.kind is TokenKind.PUNCT and t.value == "(":
                depth += 1
            elif t.kind is TokenKind.PUNCT and t.value == ")":
                depth -= 1
                if depth == 0:
                    return False
            elif depth == 1 and t.kind is TokenKind.IDENT and j + 1 < len(self.toks):
                nxt = self.toks[j + 1]
                if nxt.kind is TokenKind.OP and nxt.value in (":", "?"):
                    return True
            j += 1
        return False

    def _parse_typed_arrow(self) -> A.Expr:
        tok = self.next()  # '('
        params: List[A.Param] = []
        while not self.check(TokenKind.PUNCT, ")"):
            kind = "pos"
            while self.current.kind is TokenKind.IDENT and \
                    self.current.value in ("public", "private", "protected",
                                           "readonly"):
                self.next()
            if self.check(TokenKind.OP, "..."):
                self.next()
                kind = "var"
            name_tok = self.expect_any_ident()
            if self.check(TokenKind.OP, "?"):
                self.next()
            annotation: Optional[A.Expr] = None
            if self.check(TokenKind.OP, ":"):
                annotation = self._ts_type_expr()
            default = None
            if self.check(TokenKind.OP, "="):
                self.next()
                default = self.parse_assignment()
            params.append(A.Param(name_tok.value, annotation=annotation,
                                  default=default, kind=kind, span=name_tok.span))
            if not self.accept(TokenKind.PUNCT, ","):
                break
        self.expect(TokenKind.PUNCT, ")")
        returns: Optional[A.Expr] = None
        if self.check(TokenKind.OP, ":"):
            returns = self._ts_type_expr()
        self.expect(TokenKind.OP, "=>")
        if self.check(TokenKind.PUNCT, "{"):
            body = self._parse_block()
            fn = A.FuncExpr(params, body, span=tok.span)  # type: ignore[call-arg]
            return fn
        value = self.parse_assignment()
        return A.FuncExpr(params, [A.Return(value, span=value.span)], span=tok.span)  # type: ignore[call-arg]

    # ----------------------------------------------------------- postfixed
    def _parse_postfix_tail(self, node: A.Expr) -> A.Expr:
        while True:
            if self.check(TokenKind.OP, "<") and self._type_args_ahead():
                self._skip_type_args()
                self._note_once("generics", "W6002",
                                "generic type arguments erased", node.span)
                continue
            node = super()._parse_postfix_tail(node)
            if self.check(TokenKind.OP, "!"):
                self.next()
                self._note_once("nonnull", "W6003",
                                "non-null assertion '!' erased", node.span)
                continue
            if self.current.kind is TokenKind.IDENT and \
                    self.current.value in ("as", "satisfies"):
                self.next()
                self._ts_type()
                self._note_once("cast", "W6004",
                                "'as' type cast erased", node.span)
                continue
            break
        return node

    def _type_args_ahead(self) -> bool:
        """True when the upcoming ``<`` starts type arguments (a ``(` follows)."""
        depth = 1
        j = self.i + 1
        while j < len(self.toks):
            t = self.toks[j]
            if t.kind is TokenKind.OP and t.value == "<":
                depth += 1
            elif t.kind is TokenKind.OP and t.value == ">":
                depth -= 1
            elif t.kind is TokenKind.OP and t.value == ">>":
                depth -= 2
            elif t.kind is TokenKind.OP and t.value in (">=", ">>=", ">>>"):
                return False
            elif t.kind in (TokenKind.NEWLINE,):
                pass
            elif depth == 0:
                return t.kind is TokenKind.PUNCT and t.value == "("
            if depth <= 0:
                return False
            j += 1
        return False

    def _skip_type_args(self) -> None:
        self.expect(TokenKind.OP, "<")
        depth = 1
        while not self.at_eof and depth:
            if self.check(TokenKind.OP, "<"):
                depth += 1
                self.next()
            elif self.check(TokenKind.OP, ">"):
                depth -= 1
                self.next()
            elif self.check(TokenKind.OP, ">>"):
                depth -= 2
                self.next()
            elif self.check(TokenKind.OP, ">>>"):
                depth -= 3
                self.next()
            else:
                self.next()

    # --------------------------------------------------------------- types
    def _ts_type_expr(self) -> Optional[A.Expr]:
        """Parse a type after ':' (the colon is consumed here)."""
        self.expect(TokenKind.OP, ":")
        return self._ts_type()

    def _ts_type(self) -> Optional[A.Expr]:
        tok = self.current
        # object type literal
        if self.check(TokenKind.PUNCT, "{"):
            self._skip_braces()
            self.d.warning("W6009", "object type literal simplified to 'object'",
                           tok.span)
            return A.Name("object", span=tok.span)
        # function type: (a: T) => U
        if self.check(TokenKind.PUNCT, "("):
            depth = 0
            while not self.at_eof:
                if self.check(TokenKind.PUNCT, "("):
                    depth += 1
                elif self.check(TokenKind.PUNCT, ")"):
                    depth -= 1
                    if depth == 0:
                        self.next()
                        break
                self.next()
            if self.check(TokenKind.OP, "=>"):
                self.next()
                self._ts_type()
            return A.Name("func", span=tok.span)
        if tok.kind is TokenKind.IDENT and tok.value == "typeof":
            self.next()
            if self.current.kind is TokenKind.IDENT:
                self.next()
            return A.Name("object", span=tok.span)
        if tok.kind in (TokenKind.STRING, TokenKind.NUMBER):
            self.next()
            return A.Name("any", span=tok.span)
        if tok.kind is TokenKind.KEYWORD and tok.value in ("true", "false"):
            self.next()
            return A.Name("bool", span=tok.span)
        if tok.kind is TokenKind.KEYWORD and tok.value == "null":
            self.next()
            return A.Name("null", span=tok.span)
        if self.check(TokenKind.OP, "new"):
            self.next()
            return self._ts_type()
        # identifier / dotted name / generic instantiation
        if tok.kind in (TokenKind.IDENT, TokenKind.KEYWORD) or (
                tok.kind is TokenKind.KEYWORD):
            parts: List[str] = [self.next().value]
            while self.check(TokenKind.OP, ".") and \
                    self.peek(1).kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                self.next()
                parts.append(self.next().value)
            if self.check(TokenKind.OP, "<"):
                self._skip_type_args()
            # array suffix
            array_depth = 0
            while self.check(TokenKind.PUNCT, "[") and self.peek(1).kind is TokenKind.PUNCT \
                    and self.peek(1).value == "]":
                self.next()
                self.next()
                array_depth += 1
            name = parts[-1] if len(parts) == 1 else ".".join(parts)
            base = A.Name("list" if array_depth else name, span=tok.span)
            # unions / intersections: keep the first member
            if self.check(TokenKind.OP, "|") or self.check(TokenKind.OP, "&"):
                self.d.warning("W6010", "union/intersection type simplified to its "
                                        "first member", tok.span)
                while self.check(TokenKind.OP, "|") or self.check(TokenKind.OP, "&"):
                    self.next()
                    self._ts_type_member()
            return base
        # unexpected token in type position: bail out gracefully
        return None

    def _ts_type_member(self) -> None:
        """Skip one member of a union/intersection without building it."""
        if self.check(TokenKind.PUNCT, "{"):
            self._skip_braces()
            return
        if self.check(TokenKind.PUNCT, "("):
            depth = 0
            while not self.at_eof:
                if self.check(TokenKind.PUNCT, "("):
                    depth += 1
                elif self.check(TokenKind.PUNCT, ")"):
                    depth -= 1
                    if depth == 0:
                        self.next()
                        break
                self.next()
            if self.check(TokenKind.OP, "=>"):
                self.next()
                self._ts_type()
            return
        if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD,
                                 TokenKind.STRING, TokenKind.NUMBER):
            self.next()
            while self.check(TokenKind.OP, ".") and \
                    self.peek(1).kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                self.next()
                self.next()
            if self.check(TokenKind.OP, "<"):
                self._skip_type_args()
            while self.check(TokenKind.PUNCT, "[") and \
                    self.peek(1).kind is TokenKind.PUNCT and self.peek(1).value == "]":
                self.next()
                self.next()
            return
        self.next()

    def _note_once(self, key, code, msg, span=None, hint=None):
        if not hasattr(self, "_warned"):
            self._warned = set()
        if key not in self._warned:
            self._warned.add(key)
            self.d.warning(code, msg, span, hint)

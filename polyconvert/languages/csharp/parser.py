"""C# parser: Java core plus using/namespace, properties, `=>` members."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ast_nodes as A
from polyconvert.core.tokens import TokenKind
from polyconvert.languages.java.parser import (
    JavaParser, _TYPE_KEYWORDS, _BIN_PREC, _ASSIGN_OPS, _UNARY_OPS,
    _TYPE_DECLS, _num_value,
)

_MODIFIERS = frozenset("""
public private protected internal static readonly const virtual abstract
override sealed partial async unsafe extern new params out ref in yield
where get set event required init file scoped
""".split()) - {"file", "scoped"}


class CSharpParser(JavaParser):
    def __init__(self, tokens, filename, diagnostics):
        super().__init__(tokens, filename, diagnostics)

    # ------------------------------------------------------------ modules
    def parse_module(self) -> A.Module:
        stmts: List[A.Stmt] = []
        while not self.at_eof:
            tok = self.current
            if tok.kind in (TokenKind.COMMENT, TokenKind.NEWLINE):
                self.next()
                continue
            if self.check(TokenKind.KEYWORD, "using"):
                stmts.extend(self._cs_using())
                continue
            if self.check(TokenKind.KEYWORD, "namespace"):
                stmts.extend(self._cs_namespace())
                continue
            before_i = self.i
            try:
                s = self.parse_statement()
            except Exception as exc:  # noqa: BLE001
                from polyconvert.core.parser import ParseAbort
                raise ParseAbort(f"internal parse error: {exc}") from exc
            if s:
                stmts.extend(s if isinstance(s, list) else [s])
            if self.i == before_i:
                self.next()
        mod = A.Module(stmts)
        mod.comments = list(self.pending_comments)
        return mod

    def _cs_using(self) -> List[A.Stmt]:
        span = self.current.span
        self.next()  # 'using'
        if self.accept_value("static"):
            self.d.warning("W7401", "using static converted to a plain import",
                           span)
        if self.check(TokenKind.KEYWORD, "namespace") or \
                self.check(TokenKind.IDENT, "namespace"):
            # using namespace X;  (C# 10) — skip
            self.next()
            self._qualified_name()
            self.accept_value(";")
            return []
        # using var x = expr;  (using declaration)
        if self.check(TokenKind.KEYWORD, "var") or (
                self.check(TokenKind.IDENT) and self.peek(1)
                and self.peek(1).kind is TokenKind.IDENT):
            self.d.warning("W7402", "using declaration: disposal is not "
                                    "preserved in the target", span)
            return self._parse_local_decl()
        parts: List[str] = []
        while self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
            parts.append(self.next().value)
            if not self.accept_value("."):
                break
        self.accept_value(";")
        if not parts:
            return []
        if len(parts) == 1:
            return [A.Import(None, [(parts[0], None)], 0,
                             raw=f"using {parts[0]}", span=span)]
        return [A.Import(".".join(parts[:-1]), [(parts[-1], None)], 0,
                         raw=f"using {'.'.join(parts)}", span=span)]

    def _cs_namespace(self) -> List[A.Stmt]:
        span = self.current.span
        self.next()  # 'namespace'
        name = self._qualified_name()
        self.d.warning("W7403", f"namespace {name} dropped (no equivalent "
                                "in the target)", span)
        if self.check(TokenKind.PUNCT, "{"):
            return self._parse_block()
        self.accept_value(";")
        return []

    # ------------------------------------------------------- declarations
    def _type_decl(self, kind: str) -> List[A.Stmt]:
        # C#: single ':' list of base types (classes, interfaces, structs)
        decorators = self._annotations()
        modifiers = self._modifiers() | self._pending_modifiers
        self._pending_modifiers = set()
        if self.current.kind is TokenKind.KEYWORD and self.current.value in _TYPE_DECLS:
            kind = self.next().value
        else:
            self.next()
        name_tok = self.expect(TokenKind.IDENT, what=f"{kind} name")
        if kind == "record":
            if self.check(TokenKind.PUNCT, "("):
                self._skip_parens()
            if self.check(TokenKind.IDENT) and self.current.value == "with":
                self.next()
        bases: List[A.Expr] = []
        interfaces: List[A.Expr] = []
        if self.check(TokenKind.OP, ":"):
            self.next()
            while True:
                if self.check(TokenKind.IDENT, "where"):
                    # generic constraints
                    self.next()
                    self._qualified_name()
                    if self.check(TokenKind.OP, ":"):
                        self.next()
                        while True:
                            self._qualified_name()
                            if not self.accept_value(","):
                                break
                    continue
                if self.check(TokenKind.OP, "<"):
                    self._skip_generics()
                    continue
                bases.append(A.Name(self._qualified_name()))
                if not self.accept_value(","):
                    break
        self.skip_newlines()
        if self.check(TokenKind.PUNCT, "{"):
            body = self._parse_class_body(name_tok.value, kind)
        else:
            body = []
            self.d.unsupported("U7401", f"{kind} without a body is not "
                               "supported", self.current.span, construct=kind)
        decl = A.ClassDef(
            name=name_tok.value,
            bases=bases,
            interfaces=interfaces,
            body=body,
            kind=kind if kind != "record" else "class",
            is_abstract=("abstract" in modifiers) or kind == "interface",
            visibility=next((m for m in ("public", "private", "protected",
                                         "internal") if m in modifiers), None),
            span=name_tok.span,
        )
        decl.decorators = decorators
        if kind == "record":
            self.d.warning("W7404", "record converted to a class (value "
                                    "semantics and with-expressions dropped)",
                           name_tok.span)
        if kind == "struct":
            self.d.warning("W7405", "struct kept as a class-like type "
                                    "(value semantics dropped)", name_tok.span)
        return [decl]

    def _parse_member(self, class_name: str, cls_kind: str = "class") -> List[A.Stmt]:
        if (self.check(TokenKind.NEWLINE) or self.check(TokenKind.COMMENT)
                or self.check(TokenKind.PUNCT, ";")):
            self.next()
            return []
        if (self.current.kind is TokenKind.KEYWORD
                and self.current.value in _TYPE_DECLS):
            return getattr(self, f"_kw_{self.current.value}")()
        decorators = self._annotations()
        modifiers = self._modifiers()
        if self.check(TokenKind.PUNCT, "{"):
            # property / indexer / event accessor block? (initializer block)
            return self._cs_property_after_modifiers(
                class_name, modifiers, decorators,
                type_ann=None, name_tok=None)
        if (self.check(TokenKind.IDENT) and self.current.value == class_name
                and self.peek(1) and self.peek(1).kind is TokenKind.PUNCT
                and self.peek(1).value == "("):
            ctor_name = self.next().value
            return self._parse_method(ctor_name, "void", modifiers, decorators,
                                      ctor=True)
        type_ann = self._try_parse_type()
        if type_ann is None and self.check(TokenKind.KEYWORD, "void"):
            self.next()
            type_ann = "void"
        if type_ann is None:
            if self.current.kind is TokenKind.KEYWORD and \
                    self.current.value in _TYPE_DECLS:
                return getattr(self, f"_kw_{self.current.value}")()
            if self.check(TokenKind.KEYWORD, "event"):
                return self._cs_event(modifiers, decorators)
            self.d.unsupported("U7402", "unrecognised class member",
                               self.current.span,
                               construct=str(self.current.value))
            self._skip_member()
            return []
        if not self.check(TokenKind.IDENT):
            # explicit interface implementation: Type.Name(...)
            if self.check(TokenKind.IDENT) or self.check(TokenKind.OP, "."):
                pass
            self.d.unsupported("U7403", "expected member name", self.current.span,
                               construct=str(self.current.value))
            self._skip_member()
            return []
        name_tok = self.next()
        # expression-bodied property: Type Name => expr;
        if self.check(TokenKind.OP, "=>"):
            self.next()
            value = self.parse_expr()
            self._skip_semicolon()
            self.d.warning("W7406", "expression-bodied property converted to "
                                    "a field", name_tok.span)
            out = [A.VarDecl(A.Name(name_tok.value), value, kind="field",
                             annotation=A.Name(type_ann) if type_ann else None,
                             modifiers=sorted(modifiers),
                             span=name_tok.span)]
            for d in decorators:
                out[0].decorators = list(getattr(out[0], "decorators", None)
                                         or []) + [d]
            return out
        # property with accessors: Type Name { get; set; }
        if self.check(TokenKind.PUNCT, "{") and self._property_block_ahead():
            return self._cs_property_after_modifiers(
                class_name, modifiers, decorators, type_ann, name_tok)
        if self.check(TokenKind.PUNCT, "("):
            return self._parse_method(name_tok.value, type_ann, modifiers,
                                      decorators)
        # field(s)
        out: List[A.Stmt] = []
        while True:
            while self.check(TokenKind.PUNCT, "[") and self.peek(1) and \
                    self.peek(1).kind is TokenKind.PUNCT and \
                    self.peek(1).value == "]":
                self.next()
                self.next()
                type_ann = (type_ann + "[]" if type_ann else "[]")
            value: Optional[A.Expr] = None
            if self.accept_value("="):
                value = self.parse_expr()
            out.append(A.VarDecl(A.Name(name_tok.value), value, kind="field",
                                 annotation=A.Name(type_ann) if type_ann else None,
                                 modifiers=sorted(modifiers),
                                 span=name_tok.span))
            if self.accept_value(","):
                name_tok = self.expect(TokenKind.IDENT, what="field name")
                continue
            break
        if not self.check(TokenKind.PUNCT, ";"):
            self.d.unsupported("U7404", "malformed field declaration",
                               self.current.span, construct="field")
            self._skip_member()
        else:
            self.next()
        for d in decorators:
            out[0].decorators = list(getattr(out[0], "decorators", None) or []) + [d]
        return out

    def _property_block_ahead(self) -> bool:
        """``{ get ... }`` / ``{ set ... }`` after a member name."""
        save = self.i
        try:
            if not self.check(TokenKind.PUNCT, "{"):
                return False
            self.next()
            depth = 1
            saw_accessor = False
            while not self.at_eof and depth:
                t = self.current
                if t.kind is TokenKind.PUNCT and t.value == "{":
                    depth += 1
                elif t.kind is TokenKind.PUNCT and t.value == "}":
                    depth -= 1
                    if depth == 0:
                        break
                elif depth == 1 and t.kind is TokenKind.KEYWORD and \
                        t.value in ("get", "set", "init", "add", "remove"):
                    saw_accessor = True
                self.next()
            return saw_accessor
        finally:
            self.i = save

    def _cs_property_after_modifiers(self, class_name, modifiers, decorators,
                                     type_ann, name_tok) -> List[A.Stmt]:
        if name_tok is None:
            # initializer-looking block without a name: skip it
            self.d.unsupported("U7405", "unrecognised property block",
                               self.current.span, construct="property")
            self._skip_member()
            return []
        self.next()  # '{'
        init_value: Optional[A.Expr] = None
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            if self.check_any_kw("get", "set", "init"):
                acc = self.next().value
                if self.check(TokenKind.PUNCT, "{"):
                    self._skip_braces()
                elif self.check(TokenKind.OP, "=>"):
                    self.next()
                    self.parse_expr()
                    self.accept_value(";")
                else:
                    self.accept_value(";")
                if acc == "get" and self.check(TokenKind.OP, "="):
                    # field-like initializer inside accessor (C# 6+)
                    self.next()
                    init_value = self.parse_expr()
                    self.accept_value(";")
                continue
            if self.check(TokenKind.KEYWORD, "add") or \
                    self.check(TokenKind.KEYWORD, "remove"):
                self.next()
                if self.check(TokenKind.PUNCT, "{"):
                    self._skip_braces()
                else:
                    self._skip_semicolon()
                continue
            self.next()
        self.expect(TokenKind.PUNCT, "}")
        self.accept_value(";")
        self.d.warning("W7407", "property accessors dropped; kept as a field "
                                "(get/set behaviour is not modelled)",
                       name_tok.span)
        out: List[A.Stmt] = [A.VarDecl(
            A.Name(name_tok.value), init_value, kind="field",
            annotation=A.Name(type_ann) if type_ann else None,
            modifiers=sorted(modifiers), span=name_tok.span)]
        for d in decorators:
            out[0].decorators = list(getattr(out[0], "decorators", None) or []) + [d]
        return out

    def check_any_kw(self, *values: str) -> bool:
        return (self.current.kind is TokenKind.KEYWORD
                and self.current.value in values)

    def _cs_event(self, modifiers, decorators) -> List[A.Stmt]:
        span = self.current.span
        self.next()  # 'event'
        t = self._try_parse_type()
        if not self.check(TokenKind.IDENT):
            self._skip_member()
            return []
        name = self.next().value
        self._skip_semicolon()
        self.d.unsupported("U7406", "event declarations are not supported",
                           span, construct="event")
        return []

    # ---------------------------------------------------------- modifiers
    def _modifiers(self) -> set:
        out = set()
        while self.current.kind is TokenKind.KEYWORD and \
                self.current.value in _MODIFIERS:
            out.add(self.next().value)
        return out

    # ------------------------------------------------------------- method
    def _parse_method(self, name, type_ann, modifiers, decorators,
                      ctor: bool = False) -> List[A.Stmt]:
        out = super()._parse_method(name, type_ann, modifiers, decorators,
                                    ctor=ctor)
        return out

    # ---------------------------------------------------------- statements
    def _kw_using(self) -> List[A.Stmt]:
        return self._cs_using()

    def _kw_namespace(self) -> List[A.Stmt]:
        return self._cs_namespace()

    def _kw_foreach(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(")
        target: Optional[A.Expr] = None
        if self.check(TokenKind.KEYWORD, "var"):
            self.next()
            if self.check(TokenKind.IDENT):
                target = A.Name(self.next().value)
        else:
            t = self._try_parse_type()
            if self.check(TokenKind.IDENT):
                target = A.Name(self.next().value)
        if not self.check(TokenKind.KEYWORD, "in"):
            self.d.error("E7401", "expected 'in' in foreach", self.current.span)
        self.next()
        iter_ = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")")
        self.skip_newlines()
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        if target is None:
            target = A.Name("_item")
        return [A.For(target, iter_, body, span=span)]

    def _kw_await(self) -> List[A.Stmt]:
        span = self.next().span
        e = self.parse_expr()
        self.d.warning("W7408", "await lowered to its inner expression; "
                                "async semantics are not preserved", span)
        return [A.ExprStmt(A.AwaitExpr(e, span=span), span=span)]

    def _kw_yield(self) -> List[A.Stmt]:
        span = self.next().span
        if self.accept_value("return"):
            value = self.parse_expr() if not self.check(TokenKind.PUNCT, ";") \
                else None
            self._skip_semicolon()
            self.d.warning("W7409", "yield return converted to return",
                           span)
            return [A.Return(value, span=span)]
        self._skip_semicolon()
        self.d.warning("W7410", "bare yield dropped", span)
        return []

    def _kw_lock(self) -> List[A.Stmt]:
        span = self.next().span
        if self.check(TokenKind.PUNCT, "("):
            self._skip_parens()
        self.d.warning("W7411", "lock block: mutual exclusion is not "
                                "preserved in the target", span)
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        return body

    def _kw_checked(self) -> List[A.Stmt]:
        self.next()
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        return body

    def _kw_unchecked(self) -> List[A.Stmt]:
        return self._kw_checked()

    def _kw_fixed(self) -> List[A.Stmt]:
        span = self.next().span
        if self.check(TokenKind.PUNCT, "("):
            self._skip_parens()
        self.d.unsupported("U7407", "fixed statement (unsafe pointers) is "
                           "not supported", span, construct="fixed")
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        return body

    def _kw_delegate(self) -> List[A.Stmt]:
        span = self.next().span
        self.d.unsupported("U7408", "delegate declarations are not supported",
                           span, construct="delegate")
        # skip: [modifiers] delegate ret Name(params);
        while not self.at_eof and not self.check(TokenKind.PUNCT, ";"):
            if self.check(TokenKind.PUNCT, "{"):
                self._skip_braces()
                return []
            self.next()
        self.accept_value(";")
        return []

    def _kw_event(self) -> List[A.Stmt]:
        return self._cs_event(set(), [])

    def _kw_operator(self) -> List[A.Stmt]:
        span = self.next().span
        self.d.unsupported("U7409", "operator overloads are not supported",
                           span, construct="operator")
        while not self.at_eof and not self.check(TokenKind.PUNCT, "{"):
            self.next()
        if self.check(TokenKind.PUNCT, "{"):
            self._skip_braces()
        return []

    def _kw_is(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    # C# type words double as local-declaration starts
    def _kw_string(self): return self._typed_stmt()
    def _kw_object(self): return self._typed_stmt()
    def _kw_bool(self): return self._typed_stmt()
    def _kw_decimal(self): return self._typed_stmt()
    def _kw_uint(self): return self._typed_stmt()
    def _kw_ulong(self): return self._typed_stmt()
    def _kw_ushort(self): return self._typed_stmt()
    def _kw_sbyte(self): return self._typed_stmt()
    def _kw_as(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_in(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_out(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_ref(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_base(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_this(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    # ------------------------------------------------------ string holes
    def _java_string(self, tok) -> A.Expr:
        text = tok.value
        if text.startswith('$"') or text.startswith('$@"') or \
                text.startswith('@$"'):
            return self._interp_string(tok, text)
        if text.startswith('@"'):
            inner = text[2:-1] if text.endswith('"') else text[2:]
            inner = inner.replace('""', '"')
            return A.Str([inner], span=tok.span)
        return super()._java_string(tok)

    def _interp_string(self, tok, text: str) -> A.Expr:
        # strip prefixes: $", @$", $@"
        body = text
        for prefix in ('$@"', '@$"', '$"'):
            if body.startswith(prefix):
                body = body[len(prefix) - 1:]  # keep opening quote handling
                break
        if body.startswith('"'):
            body = body[1:]
        if body.endswith('"'):
            body = body[:-1]
        verbatim = '@' in text[:3]
        parts: List = []
        buf: List[str] = []
        i = 0
        while i < len(body):
            ch = body[i]
            if verbatim and ch == '"' and i + 1 < len(body) and body[i + 1] == '"':
                buf.append('"')
                i += 2
                continue
            if not verbatim and ch == "\\" and i + 1 < len(body):
                n = body[i + 1]
                mapping = {"n": "\n", "t": "\t", "r": "\r", '"': '"',
                           "\\": "\\", "0": "\0"}
                buf.append(mapping.get(n, n))
                i += 2
                continue
            if ch == "{" and i + 1 < len(body) and body[i + 1] == "{":
                buf.append("{")
                i += 2
                continue
            if ch == "}" and i + 1 < len(body) and body[i + 1] == "}":
                buf.append("}")
                i += 2
                continue
            if ch == "{":
                # find matching close brace
                depth = 1
                j = i + 1
                while j < len(body) and depth:
                    if body[j] == "{":
                        depth += 1
                    elif body[j] == "}":
                        depth -= 1
                    j += 1
                hole = body[i + 1:j - 1] if depth == 0 else body[i + 1:]
                # format specifier after ':'
                fmt = ""
                if ":" in hole:
                    # naive: top-level ':' only
                    d = 0
                    for k, c in enumerate(hole):
                        if c in "([{":
                            d += 1
                        elif c in ")]}":
                            d -= 1
                        elif c == ":" and d == 0:
                            hole, fmt = hole[:k], hole[k + 1:]
                            break
                if buf:
                    parts.append("".join(buf))
                    buf = []
                expr = self._parse_hole(hole, tok)
                parts.append(expr)
                if fmt:
                    self.d.warning("W7412", f"format specifier ':{fmt}' kept "
                                            "as text", tok.span)
                    parts.append("{" + fmt + "}")
                i = j
                continue
            buf.append(ch)
            i += 1
        if buf or not parts:
            parts.append("".join(buf))
        return A.Str(parts, span=tok.span)

    def _parse_hole(self, code: str, tok) -> A.Expr:
        from polyconvert.core.diagnostics import DiagnosticBag
        from polyconvert.languages.csharp.lexer import CSharpLexer
        try:
            bag = DiagnosticBag()
            toks = CSharpLexer(code, self.filename, bag).run()
            sub = CSharpParser(toks, self.filename, bag)
            expr = sub.parse_expr()
            for w in bag.warnings:
                self.d.warning(w.code, w.message, tok.span)
            for e in bag.errors:
                self.d.error(e.code, e.message, tok.span)
            return expr
        except Exception as exc:  # noqa: BLE001
            self.d.warning("W7413", f"interpolation hole not parsed "
                                    f"({exc}); kept as text", tok.span)
            return A.Name("<hole>", span=tok.span)

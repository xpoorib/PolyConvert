"""Java parser: classes, methods, control flow -> shared AST.

Types are carried as strings on annotations (erased for other targets);
generics are skipped with a warning.  Unsupported Java constructs are
reported through the diagnostics bag (U73xx / W73xx).
"""

from __future__ import annotations

from typing import List, Optional, Tuple

from polyconvert.core import ast_nodes as A
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.parser import ParseAbort, ParserBase
from polyconvert.core.tokens import Token, TokenKind

_TYPE_KEYWORDS = frozenset(
    "int long short byte float double boolean char void var".split())
# C#-specific type words (the Java lexer never emits these as KEYWORD, so
# checking them here is harmless for Java and required for the C# parser)
_CS_TYPE_KEYWORDS = frozenset(
    "string object bool decimal uint ulong ushort sbyte".split())
_ALL_TYPE_KEYWORDS = _TYPE_KEYWORDS | _CS_TYPE_KEYWORDS
_MODIFIERS = frozenset(
    "public private protected static final abstract synchronized native "
    "transient volatile default strictfp".split())
_TYPE_DECLS = ("class", "interface", "enum", "record")
_ASSIGN_OPS = frozenset({
    "=", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=", ">>>="})

_BIN_PREC = [
    ["||"], ["&&"], ["|"], ["^"], ["&"],
    ["==", "!="],
    ["<", ">", "<=", ">=", "instanceof", "is", "as"],
    ["<<", ">>", ">>>"],
    ["+", "-"],
    ["*", "/", "%"],
]
_UNARY_OPS = {"!", "~", "-", "+", "++", "--"}


def _num_value(text: str):
    """Java numeric literal -> python int/float (suffixes and separators dropped)."""
    t = text.replace("_", "")
    while t and t[-1] in "lLfFdD":
        t = t[:-1]
    try:
        if t[:2].lower() in ("0x", "0b", "0o"):
            return int(t, 0)
        if any(c in t for c in ".eE") and not t[:2].lower() == "0x":
            return float(t)
        return int(t)
    except ValueError:
        try:
            return float(t)
        except ValueError:
            return 0


class JavaParser(ParserBase):
    def __init__(self, tokens, filename: Optional[str], diagnostics: DiagnosticBag):
        super().__init__(tokens, filename, diagnostics)
        self._fn_stack: List[set] = [set()]
        self._class_stack: List[Optional[str]] = [None]
        self._pending_modifiers: set = set()

    def _expect_name(self, what: str = "name") -> Token:
        tok = self.current
        if tok.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
            return self.next()
        self.fail(f"expected {what}", tok.span, code="E7315")
        raise AssertionError("unreachable")

    def _expect_comma(self) -> None:
        if not (self.check(TokenKind.PUNCT, ",") or self.check(TokenKind.OP, ",")):
            self.fail("expected ','", self.current.span, code="E7316")
        self.next()

    # ------------------------------------------------------------- module
    def parse_module(self) -> A.Module:
        stmts: List[A.Stmt] = []
        while not self.at_eof:
            tok = self.current
            if tok.kind is TokenKind.COMMENT:
                self.next()
                continue
            if tok.kind is TokenKind.NEWLINE:
                self.next()
                continue
            if self.check(TokenKind.KEYWORD, "package"):
                self._kw_package()
                continue
            if self.check(TokenKind.KEYWORD, "import"):
                stmts.extend(self._parse_import())
                continue
            before_i = self.i
            try:
                s = self.parse_statement()
            except ParseAbort:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ParseAbort(f"internal parse error: {exc}") from exc
            if s:
                stmts.extend(s if isinstance(s, list) else [s])
            if self.i == before_i:
                self.next()
        mod = A.Module(stmts)
        mod.comments = list(self.pending_comments)
        return mod

    def _kw_package(self) -> None:
        span = self.current.span
        self.next()
        parts: List[str] = []
        while self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
            parts.append(self.next().value)
            if not self.accept_value("."):
                break
        self.d.warning("W7312", f"package {'.'.join(parts)} has no equivalent "
                                "in the target and is dropped", span)
        self.accept_value(";")

    def _parse_import(self) -> List[A.Stmt]:
        span = self.current.span
        self.next()  # 'import'
        static = self.accept_value("static")
        parts: List[str] = []
        wildcard = False
        while True:
            if self.check(TokenKind.OP, "*"):
                self.next()
                wildcard = True
                break
            if self.current.kind not in (TokenKind.IDENT, TokenKind.KEYWORD):
                break
            parts.append(self.next().value)
            if not self.accept_value("."):
                break
        self.accept_value(";")
        if not parts:
            return []
        if static:
            self.d.warning("W7313", "static import converted to a plain import",
                           span)
        if wildcard:
            module = ".".join(parts[:-1]) if len(parts) > 1 else None
            names = [("*", None)]
            raw = f"import {'.'.join(parts)}.*"
            return [A.Import(module if len(parts) > 1 else ".".join(parts),
                             names if module else [("*", None)],
                             0, raw=raw, span=span)]
        if len(parts) == 1:
            return [A.Import(None, [(parts[0], None)], 0,
                             raw=f"import {parts[0]}", span=span)]
        module = ".".join(parts[:-1])
        return [A.Import(module, [(parts[-1], None)], 0,
                         raw=f"import {module}.{parts[-1]}", span=span)]

    # ---------------------------------------------------------- statements
    def parse_statement(self) -> List[A.Stmt]:
        tok = self.current
        if tok.kind in (TokenKind.COMMENT, TokenKind.NEWLINE):
            self.next()
            return []
        if self.check(TokenKind.PUNCT, "{"):
            return self._parse_block()
        if tok.kind is TokenKind.KEYWORD:
            handler = getattr(self, f"_kw_{tok.value}", None)
            if handler is not None:
                return handler()
            if tok.value in _MODIFIERS:
                return self._modifier_stmt()
        if tok.kind is TokenKind.OP and tok.value == "@":
            return self._parse_annotated()
        if self.check(TokenKind.PUNCT, ";"):
            self.next()
            return []
        if self._is_type_start():
            return self._parse_local_decl()
        return self._parse_expr_stmt()

    def _parse_block(self) -> List[A.Stmt]:
        self.expect(TokenKind.PUNCT, "{")
        out: List[A.Stmt] = []
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            before_i = self.i
            try:
                s = self.parse_statement()
            except ParseAbort:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ParseAbort(f"internal parse error: {exc}") from exc
            if s:
                out.extend(s if isinstance(s, list) else [s])
            if self.i == before_i:
                self.next()
        self.expect(TokenKind.PUNCT, "}")
        return out

    def _parse_annotated(self) -> List[A.Stmt]:
        decorators = self._annotations()
        if self.check(TokenKind.PUNCT, ";"):
            self.next()
            return []
        s = self.parse_statement()
        for d in decorators:
            targets = s if isinstance(s, list) else [s]
            for one in targets:
                one.decorators = list(getattr(one, "decorators", None) or []) + [d]
        return s if isinstance(s, list) else [s]

    def _annotations(self) -> List[A.Expr]:
        out: List[A.Expr] = []
        while self.check(TokenKind.OP, "@"):
            span = self.next().span
            name = self._qualified_name()
            args: List[A.Expr] = []
            kwargs: List[Tuple[str, A.Expr]] = []
            if self.check(TokenKind.PUNCT, "("):
                self.next()
                first = True
                while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                    if not first:
                        self._expect_comma()
                    first = False
                    if self.at_eof or self.check(TokenKind.PUNCT, ")"):
                        break
                    kw: Optional[str] = None
                    if (self.check(TokenKind.IDENT)
                            and self.peek(1)
                            and self.peek(1).kind is TokenKind.OP
                            and self.peek(1).value == "="):
                        kw = self.next().value
                        self.next()
                    val = self.parse_expr()
                    if kw is not None:
                        kwargs.append((kw, val))
                    else:
                        args.append(val)
                self.expect(TokenKind.PUNCT, ")")
            call = A.Call(A.Name(name), args, kwargs, span=span)
            out.append(call)
            self.skip_newlines()
        return out

    # ------------------------------------------------------- declarations
    def _kw_class(self) -> List[A.Stmt]:
        return self._type_decl("class")

    def _kw_interface(self) -> List[A.Stmt]:
        return self._type_decl("interface")

    def _kw_enum(self) -> List[A.Stmt]:
        return self._type_decl("enum")

    def _kw_record(self) -> List[A.Stmt]:
        return self._type_decl("record")

    def _modifier_stmt(self) -> List[A.Stmt]:
        mods = self._modifiers()
        self._pending_modifiers |= mods
        self.skip_newlines()
        if self.current.kind is TokenKind.KEYWORD and self.current.value in _TYPE_DECLS:
            return getattr(self, f"_kw_{self.current.value}")()
        # modifier + local declaration (e.g. final int x = 1)
        return self._parse_local_decl()

    def _type_decl(self, kind: str) -> List[A.Stmt]:
        decorators = self._annotations()
        modifiers = self._modifiers() | self._pending_modifiers
        self._pending_modifiers = set()
        if self.current.kind is TokenKind.KEYWORD and self.current.value in _TYPE_DECLS:
            kind = self.next().value
        else:
            self.next()  # consume the decl keyword
        name_tok = self.expect(TokenKind.IDENT, what=f"{kind} name")
        if kind == "record" and self.check(TokenKind.PUNCT, "("):
            self._skip_parens()  # record components
        bases: List[A.Expr] = []
        interfaces: List[A.Expr] = []
        if kind in ("class", "interface"):
            self._skip_type_params()
            if self.accept_value("extends"):
                while True:
                    bases.append(A.Name(self._qualified_name()))
                    if not self.accept_value(","):
                        break
            if self.accept_value("implements"):
                while True:
                    interfaces.append(A.Name(self._qualified_name()))
                    if not self.accept_value(","):
                        break
            if self.accept_value("permits"):
                self._qualified_name()
        self.skip_newlines()
        if self.check(TokenKind.PUNCT, "{"):
            body = self._parse_class_body(name_tok.value, kind)
        else:
            body = []
            self.d.unsupported("U7301", f"{kind} without a body is not supported",
                               self.current.span, construct=kind)
        decl = A.ClassDef(
            name=name_tok.value,
            bases=bases,
            interfaces=interfaces,
            body=body,
            kind=kind,
            is_abstract=("abstract" in modifiers) or kind == "interface",
            visibility=next((m for m in ("public", "private", "protected")
                             if m in modifiers), None),
            span=name_tok.span,
        )
        decl.decorators = decorators
        return [decl]

    def _parse_class_body(self, class_name: str, cls_kind: str = "class") -> List[A.Stmt]:
        self.expect(TokenKind.PUNCT, "{")
        self._class_stack.append(class_name)
        out: List[A.Stmt] = []
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            before_i = self.i
            s = self._parse_member(class_name, cls_kind)
            if s:
                out.extend(s if isinstance(s, list) else [s])
            if self.i == before_i:
                self.next()
        self.expect(TokenKind.PUNCT, "}")
        self._class_stack.pop()
        return out

    def _parse_member(self, class_name: str, cls_kind: str = "class") -> List[A.Stmt]:
        if (self.check(TokenKind.NEWLINE) or self.check(TokenKind.COMMENT)
                or self.check(TokenKind.PUNCT, ";")):
            self.next()
            return []
        # enum constants: NAME[, NAME...] [;]
        if (cls_kind == "enum" and self.check(TokenKind.IDENT)
                and self.peek(1) and self.peek(1).kind is TokenKind.PUNCT
                and self.peek(1).value in (",", ";", "}")):
            out: List[A.Stmt] = []
            span = self.current.span
            while self.check(TokenKind.IDENT):
                cname = self.next().value
                out.append(A.VarDecl(A.Name(cname), None, kind="field",
                                     annotation=A.Name(class_name), span=span))
                if self.check(TokenKind.PUNCT, "("):
                    self._skip_parens()
                if self.check(TokenKind.PUNCT, "{"):
                    self._skip_braces()
                if self.accept_value(","):
                    continue
                break
            self.accept_value(";")
            self.d.warning("W7326", "enum constants kept as fields of the "
                                    "enum type", span)
            return out
        # nested type (modifiers/annotations collected by _type_decl itself)
        if (self.current.kind is TokenKind.KEYWORD
                and self.current.value in _TYPE_DECLS):
            return getattr(self, f"_kw_{self.current.value}")()
        decorators = self._annotations()
        modifiers = self._modifiers()
        if self.check(TokenKind.PUNCT, "{"):
            # static/instance initializer
            body = self._parse_block()
            for s in body:
                s.decorators = list(getattr(s, "decorators", None) or []) + decorators
            return body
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
            self.d.unsupported("U7302", "unrecognised class member",
                               self.current.span,
                               construct=str(self.current.value))
            self._skip_member()
            return []
        if not self.check(TokenKind.IDENT):
            self.d.unsupported("U7303", "expected member name", self.current.span,
                               construct=str(self.current.value))
            self._skip_member()
            return []
        name_tok = self.next()
        if self.check(TokenKind.PUNCT, "("):
            return self._parse_method(name_tok.value, type_ann, modifiers, decorators)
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
            self.d.unsupported("U7304", "malformed field declaration",
                               self.current.span, construct="field")
            self._skip_member()
        else:
            self.next()
        for d in decorators:
            out[0].decorators = list(getattr(out[0], "decorators", None) or []) + [d]
        return out

    def _skip_member(self) -> None:
        depth = 0
        while not self.at_eof:
            if self.check(TokenKind.PUNCT, "{"):
                depth += 1
            elif self.check(TokenKind.PUNCT, "}"):
                if depth == 0:
                    return
                depth -= 1
            elif self.check(TokenKind.PUNCT, ";") and depth == 0:
                self.next()
                return
            self.next()

    def _parse_method(self, name: str, type_ann: str, modifiers: set,
                      decorators: List[A.Expr], ctor: bool = False) -> List[A.Stmt]:
        self._skip_type_params()  # generic method parameters
        self.expect(TokenKind.PUNCT, "(")
        params: List[A.Param] = []
        while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
            self._modifiers()
            if self.check(TokenKind.KEYWORD, "final"):
                self.next()
            t = self._try_parse_type()
            if self.check(TokenKind.KEYWORD, "this"):
                self.next()
                continue
            if not self.check(TokenKind.IDENT):
                break
            pname = self.next().value
            if self.check(TokenKind.OP, "..."):
                self.next()
                t = (t + "..." if t else "...")
            while self.check(TokenKind.PUNCT, "[") and self.peek(1) and \
                    self.peek(1).kind is TokenKind.PUNCT and \
                    self.peek(1).value == "]":
                self.next()
                self.next()
                t = (t + "[]" if t else "[]")
            default: Optional[A.Expr] = None
            if self.check(TokenKind.OP, "="):
                self.next()
                default = self.parse_expr()
            params.append(A.Param(pname,
                                  annotation=A.Name(t) if t else None,
                                  default=default))
            if not self.accept_value(","):
                break
        self.expect(TokenKind.PUNCT, ")")
        throws: List[str] = []
        if self.accept_value("throws"):
            while True:
                throws.append(self._qualified_name())
                if not self.accept_value(","):
                    break
        # C# generic constraints: where T : class, new()
        while self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD) and \
                self.current.value == "where":
            self.next()
            self._qualified_name()
            if self.accept_value(":"):
                while True:
                    if self.check(TokenKind.IDENT, "new") or \
                            (self.check(TokenKind.KEYWORD, "new")):
                        self.next()
                        if self.check(TokenKind.PUNCT, "("):
                            self._skip_parens()
                    else:
                        self._qualified_name()
                    if not self.accept_value(","):
                        break
            if self.check(TokenKind.IDENT, "where"):
                continue
            break
        body: List[A.Stmt] = []
        self.skip_newlines()
        if self.check(TokenKind.PUNCT, "{"):
            self._fn_stack.append({p.name for p in params})
            body = self._parse_block()
            self._fn_stack.pop()
        elif self.accept_value(";"):
            pass  # abstract / interface method
        else:
            self.d.unsupported("U7305", "method without a body", self.current.span,
                               construct=name)
            self._skip_member()
        if ctor:
            self.d.warning("W7314", f"constructor '{name}' kept as a method "
                                    "of the same name", self.current.span)
        fn = A.FuncDef(
            name=name,
            params=params,
            body=body,
            returns=A.Name(type_ann) if (type_ann and type_ann != "void") else None,
            visibility=next((m for m in ("public", "private", "protected")
                             if m in modifiers), None),
            is_static="static" in modifiers,
            span=self.current.span,
        )
        fn.decorators = list(decorators)
        if "abstract" in modifiers or (not body and type_ann):
            # abstract marker kept via empty body; interface methods too
            pass
        return [fn]

    # ------------------------------------------------------------ keywords
    def _kw_return(self) -> List[A.Stmt]:
        span = self.next().span
        if self.check(TokenKind.PUNCT, ";"):
            self.next()
            return [A.Return(None, span=span)]
        value = self.parse_expr()
        self._skip_semicolon()
        return [A.Return(value, span=span)]

    def _kw_throw(self) -> List[A.Stmt]:
        span = self.next().span
        value = self.parse_expr()
        self._skip_semicolon()
        return [A.Raise(exc=value, span=span)]

    def _kw_if(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(")
        test = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")")
        self.skip_newlines()
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        orelse: List[A.Stmt] = []
        self.skip_newlines()
        if self.accept_value("else"):
            self.skip_newlines()
            orelse = self.parse_statement()
            if not isinstance(orelse, list):
                orelse = [orelse]
        return [A.If(test, body, orelse, span=span)]

    def _kw_while(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(")
        test = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")")
        self.skip_newlines()
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        return [A.While(test, body, span=span)]

    def _kw_do(self) -> List[A.Stmt]:
        span = self.next().span
        self.skip_newlines()
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        self.skip_newlines()
        self.expect_value("while")
        self.expect(TokenKind.PUNCT, "(")
        test = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")")
        self._skip_semicolon()
        return [A.DoWhile(body=body, test=test, span=span)]

    def _kw_for(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(")
        save = self.i
        type_ann = self._try_parse_type()
        if (type_ann is not None and self.check(TokenKind.IDENT)
                and self.peek(1) and self.peek(1).kind is TokenKind.OP
                and self.peek(1).value == ":"):
            name = self.next().value
            self.next()  # ':'
            iter_ = self.parse_expr()
            self.expect(TokenKind.PUNCT, ")")
            self.skip_newlines()
            body = self.parse_statement()
            if not isinstance(body, list):
                body = [body]
            return [A.For(A.Name(name), iter_, body, span=span)]
        self.i = save
        init_stmts: List[A.Stmt] = []
        if not self.check(TokenKind.PUNCT, ";"):
            if (self.check(TokenKind.KEYWORD) and (
                    self.current.value in ("var", "final")
                    or self.current.value in _TYPE_KEYWORDS)) or self._is_type_start():
                init_stmts = self._parse_local_decl(consume_semi=False)
            else:
                e = self.parse_expr()
                init_stmts = [A.ExprStmt(e, span=getattr(e, "span", span))]
        self.expect(TokenKind.PUNCT, ";")
        test: Optional[A.Expr] = None
        if not self.check(TokenKind.PUNCT, ";"):
            test = self.parse_expr()
        self.expect(TokenKind.PUNCT, ";")
        update: Optional[A.Expr] = None
        if not self.check(TokenKind.PUNCT, ")"):
            update = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")")
        self.skip_newlines()
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        init: Optional[A.Stmt] = init_stmts[0] if init_stmts else None
        if len(init_stmts) > 1:
            body = init_stmts[1:] + body
        return [A.ForC(init=init, test=test, update=update, body=body, span=span)]

    def _kw_switch(self) -> List[A.Stmt]:
        span = self.next().span
        self.expect(TokenKind.PUNCT, "(")
        subject = self.parse_expr()
        self.expect(TokenKind.PUNCT, ")")
        self.expect(TokenKind.PUNCT, "{")
        cases: List[A.SwitchCase] = []
        while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
            self.skip_newlines()
            if self.check(TokenKind.PUNCT, "}"):
                break
            if self.accept_value("case"):
                tests: List[A.Expr] = []
                while True:
                    tests.append(self.parse_expr())
                    if self.accept_value(","):
                        continue
                    break
                self._expect_colon()
                body = self._collect_case_body()
                test: Optional[A.Expr] = (tests[0] if len(tests) == 1
                                          else A.TupleExpr(tests))
                cases.append(A.SwitchCase(test, body, span=span))
                continue
            if self.accept_value("default"):
                self._expect_colon()
                body = self._collect_case_body()
                cases.append(A.SwitchCase(None, body, span=span))
                continue
            self.next()
        self.expect(TokenKind.PUNCT, "}")
        return [A.Switch(subject=subject, cases=cases, span=span)]

    def _collect_case_body(self) -> List[A.Stmt]:
        body: List[A.Stmt] = []
        while not self.at_eof and not (
                self.check(TokenKind.KEYWORD, "case")
                or self.check(TokenKind.KEYWORD, "default")
                or self.check(TokenKind.PUNCT, "}")):
            if self.check(TokenKind.OP, ":") or self.check(TokenKind.PUNCT, ":"):
                self.next()
                continue
            s = self.parse_statement()
            if s:
                body.extend(s if isinstance(s, list) else [s])
        return body

    def _expect_colon(self) -> None:
        if not (self.check(TokenKind.OP, ":") or self.check(TokenKind.PUNCT, ":")):
            self.d.error("E7310", "expected ':'", self.current.span)
            return
        self.next()

    def _kw_try(self) -> List[A.Stmt]:
        span = self.next().span
        resources: List[A.Stmt] = []
        if self.check(TokenKind.PUNCT, "("):
            self.next()
            self.d.warning("W7301", "try-with-resources: resources are not "
                                    "closed explicitly after conversion", span)
            while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                resources.extend(self._parse_local_decl(consume_semi=False))
                self.accept_value(";")
            self.expect(TokenKind.PUNCT, ")")
        self.skip_newlines()
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        handlers: List[A.ExceptHandler] = []
        self.skip_newlines()
        while self.accept_value("catch"):
            self.expect(TokenKind.PUNCT, "(")
            self._modifiers()
            types: List[A.Expr] = []
            while True:
                if self.check(TokenKind.KEYWORD, "final"):
                    self.next()
                    continue
                t = self._try_parse_type()
                if t:
                    types.append(A.Name(t))
                if self.accept_value("|"):
                    continue
                break
            ename: Optional[str] = None
            if self.check(TokenKind.IDENT):
                ename = self.next().value
            self.expect(TokenKind.PUNCT, ")")
            self.skip_newlines()
            hbody = self.parse_statement()
            if not isinstance(hbody, list):
                hbody = [hbody]
            handlers.append(A.ExceptHandler(
                type=types[0] if len(types) == 1 else
                     (A.TupleExpr(types) if types else None),
                name=ename, body=hbody, span=span))
            self.skip_newlines()
        finalbody: List[A.Stmt] = []
        if self.accept_value("finally"):
            self.skip_newlines()
            finalbody = self.parse_statement()
            if not isinstance(finalbody, list):
                finalbody = [finalbody]
        if resources:
            body = resources + body
        return [A.Try(body=body, handlers=handlers, finalbody=finalbody, span=span)]

    def _kw_break(self) -> List[A.Stmt]:
        span = self.next().span
        if self.check(TokenKind.IDENT):
            label = self.next().value
            self.d.warning("W7315", f"labeled break '{label}' converted to a "
                                    "plain break", span)
        self._skip_semicolon()
        return [A.Break(span=span)]

    def _kw_continue(self) -> List[A.Stmt]:
        span = self.next().span
        if self.check(TokenKind.IDENT):
            self.next()
            self.d.warning("W7316", "labeled continue converted to a plain "
                                    "continue", span)
        self._skip_semicolon()
        return [A.Continue(span=span)]

    def _kw_assert(self) -> List[A.Stmt]:
        span = self.next().span
        test = self.parse_expr()
        msg: Optional[A.Expr] = None
        if self.accept_value(","):
            msg = self.parse_expr()
        self._skip_semicolon()
        return [A.Assert(test=test, msg=msg, span=span)]

    def _kw_synchronized(self) -> List[A.Stmt]:
        span = self.next().span
        if self.check(TokenKind.PUNCT, "("):
            self._skip_parens()
        self.d.warning("W7317", "synchronized block: mutual exclusion is not "
                                "preserved in the target", span)
        body = self.parse_statement()
        if not isinstance(body, list):
            body = [body]
        return body

    def _kw_var(self) -> List[A.Stmt]:
        return self._parse_local_decl()

    def _kw_final(self) -> List[A.Stmt]:
        if self.peek(1) and self.peek(1).kind is TokenKind.KEYWORD and \
                self.peek(1).value in _TYPE_DECLS:
            return self._modifier_stmt()
        return self._parse_local_decl()

    def _kw_this(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_super(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_true(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_false(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_null(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_new(self) -> List[A.Stmt]:
        return self._parse_expr_stmt()

    def _kw_public(self): return self._modifier_stmt()
    def _kw_private(self): return self._modifier_stmt()
    def _kw_protected(self): return self._modifier_stmt()
    def _kw_static(self): return self._modifier_stmt()
    def _kw_abstract(self): return self._modifier_stmt()
    def _kw_native(self): return self._modifier_stmt()
    def _kw_transient(self): return self._modifier_stmt()
    def _kw_volatile(self): return self._modifier_stmt()
    def _kw_strictfp(self): return self._modifier_stmt()
    def _kw_default(self): return self._modifier_stmt()

    def _kw_int(self): return self._typed_stmt()
    def _kw_long(self): return self._typed_stmt()
    def _kw_short(self): return self._typed_stmt()
    def _kw_byte(self): return self._typed_stmt()
    def _kw_float(self): return self._typed_stmt()
    def _kw_double(self): return self._typed_stmt()
    def _kw_boolean(self): return self._typed_stmt()
    def _kw_char(self): return self._typed_stmt()
    def _kw_void(self): return self._typed_stmt()

    def _typed_stmt(self) -> List[A.Stmt]:
        return self._parse_local_decl()

    def _is_type_start(self) -> bool:
        """True when the statement is a typed declaration.

        Walks the qualified name (and generics) and requires the token
        after it to be a variable name (or an empty ``[]`` suffix), which
        distinguishes ``String s`` from expressions like ``System.out.p``.
        """
        if self.current.kind is not TokenKind.IDENT:
            return False
        i = self.i
        n = len(self.toks)
        # qualified name
        while i < n and self.toks[i].kind is TokenKind.IDENT:
            i += 1
            if i < n and self.toks[i].kind is TokenKind.OP and                     self.toks[i].value == "<":
                depth = 0
                while i < n:
                    t = self.toks[i]
                    if t.kind is TokenKind.OP and t.value == "<":
                        depth += 1
                    elif t.kind is TokenKind.OP and t.value == ">":
                        depth -= 1
                    elif t.kind is TokenKind.OP and t.value == ">>":
                        depth -= 2
                    i += 1
                    if depth <= 0:
                        break
                break
            if i < n and self.toks[i].kind is TokenKind.OP and                     self.toks[i].value == ".":
                i += 1
                continue
            break
        if i >= n:
            return False
        nxt = self.toks[i]
        # array suffixes then the variable name
        while nxt.kind is TokenKind.PUNCT and nxt.value == "[" and                 i + 1 < n and self.toks[i + 1].kind is TokenKind.PUNCT and                 self.toks[i + 1].value == "]":
            i += 2
            if i >= n:
                return False
            nxt = self.toks[i]
        return nxt.kind is TokenKind.IDENT

    def _parse_local_decl(self, consume_semi: bool = True) -> List[A.Stmt]:
        span = self.current.span
        local_mods = self._modifiers()
        if self.check(TokenKind.KEYWORD, "var"):
            self.next()
            type_ann: Optional[str] = None
        else:
            type_ann = self._parse_type_string()
        out: List[A.Stmt] = []
        while True:
            if not self.check(TokenKind.IDENT):
                self.d.error("E7311", "expected variable name", self.current.span)
                break
            name_tok = self.next()
            while self.check(TokenKind.PUNCT, "[") and self.peek(1) and \
                    self.peek(1).kind is TokenKind.PUNCT and \
                    self.peek(1).value == "]":
                self.next()
                self.next()
                type_ann = (type_ann + "[]" if type_ann else "[]")
            value: Optional[A.Expr] = None
            if self.accept_value("="):
                value = self.parse_expr()
            out.append(A.VarDecl(A.Name(name_tok.value), value, kind="local",
                                 annotation=A.Name(type_ann) if type_ann else None,
                                 modifiers=sorted(local_mods),
                                 span=name_tok.span))
            if self.accept_value(","):
                continue
            break
        if consume_semi:
            self._skip_semicolon()
        return out

    def _parse_expr_stmt(self) -> List[A.Stmt]:
        e = self.parse_expr()
        if isinstance(e, A.AssignExpr):
            # statement-level assignment: flatten chained targets
            targets = [e.target]
            value = e.value
            while isinstance(value, A.AssignExpr) and (value.op or "=") == "=":
                targets.append(value.target)
                value = value.value
            self._skip_semicolon()
            return [A.Assign(targets=targets, value=value,
                             op=None if (e.op or "=") == "=" else e.op,
                             span=getattr(e, "span", self.current.span))]
        self._skip_semicolon()
        return [A.ExprStmt(e, span=getattr(e, "span", self.current.span))]

    def _skip_semicolon(self) -> None:
        self.skip_newlines()
        if self.check(TokenKind.PUNCT, ";"):
            self.next()

    # -------------------------------------------------------------- types
    def _modifiers(self) -> set:
        out = set()
        while self.current.kind is TokenKind.KEYWORD and \
                self.current.value in _MODIFIERS:
            out.add(self.next().value)
        return out

    def _try_parse_type(self) -> Optional[str]:
        save = self.i
        t = self._parse_type_string()
        if t is None:
            self.i = save
        return t

    def _parse_type_string(self) -> Optional[str]:
        ids: List[str] = []
        suffixes: List[str] = []
        if self.current.kind is TokenKind.KEYWORD and \
                self.current.value in _ALL_TYPE_KEYWORDS:
            ids.append(self.next().value)
        elif self.current.kind is TokenKind.IDENT:
            ids.append(self.next().value)
            while self.check(TokenKind.OP, "."):
                nxt = self.peek(1)
                if nxt and nxt.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                    self.next()
                    ids.append(self.next().value)
                else:
                    break
        else:
            return None
        if self.check(TokenKind.OP, "<"):
            depth = 0
            while not self.at_eof:
                t = self.current
                if t.kind is TokenKind.OP and t.value == "<":
                    depth += 1
                    ids.append("<")
                elif t.kind is TokenKind.OP and t.value in (">", ">>", ">>>"):
                    depth -= {">": 1, ">>": 2, ">>>": 3}[t.value]
                    ids.append(">" if t.value == ">" else (">" * (len(t.value) - 1)))
                elif t.kind is TokenKind.OP and t.value == ",":
                    ids.append(",")
                elif t.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                    ids.append(t.value)
                self.next()
                if depth <= 0:
                    break
        while True:
            if self.check(TokenKind.PUNCT, "[") and self.peek(1) and \
                    self.peek(1).kind is TokenKind.PUNCT and \
                    self.peek(1).value == "]":
                self.next()
                self.next()
                suffixes.append("[]")
                continue
            if self.check(TokenKind.OP, "..."):
                self.next()
                suffixes.append("...")
                continue
            break
        base = ""
        for part in ids:
            if part in ("<", ">", ","):
                base += part
            elif base and not base.endswith(("<", ">", ",", ".")):
                base += ("." if "<" not in base else "") + part
            else:
                base += part
        for s in suffixes:
            base += s
        return base

    def _skip_generics(self) -> None:
        if not self.check(TokenKind.OP, "<"):
            return
        depth = 0
        while not self.at_eof:
            t = self.current
            if t.kind is TokenKind.OP and t.value == "<":
                depth += 1
            elif t.kind is TokenKind.OP and t.value == ">":
                depth -= 1
            elif t.kind is TokenKind.OP and t.value == ">>":
                depth -= 2
            elif t.kind is TokenKind.OP and t.value == ">>>":
                depth -= 3
            self.next()
            if depth <= 0:
                break

    def _skip_type_params(self) -> None:
        if self.check(TokenKind.OP, "<"):
            self.d.warning("W7305", "type parameters erased", self.current.span)
            self._skip_generics()

    def _skip_braces(self) -> None:
        depth = 0
        while not self.at_eof:
            if self.check(TokenKind.PUNCT, "{"):
                depth += 1
            elif self.check(TokenKind.PUNCT, "}"):
                depth -= 1
                if depth <= 0:
                    self.next()
                    return
            self.next()

    def _skip_parens(self) -> None:
        depth = 0
        while not self.at_eof:
            if self.check(TokenKind.PUNCT, "("):
                depth += 1
            elif self.check(TokenKind.PUNCT, ")"):
                depth -= 1
                if depth <= 0:
                    self.next()
                    return
            self.next()

    # ---------------------------------------------------------- expressions
    def parse_expr(self, min_prec: int = 0) -> A.Expr:
        left = self._parse_unary()
        while True:
            tok = self.current
            op: Optional[str] = None
            if tok.kind is TokenKind.OP:
                op = tok.value
            elif tok.kind is TokenKind.KEYWORD and tok.value in (
                    "instanceof", "is", "as"):
                op = tok.value
            if op is None:
                break
            # assignment as expression
            if op in _ASSIGN_OPS and min_prec == 0:
                self.next()
                value = self.parse_expr(0)
                left = A.AssignExpr(left, value, op=op, span=tok.span)
                continue
            if op == "?":
                if min_prec > 0:
                    break
                self.next()
                then = self.parse_expr(0)
                self._expect_colon()
                other = self.parse_expr(0)
                left = A.IfExpr(test=left, body=then, orelse=other, span=tok.span)
                continue
            prec = -1
            for i, level in enumerate(_BIN_PREC):
                if op in level:
                    prec = i
                    break
            if prec < 0 or prec < min_prec:
                break
            if op in ("instanceof", "is", "as"):
                self.next()
                t = self._parse_type_string()
                if self.check(TokenKind.IDENT):
                    self.next()  # pattern variable
                right = A.Name(t or "Object")
                if op == "as":
                    # C# 'x as T' -> cast-style isinstance (null on failure
                    # is not modelled; noted by the adapter)
                    left = A.Call(A.Name(t or "Object"), [left], span=tok.span)
                else:
                    left = A.Call(A.Name("isinstance"), [left, right],
                                  span=tok.span)
                continue
            self.next()
            canon = op
            if op == "&&":
                canon = "and"
            elif op == "||":
                canon = "or"
            elif op == ">>>":
                canon = ">>"
                self.d.warning("W7318", "unsigned shift '>>>' mapped to '>>'",
                               tok.span)
            right = self.parse_expr(prec + 1)
            left = A.BinOp(canon, left, right, span=tok.span)
        return left

    def _parse_unary(self) -> A.Expr:
        tok = self.current
        if tok.kind is TokenKind.OP and tok.value in _UNARY_OPS:
            if tok.value in ("++", "--"):
                self.next()
                operand = self._parse_unary()
                aug = "+=" if tok.value == "++" else "-="
                return A.AssignExpr(operand, A.Const(1, "num", span=tok.span),
                                    op=aug, span=tok.span)
            if tok.value in ("!", "~", "-", "+"):
                self.next()
                operand = self._parse_unary()
                if tok.value == "!":
                    return A.UnaryOp("not", operand, span=tok.span)
                if tok.value == "~":
                    self.d.warning("W7319", "bitwise complement '~' kept as-is",
                                   tok.span)
                    return A.UnaryOp("bitnot", operand, span=tok.span)
                if tok.value == "-":
                    return A.UnaryOp("neg", operand, span=tok.span)
                return operand
        if tok.kind is TokenKind.PUNCT and tok.value == "(":
            save = self.i
            if self._looks_like_cast():
                self.next()
                t = self._parse_type_string()
                while self.check(TokenKind.OP, "|"):
                    self.next()
                    self._parse_type_string()
                self.expect(TokenKind.PUNCT, ")")
                operand = self._parse_unary()
                return A.Call(A.Name(t or "Object"), [operand], span=tok.span)
            self.i = save
        return self._parse_postfix()

    def _looks_like_cast(self) -> bool:
        save = self.i
        try:
            self.next()  # '('
            tok = self.current
            is_type = (tok.kind is TokenKind.KEYWORD
                       and tok.value in _TYPE_KEYWORDS) or \
                      (tok.kind is TokenKind.IDENT)
            if not is_type:
                return False
            if tok.kind is TokenKind.KEYWORD:
                self.next()
            else:
                self.next()
                while self.check(TokenKind.OP, "."):
                    nxt = self.peek(1)
                    if nxt and nxt.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                        self.next()
                        self.next()
                    else:
                        break
            while self.check(TokenKind.OP, "|"):
                self.next()
                if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                    self.next()
            while self.check(TokenKind.PUNCT, "[") and self.peek(1) and \
                    self.peek(1).kind is TokenKind.PUNCT and \
                    self.peek(1).value == "]":
                self.next()
                self.next()
            if self.check(TokenKind.OP, "<"):
                self._skip_generics()
            if not self.check(TokenKind.PUNCT, ")"):
                return False
            self.next()
            nxt = self.current
            if nxt.kind in (TokenKind.IDENT, TokenKind.NUMBER, TokenKind.STRING):
                return True
            if nxt.kind is TokenKind.OP and nxt.value in (
                    "!", "~", "-", "+", "++", "--"):
                return True
            if nxt.kind is TokenKind.PUNCT and nxt.value in ("(", "["):
                return True
            if nxt.kind is TokenKind.KEYWORD and nxt.value in (
                    "this", "super", "true", "false", "null", "new"):
                return True
            return False
        finally:
            self.i = save

    def _parse_postfix(self) -> A.Expr:
        e = self._parse_primary()
        while True:
            tok = self.current
            if tok.kind is TokenKind.PUNCT and tok.value == "[":
                self.next()
                idx = self.parse_expr()
                self.expect(TokenKind.PUNCT, "]")
                e = A.Index(e, idx, span=tok.span)
            elif tok.kind is TokenKind.PUNCT and tok.value == "(":
                self.next()
                args: List[A.Expr] = []
                kwargs: List[Tuple[str, A.Expr]] = []
                first = True
                while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                    if not first and not self.accept_value(","):
                        break
                    first = False
                    if self.at_eof or self.check(TokenKind.PUNCT, ")"):
                        break
                    kw: Optional[str] = None
                    if (self.check(TokenKind.IDENT)
                            and self.peek(1)
                            and self.peek(1).kind is TokenKind.OP
                            and self.peek(1).value == "="):
                        kw = self.next().value
                        self.next()
                    arg = self.parse_expr()
                    if kw is not None:
                        kwargs.append((kw, arg))
                    else:
                        args.append(arg)
                self.expect(TokenKind.PUNCT, ")")
                if kwargs:
                    self.d.warning("W7320", "named arguments converted to "
                                            "positional", tok.span)
                func = self._rewrite_stdlib(e)
                e = A.Call(func, args, kwargs, span=tok.span)
            elif tok.kind is TokenKind.OP and tok.value == ".":
                self.next()
                if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                    name = self.next().value
                    e = A.Attribute(e, name, span=tok.span)
                else:
                    self.d.error("E7312", "expected member name after '.'",
                                 tok.span)
                    break
            elif tok.kind is TokenKind.OP and tok.value == "::":
                self.next()
                member = self._expect_name("method reference")
                self.d.warning("W7321", f"method reference '::{member.value}' "
                                        "converted to a lambda", tok.span)
                e = A.Lambda([A.Param("it")],
                             A.Call(A.Attribute(e, member.value),
                                    [A.Name("it")]),
                             span=tok.span)
            elif tok.kind is TokenKind.OP and tok.value in ("++", "--"):
                self.next()
                aug = "+=" if tok.value == "++" else "-="
                e = A.AssignExpr(e, A.Const(1, "num", span=tok.span),
                                 op=aug, span=tok.span)
            else:
                break
        return e

    def _rewrite_stdlib(self, func: A.Expr) -> A.Expr:
        """System.out.println(...) -> print(...) canonical builtin."""
        chain: List[str] = []
        node = func
        while isinstance(node, A.Attribute):
            chain.append(node.attr)
            node = node.value
        if isinstance(node, A.Name):
            chain.append(node.id)
        dotted = ".".join(reversed(chain))
        if dotted in ("System.out.println", "System.out.print"):
            return A.Name("print", span=getattr(func, "span", None))
        if dotted in ("Console.WriteLine", "Console.Write",
                      "Console.Out.WriteLine"):
            if dotted != "Console.WriteLine":
                self.d.warning("W7328", f"{dotted} mapped to print; newline "
                                        "behaviour may differ",
                               getattr(func, "span", None))
            return A.Name("print", span=getattr(func, "span", None))
        if dotted == "Console.WriteLine":
            return A.Name("print", span=getattr(func, "span", None))
        if dotted == "System.out.printf":
            self.d.warning("W7322", "System.out.printf converted to print; "
                                    "format string is kept as the first argument",
                           getattr(func, "span", None))
            return A.Name("print", span=getattr(func, "span", None))
        return func

    def _parse_primary(self) -> A.Expr:
        tok = self.current
        if tok.kind is TokenKind.NUMBER:
            self.next()
            return A.Const(_num_value(tok.value), "num", span=tok.span)
        if tok.kind is TokenKind.STRING:
            self.next()
            return self._java_string(tok)
        if tok.kind is TokenKind.KEYWORD:
            v = tok.value
            if v == "true" or v == "false":
                self.next()
                return A.Const(v == "true", "bool", span=tok.span)
            if v == "null":
                self.next()
                return A.Const(None, "none", span=tok.span)
            if v in ("this", "super"):
                self.next()
                return A.Name(v, span=tok.span)
            if v == "new":
                return self._parse_new()
            if v in _TYPE_KEYWORDS:
                self.next()
                return A.Name(v, span=tok.span)
            if v == "instanceof":
                self.d.error("E7313", "unexpected 'instanceof'", tok.span)
                self.next()
                return A.Name("isinstance", span=tok.span)
        if tok.kind is TokenKind.IDENT:
            self.next()
            # single-parameter lambda: x -> expr  (C#: x => expr)
            if (self.check(TokenKind.OP, "->") or self.check(TokenKind.OP, "=>")):
                self.next()
                if self.check(TokenKind.PUNCT, "{"):
                    stmts = self._parse_block()
                    return A.FuncExpr(params=[A.Param(tok.value)], body=stmts,
                                      span=tok.span)
                body = self.parse_expr(0)
                return A.Lambda([A.Param(tok.value)], body, span=tok.span)
            return A.Name(tok.value, span=tok.span)
        if tok.kind is TokenKind.PUNCT and tok.value == "(":
            if self._lambda_ahead():
                params = self._parse_lambda_params()
                if not (self.check(TokenKind.OP, "->")
                        or self.check(TokenKind.OP, "=>")):
                    self.fail("expected '->' or '=>'", self.current.span,
                              code="E7317")
                self.next()
                if self.check(TokenKind.PUNCT, "{"):
                    stmts = self._parse_block()
                    return A.FuncExpr(params=params, body=stmts, span=tok.span)
                body = self.parse_expr(0)
                return A.Lambda(params, body, span=tok.span)
            self.next()
            e = self.parse_expr()
            self.expect(TokenKind.PUNCT, ")")
            return e
        if tok.kind is TokenKind.OP and tok.value == "[":
            self.next()
            elts: List[A.Expr] = []
            while not self.at_eof and not self.check(TokenKind.PUNCT, "]"):
                elts.append(self.parse_expr())
                if not self.accept_value(","):
                    break
            self.expect(TokenKind.PUNCT, "]")
            return A.ArrayLit(elts, span=tok.span)
        if tok.kind is TokenKind.PUNCT and tok.value == "{":
            self.next()
            elts = []
            while not self.at_eof and not self.check(TokenKind.PUNCT, "}"):
                elts.append(self.parse_expr())
                if not self.accept_value(","):
                    break
            self.expect(TokenKind.PUNCT, "}")
            return A.ArrayLit(elts, span=tok.span)
        self.d.error("E7314", f"unexpected {tok.kind.name} {tok.value!r} "
                              "in expression", tok.span)
        if not self.at_eof:
            self.next()
        return A.Name("<error>", span=tok.span)

    def _parse_new(self) -> A.Expr:
        span = self.next().span  # 'new'
        if self.current.kind is TokenKind.KEYWORD and self.current.value in (
                "int", "long", "short", "byte", "float", "double", "char"):
            prim = self.next().value
            while self.check(TokenKind.PUNCT, "["):
                self.next()
                if self.check(TokenKind.PUNCT, "]"):
                    self.next()
                    continue
                self.parse_expr()
                self.expect(TokenKind.PUNCT, "]")
            if self.check(TokenKind.PUNCT, "{"):
                init = self._parse_primary()
                self.d.warning("W7323", "array initializer kept as a list", span)
                return init
            self.d.warning("W7324", f"new {prim}[...] converted to a list "
                                    "placeholder", span)
            return A.Call(A.Name("array"), [A.Const(0, "num", span=span)],
                          span=span)
        type_name = self._qualified_name()
        if self.check(TokenKind.OP, "<"):
            self.d.warning("W7329", "type arguments dropped from object "
                                    "creation", span)
            self._skip_generics()
        args: List[A.Expr] = []
        if self.check(TokenKind.PUNCT, "("):
            self.next()
            first = True
            while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                if not first and not self.accept_value(","):
                    break
                first = False
                if self.at_eof or self.check(TokenKind.PUNCT, ")"):
                    break
                args.append(self.parse_expr())
            self.expect(TokenKind.PUNCT, ")")
        if self.check(TokenKind.PUNCT, "["):
            while self.check(TokenKind.PUNCT, "["):
                self.next()
                if self.check(TokenKind.PUNCT, "]"):
                    self.next()
                    continue
                self.parse_expr()
                self.expect(TokenKind.PUNCT, "]")
            self.d.warning("W7325", "array creation converted to a list() call",
                           span)
            return A.Call(A.Name("list"), args, span=span)
        if self.check(TokenKind.PUNCT, "{"):
            self.next()
            self._parse_class_body(type_name.split(".")[-1])
            self.d.unsupported("U7306", "anonymous class body dropped", span,
                               construct="anonymous class")
            return A.Call(A.Name(type_name), args, span=span)
        return A.NewExpr(A.Name(type_name), args, span=span)

    def _lambda_ahead(self) -> bool:
        save = self.i
        try:
            if not self.check(TokenKind.PUNCT, "("):
                return False
            self.next()
            depth = 1
            while not self.at_eof and depth:
                if self.check(TokenKind.PUNCT, "("):
                    depth += 1
                elif self.check(TokenKind.PUNCT, ")"):
                    depth -= 1
                    if depth == 0:
                        self.next()
                        break
                self.next()
            return self.check(TokenKind.OP, "->") or self.check(TokenKind.OP, "=>")
        finally:
            self.i = save

    def _parse_lambda_params(self) -> List[A.Param]:
        params: List[A.Param] = []
        if self.check(TokenKind.PUNCT, "("):
            self.next()
            while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                if self.check(TokenKind.KEYWORD, "final"):
                    self.next()
                t: Optional[str] = None
                if (self.current.kind is TokenKind.KEYWORD
                        and self.current.value in _TYPE_KEYWORDS):
                    t = self._parse_type_string()
                elif (self.check(TokenKind.IDENT) and self.peek(1)
                        and self.peek(1).kind is TokenKind.IDENT):
                    t = self._try_parse_type()
                if self.check(TokenKind.IDENT):
                    pname = self.next().value
                else:
                    break
                params.append(A.Param(pname, annotation=A.Name(t) if t else None))
                if not self.accept_value(","):
                    break
            self.expect(TokenKind.PUNCT, ")")
        elif self.check(TokenKind.IDENT):
            params.append(A.Param(self.next().value))
        return params

    def _qualified_name(self) -> str:
        parts = [self._expect_name("name").value]
        while self.check(TokenKind.OP, "."):
            nxt = self.peek(1)
            if nxt and nxt.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                self.next()
                parts.append(self.next().value)
            else:
                break
        return ".".join(parts)

    def _java_string(self, tok: Token) -> A.Expr:
        text = tok.value
        if text.startswith('"""'):
            inner = text[3:-3] if text.endswith('"""') else text[3:]
            inner = (inner.replace("\\n", "\n").replace("\\t", "\t")
                          .replace('\\"', '"'))
            return A.Str([inner], span=tok.span)
        buf: List[str] = []
        i = 0
        while i < len(text):
            c = text[i]
            if c == "\\" and i + 1 < len(text):
                n = text[i + 1]
                if n == "n":
                    buf.append("\n")
                elif n == "t":
                    buf.append("\t")
                elif n == "r":
                    buf.append("\r")
                elif n == "\\":
                    buf.append("\\")
                elif n == '"':
                    buf.append('"')
                elif n == "'":
                    buf.append("'")
                elif n == "u" and i + 5 < len(text):
                    try:
                        buf.append(chr(int(text[i + 2:i + 6], 16)))
                        i += 6
                        continue
                    except ValueError:
                        buf.append(n)
                else:
                    buf.append(n)
                i += 2
                continue
            buf.append(c)
            i += 1
        return A.Str(["".join(buf)], span=tok.span)

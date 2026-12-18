"""PHP parser: PHP surface syntax → generic PolyConvert AST."""

from __future__ import annotations

from typing import List, Optional, Tuple

from polyconvert.core import ast_nodes as A
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.parser import ParserBase
from polyconvert.core.tokens import Token, TokenKind

# PHP builtin functions mapped to canonical call shapes at parse time.
# value: None -> plain canonical builtin name (IRStdCall via transform)
#        ("attr", canonical_method) -> method call on the first argument
#        ("args", [order...]) -> reorder args then plain call
_PHP_FN_ALIASES = {
    "count": ("plain", "len"),
    "strlen": ("plain", "len"),
    "print": ("plain", "print"),
    "intval": ("plain", "int"),
    "floatval": ("plain", "float"),
    "strval": ("plain", "str"),
    "boolval": ("plain", "bool"),
    "abs": ("plain", "abs"),
    "min": ("plain", "min"),
    "max": ("plain", "max"),
    "round": ("plain", "round"),
    "floor": ("plain", "math.floor"),
    "ceil": ("plain", "math.ceil"),
    "sqrt": ("plain", "math.sqrt"),
    "pow": ("plain", "math.pow"),
    "strtoupper": ("attr", "upper"),
    "strtolower": ("attr", "lower"),
    "trim": ("attr", "trim"),
    "strpos": ("attr", "index_of"),
    "substr": ("attr", "substring"),
    "explode": ("attr", "split"),
    "implode": ("attr", "join"),
    "in_array": ("attr", "contains"),
    "array_push": ("attr", "push"),
    "array_pop": ("attr", "pop"),
    "array_keys": ("attr", "keys"),
    "array_values": ("attr", "values"),
    "array_slice": ("attr", "slice"),
    "array_map": ("plain", "array.map"),     # args (fn, arr) reordered below
    "array_filter": ("plain", "array.filter"),
    "sort": ("plain", "array.sort"),
    "json_encode": ("plain", "json.encode"),
    "json_decode": ("plain", "json.decode"),
    "is_array": ("plain", "isinstance.array"),
    "isset": ("plain", "isset"),
    "empty": ("plain", "empty"),
    "exit": ("plain", "exit"),
    "die": ("plain", "exit"),
    "ord": ("plain", "ord"),
    "chr": ("plain", "chr"),
    "range": ("plain", "range"),
    "str_repeat": ("plain", "string.repeat"),
    "str_contains": ("attr", "contains"),
    "str_starts_with": ("attr", "startswith"),
    "str_ends_with": ("attr", "endswith"),
    "file_get_contents": ("plain", "file.read"),
    "file": ("plain", "file.read"),
    "is_int": ("isinstance", "int"),
    "is_integer": ("isinstance", "int"),
    "is_string": ("isinstance", "str"),
    "is_float": ("isinstance", "float"),
    "is_double": ("isinstance", "float"),
    "is_bool": ("isinstance", "bool"),
    "is_numeric": ("isinstance", "num"),
    "is_null": ("isinstance", "null"),
    "is_object": ("isinstance", "object"),
    "is_callable": ("isinstance", "func"),
}

# known PHP builtins with no mapping -> reported unsupported instead of passed through
_PHP_FN_UNSUPPORTED = {
    "array_merge", "array_combine", "array_diff", "array_intersect",
    "usort", "uksort", "uasort", "array_walk", "array_reduce",
    "preg_match", "preg_match_all", "preg_replace", "preg_split",
    "header", "setcookie", "session_start", "mail", "filter_var",
    "number_format", "money_format", "gettext", "iconv",
    "call_user_func", "call_user_func_array", "func_get_args",
    "define", "compact", "extract", "parse_str",
    "array_rand", "shuffle", "array_reverse", "array_flip",
    "md5", "sha1", "hash", "password_hash", "base64_encode", "base64_decode",
    "sprintf", "vsprintf", "printf", "fprintf",
    "fopen", "fwrite", "fclose", "file_put_contents",
    "header", "http_response_code", "error_log", "debug_backtrace",
    "get_class", "method_exists", "property_exists", "func_exists",
    "is_callable", "array_key_exists",
}

_BIN_PRECEDENCE = [
    ["or"], ["xor"], ["and"],
    ["??"],
    ["||"],
    ["&&"],
    ["|"],
    ["^"],
    ["&"],
    ["==", "!=", "===", "!==", "<>"],
    ["<", ">", "<=", ">=", "<=>", "instanceof"],
    ["<<", ">>"],
    ["+", "-", "."],
    ["*", "/", "%"],
    ["**"],
]

_ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", ".=", "%=", "**=", "??=",
               "&=", "|=", "^=", "<<=", ">>="}

_STMT_KEYWORDS = {
    "echo", "function", "class", "interface", "trait", "enum", "if", "while",
    "do", "for", "foreach", "switch", "return", "break", "continue", "throw",
    "try", "global", "namespace", "use", "const", "declare", "include",
    "require", "include_once", "require_once", "goto", "unset",
}


class PHPParser(ParserBase):
    # -------------------------------------------------------------- module
    def parse_module(self) -> A.Module:
        body: List[A.Stmt] = []
        while not self.at_eof:
            self.harvest_comments()
            if self.current.kind in (TokenKind.NEWLINE, TokenKind.COMMENT):
                self.next()
                continue
            if self.current.kind is TokenKind.EOF:
                break
            if self.current.kind is TokenKind.TAG:
                # HTML fragment between php blocks
                text = self.next().value
                if text.strip():
                    body.append(A.ExprStmt(A.Str([text]), span=self.current.span))
                continue
            before = self.i
            try:
                stmts = self.parse_statement()
                body.extend(stmts)
            except Exception:
                if self.i == before:
                    self.next()
                if self.i <= before:
                    break
        return A.Module(body)

    # ---------------------------------------------------------- statements
    def parse_statement(self) -> List[A.Stmt]:
        tok = self.current
        self.skip_newlines()
        tok = self.current
        # leading comments harvested by caller
        if tok.kind is TokenKind.KEYWORD:
            v = tok.value
            if v == "echo":
                return self._parse_echo()
            if v in ("function",):
                return [self._parse_function(is_closure=False, allow_abstract=True)]
            if v in ("class", "interface", "trait", "enum"):
                return [self._parse_class()]
            if v == "if":
                return [self._parse_if()]
            if v == "while":
                return [self._parse_while()]
            if v == "do":
                return self._parse_do()
            if v == "for":
                return [self._parse_for()]
            if v == "foreach":
                return [self._parse_foreach()]
            if v == "switch":
                return [self._parse_switch()]
            if v == "return":
                return self._parse_return()
            if v == "break":
                return self._parse_break_continue("break")
            if v == "continue":
                return self._parse_break_continue("continue")
            if v == "throw":
                self.next()
                exc = self.parse_expression()
                self.end_of_statement()
                return [A.Raise(exc, span=tok.span)]
            if v == "try":
                return [self._parse_try()]
            if v == "global":
                self.next()
                names = []
                while True:
                    names.append(self._parse_var_name().id)
                    if not self.accept(TokenKind.PUNCT, ","):
                        break
                self.end_of_statement()
                return [A.Global(names, span=tok.span)]
            if v == "namespace":
                self.next()
                while True:
                    if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                        self.next()
                    elif self.check(TokenKind.OP, "\\"):
                        self.next()
                    else:
                        break
                self.d.warning("W4106", "namespace declaration dropped; target modules "
                                        "use plain file scope", tok.span)
                self.end_of_statement()
                return []
            if v == "use":
                return self._parse_use()
            if v == "const":
                return self._parse_const()
            if v == "declare":
                self.next()
                self.d.warning("W4107", "declare() directive dropped", tok.span)
                # skip ( ... ) and ;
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
                self.end_of_statement()
                return []
            if v in ("include", "require", "include_once", "require_once"):
                self.next()
                self.parse_expression()
                self.end_of_statement()
                self.d.unsupported("U4101", f"{v}() is a side-effecting file include and "
                                            "cannot be converted", tok.span, construct=v)
                return [A.UnsupportedStmt(v, span=tok.span)]
            if v == "goto":
                self.next()
                self.parse_expression()
                self.end_of_statement()
                self.d.unsupported("U4102", "goto is not convertible", tok.span,
                                   construct="goto")
                return [A.UnsupportedStmt("goto", span=tok.span)]
            if v == "unset":
                self.next()
                self.expect(TokenKind.PUNCT, "(")
                targets = []
                while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                    targets.append(self.parse_expression())
                    if not self.accept(TokenKind.PUNCT, ","):
                        break
                self.expect(TokenKind.PUNCT, ")")
                self.end_of_statement()
                return [A.Delete(targets, span=tok.span)]
            if v == "static":
                # static $x = 1 inside a function, or static methods handled elsewhere
                if self.peek(1).kind is TokenKind.OP and self.peek(1).value == "$":
                    return self._parse_static_local()
                # fall through to method modifiers: expression statement
        return self._parse_expr_stmt()

    def skip_newlines(self) -> None:
        while self.current.kind in (TokenKind.NEWLINE, TokenKind.COMMENT):
            self.next()

    def _parse_echo(self) -> List[A.Stmt]:
        tok = self.next()  # echo
        out: List[A.Stmt] = []
        while True:
            expr = self.parse_expression()
            out.append(A.ExprStmt(A.Call(A.Name("print", span=tok.span), [expr],
                                         span=tok.span), span=tok.span))
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        self.end_of_statement()
        return out

    def _parse_var_name(self) -> A.Name:
        tok = self.current
        if tok.kind is TokenKind.OP and tok.value == "$":
            self.next()
            name = self.expect(TokenKind.IDENT)
            return A.Name(name.value, span=tok.span)
        if tok.kind is TokenKind.IDENT:
            self.next()
            return A.Name(tok.value, span=tok.span)
        self.fail("expected variable name")

    def _parse_static_local(self) -> List[A.Stmt]:
        tok = self.next()  # static
        self.next()  # $
        decls = []
        while True:
            name = self._parse_var_name()
            value = None
            if self.check(TokenKind.OP, "="):
                self.next()
                value = self.parse_expression()
            decls.append(A.VarDecl(name, value, kind="local", span=tok.span))
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        self.end_of_statement()
        self.d.warning("W4108", "static local variable loses its value between calls "
                                "in the target languages", tok.span)
        return decls

    def _parse_return(self) -> List[A.Stmt]:
        tok = self.next()
        value = None
        if not self.check(TokenKind.PUNCT, ";") and not self.check(TokenKind.PUNCT, "}") \
                and self.current.kind not in (TokenKind.NEWLINE, TokenKind.EOF) \
                and not self.check(TokenKind.PUNCT, ")"):
            value = self.parse_expression()
        self.end_of_statement()
        return [A.Return(value, span=tok.span)]

    def _parse_break_continue(self, kind: str) -> List[A.Stmt]:
        tok = self.next()
        if self.current.kind is TokenKind.NUMBER:
            level = self.next().value
            if level != "1":
                self.d.warning("W4109", f"{kind} {level} cannot be represented; "
                                        "converted to plain break/continue", tok.span)
        self.end_of_statement()
        if kind == "break":
            return [A.Break(span=tok.span)]
        return [A.Continue(span=tok.span)]

    def _parse_if(self) -> A.Stmt:
        tok = self.next()  # if
        self.expect(TokenKind.PUNCT, "(")
        test = self.parse_expression()
        self.expect(TokenKind.PUNCT, ")")
        if self.check(TokenKind.OP, ":"):
            self.next()
            body = self._parse_alt_block(("elseif", "else", "endif"))
            orelse: List[A.Stmt] = []
            while self.current.kind is TokenKind.KEYWORD and self.current.value == "elseif":
                self.next()
                self.expect(TokenKind.PUNCT, "(")
                t2 = self.parse_expression()
                self.expect(TokenKind.PUNCT, ")")
                self.expect(TokenKind.OP, ":")
                b2 = self._parse_alt_block(("elseif", "else", "endif"))
                orelse = [A.If(t2, b2, span=tok.span)]
                # attach deeper else branches
                if self.current.kind is TokenKind.KEYWORD and self.current.value == "elseif":
                    continue
                break
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "else":
                self.next()
                self.expect(TokenKind.OP, ":")
                orelse = self._parse_alt_block(("endif",))
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "endif":
                self.next()
            self.end_of_statement()
            return A.If(test, body, orelse, span=tok.span)
        body = self._parse_block_or_stmt()
        orelse = []
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "elseif":
            orelse = [self._parse_if_elseif()]
        elif self.current.kind is TokenKind.KEYWORD and self.current.value == "else":
            self.next()
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "if":
                orelse = [self._parse_if()]
            else:
                orelse = self._parse_block_or_stmt()
        return A.If(test, body, orelse, span=tok.span)

    def _parse_if_elseif(self) -> A.Stmt:
        tok = self.next()  # elseif
        self.expect(TokenKind.PUNCT, "(")
        test = self.parse_expression()
        self.expect(TokenKind.PUNCT, ")")
        body = self._parse_block_or_stmt()
        orelse: List[A.Stmt] = []
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "elseif":
            orelse = [self._parse_if_elseif()]
        elif self.current.kind is TokenKind.KEYWORD and self.current.value == "else":
            self.next()
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "if":
                orelse = [self._parse_if()]
            else:
                orelse = self._parse_block_or_stmt()
        return A.If(test, body, orelse, span=tok.span)

    def _parse_alt_block(self, closers: Tuple[str, ...]) -> List[A.Stmt]:
        """Statements of an alternative-syntax block (``if (...): ... endif;``)."""
        body: List[A.Stmt] = []
        while not self.at_eof:
            self.skip_newlines()
            if self.current.kind is TokenKind.KEYWORD and self.current.value in closers:
                break
            if self.check(TokenKind.PUNCT, "}"):
                break
            before = self.i
            body.extend(self.parse_statement())
            if self.i == before:
                break
        return body

    def _parse_block_or_stmt(self) -> List[A.Stmt]:
        self.skip_newlines()
        if self.check(TokenKind.PUNCT, "{"):
            return self._parse_block()
        return self.parse_statement()

    def _parse_block(self) -> List[A.Stmt]:
        self.expect(TokenKind.PUNCT, "{")
        body: List[A.Stmt] = []
        while not self.at_eof:
            self.skip_newlines()
            if self.check(TokenKind.PUNCT, "}"):
                self.next()
                break
            before = self.i
            body.extend(self.parse_statement())
            if self.i == before:
                self.next()
        return body

    def _parse_while(self) -> A.Stmt:
        tok = self.next()
        self.expect(TokenKind.PUNCT, "(")
        test = self.parse_expression()
        self.expect(TokenKind.PUNCT, ")")
        if self.check(TokenKind.OP, ":"):
            self.next()
            body = self._parse_alt_block(("endwhile",))
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "endwhile":
                self.next()
            self.end_of_statement()
            return A.While(test, body, span=tok.span)
        body = self._parse_block_or_stmt()
        return A.While(test, body, span=tok.span)

    def _parse_do(self) -> List[A.Stmt]:
        tok = self.next()
        body = self._parse_block_or_stmt()
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "while":
            self.next()
            self.expect(TokenKind.PUNCT, "(")
            test = self.parse_expression()
            self.expect(TokenKind.PUNCT, ")")
            self.end_of_statement()
        else:
            test = A.Const(True, "bool", span=tok.span)
        # do { body } while (cond)  ->  while (true) { body; if (!(cond)) break; }
        guard = A.If(A.UnaryOp("not", test, span=tok.span),
                     [A.Break(span=tok.span)], span=tok.span)
        return [A.While(A.Const(True, "bool", span=tok.span),
                        body + [guard], span=tok.span)]

    def _parse_for(self) -> A.Stmt:
        tok = self.next()
        self.expect(TokenKind.PUNCT, "(")
        init: List[A.Stmt] = []
        if not self.check(TokenKind.PUNCT, ";"):
            init = self._parse_for_init()
        self.expect(TokenKind.PUNCT, ";")
        test = None if self.check(TokenKind.PUNCT, ";") else self.parse_expression()
        self.expect(TokenKind.PUNCT, ";")
        update = None
        if not self.check(TokenKind.PUNCT, ")"):
            update = self.parse_expression()
        self.expect(TokenKind.PUNCT, ")")
        if self.check(TokenKind.OP, ":"):
            self.next()
            body = self._parse_alt_block(("endfor",))
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "endfor":
                self.next()
            self.end_of_statement()
        else:
            body = self._parse_block_or_stmt()
        first = init[0] if init else None
        if len(init) > 1:
            body = init[1:] + body
        return A.ForC(first, test, update, body, span=tok.span)

    def _parse_for_init(self) -> List[A.Stmt]:
        out: List[A.Stmt] = []
        while True:
            out.extend(self._parse_expr_stmt(single=True))
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        return out

    def _parse_foreach(self) -> A.Stmt:
        tok = self.next()
        self.expect(TokenKind.PUNCT, "(")
        iterable = self.parse_expression()
        self.expect(TokenKind.KEYWORD, "as")
        # foreach ($a as $k => $v)  |  foreach ($a as $v)
        first = self._parse_var_name()
        key = None
        target = first
        if self.check(TokenKind.OP, "=>"):
            self.next()
            key = first
            target = self._parse_var_name()
        self.expect(TokenKind.PUNCT, ")")
        if self.check(TokenKind.OP, ":"):
            self.next()
            body = self._parse_alt_block(("endforeach",))
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "endforeach":
                self.next()
            self.end_of_statement()
        else:
            body = self._parse_block_or_stmt()
        return A.For(target, iterable, body, key_target=key, span=tok.span)

    def _parse_switch(self) -> A.Stmt:
        tok = self.next()
        self.expect(TokenKind.PUNCT, "(")
        subject = self.parse_expression()
        self.expect(TokenKind.PUNCT, ")")
        self.skip_newlines()
        alt = False
        if self.check(TokenKind.OP, ":"):
            self.next()
            alt = True
        else:
            self.expect(TokenKind.PUNCT, "{")
        cases: List[A.SwitchCase] = []  # type: ignore[name-defined]
        cases = []
        while not self.at_eof:
            self.skip_newlines()
            if alt:
                if self.current.kind is TokenKind.KEYWORD and self.current.value == "endswitch":
                    self.next()
                    break
            else:
                if self.check(TokenKind.PUNCT, "}"):
                    self.next()
                    break
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "case":
                self.next()
                value = self.parse_expression()
                self.skip_newlines()
                if self.current.kind is TokenKind.OP and self.current.value in (":",):
                    self.next()
                elif self.check(TokenKind.PUNCT, ":"):
                    self.next()
                else:
                    self.expect(TokenKind.OP, ":")
                cases.append(A.SwitchCase(value, [], span=tok.span))
                continue
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "default":
                self.next()
                self.skip_newlines()
                if self.check(TokenKind.OP, ":") or self.check(TokenKind.PUNCT, ":"):
                    self.next()
                cases.append(A.SwitchCase(None, [], span=tok.span))
                continue
            if not cases:
                before = self.i
                self.parse_statement()
                if self.i == before:
                    self.next()
                continue
            before = self.i
            cases[-1].body.extend(self.parse_statement())  # type: ignore[union-attr]
            if self.i == before:
                self.next()
        self.end_of_statement()
        return A.Switch(subject, cases, span=tok.span)

    def _parse_try(self) -> A.Stmt:
        tok = self.next()
        body = self._parse_block()
        handlers: List[A.ExceptHandler] = []  # type: ignore[name-defined]
        handlers = []
        while self.current.kind is TokenKind.KEYWORD and self.current.value == "catch":
            self.next()
            self.expect(TokenKind.PUNCT, "(")
            htype: Optional[A.Expr] = None
            if not self.check(TokenKind.PUNCT, ")"):
                # catch (Type $e) | catch (Type) | catch ($e)
                if self.check(TokenKind.OP, "$"):
                    htype = None
                else:
                    htype = self._parse_type_name()
                name = None
                if self.check(TokenKind.OP, "$"):
                    self.next()
                    name = self.next().value
                if name is None and htype is not None and self.check(TokenKind.PUNCT, ")"):
                    name = "e"   # PHP 8 non-capturing catch needs a binding in older targets
            else:
                name = None
            self.expect(TokenKind.PUNCT, ")")
            cbody = self._parse_block()
            handlers.append(A.ExceptHandler(htype, name, cbody, span=tok.span))  # type: ignore[call-arg]
        finalbody: List[A.Stmt] = []
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "finally":
            self.next()
            finalbody = self._parse_block()
        return A.Try(body, handlers, finalbody=finalbody, span=tok.span)

    def _parse_use(self) -> List[A.Stmt]:
        tok = self.next()  # use
        kind = ""
        if self.current.kind is TokenKind.KEYWORD and self.current.value in ("function", "const"):
            kind = self.next().value
        names: List[Tuple[str, Optional[str]]] = []
        while True:
            parts = []
            while True:
                if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                    parts.append(self.next().value)
                elif self.check(TokenKind.OP, "\\"):
                    self.next()
                    continue
                else:
                    break
                if self.check(TokenKind.OP, "\\"):
                    self.next()
                    continue
                break
            if not parts:
                break
            full = "\\".join(parts)
            alias = None
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "as":
                self.next()
                alias = self.next().value
            names.append((full, alias))
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        self.end_of_statement()
        if not names:
            return []
        # group use / function use: import the last segment
        out: List[A.Stmt] = []
        for full, alias in names:
            module = full.replace("\\", ".")
            seg = full.split("\\")[-1]
            out.append(A.Import([(seg, alias)], module=module, span=tok.span))
        if kind:
            self.d.warning("W4110", f"use {kind} imported as a plain module import", tok.span)
        return out

    def _parse_const(self) -> List[A.Stmt]:
        tok = self.next()
        out: List[A.Stmt] = []
        while True:
            name = self.next()
            self.expect(TokenKind.OP, "=")
            value = self.parse_expression()
            out.append(A.VarDecl(A.Name(name.value, span=name.span), value,
                                 kind="const", span=tok.span))
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        self.end_of_statement()
        return out

    def _parse_class(self) -> A.Stmt:
        tok = self.next()  # class/interface/trait/enum
        kind = tok.value
        modifiers = []
        while self.current.kind is TokenKind.KEYWORD and self.current.value in (
                "abstract", "final", "readonly"):
            modifiers.append(self.next().value)
        name_tok = self.expect(TokenKind.IDENT)
        bases: List[A.Expr] = []
        interfaces: List[A.Expr] = []
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "extends":
            self.next()
            bases.append(self._parse_type_name())
            # PHP single inheritance; extra after , not possible
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "implements":
            self.next()
            while True:
                interfaces.append(self._parse_type_name())
                if self.accept(TokenKind.PUNCT, ","):
                    continue
                break
        is_abstract = "abstract" in modifiers or kind == "interface"
        if kind == "interface":
            self.d.unsupported("U4103", "PHP interfaces are not converted; methods are "
                                       "dropped", tok.span, construct="interface")
        if kind == "enum":
            self.d.unsupported("U4104", "PHP enums are not converted", tok.span,
                               construct="enum")
        self.skip_newlines()
        self.expect(TokenKind.PUNCT, "{")
        body: List[A.Stmt] = []
        while not self.at_eof:
            self.skip_newlines()
            if self.check(TokenKind.PUNCT, "}"):
                self.next()
                break
            before = self.i
            body.extend(self._parse_class_member(is_interface=(kind == "interface")))
            if self.i == before:
                self.next()
        return A.ClassDef(name_tok.value, bases, body, interfaces=interfaces,
                          is_abstract=is_abstract, span=tok.span)

    def _parse_class_member(self, is_interface: bool = False) -> List[A.Stmt]:
        self.skip_newlines()
        mods: List[str] = []
        while self.current.kind is TokenKind.KEYWORD and self.current.value in (
                "public", "protected", "private", "static", "abstract", "final",
                "readonly", "var"):
            mods.append(self.next().value)
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "const":
            return self._parse_const()
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "use":
            # trait use -> drop with warning
            tok = self.next()
            while not self.at_eof and not self.check(TokenKind.PUNCT, ";") \
                    and not self.check(TokenKind.PUNCT, "{"):
                self.next()
            if self.check(TokenKind.PUNCT, "{"):
                depth = 0
                while not self.at_eof:
                    if self.check(TokenKind.PUNCT, "{"):
                        depth += 1
                    elif self.check(TokenKind.PUNCT, "}"):
                        depth -= 1
                        if depth == 0:
                            self.next()
                            break
                    self.next()
            else:
                self.end_of_statement()
            self.d.warning("W4111", "trait composition dropped; copy needed methods "
                                    "into the class manually", tok.span)
            return []
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "function":
            fn = self._parse_function(is_closure=False, allow_abstract=True)
            fn.visibility = next((m for m in mods if m in
                                  ("public", "protected", "private")), None)  # type: ignore[attr-defined]
            fn.is_static = "static" in mods  # type: ignore[attr-defined]
            if "abstract" in mods or is_interface:
                fn.body = []  # type: ignore[attr-defined]
            return [fn]
        # typed property: public int $x = 1;  /  public $x;
        annotation: Optional[A.Expr] = None
        if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD) and \
                self.peek(1).kind is TokenKind.OP and self.peek(1).value == "$":
            annotation = self._parse_type_name()
        if self.check(TokenKind.OP, "$") or (self.current.kind is TokenKind.IDENT):
            name = self._parse_var_name()
            value = None
            if self.check(TokenKind.OP, "="):
                self.next()
                value = self.parse_expression()
            self.end_of_statement()
            return [A.VarDecl(name, value, kind="field", annotation=annotation,
                              span=name.span)]
        # fall back: expression statement (e.g. attribute leftovers)
        return self._parse_expr_stmt()

    # ---------------------------------------------------------- functions
    def _parse_function(self, is_closure: bool, allow_abstract: bool) -> A.FuncDef:
        tok = self.next()  # function
        is_generator = False
        if self.check(TokenKind.OP, "*"):
            self.next()
            is_generator = True
        name = None
        if self.current.kind is TokenKind.IDENT:
            name = self.next().value
        self.expect(TokenKind.PUNCT, "(")
        params = self._parse_params()
        self.expect(TokenKind.PUNCT, ")")
        returns: Optional[A.Expr] = None
        if self.check(TokenKind.OP, ":"):
            self.next()
            returns = self._parse_type_name()
        # closure use list: target languages capture automatically
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "use":
            self.next()
            self.expect(TokenKind.PUNCT, "(")
            while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                self._parse_var_name()
                if not self.accept(TokenKind.PUNCT, ","):
                    break
            self.expect(TokenKind.PUNCT, ")")
            self.d.warning("W4112", "closure use list dropped; target languages "
                                    "capture variables automatically", tok.span)
        if self.current.kind is TokenKind.KEYWORD and self.current.value == "use":
            self.next()   # `use` after arrow-fn params handled by caller
        body: List[A.Stmt] = []
        if self.check(TokenKind.PUNCT, "{"):
            body = self._parse_block()
        else:
            # abstract / interface method: expect ;
            self.end_of_statement()
            body = []
        return A.FuncDef(name or "", params, body, returns=returns,
                         is_generator=is_generator, span=tok.span)

    def _parse_params(self) -> List[A.Param]:
        params: List[A.Param] = []
        while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
            kind = "pos"
            if self.check(TokenKind.OP, "&"):
                self.next()
                self.d.warning("W4113", "pass-by-reference parameter converted to a "
                                        "value parameter", self.current.span)
            if self.check(TokenKind.PUNCT, "..."):
                self.next()
                kind = "var"
            annotation: Optional[A.Expr] = None
            if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD) and \
                    self.peek(1).kind is TokenKind.OP and self.peek(1).value == "$":
                annotation = self._parse_type_name()
            name = self._parse_var_name()
            default = None
            if self.check(TokenKind.OP, "="):
                self.next()
                default = self.parse_assignment()
            params.append(A.Param(name.id, annotation=annotation, default=default,
                                  kind=kind, span=name.span))
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        return params

    # ---------------------------------------------------- class type names
    def _parse_type_name(self) -> A.Expr:
        tok = self.current
        parts: List[str] = []
        if self.check(TokenKind.OP, "$"):
            self.next()
        if self.check(TokenKind.OP, "?"):
            self.next()
            self.d.warning("W4114", "nullable type simplified to its base type",
                           tok.span)
        while True:
            if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                parts.append(self.next().value)
            elif self.check(TokenKind.OP, "\\"):
                self.next()
                continue
            else:
                break
            if self.check(TokenKind.OP, "\\"):
                self.next()
                continue
            break
        if not parts:
            self.fail("expected type name")
        # union types: keep the first member, skip the rest
        while self.current.kind is TokenKind.OP and self.current.value == "|":
            self.next()
            if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                self.next()
            self.d.warning("W4115", "union type simplified to its first member",
                           tok.span)
        name = parts[0] if len(parts) == 1 else "\\".join(parts)
        return A.Name(name, span=tok.span)

    # ---------------------------------------------------------- expressions
    def _parse_expr_stmt(self, single: bool = False) -> List[A.Stmt]:
        tok = self.current
        expr = self.parse_expression()
        if isinstance(expr, A.Assign):
            # assignment parses as a statement node; use it directly
            stmts: List[A.Stmt] = [expr]
        else:
            stmts = [A.ExprStmt(expr, span=tok.span)]
        if not single:
            self.end_of_statement()
        return stmts

    def parse_expression(self) -> A.Expr:
        return self.parse_assign()

    def parse_assignment(self) -> A.Expr:
        """Alias used by argument/defaults positions."""
        return self.parse_assign()

    def parse_assign(self) -> A.Expr:
        left = self.parse_ternary()
        if self.current.kind is TokenKind.OP and self.current.value in _ASSIGN_OPS:
            op_tok = self.next()
            op = op_tok.value
            value = self.parse_assign()
            if op == "=":
                targets = left if isinstance(left, A.TupleExpr) else [left]
                if isinstance(left, A.TupleExpr):
                    return A.Assign(list(left.elts), value, span=op_tok.span)
                return A.Assign([left], value, span=op_tok.span)
            return A.Assign([left], value, op=op, span=op_tok.span)
        return left

    def parse_ternary(self) -> A.Expr:
        cond = self.parse_nullish()
        if self.check(TokenKind.OP, "?"):
            tok = self.next()
            if self.check(TokenKind.OP, ":"):
                # elvis ?: b
                self.next()
                other = self.parse_assign()
                return A.IfExpr(cond, cond, other, span=tok.span)
            then = self.parse_assign()
            self.expect(TokenKind.OP, ":")
            other = self.parse_assign()
            return A.IfExpr(cond, then, other, span=tok.span)
        return cond

    def parse_nullish(self) -> A.Expr:
        left = self.parse_binary(0)
        while self.check(TokenKind.OP, "??"):
            tok = self.next()
            right = self.parse_binary(0)
            left = A.BinOp("??", left, right, span=tok.span)
        return left

    def parse_binary(self, level: int) -> A.Expr:
        if level >= len(_BIN_PRECEDENCE):
            return self.parse_unary()
        ops = _BIN_PRECEDENCE[level]
        left = self.parse_binary(level + 1)
        while True:
            tok = self.current
            if ((tok.kind is TokenKind.OP or tok.kind is TokenKind.KEYWORD)
                    and tok.value in ops):
                self.next()
                if tok.value == "**":
                    # right-associative power binds tighter than unary on the left
                    left = A.BinOp("**", left, self.parse_binary(level),
                                   span=tok.span)
                    continue
                right = self.parse_binary(level + 1)
                if tok.value == "instanceof":
                    tname = right.id if isinstance(right, A.Name) else "object"
                    left = A.Call(A.Name("isinstance", span=tok.span),
                                  [left, A.Name(tname, span=right.span)],
                                  span=tok.span)
                    continue
                if tok.value == "<>":
                    op = "!="
                elif tok.value == "&&":
                    op = "and"
                elif tok.value == "||":
                    op = "or"
                elif tok.value == ".":
                    op = "concat"
                elif tok.value == "<=>":
                    # spaceship: no direct mapping; approximate with chained checks
                    self.d.warning("W4118", "spaceship operator approximated with "
                                            "an equality comparison", tok.span)
                    op = "=="
                else:
                    op = tok.value
                # PHP comparisons are left-associative (no Python chaining)
                left = A.BinOp(op, left, right, span=tok.span)
                continue
            break
        return left

    def parse_unary(self) -> A.Expr:
        tok = self.current
        if tok.kind is TokenKind.OP and tok.value in ("!", "-", "+", "~", "@", "$",
                                                      "++", "--"):
            if tok.value == "$":
                return self.parse_postfix()
            if tok.value == "@":
                self.next()
                self.d.warning("W4116", "error-suppression operator @ dropped; errors "
                                        "will surface in the target language", tok.span)
                return self.parse_unary()
            if tok.value in ("++", "--"):
                self.next()
                operand = self.parse_unary()
                return A.AssignExpr(operand, A.UnaryOp("pos" if tok.value == "++" else "neg",
                                                       A.Const(1, "int", span=tok.span),
                                                       span=tok.span),
                                    "+=" if tok.value == "++" else "-=",
                                    span=tok.span)
            self.next()
            operand = self.parse_unary()
            op = {"!": "not", "-": "neg", "+": "pos", "~": "bitnot"}[tok.value]
            return A.UnaryOp(op, operand, span=tok.span)
        # cast: (int) $x / (integer) / (float) / (string) / (bool) / (array)
        if tok.kind is TokenKind.PUNCT and tok.value == "(" and \
                self.peek(1).kind is TokenKind.KEYWORD and \
                self.peek(2).kind is TokenKind.PUNCT and self.peek(2).value == ")":
            cast = self.peek(1).value
            if cast in ("int", "integer", "float", "double", "string", "bool",
                        "boolean", "array"):
                self.next()
                self.next()
                self.next()
                name = {"integer": "int", "double": "float", "boolean": "bool"}.get(
                    cast, cast)
                operand = self.parse_unary()
                return A.Call(A.Name(name, span=tok.span), [operand], span=tok.span)
        if tok.kind is TokenKind.PUNCT and tok.value == "(" and \
                self.peek(1).kind is TokenKind.KEYWORD and \
                self.peek(2).kind is TokenKind.OP and self.peek(2).value == ")":
            # (object) cast
            self.next()
            self.next()
            self.next()
            operand = self.parse_unary()
            self.d.unsupported("U4105", "(object) cast is not convertible", tok.span,
                               construct="object-cast")
            return A.UnsupportedExpr("object-cast", span=tok.span)
        return self.parse_postfix()

    def parse_postfix(self) -> A.Expr:
        node = self.parse_primary()
        while True:
            tok = self.current
            if tok.kind is TokenKind.OP and tok.value in ("->", "?->"):
                if tok.value == "?->":
                    self.d.warning("W4117", "null-safe operator ?-> converted to ->",
                                   tok.span)
                self.next()
                name = self.next()
                if self.check(TokenKind.PUNCT, "("):
                    args, kws = self._parse_arg_list()
                    node = A.Call(A.Attribute(node, name.value, span=name.span),
                                  args, span=name.span)
                    node.keywords = kws  # type: ignore[attr-defined]
                else:
                    node = A.Attribute(node, name.value, span=name.span)
                continue
            if tok.kind is TokenKind.OP and tok.value == "::":
                self.next()
                name = self.next()
                if self.check(TokenKind.PUNCT, "("):
                    args, kws = self._parse_arg_list()
                    node = A.Call(A.Attribute(node, name.value, span=name.span),
                                  args, span=name.span)
                    node.keywords = kws  # type: ignore[attr-defined]
                else:
                    node = A.Attribute(node, name.value, span=name.span)
                continue
            if tok.kind is TokenKind.PUNCT and tok.value == "[":
                self.next()
                index: Optional[A.Expr]
                if self.check(TokenKind.PUNCT, "]"):
                    index = None
                else:
                    index = self.parse_expression()
                self.expect(TokenKind.PUNCT, "]")
                if index is None:
                    # $a[] = append target
                    node = A.Index(node, A.Const(None, "null", span=tok.span),
                                   span=tok.span)
                else:
                    node = A.Index(node, index, span=tok.span)
                continue
            if tok.kind is TokenKind.OP and tok.value in ("++", "--"):
                self.next()
                op = "+=" if tok.value == "++" else "-="
                node = A.AssignExpr(
                    node,
                    A.UnaryOp("pos" if tok.value == "++" else "neg",
                              A.Const(1, "int", span=tok.span), span=tok.span),
                    op, span=tok.span)
                continue
            break
        return node

    def _parse_arg_list(self) -> Tuple[List[A.Expr], list]:
        self.expect(TokenKind.PUNCT, "(")
        args: List[A.Expr] = []
        kws: list = []
        while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
            if self.check(TokenKind.PUNCT, "..."):
                self.next()
                args.append(A.Spread(self.parse_assignment(), span=self.current.span))
            else:
                # named argument: $name: value  (PHP 8)
                if self.current.kind is TokenKind.OP and self.current.value == "$" and \
                        self.peek(1).kind is TokenKind.IDENT and \
                        self.peek(2).kind is TokenKind.OP and self.peek(2).value == ":":
                    self.next()
                    kw = self.next().value
                    self.next()
                    kws.append((kw, self.parse_assignment()))
                else:
                    args.append(self.parse_assignment())
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        self.expect(TokenKind.PUNCT, ")")
        return args, kws

    def parse_primary(self) -> A.Expr:
        tok = self.current
        if tok.kind is TokenKind.NUMBER:
            self.next()
            text = tok.value
            if any(c in text for c in ".eE") and not text.startswith("0x"):
                return A.Const(float(text), "float", span=tok.span)
            if text.startswith(("0x", "0X")):
                return A.Const(int(text, 16), "int", span=tok.span)
            if text.startswith(("0b", "0B")):
                return A.Const(int(text, 2), "int", span=tok.span)
            return A.Const(int(text), "int", span=tok.span)
        if tok.kind is TokenKind.STRING:
            self.next()
            return A.Str([tok.value], span=tok.span)
        if tok.kind is TokenKind.TEMPLATE:
            return self._parse_template()
        if tok.kind is TokenKind.OP and tok.value == "$":
            name = self._parse_var_name()
            if self.check(TokenKind.PUNCT, "("):
                # callable variable: $fn($arg)
                args, kws = self._parse_arg_list()
                call = A.Call(name, args, span=tok.span)
                call.keywords = kws  # type: ignore[attr-defined]
                return call
            return name
        if tok.kind is TokenKind.KEYWORD:
            v = tok.value
            if v in ("true", "false"):
                self.next()
                return A.Const(v == "true", "bool", span=tok.span)
            if v == "null":
                self.next()
                return A.Const(None, "none", span=tok.span)
            if v.lower() == "array":
                self.next()
                if self.check(TokenKind.PUNCT, "("):
                    self.next()
                    return self._parse_array_like(")", tok)
                return A.Name("array", span=tok.span)
            if v == "list":
                self.next()
                self.expect(TokenKind.PUNCT, "(")
                return self._parse_array_like(")", tok, tuple_ok=True)
            if v == "new":
                self.next()
                cls = self._parse_type_name()
                args: List[A.Expr] = []
                kws: list = []
                if self.check(TokenKind.PUNCT, "("):
                    args, kws = self._parse_arg_list()
                node = A.NewExpr(cls, args, span=tok.span)
                node.keywords = kws  # type: ignore[attr-defined]
                return node
            if v == "isset" or v == "empty":
                self.next()
                self.expect(TokenKind.PUNCT, "(")
                args = []
                while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                    args.append(self.parse_expression())
                    if not self.accept(TokenKind.PUNCT, ","):
                        break
                self.expect(TokenKind.PUNCT, ")")
                return A.Call(A.Name(v, span=tok.span), args, span=tok.span)
            if v == "unset":
                self.next()
                self.expect(TokenKind.PUNCT, "(")
                targets = []
                while not self.at_eof and not self.check(TokenKind.PUNCT, ")"):
                    targets.append(self.parse_expression())
                    if not self.accept(TokenKind.PUNCT, ","):
                        break
                self.expect(TokenKind.PUNCT, ")")
                return A.Call(A.Name("unset", span=tok.span), targets, span=tok.span)
            if v == "function":
                fn = self._parse_function(is_closure=True, allow_abstract=False)
                return A.FuncExpr(fn.params, fn.body, span=tok.span)  # type: ignore[call-arg]
            if v == "fn":
                self.next()
                self.expect(TokenKind.PUNCT, "(")
                params = self._parse_params()
                self.expect(TokenKind.PUNCT, ")")
                self.expect(TokenKind.OP, "=>")
                body = self.parse_assign()
                return A.Lambda(params, body, span=tok.span)
            if v == "print":
                self.next()
                expr = self.parse_unary()
                return A.Call(A.Name("print", span=tok.span), [expr], span=tok.span)
            if v == "include" or v == "require":
                self.next()
                expr = self.parse_unary()
                self.d.unsupported("U4101", f"{v}() is a side-effecting file include",
                                   tok.span, construct=v)
                return A.UnsupportedExpr(v, span=tok.span)
            if v in ("global", "static", "echo"):
                self.fail(f"unexpected {v} in expression")
            if v == "match":
                return self._parse_match()
            if v in ("abstract", "final", "public", "private", "protected",
                     "readonly", "var", "as"):
                # modifier leaking into expression position
                self.fail(f"unexpected {v}")
            # fall through for other keywords used as names (e.g. list in expr)
        if tok.kind is TokenKind.PUNCT and tok.value == "(":
            self.next()
            if self.check(TokenKind.OP, ":"):
                # ( expr ): not PHP; keep tolerant
                pass
            expr = self.parse_expression()
            self.expect(TokenKind.PUNCT, ")")
            return expr
        if tok.kind is TokenKind.PUNCT and tok.value == "[":
            self.next()
            return self._parse_array_like("]", tok)
        if tok.kind is TokenKind.IDENT:
            self.next()
            name = A.Name(tok.value, span=tok.span)
            if self.check(TokenKind.PUNCT, "("):
                args, kws = self._parse_arg_list()
                call = A.Call(name, args, span=tok.span)
                call.keywords = kws  # type: ignore[attr-defined]
                self._maybe_alias_call(call, tok)
                return call
            return name
        self.fail(f"unexpected {tok.kind.value} {tok.value!r}")

    def _maybe_alias_call(self, call: A.Call, tok: Token) -> None:
        """Rewrite PHP builtins into canonical call shapes."""
        assert isinstance(call.func, A.Name)
        fn = call.func.id
        if fn in _PHP_FN_UNSUPPORTED:
            self.d.unsupported("U4118", f"PHP builtin '{fn}' has no conversion mapping",
                               tok.span, construct=fn)
            call.func = A.Name("__unsupported_php_fn_" + fn, span=tok.span)
            return
        spec = _PHP_FN_ALIASES.get(fn)
        if spec is None:
            return
        kind, target = spec
        if kind == "isinstance":
            if not call.args:
                return
            call.args = [call.args[0], A.Name(target, span=tok.span)]
            call.func = A.Name("isinstance", span=tok.span)
            return
        if kind == "plain":
            if fn == "array_map" and len(call.args) >= 2:
                # array_map(fn, arr) -> array.map(arr, fn)
                call.args = [call.args[1], call.args[0]] + call.args[2:]
            if fn == "array_filter" and len(call.args) >= 2:
                call.args = [call.args[1], call.args[0]] + call.args[2:]
            if fn == "array_key_exists":
                # array_key_exists(k, arr) -> arr.contains-ish? keep plain
                pass
            call.func = A.Name(target, span=tok.span)
        elif kind == "attr":
            if not call.args:
                return
            recv = call.args[0]
            rest = call.args[1:]
            if fn == "implode":
                # implode(glue, arr) -> arr.join(glue)
                if len(call.args) >= 2:
                    recv, rest = call.args[1], [call.args[0]]
                else:
                    return
            if fn == "in_array" or fn == "str_contains":
                # in_array(needle, hay) -> hay.contains(needle)
                if len(call.args) >= 2:
                    recv, rest = call.args[1], [call.args[0]]
            if fn == "array_slice":
                # array_slice(arr, off, len) -> arr.slice(off, off+len)? keep slice off/len
                pass
            call.func = A.Attribute(recv, target, span=tok.span)
            call.args = rest

    def _parse_array_like(self, closer: str, tok: Token,
                          tuple_ok: bool = False) -> A.Expr:
        items: List[A.Expr] = []
        dict_items: List[Tuple[A.Expr, A.Expr]] = []
        is_dict = False
        while not self.at_eof and not self.check(
                TokenKind.PUNCT if closer == "]" else TokenKind.PUNCT, closer):
            if self.check(TokenKind.PUNCT, "..."):
                self.next()
                items.append(A.Spread(self.parse_assignment(), span=tok.span))
            else:
                first = self.parse_assignment()
                if self.check(TokenKind.OP, "=>"):
                    self.next()
                    value = self.parse_assignment()
                    is_dict = True
                    dict_items.append((first, value))
                else:
                    items.append(first)
            if self.accept(TokenKind.PUNCT, ","):
                continue
            break
        self.expect(TokenKind.PUNCT, closer)
        if is_dict:
            return A.DictLit([k for k, _ in dict_items],
                             [v for _, v in dict_items], span=tok.span)
        if tuple_ok and not any(isinstance(i, A.Spread) for i in items):
            return A.TupleExpr(items, span=tok.span)
        return A.ArrayLit(items, span=tok.span)

    def _parse_match(self) -> A.Expr:
        tok = self.next()  # match
        self.expect(TokenKind.PUNCT, "(")
        subject = self.parse_expression()
        self.expect(TokenKind.PUNCT, ")")
        self.skip_newlines()
        self.expect(TokenKind.PUNCT, "{")
        arms: List[Tuple[Optional[A.Expr], A.Expr]] = []
        while not self.at_eof:
            self.skip_newlines()
            if self.check(TokenKind.PUNCT, "}"):
                self.next()
                break
            if self.current.kind is TokenKind.KEYWORD and self.current.value == "default":
                self.next()
                self.skip_newlines()
                if self.check(TokenKind.OP, ":") or self.check(TokenKind.PUNCT, ":"):
                    self.next()
                result = self.parse_expression()
                arms.append((None, result))
                self.accept(TokenKind.PUNCT, ",")
                continue
            patterns: List[A.Expr] = []
            while True:
                patterns.append(self.parse_assignment())
                if self.accept(TokenKind.PUNCT, ","):
                    continue
                break
            self.skip_newlines()
            if self.check(TokenKind.OP, ":") or self.check(TokenKind.PUNCT, ":"):
                self.next()
            else:
                self.expect(TokenKind.OP, ":")
            result = self.parse_expression()
            self.accept(TokenKind.PUNCT, ",")
            if len(patterns) != 1:
                self.d.unsupported("U4119", "match with multiple patterns per arm is "
                                           "not converted", tok.span, construct="match")
                patterns = patterns[:1]
            arms.append((patterns[0], result))
        # desugar to a ternary chain with strict comparisons
        expr: A.Expr = A.Const(None, "none", span=tok.span)
        for pattern, result in reversed(arms):
            if pattern is None:
                expr = result
                continue
            cond = A.Compare(subject, ["==="], [pattern], span=tok.span)
            expr = A.IfExpr(cond, result, expr, span=tok.span)
        return expr

    def _parse_template(self) -> A.Expr:
        tok = self.current
        self.next()
        out: List[object] = []
        last_expr: Optional[A.Expr] = None
        for part in tok.parts or []:
            if isinstance(part, str):
                out.append(part)
                last_expr = None
                continue
            kind, payload = part
            if kind == "$var":
                e: A.Expr = A.Name(payload, span=tok.span)
                out.append(e)
                last_expr = e
            elif kind == "." and last_expr is not None:
                e = A.Attribute(last_expr, payload, span=tok.span)
                out[-1] = e
                last_expr = e
            elif kind == "[" and last_expr is not None:
                inner = self._parse_embedded(payload.strip(), tok)
                e = A.Index(last_expr, inner, span=tok.span)
                out[-1] = e
                last_expr = e
            elif kind == "expr":
                inner = self._parse_embedded(payload.strip(), tok)
                out.append(inner)
                last_expr = inner
            else:
                out.append(str(payload))
                last_expr = None
        merged: List[object] = []
        for p in out:
            if isinstance(p, str) and merged and isinstance(merged[-1], str):
                merged[-1] += p  # type: ignore[index]
            else:
                merged.append(p)
        return A.Str(merged, span=tok.span)

    def _parse_embedded(self, code: str, outer: Token) -> A.Expr:
        from polyconvert.languages.php.lexer import PHPLexer
        d = self.d if isinstance(self.d, DiagnosticBag) else DiagnosticBag()
        # The lexer starts in HTML mode; prefix a PHP open tag so the hole
        # is tokenised as PHP code, then drop the tag token.
        raw_toks = PHPLexer("<?php " + code, self.filename, d).run()
        toks = [t for t in raw_toks
                if t.kind.name not in ("OPEN_TAG", "NEWLINE", "EOF")]
        if not toks:
            toks = raw_toks[-1:]
        sub = PHPParser(toks, self.filename, d)
        try:
            expr = sub.parse_expression()
        except Exception:
            self.d.error("E4106", f"cannot parse interpolation field: {code}",
                         outer.span)
            return A.Name("__interp", span=outer.span)
        return expr

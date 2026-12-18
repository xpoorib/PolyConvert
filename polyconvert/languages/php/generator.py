"""PHP code generator (PolyIR → PHP source)."""

from __future__ import annotations

import re
from typing import List, Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter, escape_double
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.languages._shared import render_type_text

TYPE_MAP = {
    "int": "int", "float": "float", "num": "float", "str": "string",
    "bool": "bool", "list": "array", "dict": "array", "set": "array",
    "tuple": "array", "void": "void", "any": "mixed", "object": "object",
    "func": "callable", "string": "string", "boolean": "bool",
    "array": "array", "double": "float", "long": "int", "short": "int",
    "byte": "int", "char": "string", "null": "?mixed", "number": "float",
}

STDLIB_MAP = {
    "print": "__PRINT__",               # special-cased -> echo
    "len": "count({0})",
    "str": "(string) ({0})",
    "int": "(int) ({0})",
    "float": "(float) ({0})",
    "bool": "(bool) ({0})",
    "abs": "abs({0})",
    "min": "min({*})",
    "max": "max({*})",
    "round": "round({*})",
    "input": "trim(fgets(STDIN))",
    "range": "range({0}, {1})",
    "enumerate": "array_keys({0})",     # approximate: keys only when values unused
    "zip": "__ZIP__",
    "sorted": "__SORTED__",             # special-cased: temporary sort
    "reversed": "array_reverse({0})",
    "sum": "array_sum({0})",
    "open": "file_get_contents({0})",
    "type": "gettype({0})",
    "isinstance": "instanceof {1}",     # special-cased below anyway
    "list": "array_values({0})",
    "dict": "(array) ({0})",
    "set": "array_values(array_unique({0}))",
    "tuple": "array_values({0})",
    "any": "in_array(true, {0}, true)",
    "all": "count(array_filter({0})) == count({0})",
    "map": "array_map({1}, {0})",
    "filter": "array_filter({0}, {1})",
    "ord": "ord({0})",
    "chr": "chr({0})",
    "hex": "dechex({0})",
    "oct": "decoct({0})",
    "bin": "decbin({0})",
    "format": "__FORMAT__",
    "isset": "isset({0})",
    "empty": "empty({0})",
    "exit": "exit({0})",
    "unset": "unset({0})",
    "array.map": "array_map({1}, {0})",
    "array.filter": "array_filter({0}, {1})",
    "array.reduce": "__REDUCE__",
    "array.push": "array_push({0}, {1})",
    "array.pop": "array_pop({0})",
    "array.slice": "array_slice({0}, {1}, {2})",
    "array.join": "implode({1}, {0})",
    "array.index_of": "array_search({1}, {0})",
    "array.keys": "array_keys({0})",
    "array.values": "array_values({0})",
    "array.contains": "in_array({1}, {0})",
    "array.sort": "sort({0})",
    "array.reduce": "__REDUCE__",
    "string.upper": "strtoupper({0})",
    "string.lower": "strtolower({0})",
    "string.split": "explode({1}, {0})",
    "string.replace": "str_replace({1}, {2}, {0})",
    "string.substring": "substr({0}, {1}, {2})",
    "string.index_of": "strpos({0}, {1})",
    "string.trim": "trim({0})",
    "string.includes": "str_contains({0}, {1})",
    "string.char_at": "substr({0}, {1}, 1)",
    "string.length": "strlen({0})",
    "string.concat": "({0} . {1})",
    "string.startswith": "str_starts_with({0}, {1})",
    "string.endswith": "str_ends_with({0}, {1})",
    "string.repeat": "str_repeat({0}, {1})",
    "console.log": "__CONSOLE__",
    "console.error": "__CONSOLE__",
    "console.warn": "__CONSOLE__",
    "sys.exit": "exit({0})",
    "json.encode": "json_encode({0})",
    "json.decode": "json_decode({0}, true)",
    "math.sqrt": "sqrt({0})",
    "math.floor": "floor({0})",
    "math.ceil": "ceil({0})",
    "math.round": "round({0})",
    "math.abs": "abs({0})",
    "math.pow": "pow({0}, {1})",
    "math.max": "max({0}, {1})",
    "math.min": "min({0}, {1})",
    "math.sin": "sin({0})",
    "math.cos": "cos({0})",
    "math.tan": "tan({0})",
    "math.log": "log({0})",
    "math.exp": "exp({0})",
    "math.pi": "M_PI",
    "math.e": "M_E",
    "isinstance.array": "is_array({0})",
    "typeof": "gettype({0})",
    "file.read": "file_get_contents({0})",
    "exception.message": "({0})->getMessage()",
    "exception.code": "({0})->getCode()",
    "array.sort": "sort({0})",
}

_WRAP_RE = re.compile(r"\s(and|or|not|instanceof)\s")


class PHPGenerator:
    def __init__(self, diagnostics: DiagnosticBag):
        self.d = diagnostics
        self._warned = set()
        self._class_depth = 0
        self._scopes: List[set] = [set()]
        self._class_names: set = set()
        self._func_names: set = set()

    @property
    def _scope(self) -> set:
        return self._scopes[-1]

    def _collect_classes(self, node):
        if isinstance(node, I.IRClassDef):
            self._class_names.add(node.name)
        if isinstance(node, I.IRFuncDef) and node.name:
            self._func_names.add(node.name)
        for value in getattr(node, "__dict__", {}).values():
            if isinstance(value, (list, tuple)):
                for item in value:
                    if hasattr(item, "__dict__") and not isinstance(item, (str, bytes)):
                        self._collect_classes(item)
            elif hasattr(value, "__dict__") and not isinstance(value, (str, bytes)):
                self._collect_classes(value)

    def generate(self, module: I.IRModule) -> str:
        w = CodeWriter(indent_unit="    ")
        self._scopes = [set()]
        self._class_names = set()
        self._func_names = set()
        self._collect_classes(module)
        body = [s for s in module.body
                if not isinstance(s, (I.IRImport, I.IRUnsupported))]
        markup_only = bool(body) and all(
            isinstance(s, I.IRStrStmt) and getattr(s, "raw", False) for s in body)
        in_php = not markup_only
        if in_php:
            w.line("<?php")
            w.blank()
        for i, stmt in enumerate(module.body):
            if isinstance(stmt, I.IRStrStmt) and getattr(stmt, "raw", False):
                if in_php:
                    # leave PHP mode, emit markup verbatim, reopen if code remains
                    remaining = [s for s in module.body[i + 1:]
                                 if not isinstance(s, (I.IRImport, I.IRUnsupported))]
                    if any(not (isinstance(s, I.IRStrStmt) and getattr(s, "raw", False))
                           for s in remaining):
                        w.line("?>")
                    else:
                        in_php = False
                    for line in stmt.text.split("\n"):
                        w.line(line)
                    if in_php:
                        w.line("<?php")
                else:
                    for line in stmt.text.split("\n"):
                        w.line(line)
                continue
            self.stmt(w, stmt)
        for comment in module.comments or []:
            w.blank()
            for line in comment.split("\n"):
                w.line(line if line.strip().startswith("//") else "// " + line)
        return w.result()

    def _note_once(self, key, code, msg, span=None, hint=None):
        if key not in self._warned:
            self._warned.add(key)
            self.d.warning(code, msg, span, hint)

    # ----------------------------------------------------------- statements
    def stmt(self, w: CodeWriter, s: I.IRStmt) -> None:
        self._emit_comment(w, s)
        if isinstance(s, I.IRImport):
            w.line(self.render_import(s))
        elif isinstance(s, I.IRVar):
            self._var(w, s)
        elif isinstance(s, I.IRAssign):
            w.line(f"{self.target(s.target)} {s.op or '='} {self.expr(s.value)};")
        elif isinstance(s, I.IRExprStmt):
            if isinstance(s.expr, I.IRStdCall) and (
                    s.expr.name == "print"
                    or s.expr.name in ("console.log", "console.error", "console.warn")):
                args = ", ".join(self.expr(a) for a in s.expr.args)
                if s.expr.name in ("console.error", "console.warn"):
                    self._note_once("console", "W5007",
                                    "console output converted to echo on STDOUT; "
                                    "stderr routing is lost", s.span)
                w.line(f"echo {args};")
            else:
                w.line(self.expr(s.expr) + ";")
        elif isinstance(s, I.IRFuncDef):
            self._func_def(w, s)
        elif isinstance(s, I.IRClassDef):
            self._class_def(w, s)
        elif isinstance(s, I.IRReturn):
            w.line("return" + (f" {self.expr(s.value)}" if s.value is not None else "") + ";")
        elif isinstance(s, I.IRIf):
            test = self.expr(s.test)
            if isinstance(s.test, I.IRBinOp) and s.test.op in ("==", "==="):
                l, r = s.test.left, s.test.right
                if (isinstance(l, I.IRName) and l.id == "__name__"
                        and isinstance(r, I.IRConst) and str(r.value) == "__main__"):
                    self._note_once("main-guard", "W5006",
                                    "Python __main__ guard approximated: the block "
                                    "runs when this file executes (PHP has no "
                                    "__name__)", s.span)
                    for st in s.body:
                        self.stmt(w, st)
                    return
            w.line(f"if ({test}) {{")
            self._block(w, s.body, close=False)
            if not s.orelse:
                w.line("}")
            if s.orelse:
                if len(s.orelse) == 1 and isinstance(s.orelse[0], I.IRIf):
                    # else-if chain
                    node = s.orelse[0]
                    w.line(f"}} elseif ({self.expr(node.test)}) {{")
                    self._block(w, node.body, close=False)
                    rest = node.orelse
                    while len(rest) == 1 and isinstance(rest[0], I.IRIf):
                        n2 = rest[0]
                        w.line(f"}} elseif ({self.expr(n2.test)}) {{")
                        self._block(w, n2.body, close=False)
                        rest = n2.orelse
                    if rest:
                        w.line("} else {")
                        self._block(w, rest, close=False)
                    w.line("}")
                else:
                    w.line("} else {")
                    self._block(w, s.orelse, close=False)
                    w.line("}")
        elif isinstance(s, I.IRWhile):
            w.line(f"while ({self.expr(s.test)}) {{")
            self._block(w, s.body)
        elif isinstance(s, I.IRFor):
            if s.key_target is not None:
                w.line(f"foreach ({self.expr(s.iter)} as {self.target(s.key_target)} => "
                       f"{self.target(s.target)}) {{")
            else:
                w.line(f"foreach ({self.expr(s.iter)} as {self.target(s.target)}) {{")
            self._block(w, s.body)
        elif isinstance(s, I.IRForC):
            init = ""
            if s.init is not None:
                if isinstance(s.init, I.IRVar):
                    init = f"{self.target(s.init.target)} = {self.expr(s.init.value)}"
                elif isinstance(s.init, I.IRAssign):
                    init = (f"{self.target(s.init.target)} {s.init.op or '='} "
                            f"{self.expr(s.init.value)}")
                elif isinstance(s.init, I.IRExprStmt):
                    init = self.expr(s.init.expr)
            test = self.expr(s.test) if s.test is not None else ""
            update = self.expr(s.update) if s.update is not None else ""
            w.line(f"for ({init}; {test}; {update}) {{")
            self._block(w, s.body)
        elif isinstance(s, I.IRBreak):
            w.line("break;")
        elif isinstance(s, I.IRContinue):
            w.line("continue;")
        elif isinstance(s, I.IRTry):
            w.line("try {")
            self._block(w, s.body, close=False)
            if not s.handlers and not s.finalbody:
                w.line("}")
                return
            for h in s.handlers:
                if h.type is None:
                    htype = "Throwable"
                elif hasattr(h.type, "elts"):
                    htype = " | ".join(
                        self.expr(x).lstrip("$") for x in h.type.elts)
                else:
                    htype = self.expr(h.type).lstrip("$")
                name = h.name or "e"
                w.line(f"}} catch ({htype} ${name}) {{")
                self._block(w, h.body, close=False)
            if s.finalbody:
                w.line("} finally {")
                self._block(w, s.finalbody, close=False)
            w.line("}")
        elif isinstance(s, I.IRRaise):
            w.line("throw " + (self.expr(s.exc) if s.exc is not None else "new Exception()") + ";")
        elif isinstance(s, I.IRAssert):
            msg = self.expr(s.msg) if s.msg is not None else "'assertion failed'"
            w.line(f"if (!({self.expr(s.test)})) {{ throw new Exception({msg}); }}")
        elif isinstance(s, I.IRGlobal):
            w.line("global $" + ", $".join(s.names) + ";")
        elif isinstance(s, I.IRDelete):
            w.line("unset(" + ", ".join(self.target(t) for t in s.targets) + ");")
        elif isinstance(s, I.IRPass):
            w.line(";")
        elif isinstance(s, I.IRStrStmt):
            if getattr(s, "raw", False):
                # markup document: raw text is valid (and output) inside PHP
                for line in s.text.split("\n"):
                    w.line(line)
            else:
                w.line(self._string_literal(s.text) + ";")
        elif isinstance(s, I.IRUnsupported):
            w.line(f"// unsupported [{s.construct}]: {s.detail or 'not convertible'}")
        else:
            w.line(f"// unsupported statement {type(s).__name__}")

    def _emit_comment(self, w, node):
        comment = getattr(node, "comment", None)
        if comment:
            for line in comment.split("\n"):
                w.line(line.rstrip())

    def _block(self, w, stmts, close: bool = True):
        with w.indented():
            real = [s for s in stmts if not isinstance(s, I.IRUnsupported)]
            if not stmts or not real:
                if stmts:
                    for s in stmts:
                        self.stmt(w, s)
                w.line("pass;")
            else:
                for s in stmts:
                    self.stmt(w, s)
        if close:
            w.line("}")

    @staticmethod
    def _string_literal(text: str) -> str:
        return '"' + escape_double(text) + '"'

    def _var(self, w, s: I.IRVar):
        name = self.target(s.target)
        if isinstance(s.target, I.IRName) and self._scope is not None:
            self._scope.add(s.target.id)
        value = self.expr(s.value) if s.value is not None else "null"
        kw = {"const": "const", "final": "const"}.get(s.kind)
        exported = ""
        if s.exported in ("named", "default"):
            exported = ""   # no export concept in PHP
        if s.kind == "field":
            w.line(f"{name} = {value};")
            return
        if kw and self._class_depth == 0:
            w.line(f"{kw} {self._plain(name)} = {value};")
            return
        if kw and self._class_depth > 0:
            w.line(f"const {self._plain(name)} = {value};")
            return
        w.line(f"${self._plain(name)} = {value};" if not name.startswith("$")
               else f"{name} = {value};")

    @staticmethod
    def _plain(name: str) -> str:
        return name[1:] if name.startswith("$") else name

    def _func_def(self, w, s: I.IRFuncDef):
        in_class = self._class_depth > 0
        plist = list(s.params)
        # Python methods carry an explicit self/cls parameter; PHP methods do not
        if in_class and not s.is_static and plist and \
                plist[0].name in ("self", "cls", "this", "$this"):
            plist = plist[1:]
        mods = []
        if s.visibility and in_class:
            mods.append(s.visibility)
        if s.is_static and in_class:
            mods.append("static")
        if s.is_async:
            self._note_once("async", "W5001", "async functions are not supported in "
                                               "PHP; the body runs synchronously", s.span)
        name = s.name
        if in_class and name == "__init__":
            name = "__construct"
        if in_class and name == "constructor":
            name = "__construct"
        prefix = (" ".join(mods) + " ") if mods else ""
        if not in_class:
            prefix = ""
        params = ", ".join(self._param(p) for p in plist)
        ret = ""
        if s.returns is not None and not in_class:
            ret = ": " + self.render_type(s.returns)
        elif s.returns is not None and in_class:
            ret = ": " + self.render_type(s.returns)
        w.line(f"{prefix}function {name}({params}){ret} {{")
        self._scopes.append({p.name for p in plist})
        self._block(w, s.body)
        self._scopes.pop()

    def _param(self, p: I.IRParam) -> str:
        if p.name == "*":
            return ""
        prefix = "..." if p.kind == "var" else ""
        text = prefix + "$" + self._plain(p.name)
        if p.default is not None:
            text += " = " + self.expr(p.default)
        return text

    def _class_def(self, w, s: I.IRClassDef):
        mods = []
        if s.is_abstract:
            mods.append("abstract")
        head = (" ".join(mods) + " " if mods else "") + f"class {s.name}"
        bases = [self.expr(b).lstrip("$") for b in s.bases]
        if bases:
            head += f" extends {bases[0]}"
            if len(bases) > 1:
                self._note_once("bases", "W5002", "additional base classes beyond the "
                                                  "first are dropped in PHP", s.span)
        ifaces = [self.expr(b).lstrip("$")
                  for b in getattr(s, "interfaces", []) or []]
        if ifaces:
            head += " implements " + ", ".join(ifaces)
        w.line(head + " {")
        self._class_depth += 1
        with w.indented():
            for st in s.body:
                self.stmt(w, st)
        w.line("}")
        self._class_depth -= 1

    # ----------------------------------------------------------- expressions
    def target(self, e: I.IRExpr) -> str:
        if isinstance(e, (I.IRTuple, I.IRArray)):
            return ", ".join(self.target(x) for x in e.elts)
        return self.expr(e, var=True)

    def render_type(self, ann) -> str:
        if ann is None:
            return ""
        text = self._type_text(ann)
        return render_type_text(text, TYPE_MAP, style="php", void="void")

    @staticmethod
    def _type_text(ann) -> str:
        if isinstance(ann, I.IRStr) and ann.is_plain:
            return ann.plain_value
        if isinstance(ann, I.IRName):
            return ann.id
        if isinstance(ann, I.IRConst) and ann.kind == "str":
            return str(ann.value)
        if isinstance(ann, I.IRIndex):
            return f"{PHPGenerator._type_text(ann.value)}[{PHPGenerator._type_text(ann.index)}]"
        if isinstance(ann, I.IRAttr):
            return f"{PHPGenerator._type_text(ann.value)}.{ann.attr}"
        return "mixed"

    def expr(self, e: Optional[I.IRExpr], var: bool = False) -> str:
        if e is None:
            return "null"
        if isinstance(e, I.IRName):
            if e.id in ("self", "this"):
                return "$this" if var or True else "self"
            if e.id == "super":
                return "parent"
            return "$" + e.id if not e.id.startswith("$") else e.id
        if isinstance(e, I.IRThis):
            return "$this"
        if isinstance(e, I.IRConst):
            return self._const(e)
        if isinstance(e, I.IRStr):
            return self._render_str(e)
        if isinstance(e, I.IRBinOp):
            return self._binop(e)
        if isinstance(e, I.IRUnaryOp):
            op = {"neg": "-", "pos": "+", "not": "!", "bitnot": "~"}[e.op]
            return f"{op}{self._sub(e.operand)}"
        if isinstance(e, I.IRIfExp):
            return f"({self.expr(e.test)} ? {self.expr(e.body)} : {self.expr(e.orelse)})"
        if isinstance(e, I.IRCall):
            return self._call(e)
        if isinstance(e, I.IRStdCall):
            return self._std_call(e)
        if isinstance(e, I.IRAttr):
            base = self.expr(e.value, var=True)
            if isinstance(e.value, I.IRName) and e.value.id in ("self", "this"):
                return f"$this->{e.attr}"
            # static call heuristic: Class::member
            if isinstance(e.value, I.IRName) and e.value.id[:1].isupper():
                return f"{e.value.id}::{e.attr}"
            if isinstance(e.value, I.IRName) and e.value.id in ("math", "Math"):
                return self._math_attr(e.attr)
            return f"{base}->{e.attr}"
        if isinstance(e, I.IRIndex):
            return f"{self.expr(e.value, var=True)}[{self.expr(e.index)}]"
        if isinstance(e, I.IRSlice):
            lo = self.expr(e.lower) if e.lower is not None else "0"
            hi = self.expr(e.upper) if e.upper is not None else "null"
            if e.step is not None:
                self._note_once("slice-step", "W5003", "slice step dropped in PHP "
                                                       "conversion", e.span)
            if e.lower is None and e.upper is None:
                return f"{self.expr(e.value, var=True)}"
            return f"array_slice({self.expr(e.value)}, {lo}, ({hi} === null ? null : ({hi} - {lo})))"
        if isinstance(e, I.IRArray):
            return "[" + ", ".join(self.expr(x) for x in e.elts) + "]"
        if isinstance(e, I.IRSet):
            return "array_values(array_unique([" + ", ".join(self.expr(x) for x in e.elts) + "]))"
        if isinstance(e, I.IRDict):
            items = []
            for k, v in zip(e.keys, e.values):
                if isinstance(k, I.IRSpread):
                    items.append(f"...{self.expr(k.value)}")
                elif isinstance(k, I.IRName):
                    items.append(f'"{k.id}" => {self.expr(v)}')
                elif isinstance(k, I.IRStr) and k.is_plain:
                    items.append(f'"{k.plain_value}" => {self.expr(v)}')
                else:
                    items.append(f"{self.expr(k)} => {self.expr(v)}")
            return "[" + ", ".join(items) + "]"
        if isinstance(e, I.IRTuple):
            return "[" + ", ".join(self.expr(x) for x in e.elts) + "]"
        if isinstance(e, I.IRLambda):
            params = ", ".join(self._param(p) for p in e.params)
            return f"function ({params}) {{ return {self.expr(e.body)}; }}"
        if isinstance(e, I.IRFuncExpr):
            params = ", ".join(self._param(p) for p in e.params)
            body = self.expr(e.body[0].value) if (len(e.body) == 1 and
                                                  isinstance(e.body[0], I.IRReturn)
                                                  and e.body[0].value is not None) else None
            if body is not None:
                return f"function ({params}) use (...) {{ }}" if False else \
                    f"function ({params}) {{ return {body}; }}"
            self.d.unsupported("U5001", "multi-statement function expressions are "
                                       "not converted to PHP expression position",
                               e.span, construct="function-expression")
            return "function () {} /* unsupported */"
        if isinstance(e, I.IRAssignExpr):
            return f"({self.target(e.target)} {e.op or '='} {self.expr(e.value)})"
        if isinstance(e, I.IRSpread):
            return "..." + self.expr(e.value)
        if isinstance(e, I.IRAwait):
            return self.expr(e.value)   # PHP has no await
        if isinstance(e, I.IRYield):
            return "yield" + (f" {self.expr(e.value)}" if e.value is not None else "")
        if isinstance(e, I.IRRegex):
            flags = e.flags.replace("u", "").replace("y", "")
            return f"/{e.pattern}/{flags}"
        if isinstance(e, I.IRNew):
            args = ", ".join(self.expr(a) for a in e.args)
            if isinstance(e.cls, I.IRName):
                cls = e.cls.id
                if cls == "Error":
                    cls = "Exception"
            else:
                cls = self.expr(e.cls)
            return f"new {cls}({args})"
        if isinstance(e, I.IRComprehension):
            return self._comprehension(e)
        if isinstance(e, I.IRUnsupportedExpr):
            return f"null /* unsupported: {e.construct} */"
        return "null /* unrendered */"

    @staticmethod
    def _math_attr(attr: str) -> str:
        mapping = {"pi": "M_PI", "e": "M_E", "tau": "M_PI * 2", "inf": "INF",
                   "nan": "NAN"}
        return mapping.get(attr.lower(), f"M_{attr.upper()}")

    def _sub(self, e: I.IRExpr) -> str:
        text = self.expr(e)
        if isinstance(e, (I.IRBinOp, I.IRIfExp, I.IRLambda, I.IRAssignExpr)):
            return f"({text})"
        return text

    def _binop(self, e: I.IRBinOp) -> str:
        opmap = {"and": "&&", "or": "||", "concat": ".", "not in": None}
        if e.op == "not in":
            return f"!({self.expr(e.left)} in {self.expr(e.right)})"
        if e.op == "===" or e.op == "!==":
            return f"{self._sub(e.left)} {e.op} {self._sub(e.right)}"
        op = opmap.get(e.op, e.op)
        return f"{self._sub(e.left)} {op} {self._sub(e.right)}"

    @staticmethod
    def _const(e: I.IRConst) -> str:
        if e.kind == "str":
            return ("'" + str(e.value)
                    .replace("\\", "\\\\")
                    .replace("'", "\\'")
                    .replace("\n", "\\n")
                    .replace("\r", "\\r")
                    .replace("\t", "\\t") + "'")
        if e.kind == "bool":
            return "true" if e.value else "false"
        if e.kind in ("null", "undefined"):
            return "null"
        if e.kind == "ellipsis":
            return "null /* ... */"
        if isinstance(e.value, float) and e.value.is_integer() and abs(e.value) < 1e16:
            return str(int(e.value))
        return repr(e.value)

    def _render_str(self, e: I.IRStr) -> str:
        if e.is_plain:
            return self._string_literal(e.plain_value)
        out = ['"']
        for part in e.parts:
            if isinstance(part, str):
                out.append(escape_double(part).replace("$", "\\$"))
            else:
                out.append("{$" + self.expr(part)[1:] + "}"
                           if not str(self.expr(part)).startswith("$")
                           else "{" + self.expr(part) + "}")
        out.append('"')
        return "".join(out)

    def _call(self, e: I.IRCall) -> str:
        func = self.expr(e.func)
        args = [self.expr(a) if not isinstance(a, I.IRSpread)
                else "..." + self.expr(a.value) for a in e.args]
        if e.keywords:
            self.d.unsupported("U5002", "keyword arguments are not supported in PHP "
                                       "pre-8.1 style output; passed positionally",
                               e.span, construct="keyword-arguments")
            for _, val in e.keywords:
                args.append(self.expr(val))
        if isinstance(e.func, I.IRName) and e.func.id in self._class_names:
            return f"new {e.func.id}({', '.join(args)})"
        if isinstance(e.func, I.IRName):
            # plain function call: PHP functions are not $-prefixed
            return f"{e.func.id}({', '.join(args)})"
        base = func
        if isinstance(e.func, (I.IRCall, I.IRStdCall, I.IRIfExp, I.IRLambda,
                               I.IRAssignExpr, I.IRComprehension)):
            base = f"({func})"
        return f"{base}({', '.join(args)})"

    def _std_call(self, e: I.IRStdCall) -> str:
        if e.name == "print":
            args = ", ".join(self.expr(a) for a in e.args)
            return f"({args} ? 1 : 1)"   # print as expression: evaluate & return 1
        if e.name in ("console.log", "console.error", "console.warn"):
            self._note_once("console", "W5004", "console output converted to echo; "
                                                "formatting may differ", e.span)
            parts = " . ' ' . ".join(self.expr(a) for a in e.args)
            # in expression position PHP has no echo; degrade to the joined value
            return f"({parts})" if e.args else "''"
        if e.name == "range":
            if len(e.args) == 1:
                return f"range(0, ({self.expr(e.args[0])} - 1))"
            if len(e.args) == 3:
                a, b, st = (self.expr(x) for x in e.args)
                return f"range({a}, {b}, {st})"
        if e.name == "isinstance":
            if len(e.args) >= 2:
                a0 = self.expr(e.args[0])
                a1 = e.args[1]
                prim = {"int": "is_int", "float": "is_float", "num": "is_numeric",
                        "str": "is_string", "bool": "is_bool", "list": "is_array",
                        "dict": "is_array", "null": "is_null", "object": "is_object"}
                if isinstance(a1, I.IRName) and a1.id in prim:
                    return f"{prim[a1.id]}({a0})"
                return f"({a0} instanceof {self.expr(a1).lstrip('$')})"
            return "false"
        if e.name == "zip":
            if len(e.args) == 1:
                return self.expr(e.args[0])
            return "__zip__(" + ", ".join(self.expr(a) for a in e.args) + ")"
        if e.name == "sorted":
            self._note_once("sorted", "W5005", "sorted() approximated with a copy+sort "
                                               "helper expression", e.span)
            arr = self.expr(e.args[0]) if e.args else "[]"
            return f"({arr} === [] ? [] : (function ($a) {{ sort($a); return $a; }})({arr}))"
        if e.name == "format":
            self.d.unsupported("U5003", "string formatting has no direct PHP mapping",
                               e.span, construct="string.format")
            return self.expr(e.args[0]) if e.args else "''"
        tpl = STDLIB_MAP.get(e.name)
        if tpl is None or tpl.startswith("__"):
            self.d.unsupported("U5004", f"builtin '{e.name}' has no PHP mapping",
                               e.span, construct=e.name)
            return "null /* unsupported builtin: " + e.name + " */"
        rendered = self._render_template(tpl, e.args, e.span)
        if _WRAP_RE.search(tpl):
            return f"({rendered})"
        return rendered

    def _render_template(self, tpl: str, args: List[I.IRExpr], span) -> str:
        def replace(m) -> str:
            token = m.group(0)
            if token == "{*}":
                return ", ".join(self.expr(a) for a in args)
            if token.endswith("+"):
                start = int(token[1:-1])
                return ", ".join(self.expr(a) for a in args[start:])
            idx = int(token[1:-1])
            if idx >= len(args):
                self.d.unsupported("U5005", "builtin called with fewer arguments than "
                                           "the target mapping expects", span)
                return "null"
            return self.expr(args[idx])
        return re.sub(r"\{\*\}|\{\d+\+|\{\d+\}", replace, tpl)

    def _comprehension(self, e: I.IRComprehension) -> str:
        target = self.target(e.target) if e.target is not None else "$x"
        iter_ = self.expr(e.iter) if e.iter is not None else "[]"
        conds = "".join(f"if ({self.expr(c)}) " for c in e.ifs)
        if e.kind == "gen":
            self.d.unsupported("U5006", "generator expressions are not converted to "
                                       "PHP", e.span, construct="generator-expression")
            return "[] /* unsupported generator */"
        var = target if target.startswith("$") else "$" + target
        if e.kind == "dict":
            key = self.expr(e.key) if e.key is not None else "''"
            elt = self.expr(e.elt)
            inner = f"{key} => {elt}"
            return (f"array_reduce({iter_} ?? [], function ($acc, {var}) "
                    f"{conds}{{ $acc[] = {inner}; return $acc; }}, [])")
        mapped = self.expr(e.elt)
        if e.kind == "set":
            return (f"array_values(array_unique(array_map(function ({var}) "
                    f"{conds}{{ return {mapped}; }}, {iter_})))")
        return f"array_map(function ({var}) {conds}{{ return {mapped}; }}, {iter_})"

    @staticmethod
    def render_import(s: I.IRImport) -> str:
        module = s.module or ""
        if "/" in module or "\\" in module:
            base = module.replace("\\", "/").rsplit("/", 1)[-1]
            if "." in base:
                base = base.rsplit(".", 1)[0]
            module = base.replace("-", "_")
        module = module.replace(".", "\\")
        parts = []
        for orig, alias in s.names:
            seg = orig.split(".")[-1]
            parts.append(seg + (f" as {alias}" if alias else ""))
        if not parts:
            return f"// import {module} (PHP has no module system)"
        if not module:
            return f"// import {', '.join(parts)} (PHP has no module system)"
        return f"// import {', '.join(parts)} from {module} (PHP has no module system)"

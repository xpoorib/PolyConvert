"""Python code generator (PolyIR → Python source)."""

from __future__ import annotations

import re
from typing import List, Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter, escape_single
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.languages._shared import render_type_text

TYPE_MAP = {
    "int": "int", "float": "float", "num": "float", "str": "str", "bool": "bool",
    "list": "list", "dict": "dict", "set": "set", "tuple": "tuple", "void": "None",
    "any": "Any", "object": "object", "func": "Callable", "str_lit": "str",
    "long": "int", "double": "float", "short": "int", "byte": "int", "char": "str",
    "string": "str", "boolean": "bool", "array": "list", "null": "None",
}

STDLIB_MAP = {
    "print": "print({*})",
    "len": "len({0})",
    "str": "str({0})",
    "int": "int({0})",
    "float": "float({0})",
    "bool": "bool({0})",
    "abs": "abs({0})",
    "min": "min({*})",
    "max": "max({*})",
    "round": "round({*})",
    "input": "input({*})",
    "range": "range({*})",
    "enumerate": "enumerate({*})",
    "zip": "zip({*})",
    "sorted": "sorted({*})",
    "reversed": "reversed({0})",
    "sum": "sum({*})",
    "open": "open({*})",
    "type": "type({0})",
    "isinstance": "isinstance({0}, {1})",
    "list": "list({*})",
    "dict": "dict({*})",
    "set": "set({*})",
    "tuple": "tuple({*})",
    "any": "any({*})",
    "all": "all({*})",
    "map": "map({*})",
    "filter": "filter({*})",
    "ord": "ord({*})",
    "chr": "chr({*})",
    "hex": "hex({*})",
    "oct": "oct({*})",
    "bin": "bin({*})",
    "format": "format({*})",
    "math.sqrt": "math.sqrt({0})",
    "math.floor": "math.floor({0})",
    "math.ceil": "math.ceil({0})",
    "math.round": "round({0})",
    "math.abs": "abs({0})",
    "math.pow": "pow({0}, {1})",
    "math.sin": "math.sin({0})",
    "math.cos": "math.cos({0})",
    "math.tan": "math.tan({0})",
    "math.log": "math.log({0})",
    "math.exp": "math.exp({0})",
    "math.pi": "math.pi",
    "math.e": "math.e",
    "array.map": "list(map({1}, {0}))",
    "array.keys": "list({0}.keys())",
    "array.values": "list({0}.values())",
    "array.contains": "({1} in {0})",
    "array.sort": "{0}.sort()",
    "string.repeat": "({0} * {1})",
    "isinstance.array": "isinstance({0}, (list, dict))",
    "isset": "({0} is not None)",
    "empty": "not ({0})",
    "exit": "sys.exit({0})",
    "file.read": "open({0}).read()",
    "exception.message": "str({0})",
    "exception.code": "0",
    "unset": "del {0}",
    "array.filter": "list(filter({1}, {0}))",
    "array.reduce": "functools.reduce({1}, {0})",
    "typeof": "type({0}).__name__",
    "array.push": "{0}.append({1})",
    "array.pop": "{0}.pop()",
    "array.slice": "{0}[{1}:{2}]",
    "array.join": "({1}).join({0})",
    "array.index_of": "({0}).find({1})",
    "string.upper": "{0}.upper()",
    "string.lower": "{0}.lower()",
    "string.split": "{0}.split({1})",
    "string.replace": "{0}.replace({1}, {2})",
    "string.substring": "{0}[{1}:{2}]",
    "string.index_of": "({0}).find({1})",
    "string.trim": "{0}.strip()",
    "string.includes": "({1} in {0})",
    "string.char_at": "{0}[{1}]",
    "string.length": "len({0})",
    "string.concat": "{0} + {1}",
    "string.startswith": "{0}.startswith({1})",
    "string.endswith": "{0}.endswith({1})",
    "string.format": "({0}).format({1+})",
    "console.log": "print({*})",
    "console.error": "print({*})",
    "console.warn": "print({*})",
    "sys.exit": "sys.exit({0})",
    "json.encode": "json.dumps({0})",
    "json.decode": "json.loads({0})",
}

_AUTO_IMPORT_PREFIXES = (("math.", "import math"), ("sys.", "import sys"),
                         ("json.", "import json"), ("functools.", "import functools"))

#: common exception class names across languages -> Python
EXCEPTION_MAP = {
    "Error": "Exception", "Exception": "Exception", "RuntimeException": "RuntimeException",
    "TypeError": "TypeError", "ValueError": "ValueError", "ArgumentError": "ValueError",
    "IOException": "OSError", "IOException": "OSError", "ArithmeticError": "ArithmeticError",
    "IndexError": "IndexError", "KeyError": "KeyError", "AttributeError": "AttributeError",
}

_WRAP_RE = re.compile(r"\s(in|and|or|not|if|else|is)\s")


class PythonGenerator:
    def __init__(self, diagnostics: DiagnosticBag):
        self.d = diagnostics
        self.auto_imports: List[str] = []
        self._warned = set()
        self._async_depth = 0
        self._class_depth = 0
        self._std_names: set = set()

    # ------------------------------------------------------------------ entry
    def generate(self, module: I.IRModule) -> str:
        self._prescan(module)
        w = CodeWriter(indent_unit="    ")
        body = list(module.body)

        # leading docstring, then auto-imports after any source imports
        idx = 0
        if body and self._is_docstring(body[0]):
            self.stmt(w, body[0])
            idx = 1
        insert_at = idx
        while insert_at < len(body) and isinstance(body[insert_at], I.IRImport):
            insert_at += 1
        for i, stmt in enumerate(body):
            if i == insert_at and self.auto_imports:
                for imp in self.auto_imports:
                    w.line(imp)
                self.auto_imports = []
            self.stmt(w, stmt)
        if self.auto_imports:  # nothing emitted yet
            for imp in self.auto_imports:
                w.line(imp)
        for comment in module.comments or []:
            w.blank()
            for line in comment.split("\n"):
                w.line(line if line.strip().startswith("#") else "# " + line)
        return w.result()

    # --------------------------------------------------------------- helpers
    def _prescan(self, module: I.IRModule) -> None:
        existing = set()
        for node in module.walk():
            if isinstance(node, I.IRImport) and node.module:
                existing.add(node.module)
            if isinstance(node, I.IRStdCall):
                self._std_names.add(node.name)
            if isinstance(node, I.IRRegex):
                self._std_names.add("__regex__")
        for name in sorted(self._std_names):
            if name == "__regex__" and "re" not in existing:
                self.auto_imports.append("import re")
                continue
            for prefix, imp in _AUTO_IMPORT_PREFIXES:
                if name.startswith(prefix) and imp.split()[-1] not in existing:
                    if imp not in self.auto_imports:
                        self.auto_imports.append(imp)
        if module.source_lang in ("javascript", "typescript") and any(
                n.startswith("console.") for n in self._std_names):
            self.d.warning("W1020", "console.log/error/warn converted to print(); "
                                    "output formatting (spaces/newline) may differ",
                           hint="Python print separates arguments with spaces and appends a newline")

    @staticmethod
    def _is_docstring(stmt) -> bool:
        if not isinstance(stmt, I.IRExprStmt):
            return False
        if isinstance(stmt.expr, I.IRStr):
            return stmt.expr.is_plain
        if isinstance(stmt.expr, I.IRConst):
            return stmt.expr.kind == "str"
        return False

    def _note_once(self, key: str, code: str, msg: str, span=None, hint=None) -> None:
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
            if isinstance(s.target, I.IRDict):
                self.d.unsupported("U2201", "dict destructuring assignment is not representable "
                                           "in Python", s.span, construct="dict-destructuring")
                w.line("# unsupported dict destructuring")
                w.line("pass")
                return
            w.line(f"{self.target(s.target)} {s.op or '='} {self.expr(s.value)}")
        elif isinstance(s, I.IRExprStmt):
            if self._is_docstring(s):
                w.line(self._docstring(s.expr))
            elif isinstance(s.expr, I.IRUnsupportedExpr):
                w.line(f"None  # unsupported: {s.expr.construct}")
            elif isinstance(s.expr, I.IRStdCall) and s.expr.name not in STDLIB_MAP:
                w.line(f"None  # unsupported builtin: {s.expr.name}(...)")
            else:
                w.line(self.expr(s.expr))
        elif isinstance(s, I.IRFuncDef):
            self._func_def(w, s)
        elif isinstance(s, I.IRClassDef):
            self._class_def(w, s)
        elif isinstance(s, I.IRReturn):
            w.line("return" + (f" {self.expr(s.value)}" if s.value is not None else ""))
        elif isinstance(s, I.IRIf):
            self._if(w, s)
        elif isinstance(s, I.IRWhile):
            w.line(f"while {self.expr(s.test)}:")
            self._block(w, s.body)
        elif isinstance(s, I.IRFor):
            self._for(w, s)
        elif isinstance(s, I.IRForC):
            self._for_c(w, s)
        elif isinstance(s, I.IRBreak):
            w.line("break")
        elif isinstance(s, I.IRContinue):
            w.line("continue")
        elif isinstance(s, I.IRTry):
            self._try(w, s)
        elif isinstance(s, I.IRRaise):
            text = "raise"
            if s.exc is not None:
                text += " " + self.expr(s.exc)
                if s.cause is not None:
                    text += " from " + self.expr(s.cause)
            w.line(text)
        elif isinstance(s, I.IRAssert):
            text = "assert " + self.expr(s.test)
            if s.msg is not None:
                text += ", " + self.expr(s.msg)
            w.line(text)
        elif isinstance(s, I.IRGlobal):
            w.line(f"global {', '.join(s.names)}")
        elif isinstance(s, I.IRDelete):
            w.line("del " + ", ".join(self.target(t) for t in s.targets))
        elif isinstance(s, I.IRPass):
            w.line("pass")
        elif isinstance(s, I.IRStrStmt):
            w.line(self._string_literal(s.text))
        elif isinstance(s, I.IRUnsupported):
            w.line(f"# unsupported [{s.construct}]: {s.detail or 'not convertible'}")
        else:  # pragma: no cover - defensive
            w.line(f"# unsupported statement {type(s).__name__}")

    def _emit_comment(self, w: CodeWriter, node) -> None:
        comment = getattr(node, "comment", None)
        if comment:
            for line in comment.split("\n"):
                line = line.rstrip()
                w.line(line if line.strip().startswith("#") else "# " + line)

    def _block(self, w: CodeWriter, stmts: List[I.IRStmt]) -> None:
        with w.indented():
            real = [s for s in stmts if not isinstance(s, I.IRUnsupported)]
            if not stmts or not real:
                if stmts:
                    for s in stmts:
                        self.stmt(w, s)
                w.line("pass")
                return
            for s in stmts:
                self.stmt(w, s)

    @staticmethod
    def _docstring(s) -> str:
        if isinstance(s, I.IRConst):
            text = str(s.value)
        else:
            text = s.plain_value
        if '"""' in text:
            body = text.replace('\\', '\\\\').replace('"""', '\\"\\"\\"')
        else:
            body = text
        return f'"""{body}"""'

    @staticmethod
    def _string_literal(text: str) -> str:
        if "\n" in text:
            body = text.replace('\\', '\\\\').replace('"""', '\\"\\"\\"')
            return f'"""{body}"""'
        return "'" + escape_single(text) + "'"

    def _var(self, w: CodeWriter, s: I.IRVar) -> None:
        if isinstance(s.target, (I.IRTuple, I.IRArray, I.IRDict, I.IRSet)):
            if isinstance(s.target, I.IRDict):
                self.d.unsupported("U2201", "dict destructuring is not representable in "
                                           "Python; declaration replaced with 'pass'",
                                   s.span, construct="dict-destructuring")
                w.line("# unsupported dict destructuring")
                w.line("pass")
                return
            pat = ", ".join(self.target(e) for e in s.target.elts)
            w.line(f"{pat} = {self.expr(s.value) if s.value is not None else 'None'}")
            return
        name = self.target(s.target)
        ann = f": {self.render_type(s.annotation)}" if s.annotation is not None else ""
        if s.value is None:
            if ann and self._class_depth > 0:
                w.line(f"{name}{ann}")      # uninitialized typed field
            else:
                w.line(f"{name}{ann} = None")
        elif s.annotation is not None:
            w.line(f"{name}{ann} = {self.expr(s.value)}")
        else:
            w.line(f"{name} = {self.expr(s.value)}")

    def _func_def(self, w: CodeWriter, s: I.IRFuncDef) -> None:
        for dec in s.decorators:
            w.line("@" + self.expr(dec))
        name = s.name
        in_class = self._class_depth > 0
        if in_class and name in ("constructor", "__construct"):
            name = "__init__"
        if s.property_kind == "get" and in_class:
            w.line("@property")
        elif s.property_kind == "set" and in_class:
            w.line(f"@{name}.setter")
        if s.is_static or any(self._is_name(d, "staticmethod") for d in s.decorators):
            w.line("@staticmethod")
        prefix = "async def" if s.is_async else "def"
        params_list = list(s.params)
        has_self = any(p.name in ("self", "cls") for p in params_list[:1])
        needs_self = (in_class and not s.is_static and not has_self
                      and not any(self._is_name(d, "staticmethod")
                                  for d in s.decorators))
        if needs_self:
            params_list = [I.IRParam("self")] + params_list
        params = ", ".join(self._param(p) for p in params_list)
        ret = f" -> {self.render_type(s.returns)}" if s.returns is not None else ""
        w.line(f"{prefix} {name}({params}){ret}:")
        if s.is_async:
            self._async_depth += 1
        self._block(w, s.body)
        if s.is_async:
            self._async_depth -= 1

    @staticmethod
    def _is_name(dec: I.IRExpr, name: str) -> bool:
        return isinstance(dec, I.IRName) and dec.id == name

    def _class_def(self, w: CodeWriter, s: I.IRClassDef) -> None:
        for dec in s.decorators:
            w.line("@" + self.expr(dec))
        bases = [self.expr(b) for b in s.bases] + [self.expr(b) for b in s.interfaces]
        head = f"class {s.name}({', '.join(bases)})" if bases else f"class {s.name}:"
        if not bases:
            w.line(head)
        else:
            w.line(head + ":")
        self._class_depth += 1
        self._block(w, s.body)
        self._class_depth -= 1

    def _param(self, p: I.IRParam) -> str:
        if p.name == "*":
            return "*"
        prefix = "*" if p.kind == "var" else ("**" if p.kind == "kwvar" else "")
        text = prefix + p.name
        if p.annotation is not None:
            text += ": " + self.render_type(p.annotation)
        if p.default is not None:
            text += " = " + self.expr(p.default)
        return text

    def _if(self, w: CodeWriter, s: I.IRIf) -> None:
        w.line(f"if {self.expr(s.test)}:")
        self._block(w, s.body)
        orelse = s.orelse
        while len(orelse) == 1 and isinstance(orelse[0], I.IRIf):
            node = orelse[0]
            w.line(f"elif {self.expr(node.test)}:")
            self._block(w, node.body)
            orelse = node.orelse
        if orelse:
            w.line("else:")
            self._block(w, orelse)

    def _for(self, w: CodeWriter, s: I.IRFor) -> None:
        if s.key_target is not None:
            self._note_once("foreach-items", "W1013",
                            "key/value foreach converted to '.items()'; "
                            "verify the iterable is a mapping",
                            s.span)
            pair = f"{self.target(s.key_target)}, {self.target(s.target)}"
            w.line(f"for {pair} in ({self.expr(s.iter)}).items():")
        else:
            w.line(f"for {self.target(s.target)} in {self.expr(s.iter)}:")
        self._block(w, s.body)

    def _for_c(self, w: CodeWriter, s: I.IRForC) -> None:
        if s.init is not None:
            self.stmt(w, s.init)
        test = self.expr(s.test) if s.test is not None else "True"
        w.line(f"while {test}:")
        with w.indented():
            if not s.body:
                w.line("pass")
            else:
                for st in s.body:
                    if isinstance(st, I.IRContinue):
                        self._note_once("for-continue", "W1014",
                                        "'continue' inside a converted C-style loop skips the "
                                        "increment; hoist the update if needed", st.span)
                for st in s.body:
                    self.stmt(w, st)
            if s.update is not None:
                if isinstance(s.update, I.IRAssignExpr):
                    w.line(f"{self.target(s.update.target)} {s.update.op or '='} "
                           f"{self.expr(s.update.value)}")
                elif isinstance(s.update, I.IRExprStmt):
                    w.line(self.expr(s.update.expr))
                else:
                    self.stmt(w, s.update)

    def _try(self, w: CodeWriter, s: I.IRTry) -> None:
        w.line("try:")
        self._block(w, s.body)
        for h in s.handlers:
            head = "except"
            if h.type is not None:
                head += " " + self.expr(h.type)
            elif h.name:
                head += " Exception"   # JS catch has no type; use the base class
            if h.name:
                head += " as " + h.name
            w.line(head + ":")
            self._block(w, h.body)
        if s.finalbody:
            w.line("finally:")
            self._block(w, s.finalbody)

    @staticmethod
    def render_import(s: I.IRImport) -> str:
        parts = [orig + (f" as {alias}" if alias else "") for orig, alias in s.names]
        module = s.module or ""
        # file-style module specs (./util.js, lib/helpers.py) become module names
        if module and ("/" in module or "\\" in module):
            base = module.replace("\\", "/").rsplit("/", 1)[-1]
            if "." in base:
                base = base.rsplit(".", 1)[0]
            module = base.replace("-", "_")
            if s.names:
                return f"from {module} import {', '.join(parts)}"
            return f"import {module}"
        if s.module is None and s.level == 0:
            return "import " + ", ".join(parts)
        dots = "." * s.level
        if s.names == [("*", None)]:
            return f"from {dots}{module} import *"
        if s.level == 0 and "." in module:
            # non-relative dotted module (e.g. C header 'stdio.h') is not
            # a Python package path — keep output parseable as a comment
            return f"# unsupported import {module}"
        return f"from {dots}{module} import {', '.join(parts)}"

    # ----------------------------------------------------------- expressions
    def render_type(self, ann: Optional[I.IRExpr]) -> str:
        if ann is None:
            return "Any"
        text = self._type_text(ann)
        return render_type_text(text, TYPE_MAP, style="bracket", void="None")

    @staticmethod
    def _type_text(ann: I.IRExpr) -> str:
        if isinstance(ann, I.IRStr) and ann.is_plain:
            return ann.plain_value
        if isinstance(ann, I.IRName):
            return ann.id
        if isinstance(ann, I.IRConst) and ann.kind == "str":
            return str(ann.value)
        if isinstance(ann, I.IRIndex):
            return f"{PythonGenerator._type_text(ann.value)}[{PythonGenerator._type_text(ann.index)}]"
        if isinstance(ann, I.IRAttr):
            return f"{PythonGenerator._type_text(ann.value)}.{ann.attr}"
        return "Any"

    def target(self, e: I.IRExpr) -> str:
        """Render an assignment target (tuple patterns without parens)."""
        if isinstance(e, (I.IRTuple, I.IRArray)):
            return ", ".join(self.target(x) for x in e.elts)
        if isinstance(e, I.IRDict):
            return "{...}"
        return self.expr(e)

    def expr(self, e: Optional[I.IRExpr]) -> str:
        if e is None:
            return "None"
        if isinstance(e, I.IRName):
            return e.id
        if isinstance(e, I.IRThis):
            return "self"
        if isinstance(e, I.IRConst):
            return self._const(e)
        if isinstance(e, I.IRStr):
            return self._render_str(e)
        if isinstance(e, I.IRBinOp):
            null_side = ((isinstance(e.left, I.IRConst) and e.left.kind in ("null", "undefined"))
                         or (isinstance(e.right, I.IRConst) and e.right.kind in ("null", "undefined")))
            if null_side and e.op == "===":
                return f"{self._sub(e.left)} is {self._sub(e.right)}"
            if null_side and e.op == "!==":
                return f"{self._sub(e.left)} is not {self._sub(e.right)}"
            op = {"concat": "+", "===": "==", "!==": "!=", "not in": "not in",
                  "&&": "and", "||": "or"}.get(e.op, e.op)
            if e.op == "concat":
                # PHP/JS '.' and '+' coerce; wrap non-string arithmetic operands
                left = self._concat_operand(e.left)
                right = self._concat_operand(e.right)
                return f"{left} {op} {right}"
            return f"{self._sub(e.left)} {op} {self._sub(e.right)}"
        if isinstance(e, I.IRUnaryOp):
            op = {"neg": "-", "pos": "+", "not": "not", "bitnot": "~"}[e.op]
            if op == "not":
                return f"not {self._sub(e.operand)}"
            return f"{op}{self._sub(e.operand)}"
        if isinstance(e, I.IRIfExp):
            return f"({self.expr(e.body)} if {self.expr(e.test)} else {self.expr(e.orelse)})"
        if isinstance(e, I.IRCall):
            return self._call(e)
        if isinstance(e, I.IRStdCall):
            return self._std_call(e)
        if isinstance(e, I.IRAttr):
            return f"{self._sub(e.value)}.{e.attr}"
        if isinstance(e, I.IRIndex):
            return f"{self._sub(e.value)}[{self.expr(e.index)}]"
        if isinstance(e, I.IRSlice):
            lower = self.expr(e.lower) if e.lower is not None else ""
            upper = self.expr(e.upper) if e.upper is not None else ""
            step = f":{self.expr(e.step)}" if e.step is not None else ""
            return f"{self._sub(e.value)}[{lower}:{upper}{step}]"
        if isinstance(e, I.IRArray):
            return "[" + ", ".join(self.expr(x) for x in e.elts) + "]"
        if isinstance(e, I.IRSet):
            if not e.elts:
                return "set()"
            return "{" + ", ".join(self.expr(x) for x in e.elts) + "}"
        if isinstance(e, I.IRDict):
            items = []
            for k, v in zip(e.keys, e.values):
                if isinstance(k, I.IRSpread):
                    items.append("**" + self.expr(k.value))
                elif isinstance(k, I.IRName):
                    # JS identifier keys are string keys: {x: 1} -> {"x": 1}
                    items.append(f'"{k.id}": {self.expr(v)}')
                else:
                    items.append(f"{self.expr(k)}: {self.expr(v)}")
            return "{" + ", ".join(items) + "}"
        if isinstance(e, I.IRTuple):
            if len(e.elts) == 1:
                return f"({self.expr(e.elts[0])},)"
            return "(" + ", ".join(self.expr(x) for x in e.elts) + ")"
        if isinstance(e, I.IRLambda):
            params = ", ".join(self._lambda_param(p) for p in e.params)
            return f"lambda {params}: {self.expr(e.body)}" if params else f"lambda: {self.expr(e.body)}"
        if isinstance(e, I.IRFuncExpr):
            return self._func_expr(e)
        if isinstance(e, I.IRAssignExpr):
            if e.op:
                self.d.unsupported("U2202", "augmented assignment expression is not valid Python",
                                   e.span, construct="assign-expr")
                return "None"
            return f"({self.target(e.target)} := {self.expr(e.value)})"
        if isinstance(e, I.IRSpread):
            return "*" + self.expr(e.value)
        if isinstance(e, I.IRAwait):
            if self._async_depth == 0:
                self._note_once("await", "W3110", "'await' used outside an async function; "
                                                  "output may be invalid", e.span)
            return f"await {self._sub(e.value)}"
        if isinstance(e, I.IRYield):
            if e.value is None:
                return "yield"
            return ("yield from " if e.from_iter else "yield ") + self.expr(e.value)
        if isinstance(e, I.IRNew):
            cls = self.expr(e.cls)
            if isinstance(e.cls, I.IRName):
                cls = EXCEPTION_MAP.get(e.cls.id, e.cls.id)
            args = ", ".join(self.expr(a) for a in e.args)
            return f"{cls}({args})"
        if isinstance(e, I.IRRegex):
            flags = ""
            if "i" in e.flags:
                flags += ", re.IGNORECASE"
            if "m" in e.flags:
                flags += ", re.MULTILINE"
            if "s" in e.flags:
                flags += ", re.DOTALL"
            self._note_once("regex", "W1021", "regular expression converted to "
                                              "re.compile(...); match semantics may differ")
            return f"re.compile(r'{e.pattern}'{flags})"
        if isinstance(e, I.IRComprehension):
            return self._comprehension(e)
        if isinstance(e, I.IRUnsupportedExpr):
            return "None"
        return "None  # unrendered expression"

    def _concat_operand(self, e: I.IRExpr) -> str:
        """Wrap arithmetic operands so ``+`` string concatenation stays valid."""
        if isinstance(e, I.IRBinOp) and e.op in ("+", "-", "*", "/", "//", "%", "**"):
            return f"str({self.expr(e)})"
        if isinstance(e, I.IRConst) and e.kind in ("int", "float"):
            return repr(e.value) if isinstance(e.value, str) else f"str({e.value})"
        if isinstance(e, I.IRUnaryOp) and e.op in ("neg", "pos"):
            return f"str({self.expr(e)})"
        return self._sub(e)

    def _sub(self, e: I.IRExpr) -> str:
        text = self.expr(e)
        if text.startswith("("):
            return text
        if isinstance(e, (I.IRBinOp, I.IRIfExp, I.IRLambda, I.IRAssignExpr)) or \
                (isinstance(e, I.IRUnaryOp) and e.op == "not"):
            return f"({text})"
        return text

    @staticmethod
    def _const(e: I.IRConst) -> str:
        if e.kind == "str":
            return "'" + escape_single(str(e.value)) + "'"
        if e.kind == "bool":
            return "True" if e.value else "False"
        if e.kind in ("null", "undefined"):
            return "None"
        if e.kind == "ellipsis":
            return "..."
        if isinstance(e.value, float) and e.value.is_integer() and abs(e.value) < 1e16:
            return repr(e.value)
        return repr(e.value)

    def _render_str(self, e: I.IRStr) -> str:
        if e.is_plain:
            return self._string_literal(e.plain_value)
        # interpolated: build an f-string
        lits = [p for p in e.parts if isinstance(p, str)]
        exprs = [p for p in e.parts if not isinstance(p, str)]
        has_backslash = any("\\" in lit for lit in lits)
        if has_backslash:
            self._note_once("fstr-bs", "W1022", "f-string literal contains a backslash; "
                                                "requires Python 3.12+", e.span)
        delim = self._choose_delim(lits, exprs)
        out = [f"f{delim}"]
        expr_idx = 0
        for idx, part in enumerate(e.parts):
            if isinstance(part, str):
                out.append(self._fstring_literal(part, delim))
            else:
                spec = e.specs.get(idx, "")
                body = self.expr(part)
                if delim in body and delim == '"':
                    body = body.replace('"', "'") if "'" not in body else body
                out.append("{" + body + spec + "}")
                expr_idx += 1
        out.append(delim)
        return "".join(out)

    @staticmethod
    def _choose_delim(lits: List[str], exprs: List[I.IRExpr]) -> str:
        joined = "".join(lits)
        expr_text = " ".join(PythonGenerator.expr_of(x) for x in exprs)
        has_sq, has_dq = "'" in joined, '"' in joined
        expr_sq, expr_dq = "'" in expr_text, '"' in expr_text
        if has_dq and not has_sq and not expr_sq:
            return "'"
        if has_sq and not has_dq and not expr_dq:
            return '"'
        return '"'

    @staticmethod
    def expr_of(e: I.IRExpr) -> str:
        # lightweight text probe for quote selection (no side effects)
        if isinstance(e, I.IRConst) and e.kind == "str":
            return str(e.value)
        if isinstance(e, I.IRName):
            return e.id
        if isinstance(e, I.IRStr):
            return "".join(p for p in e.parts if isinstance(p, str))
        return ""

    @staticmethod
    def _fstring_literal(text: str, delim: str) -> str:
        out = []
        for ch in text:
            if ch == delim:
                out.append("\\" + ch)
            elif ch == "\\":
                out.append("\\\\")
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
        return "".join(out)

    def _call(self, e: I.IRCall) -> str:
        func = self.expr(e.func)
        # call on a regex literal: re.compile(...).search(arg)
        if isinstance(e.func, I.IRRegex):
            base = self.expr(e.func)
            if e.args:
                return f"{base}.search({self.expr(e.args[0])})"
            return base
        args = []
        for a in e.args:
            args.append(self.expr(a) if not isinstance(a, I.IRSpread) else "*" + self.expr(a.value))
        for name, val in e.keywords:
            if name == "**":
                args.append("**" + self.expr(val.value if isinstance(val, I.IRSpread) else val))
            elif isinstance(val, I.IRSpread):
                args.append("**" + self.expr(val.value))
            else:
                args.append(f"{name}={self.expr(val)}")
        base = func if func.startswith("(") else self._sub(e.func) if not func.isidentifier() \
            and not func.startswith(("self.", "super(", "print(", "len(", "str(", "int(")) else func
        # parenthesise complex callables like (f())(x)
        if isinstance(e.func, (I.IRCall, I.IRStdCall, I.IRIfExp, I.IRLambda, I.IRAssignExpr)):
            base = f"({func})"
        return f"{base}({', '.join(args)})"

    def _std_call(self, e: I.IRStdCall) -> str:
        tpl = STDLIB_MAP.get(e.name)
        if tpl is None or tpl.startswith("__"):
            self.d.unsupported("U2203", f"builtin '{e.name}' has no Python mapping",
                               e.span, construct=e.name)
            return "None"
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
                self.d.unsupported("U2204", "builtin called with fewer arguments than the "
                                           "target mapping expects", span)
                return "None"
            return self.expr(args[idx])
        return re.sub(r"\{\*\}|\{\d+\+|\{\d+\}", replace, tpl)

    def _lambda_param(self, p: I.IRParam) -> str:
        """Lambda parameters cannot carry annotations or defaults in Python."""
        if p.name == "*":
            return ""
        if p.default is not None or p.annotation is not None:
            self._note_once("lambda-ann", "W1023",
                            "parameter annotation/default dropped inside a lambda "
                            "(Python lambdas cannot declare them)", getattr(p, "span", None))
        if p.kind == "var":
            return "*" + p.name
        if p.kind == "kwvar":
            return "**" + p.name
        return p.name

    def _func_expr(self, e: I.IRFuncExpr) -> str:
        if e.is_async:
            self.d.unsupported("U2205", "async function expressions are not supported in Python "
                                       "expression position", e.span, construct="async-function-expr")
            return "None  # unsupported async function expression"
        if len(e.body) == 1 and isinstance(e.body[0], I.IRReturn) and e.body[0].value is not None:
            params = ", ".join(self._lambda_param(p) for p in e.params)
            return f"(lambda {params}: {self.expr(e.body[0].value)})"
        self.d.unsupported("U2206", "multi-statement function expressions cannot be placed in a "
                                   "Python expression; hoist to a module-level def",
                           e.span, construct="function-expression")
        return "None  # unsupported function expression"

    def _comprehension(self, e: I.IRComprehension) -> str:
        target = self.target(e.target) if e.target is not None else "_"
        iter_ = self.expr(e.iter) if e.iter is not None else "[]"
        conds = "".join(f" if {self.expr(c)}" for c in e.ifs)
        if e.kind == "dict":
            if e.key is None:
                return "{None: None}"
            return "{" + self.expr(e.key) + ": " + self.expr(e.elt) + \
                   f" for {target} in {iter_}" + conds + "}"
        prefix = {"list": "[", "set": "{", "gen": "("}[e.kind]
        closer = {"list": "]", "set": "}", "gen": ")"}[e.kind]
        elt = self.expr(e.elt) if e.elt is not None else ""
        return f"{prefix}{elt} for {target} in {iter_}{conds}{closer}"

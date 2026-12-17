"""JavaScript code generator (PolyIR → JavaScript source)."""

from __future__ import annotations

import re
from typing import List, Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter, escape_double, escape_backtick
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.languages._shared import render_type_text

TYPE_MAP = {
    "int": "number", "float": "number", "num": "number", "str": "string",
    "bool": "boolean", "list": "Array", "dict": "Object", "set": "Set", "tuple": "Array",
    "void": "void", "any": "any", "object": "object", "func": "Function",
    "string": "string", "boolean": "boolean", "array": "Array", "double": "number",
    "long": "number", "short": "number", "byte": "number", "char": "string",
    "null": "null", "long": "number",
}

STDLIB_MAP = {
    "print": "console.log({*})",
    "len": "({0}).length",
    "str": "String({0})",
    "int": "Math.trunc(Number({0}))",
    "float": "Number({0})",
    "bool": "Boolean({0})",
    "abs": "Math.abs({0})",
    "min": "Math.min({*})",
    "max": "Math.max({*})",
    "round": "Math.round({*})",
    "input": "prompt({*})",
    "range": "__RANGE__",           # special-cased in _std_call
    "enumerate": "({0}).map((_v, _i) => [_i, _v])",
    "zip": "Array.from({length: Math.min(...({0}).map(a => a.length))}, (_, i) => ["
           "{0}.map(a => a[i])])".replace("{0}", "arguments"),  # replaced below
    "sorted": "[...({0})].sort()",
    "reversed": "[...({0})].reverse()",
    "sum": "({0}).reduce((a, b) => a + b, 0)",
    "open": "require('fs').readFileSync({0}, 'utf8')",
    "type": "typeof ({0})",
    "isinstance": "__instanceof__",  # special-cased
    "list": "[...({0})]",
    "dict": "Object.fromEntries({0})",
    "set": "new Set({0})",
    "tuple": "[...({0})]",
    "any": "({0}).some(Boolean)",
    "all": "({0}).every(Boolean)",
    "map": "({0}).map({1})",
    "filter": "({0}).filter({1})",
    "ord": "({0}).charCodeAt(0)",
    "chr": "String.fromCharCode({0})",
    "hex": "({0}).toString(16)",
    "oct": "({0}).toString(8)",
    "bin": "({0}).toString(2)",
    "format": "__FORMAT__",          # unmapped on purpose -> U
    "math.sqrt": "Math.sqrt({0})",
    "math.floor": "Math.floor({0})",
    "math.max": "Math.max({0}, {1})",
    "math.min": "Math.min({0}, {1})",
    "math.ceil": "Math.ceil({0})",
    "math.round": "Math.round({0})",
    "math.abs": "Math.abs({0})",
    "math.pow": "Math.pow({0}, {1})",
    "math.sin": "Math.sin({0})",
    "math.cos": "Math.cos({0})",
    "math.tan": "Math.tan({0})",
    "math.log": "Math.log({0})",
    "math.exp": "Math.exp({0})",
    "math.pi": "Math.PI",
    "math.e": "Math.E",
    "array.map": "({0}).map({1})",
    "array.keys": "Object.keys({0})",
    "array.values": "Object.values({0})",
    "array.contains": "({0}).includes({1})",
    "array.sort": "({0}).sort()",
    "string.repeat": "({0}).repeat({1})",
    "isinstance.array": "Array.isArray({0})",
    "isset": "({0} != null)",
    "empty": "(!{0})",
    "exit": "process.exit({0})",
    "file.read": "require('fs').readFileSync({0}, 'utf8')",
    "exception.message": "({0}).message",
    "exception.code": "({0}).code ?? 0",
    "unset": "delete {0}",
    "array.filter": "({0}).filter({1})",
    "array.reduce": "({0}).reduce({1})",
    "array.push": "({0}).push({1})",
    "array.pop": "({0}).pop()",
    "array.slice": "({0}).slice({1}, {2})",
    "array.join": "({0}).join({1})",
    "array.index_of": "({0}).indexOf({1})",
    "string.upper": "({0}).toUpperCase()",
    "string.lower": "({0}).toLowerCase()",
    "string.split": "({0}).split({1})",
    "string.replace": "({0}).replace({1}, {2})",
    "string.substring": "({0}).substring({1}, {2})",
    "string.index_of": "({0}).indexOf({1})",
    "string.trim": "({0}).trim()",
    "string.includes": "({0}).includes({1})",
    "string.char_at": "({0}).charAt({1})",
    "string.length": "({0}).length",
    "string.concat": "({0}) + ({1})",
    "string.startswith": "({0}).startsWith({1})",
    "string.endswith": "({0}).endsWith({1})",
    "console.log": "console.log({*})",
    "console.error": "console.error({*})",
    "console.warn": "console.warn({*})",
    "sys.exit": "process.exit({0})",
    "json.encode": "JSON.stringify({0})",
    "json.decode": "JSON.parse({0})",
    "typeof": "typeof {0}",
}

# remove the placeholder zip entry (implemented specially)
STDLIB_MAP["zip"] = "__ZIP__"

_WRAP_RE = re.compile(r"\s(in|instanceof|and|or|not|if|else)\s")


class JSGenerator:
    def __init__(self, diagnostics: DiagnosticBag):
        self.d = diagnostics
        self._warned = set()
        self._class_depth = 0
        self._async_depth = 0
        self._fn_stack: List[dict] = []   # declared-name scopes (innermost last)
        self._class_names: set = set()

    @property
    def _scope(self) -> set:
        return self._fn_stack[-1] if self._fn_stack else set()

    # ------------------------------------------------------------------ entry
    def generate(self, module: I.IRModule) -> str:
        self._class_names = set()
        self._fn_stack = [set()]     # module scope
        self._collect_classes(module)
        w = CodeWriter(indent_unit="  ")
        for stmt in module.body:
            self.stmt(w, stmt)
        for comment in module.comments or []:
            w.blank()
            for line in comment.split("\n"):
                w.line(line if line.strip().startswith("//") else "// " + line)
        return w.result()

    def _collect_classes(self, node):
        if isinstance(node, I.IRClassDef):
            self._class_names.add(node.name)
        for value in getattr(node, "__dict__", {}).values():
            if isinstance(value, (list, tuple)):
                for item in value:
                    if isinstance(item, I.IRNode) or hasattr(item, "__dict__"):
                        self._collect_classes(item)
            elif hasattr(value, "__dict__") and not isinstance(value, (str, bytes)):
                self._collect_classes(value)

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
            prefix = ""
            if (isinstance(s.target, I.IRName) and (s.op or "=") == "="
                    and s.target.id not in self._scope
                    and self._class_depth == 0):
                prefix = "let "
                self._scope.add(s.target.id)
            w.line(f"{prefix}{self.target(s.target)} {s.op or '='} "
                   f"{self.expr(s.value)};")
        elif isinstance(s, I.IRExprStmt):
            w.line(self.expr(s.expr) + ";")
        elif isinstance(s, I.IRFuncDef):
            self._func_def(w, s)
        elif isinstance(s, I.IRClassDef):
            self._class_def(w, s)
        elif isinstance(s, I.IRReturn):
            w.line("return" + (f" {self.expr(s.value)}" if s.value is not None else "") + ";")
        elif isinstance(s, I.IRIf):
            self._if(w, s)
        elif isinstance(s, I.IRWhile):
            w.line(f"while ({self.expr(s.test)}) {{")
            self._block(w, s.body)
        elif isinstance(s, I.IRFor):
            self._for(w, s)
        elif isinstance(s, I.IRForC):
            self._for_c(w, s)
        elif isinstance(s, I.IRBreak):
            w.line("break;")
        elif isinstance(s, I.IRContinue):
            w.line("continue;")
        elif isinstance(s, I.IRTry):
            self._try(w, s)
        elif isinstance(s, I.IRRaise):
            w.line("throw " + (self.expr(s.exc) if s.exc is not None else "new Error()") + ";")
        elif isinstance(s, I.IRAssert):
            msg = self.expr(s.msg) if s.msg is not None else '"assertion failed"'
            w.line(f"if (!({self.expr(s.test)})) {{ throw new Error({msg}); }}")
        elif isinstance(s, I.IRGlobal):
            w.line(f"// global declaration (no JS equivalent): {', '.join(s.names)}")
        elif isinstance(s, I.IRDelete):
            w.line("delete " + ", ".join(self.target(t) for t in s.targets) + ";")
        elif isinstance(s, I.IRPass):
            w.line(";")
        elif isinstance(s, I.IRStrStmt):
            w.line(self._string_literal(s.text) + ";")
        elif isinstance(s, I.IRUnsupported):
            w.line(f"// unsupported [{s.construct}]: {s.detail or 'not convertible'}")
        else:  # pragma: no cover
            w.line(f"// unsupported statement {type(s).__name__}")

    def _emit_comment(self, w, node):
        comment = getattr(node, "comment", None)
        if comment:
            for line in comment.split("\n"):
                line = line.rstrip()
                w.line(line if line.strip().startswith("//") else "// " + line)

    def _block(self, w, stmts, close: bool = True):
        with w.indented():
            real = [s for s in stmts if not isinstance(s, I.IRUnsupported)]
            if not stmts or not real:
                if stmts:
                    for s in stmts:
                        self.stmt(w, s)
                w.line(";")
            else:
                for s in stmts:
                    self.stmt(w, s)
        if close:
            w.line("}")

    @staticmethod
    def _string_literal(text: str) -> str:
        if "\n" in text or "`" in text:
            return "`" + escape_backtick(text) + "`"
        return '"' + escape_double(text) + '"'

    def _var(self, w, s: I.IRVar):
        kw = {"const": "const", "let": "let", "var": "var"}.get(s.kind)
        exported = ""
        if s.exported == "named":
            exported = "export "
        elif s.exported == "default":
            exported = "export default "
        if isinstance(s.target, (I.IRTuple, I.IRArray, I.IRDict, I.IRSet)):
            if isinstance(s.target, I.IRDict):
                items = []
                for k, v in zip(s.target.keys, s.target.values):
                    if isinstance(k, I.IRSpread):
                        items.append("..." + self.expr(k.value))
                    elif isinstance(v, I.IRAssignExpr):
                        # rename with default: { x: rx = 5 }
                        items.append(f"{self.expr(k)}: {self.expr(v.target)} = "
                                     f"{self.expr(v.value)}")
                    elif isinstance(v, I.IRName) and isinstance(k, I.IRName) and v.id == k.id:
                        items.append(k.id)
                    elif isinstance(v, I.IRName) and isinstance(k, I.IRName):
                        items.append(f"{k.id}: {v.id}")   # rename: { x: rx }
                    else:
                        items.append(f"{self.expr(k)} = {self.expr(v)}")
                pat = "{ " + ", ".join(items) + " }"
            else:
                pat = "[" + ", ".join(self.target(e) for e in s.target.elts) + "]"
            value = self.expr(s.value) if s.value is not None else "undefined"
            if s.kind == "field":
                w.line(f"{pat} = {value};")
            else:
                w.line(f"{exported}const {pat} = {value};")
            return
        name = self.target(s.target)
        if isinstance(s.target, I.IRName) and self._fn_stack:
            self._scope.add(s.target.id)
        value = self.expr(s.value) if s.value is not None else "undefined"
        if s.kind == "field":
            w.line(f"{name} = {value};")
        elif self._class_depth > 0 and s.kind == "static":
            w.line(f"static {name} = {value};")
        elif self._class_depth > 0 and kw is None:
            w.line(f"{name} = {value};")     # class body: plain member
        else:
            w.line(f"{exported}{kw or 'let'} {name} = {value};")

    def _func_def(self, w, s: I.IRFuncDef):
        name = s.name
        in_class = self._class_depth > 0
        if in_class and name == "__init__":
            name = "constructor"
        plist = list(s.params)
        # Python methods carry an explicit self/cls parameter; JS methods do not
        if in_class and not s.is_static and plist and plist[0].name in ("self", "cls"):
            plist = plist[1:]
        prefix = ""
        if s.exported == "named":
            prefix = "export "
        elif s.exported == "default":
            prefix = "export default "
        if s.is_static and in_class:
            prefix += "static "
        gen = "*" if s.is_generator else ""
        async_ = "async " if s.is_async else ""
        params_text = self._params(plist)
        if s.property_kind in ("get", "set") and in_class:
            head = f"{prefix}{s.property_kind} {name}({params_text}) {{"
        elif in_class:
            head = f"{prefix}{async_}{gen}{name}({params_text}) {{"
        else:
            head = f"{prefix}{async_}function {gen}{name}({params_text}) {{"
        if s.is_async:
            self._async_depth += 1
        w.line(head)
        self._fn_stack.append({p.name for p in plist})
        self._block(w, s.body)
        self._fn_stack.pop()
        if s.is_async:
            self._async_depth -= 1

    def _params(self, params: List[I.IRParam]) -> str:
        out = []
        for p in params:
            if p.name == "*":
                out.append("...")
                continue
            prefix = "..." if p.kind == "var" else ""
            text = prefix + p.name
            if p.default is not None:
                text += " = " + self.expr(p.default)
            out.append(text)
        return ", ".join(out)

    def _class_def(self, w, s: I.IRClassDef):
        prefix = ""
        if s.exported == "named":
            prefix = "export "
        elif s.exported == "default":
            prefix = "export default "
        bases = [self.expr(b) for b in s.bases]
        head = f"{prefix}class {s.name}"
        if bases:
            head += f" extends {bases[0]}"
            if len(bases) > 1:
                self._note_once("impl", "W4210",
                                "additional base classes beyond the first are dropped in "
                                "JavaScript (no multiple inheritance)", s.span)
        w.line(head + " {")
        self._class_depth += 1
        with w.indented():
            if not s.body:
                w.line(";")
            else:
                for st in s.body:
                    self.stmt(w, st)
        w.line("}")
        self._class_depth -= 1

    def _if(self, w, s: I.IRIf):
        test = self.expr(s.test)
        if isinstance(s.test, I.IRBinOp) and s.test.op in ("==", "==="):
            l, r = s.test.left, s.test.right
            if (isinstance(l, I.IRName) and l.id == "__name__"
                    and isinstance(r, I.IRConst) and str(r.value) == "__main__"):
                self._note_once("main-guard", "W4214",
                                "Python __main__ guard approximated: the block runs "
                                "when this module is executed", s.span)
                w.line('if (typeof __name__ === "undefined" || '
                       '__name__ === "__main__") {')
                self._block(w, s.body, close=False)
                w.line("}")
                return
        w.line(f"if ({test}) {{")
        self._block(w, s.body, close=False)
        orelse = s.orelse
        while len(orelse) == 1 and isinstance(orelse[0], I.IRIf):
            node = orelse[0]
            w.line(f"}} else if ({self.expr(node.test)}) {{")
            self._block(w, node.body, close=False)
            orelse = node.orelse
        if orelse:
            w.line("} else {")
            self._block(w, orelse, close=False)
        w.line("}")

    def _for(self, w, s: I.IRFor):
        if s.key_target is not None:
            pair = f"{self.target(s.key_target)}, {self.target(s.target)}"
            w.line(f"for (const {pair} of Object.entries({self.expr(s.iter)})) {{")
        else:
            w.line(f"for (const {self.target(s.target)} of {self.expr(s.iter)}) {{")
        self._block(w, s.body)

    def _for_c(self, w, s: I.IRForC):
        init = ""
        if s.init is not None:
            if isinstance(s.init, I.IRVar):
                init = self._render_var_inline(s.init)
            elif isinstance(s.init, I.IRAssign):
                prefix = ""
                if (isinstance(s.init.target, I.IRName)
                        and (s.init.op or "=") == "="
                        and s.init.target.id not in self._scope):
                    prefix = "let "
                    self._scope.add(s.init.target.id)
                init = (f"{prefix}{self.target(s.init.target)} "
                        f"{s.init.op or '='} {self.expr(s.init.value)}")
            elif isinstance(s.init, I.IRExprStmt):
                init = self.expr(s.init.expr)
            else:
                init = ""
        test = self.expr(s.test) if s.test is not None else ""
        update = ""
        if s.update is not None:
            if isinstance(s.update, I.IRAssignExpr):
                update = (f"{self.target(s.update.target)} "
                          f"{s.update.op or '='} {self.expr(s.update.value)}")
            elif isinstance(s.update, I.IRExprStmt):
                update = self.expr(s.update.expr)
            else:
                update = self.expr(s.update)
        w.line(f"for ({init}; {test}; {update}) {{")
        self._block(w, s.body)

    @staticmethod
    def _render_var_inline(v: I.IRVar) -> str:
        kw = {"const": "const", "let": "let", "var": "var"}.get(v.kind, "let")
        name = v.name
        if isinstance(v.target, (I.IRTuple, I.IRArray)):
            name = "[" + ", ".join(
                (x.id if isinstance(x, I.IRName) else "x") for x in v.target.elts) + "]"
        value = JSGenerator.static_expr(v.value) if v.value is not None else "undefined"
        return f"{kw} {name} = {value}"

    @staticmethod
    def static_expr(e) -> str:
        # minimal value rendering for inline for-init (no diagnostics context needed)
        gen = JSGenerator(DiagnosticBag())
        return gen.expr(e)

    def _try(self, w, s: I.IRTry):
        w.line("try {")
        self._block(w, s.body, close=False)
        if not s.handlers and not s.finalbody:
            w.line("}")
            return
        for h in s.handlers:
            if h.type is not None:
                self._note_once("catch-type", "W4211",
                                "catch clause type is dropped (JavaScript catch is untyped)",
                                h.type.span if h.type.span else None)
            binding = f" ({h.name})" if h.name else ""
            w.line(f"}} catch{binding} {{")
            self._block(w, h.body, close=False)
        if s.finalbody:
            w.line("} finally {")
            self._block(w, s.finalbody, close=False)
        w.line("}")

    @staticmethod
    def render_import(s: I.IRImport) -> str:
        spec = s.module or ""
        # relative imports from languages with dotted modules
        if s.level > 0:
            spec = "./" * s.level + spec
        parts = []
        default = None
        namespace = None
        named = []
        for orig, alias in s.names:
            if orig == "default":
                default = alias or "default"
            elif orig == "*":
                namespace = alias or "ns"
            elif orig == "*":
                namespace = alias or "ns"
            else:
                named.append(orig + (f" as {alias}" if alias else ""))
        # python stdlib modules with no JavaScript equivalent
        plain = [orig for orig, _ in s.names]
        if s.module is None and plain and all(
                m in ("math", "sys", "json", "random", "datetime", "os", "re",
                      "typing", "collections", "itertools", "functools")
                for m in plain):
            m = plain[0]
            if m == "math":
                return "// the math module maps to the global Math object"
            if m == "json":
                return "// json module: use the global JSON object"
            if m == "sys":
                return "// sys module: no direct JavaScript equivalent"
            return f"// module '{m}' has no direct JavaScript equivalent"
        # python-style plain imports: import os  ->  import * as os from 'os'
        if s.module is None:
            out = []
            for orig, alias in s.names:
                mod = orig.replace(".", "_")
                out.append(f"import * as {alias or mod} from '{orig}';")
            return "\n".join(out) if out else f"// import {', '.join(n for n, _ in s.names)}"
        clause = []
        if default:
            clause.append(default)
        if namespace:
            clause.append(f"* as {namespace}")
        if named:
            clause.append("{ " + ", ".join(named) + " }")
        if not clause:
            return f"import '{spec}';"
        return f"import {', '.join(clause)} from '{spec}';"

    # ----------------------------------------------------------- expressions
    def target(self, e: I.IRExpr) -> str:
        if isinstance(e, (I.IRTuple, I.IRArray)):
            return "[" + ", ".join(self.target(x) for x in e.elts) + "]"
        if isinstance(e, I.IRDict):
            return "{ " + ", ".join(
                (f"...{self.expr(k.value)}" if isinstance(k, I.IRSpread)
                 else f"{self.expr(k)}: {self.expr(v)}")
                for k, v in zip(e.elts, e.elts)) + " }" if False else "{...}"
        return self.expr(e)

    def render_type(self, ann) -> str:
        if ann is None:
            return "any"
        text = self._type_text(ann)
        return render_type_text(text, TYPE_MAP, style="angle", void="void")

    @staticmethod
    def _type_text(ann) -> str:
        if isinstance(ann, I.IRStr) and ann.is_plain:
            return ann.plain_value
        if isinstance(ann, I.IRName):
            return ann.id
        if isinstance(ann, I.IRConst) and ann.kind == "str":
            return str(ann.value)
        if isinstance(ann, I.IRIndex):
            return f"{JSGenerator._type_text(ann.value)}[{JSGenerator._type_text(ann.index)}]"
        if isinstance(ann, I.IRAttr):
            return f"{JSGenerator._type_text(ann.value)}.{ann.attr}"
        return "any"

    def expr(self, e: Optional[I.IRExpr]) -> str:
        if e is None:
            return "null"
        if isinstance(e, I.IRName):
            if e.id == "super":
                return "super"
            return e.id
        if isinstance(e, I.IRThis):
            return "this"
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
            if isinstance(e.value, I.IRName) and e.value.id == "super":
                return f"super.{e.attr}"
            obj, attr = e.value, e.attr
            if isinstance(obj, I.IRName) and obj.id in ("math", "Math"):
                if attr.lower() in ("pi", "e", "tau", "inf", "nan", "euler"):
                    attr = attr.upper()
                obj = I.IRName("Math", span=e.span)
            return f"{self._sub(obj)}.{attr}"
        if isinstance(e, I.IRIndex):
            return f"{self._sub(e.value)}[{self.expr(e.index)}]"
        if isinstance(e, I.IRSlice):
            if e.step is not None:
                self._note_once("slice-step", "W4212", "slice step is not supported in "
                                                       "JavaScript; step dropped", e.span)
            lo = self.expr(e.lower) if e.lower is not None else None
            hi = self.expr(e.upper) if e.upper is not None else None
            base = f"{self._sub(e.value)}.slice"
            if lo is None and hi is None:
                return f"{base}()"
            if hi is None:
                return f"{base}({lo})"
            if lo is None:
                return f"{base}(undefined, {hi})"
            return f"{base}({lo}, {hi})"
        if isinstance(e, I.IRArray):
            return "[" + ", ".join(self.expr(x) for x in e.elts) + "]"
        if isinstance(e, I.IRSet):
            return "new Set([" + ", ".join(self.expr(x) for x in e.elts) + "])"
        if isinstance(e, I.IRDict):
            items = []
            for k, v in zip(e.keys, e.values):
                if isinstance(k, I.IRSpread):
                    items.append("..." + self.expr(k.value))
                elif isinstance(k, I.IRName):
                    if isinstance(v, I.IRName) and v.id == k.id:
                        items.append(k.id)      # shorthand
                    else:
                        items.append(f"{k.id}: {self.expr(v)}")
                elif isinstance(k, I.IRStr) and k.is_plain:
                    items.append(f'"{k.plain_value}": {self.expr(v)}')
                elif isinstance(k, I.IRConst) and k.kind == "str":
                    items.append('"' + escape_double(str(k.value)) + '": ' + self.expr(v))
                elif isinstance(k, I.IRConst) and isinstance(k.value, (int, float)):
                    items.append(f"{k.value}: {self.expr(v)}")
                else:
                    items.append(f"[{self.expr(k)}]: {self.expr(v)}")
            return "{" + ", ".join(items) + "}"
        if isinstance(e, I.IRTuple):
            self._note_once("tuple", "W4213", "tuple converted to a JavaScript array", e.span)
            return "[" + ", ".join(self.expr(x) for x in e.elts) + "]"
        if isinstance(e, I.IRLambda):
            params = self._params(e.params)
            return f"({params}) => {self.expr(e.body)}"
        if isinstance(e, I.IRFuncExpr):
            if len(e.body) == 1 and isinstance(e.body[0], I.IRReturn) and \
                    e.body[0].value is not None:
                params = self._params(e.params)
                async_ = "async " if e.is_async else ""
                return f"({async_}{params}) => {self.expr(e.body[0].value)}"
            self.d.unsupported("U4202", "multi-statement function expressions are not "
                                       "converted to JavaScript expression position",
                               e.span, construct="function-expression")
            return "(() => {}) /* unsupported function expression */"
        if isinstance(e, I.IRAssignExpr):
            return f"({self.target(e.target)} {e.op or '='} {self.expr(e.value)})"
        if isinstance(e, I.IRSpread):
            return "..." + self.expr(e.value)
        if isinstance(e, I.IRAwait):
            return "await " + self._sub(e.value)
        if isinstance(e, I.IRYield):
            if e.value is None:
                return "yield"
            return ("yield* " if e.from_iter else "yield ") + self.expr(e.value)
        if isinstance(e, I.IRRegex):
            flags = e.flags.replace("u", "").replace("y", "")
            return f"/{e.pattern}/{flags}"
        if isinstance(e, I.IRNew):
            args = ", ".join(self.expr(a) for a in e.args)
            return f"new {self.expr(e.cls)}({args})"
        if isinstance(e, I.IRComprehension):
            return self._comprehension(e)
        if isinstance(e, I.IRUnsupportedExpr):
            return f"null /* unsupported: {e.construct} */"
        return "null /* unrendered */"

    def _sub(self, e: I.IRExpr) -> str:
        text = self.expr(e)
        if text.startswith("("):
            return text
        if isinstance(e, (I.IRBinOp, I.IRIfExp, I.IRLambda, I.IRAssignExpr)) or \
                (isinstance(e, I.IRUnaryOp) and e.op == "not"):
            return f"({text})"
        return text

    def _binop(self, e: I.IRBinOp) -> str:
        opmap = {"and": "&&", "or": "||", "concat": "+", "not in": None}
        if e.op == "not in":
            return f"!({self.expr(e.left)} in {self.expr(e.right)})"
        op = opmap.get(e.op, e.op)
        return f"{self._sub(e.left)} {op} {self._sub(e.right)}"

    @staticmethod
    def _const(e: I.IRConst) -> str:
        if e.kind == "str":
            return '"' + escape_double(str(e.value)) + '"'
        if e.kind == "bool":
            return "true" if e.value else "false"
        if e.kind == "null":
            return "null"
        if e.kind == "undefined":
            return "undefined"
        if e.kind == "ellipsis":
            return "undefined /* ... */"
        if isinstance(e.value, float) and e.value.is_integer() and abs(e.value) < 1e16:
            return str(int(e.value)) if abs(e.value) < 1e15 else repr(e.value)
        return repr(e.value)

    def _render_str(self, e: I.IRStr) -> str:
        if e.is_plain:
            return self._string_literal(e.plain_value)
        out = ["`"]
        for idx, part in enumerate(e.parts):
            if isinstance(part, str):
                out.append(escape_backtick(part).replace("\n", "\\n"))
            else:
                out.append("${" + self.expr(part) + "}")
        out.append("`")
        return "".join(out)

    def _call(self, e: I.IRCall) -> str:
        func = self.expr(e.func)
        if isinstance(e.func, I.IRRegex):
            if e.args:
                return f"{self.expr(e.func)}.test({self.expr(e.args[0])})"
            return self.expr(e.func)
        args = []
        for a in e.args:
            args.append(self.expr(a) if not isinstance(a, I.IRSpread)
                        else "..." + self.expr(a.value))
        if e.keywords:
            self.d.unsupported("U4203", "keyword arguments are not supported in JavaScript; "
                                       "values passed positionally",
                               e.span, construct="keyword-arguments")
            for _, val in e.keywords:
                if isinstance(val, I.IRSpread):
                    args.append("..." + self.expr(val.value))
                else:
                    args.append(self.expr(val))
        base = func
        if isinstance(e.func, (I.IRCall, I.IRStdCall, I.IRIfExp, I.IRLambda,
                               I.IRAssignExpr, I.IRComprehension)):
            base = f"({func})"
        elif isinstance(e.func, I.IRName) and e.func.id in self._class_names:
            # calling a class in JavaScript requires `new`
            return f"new {base}({', '.join(args)})"
        if isinstance(e.func, I.IRAttr) and e.func.attr in ("values", "keys", "items") \
                and isinstance(e.func.value, I.IRName):
            self._note_once(f"dict-{e.func.attr}", "W4215",
                            f".{e.func.attr}() on a converted object has no direct "
                            "JavaScript equivalent (Object." + e.func.attr + ")",
                            e.span)
        return f"{base}({', '.join(args)})"

    def _std_call(self, e: I.IRStdCall) -> str:
        if e.name == "range":
            return self._range(e.args)
        if e.name == "isinstance":
            if len(e.args) >= 2:
                a0 = self.expr(e.args[0])
                a1 = e.args[1]
                prim = {"int": "number", "float": "number", "num": "number",
                        "str": "string", "bool": "boolean"}
                if isinstance(a1, I.IRName) and a1.id in prim:
                    return f"typeof ({a0}) === '{prim[a1.id]}'"
                if isinstance(a1, I.IRName) and a1.id in ("list", "array"):
                    return f"Array.isArray({a0})"
                return f"({a0}) instanceof {self.expr(a1)}"
            return "false /* isinstance */"
        if e.name == "zip":
            if len(e.args) == 1:
                return f"({self.expr(e.args[0])})"
            arrays = ", ".join(self.expr(a) for a in e.args)
            n = f"Math.min({arrays}.map(a => a.length))"
            return (f"Array.from({{length: {n}}}, (_, i) => "
                    f"[{arrays}.map(a => a[i])])")
        if e.name == "format":
            self.d.unsupported("U4204", "string formatting has no direct JavaScript mapping",
                               e.span, construct="string.format")
            return f"{self.expr(e.args[0])} /* unsupported: format */" if e.args else \
                "'' /* unsupported: format */"
        tpl = STDLIB_MAP.get(e.name)
        if tpl is None or tpl.startswith("__"):
            args = ", ".join(self.expr(a) for a in e.args)
            self.d.unsupported("U4205", f"builtin '{e.name}' has no JavaScript mapping",
                               e.span, construct=e.name)
            return f"null /* unsupported builtin: {e.name}({args}) */"
        rendered = self._render_template(tpl, e.args, e.span)
        if _WRAP_RE.search(tpl):
            return f"({rendered})"
        return rendered

    def _range(self, args: List[I.IRExpr]) -> str:
        if len(args) == 1:
            n = self.expr(args[0])
            return f"Array.from({{length: Math.max(0, Math.floor({n}))}}, (_, i) => i)"
        if len(args) == 2:
            a, b = self.expr(args[0]), self.expr(args[1])
            return (f"Array.from({{length: Math.max(0, Math.ceil(({b} - {a}) / 1))}}, "
                    f"(_, i) => {a} + i)")
        if len(args) >= 3:
            a, b, st = (self.expr(args[0]), self.expr(args[1]), self.expr(args[2]))
            return (f"Array.from({{length: Math.max(0, Math.ceil(({b} - {a}) / ({st})))}}, "
                    f"(_, i) => {a} + i * ({st}))")
        return "[]"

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
                self.d.unsupported("U4206", "builtin called with fewer arguments than the "
                                           "target mapping expects", span)
                return "null"
            return self.expr(args[idx])
        return re.sub(r"\{\*\}|\{\d+\+|\{\d+\}", replace, tpl)

    def _comprehension(self, e: I.IRComprehension) -> str:
        target = self.target(e.target) if e.target is not None else "x"
        iter_ = self.expr(e.iter) if e.iter is not None else "[]"
        conds = "".join(f".filter(({target}) => {self.expr(c)})" for c in e.ifs)
        if e.kind == "gen":
            self.d.unsupported("U4207", "generator expressions are not converted to "
                                       "JavaScript", e.span, construct="generator-expression")
            return f"({iter_}) /* unsupported generator expression */"
        if e.kind == "dict":
            if e.key is None:
                return "{}"
            return (f"Object.fromEntries(({iter_}){conds}"
                    f".map(({target}) => [{self.expr(e.key)}, {self.expr(e.elt)}]))")
        mapped = f".map(({target}) => {self.expr(e.elt)})"
        if e.kind == "set":
            return f"new Set(({iter_}){conds}{mapped})"
        return f"({iter_}){conds}{mapped}"

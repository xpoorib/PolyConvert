"""Java generator: renders the shared IR back to Java source."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter
from polyconvert.core.diagnostics import DiagnosticBag

TYPE_MAP = {
    "str": "String", "int": "int", "float": "double", "bool": "boolean",
    "list": "List<Object>", "dict": "Map<String, Object>", "set": "Set<Object>",
    "any": "Object", "object": "Object", "num": "double", "None": "Object",
    "string": "String", "number": "double", "boolean": "boolean",
    "void": "void", "func": "Object", "tuple": "List<Object>",
}

STDLIB_MAP = {
    "print": "System.out.println({*})",
    "console.log": "System.out.println({*})",
    "console.info": "System.out.println({*})",
    "console.debug": "System.out.println({*})",
    "console.error": "System.err.println({*})",
    "console.warn": "System.err.println({*})",
    "type_of": "({0} == null \"null\" : {0}.getClass().getSimpleName().toLowerCase())".replace(
        'null \"null\"', 'null ? "null"'),
    "printf": "System.out.printf({*})",
    "input": "new Scanner(System.in).nextLine()",
    "len": "({0}).length()",
    "str": "String.valueOf({0})",
    "int": "Integer.parseInt({0})",
    "float": "Double.parseDouble({0})",
    "bool": "Boolean.parseBoolean({0})",
    "contains": "({0}).contains({1})",
    "substring": "({0}).substring({1})",
    "index_of": "({0}).indexOf({1})",
    "split": "({0}).split({1})",
    "join": "String.join({1}, {0})",
    "sort": "java.util.Arrays.sort({0})",
    "keys": "({0}).keySet()",
    "values": "({0}).values()",
    "repeat": "({0}).repeat({1})",
    "math.sqrt": "Math.sqrt({0})",
    "math.pow": "Math.pow({0}, {1})",
    "math.floor": "Math.floor({0})",
    "math.ceil": "Math.ceil({0})",
    "math.abs": "Math.abs({0})",
    "math.max": "Math.max({0}, {1})",
    "math.min": "Math.min({0}, {1})",
    "math.pi": "Math.PI",
    "math.e": "Math.E",
    "range": "java.util.stream.IntStream.range(0, {0}).toArray()",
    "open": "new java.io.FileInputStream({0})",
    "isinstance": "({0} instanceof {1})",
    "exception.message": "({0}).getMessage()",
    "exception.code": "({0}).hashCode()",
    "string.trim": "({0}.trim())",
    "string.strip": "({0}.trim())",
    "string.upper": "({0}.toUpperCase())",
    "string.lower": "({0}.toLowerCase())",
    "string.replace": "({0}.replace({1}, {2}))",
    "string.startswith": "({0}.startsWith({1}))",
    "string.endswith": "({0}.endsWith({1}))",
    "string.find": "({0}.indexOf({1}))",
    "string.concat": "({0} + {1})",
    "string.format": "String.format({0}, {1})",
    "max": "java.util.Arrays.stream({0}).max().orElse(0)",
    "min": "java.util.Arrays.stream({0}).min().orElse(0)",
    "sum": "java.util.Arrays.stream({0}).mapToInt(x -> x).sum()",
}

_JAVA_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r",
                 "\t": "\\t"}


class JavaGenerator:
    def __init__(self, diagnostics: DiagnosticBag):
        self.d = diagnostics
        self._warned = set()
        self._class_names: set = set()
        self._class_stack: List[Optional[str]] = [None]
        self._interface_depth = 0
        self._enum_depth = 0
        self._main_wrap = False
        self._declared: set = set()

    def _note_once(self, key, code, msg, span=None, hint=None):
        if key not in self._warned:
            self._warned.add(key)
            self.d.warning(code, msg, span, hint)

    # ------------------------------------------------------------ module
    def generate(self, module: I.IRModule) -> str:
        w = CodeWriter(indent_unit="    ")
        self._collect_classes(module)
        body = [s for s in module.body
                if not isinstance(s, (I.IRImport, I.IRUnsupported))]
        needs_wrap = any(not isinstance(s, (I.IRClassDef, I.IRStrStmt))
                         for s in body)
        imports = [s for s in module.body if isinstance(s, I.IRImport)]
        for s in imports:
            self._import(w, s)
        if imports and body:
            w.blank()
        # Top-level classes stay OUTSIDE the Main wrapper (JS/PHP/C# targets
        # cannot parse nested class declarations).
        top_classes = [s for s in module.body
                       if isinstance(s, I.IRClassDef)]
        wrapped = [s for s in module.body
                   if not isinstance(s, (I.IRImport, I.IRClassDef,
                                         I.IRUnsupported))]
        for s in top_classes:
            self.stmt(w, s)
            w.blank()
        if needs_wrap and wrapped:
            self._main_wrap = True
            w.line("public class Main {")
            w.indent()
            for s in wrapped:
                self.stmt(w, s)
            w.dedent()
            w.line("}")
            self._note_once("wrap", "W7315",
                            "top-level declarations wrapped in class Main "
                            "(Java has no top-level functions)")
        elif wrapped and not needs_wrap:
            for s in wrapped:
                self.stmt(w, s)
        for comment in module.comments or []:
            w.blank()
            for line in comment.split("\n"):
                w.line("// " + line.strip())
        return w.result()

    def _collect_classes(self, module: I.IRModule) -> None:
        self._funcs = set()
        def walk(stmts):
            for s in stmts:
                if isinstance(s, I.IRClassDef):
                    self._class_names.add(s.name)
                    walk(s.body)
                elif isinstance(s, I.IRFuncDef):
                    self._funcs.add(s.name)
                elif hasattr(s, "body") and isinstance(getattr(s, "body"), list):
                    walk(s.body)
        walk(module.body)

    def _fn_names(self) -> set:
        return set(getattr(self, "_funcs", set()))

    def _import(self, w: CodeWriter, s: I.IRImport) -> None:
        raw = (s.raw or "").strip()
        # Only pass raw imports through when they already look like Java;
        # JS/TS-style `import x from "..."` becomes a comment.
        if raw.startswith("import ") and " from " not in raw and "{" not in raw:
            w.line(raw if raw.endswith(";") else raw + ";")
            return
        if s.level:
            self._note_once("relimport", "W7316",
                            "relative imports have no Java equivalent; "
                            "emitted as a comment", getattr(s, "span", None))
            w.line("// import " + (s.module or ""))
            return
        module = s.module or ""
        if module.startswith(".") or "/" in module or "\\" in module \
                or " from " in raw:
            self._note_once("relimport:" + (raw or module), "W7316",
                            "module imports from scripting languages have no "
                            "Java equivalent; emitted as a comment",
                            getattr(s, "span", None))
            w.line(("// " + raw) if raw.startswith("import ")
                   else "// import " + (raw or module))
            return
        dotted = "." in module or (s.raw and "." in s.raw)
        if module and not dotted and not (s.raw or "").startswith("import java"):
            self._note_once("bare:" + module, "W7324",
                            f"import of '{module}' has no Java equivalent; "
                            "emitted as a comment",
                            getattr(s, "span", None))
            w.line(f"// import {module}")
            return
        for orig, alias in s.names:
            if orig == "*":
                w.line(f"import {module}.*;")
            elif module:
                w.line(f"import {module}.{orig};")
            else:
                w.line(f"import {orig};")
        if not s.names and module:
            w.line(f"import {module};")

    def _emit_comment(self, w, node) -> None:
        comment = getattr(node, "comment", None)
        if comment:
            for line in comment.split("\n"):
                w.line("// " + line.strip())

    # -------------------------------------------------------- statements
    def stmt(self, w: CodeWriter, s: I.IRStmt) -> None:
        self._emit_comment(w, s)
        if isinstance(s, I.IRImport):
            self._import(w, s)
        elif isinstance(s, I.IRVar):
            self._var(w, s)
        elif isinstance(s, I.IRAssign):
            if (isinstance(s.target, I.IRName) and (s.op or "=") == "="
                    and s.target.id not in self._declared):
                self._declared.add(s.target.id)
                self._note_once("infer:" + s.target.id, "W7323",
                                f"'{s.target.id}' declared by inference as "
                                "var (Java needs explicit declarations)",
                                getattr(s, "span", None))
                w.line(f"var {self._kw(s.target.id)} = {self.expr(s.value)};")
            else:
                w.line(f"{self.expr(s.target)} {s.op or '='} {self.expr(s.value)};")
        elif isinstance(s, I.IRExprStmt):
            w.line(f"{self.expr(s.expr)};")
        elif isinstance(s, I.IRFuncDef):
            self._func_def(w, s)
        elif isinstance(s, I.IRClassDef):
            self._class_def(w, s)
        elif isinstance(s, I.IRIf):
            w.line(f"if ({self.expr(s.test)}) {{")
            w.indent()
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            if s.orelse:
                w.line("} else {")
                w.indent()
                for st in s.orelse:
                    self.stmt(w, st)
                w.dedent()
            w.line("}")
        elif isinstance(s, I.IRWhile):
            w.line(f"while ({self.expr(s.test)}) {{")
            w.indent()
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            w.line("}")
        elif isinstance(s, I.IRFor):
            target = self.expr(s.target)
            w.line(f"for (var {target} : {self.expr(s.iter)}) {{")
            w.indent()
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            w.line("}")
        elif isinstance(s, I.IRForC):
            init = ""
            if isinstance(s.init, I.IRVar):
                init = self._var_text(s.init)
            elif isinstance(s.init, I.IRAssign):
                init = (f"{self.expr(s.init.target)} {s.init.op or '='} "
                        f"{self.expr(s.init.value)}")
            elif isinstance(s.init, I.IRExprStmt):
                init = self.expr(s.init.expr)
            test = self.expr(s.test) if s.test is not None else ""
            update = self.expr(s.update) if s.update is not None else ""
            w.line(f"for ({init}; {test}; {update}) {{")
            w.indent()
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            w.line("}")
        elif isinstance(s, I.IRBreak):
            w.line("break;")
        elif isinstance(s, I.IRContinue):
            w.line("continue;")
        elif isinstance(s, I.IRReturn):
            w.line("return;" if s.value is None
                   else f"return {self.expr(s.value)};")
        elif isinstance(s, I.IRRaise):
            if s.exc is None:
                w.line("throw new RuntimeException();")
            else:
                w.line(f"throw {self.expr(s.exc)};")
        elif isinstance(s, I.IRTry):
            w.line("try {")
            w.indent()
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            for h in s.handlers:
                w.line(f"}} catch ({self._exc_type(h.type)} "
                       f"{h.name or 'e'}) {{")
                w.indent()
                for st in h.body:
                    self.stmt(w, st)
                w.dedent()
            if s.finalbody:
                w.line("} finally {")
                w.indent()
                for st in s.finalbody:
                    self.stmt(w, st)
                w.dedent()
            w.line("}")
        elif isinstance(s, I.IRAssert):
            msg = f" : {self.expr(s.msg)}" if s.msg is not None else ""
            w.line(f"assert {self.expr(s.test)}{msg};")
        elif isinstance(s, I.IRStrStmt):
            if getattr(s, "raw", False):
                self.d.unsupported("U8301", "markup documents cannot be "
                                   "embedded in Java source", getattr(s, "span", None),
                                   construct="markup")
            else:
                for line in s.text.split("\n"):
                    w.line(f"// {line}")
        elif isinstance(s, I.IRUnsupported):
            w.line(f"// unsupported [{s.construct}]: {s.detail or 'not convertible'}")
        elif isinstance(s, I.IRGlobal):
            self._note_once("global", "W7317", "global declaration dropped "
                            "(no Java equivalent)", getattr(s, "span", None))
        elif isinstance(s, I.IRDelete):
            for t in s.targets:
                w.line(f"{self.expr(t)} = null;")
        elif isinstance(s, I.IREmpty) if hasattr(I, "IREmpty") else False:
            pass
        else:
            self.d.unsupported("U8302", f"{type(s).__name__} not supported "
                               "in Java output", getattr(s, "span", None),
                               construct=type(s).__name__)

    def _exc_type(self, t) -> str:
        if t is None:
            return "Exception"
        if isinstance(t, I.IRTuple) or (isinstance(t, I.IRExpr)
                                        and type(t).__name__ == "IRArray"):
            parts = [self.expr(e) for e in getattr(t, "elts",
                                                   getattr(t, "elements", []))]
            return " | ".join(parts)
        if isinstance(t, I.IRExpr) and hasattr(t, "elts"):
            return " | ".join(self.expr(e) for e in t.elts)
        return self.expr(t)

    def _var_text(self, s: I.IRVar) -> str:
        name = self.target(s.target)
        ann = self._ann(s.annotation) if s.annotation is not None else None
        if ann is None:
            ann = "var"
        mods = " ".join(self._mod(m) for m in (s.modifiers or []))
        mods = mods + " " if mods else ""
        if s.value is None:
            return f"{mods}{ann} {name}".rstrip()
        return f"{mods}{ann} {name} = {self.expr(s.value)}"

    def _var(self, w: CodeWriter, s: I.IRVar) -> None:
        if isinstance(s.target, I.IRName):
            self._declared.add(s.target.id)
        if (self._enum_depth and s.kind == "field"
                and s.value is None and not (s.modifiers or [])):
            w.line(f"{self.target(s.target)},")
            return
        mods = [self._mod(m) for m in self._sort_mods(s.modifiers or [])]
        if s.kind == "static" and "static" not in mods:
            mods.append("static")
        if s.kind == "const" and "final" not in mods:
            mods.append("final")
        if s.kind == "static" and "static" not in mods:
            pass
        s2 = I.IRVar(target=s.target, value=s.value, kind=s.kind,
                     annotation=s.annotation, exported=s.exported,
                     modifiers=mods, span=s.span)
        w.line(self._var_text(s2) + ";")

    _MOD_ORDER = ["public", "protected", "private", "abstract", "static",
                  "final", "native", "synchronized", "transient", "volatile"]

    @classmethod
    def _mod(cls, m: str) -> str:
        return m

    @classmethod
    def _sort_mods(cls, mods) -> List[str]:
        seen = list(dict.fromkeys(mods))
        return sorted(seen, key=lambda m: (cls._MOD_ORDER.index(m)
                                           if m in cls._MOD_ORDER
                                           else len(cls._MOD_ORDER)))

    def _func_def(self, w: CodeWriter, s: I.IRFuncDef) -> None:
        in_class = self._class_stack[-1] is not None
        iface = self._interface_depth > 0
        plist = list(s.params)
        if (in_class and not s.is_static and plist
                and plist[0].name in ("self", "cls", "$this")):
            plist = plist[1:]
            self._note_once("selfparam", "W7325",
                            "implicit self/cls parameter dropped for the "
                            "Java method signature")
        params = ", ".join(self._param(p) for p in plist)
        for p in plist:
            self._declared.add(p.name)
        eff_name = s.name
        if in_class and s.name == "__init__":
            eff_name = self._class_stack[-1] or s.name
            self._note_once("init:" + str(self._class_stack[-1]), "W7327",
                            "__init__ renamed to the class constructor")
        fname = self._kw(eff_name)  # keyword-safe function name
        ret = self._ann(s.returns) if s.returns is not None else None
        mods: List[str] = []
        if s.visibility:
            mods.append(s.visibility)
        if s.is_static:
            mods.append("static")
        if not s.body and iface:
            ret = ret or "void"
            header = f"{ret} {fname}({params})"
            if mods:
                header = " ".join(mods) + " " + header
            w.line(header + ";")
            return
        if not s.body and s.name not in self._class_names:
            mods.append("abstract")
        mods = self._sort_mods(mods)
        ctor = (in_class and eff_name == (self._class_stack[-1] or ""))
        if not ctor:
            ret = ret or "void"
        for d in s.decorators or []:
            w.line("@" + self._decorator(d))
        prefix = " ".join(mods)
        head = f"{prefix} " if prefix else ""
        if ctor:
            w.line(f"{head}{fname}({params}) {{")
        else:
            w.line(f"{head}{ret} {fname}({params}) {{")
        w.indent()
        for st in s.body:
            self.stmt(w, st)
        w.dedent()
        w.line("}")

    @staticmethod
    def _decorator(d) -> str:
        if isinstance(d, I.IRCall):
            return JavaGenerator.expr_static(d.func)
        if isinstance(d, I.IRName):
            return d.id
        return "Override"

    @staticmethod
    def expr_static(e) -> str:
        if isinstance(e, I.IRName):
            return e.id
        return "Override"

    def _param(self, p: I.IRParam) -> str:
        ann = self._ann(p.annotation) if p.annotation is not None else "var"
        if p.default is not None:
            self._note_once("paramdefault", "W7318",
                            "parameter defaults have no Java equivalent; "
                            "dropped in the signature")
        spread = "..." if p.spread or p.kind in ("var", "kwvar") else ""
        return f"{ann}{spread} {p.name}".replace("var...", "Object...")

    def _class_def(self, w: CodeWriter, s: I.IRClassDef) -> None:
        kind = getattr(s, "kind", "class")
        mods: List[str] = []
        if s.visibility:
            mods.append(s.visibility)
        if s.is_abstract and kind == "class":
            mods.append("abstract")
        mods = self._sort_mods(mods)
        header = " ".join(mods)
        header = (header + " " if header else "") + f"{kind} {s.name}"
        bases = [self.expr(b) for b in s.bases]
        ifaces = [self.expr(i) for i in s.interfaces]
        if kind in ("class", "record") and bases:
            header += " extends " + bases[0]
            if len(bases) > 1:
                self._note_once("multibase", "W7319",
                                "Java supports a single extends type; "
                                "extra bases dropped")
        if kind in ("class", "interface") and ifaces:
            header += (" extends " if kind == "interface" else " implements ")
            header += ", ".join(ifaces)
        w.line(header + " {")
        w.indent()
        self._class_stack.append(s.name)
        if kind == "interface":
            self._interface_depth += 1
        if kind == "enum":
            self._enum_depth += 1
        for st in s.body:
            self.stmt(w, st)
        if kind == "enum":
            self._enum_depth -= 1
        if kind == "interface":
            self._interface_depth -= 1
        self._class_stack.pop()
        w.dedent()
        w.line("}")

    # -------------------------------------------------------- expressions
    def target(self, e: I.IRExpr) -> str:
        if isinstance(e, I.IRName):
            return self._kw(e.id)
        return self.expr(e)

    def _kw(self, name: str) -> str:
        if name in ("None", "null"):
            return "null"
        if name in ("True", "true"):
            return "true"
        if name in ("False", "false"):
            return "false"
        if name == "self":
            return "this"
        if name == "cls":
            return "this"
        if name == "<error>":
            return "/* error */"
        return name

    def _ann(self, e) -> str:
        if e is None:
            return "var"
        if isinstance(e, I.IRName):
            raw = e.id
        elif isinstance(e, I.IRAttr):
            raw = self.expr(e)
        else:
            raw = self.expr(e)
        # array / varargs suffixes survive verbatim
        suffix = ""
        while raw.endswith("[]"):
            suffix = "[]" + suffix
            raw = raw[:-2]
        if raw.endswith("..."):
            return raw + suffix
        mapped = TYPE_MAP.get(raw, raw)
        if mapped == "Object" and suffix:
            return "Object" + suffix
        if "[" in mapped:
            return mapped + suffix
        if suffix and mapped in ("List", "Map", "Set"):
            return mapped + "<Object>" + suffix
        return mapped + suffix

    def expr(self, e: Optional[I.IRExpr]) -> str:
        if e is None:
            return "null"
        if isinstance(e, I.IRName):
            return self._kw(e.id)
        if isinstance(e, I.IRConst):
            return self._const(e)
        if isinstance(e, I.IRStr):
            return self._string(e)
        if isinstance(e, I.IRBinOp):
            return self._binop(e)
        if isinstance(e, I.IRUnaryOp):
            op = {"not": "!", "neg": "-", "pos": "+", "bitnot": "~"}.get(
                e.op, e.op)
            return f"({op}{self.expr(e.operand)})"
        if isinstance(e, I.IRIfExp):
            return (f"({self.expr(e.test)} ? {self.expr(e.body)} "
                    f": {self.expr(e.orelse)})")
        if isinstance(e, I.IRCall):
            return self._call(e)
        if isinstance(e, I.IRStdCall):
            return self._stdcall(e)
        if isinstance(e, I.IRAttr):
            return f"{self.expr(e.value)}.{e.attr}"
        if isinstance(e, I.IRIndex):
            return f"{self.expr(e.value)}[{self.expr(e.index)}]"
        if isinstance(e, I.IRSlice):
            if e.step is not None:
                self.d.unsupported("U8307", "sliced access with a step has no "
                                   "Java equivalent", getattr(e, "span", None),
                                   construct="slice")
                return "null"
            lo = self.expr(e.lower) if e.lower is not None else "0"
            hi = (self.expr(e.upper) if e.upper is not None
                  else f"{self.expr(e.value)}.size()")
            return f"{self.expr(e.value)}.subList({lo}, {hi})"
        if isinstance(e, I.IRNew):
            return f"new {self.expr(e.cls)}({', '.join(self.expr(a) for a in e.args)})"
        if isinstance(e, I.IRArray):
            return "List.of(" + ", ".join(self.expr(x) for x in e.elts) + ")"
        if isinstance(e, I.IRDict):
            pairs = ", ".join(f"{self.expr(k)}, {self.expr(v)}"
                              for k, v in zip(e.keys, e.values))
            return f"Map.of({pairs})"
        if isinstance(e, I.IRSet):
            return "Set.of(" + ", ".join(self.expr(x) for x in e.elts) + ")"
        if isinstance(e, I.IRTuple):
            return "List.of(" + ", ".join(self.expr(x) for x in e.elts) + ")"
        if isinstance(e, I.IRLambda):
            params = ", ".join(self._param(p) for p in e.params)
            return f"({params}) -> {self.expr(e.body)}"
        if isinstance(e, I.IRAssignExpr):
            op = e.op or "="
            if op == "=":
                return f"({self.expr(e.target)} = {self.expr(e.value)})"
            return f"({self.expr(e.target)} {op} {self.expr(e.value)})"
        if isinstance(e, I.IRSpread):
            return "..." + self.expr(e.value)
        if isinstance(e, I.IRThis):
            return "this"
        if isinstance(e, I.IRFuncExpr):
            self.d.unsupported("U8303", "function values are not supported "
                               "in Java output", getattr(e, "span", None),
                               construct="function value")
            return "null"
        if isinstance(e, I.IRUnsupported):
            self.d.unsupported("U8304", f"{e.construct} not convertible",
                               getattr(e, "span", None), construct=e.construct)
            return "null"
        if hasattr(I, "IRAwait") and isinstance(e, I.IRAwait):
            self._note_once("await", "W7322", "await has no Java equivalent; "
                            "the inner expression is emitted")
            return self.expr(e.value)
        self.d.unsupported("U8306", f"{type(e).__name__} not supported in "
                           "Java output", getattr(e, "span", None),
                           construct=type(e).__name__)
        return "null"

    def _const(self, e: I.IRConst) -> str:
        if e.kind in ("str", "string"):
            out = []
            for ch in str(e.value):
                out.append(_JAVA_ESCAPES.get(ch, ch))
            return '"' + "".join(out) + '"'
        if e.kind in ("null", "none", "None"):
            return "null"
        if e.kind in ("bool", "boolean"):
            return "true" if e.value in (True, "true", 1) else "false"
        if e.kind in ("undefined",):
            return "null"
        return str(e.value)

    def _string(self, e: I.IRStr) -> str:
        parts: List[str] = []
        for p in e.parts:
            if isinstance(p, str):
                out = []
                for ch in p:
                    out.append(_JAVA_ESCAPES.get(ch, ch))
                parts.append("".join(out))
            else:
                parts.append(f"\" + {self.expr(p)} + \"")
        return '"' + "".join(parts) + '"'

    def _binop(self, e: I.IRBinOp) -> str:
        op = e.op
        if op == "===":
            op = "=="
        elif op == "!==":
            op = "!="
        elif op == "and":
            op = "&&"
        elif op == "or":
            op = "||"
        elif op == "**":
            return f"Math.pow({self.expr(e.left)}, {self.expr(e.right)})"
        elif op == "//":
            self._note_once("floordiv", "W7320",
                            "'//' mapped to '/' (Java integer division "
                            "truncates toward zero)")
            op = "/"
        elif op == "concat":
            op = "+"
        elif op == "in":
            return f"({self.expr(e.right)}.contains({self.expr(e.left)}))"
        elif op == "not in":
            return f"(!{self.expr(e.right)}.contains({self.expr(e.left)}))"
        elif op == "%":
            op = "%"
        return f"({self.expr(e.left)} {op} {self.expr(e.right)})"

    def _call(self, e: I.IRCall) -> str:
        if isinstance(e.func, I.IRName) and e.func.id in self._class_names \
                and e.func.id not in self._fn_names():
            return (f"new {e.func.id}("
                    + ", ".join(self.expr(a) for a in e.args) + ")")
        args = ", ".join(self.expr(a) for a in e.args)
        for kw in e.keywords or []:
            name, val = kw if isinstance(kw, (tuple, list)) else (None, kw)
            args += (", " if args else "") + f"{name}: {self.expr(val)}"
        func = self.expr(e.func)
        if func in ("int", "str", "float", "bool") and e.args:
            # cast-style constructor calls
            cast = {"int": "(int)", "str": "String.valueOf",
                    "float": "(double)", "bool": "Boolean.parseBoolean"}
            if func == "str":
                return f"String.valueOf({self.expr(e.args[0])})"
            return f"{cast[func]}({args})"
        return f"{func}({args})"

    def _stdlib(self) -> dict:
        return STDLIB_MAP

    def _stdcall(self, e: I.IRStdCall) -> str:
        template = self._stdlib().get(e.name)
        if template is None:
            self.d.unsupported("U8305", f"'{e.name}' has no Java template",
                               getattr(e, "span", None), construct=e.name)
            return "null"
        args = [self.expr(a) for a in e.args]
        used = 0
        import re as _re
        for m in _re.finditer(r"\{(\d+)\}", template):
            used = max(used, int(m.group(1)) + 1)
        if "{*}" in template:
            used = len(args)  # variadic template: any argument count fits
        if len(args) > used:
            self._note_once(f"extra:{e.name}", "W7321",
                            f"'{e.name}' received {len(args)} arguments; "
                            f"only {used} used by the Java template",
                            getattr(e, "span", None))
        rendered = template
        if "{*}" in template:
            rendered = template.replace("{*}", ", ".join(args))
        else:
            for i, a in enumerate(args):
                rendered = rendered.replace("{" + str(i) + "}", a)
        return rendered

"""C generator: flat translation units with collected #includes."""

from __future__ import annotations

import re
from typing import List, Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter
from polyconvert.languages.java.generator import (
    JavaGenerator, TYPE_MAP as JAVA_TYPES, STDLIB_MAP as JAVA_STDLIB,
)

TYPE_MAP = {
    "str": "const char *", "string": "const char *", "char": "char",
    "int": "int", "float": "double", "double": "double",
    "bool": "bool", "boolean": "bool", "_Bool": "bool",
    "list": "void *", "dict": "void *", "set": "void *",
    "tuple": "void *", "any": "void *", "object": "void *",
    "num": "double", "void": "void", "size_t": "unsigned long",
    "var": "void *",
}

STDLIB_MAP = {
    "print": "printf",          # format string supplied by _stdcall
    "input": "fgets_line",
    "len": "strlen",
    "str": "poly_str",
    "int": "((int)({0}))",
    "float": "((double)({0}))",
    "bool": "(({0}) ? 1 : 0)",
    "abs": "abs",
    "round": "round",
    "sum": "poly_sum",
    "min": "({0} < {1} ? {0} : {1})",
    "max": "({0} > {1} ? {0} : {1})",
    "math.sqrt": "sqrt",
    "math.floor": "floor",
    "math.ceil": "ceil",
    "math.fabs": "fabs",
    "math.abs": "fabs",
    "math.pow": "pow",
    "math.sin": "sin",
    "math.cos": "cos",
    "math.tan": "tan",
    "math.log": "log",
    "math.exp": "exp",
    "math.pi": "3.14159265358979323846",
    "math.e": "2.71828182845904523536",
    "string.upper": "toupper_str",
    "string.lower": "tolower_str",
    "string.trim": "trim_str",
    "string.concat": "({0} + {1})",
    "string.length": "strlen",
    "string.includes": "strstr",
    "isinstance": "({0} != NULL)",
}

_C_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r",
              "\t": "\\t", "\0": "\\0"}

_HEADER_FOR_STDLIB = {
    "math.sqrt": "math.h", "math.floor": "math.h", "math.ceil": "math.h",
    "math.pow": "math.h", "math.sin": "math.h", "math.cos": "math.h",
    "math.tan": "math.h", "math.log": "math.h", "math.exp": "math.h",
    "math.fabs": "math.h", "math.abs": "math.h", "abs": "stdlib.h",
    "round": "math.h", "len": "string.h", "string.upper": "ctype.h",
    "string.lower": "ctype.h",
}


class CGenerator(JavaGenerator):
    def __init__(self, diagnostics):
        super().__init__(diagnostics)
        self._headers: set = set()
        self._has_main = False
        self._warned: set = set()

    def _note(self, key: str, code: str, msg: str, span=None) -> None:
        if key not in self._warned:
            self._warned.add(key)
            self.d.warning(code, msg, span)

    # -------------------------------------------------------- generation
    def generate(self, module: I.IRModule) -> str:
        w = CodeWriter(indent_unit="    ")
        self._collect(module)
        body = [s for s in module.body
                if not isinstance(s, (I.IRImport, I.IRUnsupported))]
        imports = [s for s in module.body if isinstance(s, I.IRImport)]
        # includes first (imports + auto-detected headers)
        seen = set()
        for s in imports:
            line = self._include_line(s)
            if line and line not in seen:
                seen.add(line)
                w.line(line)
        for h in sorted(self._headers):
            line = f"#include <{h}>"
            if line not in seen:
                w.line(line)
        if (imports or self._headers) and body:
            w.blank()
        for comment in module.comments or []:
            for line in comment.split("\n"):
                w.line("// " + line.strip())
        for s in body:
            self.stmt(w, s)
        if not self._has_main:
            self._note("nomain", "W7640",
                       "no main() function in the output; C programs need "
                       "an entry point")
        return w.result()

    def _collect(self, module: I.IRModule) -> None:
        self._class_names = set()
        self._funcs = set()

        def walk(stmts):
            for s in stmts:
                if isinstance(s, I.IRClassDef):
                    self._class_names.add(s.name)
                    walk(s.body)
                elif isinstance(s, I.IRFuncDef):
                    self._funcs.add(s.name)
                    if s.name == "main":
                        self._has_main = True
                    for st in s.body:
                        if isinstance(st, (I.IRClassDef, I.IRFuncDef)):
                            walk([st])
                elif isinstance(s, (I.IRVar,)):
                    pass
        walk(module.body)

        for node in module.walk():
            if isinstance(node, I.IRStdCall):
                h = _HEADER_FOR_STDLIB.get(node.name)
                if h:
                    self._headers.add(h)
                if node.name in ("print", "printf", "input"):
                    self._headers.add("stdio.h")
                if node.name in ("input",):
                    self._headers.add("stdlib.h")
            if isinstance(node, I.IRConst) and node.kind == "bool":
                self._headers.add("stdbool.h")
            if isinstance(node, I.IRName) and node.id in ("NULL",):
                self._headers.add("stddef.h")

    def _include_line(self, s: I.IRImport) -> str:
        raw = (s.raw or "").strip()
        if raw.startswith("#include"):
            return raw if raw.endswith(";") is False else raw
        module = (s.module or "").strip()
        if not module:
            return ""
        if "." in module or "/" in module:
            return f'#include "{module}"'
        return f"#include <{module}.h>"

    # ------------------------------------------------------- statements
    def stmt(self, w: CodeWriter, s: I.IRStmt) -> None:
        if isinstance(s, I.IRImport):
            line = self._include_line(s)
            if line:
                w.line(line)
            return
        if isinstance(s, I.IRFuncDef):
            self._func_def(w, s)
            return
        if isinstance(s, I.IRClassDef):
            self._class_def(w, s)
            return
        if isinstance(s, I.IRVar):
            self._var(w, s)
            return
        if isinstance(s, I.IRAssign):
            w.line(f"{self.expr(s.target)} {s.op or '='} "
                   f"{self.expr(s.value)};")
            return
        if isinstance(s, I.IRExprStmt):
            w.line(f"{self.expr(s.expr)};")
            return
        if isinstance(s, I.IRReturn):
            w.line("return;" if s.value is None
                   else f"return {self.expr(s.value)};")
            return
        if isinstance(s, I.IRIf):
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
            return
        if isinstance(s, I.IRWhile):
            w.line(f"while ({self.expr(s.test)}) {{")
            w.indent()
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            w.line("}")
            return
        if isinstance(s, I.IRForC):
            init = self._for_clause(s.init)
            test = self.expr(s.test) if s.test is not None else ""
            update = self._for_clause(s.update)
            w.line(f"for ({init}; {test}; {update}) {{")
            w.indent()
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            w.line("}")
            return
        if isinstance(s, I.IRFor):
            # C has no for-each: index loop over poly_len/poly_at helpers
            self._note("foreach", "W7641",
                       "for-each loops approximated with poly_len()/"
                       "poly_at() indexing helpers")
            iter_txt = self.expr(s.iter)
            tgt = self.expr(s.target)
            w.line(f"for (size_t _i = 0, _n = poly_len({iter_txt}); "
                   f"_i < _n; _i++) {{")
            w.indent()
            w.line(f"void *{tgt} = poly_at({iter_txt}, _i);")
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            w.line("}")
            return
        if isinstance(s, I.IRBreak):
            w.line("break;")
            return
        if isinstance(s, I.IRContinue):
            w.line("continue;")
            return
        if isinstance(s, I.IRTry):
            self._note("try", "W7642",
                       "try/catch has no C equivalent; the body is "
                       "emitted as plain code")
            for st in s.body:
                self.stmt(w, st)
            return
        if isinstance(s, I.IRRaise):
            w.line("abort();")
            self._headers.add("stdlib.h")
            return
        if isinstance(s, I.IRPass):
            w.line(";")
            return
        if isinstance(s, I.IRUnsupported):
            for line in str(getattr(s, "text", "") or "").split("\n"):
                w.line("/* " + line + " */")
            return
        if isinstance(s, I.IRStdCall) or isinstance(s, I.IRExprStmt):
            w.line(f"{self.expr(s)};")
            return
        self._note("stmt:" + type(s).__name__, "W7643",
                   f"statement {type(s).__name__} skipped in C output",
                   getattr(s, "span", None))

    def _for_clause(self, s) -> str:
        if s is None:
            return ""
        if isinstance(s, I.IRVar):
            return (f"{self._ann(s.annotation)} {self.expr(s.target)}"
                    + (f" = {self.expr(s.value)}" if s.value else ""))
        if isinstance(s, I.IRAssign):
            return (f"{self.expr(s.target)} {s.op or '='} "
                    f"{self.expr(s.value)}")
        if isinstance(s, I.IRExprStmt):
            return self._for_clause(s.expr)
        if isinstance(s, I.IRAssignExpr):
            return (f"{self.expr(s.target)} {s.op or '='} "
                    f"{self.expr(s.value)}")
        return self.expr(s)

    def _var(self, w: CodeWriter, s: I.IRVar) -> None:
        mods = " ".join(getattr(s, "modifiers", None) or [])
        prefix = (mods + " ") if mods else ""
        ann = self._ann(s.annotation)
        name = self.expr(s.target)
        if s.value is not None:
            w.line(f"{prefix}{ann} {name} = {self.expr(s.value)};")
        else:
            w.line(f"{prefix}{ann} {name};")

    def _func_def(self, w: CodeWriter, s: I.IRFuncDef) -> None:
        name = s.name
        if name == "main" and not s.params:
            sig = "int main(void)"
        else:
            ret = "int"
            if s.returns is not None:
                rtext = (s.returns.id if isinstance(s.returns, I.IRName)
                         else self.expr(s.returns))
                mapped = TYPE_MAP.get(rtext, rtext)
                ret = mapped if mapped else "int"
            elif name == "main":
                ret = "int"
            else:
                self._note("ret", "W7644",
                           f"return type of '{name}' defaulted to int "
                           "(no annotation)", getattr(s, "span", None))
            if name == "main":
                ret = "int"
            params = ", ".join(
                f"{self._ann(p.annotation) if p.annotation is not None else 'int'}"
                f" {p.name}" for p in s.params) or "void"
            sig = f"{ret} {name}({params})"
        static = "static " if (getattr(s, "visibility", None) == "static"
                               and name != "main") else ""
        w.line(f"{static}{sig} {{")
        w.indent()
        has_return = False
        for st in s.body:
            if isinstance(st, I.IRReturn):
                has_return = True
            self.stmt(w, st)
        if name == "main" and not has_return:
            w.line("return 0;")
        w.dedent()
        w.line("}")

    def _class_def(self, w: CodeWriter, s: I.IRClassDef) -> None:
        kind = getattr(s, "kind", "class")
        if kind == "enum":
            w.line(f"enum {s.name} {{")
            w.indent()
            members = [m for m in s.body if isinstance(m, I.IRVar)]
            for i, m in enumerate(members):
                comma = "," if i < len(members) - 1 else ""
                w.line(f"{self.expr(m.target)}{comma}")
            w.dedent()
            w.line("};")
            return
        # struct (classes, structs, records all become structs in C)
        w.line(f"struct {s.name} {{")
        w.indent()
        methods: List[I.IRFuncDef] = []
        for f in s.body:
            if isinstance(f, I.IRVar):
                mods = " ".join(getattr(f, "modifiers", None) or [])
                prefix = (mods + " ") if mods else ""
                w.line(f"{prefix}{self._ann(f.annotation)} "
                       f"{self.expr(f.target)};")
            elif isinstance(f, I.IRFuncDef):
                methods.append(f)
            else:
                self._note("member", "W7646",
                           "non-field struct member skipped")
        w.dedent()
        w.line("};")
        # methods become free functions with an explicit self parameter
        for f in methods:
            self._note("method", "W7645",
                       f"method '{f.name}' lowered to a function with "
                       "an explicit self parameter")
            w.blank()
            self._method_as_func(w, s.name, f)

    def _method_as_func(self, w: CodeWriter, cls: str,
                        f: I.IRFuncDef) -> None:
        ret = "int"
        if f.returns is not None:
            rtext = (f.returns.id if isinstance(f.returns, I.IRName)
                     else self.expr(f.returns))
            ret = TYPE_MAP.get(rtext, rtext) or "int"
        plist = list(f.params)
        if plist and plist[0].name in ("self", "cls", "this", "$this"):
            plist = plist[1:]   # explicit receiver becomes the self param
        params = [f"struct {cls} *self"]
        for p in plist:
            ann = (self._ann(p.annotation) if p.annotation is not None
                   else "int")
            params.append(f"{ann} {p.name}")
        w.line(f"{ret} {cls}_{f.name}({', '.join(params)}) {{")
        w.indent()
        for st in f.body:
            self.stmt(w, st)
        w.dedent()
        w.line("}")

    # ------------------------------------------------------- expressions
    def _ann(self, e) -> str:
        if e is None:
            return "int"
        raw = e.id if isinstance(e, I.IRName) else self.expr(e)
        suffix = ""
        while raw.endswith("[]"):
            suffix = "[]" + suffix
            raw = raw[:-2]
        raw = raw.split("<", 1)[0]
        base = raw.split()[-1] if raw.split() else raw
        mapped = TYPE_MAP.get(base, TYPE_MAP.get(raw, raw))
        if mapped in self._class_names and not mapped.startswith("struct"):
            mapped = "struct " + mapped
        return mapped + suffix

    def _string(self, e: I.IRStr) -> str:
        out = []
        for p in e.parts:
            if isinstance(p, str):
                for ch in p:
                    out.append(_C_ESCAPES.get(ch, ch))
            else:
                # adjacent-string concat keeps the expression valid C
                return ('"' + "".join(out) + '" + ' + self.expr(p)
                        + ' + ""')
        return '"' + "".join(out) + '"'

    def _const(self, e: I.IRConst) -> str:
        v, kind = e.value, e.kind
        if kind == "none" or v is None:
            return "NULL"
        if kind == "bool" or isinstance(v, bool):
            if v:
                self._headers.add("stdbool.h")
                return "true"
            self._headers.add("stdbool.h")
            return "false"
        if kind == "str" or isinstance(v, str):
            text = str(v)
            for a, b in _C_ESCAPES.items():
                text = text.replace(a, b)
            return f'"{text}"'
        if isinstance(v, float):
            return repr(v)
        return str(v)

    def expr(self, e):
        if isinstance(e, I.IRThis):
            return "self"
        if isinstance(e, I.IRNew):
            cls = e.cls.id if isinstance(e.cls, I.IRName) else self.expr(e.cls)
            args = ", ".join(self.expr(a) for a in e.args)
            self._note_once("new", "W7651",
                            "`new` lowered to a constructor-style call; "
                            "storage/allocation semantics are not "
                            "representable in C")
            return f"{cls}({args})"
        return super().expr(e)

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
        if op == "concat":
            op = "+"
        if op == "in":
            return f"(strstr({self.expr(e.right)}, {self.expr(e.left)}) " \
                   f"!= NULL)"
        if op == "not in":
            return f"(strstr({self.expr(e.right)}, {self.expr(e.left)}) " \
                   f"== NULL)"
        return f"({self.expr(e.left)} {op} {self.expr(e.right)})"

    def _call(self, e: I.IRCall) -> str:
        if isinstance(e.func, I.IRName):
            fid = e.func.id
            if fid in ("deref", "addressof") and len(e.args) == 1:
                op = "*" if fid == "deref" else "&"
                return f"({op}{self.expr(e.args[0])})"
            if fid in ("sizeof",):
                return f"sizeof({', '.join(self.expr(a) for a in e.args)})"
            # cast-style calls: int(x), char(x) ...
            if fid in TYPE_MAP and fid not in self._class_names \
                    and fid not in self._funcs:
                ctype = TYPE_MAP[fid]
                if len(e.args) == 1:
                    return f"(({ctype})({self.expr(e.args[0])}))"
            # method call recv.m(args) -> m(recv, args) free function
            if isinstance(e.func, I.IRName):
                pass
        if isinstance(e.func, I.IRAttr) and e.func.attr:
            recv = self.expr(e.func.value)
            args = [recv] + [self.expr(a) for a in e.args]
            self._note("mcall", "W7647",
                       "method calls lowered to functions (receiver "
                       "passed explicitly)")
            return f"{e.func.attr}({', '.join(args)})"
        args = ", ".join(self.expr(a) for a in e.args)
        for kw in e.keywords or []:
            name, val = kw if isinstance(kw, (tuple, list)) else (None, kw)
            args += (", " if args else "") + f"{name} = {self.expr(val)}"
        return f"{self.expr(e.func)}({args})"

    def _stdcall(self, e: I.IRStdCall) -> str:
        if e.name in ("print", "printf"):
            return self._printf(e.args)
        template = STDLIB_MAP.get(e.name)
        args = [self.expr(a) for a in e.args]
        if template is None:
            self._note("std:" + e.name, "W7648",
                       f"no C template for '{e.name}'; emitted as a "
                       "generic call", getattr(e, "span", None))
            return f"{e.name}(" + ", ".join(args) + ")"
        if "{*}" in template:
            return template.replace("{*}", ", ".join(args))
        used = 0
        for m in re.finditer(r"\{(\d+)\}", template):
            used = max(used, int(m.group(1)) + 1)
        if len(args) > used:
            self._note("extra:" + e.name, "W7649",
                       f"'{e.name}' received {len(args)} arguments; only "
                       f"{used} used", getattr(e, "span", None))
        rendered = template
        for i, a in enumerate(args):
            rendered = rendered.replace("{" + str(i) + "}", a)
        return rendered

    def _printf(self, args: List[I.IRExpr]) -> str:
        self._headers.add("stdio.h")
        if not args:
            return 'printf("\\n")'
        fmt: List[str] = []
        guessed = False
        for a in args:
            if isinstance(a, I.IRConst) and a.kind == "num":
                fmt.append("%g" if isinstance(a.value, float) else "%d")
            elif isinstance(a, I.IRConst) and a.kind in ("str",):
                fmt.append("%s")
            elif isinstance(a, I.IRStr):
                fmt.append("%s")
            else:
                fmt.append("%s")
                guessed = True
        if guessed:
            self._note("printf", "W7650",
                       "printf format string guessed as %s for "
                       "non-literal arguments; verify output types")
        format_str = "".join(fmt) + "\\n"
        rendered = ", ".join([f'"{format_str}"'] +
                             [self.expr(a) for a in args])
        return f"printf({rendered})"

"""C# generator: Java core with C# syntax (colon bases, Console, $ strings)."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter
from polyconvert.languages.java.generator import (
    JavaGenerator, TYPE_MAP as JAVA_TYPES, STDLIB_MAP as JAVA_STDLIB,
)

TYPE_MAP = dict(JAVA_TYPES)
TYPE_MAP.update({
    "str": "string", "string": "string", "int": "int", "float": "double",
    "bool": "bool", "boolean": "bool", "list": "List<object>",
    "dict": "Dictionary<string, object>", "set": "HashSet<object>",
    "any": "object", "object": "object", "num": "double",
    "void": "void", "func": "Delegate", "tuple": "List<object>",
})

CSHARP_KEYWORDS = {
    "abstract", "as", "base", "bool", "break", "byte", "case", "catch",
    "char", "checked", "class", "const", "continue", "decimal", "default",
    "delegate", "do", "double", "else", "enum", "event", "explicit",
    "extern", "false", "finally", "fixed", "float", "for", "foreach",
    "goto", "if", "implicit", "in", "int", "interface", "internal", "is",
    "lock", "long", "namespace", "new", "null", "object", "operator",
    "out", "override", "params", "private", "protected", "public",
    "readonly", "ref", "return", "sbyte", "sealed", "short", "sizeof",
    "stackalloc", "static", "string", "struct", "switch", "this", "throw",
    "true", "try", "typeof", "uint", "ulong", "unchecked", "unsafe",
    "ushort", "using", "virtual", "void", "volatile", "while",
    # contextual keywords that break declarations (e.g. `int add(...)`)
    "add", "alias", "allow", "and", "any", "ascending", "async", "await",
    "by", "descending", "dynamic", "equals", "file", "from", "get",
    "global", "group", "init", "into", "join", "let", "managed", "nameof",
    "nint", "not", "notnull", "nuint", "on", "or", "orderby", "partial",
    "record", "remove", "required", "scoped", "select", "set",
    "unmanaged", "value", "var", "when", "where", "with", "yield",
}

STDLIB_MAP = dict(JAVA_STDLIB)
STDLIB_MAP.update({
    "print": "Console.WriteLine({*})",
    "console.log": "Console.WriteLine({*})",
    "console.info": "Console.WriteLine({*})",
    "console.debug": "Console.WriteLine({*})",
    "console.error": "Console.Error.WriteLine({*})",
    "console.warn": "Console.Error.WriteLine({*})",
    "type_of": "({0} == null \"null\" : {0}.GetType().Name.ToLower())".replace(
        'null \"null\"', 'null ? "null"'),
    "printf": "Console.WriteLine({*})",
    "input": "Console.ReadLine()",
    "len": "({0}).Length",
    "str": "({0}).ToString()",
    "int": "int.Parse({0})",
    "float": "double.Parse({0})",
    "bool": "bool.Parse({0})",
    "contains": "({0}).Contains({1})",
    "substring": "({0}).Substring({1})",
    "index_of": "({0}).IndexOf({1})",
    "split": "({0}).Split({1})",
    "join": "string.Join({1}, {0})",
    "sort": "System.Array.Sort({0})",
    "keys": "({0}).Keys",
    "values": "({0}).Values",
    "repeat": "new string('{0}', {1})".replace("{0}", "x"),  # fixed below
    "math.sqrt": "Math.Sqrt({0})",
    "math.pow": "Math.Pow({0}, {1})",
    "math.floor": "Math.Floor({0})",
    "math.ceil": "Math.Ceiling({0})",
    "math.abs": "Math.Abs({0})",
    "math.max": "Math.Max({0}, {1})",
    "math.min": "Math.Min({0}, {1})",
    "math.pi": "Math.PI",
    "math.e": "Math.E",
    "range": "Enumerable.Range(0, {0}).ToArray()",
    "open": "System.IO.File.OpenRead({0})",
    "isinstance": "({0} is {1})",
    "string.trim": "({0}.Trim())",
    "string.strip": "({0}.Trim())",
    "string.upper": "({0}.ToUpper())",
    "string.lower": "({0}.ToLower())",
    "string.replace": "({0}.Replace({1}, {2}))",
    "string.startswith": "({0}.StartsWith({1}))",
    "string.endswith": "({0}.EndsWith({1}))",
    "string.find": "({0}.IndexOf({1}))",
    "string.concat": "({0} + {1})",
    "exception.message": "({0}).Message",
    "exception.code": "({0}).HResult",
})
STDLIB_MAP["repeat"] = "string.Concat(Enumerable.Repeat({0}, {1}))"

_CSHARP_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r",
                   "\t": "\\t", "\0": "\\0"}

_TYPE_NAMES = set(TYPE_MAP.values()) | {
    "string", "int", "bool", "double", "object", "var", "void", "decimal",
    "long", "float", "byte", "char", "uint", "ulong", "sbyte",
}


class CSharpGenerator(JavaGenerator):
    def _kw(self, name: str) -> str:
        if name in CSHARP_KEYWORDS:
            return "@" + name
        return super()._kw(name)

    def _stdlib(self) -> dict:
        return STDLIB_MAP

    def stmt(self, w: CodeWriter, s: I.IRStmt) -> None:
        if isinstance(s, I.IRFor):
            w.line(f"foreach (var {self.expr(s.target)} in "
                   f"{self.expr(s.iter)}) {{")
            w.indent()
            for st in s.body:
                self.stmt(w, st)
            w.dedent()
            w.line("}")
            return
        super().stmt(w, s)

    # ---------------------------------------------------------- statements
    def _import(self, w: CodeWriter, s: I.IRImport) -> None:
        if s.raw and s.raw.startswith("using "):
            w.line(s.raw if s.raw.endswith(";") else s.raw + ";")
            return
        if s.level:
            self._note_once("relimport", "W7420",
                            "relative imports have no C# equivalent",
                            getattr(s, "span", None))
            w.line("// import " + (s.module or ""))
            return
        module = s.module or ""
        raw = (s.raw or "").strip()
        if module.startswith(".") or "/" in module or "\\" in module \
                or " from " in raw:
            self._note_once("relimport:" + (raw or module), "W7422",
                            "module imports from scripting languages have no "
                            "C# equivalent; emitted as a comment",
                            getattr(s, "span", None))
            w.line(("// " + raw) if raw.startswith("import ")
                   else "// import " + (raw or module))
            return
        for orig, alias in s.names:
            target = f"{module}.{orig}" if module else orig
            if target.startswith("System") or "." in target:
                w.line(f"using {target};")
            else:
                self._note_once("bare:" + target, "W7421",
                                f"import of '{target}' has no C# equivalent; "
                                "emitted as a comment",
                                getattr(s, "span", None))
                w.line(f"// using {target}")
        if not s.names and module:
            w.line(f"using {module};")

    def _class_def(self, w: CodeWriter, s: I.IRClassDef) -> None:
        kind = getattr(s, "kind", "class")
        if kind == "interface":
            kind_word = "interface"
        elif kind == "struct":
            kind_word = "struct"
        elif kind == "enum":
            kind_word = "enum"
        else:
            kind_word = "class"
        mods: List[str] = []
        if s.visibility:
            mods.append(s.visibility)
        if s.is_abstract and kind_word == "class":
            mods.append("abstract")
        if kind_word == "interface":
            mods = [m for m in mods if m != "abstract"]
        mods = self._sort_mods(mods)
        header = (" ".join(mods) + " " if mods else "") + f"{kind_word} {s.name}"
        bases = [self.expr(b) for b in s.bases]
        ifaces = [self.expr(i) for i in s.interfaces]
        all_bases = bases + ifaces
        if all_bases:
            header += " : " + ", ".join(all_bases)
        w.line(header + " {")
        w.indent()
        self._class_stack.append(s.name)
        if kind_word == "interface":
            self._interface_depth += 1
        if kind_word == "enum":
            self._enum_depth += 1
            # enum members render as bare constants (IRVar value None)
        for st in s.body:
            self.stmt(w, st)
        if kind_word == "enum":
            self._enum_depth -= 1
        if kind_word == "interface":
            self._interface_depth -= 1
        self._class_stack.pop()
        w.dedent()
        w.line("}")

    # -------------------------------------------------------- expressions
    def _string(self, e: I.IRStr) -> str:
        has_expr = any(not isinstance(p, str) for p in e.parts)
        if not has_expr:
            out = []
            for ch in "".join(p for p in e.parts if isinstance(p, str)):
                out.append(_CSHARP_ESCAPES.get(ch, ch))
            return '"' + "".join(out) + '"'
        # interpolated string
        chunks: List[str] = []
        for p in e.parts:
            if isinstance(p, str):
                chunks.append(p.replace("{", "{{").replace("}", "}}")
                              if False else
                              "".join(_CSHARP_ESCAPES.get(c, c)
                                      for c in p).replace("{", "{{")
                              .replace("}", "}}"))
            else:
                chunks.append("{" + self.expr(p) + "}")
        return '$"' + "".join(chunks) + '"'

    def _binop(self, e: I.IRBinOp) -> str:
        if e.op in ("===", "!=="):
            e = I.IRBinOp(op=("==" if e.op == "===" else "!="),
                          left=e.left, right=e.right, span=e.span)
        return super()._binop(e)

    def _call(self, e: I.IRCall) -> str:
        if isinstance(e.func, I.IRName):
            fid = e.func.id
            # cast-style: String(x), int(x), ...
            if fid in _TYPE_NAMES and fid not in self._class_names:
                args = ", ".join(self.expr(a) for a in e.args)
                if fid in ("string", "String"):
                    return f"({args}).ToString()" if e.args else '""'
                if fid in ("int", "long", "byte", "short", "uint"):
                    return f"Convert.ToInt32({args})"
                if fid in ("float", "double", "decimal"):
                    return f"Convert.ToDouble({args})"
                if fid in ("bool", "boolean"):
                    return f"Convert.ToBoolean({args})"
                return f"(({fid})({args}))"
            if fid in self._class_names and fid not in self._fn_names():
                return (f"new {fid}("
                        + ", ".join(self.expr(a) for a in e.args) + ")")
        args = ", ".join(self.expr(a) for a in e.args)
        for kw in e.keywords or []:
            name, val = kw if isinstance(kw, (tuple, list)) else (None, kw)
            args += (", " if args else "") + f"{name}: {self.expr(val)}"
        return f"{self.expr(e.func)}({args})"

    def _ann(self, e) -> str:
        if e is None:
            return "var"
        if isinstance(e, I.IRName):
            raw = e.id
        else:
            raw = self.expr(e)
        suffix = ""
        while raw.endswith("[]"):
            suffix = "[]" + suffix
            raw = raw[:-2]
        nullable = raw.endswith("?")
        if nullable:
            raw = raw[:-1]
        base = raw.split("<", 1)[0]
        mapped = TYPE_MAP.get(base, base)
        rest = ""
        if "<" in raw:
            # raw is like List<string> — keep the inner text verbatim
            rest = "<" + raw.split("<", 1)[1]
        out = mapped + rest + suffix
        if nullable:
            out += "?"
        if mapped in ("string", "int", "bool", "double", "object",
                      "decimal", "void") and not rest:
            return out
        return out

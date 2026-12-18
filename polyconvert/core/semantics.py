"""Semantic analysis over PolyIR.

Performs, in one structural walk:

* scope construction (module / class / function scopes),
* name classification on :class:`IRName` (``local``/``param``/``global``/
  ``builtin``/``this``/``unknown``),
* light type inference from literals and assignments (``num``, ``str``,
  ``bool``, ``list``, ``dict``, ``func``, ``unknown``),
* use-before-assignment detection inside functions,
* collection of the canonical builtin calls actually used (feeds the report).

No code is executed; analysis is purely structural.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from polyconvert.core import ir as I
from polyconvert.core.diagnostics import DiagnosticBag

#: Builtins understood in canonical form (shared across languages).
BUILTIN_FUNCTIONS = frozenset({
    "print", "len", "str", "int", "float", "bool", "abs", "min", "max", "round",
    "input", "range", "enumerate", "zip", "sorted", "reversed", "sum", "open",
    "type", "isinstance", "list", "dict", "set", "tuple", "any", "all", "map",
    "filter", "ord", "chr", "hex", "oct", "bin", "format",
    "math.sqrt", "math.floor", "math.ceil", "math.round", "math.abs", "math.pow",
    "math.max", "math.min",
    "math.sin", "math.cos", "math.tan", "math.log", "math.exp", "math.pi", "math.e",
    "array.push", "array.pop", "array.slice", "array.join", "array.index_of",
    "string.upper", "string.lower", "string.split", "string.replace",
    "string.substring", "string.index_of", "string.trim", "string.includes",
    "string.char_at", "string.length", "string.concat", "string.startswith",
    "string.endswith", "string.format",
    "console.log", "console.error", "console.warn",
    "sys.exit", "json.encode", "json.decode",
    "isset", "empty", "exit", "unset", "file.read", "exception.message",
    "array.map", "array.filter", "array.reduce", "array.sort",
    "array.keys", "array.values", "array.contains",
    "string.repeat", "isinstance.array",
})

#: Canonical method names recognised on any receiver.
CANONICAL_METHODS = {
    "upper": "string.upper", "toLowerCase": "string.lower", "lower": "string.lower",
    "toUpperCase": "string.upper", "split": "string.split", "replace": "string.replace",
    "substring": "string.substring", "substr": "string.substring",
    "indexOf": "string.index_of", "includes": "string.includes",
    "trim": "string.trim", "charAt": "string.char_at",
    "startsWith": "string.startswith", "endsWith": "string.endswith",
    "concat": "string.concat", "format": "string.format",
    "push": "array.push", "append": "array.push", "pop": "array.pop",
    "slice": "array.slice", "join": "array.join",
    "map": "array.map", "filter": "array.filter", "reduce": "array.reduce",
    "sqrt": "math.sqrt", "floor": "math.floor", "ceil": "math.ceil",
    "max": "math.max", "min": "math.min",
    "abs": "math.abs", "pow": "math.pow", "log": "math.log", "exp": "math.exp",
    "keys": "array.keys", "values": "array.values", "contains": "array.contains",
    "repeat": "string.repeat", "sort": "array.sort",
    "getMessage": "exception.message", "getCode": "exception.code",
}


@dataclass
class NameInfo:
    kind: str = "unknown"
    type: str = "unknown"
    assigned: bool = False
    used_before_assign: bool = False


@dataclass
class Scope:
    kind: str                 # module | class | function
    parent: Optional["Scope"] = None
    names: Dict[str, NameInfo] = field(default_factory=dict)

    def lookup(self, name: str) -> Optional[NameInfo]:
        scope: Optional[Scope] = self
        while scope is not None:
            if name in scope.names:
                return scope.names[name]
            scope = scope.parent
        return None

    def define(self, name: str, kind: str) -> NameInfo:
        info = self.names.setdefault(name, NameInfo())
        info.kind = kind
        info.assigned = True
        return info


@dataclass
class SemanticInfo:
    scopes: List[Scope] = field(default_factory=list)
    used_std_calls: List[str] = field(default_factory=list)
    declared_types: Dict[str, str] = field(default_factory=dict)


def infer_type(expr: Optional[I.IRExpr], info: Optional[NameInfo] = None) -> str:
    if expr is None:
        return info.type if info else "unknown"
    if isinstance(expr, I.IRConst):
        return {"num": "num", "str": "str", "bool": "bool",
                "null": "null", "undefined": "undefined"}.get(expr.kind, "unknown")
    if isinstance(expr, I.IRStr):
        return "str"
    if isinstance(expr, I.IRArray):
        return "list"
    if isinstance(expr, I.IRDict):
        return "dict"
    if isinstance(expr, (I.IRFuncExpr, I.IRLambda)):
        return "func"
    if isinstance(expr, I.IRBinOp):
        if expr.op in ("+", "-", "*", "/", "//", "%", "**"):
            lt = infer_type(expr.left)
            if expr.op == "+" and lt == "str":
                return "str"
            return "num" if lt in ("num", "unknown") else "unknown"
        if expr.op in ("==", "!=", "<", "<=", ">", ">=", "and", "or", "in"):
            return "bool"
        return "unknown"
    if isinstance(expr, I.IRUnaryOp):
        return "bool" if expr.op == "not" else "num"
    if isinstance(expr, I.IRStdCall):
        if expr.name in ("len", "string.length", "array.index_of"):
            return "num"
        if expr.name in ("str", "string.upper", "string.lower", "string.substring",
                         "string.trim", "string.concat"):
            return "str"
        if expr.name in ("int", "float", "math.sqrt", "math.floor", "math.ceil", "abs"):
            return "num"
        if expr.name == "bool":
            return "bool"
        if expr.name in ("list", "array.slice"):
            return "list"
        if expr.name == "dict":
            return "dict"
        if expr.name in ("range", "enumerate", "zip", "sorted", "reversed", "map", "filter"):
            return "list"
        return "unknown"
    if isinstance(expr, I.IRCall):
        return "unknown"
    if isinstance(expr, I.IRName):
        return info.type if info else "unknown"
    return "unknown"


class SemanticAnalyzer:
    def __init__(self, diagnostics: DiagnosticBag):
        self.d = diagnostics
        self.info = SemanticInfo()

    def analyze(self, module: I.IRModule) -> SemanticInfo:
        self.module_scope = Scope("module")
        self.info.scopes.append(self.module_scope)
        # First pass: define module-level names so forward refs resolve.
        self._predefine(module.body, self.module_scope)
        self._stmts(module.body, self.module_scope)
        return self.info

    # -- helpers -----------------------------------------------------------
    def _predefine(self, stmts, scope: Scope) -> None:
        for st in stmts:
            if isinstance(st, I.IRFuncDef):
                scope.define(st.name, "global")
            elif isinstance(st, I.IRClassDef):
                scope.define(st.name, "global")
            elif isinstance(st, I.IRVar) and isinstance(st.target, I.IRName):
                scope.define(st.target.id, "global")
            elif isinstance(st, I.IRImport):
                if st.module and st.module not in scope.names:
                    scope.define(st.module, "global")
                for orig, alias in st.names:
                    nm = alias or orig
                    if nm and nm not in scope.names:
                        scope.define(nm, "global")

    def _stmts(self, stmts, scope: Scope) -> None:
        for st in stmts:
            self._stmt(st, scope)

    def _stmt(self, st, scope: Scope) -> None:
        if isinstance(st, I.IRVar):
            self._expr(st.value, scope, define=(st.target.id if isinstance(st.target, I.IRName) else None))
            if isinstance(st.target, I.IRName):
                scope.define(st.target.id, "local")
                t = infer_type(st.value)
                if t != "unknown":
                    scope.names[st.target.id].type = t
            else:
                self._expr(st.target, scope)
            if st.annotation is not None:
                self._expr(st.annotation, scope)
        elif isinstance(st, I.IRAssign):
            self._expr(st.value, scope)
            if isinstance(st.target, I.IRName):
                existing = scope.lookup(st.target.id)
                if existing is None:
                    scope.define(st.target.id, "local")
                    t = infer_type(st.value)
                    if t != "unknown":
                        scope.names[st.target.id].type = t
                elif not existing.assigned and scope.kind == "function":
                    existing.used_before_assign = True
                    self.d.warning("W3001", f"'{st.target.id}' may be used before assignment",
                                   st.span)
                else:
                    t = infer_type(st.value)
                    if t != "unknown" and existing.type == "unknown":
                        existing.type = t
            else:
                self._expr(st.target, scope)
        elif isinstance(st, I.IRExprStmt):
            self._expr(st.expr, scope)
        elif isinstance(st, I.IRFuncDef):
            for p in st.params:
                if p.default is not None:
                    self._expr(p.default, scope)
            body_scope = Scope("function", scope)
            self.info.scopes.append(body_scope)
            for p in st.params:
                body_scope.define(p.name, "param")
                if p.annotation is not None:
                    self._expr(p.annotation, scope)
            if st.returns is not None:
                self._expr(st.returns, scope)
            self._predefine(st.body, body_scope)
            self._stmts(st.body, body_scope)
        elif isinstance(st, I.IRClassDef):
            for b in list(st.bases) + list(st.interfaces):
                self._expr(b, scope)
            class_scope = Scope("class", scope)
            self.info.scopes.append(class_scope)
            self._predefine(st.body, class_scope)
            self._stmts(st.body, class_scope)
        elif isinstance(st, I.IRIf):
            self._expr(st.test, scope)
            self._stmts(st.body, scope)
            self._stmts(st.orelse, scope)
        elif isinstance(st, I.IRWhile):
            self._expr(st.test, scope)
            self._stmts(st.body, scope)
        elif isinstance(st, I.IRFor):
            self._expr(st.iter, scope)
            if st.key_target is not None:
                self._expr(st.key_target, scope)
            if isinstance(st.target, I.IRName):
                scope.define(st.target.id, "local")
            else:
                self._expr(st.target, scope)
            self._stmts(st.body, scope)
        elif isinstance(st, I.IRForC):
            if st.init is not None:
                self._stmt(st.init, scope)
            if st.test is not None:
                self._expr(st.test, scope)
            if st.update is not None:
                self._expr(st.update, scope)
            self._stmts(st.body, scope)
        elif isinstance(st, I.IRReturn):
            if st.value is not None:
                self._expr(st.value, scope)
        elif isinstance(st, I.IRTry):
            self._stmts(st.body, scope)
            for h in st.handlers:
                if h.type is not None:
                    self._expr(h.type, scope)
                hscope = Scope("function", scope) if h.name else scope
                if h.name:
                    self.info.scopes.append(hscope)
                    hscope.define(h.name, "local")
                self._stmts(h.body, hscope)
            self._stmts(st.finalbody, scope)
        elif isinstance(st, I.IRRaise):
            if st.exc is not None:
                self._expr(st.exc, scope)
        elif isinstance(st, I.IRDelete):
            for t in st.targets:
                self._expr(t, scope)
        elif isinstance(st, I.IRAssert):
            self._expr(st.test, scope)
            if st.msg is not None:
                self._expr(st.msg, scope)
        elif isinstance(st, I.IRUnsupported):
            pass

    def _expr(self, expr, scope: Scope, define: Optional[str] = None) -> None:
        if expr is None:
            return
        if isinstance(expr, I.IRName):
            if expr.id in ("this", "self"):
                expr.kind = "this"
                return
            info = scope.lookup(expr.id)
            if info is None:
                if expr.id in BUILTIN_FUNCTIONS or expr.id in (
                    "true", "false", "null", "undefined", "None", "True", "False",
                ):
                    expr.kind = "builtin"
                else:
                    expr.kind = "global"
            else:
                expr.kind = info.kind
                if scope.kind == "function" and not info.assigned and info.kind == "local":
                    info.used_before_assign = True
                    self.d.warning("W3001", f"'{expr.id}' may be used before assignment", expr.span)
            return
        if isinstance(expr, (I.IRConst, I.IRStr, I.IRRegex, I.IRThis,
                             I.IRUnsupportedExpr)):
            return
        if isinstance(expr, I.IRBinOp):
            self._expr(expr.left, scope)
            self._expr(expr.right, scope)
        elif isinstance(expr, I.IRUnaryOp):
            self._expr(expr.operand, scope)
        elif isinstance(expr, I.IRIfExp):
            self._expr(expr.test, scope); self._expr(expr.body, scope); self._expr(expr.orelse, scope)
        elif isinstance(expr, I.IRCall):
            self._expr(expr.func, scope)
            for a in expr.args:
                self._expr(a, scope)
            for _, a in expr.keywords:
                self._expr(a, scope)
        elif isinstance(expr, I.IRStdCall):
            if expr.name not in self.info.used_std_calls:
                self.info.used_std_calls.append(expr.name)
            for a in expr.args:
                self._expr(a, scope)
        elif isinstance(expr, I.IRAttr):
            self._expr(expr.value, scope)
        elif isinstance(expr, I.IRIndex):
            self._expr(expr.value, scope); self._expr(expr.index, scope)
        elif isinstance(expr, I.IRSlice):
            self._expr(expr.value, scope)
            for p in (expr.lower, expr.upper, expr.step):
                if p is not None:
                    self._expr(p, scope)
        elif isinstance(expr, I.IRArray):
            for e in expr.elts:
                self._expr(e, scope)
        elif isinstance(expr, I.IRDict):
            for k, v in zip(expr.keys, expr.values):
                self._expr(k, scope); self._expr(v, scope)
        elif isinstance(expr, (I.IRTuple, I.IRSet)):
            for e in expr.elts:
                self._expr(e, scope)
        elif isinstance(expr, I.IRFuncExpr):
            fscope = Scope("function", scope)
            self.info.scopes.append(fscope)
            for p in expr.params:
                fscope.define(p.name, "param")
                if p.default is not None:
                    self._expr(p.default, scope)
            self._stmts(expr.body, fscope)
        elif isinstance(expr, I.IRLambda):
            fscope = Scope("function", scope)
            self.info.scopes.append(fscope)
            for p in expr.params:
                fscope.define(p.name, "param")
            self._expr(expr.body, fscope)
        elif isinstance(expr, I.IRAssignExpr):
            self._expr(expr.value, scope)
            self._expr(expr.target, scope)
        elif isinstance(expr, I.IRSpread):
            self._expr(expr.value, scope)
        elif isinstance(expr, I.IRAwait):
            self._expr(expr.value, scope)
        elif isinstance(expr, I.IRNew):
            self._expr(expr.cls, scope)
            for a in expr.args:
                self._expr(a, scope)
        elif isinstance(expr, I.IRYield):
            if expr.value is not None:
                self._expr(expr.value, scope)
        elif isinstance(expr, I.IRComprehension):
            if expr.iter is not None:
                self._expr(expr.iter, scope)
            if isinstance(expr.target, I.IRName):
                scope.define(expr.target.id, "local")
            else:
                self._expr(expr.target, scope)
            if expr.elt is not None:
                self._expr(expr.elt, scope)
            if expr.key is not None:
                self._expr(expr.key, scope)
            for cond in expr.ifs:
                self._expr(cond, scope)


def analyze(module: I.IRModule, diagnostics: DiagnosticBag) -> SemanticInfo:
    return SemanticAnalyzer(diagnostics).analyze(module)

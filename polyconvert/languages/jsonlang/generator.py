"""JSON generator (PolyIR → pretty-printed JSON text)."""

from __future__ import annotations

import json
from typing import Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter
from polyconvert.core.diagnostics import DiagnosticBag


class JSONGenerator:
    """Renders IR data literals as JSON; code constructs are reported U."""

    def __init__(self, diagnostics: DiagnosticBag):
        self.d = diagnostics
        self._warned = set()

    def _note_once(self, key, code, msg, span=None, hint=None):
        if key not in self._warned:
            self._warned.add(key)
            self.d.warning(code, msg, span, hint)

    def generate(self, module: I.IRModule) -> str:
        body = list(module.body)
        # unwrap the single `data` declaration produced by the JSON parser
        if len(body) == 1 and isinstance(body[0], I.IRVar) and \
                isinstance(body[0].target, I.IRName) and body[0].target.id == "data" \
                and body[0].value is not None:
            value = body[0].value
        elif len(body) == 1 and isinstance(body[0], I.IRExprStmt):
            value = body[0].expr
        else:
            # multiple statements: keep only literal data, report the rest
            items = {}
            kept_any = False
            for s in body:
                name = None
                value = None
                if isinstance(s, I.IRVar) and isinstance(s.target, I.IRName):
                    name, value = s.target.id, s.value
                elif isinstance(s, I.IRAssign) and isinstance(s.target, I.IRName) \
                        and (s.op or "=") == "=":
                    name, value = s.target.id, s.value
                if name is not None and value is not None and self._is_data(value):
                    items[name] = self._to_python(value)
                    kept_any = True
                    continue
                if isinstance(s, I.IRImport):
                    continue
                else:
                    self.d.unsupported("U7101", f"{type(s).__name__} cannot be "
                                               "represented in JSON; only data "
                                               "declarations convert", getattr(s, "span", None),
                                       construct=type(s).__name__)
            if not kept_any:
                return "{}"
            value = None
            return json.dumps(items, indent=2, ensure_ascii=False) + "\n"
        text = self._render(value)
        return text

    @staticmethod
    def _is_data(e: I.IRExpr) -> bool:
        return isinstance(e, (I.IRConst, I.IRStr, I.IRArray, I.IRDict, I.IRSet,
                              I.IRTuple))

    def _to_python(self, e: I.IRExpr):
        if isinstance(e, I.IRConst):
            if e.kind in ("null", "undefined"):
                return None
            if e.kind == "bool":
                return bool(e.value)
            return e.value
        if isinstance(e, I.IRStr):
            if e.is_plain:
                return e.plain_value
            return "".join(p if isinstance(p, str) else "" for p in e.parts)
        if isinstance(e, I.IRArray):
            return [self._to_python(x) for x in e.elts]
        if isinstance(e, I.IRTuple):
            return [self._to_python(x) for x in e.elts]
        if isinstance(e, I.IRSet):
            return [self._to_python(x) for x in e.elts]
        if isinstance(e, I.IRDict):
            out = {}
            for k, v in zip(e.keys, e.values):
                out[self._key_str(k)] = self._to_python(v)
            return out
        return None

    def _key_str(self, k: I.IRExpr) -> str:
        if isinstance(k, I.IRStr):
            return k.plain_value if k.is_plain else str(k)
        if isinstance(k, I.IRConst):
            return str(k.value)
        if isinstance(k, I.IRName):
            return k.id
        return str(k)

    def _render(self, e: Optional[I.IRExpr]) -> str:
        if e is None:
            return "null"
        if isinstance(e, (I.IRConst, I.IRStr, I.IRArray, I.IRDict, I.IRSet,
                          I.IRTuple)):
            try:
                return json.dumps(self._to_python(e), indent=2,
                                  ensure_ascii=False) + "\n"
            except (TypeError, ValueError):
                pass
        self.d.unsupported("U7101", f"{type(e).__name__} cannot be represented "
                                   "in JSON", getattr(e, "span", None),
                           construct=type(e).__name__)
        return "null\n"

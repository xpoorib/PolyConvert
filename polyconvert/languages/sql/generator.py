"""SQL generator: IR modules -> DDL/DML statements."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ir as I
from polyconvert.core.codegen import CodeWriter

TYPE_MAP = {
    "str": "TEXT", "string": "TEXT", "int": "INTEGER", "float": "REAL",
    "bool": "BOOLEAN", "list": "TEXT", "dict": "TEXT", "set": "TEXT",
    "any": "TEXT", "object": "TEXT", "num": "REAL", "tuple": "TEXT",
    "void": "TEXT",
}

STDLIB_MAP = {
    "len": "LENGTH({0})",
    "str": "CAST({0} AS TEXT)",
    "int": "CAST({0} AS INTEGER)",
    "float": "CAST({0} AS REAL)",
    "bool": "CAST({0} AS BOOLEAN)",
    "abs": "ABS({0})",
    "round": "ROUND({0})",
    "sum": "SUM({0})",
    "min": "MIN({0})",
    "max": "MAX({0})",
    "math.sqrt": "SQRT({0})",
    "math.floor": "FLOOR({0})",
    "math.ceil": "CEIL({0})",
    "math.abs": "ABS({0})",
    "math.pow": "POWER({0}, {1})",
    "math.round": "ROUND({0})",
    "string.upper": "UPPER({0})",
    "string.lower": "LOWER({0})",
    "string.trim": "TRIM({0})",
    "string.concat": "({0} || {1})",
    "string.length": "LENGTH({0})",
    "now": "NOW()",
}

_ESCAPES = {"'": "''", "\n": " ", "\r": "", "\t": " "}


class SQLGenerator:
    def __init__(self, diagnostics):
        self.d = diagnostics
        self._warned = set()

    def _note(self, key: str, code: str, msg: str, span=None) -> None:
        if key not in self._warned:
            self._warned.add(key)
            self.d.warning(code, msg, span)

    def generate(self, module: I.IRModule) -> str:
        w = CodeWriter(indent_unit="  ")
        emitted = False
        for comment in module.comments or []:
            for line in comment.split("\n"):
                w.line("-- " + line.strip())
        for s in module.body:
            before = w.result()
            self.stmt(w, s)
            if w.result() != before:
                if emitted:
                    w.blank()
                emitted = True
        return w.result()

    # ------------------------------------------------------- statements
    def stmt(self, w: CodeWriter, s: I.IRStmt) -> None:
        if isinstance(s, I.IRImport):
            w.line(f"-- import {s.module or ''}".rstrip())
            return
        if isinstance(s, I.IRClassDef):
            self._create_table(w, s)
            return
        if isinstance(s, I.IRVar):
            self._var(w, s)
            return
        if isinstance(s, I.IRAssign):
            # INSERT-like data assignment: t = {...} / t = [...]
            if isinstance(s.target, I.IRName) and isinstance(
                    s.value, (I.IRDict, I.IRArray)):
                self._insert_from_value(w, s.target.id, s.value)
                return
            self._note("assign", "W9301",
                       "assignments outside table data are not "
                       "representable in SQL; skipped", getattr(s, "span",
                                                                None))
            return
        if isinstance(s, I.IRExprStmt):
            self._expr_stmt(w, s)
            return
        if isinstance(s, I.IRFuncDef):
            self.d.unsupported("U9301", "functions have no SQL "
                               "representation; skipped",
                               getattr(s, "span", None), construct="function")
            w.line(f"-- function {s.name} skipped")
            return
        if isinstance(s, I.IRStrStmt):
            text = s.raw or s.text if hasattr(s, "text") else (s.raw or "")
            for line in str(text).split("\n"):
                w.line(line)
            return
        if isinstance(s, I.IRUnsupported):
            for line in (s.text or s.message if hasattr(s, "text")
                         else str(s)).split("\n"):
                w.line("-- " + line)
            return
        if isinstance(s, (I.IRIf, I.IRWhile, I.IRFor, I.IRForC, I.IRTry,
                          I.IRReturn, I.IRRaise, I.IRBreak, I.IRContinue,
                          I.IRDelete, I.IRGlobal, I.IRPass, I.IRAssert)):
            self.d.unsupported("U9302", f"control flow "
                               f"({type(s).__name__}) has no SQL "
                               "representation; skipped",
                               getattr(s, "span", None),
                               construct=type(s).__name__)
            w.line(f"-- {type(s).__name__} skipped")
            return
        self._note("stmt:" + type(s).__name__, "W9302",
                   f"statement {type(s).__name__} skipped",
                   getattr(s, "span", None))

    def _create_table(self, w: CodeWriter, s: I.IRClassDef) -> None:
        cols: List[str] = []
        for f in s.body:
            if isinstance(f, I.IRVar):
                ann = None
                if f.annotation is not None:
                    ann = (f.annotation.id if isinstance(f.annotation,
                                                         I.IRName)
                           else self.expr(f.annotation))
                sql_type = TYPE_MAP.get((ann or "TEXT").lower(),
                                        (ann or "TEXT").upper()
                                        if ann and ann.replace("_", "")
                                        .isalnum() else "TEXT")
                if ann and ann.lower() in TYPE_MAP:
                    sql_type = TYPE_MAP[ann.lower()]
                cols.append(f"  {self.expr(f.target)} {sql_type}")
            else:
                self._note("col:" + type(f).__name__, "W9303",
                           "non-column class member skipped in CREATE "
                           "TABLE", getattr(s, "span", None))
        if not cols:
            w.line(f"-- CREATE TABLE {s.name} (no columns)")
            return
        w.line(f"CREATE TABLE {s.name} (")
        w.indent()
        for i, c in enumerate(cols):
            w.line(c + ("," if i < len(cols) - 1 else ""))
        w.dedent()
        w.line(");")

    def _var(self, w: CodeWriter, s: I.IRVar) -> None:
        name = self.expr(s.target)
        if isinstance(s.value, I.IRDict):
            self._insert_from_value(w, name, s.value)
            return
        if isinstance(s.value, I.IRArray) and s.value.elts and all(
                isinstance(e, I.IRDict) for e in s.value.elts):
            for row in s.value.elts:
                self._insert_from_value(w, name, row)
            return
        if s.value is None:
            # schema-only SELECT shape: emit a commented placeholder
            w.line(f"-- result shape '{name}' (no rows)")
            return
        self._note("var:" + name, "W9304",
                   f"variable '{name}' is not table data; skipped",
                   getattr(s, "span", None))

    def _insert_from_value(self, w: CodeWriter, table: str,
                           value: I.IRExpr) -> None:
        if isinstance(value, I.IRDict):
            cols = [self._key_text(k) for k in value.keys]
            vals = [self.expr(v) for v in value.values]
            if cols and all(cols):
                w.line(f"INSERT INTO {table} ({', '.join(cols)})")
                w.line(f"VALUES ({', '.join(vals)});")
                return
            w.line(f"INSERT INTO {table} VALUES ({', '.join(vals)});")
            return
        if isinstance(value, I.IRArray):
            rows = value.elts
            if rows and all(isinstance(r, I.IRDict) for r in rows):
                cols = [self._key_text(k) for k in rows[0].keys]
                w.line(f"INSERT INTO {table} ({', '.join(cols)})")
                for i, r in enumerate(rows):
                    vals = [self.expr(v) for v in r.values]
                    row_text = "(" + ", ".join(vals) + ")"
                    prefix = "VALUES " if i == 0 else "       "
                    suffix = ");" if i == len(rows) - 1 else ","
                    w.line(prefix + row_text + suffix)
                return
            vals = [self.expr(v) for v in rows]
            w.line(f"INSERT INTO {table} VALUES ({', '.join(vals)});")
            return
        self._note("insert:" + table, "W9305",
                   "unsupported INSERT payload; skipped")
        w.line(f"-- INSERT INTO {table} skipped")

    def _key_text(self, k: I.IRExpr) -> str:
        if isinstance(k, I.IRStr):
            return "".join(p for p in k.parts if isinstance(p, str))
        if isinstance(k, I.IRConst) and isinstance(k.value, str):
            return k.value
        return self.expr(k)

    def _expr_stmt(self, w: CodeWriter, s: I.IRExprStmt) -> None:
        e = s.expr
        if isinstance(e, I.IRCall) and isinstance(e.func, I.IRName):
            fid = e.func.id
            if fid == "insert" and len(e.args) >= 2:
                table = self.expr(e.args[0])
                self._insert_from_value(w, table, e.args[1])
                return
            if fid == "update" and len(e.args) >= 2:
                table = self.expr(e.args[0])
                sets = e.args[1]
                clause = self._set_clause(sets)
                line = f"UPDATE {table} SET {clause}"
                if len(e.args) >= 3:
                    line += f" WHERE {self.expr(e.args[2])}"
                w.line(line + ";")
                return
            if fid == "delete" and len(e.args) >= 1:
                table = self.expr(e.args[0])
                line = f"DELETE FROM {table}"
                if len(e.args) >= 2:
                    line += f" WHERE {self.expr(e.args[1])}"
                w.line(line + ";")
                return
            if fid in ("drop_table", "drop_view", "drop_index") and e.args:
                kind = fid.split("_", 1)[1].upper()
                w.line(f"DROP {kind} {self.expr(e.args[0])};")
                return
            if fid == "select" and len(e.args) >= 2:
                table = self.expr(e.args[0])
                shape = e.args[1]
                if isinstance(shape, I.IRDict):
                    cols = [self._key_text(k) for k in shape.keys]
                    w.line(f"SELECT {', '.join(cols)} FROM {table};")
                else:
                    w.line(f"SELECT * FROM {table};")
                return
            if fid in ("create_view",) and e.args:
                w.line(f"-- CREATE VIEW {self.expr(e.args[0])} (definition "
                       "not recovered)")
                return
            if fid == "alter_table" and e.args:
                w.line(f"-- ALTER TABLE {self.expr(e.args[0])} "
                       f"({self.expr(e.args[1])})")
                return
        self._note("exprstmt", "W9306",
                   "expression statements are not representable in SQL; "
                   "skipped", getattr(s, "span", None))
        w.line(f"-- {self.expr(e)} skipped")

    def _set_clause(self, sets: I.IRExpr) -> str:
        if isinstance(sets, I.IRDict):
            parts = []
            for k, v in zip(sets.keys, sets.values):
                parts.append(f"{self._key_text(k)} = {self.expr(v)}")
            return ", ".join(parts)
        return self.expr(sets)

    # ------------------------------------------------------- expressions
    def expr(self, e: Optional[I.IRExpr]) -> str:
        if e is None:
            return "NULL"
        if isinstance(e, I.IRConst):
            return self._const(e)
        if isinstance(e, I.IRStr):
            return self._string(e)
        if isinstance(e, I.IRName):
            return e.id
        if isinstance(e, I.IRAttr):
            base = self.expr(e.value)
            if e.attr == "*":
                return base + ".*"
            return f"{base}.{e.attr}"
        if isinstance(e, I.IRBinOp):
            return self._binop(e)
        if isinstance(e, I.IRUnaryOp):
            if e.op == "not":
                return f"NOT {self.expr(e.operand)}"
            if e.op == "neg":
                return f"-{self.expr(e.operand)}"
            if e.op == "pos":
                return f"+{self.expr(e.operand)}"
            if e.op == "bitnot":
                return f"~{self.expr(e.operand)}"
            return f"{e.op} {self.expr(e.operand)}"
        if isinstance(e, I.IRArray):
            return "(" + ", ".join(self.expr(x) for x in e.elts) + ")"
        if isinstance(e, I.IRTuple):
            return "(" + ", ".join(self.expr(x) for x in e.elts) + ")"
        if isinstance(e, I.IRDict):
            return self._set_clause(e)
        if isinstance(e, I.IRIfExp):
            return (f"CASE WHEN {self.expr(e.test)} THEN "
                    f"{self.expr(e.body)} ELSE {self.expr(e.orelse)} END")
        if isinstance(e, I.IRCall):
            return self._call(e)
        if isinstance(e, I.IRStdCall):
            return self._stdcall(e)
        if isinstance(e, I.IRIndex):
            return f"{self.expr(e.value)}[{self.expr(e.index)}]"
        if isinstance(e, I.IRSet):
            return "(" + ", ".join(self.expr(x) for x in e.elts) + ")"
        self._note("expr:" + type(e).__name__, "W9307",
                   f"expression {type(e).__name__} rendered as NULL",
                   getattr(e, "span", None))
        return "NULL"

    def _const(self, e: I.IRConst) -> str:
        v = e.value
        if e.kind == "str" or isinstance(v, str):
            if e.kind in ("num", "bool", "none") and not isinstance(v, str):
                pass
            else:
                text = str(v)
                for a, b in _ESCAPES.items():
                    text = text.replace(a, b)
                return f"'{text}'"
        if e.kind == "bool" or isinstance(v, bool):
            return "TRUE" if v else "FALSE"
        if e.kind == "none" or v is None:
            return "NULL"
        return str(v)

    def _string(self, e: I.IRStr) -> str:
        chunks: List[str] = []
        for p in e.parts:
            if isinstance(p, str):
                text = p
                for a, b in _ESCAPES.items():
                    text = text.replace(a, b)
                chunks.append(text)
            else:
                chunks.append("' || " + self.expr(p) + " || '")
        return "'" + "".join(chunks) + "'"

    def _binop(self, e: I.IRBinOp) -> str:
        op = e.op
        mapping = {
            "==": "=", "!=": "<>", "and": "AND", "or": "OR",
            "concat": "||", "in": "IN", "not in": "NOT IN",
            "%": "%", "**": "^", "//": "/",
        }
        op = mapping.get(op, op)
        if op in ("IN", "NOT IN"):
            right = self.expr(e.right)
            if not right.startswith("("):
                right = f"({right})"
            return f"{self.expr(e.left)} {op} {right}"
        return f"({self.expr(e.left)} {op} {self.expr(e.right)})"

    def _call(self, e: I.IRCall) -> str:
        if isinstance(e.func, I.IRName):
            fid = e.func.id
            if fid in ("insert", "update", "delete") and e.args:
                # nested data-manipulation call used as an expression
                self._note("nested:" + fid, "W9308",
                           f"nested {fid}(...) rendered as a comment",
                           getattr(e, "span", None))
                return f"/* {fid}(...) */"
            args = ", ".join(self.expr(a) for a in e.args)
            return f"{fid}({args})"
        return f"{self.expr(e.func)}(" + \
            ", ".join(self.expr(a) for a in e.args) + ")"

    def _stdcall(self, e: I.IRStdCall) -> str:
        template = STDLIB_MAP.get(e.name)
        args = [self.expr(a) for a in e.args]
        if template is None:
            self._note("std:" + e.name, "W9309",
                       f"no SQL template for '{e.name}'; emitted as a "
                       "generic call", getattr(e, "span", None))
            return f"{e.name}(" + ", ".join(args) + ")"
        if "{*}" in template:
            return template.replace("{*}", ", ".join(args))
        rendered = template
        import re as _re
        used = 0
        for m in _re.finditer(r"\{(\d+)\}", template):
            used = max(used, int(m.group(1)) + 1)
        if len(args) > used:
            self._note("extra:" + e.name, "W9310",
                       f"'{e.name}' received {len(args)} arguments; only "
                       f"{used} used by the SQL template",
                       getattr(e, "span", None))
        for i, a in enumerate(args):
            rendered = rendered.replace("{" + str(i) + "}", a)
        return rendered

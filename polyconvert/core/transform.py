"""Transformation engine: IR normalisation passes.

* ``canonicalize_stdlib`` — rewrites recognised calls/methods into
  :class:`IRStdCall` with *canonical* builtin ids, so each target generator
  can map them through its own stdlib table.
* ``fold_constants`` — deterministic constant folding for arithmetic,
  comparison and string concatenation.
* ``canonical_names``     — ``this``/``self`` unification is done at lowering;
  this pass rewrites late-bound aliases (``undefined`` etc.).

All passes are pure tree rewrites; nothing is executed.
"""

from __future__ import annotations

from typing import Optional

from polyconvert.core import ir as I
from polyconvert.core.diagnostics import DiagnosticBag
from polyconvert.core.semantics import BUILTIN_FUNCTIONS, CANONICAL_METHODS

# Method-call canonicalisation: receiver methods with universal intent.
_CONSOLE_METHODS = {"log": "console.log", "error": "console.error", "warn": "console.warn"}


def canonicalize_stdlib(module: I.IRModule, source: str, diagnostics: DiagnosticBag) -> I.IRModule:
    """Rewrite recognised calls to :class:`IRStdCall` (canonical ids)."""

    def rewrite(node: I.IRNode) -> I.IRNode:
        if not isinstance(node, I.IRCall):
            return node
        func, args, kws = node.func, node.args, node.keywords
        if kws:
            return node  # keyword calls stay generic; targets report if unsupported
        # builtin function call: print(...), len(...), ...
        if isinstance(func, I.IRName) and func.id in BUILTIN_FUNCTIONS:
            if func.id in ("true", "false", "null", "undefined", "None", "True", "False"):
                return node
            return I.IRStdCall(func.id, list(args), span=node.span)
        # method call: recv.upper(...) -> string.upper(recv, ...)
        if isinstance(func, I.IRAttr):
            attr = func.attr
            # console.* must be checked before the generic method table
            # (otherwise console.log would canonicalise to math.log)
            if attr in _CONSOLE_METHODS and source in ("javascript", "typescript") \
                    and isinstance(func.value, I.IRName) and func.value.id == "console":
                return I.IRStdCall(_CONSOLE_METHODS[attr], list(args), span=node.span)
            if attr in CANONICAL_METHODS and source in (
                "python", "javascript", "typescript", "php", "java", "csharp", "json", "sql",
            ):
                canonical = CANONICAL_METHODS[attr]
                new_args = list(args)
                # module-style canonical names (math.sqrt) already encode the
                # receiver; only prepend real receivers (xs.push)
                if not (isinstance(func.value, I.IRName) and "." in canonical
                        and func.value.id.lower() == canonical.split(".")[0].lower()):
                    new_args = [func.value] + new_args
                return I.IRStdCall(canonical, new_args, span=node.span)
        return node

    return I.ir_transform(module, rewrite)


def _fold_bin(op: str, a, b):
    try:
        if op == "+" and isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a + b
        if op == "-" and isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a - b
        if op == "*" and isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a * b
        if op == "/" and isinstance(a, (int, float)) and isinstance(b, (int, float)) and b != 0:
            return a / b
        if op == "//" and isinstance(a, (int, float)) and isinstance(b, (int, float)) and b != 0:
            return a // b
        if op == "%" and isinstance(a, (int, float)) and isinstance(b, (int, float)) and b != 0:
            return a % b
        if op == "**" and isinstance(a, (int, float)) and isinstance(b, (int, float)):
            if abs(a) > 1 and b > 8:
                return None  # avoid huge values
            return a ** b
        if op == "concat" and isinstance(a, str) and isinstance(b, str):
            return a + b
        if op in ("==", "===", "!=") and type(a) is type(b) and isinstance(a, (int, float, str, bool)):
            eq = a == b
            return eq if op in ("==", "===") else not eq
        if op in ("<", "<=", ">", ">=") and type(a) is type(b) and isinstance(a, (int, float, str)):
            return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    except Exception:
        return None
    return None


def fold_constants(module: I.IRModule) -> I.IRModule:
    """Deterministic constant folding (numbers, plain strings, comparisons)."""

    def rewrite(node: I.IRNode) -> I.IRNode:
        if isinstance(node, I.IRBinOp):
            if isinstance(node.left, I.IRConst) and isinstance(node.right, I.IRConst):
                v = _fold_bin(node.op, node.left.value, node.right.value)
                if v is not None:
                    kind = "str" if isinstance(v, str) else ("bool" if isinstance(v, bool) else "num")
                    if isinstance(v, bool):
                        return I.IRConst(v, "bool", span=node.span)
                    return I.IRConst(v, kind, span=node.span)
        elif isinstance(node, I.IRStr):
            # merge adjacent literal parts
            parts = []
            for p in node.parts:
                if isinstance(p, str) and parts and isinstance(parts[-1], str):
                    parts[-1] += p
                else:
                    parts.append(p)
            if len(parts) == 1 and isinstance(parts[0], str):
                return I.IRConst(parts[0], "str", span=node.span)
            if parts != node.parts:
                return I.IRStr(parts, span=node.span)
        elif isinstance(node, I.IRUnaryOp):
            if node.op == "neg" and isinstance(node.operand, I.IRConst) and isinstance(node.operand.value, (int, float)):
                return I.IRConst(-node.operand.value, "num", span=node.span)
            if node.op == "not" and isinstance(node.operand, I.IRConst) and isinstance(node.operand.value, bool):
                return I.IRConst(not node.operand.value, "bool", span=node.span)
        elif isinstance(node, I.IRStdCall):
            # str("literal") -> literal
            if node.name == "str" and len(node.args) == 1 and isinstance(node.args[0], I.IRConst) \
                    and node.args[0].kind == "str":
                return node.args[0]
            if node.name in ("int", "float") and len(node.args) == 1 and isinstance(node.args[0], I.IRConst) \
                    and node.args[0].kind == "num":
                v = node.args[0].value
                v = int(v) if node.name == "int" else float(v)
                return I.IRConst(v, "num", span=node.span)
            if node.name == "bool" and len(node.args) == 1 and isinstance(node.args[0], I.IRConst) \
                    and node.args[0].kind == "bool":
                return node.args[0]
        return node

    return I.ir_transform(module, rewrite)


def apply_transforms(module: I.IRModule, source: str, diagnostics: DiagnosticBag) -> I.IRModule:
    module = canonicalize_stdlib(module, source, diagnostics)
    module = fold_constants(module)
    return module

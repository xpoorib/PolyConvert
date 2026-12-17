"""AST → PolyIR lowering.

The lowering is *generic* (the AST is already language-neutral); language
front-ends encode their quirks into canonical AST constructs before lowering
(e.g. PHP ``echo`` becomes ``print(...)``).  Anything the IR cannot represent
becomes an :class:`IRUnsupported` node **plus** a ``U****`' diagnostic — never
a silent drop.
"""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ast_nodes as A
from polyconvert.core import ir as I
from polyconvert.core.diagnostics import DiagnosticBag

# AST binary ops that map 1:1 onto IR.
_SIMPLE_OPS = {
    "+", "-", "*", "/", "//", "%", "**",
    "==", "!=", "===", "!==", "<", "<=", ">", ">=",
    "and", "or", "in", "not in", "|", "&", "^", "<<", ">>", "concat",
}


class Lowerer:
    def __init__(self, diagnostics: DiagnosticBag, source_lang: str = "",
                 filename: Optional[str] = None):
        self.d = diagnostics
        self.source_lang = source_lang
        self.filename = filename
        self.saw_concat = False

    # -- entry -------------------------------------------------------------
    def lower_module(self, mod: A.Module) -> I.IRModule:
        body: List[I.IRStmt] = []
        for item in mod.body:
            if isinstance(item, A.Stmt):
                lowered = self.stmt(item)
                lowered = lowered if isinstance(lowered, list) else [lowered]
                self._carry_comment(item, lowered)
                body.extend(lowered)
        ir = I.IRModule(body=body, file=mod.file or self.filename, source_lang=self.source_lang)
        ir.comments = list(getattr(mod, "comments", []) or [])
        if self.saw_concat and self.source_lang in ("php", "javascript", "typescript"):
            self.d.warning(
                "W1010",
                "string concatenation operator converted to canonical '+' / 'concat' form; "
                "verify operands are strings in the target language",
                hint="PHP '.' and JavaScript '+' behave differently for non-string operands",
            )
        return ir

    # -- statements --------------------------------------------------------
    def stmt(self, s: A.Stmt):
        if isinstance(s, A.ExprStmt):
            return I.IRExprStmt(self.expr(s.expr), span=s.span)
        if isinstance(s, A.Assign):
            value = self.expr(s.value)
            out = []
            for t in s.targets:
                out.append(I.IRAssign(self.expr(t), value, op=s.op, span=s.span))
            return out
        if isinstance(s, A.AnnAssign):
            if isinstance(s.target, A.Name):
                return I.IRVar(I.IRName(s.target.id), self.expr(s.value) if s.value else None,
                               kind="let", annotation=self.expr(s.annotation), span=s.span)
            return I.IRAssign(self.expr(s.target), self.expr(s.value), span=s.span)
        if isinstance(s, A.VarDecl):
            return I.IRVar(self.expr(s.target), self.expr(s.value) if s.value is not None else None,
                           kind=s.kind, annotation=self.expr(s.annotation) if s.annotation else None,
                           exported=s.exported,
                           modifiers=list(getattr(s, "modifiers", []) or []),
                           span=s.span)
        if isinstance(s, A.FuncDef):
            return I.IRFuncDef(
                name=s.name,
                params=[self.param(p) for p in s.params],
                body=self.stmts(s.body),
                returns=self.expr(s.returns) if s.returns else None,
                decorators=[self.expr(d) for d in s.decorators],
                is_async=s.is_async, is_static=s.is_static, visibility=s.visibility,
                is_generator=s.is_generator, property_kind=s.property_kind,
                exported=s.exported, span=s.span,
            )
        if isinstance(s, A.ClassDef):
            return I.IRClassDef(
                name=s.name,
                bases=[self.expr(b) for b in s.bases],
                interfaces=[self.expr(b) for b in s.interfaces],
                body=self.stmts(s.body),
                decorators=[self.expr(d) for d in s.decorators],
                is_abstract=s.is_abstract, visibility=s.visibility,
                exported=s.exported,
                kind=getattr(s, "kind", "class"), span=s.span,
            )
        if isinstance(s, A.Return):
            return I.IRReturn(self.expr(s.value) if s.value is not None else None, span=s.span)
        if isinstance(s, A.If):
            return I.IRIf(self.expr(s.test), self.stmts(s.body), self.stmts(s.orelse), span=s.span)
        if isinstance(s, A.While):
            if s.orelse:
                self.d.unsupported("U2101", "while-else clause is not representable in PolyIR; "
                                            "the else clause is omitted",
                                   s.span, construct="while-else")
            return I.IRWhile(self.expr(s.test), self.stmts(s.body), span=s.span)
        if isinstance(s, A.For):
            if s.orelse:
                self.d.unsupported("U2102", "for-else clause is not representable in PolyIR; "
                                            "the else clause is omitted",
                                   s.span, construct="for-else")
            return I.IRFor(self.expr(s.target), self.expr(s.iter), self.stmts(s.body),
                           key_target=self.expr(s.key_target) if s.key_target else None,
                           span=s.span)
        if isinstance(s, A.ForC):
            init = self.stmt(s.init) if s.init is not None else None
            if isinstance(init, list):
                init = init[0] if init else None
            return I.IRForC(init=init,
                            test=self.expr(s.test) if s.test is not None else None,
                            update=self.expr(s.update) if s.update is not None else None,
                            body=self.stmts(s.body), span=s.span)
        if isinstance(s, A.Break):
            return I.IRBreak(span=s.span)
        if isinstance(s, A.Continue):
            return I.IRContinue(span=s.span)
        if isinstance(s, A.Try):
            handlers = [I.IRExceptHandler(self.expr(h.type) if h.type else None,
                                          h.name, self.stmts(h.body), span=h.span)
                        for h in s.handlers]
            if s.orelse:
                self.d.unsupported("U2103", "try-else clause is not representable in PolyIR; "
                                            "the else clause is omitted",
                                   s.span, construct="try-else")
            return I.IRTry(self.stmts(s.body), handlers, self.stmts(s.finalbody), span=s.span)
        if isinstance(s, A.Raise):
            return I.IRRaise(self.expr(s.exc) if s.exc else None,
                             self.expr(s.cause) if s.cause else None, span=s.span)
        if isinstance(s, A.Import):
            return I.IRImport(module=s.module, names=list(s.names), level=s.level,
                              raw=s.raw, span=s.span)
        if isinstance(s, A.Global):
            return I.IRGlobal(list(s.names), span=s.span)
        if isinstance(s, A.Delete):
            return I.IRDelete([self.expr(t) for t in s.targets], span=s.span)
        if isinstance(s, A.Pass):
            return I.IRPass(span=s.span)
        if isinstance(s, A.Assert):
            return I.IRAssert(self.expr(s.test),
                              self.expr(s.msg) if s.msg is not None else None, span=s.span)
        if isinstance(s, A.DoWhile):
            # do { body } while (test)  ->  while True: body; if not test: break
            body = self.stmts(s.body)
            check = I.IRIf(I.IRUnaryOp("not", self.expr(s.test)),
                           [I.IRBreak()], [], span=s.span)
            body.append(check)
            return I.IRWhile(I.IRConst(True, "bool"), body, span=s.span)
        if isinstance(s, A.Switch):
            return self._lower_switch(s)
        if isinstance(s, A.StrStmt):
            return I.IRStrStmt(s.text, raw=bool(getattr(s, "raw", False)),
                               span=s.span)
        if isinstance(s, A.UnsupportedStmt):
            self.d.unsupported("U2001", f"{s.construct} is not supported by the conversion engine"
                               + (f": {s.detail}" if s.detail else ""),
                               s.span, construct=s.construct)
            return I.IRUnsupported(s.construct, s.detail, s.original, span=s.span)
        # Paranoia: an unknown statement must not vanish.
        self.d.unsupported("U2099", f"unrecognised statement {type(s).__name__} dropped",
                           getattr(s, "span", None), construct=type(s).__name__)
        return I.IRUnsupported(type(s).__name__, "unrecognised statement", "", span=getattr(s, "span", None))

    def _lower_switch(self, s: A.Switch) -> List[I.IRStmt]:
        """switch -> subject variable + nested if/else chain.

        Fallthrough runs are merged so ``case 1: a; case 2: b`` executes
        ``a; b`` for subject==1 and ``b`` for subject==2 — semantics are
        preserved, not approximated.  A trailing ``break`` marks the end of a
        run (it is stripped from the emitted body).
        """
        line = s.span.start.line if s.span else 0
        subj_name = f"_switch{line}"
        subj_ref = I.IRName(subj_name, span=s.span)
        init = I.IRVar(I.IRName(subj_name, span=s.span), self.expr(s.subject),
                       kind="let", span=s.span)

        bodies: List[List[I.IRStmt]] = []
        tests: List[Optional[I.IRExpr]] = []
        exits: List[bool] = []
        for case in s.cases:
            body = self.stmts(case.body)
            had_trailing_break = bool(body) and isinstance(body[-1], I.IRBreak)
            if had_trailing_break:
                body = body[:-1]
            last = body[-1] if body else None
            exits.append(had_trailing_break or isinstance(
                last, (I.IRReturn, I.IRRaise, I.IRContinue)))
            bodies.append(body)
            tests.append(self.expr(case.test) if case.test is not None else None)

        n = len(bodies)
        default_idx = next((i for i, t in enumerate(tests) if t is None), None)

        # unmatched-subject path: default body plus anything it falls into
        final_else: List[I.IRStmt] = []
        if default_idx is not None:
            k = default_idx
            while k < n:
                final_else = final_else + bodies[k]
                if exits[k]:
                    break
                k += 1

        # matched paths: group fallthrough runs (a run may cross the default)
        grouped: List[tuple] = []          # (test, merged_body)
        merged_run = False
        i = 0
        while i < n:
            if tests[i] is None:
                i += 1
                continue
            run = list(bodies[i])
            j = i
            while j < n - 1 and not exits[j]:
                j += 1
                run = run + bodies[j]
            if j > i:
                merged_run = True
            grouped.append((tests[i], run))
            i += 1

        chain: List[I.IRStmt] = final_else
        for test, body in reversed(grouped):
            cond = I.IRBinOp("===", subj_ref, test, span=s.span)
            chain = [I.IRIf(cond, body, chain, span=s.span)]
        if merged_run:
            self.d.warning("W1030", "switch fallthrough converted to merged branches", s.span)
        return [init] + chain

    def stmts(self, items) -> List[I.IRStmt]:
        out: List[I.IRStmt] = []
        for it in items:
            if isinstance(it, A.Stmt):
                r = self.stmt(it)
                r = r if isinstance(r, list) else [r]
                self._carry_comment(it, r)
                out.extend(r)
        return out

    @staticmethod
    def _carry_comment(src, lowered) -> None:
        c = getattr(src, "comment", None)
        if c and lowered and getattr(lowered[0], "comment", None) is None:
            lowered[0].comment = c

    def param(self, p: A.Param) -> I.IRParam:
        return I.IRParam(p.name,
                         self.expr(p.annotation) if p.annotation else None,
                         self.expr(p.default) if p.default else None,
                         kind=p.kind, spread=p.spread, span=p.span)

    # -- expressions -------------------------------------------------------
    def expr(self, e) -> Optional[I.IRExpr]:
        if e is None:
            return None
        if isinstance(e, A.Name):
            if e.id in ("this", "self"):
                return I.IRThis(span=e.span)
            return I.IRName(e.id, span=e.span)
        if isinstance(e, A.Const):
            kind = e.kind
            if kind == "none":
                kind = "null"
            return I.IRConst(e.value, kind, span=e.span)
        if isinstance(e, A.Str):
            parts = [p if isinstance(p, str) else self.expr(p) for p in e.parts]
            return I.IRStr(parts, dict(e.specs), span=e.span)
        if isinstance(e, A.BinOp):
            op = e.op
            if op == ".":
                op = "concat"
                self.saw_concat = True
            if op == "??":
                # a ?? b  ->  a if a is not None else b  (a evaluated twice)
                left = self.expr(e.left)
                right = self.expr(e.right)
                return I.IRIfExp(left, left, right, span=e.span)
            return I.IRBinOp(op, self.expr(e.left), self.expr(e.right), span=e.span)
        if isinstance(e, A.UnaryOp):
            op = {"-": "neg", "+": "pos", "not": "not", "!": "not", "~": "bitnot",
                  "void": "void", "typeof": "typeof"}.get(e.op, e.op)
            if op == "void":
                return I.IRConst(None, "undefined", span=e.span)
            if op == "typeof":
                return I.IRStdCall("typeof", [self.expr(e.operand)], span=e.span)
            return I.IRUnaryOp(op, self.expr(e.operand), span=e.span)
        if isinstance(e, A.Compare):
            # a < b < c  ->  (a < b) and (b < c)   (operands re-evaluated; noted once)
            self.d.warning("W1012", "chained comparison expanded to a conjunction; "
                                   "middle operands are evaluated twice",
                           e.span, hint="avoid chaining comparisons on expressions with side effects")
            left = self.expr(e.left)
            exprs = [left]
            parts = []
            prev = left
            for op, comp in zip(e.ops, e.comparators):
                cur = self.expr(comp)
                parts.append(I.IRBinOp(_map_compare(op), prev, cur, span=e.span))
                prev = cur
            result = parts[0]
            for p in parts[1:]:
                result = I.IRBinOp("and", result, p, span=e.span)
            return result
        if isinstance(e, A.IfExpr):
            return I.IRIfExp(self.expr(e.test), self.expr(e.body), self.expr(e.orelse), span=e.span)
        if isinstance(e, A.Call):
            return I.IRCall(self.expr(e.func),
                            [self.expr(a) for a in e.args],
                            [(n, self.expr(v)) for n, v in e.keywords],
                            span=e.span)
        if isinstance(e, A.Attribute):
            return I.IRAttr(self.expr(e.value), e.attr, span=e.span)
        if isinstance(e, A.Index):
            if isinstance(e.index, A.SliceExpr):
                sl = e.index
                return I.IRSlice(self.expr(e.value),
                                 self.expr(sl.lower), self.expr(sl.upper),
                                 self.expr(sl.step), span=e.span)
            return I.IRIndex(self.expr(e.value), self.expr(e.index), span=e.span)
        if isinstance(e, A.SliceExpr):
            # Standalone slice only appears as an index (handled above); keep a
            # defensive representation so it is visible rather than dropped.
            return I.IRSlice(I.IRConst(0, "num"),
                             self.expr(e.lower), self.expr(e.upper),
                             self.expr(e.step), span=e.span)
        if isinstance(e, A.ArrayLit):
            return I.IRArray([self.expr(x) for x in e.elts], span=e.span)
        if isinstance(e, A.DictLit):
            return I.IRDict([self.expr(k) for k in e.keys], [self.expr(v) for v in e.values], span=e.span)
        if isinstance(e, A.TupleExpr):
            return I.IRTuple([self.expr(x) for x in e.elts], span=e.span)
        if isinstance(e, A.SetLit):
            return I.IRSet([self.expr(x) for x in e.elts], span=e.span)
        if isinstance(e, A.FuncExpr):
            return I.IRFuncExpr([self.param(p) for p in e.params], self.stmts(e.body),
                                name=e.name, is_async=e.is_async,
                                returns=self.expr(e.returns) if e.returns else None, span=e.span)
        if isinstance(e, A.Lambda):
            return I.IRLambda([self.param(p) for p in e.params], self.expr(e.body), span=e.span)
        if isinstance(e, A.AssignExpr):
            return I.IRAssignExpr(self.expr(e.target), self.expr(e.value), e.op, span=e.span)
        if isinstance(e, A.Spread):
            return I.IRSpread(self.expr(e.value), span=e.span)
        if isinstance(e, A.AwaitExpr):
            return I.IRAwait(self.expr(e.value), span=e.span)
        if isinstance(e, A.YieldExpr):
            return I.IRYield(self.expr(e.value) if e.value else None, e.from_iter, span=e.span)
        if isinstance(e, A.NewExpr):
            return I.IRNew(self.expr(e.cls), [self.expr(a) for a in e.args], span=e.span)
        if isinstance(e, A.RegexLit):
            return I.IRRegex(e.pattern, e.flags, span=e.span)
        if isinstance(e, A.Comprehension):
            return I.IRComprehension(
                kind=e.kind,
                elt=self.expr(e.elt) if e.elt is not None else None,
                key=self.expr(e.key) if e.key is not None else None,
                target=self.expr(e.target) if e.target is not None else None,
                iter=self.expr(e.iter) if e.iter is not None else None,
                ifs=[self.expr(i) for i in e.ifs],
                is_async=e.is_async, span=e.span,
            )
        if isinstance(e, A.UnsupportedExpr):
            self.d.unsupported("U2002", f"{e.construct} is not supported by the conversion engine"
                               + (f": {e.detail}" if e.detail else ""),
                               e.span, construct=e.construct)
            return I.IRUnsupportedExpr(e.construct, e.detail, e.original, span=e.span)
        self.d.unsupported("U2098", f"unrecognised expression {type(e).__name__} dropped",
                           getattr(e, "span", None), construct=type(e).__name__)
        return I.IRUnsupportedExpr(type(e).__name__, "unrecognised expression", "",
                                   span=getattr(e, "span", None))


def _map_compare(op: str) -> str:
    return {"is": "===", "is not": "!==", "not in": "not in"}.get(op, op)


def lower(mod: A.Module, diagnostics: DiagnosticBag, source_lang: str = "",
          filename: Optional[str] = None) -> I.IRModule:
    return Lowerer(diagnostics, source_lang, filename).lower_module(mod)

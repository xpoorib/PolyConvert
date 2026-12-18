"""SQL parser: DDL/DML statements lowered to generic AST nodes."""

from __future__ import annotations

from typing import List, Optional

from polyconvert.core import ast_nodes as A
from polyconvert.core.parser import ParserBase, ParseAbort
from polyconvert.core.tokens import TokenKind

_CMP = ("=", "<>", "!=", "<", "<=", ">", ">=")


class SQLParser(ParserBase):
    # ------------------------------------------------------------- module
    def parse_module(self) -> A.Module:
        stmts: List[A.Stmt] = []
        while not self.at_eof:
            if self.check(TokenKind.NEWLINE) or self.check(TokenKind.COMMENT):
                self.next()
                continue
            before = self.i
            s = self.statement()
            if s:
                stmts.extend(s if isinstance(s, list) else [s])
            if self.i == before:
                self.next()
        mod = A.Module(stmts)
        mod.comments = list(getattr(self, "pending_comments", []))
        return mod

    def kw(self, *values: str) -> bool:
        # look past newlines/comments: SQL clauses may wrap lines
        i = 0
        t = self.peek(i)
        while t.kind in (TokenKind.NEWLINE, TokenKind.COMMENT):
            i += 1
            t = self.peek(i)
        return (t.kind is TokenKind.KEYWORD
                and t.value.lower() in values)

    def eat_kw(self, *values: str) -> bool:
        if self.kw(*values):
            self.skip_newlines()
            self.next()
            return True
        return False

    def expect_kw(self, *values: str, what: str = "") -> None:
        if not self.eat_kw(*values):
            self.fail(f"expected {what or ' or '.join(values)}",
                      code="E9201")

    # -------------------------------------------------------- statements
    def statement(self) -> List[A.Stmt]:
        if self.kw("select"):
            return self.parse_select()
        if self.kw("insert"):
            return self.parse_insert()
        if self.kw("update"):
            return self.parse_update()
        if self.kw("delete"):
            return self.parse_delete()
        if self.kw("create"):
            return self.parse_create()
        if self.kw("drop"):
            return self.parse_drop()
        if self.kw("alter"):
            return self.parse_alter()
        span = self.current.span
        self.d.unsupported("U9201", f"unsupported SQL statement "
                           f"'{self.current.value}'",
                           span, construct=str(self.current.value))
        self.skip_statement()
        return []

    def skip_statement(self) -> None:
        depth = 0
        while not self.at_eof:
            t = self.current
            if t.kind is TokenKind.PUNCT and t.value == "(":
                depth += 1
            elif t.kind is TokenKind.PUNCT and t.value == ")":
                depth = max(0, depth - 1)
            elif depth == 0 and t.kind is TokenKind.PUNCT and t.value == ";":
                self.next()
                return
            self.next()

    def note(self, key: str, code: str, msg: str, span=None) -> None:
        if not hasattr(self, "_noted"):
            self._noted = set()
        if key not in self._noted:
            self._noted.add(key)
            self.d.warning(code, msg, span)

    # ----------------------------------------------------------- SELECT
    def parse_select(self) -> List[A.Stmt]:
        span = self.next().span  # select
        if self.eat_kw("distinct"):
            self.note("distinct", "W7501", "DISTINCT is not preserved; the "
                      "result shape is emitted without deduplication", span)
        elif self.eat_kw("all"):
            pass
        columns: List[A.Expr] = []
        aliases: List[str] = []
        star = False
        while True:
            if self.check(TokenKind.OP, "*"):
                self.next()
                star = True
                columns.append(A.Str(["*"], span=span))
                aliases.append("*")
            else:
                expr = self.parse_expr()
                alias = ""
                if self.eat_kw("as"):
                    alias = self.expect(TokenKind.IDENT,
                                        what="column alias").value
                elif self.check(TokenKind.IDENT):
                    alias = self.next().value
                columns.append(expr)
                aliases.append(alias or self._auto_alias(expr))
            if self.accept_value(","):
                self.skip_newlines()
                continue
            break
        table = "result"
        self.skip_newlines()
        if self.eat_kw("from"):
            table, joins = self._parse_from()
            for j in joins:
                self.note("join", "W7502", "JOIN clauses are not preserved "
                          "in the target; only the FROM table shape is "
                          "emitted", span)
        else:
            self.note("nofrom", "W7503", "SELECT without FROM emitted as a "
                      "one-row result shape", span)
        self.skip_newlines()
        if self.eat_kw("where"):
            self.parse_expr()
            self.note("where", "W7504", "WHERE clause dropped (result shape "
                      "only)", span)
        self.skip_newlines()
        if self.kw("group"):
            self.next()
            if self.eat_kw("by"):
                while True:
                    self.parse_expr()
                    if self.accept_value(","):
                        continue
                    break
            self.note("group", "W7505", "GROUP BY dropped", span)
        self.skip_newlines()
        if self.eat_kw("having"):
            self.parse_expr()
            self.note("having", "W7506", "HAVING clause dropped", span)
        self.skip_newlines()
        if self.kw("order"):
            self.next()
            if self.eat_kw("by"):
                while True:
                    self.parse_expr()
                    self.eat_kw("asc", "desc")
                    if self.accept_value(","):
                        continue
                    break
            self.note("order", "W7507", "ORDER BY dropped", span)
        self.skip_newlines()
        if self.eat_kw("limit"):
            self.parse_expr()
            if self.eat_kw("offset"):
                self.parse_expr()
            self.note("limit", "W7508", "LIMIT/OFFSET dropped", span)
        elif self.kw("offset"):
            self.next()
            self.parse_expr()
            self.note("limit", "W7508", "LIMIT/OFFSET dropped", span)
        self.eat_kw("union")
        if self.kw("all"):
            self.next()
        self.end_of_statement()
        keys: List[A.Expr] = []
        values: List[A.Expr] = []
        for col, alias in zip(columns, aliases):
            if isinstance(col, A.Str) and col.plain_value == "*":
                keys.append(A.Str(["*"], span=span))
            else:
                keys.append(A.Str([alias], span=span))
            values.append(A.Const(None, "none", span=span))
        shape = A.DictLit(keys=keys, values=values, span=span)
        if star:
            self.note("star", "W7509", "SELECT * expanded to a placeholder "
                      "shape (schema unknown)", span)
        return [A.ExprStmt(A.Call(A.Name("select", span=span),
                                  [A.Name(table, span=span), shape],
                                  span=span), span=span)]

    def _auto_alias(self, expr: A.Expr) -> str:
        if isinstance(expr, A.Name):
            return expr.id
        if isinstance(expr, A.Attribute):
            return expr.attr
        if isinstance(expr, A.Call) and isinstance(expr.func, A.Name):
            return expr.func.id
        return "col"

    def _parse_from(self):
        """table [alias] (JOIN table [alias] ON expr)* -> (name, joins)."""
        name = self._table_name()
        alias = ""
        if self.check(TokenKind.IDENT):
            alias = self.next().value
        joins = []
        while self.kw("join", "left", "right", "inner", "full", "outer",
                      "cross"):
            jspan = self.next().span
            self.eat_kw("left", "right", "inner", "full", "outer", "cross")
            self.eat_kw("outer")
            self.expect_kw("join", what="join")
            self._table_name()
            if self.check(TokenKind.IDENT):
                self.next()
            if self.eat_kw("on"):
                self.parse_expr()
            joins.append(jspan)
        return alias or name, joins

    def _table_name(self) -> str:
        self.skip_newlines()
        parts = [self.expect(TokenKind.IDENT, what="table name").value]
        while self.accept_value("."):
            parts.append(self.expect(TokenKind.IDENT, what="name").value)
        if self.check(TokenKind.IDENT) and not self.kw(
                "where", "join", "order", "group", "limit", "set",
                "values", "select", "on", "as"):
            parts[-1] = self.next().value if False else parts[-1]
        return parts[-1] if len(parts) == 1 else ".".join(parts)

    # ----------------------------------------------------------- INSERT
    def parse_insert(self) -> List[A.Stmt]:
        span = self.next().span  # insert
        self.expect_kw("into", what="INTO")
        table = self._table_name()
        cols: List[str] = []
        if self.accept_value("("):
            while True:
                cols.append(self.expect(TokenKind.IDENT,
                                        what="column name").value)
                if self.accept_value(","):
                    continue
                break
            self.expect_value(")", what="column list")
        self.skip_newlines()
        self.expect_kw("values", what="VALUES")
        rows: List[A.Expr] = []
        while True:
            self.expect_value("(", what="value tuple")
            vals: List[A.Expr] = []
            if not self.check(TokenKind.PUNCT, ")"):
                while True:
                    vals.append(self.parse_expr())
                    if self.accept_value(","):
                        continue
                    break
            self.expect_value(")", what="value tuple")
            if cols:
                row: A.Expr = A.DictLit(
                    keys=[A.Str([c], span=span) for c in cols],
                    values=vals, span=span)
            else:
                row = A.ArrayLit(elts=vals, span=span)
            rows.append(row)
            if self.accept_value(","):
                continue
            break
        self.end_of_statement()
        value: A.Expr = rows[0] if len(rows) == 1 else A.ArrayLit(
            elts=rows, span=span)
        if len(rows) > 1:
            self.note("multirow", "W7510", "multi-row INSERT collapsed into "
                      "one call", span)
        else:
            self.note("insert", "W7511", "INSERT approximated as an "
                      "`insert(table, row)` call in the target", span)
        return [A.ExprStmt(A.Call(A.Name("insert", span=span),
                                  [A.Name(table, span=span), value],
                                  span=span), span=span)]

    # ----------------------------------------------------------- UPDATE
    def parse_update(self) -> List[A.Stmt]:
        span = self.next().span  # update
        table = self._table_name()
        self.skip_newlines()
        self.expect_kw("set", what="SET")
        keys: List[A.Expr] = []
        values: List[A.Expr] = []
        while True:
            col = self.expect(TokenKind.IDENT, what="column").value
            if self.accept_value("."):
                col = self.expect(TokenKind.IDENT, what="column").value
            self.expect_value("=", what="assignment")
            keys.append(A.Str([col], span=span))
            values.append(self.parse_expr())
            if self.accept_value(","):
                continue
            break
        cond: Optional[A.Expr] = None
        self.skip_newlines()
        if self.eat_kw("where"):
            cond = self.parse_expr()
        self.end_of_statement()
        args: List[A.Expr] = [A.Name(table, span=span),
                              A.DictLit(keys=keys, values=values, span=span)]
        if cond is not None:
            args.append(cond)
        self.note("update", "W7512", "UPDATE approximated as an "
                  "`update(table, values, where)` call", span)
        return [A.ExprStmt(A.Call(A.Name("update", span=span), args,
                                  span=span), span=span)]

    # ----------------------------------------------------------- DELETE
    def parse_delete(self) -> List[A.Stmt]:
        span = self.next().span  # delete
        self.expect_kw("from", what="FROM")
        table = self._table_name()
        cond: Optional[A.Expr] = None
        self.skip_newlines()
        if self.eat_kw("where"):
            cond = self.parse_expr()
        self.end_of_statement()
        args: List[A.Expr] = [A.Name(table, span=span)]
        if cond is not None:
            args.append(cond)
        self.note("delete", "W7513", "DELETE approximated as a "
                  "`delete(table, where)` call", span)
        return [A.ExprStmt(A.Call(A.Name("delete", span=span), args,
                                  span=span), span=span)]

    # ------------------------------------------------------- CREATE/DROP
    def parse_create(self) -> List[A.Stmt]:
        span = self.next().span  # create
        if self.eat_kw("or"):
            self.eat_kw("replace")
        if self.kw("unique"):
            self.next()
        if self.kw("index"):
            self.next()
            self._table_name()
            self.eat_kw("on")
            self._table_name()
            if self.accept_value("("):
                while True:
                    self.parse_expr()
                    if self.accept_value(","):
                        continue
                    break
                self.expect_value(")", what="index columns")
            self.end_of_statement()
            self.note("index", "W7514", "CREATE INDEX has no generic "
                      "target representation; dropped", span)
            return []
        self.eat_kw("materialized")
        if self.eat_kw("view"):
            name = self._table_name()
            cols: List[str] = []
            if self.accept_value("("):
                while True:
                    cols.append(self.expect(TokenKind.IDENT,
                                            what="column").value)
                    if self.accept_value(","):
                        continue
                    break
                self.expect_value(")", what="view columns")
            self.expect_kw("as", what="AS")
            self.parse_select()
            self.end_of_statement()
            self.d.unsupported("U9202", "CREATE VIEW lowered to a "
                               "create_view(...) call", span,
                               construct="view")
            return [A.ExprStmt(A.Call(A.Name("create_view", span=span),
                                      [A.Name(name, span=span)],
                                      span=span), span=span)]
        self.expect_kw("table", what="TABLE")
        self.eat_kw("if")
        if self.kw("not"):
            self.next()
            self.eat_kw("exists")
        name = self.expect(TokenKind.IDENT, what="table name").value
        fields: List[A.Stmt] = []
        self.skip_newlines()
        self.expect_value("(", what="column definitions")
        while not self.check(TokenKind.PUNCT, ")") and not self.at_eof:
            if self.check(TokenKind.COMMENT) or self.check(TokenKind.NEWLINE):
                self.next()
                continue
            if self.kw("primary", "unique", "constraint", "check",
                       "foreign", "key"):
                # table constraint — skip to next comma
                depth = 0
                while not self.at_eof:
                    t = self.current
                    if t.kind is TokenKind.PUNCT and t.value == "(":
                        depth += 1
                    elif t.kind is TokenKind.PUNCT and t.value == ")":
                        if depth == 0:
                            break
                        depth -= 1
                    elif depth == 0 and t.kind is TokenKind.PUNCT and \
                            t.value == ",":
                        break
                    self.next()
                self.accept_value(",")
                continue
            col = self.expect(TokenKind.IDENT, what="column name").value
            type_parts: List[str] = []
            while self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD) \
                    and not self.kw("primary", "not", "null", "default",
                                    "unique", "check", "references",
                                    "constraint", "generated", "collate"):
                type_parts.append(self.next().value)
                if self.check(TokenKind.PUNCT, "(") and type_parts:
                    # type args: VARCHAR(255) / DECIMAL(10, 2)
                    self.next()
                    while not self.check(TokenKind.PUNCT, ")") and \
                            not self.at_eof:
                        self.next()
                    self.accept_value(")")
                    break
                if self.check(TokenKind.OP, "[") or \
                        self.check(TokenKind.PUNCT, "["):
                    self.next()
                    self.accept_value("]")
                    type_parts.append("[]")
                    break
                if self.current.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
                    continue
                break
            ann = A.Name(" ".join(type_parts) if type_parts else "TEXT",
                         span=span)
            while True:
                if self.kw("primary", "not", "null", "default", "unique",
                           "check", "references", "constraint", "collate",
                           "generated"):
                    kw = self.next().value.lower()
                    if kw == "primary":
                        self.eat_kw("key")
                    elif kw == "not":
                        self.eat_kw("null")
                    elif kw == "references":
                        self._table_name()
                        if self.eat_kw("on"):
                            self.eat_kw("delete", "update")
                            self.eat_kw("cascade", "restrict",
                                        "set", "no")
                            self.eat_kw("null", "default")
                    elif kw == "default":
                        self.parse_expr()
                    elif kw == "check":
                        if self.accept_value("("):
                            depth = 1
                            while not self.at_eof and depth:
                                t = self.next()
                                if t.kind is TokenKind.PUNCT and \
                                        t.value == "(":
                                    depth += 1
                                elif t.kind is TokenKind.PUNCT and \
                                        t.value == ")":
                                    depth -= 1
                    elif kw == "collate":
                        if self.current.kind is TokenKind.IDENT:
                            self.next()
                    elif kw == "generated":
                        self.eat_kw("always", "by")
                        self.eat_kw("identity", "default")
                        if self.accept_value("("):
                            depth = 1
                            while not self.at_eof and depth:
                                t = self.next()
                                if t.kind is TokenKind.PUNCT and \
                                        t.value == "(":
                                    depth += 1
                                elif t.kind is TokenKind.PUNCT and \
                                        t.value == ")":
                                    depth -= 1
                    continue
                break
            fields.append(A.VarDecl(A.Name(col, span=span), None,
                                    kind="field", annotation=ann,
                                    span=span))
            if self.accept_value(","):
                self.skip_newlines()
                continue
            break
        self.skip_newlines()
        self.expect_value(")", what="column definitions")
        self.end_of_statement()
        return [A.ClassDef(name=name, body=fields, kind="class", span=span)]

    def parse_drop(self) -> List[A.Stmt]:
        span = self.next().span  # drop
        what = "table"
        if self.kw("table", "view", "index", "schema"):
            what = self.next().value.lower()
        self.eat_kw("if")
        if self.kw("exists"):
            self.next()
        name = self._table_name()
        self.eat_kw("cascade", "restrict")
        self.end_of_statement()
        self.note("drop", "W7515", f"DROP {what} lowered to a "
                  f"drop_{what}(...) call", span)
        return [A.ExprStmt(A.Call(A.Name(f"drop_{what}", span=span),
                                  [A.Name(name, span=span)], span=span),
                           span=span)]

    def parse_alter(self) -> List[A.Stmt]:
        span = self.next().span  # alter
        self.expect_kw("table", what="TABLE")
        name = self._table_name()
        action = "alter"
        if self.kw("add", "drop", "rename", "alter", "modify"):
            action = self.next().value.lower()
            if action == "rename":
                self.eat_kw("to")
        self.skip_statement()
        self.d.unsupported("U9203", "ALTER TABLE has no generic target "
                           "representation; emitted as a comment-level "
                           "call", span, construct="alter")
        return [A.ExprStmt(A.Call(A.Name("alter_table", span=span),
                                  [A.Name(name, span=span),
                                   A.Const(action, "str", span=span)],
                                  span=span), span=span)]

    # ------------------------------------------------------- expressions
    def parse_expr(self) -> A.Expr:
        self.skip_newlines()
        return self.parse_or()

    def parse_or(self) -> A.Expr:
        left = self.parse_and()
        while self.kw("or"):
            span = self.next().span
            right = self.parse_and()
            left = A.BinOp("or", left, right, span=span)
        return left

    def parse_and(self) -> A.Expr:
        left = self.parse_not()
        while self.kw("and"):
            span = self.next().span
            right = self.parse_not()
            left = A.BinOp("and", left, right, span=span)
        return left

    def parse_not(self) -> A.Expr:
        if self.kw("not"):
            span = self.next().span
            return A.UnaryOp("not", self.parse_not(), span=span)
        return self.parse_comparison()

    def parse_comparison(self) -> A.Expr:
        left = self.parse_concat()
        ops: List[str] = []
        comps: List[A.Expr] = []
        while True:
            self.skip_newlines()
            if self.kw("is"):
                span = self.next().span
                negated = False
                if self.kw("not"):
                    self.next()
                    negated = True
                if self.kw("null"):
                    self.next()
                    ops.append("!=" if negated else "==")
                    comps.append(A.Const(None, "none", span=span))
                    continue
                if self.kw("true", "false"):
                    v = self.next().value.lower() == "true"
                    ops.append("!=" if negated else "==")
                    comps.append(A.Const(v, "bool", span=span))
                    continue
                self.fail("expected NULL, TRUE or FALSE after IS",
                          code="E9202")
            if self.kw("between"):
                span = self.next().span
                low = self.parse_concat()
                self.expect_kw("and", what="BETWEEN ... AND")
                high = self.parse_concat()
                ops.extend([">=", "<="])
                comps.extend([low, high])
                continue
            if self.kw("in", "not"):
                not_seen = False
                if self.kw("not"):
                    self.next()
                    if not self.kw("in"):
                        # NOT was part of something else — unusual; bail
                        break
                    not_seen = True
                span = self.next().span  # in
                if self.check(TokenKind.PUNCT, "("):
                    # subquery or value list
                    save = self.i
                    self.next()
                    if self.kw("select"):
                        self._skip_balanced_from(save)
                        items: List[A.Expr] = []
                        self.note("subq", "W7516", "subquery inside IN "
                                  "reduced to an empty list", span)
                    else:
                        items = []
                        if not self.check(TokenKind.PUNCT, ")"):
                            while True:
                                items.append(self.parse_expr())
                                if self.accept_value(","):
                                    continue
                                break
                        self.expect_value(")", what="IN list")
                else:
                    items = []
                arr = A.ArrayLit(elts=items, span=span)
                if not_seen:
                    ops.append("not in")
                    comps.append(arr)
                else:
                    ops.append("in")
                    comps.append(arr)
                continue
            if self.kw("like", "not"):
                not_seen = False
                if self.kw("not"):
                    self.next()
                    if not self.kw("like"):
                        break
                    not_seen = True
                span = self.next().span  # like
                pattern = self.parse_concat()
                self._like_to_contains(left, pattern, not_seen, span)
                # consume any chained continuation
                left = self._last_like
                ops = []
                comps = []
                continue
            t = self.current
            if t.kind is TokenKind.OP and t.value in _CMP:
                self.next()
                op = "==" if t.value == "=" else (
                    "!=" if t.value in ("<>", "!=") else t.value)
                right = self.parse_concat()
                ops.append(op)
                comps.append(right)
                continue
            break
        if not ops:
            return left
        return A.Compare(left=left, ops=ops, comparators=comps,
                         span=getattr(left, "span", None))

    _last_like: Optional[A.Expr] = None

    def _like_to_contains(self, left, pattern, negated, span) -> None:
        # LIKE '%x%' -> left.includes('x') / not ...
        text = None
        if isinstance(pattern, A.Str) and pattern.is_plain:
            text = pattern.plain_value
        if text is not None and "%" not in text.replace("%", "", 0):
            pass
        if text is not None:
            core = text.strip("%")
            if text.startswith("%") and text.endswith("%") and len(text) > 1:
                call = A.Call(A.Attribute(left, "includes", span=span),
                              [A.Str([core], span=span)], span=span)
            elif text.endswith("%"):
                call = A.Call(A.Attribute(left, "startswith", span=span),
                              [A.Str([core], span=span)], span=span)
            elif text.startswith("%"):
                call = A.Call(A.Attribute(left, "endswith", span=span),
                              [A.Str([core], span=span)], span=span)
            else:
                call = A.Call(A.Attribute(left, "includes", span=span),
                              [A.Str([text], span=span)], span=span)
            if "%" in text and text.count("%") and (
                    not (text.startswith("%") and text.endswith("%"))
                    and "%" in core):
                self.note("likepat", "W7517", "LIKE pattern with interior "
                          "wildcards approximated as substring match", span)
            if negated:
                call = A.UnaryOp("not", call, span=span)
            self._last_like = call
            return
        self.note("like", "W7518", "LIKE with a dynamic pattern emitted as "
                  "a generic includes(...) call", span)
        call = A.Call(A.Attribute(left, "includes", span=span),
                      [pattern], span=span)
        if negated:
            call = A.UnaryOp("not", call, span=span)
        self._last_like = call

    def _skip_balanced_from(self, open_index: int) -> None:
        depth = 0
        while not self.at_eof:
            t = self.current
            if t.kind is TokenKind.PUNCT and t.value == "(":
                depth += 1
            elif t.kind is TokenKind.PUNCT and t.value == ")":
                depth -= 1
                if depth == 0:
                    self.next()
                    return
            self.next()

    def parse_concat(self) -> A.Expr:
        left = self.parse_additive()
        while True:
            self.skip_newlines()
            if not self.check(TokenKind.OP, "||"):
                break
            span = self.next().span
            right = self.parse_additive()
            left = A.BinOp("concat", left, right, span=span)
        return left

    def parse_additive(self) -> A.Expr:
        left = self.parse_multiplicative()
        while True:
            self.skip_newlines()
            if not (self.current.kind is TokenKind.OP
                    and self.current.value in ("+", "-")):
                break
            t = self.next()
            right = self.parse_multiplicative()
            left = A.BinOp(t.value, left, right, span=t.span)
        return left

    def parse_multiplicative(self) -> A.Expr:
        left = self.parse_power()
        while True:
            self.skip_newlines()
            if not (self.current.kind is TokenKind.OP
                    and self.current.value in ("*", "/", "%")):
                break
            t = self.next()
            right = self.parse_power()
            left = A.BinOp(t.value, left, right, span=t.span)
        return left

    def parse_power(self) -> A.Expr:
        left = self.parse_unary()
        if self.check(TokenKind.OP, "^"):
            span = self.next().span
            right = self.parse_power()
            return A.BinOp("**", left, right, span=span)
        return left

    def parse_unary(self) -> A.Expr:
        if self.check_any("-", "+") and self.current.kind is TokenKind.OP:
            t = self.next()
            operand = self.parse_unary()
            return A.UnaryOp("neg" if t.value == "-" else "pos", operand,
                             span=t.span)
        if self.kw("not"):
            span = self.next().span
            return A.UnaryOp("not", self.parse_unary(), span=span)
        return self.parse_primary()

    def parse_primary(self) -> A.Expr:
        t = self.current
        if t.kind is TokenKind.NUMBER:
            self.next()
            value = float(t.value) if ("." in t.value or "e" in t.value
                                       or "E" in t.value) else int(t.value)
            return A.Const(value, "num", span=t.span)
        if t.kind is TokenKind.STRING:
            self.next()
            return A.Str([t.value], span=t.span)
        if t.kind is TokenKind.KEYWORD and t.value.lower() in (
                "null", "true", "false", "unknown"):
            self.next()
            v = t.value.lower()
            if v == "null" or v == "unknown":
                return A.Const(None, "none", span=t.span)
            return A.Const(v == "true", "bool", span=t.span)
        if self.kw("case"):
            return self.parse_case()
        if self.kw("exists", "any", "all"):
            fn = self.next().value.lower()
            if self.check(TokenKind.PUNCT, "("):
                save = self.i
                self.next()
                if self.kw("select"):
                    self._skip_balanced_from(save)
                else:
                    # regular function call
                    args: List[A.Expr] = []
                    if not self.check(TokenKind.PUNCT, ")"):
                        while True:
                            args.append(self.parse_expr())
                            if self.accept_value(","):
                                continue
                            break
                    self.expect_value(")", what="arguments")
                    return A.Call(A.Name(fn, span=t.span), args, span=t.span)
            self.note("exists", "W7519", f"{fn.upper()} reduced to a "
                      f"generic {fn}(...) call", t.span)
            return A.Call(A.Name(fn, span=t.span), [], span=t.span)
        if t.kind is TokenKind.PUNCT and t.value == "(":
            self.next()
            # possible subquery
            if self.kw("select"):
                save = self.i - 1
                self._skip_balanced_from(save)
                self.note("subq", "W7516", "scalar subquery reduced to "
                          "NULL", t.span)
                return A.Const(None, "none", span=t.span)
            expr = self.parse_expr()
            self.expect_value(")", what=")")
            return expr
        if t.kind is TokenKind.PUNCT and t.value == "*":
            self.next()
            return A.Name("*", span=t.span)
        if t.kind in (TokenKind.IDENT, TokenKind.KEYWORD):
            # function call or identifier chain
            if self.peek(1).kind is TokenKind.PUNCT and \
                    self.peek(1).value == "(" and t.kind is TokenKind.IDENT:
                name = self.next().value
                self.next()  # (
                args = []
                if self.check(TokenKind.OP, "*"):
                    self.next()  # COUNT(*)
                elif not self.check(TokenKind.PUNCT, ")"):
                    while True:
                        args.append(self.parse_expr())
                        if self.accept_value(","):
                            continue
                        break
                self.expect_value(")", what="arguments")
                low = name.lower()
                if low in ("count", "avg", "coalesce", "nullif",
                           "lower", "upper", "length", "trim", "now",
                           "date", "abs") and low not in (
                        "abs",):
                    if low in ("count", "avg") and not args:
                        self.note("agg", "W7520",
                                  f"{low.upper()} emitted as a generic "
                                  f"{low}(...) call", t.span)
                return A.Call(A.Name(low, span=t.span), args, span=t.span)
            # identifier / dotted path
            node: A.Expr = A.Name(self.next().value, span=t.span)
            while self.check(TokenKind.PUNCT, "."):
                self.next()
                if self.check(TokenKind.OP, "*"):
                    star = self.next()
                    node = A.Attribute(node, "*", span=star.span)
                    break
                part = self.expect(TokenKind.IDENT, what="name")
                node = A.Attribute(node, part.value, span=part.span)
            return node
        self.fail(f"unexpected {self._describe(t)} in expression",
                  code="E9203")

    def parse_case(self) -> A.Expr:
        span = self.next().span  # case
        subject: Optional[A.Expr] = None
        if not self.kw("when"):
            subject = self.parse_expr()
        result: Optional[A.Expr] = None
        else_result: A.Expr = A.Const(None, "none", span=span)
        whens: List = []
        while self.kw("when"):
            wspan = self.next().span
            cond = self.parse_expr()
            self.expect_kw("then", what="THEN")
            val = self.parse_expr()
            whens.append((cond, val, wspan))
        if self.eat_kw("else"):
            else_result = self.parse_expr()
        self.expect_kw("end", what="END")
        # build nested IfExpr from the end
        result = else_result
        for cond, val, wspan in reversed(whens):
            if subject is not None:
                cond = A.Compare(left=subject, ops=["=="],
                                 comparators=[cond], span=wspan)
            result = A.IfExpr(test=cond, body=val, orelse=result, span=wspan)
        return result

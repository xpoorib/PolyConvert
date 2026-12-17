"""Generic AST — the parse-tree layer shared by every language front-end.

Parsers of each supported language produce these nodes.  The AST stays close
to source syntax (e.g. Python chained comparisons, PHP ``echo``, JS template
literals).  Lowering (:mod:`polyconvert.core.ir`) normalises the AST into the
language-neutral IR.  Nodes are plain dataclasses so any stage can inspect or
rewrite them structurally.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass, replace
from typing import Any, Iterator, List, Optional, Tuple

from polyconvert.core.diagnostics import Span

# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------


@dataclass
class Node:
    span: Optional[Span] = field(default=None, kw_only=True)
    comment: Optional[str] = field(default=None, kw_only=True)

    def children(self) -> Iterator["Node"]:
        for f in fields(self):
            if f.name == "span":
                continue
            v = getattr(self, f.name)
            yield from _walk_value(v)

    def walk(self) -> Iterator["Node"]:
        """Pre-order traversal including self."""
        yield self
        for c in self.children():
            yield from c.walk()


def _walk_value(v: Any) -> Iterator[Node]:
    if isinstance(v, Node):
        yield v
    elif isinstance(v, (list, tuple)):
        for item in v:
            yield from _walk_value(item)
    elif isinstance(v, dict):
        for item in v.values():
            yield from _walk_value(item)


def transform(node: Node, fn) -> Node:
    """Bottom-up structural rewrite: ``fn`` maps each node to a (possibly new) node."""
    kids = {}
    changed = False
    for f in fields(node):
        if f.name == "span":
            continue
        v = getattr(node, f.name)
        if isinstance(v, Node):
            nv = transform(v, fn)
        elif isinstance(v, list):
            nv = [transform(i, fn) if isinstance(i, Node) else i for i in v]
        elif isinstance(v, tuple):
            nv = tuple(transform(i, fn) if isinstance(i, Node) else i for i in v)
        else:
            nv = v
        kids[f.name] = nv
        if nv is not v:
            changed = True
    new = replace(node, **kids) if changed else node
    return fn(new)


# ---------------------------------------------------------------------------
# Expressions
# ---------------------------------------------------------------------------


@dataclass
class Expr(Node):
    pass


@dataclass
class Name(Expr):
    id: str


@dataclass
class Const(Expr):
    """Literal constant.  kind: num | str | bool | none | undefined"""
    value: Any
    kind: str = "num"


@dataclass
class Str(Expr):
    """Interpolated string: parts alternate literal ``str`` and sub-:class:`Expr`.

    ``specs`` maps the index of an expression part to its format suffix
    (``!r:>10``) so Python f-strings survive a round trip.
    """
    parts: List[Any] = field(default_factory=list)  # str | Expr
    specs: dict = field(default_factory=dict)

    @property
    def is_plain(self) -> bool:
        return all(isinstance(p, str) for p in self.parts)

    @property
    def plain_value(self) -> str:
        return "".join(p for p in self.parts if isinstance(p, str))


@dataclass
class BinOp(Expr):
    op: str          # canonical: + - * / // % ** == != < <= > >= and or in | & ^ << >>
    left: Expr
    right: Expr


@dataclass
class UnaryOp(Expr):
    op: str          # canonical: neg pos not bitnot
    operand: Expr


@dataclass
class Compare(Expr):
    """Chained comparison (Python-style); lowered to boolean conjunctions."""
    left: Expr
    ops: List[str]
    comparators: List[Expr]


@dataclass
class IfExpr(Expr):
    test: Expr
    body: Expr
    orelse: Expr


@dataclass
class Call(Expr):
    func: Expr
    args: List[Expr] = field(default_factory=list)
    keywords: List[Tuple[Optional[str], Expr]] = field(default_factory=list)  # (name|None, expr)


@dataclass
class Attribute(Expr):
    value: Expr
    attr: str


@dataclass
class Index(Expr):
    value: Expr
    index: Expr


@dataclass
class SliceExpr(Expr):
    lower: Optional[Expr] = None
    upper: Optional[Expr] = None
    step: Optional[Expr] = None


@dataclass
class ArrayLit(Expr):
    elts: List[Expr] = field(default_factory=list)


@dataclass
class DictLit(Expr):
    keys: List[Expr] = field(default_factory=list)
    values: List[Expr] = field(default_factory=list)


@dataclass
class TupleExpr(Expr):
    elts: List[Expr] = field(default_factory=list)


@dataclass
class SetLit(Expr):
    elts: List[Expr] = field(default_factory=list)


@dataclass
class Param(Node):
    name: str
    annotation: Optional[Expr] = None
    default: Optional[Expr] = None
    kind: str = "pos"          # pos | kwonly | var | kwvar | spread
    spread: bool = False


@dataclass
class FuncExpr(Expr):
    """Function/arrow expression."""
    params: List[Param] = field(default_factory=list)
    body: List[Node] = field(default_factory=list)   # statements (arrow bodies are wrapped in Return)
    name: Optional[str] = None
    is_async: bool = False
    returns: Optional[Expr] = None


@dataclass
class Lambda(Expr):
    params: List[Param] = field(default_factory=list)
    body: Expr = None  # type: ignore[assignment]


@dataclass
class AssignExpr(Expr):
    """Assignment used as an expression (JS ``a = b`` in a condition)."""
    target: Expr
    value: Expr
    op: Optional[str] = None


@dataclass
class Spread(Expr):
    """``*args`` / ``...rest`` wrapper."""
    value: Expr


@dataclass
class AwaitExpr(Expr):
    value: Expr


@dataclass
class YieldExpr(Expr):
    value: Optional[Expr] = None
    from_iter: bool = False


@dataclass
class RegexLit(Expr):
    pattern: str
    flags: str = ""


@dataclass
class Comprehension(Expr):
    """List/set/dict comprehension or generator expression."""
    kind: str = "list"              # list | set | dict | gen
    elt: Optional[Expr] = None      # element (or value for dict)
    key: Optional[Expr] = None      # dict-comp key
    target: Optional[Expr] = None   # loop target
    iter: Optional[Expr] = None
    ifs: List[Expr] = field(default_factory=list)
    is_async: bool = False


@dataclass
class UnsupportedExpr(Expr):
    """A construct the front-end understands but cannot represent in the IR."""
    construct: str
    detail: str = ""
    original: str = ""


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------


@dataclass
class Stmt(Node):
    pass


@dataclass
class ExprStmt(Stmt):
    expr: Expr


@dataclass
class Assign(Stmt):
    targets: List[Expr]
    value: Expr
    op: Optional[str] = None      # augmented assignment operator, e.g. "+="


@dataclass
class AnnAssign(Stmt):
    target: Expr
    annotation: Expr
    value: Optional[Expr] = None


@dataclass
class VarDecl(Stmt):
    """Variable declaration (let/const/var/static/typed declarations)."""
    target: Expr                  # usually Name; may be TupleExpr for destructuring
    value: Optional[Expr] = None
    kind: str = "let"             # var | let | const | static | local | field | param
    annotation: Optional[Expr] = None
    exported: str = ""            # "" | named | default
    modifiers: List[str] = field(default_factory=list)  # java/c# style modifiers


@dataclass
class FuncDef(Stmt):
    name: str
    params: List[Param] = field(default_factory=list)
    body: List[Stmt] = field(default_factory=list)
    returns: Optional[Expr] = None
    decorators: List[Expr] = field(default_factory=list)
    is_async: bool = False
    is_static: bool = False
    visibility: Optional[str] = None   # public/private/protected (Java/C#/PHP)
    is_generator: bool = False
    property_kind: str = ""            # get | set | ""
    exported: str = ""                 # "" | named | default


@dataclass
class ClassDef(Stmt):
    name: str
    bases: List[Expr] = field(default_factory=list)
    body: List[Stmt] = field(default_factory=list)
    decorators: List[Expr] = field(default_factory=list)
    interfaces: List[Expr] = field(default_factory=list)
    is_abstract: bool = False
    visibility: Optional[str] = None
    exported: str = ""                 # "" | named | default
    kind: str = "class"                # class | interface | enum | record


@dataclass
class Return(Stmt):
    value: Optional[Expr] = None


@dataclass
class If(Stmt):
    test: Expr
    body: List[Stmt] = field(default_factory=list)
    orelse: List[Stmt] = field(default_factory=list)


@dataclass
class While(Stmt):
    test: Expr
    body: List[Stmt] = field(default_factory=list)
    orelse: List[Stmt] = field(default_factory=list)


@dataclass
class For(Stmt):
    """Iterative loop: ``for target in iter`` (Python), for-of/foreach elsewhere."""
    target: Expr
    iter: Expr
    body: List[Stmt] = field(default_factory=list)
    key_target: Optional[Expr] = None   # PHP ``foreach ($a as $k => $v)``
    orelse: List[Stmt] = field(default_factory=list)


@dataclass
class ForC(Stmt):
    """C-style loop: ``for (init; test; update)``."""
    init: Optional[Stmt] = None
    test: Optional[Expr] = None
    update: Optional[Expr] = None
    body: List[Stmt] = field(default_factory=list)


@dataclass
class Break(Stmt):
    pass


@dataclass
class Continue(Stmt):
    pass


@dataclass
class ExceptHandler(Node):
    type: Optional[Expr] = None
    name: Optional[str] = None
    body: List[Stmt] = field(default_factory=list)


@dataclass
class Try(Stmt):
    body: List[Stmt] = field(default_factory=list)
    handlers: List[ExceptHandler] = field(default_factory=list)
    orelse: List[Stmt] = field(default_factory=list)      # Python only
    finalbody: List[Stmt] = field(default_factory=list)


@dataclass
class Raise(Stmt):
    exc: Optional[Expr] = None
    cause: Optional[Expr] = None


@dataclass
class Import(Stmt):
    """module=None => plain ``import a, b``; names entries are (orig, alias)."""
    module: Optional[str] = None
    names: List[Tuple[str, Optional[str]]] = field(default_factory=list)
    level: int = 0
    raw: str = ""


@dataclass
class Global(Stmt):
    names: List[str] = field(default_factory=list)


@dataclass
class Delete(Stmt):
    targets: List[Expr] = field(default_factory=list)


@dataclass
class Pass(Stmt):
    pass


@dataclass
class Assert(Stmt):
    test: Expr
    msg: Optional[Expr] = None


@dataclass
class StrStmt(Stmt):
    """Markup-level text node (HTML body text)."""
    text: str
    raw: bool = False   # True: markup documents emitted verbatim by generators


@dataclass
class NewExpr(Expr):
    """``new Ctor(args)``."""
    cls: Expr = None              # type: ignore[assignment]
    args: List[Expr] = field(default_factory=list)


@dataclass
class DoWhile(Stmt):
    body: List[Stmt] = field(default_factory=list)
    test: Expr = None             # type: ignore[assignment]


@dataclass
class SwitchCase(Node):
    test: Optional[Expr] = None   # None = default clause
    body: List[Stmt] = field(default_factory=list)


@dataclass
class Switch(Stmt):
    subject: Expr = None          # type: ignore[assignment]
    cases: List[SwitchCase] = field(default_factory=list)


@dataclass
class UnsupportedStmt(Stmt):
    """A statement the front-end understands but cannot represent in the IR."""
    construct: str
    detail: str = ""
    original: str = ""


# ---------------------------------------------------------------------------
# Module
# ---------------------------------------------------------------------------


@dataclass
class Module(Node):
    body: List[Any] = field(default_factory=list)   # Stmt | comment entries
    file: Optional[str] = None
    source_lang: str = ""
    comments: List[str] = field(default_factory=list)  # trailing/leftover comments

    def walk(self) -> Iterator[Node]:
        yield self
        for item in self.body:
            if isinstance(item, Node):
                yield from item.walk()

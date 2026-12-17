"""PolyIR — the structured, language-neutral intermediate representation.

Design goals:

* **Structured**, not three-address: the target of conversion is readable
  source code in imperative/OO languages, so control structure is preserved.
* **Normalised**: source-level quirks are gone by the time IR is built
  (chained comparisons become conjunctions, ``echo`` becomes ``print``,
  string interpolations share one representation, ``this``/``self`` are one
  symbol, recognised builtins become :class:`IRStdCall`).
* **Lossless-or-explicit**: anything that cannot be represented becomes
  :class:`IRUnsupported` / :class:`IRUnsupportedExpr`, which generators turn
  into visible placeholder comments and the report lists — code is never
  silently dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from typing import Any, Iterator, List, Optional, Tuple

from polyconvert.core.diagnostics import Span


@dataclass
class IRNode:
    span: Optional[Span] = field(default=None, kw_only=True)
    comment: Optional[str] = field(default=None, kw_only=True)

    def children(self) -> Iterator["IRNode"]:
        for f in fields(self):
            if f.name in ("span", "comment"):
                continue
            yield from _walk(getattr(self, f.name))

    def walk(self) -> Iterator["IRNode"]:
        yield self
        for c in self.children():
            yield from c.walk()


def _walk(v: Any) -> Iterator[IRNode]:
    if isinstance(v, IRNode):
        yield v
    elif isinstance(v, (list, tuple)):
        for i in v:
            yield from _walk(i)
    elif isinstance(v, dict):
        for i in v.values():
            yield from _walk(i)


def ir_transform(node: IRNode, fn) -> IRNode:
    """Bottom-up rewrite of an IR tree."""
    kids = {}
    changed = False
    for f in fields(node):
        if f.name in ("span", "comment"):
            continue
        v = getattr(node, f.name)
        if isinstance(v, IRNode):
            nv = ir_transform(v, fn)
        elif isinstance(v, list):
            nv = [ir_transform(i, fn) if isinstance(i, IRNode) else i for i in v]
        elif isinstance(v, tuple):
            nv = tuple(ir_transform(i, fn) if isinstance(i, IRNode) else i for i in v)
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
class IRExpr(IRNode):
    pass


@dataclass
class IRName(IRExpr):
    id: str
    kind: str = "unknown"     # local | param | global | builtin | attr | this | unknown


@dataclass
class IRConst(IRExpr):
    value: Any
    kind: str = "num"         # num | str | bool | null | undefined


@dataclass
class IRStr(IRExpr):
    """Interpolated string; parts are ``str`` or :class:`IRExpr`.

    ``specs`` maps expression-part indices to format suffixes (``!r:>10``).
    """
    parts: List[Any] = field(default_factory=list)
    specs: dict = field(default_factory=dict)

    @property
    def is_plain(self) -> bool:
        return all(isinstance(p, str) for p in self.parts)

    @property
    def plain_value(self) -> str:
        return "".join(p for p in self.parts if isinstance(p, str))


@dataclass
class IRBinOp(IRExpr):
    op: str                  # + - * / // % ** == != < <= > >= and or in | & ^ << >>
    left: IRExpr
    right: IRExpr


@dataclass
class IRUnaryOp(IRExpr):
    op: str                  # neg pos not bitnot
    operand: IRExpr


@dataclass
class IRIfExp(IRExpr):
    test: IRExpr
    body: IRExpr
    orelse: IRExpr


@dataclass
class IRCall(IRExpr):
    func: IRExpr
    args: List[IRExpr] = field(default_factory=list)
    keywords: List[Tuple[Optional[str], IRExpr]] = field(default_factory=list)


@dataclass
class IRStdCall(IRExpr):
    """A recognised builtin/std function in *canonical* form.

    ``name`` is a canonical builtin id (``print``, ``len``, ``str.upper``,
    ``math.sqrt``, ...).  Generators map it through the target adapter's
    stdlib table; an unmapped canonical call becomes a diagnostic + visible
    placeholder, never a silent drop.
    """
    name: str
    args: List[IRExpr] = field(default_factory=list)


@dataclass
class IRAttr(IRExpr):
    value: IRExpr
    attr: str


@dataclass
class IRIndex(IRExpr):
    value: IRExpr
    index: IRExpr


@dataclass
class IRSlice(IRExpr):
    value: IRExpr
    lower: Optional[IRExpr] = None
    upper: Optional[IRExpr] = None
    step: Optional[IRExpr] = None


@dataclass
class IRArray(IRExpr):
    elts: List[IRExpr] = field(default_factory=list)


@dataclass
class IRDict(IRExpr):
    keys: List[IRExpr] = field(default_factory=list)
    values: List[IRExpr] = field(default_factory=list)


@dataclass
class IRTuple(IRExpr):
    elts: List[IRExpr] = field(default_factory=list)


@dataclass
class IRSet(IRExpr):
    elts: List[IRExpr] = field(default_factory=list)


@dataclass
class IRParam(IRNode):
    name: str
    annotation: Optional[IRExpr] = None
    default: Optional[IRExpr] = None
    kind: str = "pos"
    spread: bool = False


@dataclass
class IRFuncExpr(IRExpr):
    params: List[IRParam] = field(default_factory=list)
    body: List["IRStmt"] = field(default_factory=list)
    name: Optional[str] = None
    is_async: bool = False
    returns: Optional[IRExpr] = None


@dataclass
class IRLambda(IRExpr):
    params: List[IRParam] = field(default_factory=list)
    body: IRExpr = None  # type: ignore[assignment]


@dataclass
class IRAssignExpr(IRExpr):
    target: IRExpr
    value: IRExpr
    op: Optional[str] = None


@dataclass
class IRSpread(IRExpr):
    value: IRExpr


@dataclass
class IRAwait(IRExpr):
    value: IRExpr


@dataclass
class IRYield(IRExpr):
    value: Optional[IRExpr] = None
    from_iter: bool = False


@dataclass
class IRRegex(IRExpr):
    pattern: str
    flags: str = ""


@dataclass
class IRComprehension(IRExpr):
    """Comprehension / generator expression (canonical form)."""
    kind: str = "list"                # list | set | dict | gen
    elt: Optional[IRExpr] = None
    key: Optional[IRExpr] = None
    target: Optional[IRExpr] = None
    iter: Optional[IRExpr] = None
    ifs: List[IRExpr] = field(default_factory=list)
    is_async: bool = False


@dataclass
class IRThis(IRExpr):
    """``this`` / ``self`` — one symbol in IR; generators emit the right one."""
    pass


@dataclass
class IRNew(IRExpr):
    """``new Ctor(args)`` — generators drop or emit 'new' per target."""
    cls: IRExpr = None              # type: ignore[assignment]
    args: List[IRExpr] = field(default_factory=list)


@dataclass
class IRUnsupportedExpr(IRExpr):
    construct: str
    detail: str = ""
    original: str = ""


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------


@dataclass
class IRStmt(IRNode):
    pass


@dataclass
class IRExprStmt(IRStmt):
    expr: IRExpr


@dataclass
class IRAssign(IRStmt):
    target: IRExpr
    value: IRExpr
    op: Optional[str] = None


@dataclass
class IRVar(IRStmt):
    target: IRExpr                   # IRName, or IRTuple/IRArray/IRDict pattern
    value: Optional[IRExpr] = None
    kind: str = "let"                # var | let | const | static | field | local
    annotation: Optional[IRExpr] = None
    exported: str = ""               # "" | named | default
    modifiers: List[str] = field(default_factory=list)  # java/c# style

    @property
    def name(self) -> str:
        if isinstance(self.target, IRName):
            return self.target.id
        return "<pattern>"


@dataclass
class IRFuncDef(IRStmt):
    name: str
    params: List[IRParam] = field(default_factory=list)
    body: List[IRStmt] = field(default_factory=list)
    returns: Optional[IRExpr] = None
    decorators: List[IRExpr] = field(default_factory=list)
    is_async: bool = False
    is_static: bool = False
    visibility: Optional[str] = None
    is_generator: bool = False
    property_kind: str = ""
    exported: str = ""


@dataclass
class IRClassDef(IRStmt):
    name: str
    bases: List[IRExpr] = field(default_factory=list)
    interfaces: List[IRExpr] = field(default_factory=list)
    body: List[IRStmt] = field(default_factory=list)
    decorators: List[IRExpr] = field(default_factory=list)
    is_abstract: bool = False
    visibility: Optional[str] = None
    exported: str = ""
    kind: str = "class"                # class | interface | enum | record


@dataclass
class IRReturn(IRStmt):
    value: Optional[IRExpr] = None


@dataclass
class IRIf(IRStmt):
    test: IRExpr
    body: List[IRStmt] = field(default_factory=list)
    orelse: List[IRStmt] = field(default_factory=list)


@dataclass
class IRWhile(IRStmt):
    test: IRExpr
    body: List[IRStmt] = field(default_factory=list)


@dataclass
class IRFor(IRStmt):
    target: IRExpr
    iter: IRExpr
    body: List[IRStmt] = field(default_factory=list)
    key_target: Optional[IRExpr] = None


@dataclass
class IRForC(IRStmt):
    init: Optional[IRStmt] = None
    test: Optional[IRExpr] = None
    update: Optional[IRExpr] = None
    body: List[IRStmt] = field(default_factory=list)


@dataclass
class IRBreak(IRStmt):
    pass


@dataclass
class IRContinue(IRStmt):
    pass


@dataclass
class IRExceptHandler(IRNode):
    type: Optional[IRExpr] = None
    name: Optional[str] = None
    body: List[IRStmt] = field(default_factory=list)


@dataclass
class IRTry(IRStmt):
    body: List[IRStmt] = field(default_factory=list)
    handlers: List[IRExceptHandler] = field(default_factory=list)
    finalbody: List[IRStmt] = field(default_factory=list)


@dataclass
class IRRaise(IRStmt):
    exc: Optional[IRExpr] = None
    cause: Optional[IRExpr] = None


@dataclass
class IRImport(IRStmt):
    module: Optional[str] = None
    names: List[Tuple[str, Optional[str]]] = field(default_factory=list)
    level: int = 0
    raw: str = ""


@dataclass
class IRGlobal(IRStmt):
    names: List[str] = field(default_factory=list)


@dataclass
class IRDelete(IRStmt):
    targets: List[IRExpr] = field(default_factory=list)


@dataclass
class IRPass(IRStmt):
    pass


@dataclass
class IRAssert(IRStmt):
    test: IRExpr
    msg: Optional[IRExpr] = None


@dataclass
class IRStrStmt(IRStmt):
    text: str
    raw: bool = False   # True: markup document, emit verbatim


@dataclass
class IRUnsupported(IRStmt):
    construct: str
    detail: str = ""
    original: str = ""


# ---------------------------------------------------------------------------
# Module
# ---------------------------------------------------------------------------


@dataclass
class IRModule(IRNode):
    body: List[IRStmt] = field(default_factory=list)
    file: Optional[str] = None
    source_lang: str = ""
    target_lang: str = ""
    comments: List[str] = field(default_factory=list)


def count_nodes(module: IRModule) -> int:
    return sum(1 for _ in module.walk())

"""Diagnostics: errors, warnings and unsupported-construct reports.

Every diagnostic carries a stable code so users and tests can rely on them:

* ``E****`` — fatal errors (lexing/parsing/IO) that abort a conversion.
* ``W****`` — warnings: possible semantic drift, style issues, recoverable.
* ``U****`` — unsupported constructs: never silently dropped, always reported.
* ``I****`` — informational notes (mappings applied, hints).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Iterable, List, Optional


@dataclass(frozen=True)
class Position:
    """A 1-based line/column position inside a source file."""

    line: int
    col: int
    offset: int = 0

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.line}:{self.col}"


@dataclass(frozen=True)
class Span:
    """A half-open source range ``[start, end)``."""

    start: Position
    end: Position
    file: Optional[str] = None

    def __str__(self) -> str:
        where = f"{self.file}:" if self.file else ""
        return f"{where}{self.start.line}:{self.start.col}"


class Severity(enum.Enum):
    ERROR = "error"
    WARNING = "warning"
    UNSUPPORTED = "unsupported"
    INFO = "info"


@dataclass
class Diagnostic:
    severity: Severity
    code: str
    message: str
    span: Optional[Span] = None
    hint: Optional[str] = None
    construct: Optional[str] = None  # human name of the unsupported construct

    def format(self) -> str:
        loc = f"{self.span}: " if self.span else ""
        label = {
            Severity.ERROR: "error",
            Severity.WARNING: "warning",
            Severity.UNSUPPORTED: "unsupported",
            Severity.INFO: "note",
        }[self.severity]
        text = f"{loc}{label} [{self.code}]: {self.message}"
        if self.hint:
            text += f"\n    hint: {self.hint}"
        return text

    def to_dict(self) -> dict:
        d = {
            "severity": self.severity.value,
            "code": self.code,
            "message": self.message,
        }
        if self.span is not None:
            d["location"] = str(self.span)
        if self.hint:
            d["hint"] = self.hint
        if self.construct:
            d["construct"] = self.construct
        return d


class ConversionError(Exception):
    """Raised when a conversion cannot proceed (lex/parse/detect failure)."""

    def __init__(self, message: str, diagnostics: Optional["DiagnosticBag"] = None):
        super().__init__(message)
        self.diagnostics = diagnostics or DiagnosticBag()


class DiagnosticBag:
    """Ordered collection of diagnostics with convenience predicates."""

    def __init__(self, diagnostics: Iterable[Diagnostic] = ()):
        self._items: List[Diagnostic] = list(diagnostics)

    # -- mutation ----------------------------------------------------------
    def add(self, diag: Diagnostic) -> Diagnostic:
        self._items.append(diag)
        return diag

    def error(self, code: str, message: str, span: Optional[Span] = None, hint: Optional[str] = None) -> Diagnostic:
        return self.add(Diagnostic(Severity.ERROR, code, message, span, hint))

    def warning(self, code: str, message: str, span: Optional[Span] = None, hint: Optional[str] = None) -> Diagnostic:
        return self.add(Diagnostic(Severity.WARNING, code, message, span, hint))

    def unsupported(self, code: str, message: str, span: Optional[Span] = None,
                    hint: Optional[str] = None, construct: Optional[str] = None) -> Diagnostic:
        return self.add(Diagnostic(Severity.UNSUPPORTED, code, message, span, hint, construct))

    def info(self, code: str, message: str, span: Optional[Span] = None, hint: Optional[str] = None) -> Diagnostic:
        return self.add(Diagnostic(Severity.INFO, code, message, span, hint))

    def extend(self, other: "DiagnosticBag") -> None:
        self._items.extend(other._items)

    # -- queries -----------------------------------------------------------
    @property
    def items(self) -> List[Diagnostic]:
        return list(self._items)

    def by_severity(self, severity: Severity) -> List[Diagnostic]:
        return [d for d in self._items if d.severity is severity]

    @property
    def errors(self) -> List[Diagnostic]:
        return self.by_severity(Severity.ERROR)

    @property
    def warnings(self) -> List[Diagnostic]:
        return self.by_severity(Severity.WARNING)

    @property
    def unsupported_items(self) -> List[Diagnostic]:
        """All UNSUPPORTED diagnostics (the ``unsupported(...)`` *method*
        creates them; this property collects them)."""
        return self.by_severity(Severity.UNSUPPORTED)

    @property
    def has_errors(self) -> bool:
        return any(d.severity is Severity.ERROR for d in self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self):
        return iter(self._items)

    def __bool__(self) -> bool:
        return bool(self._items)

    def format(self) -> str:
        return "\n".join(d.format() for d in self._items)

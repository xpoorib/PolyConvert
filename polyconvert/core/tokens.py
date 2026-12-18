"""Generic token model shared by all language lexers."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any, Optional

from polyconvert.core.diagnostics import Span


class TokenKind(enum.Enum):
    EOF = "eof"
    IDENT = "ident"
    KEYWORD = "keyword"
    NUMBER = "number"
    STRING = "string"
    TEMPLATE = "template"      # interpolated string (f-string / template literal)
    REGEX = "regex"
    OP = "op"                  # operators and punctuation used as operators
    PUNCT = "punct"            # pure punctuation (parentheses, commas, ...)
    COMMENT = "comment"
    NEWLINE = "newline"
    INDENT = "indent"
    DEDENT = "dedent"
    TAG = "tag"                # markup tokens (HTML)
    OTHER = "other"


@dataclass
class Token:
    kind: TokenKind
    value: str
    span: Span
    # For TEMPLATE tokens: alternating literal / code segments.
    # code entries are raw source snippets to be parsed by the language parser.
    parts: Optional[list] = None
    meta: dict = field(default_factory=dict)

    @property
    def is_significant(self) -> bool:
        return self.kind not in (TokenKind.COMMENT, TokenKind.NEWLINE)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Token({self.kind.value}, {self.value!r}, {self.span})"

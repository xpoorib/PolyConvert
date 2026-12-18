"""JavaScript language adapter."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.javascript.generator import JSGenerator, STDLIB_MAP, TYPE_MAP
from polyconvert.languages.javascript.lexer import JSLexer, KEYWORDS
from polyconvert.languages.javascript.parser import JSParser

TYPE_ALIASES = {
    "string": "str", "String": "str", "boolean": "bool", "Boolean": "bool",
    "number": "num", "Number": "num", "any": "any", "void": "void",
    "object": "object", "Object": "object", "Array": "list", "undefined": "void",
    "function": "func", "Function": "func", "symbol": "any", "bigint": "int",
    "unknown": "any", "never": "void", "null": "null", "undefined2": "void",
}


class JavaScriptAdapter(LanguageAdapter):
    id = "javascript"
    name = "JavaScript"
    extensions = (".js", ".mjs", ".cjs", ".jsx")
    aliases = ("js", "node", "jsx")
    keywords = frozenset(KEYWORDS)
    type_aliases = TYPE_ALIASES

    lexer_cls = JSLexer
    parser_cls = JSParser
    generator_cls = JSGenerator

    detect_markers = (
        (r"\bfunction\s+[A-Za-z_$]\w*\s*\(", 1.2),
        (r"\b(const|let|var)\s+[A-Za-z_$]\w*\s*=", 0.8),
        (r"=>", 0.6),
        (r"\bconsole\.log\s*\(", 1.0),
        (r"\bmodule\.exports\b|\brequire\s*\(", 0.8),
        (r"\bdocument\.\w+\s*\(", 0.6),
        (r"\bif\s*\(.*\)\s*\{", 0.4),
        (r"^\s*import\s+.*from\s+['\"]", 0.7),
        (r"\bexport\s+(default|const|function|class)\b", 0.7),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "JavaScript tuples map to arrays; Python tuples map to arrays.",
            "Keyword arguments are not representable in JavaScript and are passed "
            "positionally (reported as U4203).",
            "Optional chaining (?.) is converted to plain member access (W3214).",
            "Postfix ++/-- used as values are approximated as '+= 1' (W3213).",
            "catch clause types are dropped (JavaScript catch is untyped).",
        ]


adapter = JavaScriptAdapter()

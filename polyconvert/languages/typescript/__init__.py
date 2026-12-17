"""TypeScript language adapter."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.javascript.generator import JSGenerator, STDLIB_MAP, TYPE_MAP
from polyconvert.languages.javascript.lexer import JSLexer, KEYWORDS
from polyconvert.languages.typescript.parser import TSParser

TYPE_ALIASES = {
    "string": "str", "String": "str", "boolean": "bool", "Boolean": "bool",
    "number": "num", "Number": "num", "any": "any", "void": "void",
    "object": "object", "Object": "object", "Array": "list", "undefined": "void",
    "function": "func", "Function": "func", "symbol": "any", "bigint": "int",
    "unknown": "any", "never": "void", "null": "null", "never2": "void",
    "Record": "dict", "Promise": "object", "ReadonlyArray": "list",
}


class TypeScriptAdapter(LanguageAdapter):
    id = "typescript"
    name = "TypeScript"
    extensions = (".ts", ".tsx", ".mts", ".cts")
    aliases = ("ts", "tsx")
    keywords = frozenset(KEYWORDS)
    type_aliases = TYPE_ALIASES

    lexer_cls = JSLexer
    parser_cls = TSParser
    generator_cls = JSGenerator   # types are erased; output is valid TS/JS

    detect_markers = (
        (r"\binterface\s+[A-Za-z_$]\w*\s*\{", 2.0),
        (r"\btype\s+[A-Za-z_$]\w*\s*=", 1.2),
        (r"\benum\s+[A-Za-z_$]\w*\s*\{", 1.2),
        (r":\s*(string|number|boolean|void|any)\b", 1.0),
        (r"\b(readonly|private|public|protected)\s+\w+\s*:", 1.0),
        (r"<[A-Za-z_$]\w*>\s*\(", 0.8),
        (r"\)\s*:\s*[A-Za-z_$][\w.<>\[\]| ]*\s*\{", 0.8),
        (r"\bas\s+[A-Za-z_$]\w*", 0.6),
        (r"\bimport\s+type\b|\bexport\s+type\b", 0.8),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "TypeScript types are erased during conversion (W6001-W6010).",
            "Interfaces, type aliases, and declare statements produce no output.",
            "Enums are converted to plain object literals (no reverse mapping).",
            "Generic type arguments and 'as' casts are erased.",
            "Parameter properties (constructor public x) become plain parameters.",
            "Output of TS->JS is byte-identical modulo type syntax removal.",
        ]


adapter = TypeScriptAdapter()

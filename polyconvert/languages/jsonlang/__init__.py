"""JSON language adapter (data interchange format)."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.jsonlang.generator import JSONGenerator
from polyconvert.languages.jsonlang.lexer import JSONLexer
from polyconvert.languages.jsonlang.parser import JSONParser

TYPE_ALIASES = {
    "integer": "int", "number": "num", "string": "str", "boolean": "bool",
    "object": "dict", "array": "list", "null": "null", "any": "any",
}

TYPE_MAP = {
    "int": "number", "float": "number", "num": "number", "str": "string",
    "bool": "boolean", "list": "array", "dict": "object", "set": "array",
    "tuple": "array", "any": "any", "null": "null", "void": "null",
}

STDLIB_MAP = {}


class JSONAdapter(LanguageAdapter):
    id = "json"
    name = "JSON"
    extensions = (".json", ".jsonl", ".geojson")
    aliases = ("json",)
    keywords = frozenset(("true", "false", "null"))
    type_aliases = TYPE_ALIASES

    lexer_cls = JSONLexer
    parser_cls = JSONParser
    generator_cls = JSONGenerator

    detect_markers = (
        (r'^\s*\{\s*"', 1.5),
        (r'^\s*\[\s*[{"]', 1.0),
        (r'"\s*:\s*("|\d|true|false|null|\[|\{)', 1.0),
        (r'^\s*"(?:[^"\\]|\\.)*"\s*$', 0.5),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "JSON is a data format: functions, variables, and code constructs "
            "cannot be represented (U7101).",
            "Conversions from code languages keep only top-level data "
            "declarations.",
            "Numbers keep their JSON int/float distinction where possible.",
            "Duplicate object keys: the last occurrence wins (as in JSON.parse).",
            "Output is pretty-printed with 2-space indentation.",
        ]


adapter = JSONAdapter()

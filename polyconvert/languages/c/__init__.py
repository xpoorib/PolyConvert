"""C language adapter (procedural systems language)."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.c.generator import (
    CGenerator, STDLIB_MAP, TYPE_MAP,
)
from polyconvert.languages.c.lexer import CLexer
from polyconvert.languages.c.parser import CParser

TYPE_ALIASES = {
    "char": "str", "const char": "str", "char *": "str",
    "unsigned int": "int", "unsigned": "int", "signed": "int",
    "long": "int", "short": "int", "size_t": "int",
    "double": "float", "float": "float", "_Bool": "bool",
    "void": "void", "FILE": "object",
    "str": "str", "int": "int", "float": "float", "bool": "bool",
    "list": "list", "dict": "dict", "object": "object",
}


class CAdapter(LanguageAdapter):
    id = "c"
    name = "C"
    extensions = (".c", ".h")
    aliases = ("c", "gcc", "clang", "ansi")
    keywords = frozenset("""
    auto break case char const continue default do double else enum extern
    float for goto if inline int long register restrict return short
    signed sizeof static struct switch typedef union unsigned void
    volatile while _Bool true false NULL
    """.split())
    type_aliases = TYPE_ALIASES

    lexer_cls = CLexer
    parser_cls = CParser
    generator_cls = CGenerator

    detect_markers = (
        (r"#include\s*[<\"]", 2.0),
        (r"\bint\s+main\s*\(", 1.5),
        (r"#define\b", 1.0),
        (r"\bprintf\s*\(", 1.0),
        (r"\bstruct\s+\w+\s*\{", 0.8),
        (r"->", 0.4),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "C functions, globals, structs, enums, unions and control "
            "flow are supported; pointers/arrays keep working code but "
            "their detail is dropped from type annotations (W7623).",
            "Preprocessor: #include becomes an import; #define and "
            "conditionals are flattened with warnings (W7620/W7621).",
            "Classes lower to structs with methods as free functions "
            "taking an explicit self (W7645); method calls become "
            "functions with the receiver first (W7647).",
            "Iteration uses poly_len()/poly_at() helper functions "
            "(W7641); printf format strings are guessed for "
            "non-literal arguments (W7650).",
            "typedef, goto, function pointers and compound literals are "
            "reported (U7601-U7605) and dropped honestly.",
        ]


adapter = CAdapter()

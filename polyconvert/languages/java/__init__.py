"""Java language adapter."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.java.generator import JavaGenerator, STDLIB_MAP, TYPE_MAP
from polyconvert.languages.java.lexer import JavaLexer
from polyconvert.languages.java.parser import JavaParser

TYPE_ALIASES = {
    "string": "str", "String": "str", "int": "int", "Integer": "int",
    "long": "int", "short": "int", "byte": "int", "double": "float",
    "float": "float", "boolean": "bool", "Boolean": "bool", "char": "str",
    "void": "void", "Object": "any", "any": "any", "number": "float",
    "list": "list", "List": "list", "map": "dict", "Map": "dict",
    "object": "object", "num": "float",
}


class JavaAdapter(LanguageAdapter):
    id = "java"
    name = "Java"
    extensions = (".java",)
    aliases = ("jav", "jsp")
    keywords = frozenset(
        "abstract assert boolean break byte case catch char class const continue "
        "default do double else enum extends final finally float for goto if "
        "implements import instanceof int interface long native new package "
        "private protected public return short static strictfp super switch "
        "synchronized this throw throws transient try void volatile while var "
        "record sealed permits true false null".split())
    type_aliases = TYPE_ALIASES

    lexer_cls = JavaLexer
    parser_cls = JavaParser
    generator_cls = JavaGenerator

    detect_markers = (
        (r"\bpublic\s+(class|interface|enum)\b", 2.0),
        (r"System\.out\.print", 1.5),
        (r"import\s+java\.", 1.5),
        (r"\bvoid\s+main\s*\(", 1.5),
        (r"\b(public|private)\s+static\b", 1.0),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "Java classes, interfaces, enums, methods and control flow are "
            "supported; generics are erased with a warning (W7305).",
            "Constructors keep their class name (W7314); package statements "
            "are dropped (W7312).",
            "System.out.println is canonicalised to print and re-targeted per "
            "language; printf degrades to print with the format kept (W7322).",
            "Enum constants become typed fields (W7326); interface methods "
            "render as abstract signatures.",
            "Function values, anonymous classes and some reflection patterns "
            "are unsupported (U8303/U8306) and reported, never silently "
            "dropped.",
        ]


adapter = JavaAdapter()

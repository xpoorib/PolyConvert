"""Python language adapter (reference implementation)."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.python.generator import PythonGenerator, STDLIB_MAP, TYPE_MAP
from polyconvert.languages.python.lexer import KEYWORDS, PythonLexer
from polyconvert.languages.python.parser import PythonParser

TYPE_ALIASES = {
    "None": "void", "Any": "any", "Callable": "callable", "Optional": "optional",
    "List": "list", "Dict": "dict", "Set": "set", "Tuple": "tuple",
    "str": "str", "int": "int", "float": "float", "bool": "bool",
    "list": "list", "dict": "dict", "set": "set", "tuple": "tuple",
    "object": "object", "bytes": "bytes", "complex": "complex",
    "bool": "bool", "NoneType": "void",
}


class PythonAdapter(LanguageAdapter):
    id = "python"
    name = "Python"
    extensions = (".py", ".pyw")
    aliases = ("py", "python3")
    keywords = frozenset(KEYWORDS)
    type_aliases = TYPE_ALIASES

    lexer_cls = PythonLexer
    parser_cls = PythonParser
    generator_cls = PythonGenerator

    detect_markers = (
        (r"^\s*def\s+[A-Za-z_]\w*\s*\([^)]*\)\s*(->\s*[^:]+)?:", 1.4),
        (r"^\s*class\s+[A-Za-z_]\w*\s*(\([^)]*\))?\s*:", 1.0),
        (r"^\s*(from\s+[\w.]+\s+import|import\s+[\w.]+)", 0.8),
        (r"^\s*elif\s+.+:", 0.9),
        (r"\bprint\s*\(", 0.3),
        (r"\bself\.", 0.4),
        (r"f[\"']", 0.3),
        (r"^\s*pass\s*$", 0.5),
        (r":\s*(int|str|bool|float|List|Dict)\b", 0.3),
        (r"^\s*try\s*:\s*$", 0.6),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "Python indentation is preserved as 4 spaces (deterministic output).",
            "print() maps to the target's stdout primitive; argument separators and "
            "trailing newlines may differ (see W1020).",
            "f-strings convert to the target's string interpolation; format specs "
            "(!r, :>10) survive only Python→Python.",
            "with-statements and match statements are parsed but reported as "
            "unsupported constructs.",
        ]


adapter = PythonAdapter()

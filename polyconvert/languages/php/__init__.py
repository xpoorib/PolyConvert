"""PHP language adapter."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.php.generator import PHPGenerator, STDLIB_MAP, TYPE_MAP
from polyconvert.languages.php.lexer import PHPLexer, KEYWORDS
from polyconvert.languages.php.parser import PHPParser

TYPE_ALIASES = {
    "integer": "int", "double": "float", "boolean": "bool", "array": "list",
    "string": "str", "object": "object", "callable": "func", "iterable": "list",
    "mixed": "any", "void": "void", "null": "null", "false": "bool",
    "true": "bool", "resource": "object", "number": "num",
}


class PHPAdapter(LanguageAdapter):
    id = "php"
    name = "PHP"
    extensions = (".php", ".phtml", ".php3", ".php4", ".php5")
    aliases = ("php", "phtml")
    keywords = frozenset(KEYWORDS)
    type_aliases = TYPE_ALIASES

    lexer_cls = PHPLexer
    parser_cls = PHPParser
    generator_cls = PHPGenerator

    detect_markers = (
        (r"<\?php", 2.0),
        (r"\$\w+\s*=", 1.0),
        (r"->\s*\w+\s*\(", 0.8),
        (r"\bforeach\s*\(\s*\$", 1.0),
        (r"\bfunction\s+\w+\s*\(\s*\$", 1.0),
        (r"array\s*\(", 0.6),
        (r"=>", 0.4),
        (r"\becho\s+", 0.6),
        (r"::", 0.3),
        (r"\b(public|private|protected)\s+(static\s+)?function", 0.8),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "PHP arrays unify lists and maps; after conversion the distinction "
            "depends on the target language.",
            "HTML interleaved with PHP becomes string statements.",
            "Namespaces and `use` group imports are simplified (W4106).",
            "Interfaces (U4103) and enums (U4104) are not converted.",
            "Alternative syntax blocks (if: ... endif;) are supported.",
            "isset() on array elements assumes the key exists (W in target).",
            "By-reference parameters become value parameters (W4113).",
            "Static local variables lose their value between calls (W4108).",
        ]


adapter = PHPAdapter()

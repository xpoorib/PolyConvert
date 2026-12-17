"""CSS language adapter (stylesheet format)."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.css.generator import CSSGenerator
from polyconvert.languages.css.lexer import CSSLexer
from polyconvert.languages.css.parser import CSSParser

TYPE_ALIASES = {"string": "str", "any": "any"}
TYPE_MAP = {"str": "string", "any": "any"}
STDLIB_MAP = {}


class CSSAdapter(LanguageAdapter):
    id = "css"
    name = "CSS"
    extensions = (".css", ".scss", ".less")
    aliases = ("scss", "less", "styles")
    keywords = frozenset()
    type_aliases = TYPE_ALIASES

    lexer_cls = CSSLexer
    parser_cls = CSSParser
    generator_cls = CSSGenerator

    detect_markers = (
        (r"[.#][\w-]+\s*\{", 2.0),
        (r"@media\s", 1.5),
        (r"[\w-]+\s*:\s*[^;]+;", 1.0),
        (r"\b(color|margin|padding|display|font-size)\s*:", 1.2),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "CSS is a stylesheet format: the file is carried as one raw node.",
            "CSS -> HTML wraps the stylesheet in <style>.",
            "CSS -> PHP/Python/JavaScript emit the stylesheet as text "
            "(string literal for code targets).",
            "Brace balance is validated on parse and re-parse (E8203/E8204).",
            "Code constructs cannot be represented in CSS (U8201).",
        ]


adapter = CSSAdapter()

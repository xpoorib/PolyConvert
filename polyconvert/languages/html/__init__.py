"""HTML language adapter (document format)."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.html.generator import HTMLGenerator
from polyconvert.languages.html.lexer import HTMLLexer
from polyconvert.languages.html.parser import HTMLParser

TYPE_ALIASES = {"string": "str", "text": "str", "any": "any"}

TYPE_MAP = {"str": "string", "any": "any", "int": "number", "bool": "boolean"}
STDLIB_MAP = {}


class HTMLAdapter(LanguageAdapter):
    id = "html"
    name = "HTML"
    extensions = (".html", ".htm", ".xhtml")
    aliases = ("htm", "xhtml")
    keywords = frozenset()
    type_aliases = TYPE_ALIASES

    lexer_cls = HTMLLexer
    parser_cls = HTMLParser
    generator_cls = HTMLGenerator

    detect_markers = (
        (r"<!DOCTYPE\s+html", 2.0),
        (r"<html[\s>]", 2.0),
        (r"</?(div|span|p|a|ul|li|table|form|input|script|link|meta|body|head)\b",
         1.5),
        (r"<[^>]+>", 0.6),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "HTML is a document format: the whole file is carried as one raw "
            "markup node.",
            "HTML -> PHP emits the markup verbatim (valid inside PHP files).",
            "HTML -> Python/JavaScript/TypeScript wraps the document in a "
            "string literal.",
            "HTML -> CSS wraps the document in <style> (W8101) — intended for "
            "stylesheet inputs.",
            "Embedded server-side tags (<?php ... ?>) are preserved verbatim.",
            "Code constructs cannot be placed in an HTML document (U8101).",
        ]


adapter = HTMLAdapter()

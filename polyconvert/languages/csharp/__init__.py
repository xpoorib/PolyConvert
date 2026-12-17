"""C# language adapter."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.csharp.generator import (
    CSharpGenerator, STDLIB_MAP, TYPE_MAP,
)
from polyconvert.languages.csharp.lexer import CSharpLexer
from polyconvert.languages.csharp.parser import CSharpParser

TYPE_ALIASES = {
    "String": "str", "string": "str", "Int32": "int", "int": "int",
    "UInt32": "int", "Int64": "int", "long": "int", "Double": "float",
    "double": "float", "Single": "float", "float": "float",
    "Boolean": "bool", "bool": "bool", "Object": "object", "object": "object",
    "void": "void", "decimal": "float", "char": "str", "byte": "int",
    "var": "any", "dynamic": "any", "List": "list", "Dictionary": "dict",
    "num": "float", "number": "float",
}


class CSharpAdapter(LanguageAdapter):
    id = "csharp"
    name = "C#"
    extensions = (".cs", ".csx")
    aliases = ("cs", "csharp", "dotnet")
    keywords = frozenset("""
    abstract as base bool break byte case catch char checked class const
    continue decimal default delegate do double else enum event explicit
    extern false finally fixed float for foreach goto if implicit in int
    interface internal is lock long namespace new null object operator out
    override params private protected public readonly ref return sbyte sealed
    short sizeof stackalloc static string struct switch this throw true
    try typeof uint ulong unchecked unsafe ushort using var virtual void
    volatile while get set add remove partial where yield async await
    """.split())
    type_aliases = TYPE_ALIASES

    lexer_cls = CSharpLexer
    parser_cls = CSharpParser
    generator_cls = CSharpGenerator

    detect_markers = (
        (r"\busing\s+System\b", 2.0),
        (r"Console\.(WriteLine|Write)\b", 2.0),
        (r"\bnamespace\s+[\w.]+\s*\{", 1.5),
        (r"\b(public|internal)\s+(class|struct|interface)\b", 1.5),
        (r"\bvar\s+\w+\s*=", 1.0),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "C# classes, structs, interfaces, methods, properties (as "
            "fields, W7407) and control flow are supported; generics are "
            "erased with a warning (W7305).",
            "Namespaces are dropped (W7403); using directives become "
            "imports (static usings degrade, W7401).",
            "String interpolation holes are re-parsed as expressions and "
            "re-rendered as $\"...\" on the C# target.",
            "ref/out parameters degrade to by-value; async/await, lock and "
            "yield are reported (W7408/W7411/W7409) and lowered honestly.",
            "Console.WriteLine is canonicalised to print and re-targeted "
            "per language.",
        ]


adapter = CSharpAdapter()

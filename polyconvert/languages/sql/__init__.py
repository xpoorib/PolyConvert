"""SQL language adapter (query/data language)."""

from __future__ import annotations

from polyconvert.core.registry import LanguageAdapter
from polyconvert.languages.sql.generator import (
    SQLGenerator, STDLIB_MAP, TYPE_MAP,
)
from polyconvert.languages.sql.lexer import SQLLexer
from polyconvert.languages.sql.parser import SQLParser

TYPE_ALIASES = {
    "INTEGER": "int", "INT": "int", "BIGINT": "int", "SMALLINT": "int",
    "REAL": "float", "DOUBLE": "float", "FLOAT": "float",
    "DECIMAL": "float", "NUMERIC": "float",
    "BOOLEAN": "bool", "BOOL": "bool",
    "VARCHAR": "str", "TEXT": "str", "CHAR": "str", "STRING": "str",
    "DATE": "str", "DATETIME": "str", "TIMESTAMP": "str",
    "JSON": "str", "BLOB": "str",
    "str": "TEXT", "int": "INTEGER", "float": "REAL", "bool": "BOOLEAN",
    "list": "TEXT", "dict": "TEXT",
}


class SQLAdapter(LanguageAdapter):
    id = "sql"
    name = "SQL"
    extensions = (".sql",)
    aliases = ("sql", "sqlite", "postgres", "mysql", "ddl", "dml")
    keywords = frozenset("""
    select from where group by having join left right inner full outer on
    order asc desc limit offset insert into values update set delete create
    table drop alter add column primary key references not null default
    unique check constraint view index union all distinct as and or in is
    like between exists case when then else end using interval true false
    null unknown cascade restrict
    """.split())
    type_aliases = TYPE_ALIASES

    lexer_cls = SQLLexer
    parser_cls = SQLParser
    generator_cls = SQLGenerator

    detect_markers = (
        (r"\bSELECT\b.*\bFROM\b", 2.0),
        (r"\bCREATE\s+TABLE\b", 2.0),
        (r"\bINSERT\s+INTO\b", 1.5),
        (r"\bUPDATE\b.*\bSET\b", 1.5),
        (r"\bDELETE\s+FROM\b", 1.5),
        (r"\bDROP\s+TABLE\b", 1.0),
    )

    def type_map(self):
        return dict(TYPE_MAP)

    def stdlib_map(self):
        return dict(STDLIB_MAP)

    def notes(self):
        return [
            "CREATE TABLE becomes a class with typed fields; SELECT "
            "becomes a result-shape object (rows are not invented).",
            "INSERT/UPDATE/DELETE/DROP are preserved as insert(...), "
            "update(...), delete(...), drop_table(...) calls that the "
            "SQL target renders back to DML (W7511-W7515).",
            "WHERE/JOIN/GROUP BY/ORDER BY/LIMIT are reported and dropped "
            "when converting FROM SQL (W7502-W7508); LIKE maps to "
            "includes/startswith/endswith (W7517).",
            "Functions, control flow and non-table variables are skipped "
            "with diagnostics when converting TO SQL (U9301-U9302).",
        ]


adapter = SQLAdapter()

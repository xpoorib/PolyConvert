"""Adapter registry contract."""

import polyconvert.languages as L
from polyconvert.core.registry import LanguageAdapter, registry


def test_all_adapters_registered():
    ids = registry.ids()
    for expected in ("python", "javascript", "typescript", "php", "json",
                     "html", "css", "java", "csharp", "sql"):
        assert expected in ids, f"missing adapter: {expected}"
    assert not L.import_errors, f"import errors: {L.import_errors}"


def test_adapter_contract():
    for adapter in registry.all():
        assert isinstance(adapter, LanguageAdapter)
        assert adapter.id and adapter.name
        assert adapter.extensions and adapter.extensions[0].startswith(".")
        assert adapter.lexer_cls and adapter.parser_cls and adapter.generator_cls
        notes = adapter.notes()
        assert isinstance(notes, list) and notes
        assert adapter.detect_score("SELECT a FROM t;", "x.sql") >= 0.5 or \
            adapter.id != "sql"


def test_detection_thresholds():
    from polyconvert.core.converter import detect_language

    assert detect_language("def f():\n    pass\n", "a.py").id == "python"
    assert detect_language("console.log(1);\n", "a.js").id == "javascript"
    assert detect_language(
        "CREATE TABLE t (id INTEGER);\n", "a.sql").id == "sql"
    assert detect_language("??? ??? ???", "zzz") is None


def test_get_by_id():
    assert registry.get("python").id == "python"
    try:
        registry.get("klingon")
        raised = False
    except Exception:
        raised = True
    assert raised

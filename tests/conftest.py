"""Shared helpers for the PolyConvert test suite."""

from __future__ import annotations

import pathlib

import pytest

import polyconvert.languages  # noqa: F401  (registers adapters)
from polyconvert.core.converter import ConversionOptions, convert_text
from polyconvert.core.registry import registry

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples"


def convert(text: str, target: str, source: str | None = None,
            filename: str = "sample"):
    """Convert and assert-free wrapper returning ConversionResult."""
    return convert_text(text, target,
                        ConversionOptions(source=source, filename=filename))


def assert_ok(result, *, target: str | None = None):
    """Assert a conversion succeeded with no errors; return the result."""
    errors = [(e.code, e.message) for e in result.diagnostics.errors]
    assert result.success, f"errors: {errors}"
    assert not errors, f"errors: {errors}"
    if target is not None:
        assert result.target_lang == target
    return result


def assert_reparses(result, target: str):
    """Re-lex + re-parse the output with the target adapter."""
    adapter = registry.get(target)
    from polyconvert.core.diagnostics import DiagnosticBag

    bag = DiagnosticBag()
    toks = adapter.lexer_cls(result.output, "reparse" + adapter.extensions[0],
                             bag).run()
    adapter.parser_cls(toks, "reparse" + adapter.extensions[0],
                       bag).parse_module()
    errs = [(e.code, e.message) for e in bag.errors]
    assert not errs, f"target reparse failed for {target}: {errs}"


@pytest.fixture(scope="session")
def sample_py() -> str:
    return (EXAMPLES / "sample.py").read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def sample_js() -> str:
    return (EXAMPLES / "sample.js").read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def all_ids():
    return registry.ids()

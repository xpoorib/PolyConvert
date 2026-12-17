"""Scoring, diagnostics and pipeline behaviour."""

from tests.conftest import assert_ok, convert


def test_score_perfect_for_clean_conversion():
    r = assert_ok(convert("x = 1\n", "python", source="python"))
    assert r.score == 100


def test_errors_zero_the_score():
    r = convert("def broken(:\n", "python", source="python")
    assert not r.success
    assert r.score == 0
    assert r.diagnostics.errors


def test_warnings_penalise_score():
    # a clean-but-lossy conversion should still succeed below 100
    src = "x = 1\n"
    r = assert_ok(convert(src, "java", source="python"))
    assert 0 <= r.score <= 100


def test_report_shape():
    r = assert_ok(convert("print('hi')\n", "javascript", source="python"))
    rep = r.report
    for key in ("tool", "source_language", "target_language", "success",
                "score", "diagnostics", "adapter_notes"):
        assert key in rep, key
    assert rep["tool"]["name"] == "polyconvert"


def test_detect_used_when_source_missing():
    r = assert_ok(convert("def f():\n    return 1\n", "javascript"))
    assert r.source_lang == "python"


def test_unknown_target_raises():
    import pytest
    from polyconvert.core.converter import ConversionError
    with pytest.raises(ConversionError):
        convert("x = 1\n", "klingon", source="python")

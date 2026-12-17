"""Full NxN conversion matrix over the sample corpus."""

import pytest

from tests.conftest import EXAMPLES, convert
from polyconvert.core.registry import registry


@pytest.fixture(scope="module")
def matrix_sources():
    ids = registry.ids()
    py = (EXAMPLES / "sample.py").read_text(encoding="utf-8")
    js = (EXAMPLES / "sample.js").read_text(encoding="utf-8")
    sources = {"python": py, "javascript": js}
    for sid in ids:
        if sid in sources:
            continue
        r = convert(py, sid, source="python", filename="sample.py")
        if r.success and r.output.strip():
            sources[sid] = r.output
    return sources


def test_full_matrix(matrix_sources):
    ids = registry.ids()
    failures = []
    for sid, text in sorted(matrix_sources.items()):
        ext = registry.get(sid).extensions[0][1:]
        for tid in ids:
            r = convert(text, tid, source=sid, filename=f"sample.{ext}")
            if not r.success or r.diagnostics.errors:
                errs = [e.code for e in r.diagnostics.errors][:3]
                failures.append((sid, tid, errs))
    assert not failures, f"failing pairs: {failures}"


def test_self_targets_score_high(matrix_sources):
    """Converting a language to itself should stay in the high band."""
    lows = []
    for sid, text in sorted(matrix_sources.items()):
        ext = registry.get(sid).extensions[0][1:]
        r = convert(text, sid, source=sid, filename=f"sample.{ext}")
        if not r.success or r.score < 60:
            lows.append((sid, r.score, r.success))
    assert not lows, f"weak self-targets: {lows}"
